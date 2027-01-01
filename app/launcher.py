"""便携版统一启动入口：按 Web 设置中的 host/port 启动网关。

模式
----
- ``python -m app.launcher``            前台运行（自动打开管理后台；Linux / SSH 场景）
- ``python -m app.launcher --tray``     Windows 后台常驻：托盘图标 + 网关（由 start.bat 用 pythonw 启动）
- ``python -m app.launcher --background`` 纯后台运行（不托盘、不弹浏览器；服务器 / 无桌面）
- ``python -m app.launcher --tray-host``  托盘宿主：Windows 隐藏窗口循环拉起 ``--tray`` 子进程（start.bat 使用）；
  macOS 为主线程菜单栏图标 + 子进程网关（``./start.sh --tray`` 使用）

为什么需要 ``--tray-host``：设置页「重启生效」、自更新与托盘菜单的「重启服务」都通过
``os._exit(42)`` 让进程整体退出，由启动器重新拉起。若托盘图标与网关在同一进程，
``os._exit(42)`` 会把托盘一起带走；因此 Windows 后台模式下由无窗口的宿主进程负责循环重启，
托盘与网关位于其子进程中，重启时托盘跟随新进程重新出现。

已运行时再次双击 start.bat：探测到本机服务已在运行，不再重复启动，直接打开管理后台。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

import uvicorn

from app import config
from app.services.proc import no_window_kwargs

# 中文路径/日志兼容：网关及后续所有子进程统一 UTF-8
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

RESTART_EXIT_CODE = 42
LOG_FILE = config.data_dir() / "gateway.log"


def _ensure_console_streams() -> None:
    """pythonw 无控制台时 stdout/stderr 为 None：重定向到 data/gateway.log，避免丢失日志。"""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            try:
                LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
                setattr(sys, name, open(LOG_FILE, "a", encoding="utf-8", errors="replace", buffering=1))
            except OSError:
                try:
                    setattr(sys, name, open(os.devnull, "w", encoding="utf-8", errors="replace"))
                except OSError:
                    pass
            continue
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass


_ensure_console_streams()


def _log(msg: str) -> None:
    """写一行到网关日志（后台无控制台时用于排查），同时尽力输出到控制台。"""
    line = time.strftime("%Y-%m-%d %H:%M:%S") + "  " + msg
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8", errors="replace") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001
        pass


def _pythonw() -> str:
    """优先使用与当前解释器同目录的 pythonw.exe（无控制台窗口）。"""
    exe = Path(sys.executable)
    if os.name == "nt":
        cand = exe.with_name("pythonw.exe")
        if cand.is_file():
            return str(cand)
    return str(exe)


def _already_running(port: int) -> bool:
    """端口上是否已有本服务在运行（用于避免重复启动多个实例）。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/health", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        return bool(data.get("ok")) and data.get("service") == "retrosyn-infer"
    except Exception:  # noqa: BLE001
        return False


def _darwin_gui_session() -> bool:
    """macOS 是否处于图形桌面会话（非 SSH、非无 Aqua 的后台会话）。"""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY") or os.environ.get("SSH_CLIENT"):
        return False
    try:
        out = subprocess.run(
            ["launchctl", "managername"], capture_output=True, text=True, timeout=3
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return False
    return out == "Aqua"


def _open_url(url: str) -> None:
    # 无桌面 / SSH / 远程服务器：不尝试拉起浏览器（由 start.sh 打印地址让用户手动访问）
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY") or os.environ.get("SSH_CLIENT"):
        return
    if sys.platform.startswith("linux"):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_CURRENT_DESKTOP")):
            return
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001
        pass


def _open_admin_once(port: int, wait_seconds: float = 60.0) -> None:
    """等待端口就绪后打开管理界面（仅 Windows 或有桌面的 Linux/macOS）。

    无桌面 Linux（服务器 / SSH / 容器）不调用 webbrowser，避免触发 xdg-open 报错或卡住；
    用户通过终端提示的 URL 访问安装/管理页面即可。
    """
    if sys.platform.startswith("linux"):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_CURRENT_DESKTOP")):
            return

    def _open() -> None:
        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.05)
        else:
            return
        time.sleep(0.05)
        _open_url(f"http://127.0.0.1:{port}/admin")

    threading.Thread(target=_open, daemon=True).start()


def _restart_via_launcher() -> None:
    """托盘菜单「重启服务」：交给启动器宿主（退出码 42）重新拉起。"""
    if os.environ.get("RETROSIN_LAUNCHER") != "1":
        return
    threading.Timer(0.3, lambda: os._exit(RESTART_EXIT_CODE)).start()


def _serve(host: str, port: int, *, tray: bool) -> None:
    """运行网关；tray 时在后台线程启动托盘图标。"""
    server = uvicorn.Server(uvicorn.Config("app.main:app", host=host, port=port, log_level="info"))
    if tray:
        try:
            from app import tray as tray_mod

            managed = os.environ.get("RETROSIN_LAUNCHER") == "1"
            tray_mod.start_tray_thread(port, on_restart=_restart_via_launcher if managed else None)
        except Exception as exc:  # noqa: BLE001 - 托盘失败不影响网关
            _log(f"托盘图标启动失败（服务不受影响）：{exc}")
    try:
        server.run()
    except KeyboardInterrupt:
        # Ctrl+C：uvicorn 恢复信号后会重新抛出 SIGINT，这里静默退出，
        # 不再打印 KeyboardInterrupt 堆栈（服务已完成优雅关闭）。
        pass


def _run_host(open_browser: bool = True) -> int:
    """托盘宿主：隐藏窗口循环拉起 ``--tray`` 子进程（退出码 42 表示需重启）。"""
    port = config.gateway_port()
    if _already_running(port):
        _open_url(f"http://127.0.0.1:{port}/admin")
        return 0
    env = dict(os.environ)
    env["RETROSIN_LAUNCHER"] = "1"
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    cmd: List[str] = [_pythonw(), "-m", "app.launcher", "--tray"]
    quick_restarts = 0
    first_launch = True
    child: Optional[subprocess.Popen] = None
    try:
        while True:
            started = time.time()
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("ab") as log_fh:
                # CREATE_NO_WINDOW：即使宿主被 python.exe（带控制台）启动，子进程也不弹新黑窗
                child = subprocess.Popen(cmd, cwd=str(config.ROOT), env=env, stdout=log_fh,
                                         stderr=subprocess.STDOUT, **no_window_kwargs())
            _log("后台服务宿主启动（托盘常驻）")
            if first_launch and open_browser:
                # 首次启动按原有习惯打开一次管理后台；后续自动重启不再弹窗
                first_launch = False
                threading.Thread(target=_open_admin_once, args=(port, 45.0), daemon=True).start()
            code = child.wait()
            if code == RESTART_EXIT_CODE:
                elapsed = time.time() - started
                quick_restarts = quick_restarts + 1 if elapsed < 5.0 else 0
                if quick_restarts >= 5:
                    _log("连续多次快速重启，停止托管（请检查 data/gateway.log 后重新运行 start.bat）")
                    return 1
                _log("服务正在重启以应用新的启动配置…")
                time.sleep(0.4)
                continue
            _log(f"网关进程已退出（代码 {code}）")
            return code or 0
    except KeyboardInterrupt:
        _log("收到中断信号，正在退出…")
        return 0
    finally:
        if child is not None and child.poll() is None:
            try:
                child.terminate()
            except Exception:  # noqa: BLE001
                pass


def _run_host_darwin(open_browser: bool = True) -> int:
    """macOS 后台常驻宿主：主线程显示顶部菜单栏图标，网关运行在子进程。

    pystray 的 macOS 后端依赖 Cocoa 主线程事件循环，不能像 Windows 那样放在后台线程里；
    因此宿主进程（本进程）负责菜单栏图标与看护，网关用 ``--background`` 子进程运行，
    菜单里的「重启服务 / 退出服务」操作子进程。
    """
    port = config.gateway_port()
    if _already_running(port):
        _open_url(f"http://127.0.0.1:{port}/admin")
        return 0
    env = dict(os.environ)
    env["RETROSIN_LAUNCHER"] = "1"
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    cmd: List[str] = [sys.executable, "-m", "app.launcher", "--background"]
    lock = threading.Lock()
    state: Dict[str, Any] = {"child": None, "stopping": False}

    def _spawn() -> None:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("ab") as log_fh:
            state["child"] = subprocess.Popen(
                cmd, cwd=str(config.ROOT), env=env,
                stdin=subprocess.DEVNULL, stdout=log_fh, stderr=subprocess.STDOUT,
            )

    def _stop_child() -> None:
        child = state.get("child")
        if child is not None and child.poll() is None:
            try:
                child.terminate()
                child.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    child.kill()
                except Exception:  # noqa: BLE001
                    pass
        state["child"] = None

    def _restart() -> None:
        with lock:
            _stop_child()
            time.sleep(0.3)
            try:
                _spawn()
                _log("菜单栏：服务已重启")
            except Exception as exc:  # noqa: BLE001
                _log(f"菜单栏：重启服务失败：{exc}")

    def _quit() -> None:
        with lock:
            state["stopping"] = True
            _stop_child()
            _log("菜单栏：服务已退出")

    def _watch() -> None:
        """网关以退出码 42 退出（设置页「重启生效」/ 自更新）时自动重新拉起。"""
        while True:
            time.sleep(0.4)
            with lock:
                if state["stopping"]:
                    return
                child = state.get("child")
                if child is None:
                    continue
                code = child.poll()
                if code is None:
                    continue
                state["child"] = None
                if code == RESTART_EXIT_CODE:
                    _log("服务正在重启以应用新的启动配置…")
                    try:
                        _spawn()
                    except Exception as exc:  # noqa: BLE001
                        _log(f"重启服务失败：{exc}")
                else:
                    _log(f"网关进程已退出（代码 {code}）")

    with lock:
        _spawn()
    _log("后台服务宿主启动（macOS 菜单栏图标 + 网关子进程）")
    threading.Thread(target=_watch, name="retrosyn-host-watch", daemon=True).start()
    if open_browser:
        threading.Thread(target=_open_admin_once, args=(port, 45.0), daemon=True).start()

    try:
        from app import tray as tray_mod

        tray_mod.run_tray(
            port,
            on_restart=_restart,
            on_quit=_quit,
            on_open=lambda: _open_url(f"http://127.0.0.1:{port}/admin"),
        )
    except KeyboardInterrupt:
        # Ctrl+C 退出：finally 会终止网关子进程，无需打印堆栈
        pass
    except Exception as exc:  # noqa: BLE001
        _log(f"菜单栏图标启动失败，回退为纯后台守护：{exc}")
        try:
            while True:
                time.sleep(0.5)
                with lock:
                    if state["stopping"]:
                        return 0
                    child = state.get("child")
                    if child is not None and child.poll() is not None:
                        code = child.poll()
                        state["child"] = None
                        if code == RESTART_EXIT_CODE:
                            _spawn()
                        else:
                            return code or 0
        except KeyboardInterrupt:
            return 0
    finally:
        with lock:
            state["stopping"] = True
            _stop_child()
    return 0


def main(argv: Optional[List[str]] = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    no_open = "--no-open" in args
    if "--tray-host" in args:
        if sys.platform == "darwin":
            raise SystemExit(_run_host_darwin(open_browser=not no_open))
        raise SystemExit(_run_host(open_browser=not no_open))
    # macOS 图形桌面会话：必须显示顶部菜单栏图标。即使以 --background / 前台直接调用，
    # 也统一进入「菜单栏宿主 + 网关子进程」模式；只有菜单栏宿主拉起的网关子进程
    # （带 RETROSIN_LAUNCHER=1）或无图形界面的 SSH/无 Aqua 会话才按原方式运行。
    if (
        sys.platform == "darwin"
        and "--tray" not in args
        and "--probe-open" not in args
        and os.environ.get("RETROSIN_LAUNCHER") != "1"
        and _darwin_gui_session()
    ):
        raise SystemExit(_run_host_darwin(open_browser=not no_open))
    tray = "--tray" in args
    if tray and sys.platform == "darwin":
        # macOS 的菜单栏图标必须在主线程运行：自动切换到「菜单栏宿主 + 网关子进程」模式
        raise SystemExit(_run_host_darwin(open_browser=not no_open))
    background = "--background" in args
    host = config.gateway_host()
    port = config.gateway_port()

    if "--probe-open" in args:
        # 供 start.bat 判断服务是否已在后台运行：已在运行则打开管理后台（退出码 0），
        # 未运行则以退出码 1 结束，由脚本继续启动新实例。
        if _already_running(port):
            _open_url(f"http://127.0.0.1:{port}/admin")
            raise SystemExit(0)
        raise SystemExit(1)

    if _already_running(port):
        # 已在运行：不重复启动，直接打开管理后台（后台模式无界面，静默退出）
        if (tray or background) or not no_open:
            _open_url(f"http://127.0.0.1:{port}/admin")
        _log(f"检测到服务已在运行（{host}:{port}），不再重复启动")
        if tray or background:
            raise SystemExit(0)
        return

    loop = host in ("127.0.0.1", "localhost", "::1")
    if tray:
        _log(f"后台常驻启动：{host}:{port}（托盘图标左键单击打开管理后台）")
        _serve(host, port, tray=True)
        return
    if background:
        _log(f"后台运行：{host}:{port}")
        _serve(host, port, tray=False)
        return

    _log(f"启动配置：{host}:{port}（模型目录 {config.models_dir()}，数据目录 {config.data_dir()}）")
    if loop and not no_open:
        _open_admin_once(port)
    elif not loop:
        _log(f"非回环监听：请在浏览器访问 http://127.0.0.1:{port}/admin 或 http://{host}:{port}/admin")
    _serve(host, port, tray=False)


if __name__ == "__main__":
    main()
