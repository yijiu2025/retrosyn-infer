"""系统托盘 / 菜单栏常驻图标（Windows 右下角托盘、macOS 顶部菜单栏、Linux 桌面系统托盘）。

设计要点
--------
- 仅图形桌面会话启用（Windows / macOS Aqua 会话 / Linux X11 或 Wayland 桌面；
  容器、SSH、无 DISPLAY 的服务器不创建图标），统一由 ``app.envprobe.gui_session()`` 判断。
- 依赖 ``pystray`` + Pillow：macOS 另需 pyobjc，Linux 需要 ``python-xlib``（X11 托盘后端，
  已列入 Linux 安装依赖）；缺失或桌面无托盘区时返回 ``None``，调用方回退为纯后台运行（服务不受影响）。
- Windows：左键单击（菜单默认项）打开管理后台，右键菜单提供「打开管理后台 / 复制管理地址 / 重启服务 / 退出服务」。
- macOS：点击顶部菜单栏图标弹出菜单（pystray 的 macOS 后端不支持左键默认动作）。
- Linux：Xorg 后端的 ``pystray.Icon.run()`` 在宿主主线程运行；GNOME 默认不显示 XEmbed 托盘，
  需安装 AppIndicator 扩展或使用 KDE / XFCE 等带托盘区的桌面。
- 托盘图标用 Pillow 现场绘制（不依赖额外图标文件），避免打包遗漏资源。
- 退出菜单在 Windows 前台/线程模式下调用 ``os._exit(0)`` 结束整个进程（含 uvicorn 线程）；
  桌面后台模式下由 ``--tray-host`` 宿主传入回调：先结束网关子进程再停止图标、退出宿主。
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import webbrowser
from typing import Any, Callable, Optional

from app import config
from app.services.proc import no_window_kwargs

TRAY_TITLE = "RetroSyn 模型服务（运行中）"


def _make_image() -> Any:
    """用 Pillow 绘制一个 64x64 的圆角方形图标（紫底白色折线 + 在线绿点）。"""
    from PIL import Image, ImageDraw

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # 圆角方形底色（与后台主题紫一致）
    draw.rounded_rectangle((4, 4, size - 4, size - 4), radius=14, fill=(134, 59, 255, 255))
    # 白色折线标志（代表 RetroSyn）
    draw.line((18, 44, 30, 22), fill=(255, 255, 255, 255), width=6)
    draw.line((30, 22, 40, 42), fill=(255, 255, 255, 255), width=6)
    draw.line((40, 42, 48, 26), fill=(255, 255, 255, 255), width=6)
    # 右下角绿色小圆点表示服务在线
    draw.ellipse((44, 44, 58, 58), fill=(64, 196, 99, 255))
    return img


def _admin_url(port: Optional[int] = None) -> str:
    port = port or config.gateway_port()
    return f"http://127.0.0.1:{port}/admin"


def _copy_text(text: str) -> bool:
    """把文本写入系统剪贴板（Windows 用 clip，macOS 用 pbcopy，Linux 用 wl-copy / xclip / xsel）。"""
    try:
        if os.name == "nt":
            # 托盘线程运行在 pythonw（无控制台）进程里，不传 CREATE_NO_WINDOW 会闪一下 cmd 黑窗
            proc = subprocess.run(["cmd", "/c", "clip"], input=text.encode("ascii", "ignore"),
                                  capture_output=True, timeout=5, **no_window_kwargs())
            return proc.returncode == 0
        if sys.platform == "darwin":
            proc = subprocess.run(["/usr/bin/pbcopy"], input=text.encode("utf-8"),
                                  capture_output=True, timeout=5)
            return proc.returncode == 0
        if sys.platform.startswith("linux"):
            candidates = []
            if os.environ.get("WAYLAND_DISPLAY"):
                candidates.append(["wl-copy"])
            candidates += [["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]
            for cmd in candidates:
                try:
                    proc = subprocess.run(cmd, input=text.encode("utf-8"),
                                          capture_output=True, timeout=5)
                except OSError:
                    continue
                if proc.returncode == 0:
                    return True
    except Exception:  # noqa: BLE001
        return False
    return False


class TrayHandle:
    """已启动的托盘图标句柄（用于测试或退出时停止）。"""

    def __init__(self, icon: Any, thread: threading.Thread) -> None:
        self.icon = icon
        self.thread = thread

    def stop(self) -> None:
        try:
            self.icon.stop()
        except Exception:  # noqa: BLE001
            pass


def _build_icon(port: Optional[int], on_restart: Optional[Callable[[], None]] = None,
                on_quit: Optional[Callable[[], None]] = None,
                on_open: Optional[Callable[[], None]] = None,
                restart_exit: bool = True) -> Any:
    import pystray

    url = _admin_url(port)
    holder: dict[str, Any] = {}

    def _open(_icon: Any = None, _item: Any = None) -> None:
        try:
            if on_open is not None:
                on_open()
            else:
                webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass

    def _copy_url(_icon: Any = None, _item: Any = None) -> None:
        _copy_text(url)

    def _restart(_icon: Any = None, _item: Any = None) -> None:
        """重启服务。

        Windows 线程模式：托盘与网关同进程，直接 os._exit(42) 让托管宿主重拉；
        macOS 宿主模式：由 on_restart 结束并重建网关子进程（restart_exit=False，不退出宿主）。
        """
        if on_restart is not None:
            try:
                on_restart()
            except Exception:  # noqa: BLE001
                pass
            if not restart_exit:
                return
        if restart_exit and os.environ.get("RETROSIN_LAUNCHER") == "1":
            os._exit(42)

    def _quit(_icon: Any = None, _item: Any = None) -> None:
        if on_quit is not None:
            try:
                on_quit()
            except Exception:  # noqa: BLE001
                pass
            icon_obj = holder.get("icon")

            def _safe_stop() -> None:
                try:
                    icon_obj.stop()
                except Exception:  # noqa: BLE001
                    pass

            if icon_obj is not None:
                # 延迟一点再停图标：避免在菜单回调里同步 stop 后 pystray 又刷新菜单
                threading.Timer(0.25, _safe_stop).start()
            return
        # 直接结束进程：uvicorn 线程与非守护线程可能阻塞优雅退出
        os._exit(0)

    items: list[Any] = [
        pystray.MenuItem("打开管理后台", _open, default=True),
        pystray.MenuItem("复制管理地址", _copy_url),
    ]
    if on_restart is not None:
        items.append(pystray.MenuItem("重启服务", _restart))
    items.append(pystray.Menu.SEPARATOR)
    items.append(pystray.MenuItem("退出服务", _quit))
    icon = pystray.Icon("retrosyn", _make_image(), TRAY_TITLE, pystray.Menu(*items))
    holder["icon"] = icon
    return icon


def _setup(icon: Any) -> None:
    """托盘消息循环就绪后显示图标，并提示一次「已后台运行」。"""
    try:
        icon.visible = True
    except Exception:  # noqa: BLE001
        return
    try:
        print("[retrosyn] 托盘图标已显示（左键单击打开管理后台，右键菜单可重启 / 退出）", flush=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.envprobe import tray_side

        icon.notify("服务已在后台运行：点击" + tray_side() + "图标打开管理后台", "RetroSyn 模型服务")
    except Exception:  # noqa: BLE001
        pass


def create_icon(port: Optional[int] = None,
                on_restart: Optional[Callable[[], None]] = None) -> Optional[Any]:
    """创建一个尚未运行的托盘图标对象；平台 / 依赖 / 桌面会话不支持时返回 ``None``。"""
    if os.name != "nt" and sys.platform not in ("darwin", "linux"):
        return None
    try:
        from app.envprobe import gui_session

        if not gui_session():
            return None
        return _build_icon(port, on_restart)
    except Exception:  # noqa: BLE001
        return None


def _hide_dock_icon() -> None:
    """macOS：把进程设为配件（Accessory）应用，只在菜单栏显示图标、不占 Dock。"""
    if sys.platform != "darwin":
        return
    try:
        import AppKit  # type: ignore

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    except Exception:  # noqa: BLE001
        pass


def run_tray(port: Optional[int] = None,
             on_restart: Optional[Callable[[], None]] = None,
             on_quit: Optional[Callable[[], None]] = None,
             on_open: Optional[Callable[[], None]] = None) -> None:
    """在当前线程运行托盘 / 菜单栏图标（阻塞直到图标被停止）。

    macOS 的 Cocoa 事件循环与 Linux 的 Xorg 托盘后端都要求（或在）主线程运行，所以图形桌面
    后台模式由 ``launcher --tray-host`` 宿主进程在主线程调用本函数，网关放在子进程里；
    Windows 仍用 ``start_tray_thread``。
    """
    _hide_dock_icon()
    icon = _build_icon(port, on_restart=on_restart, on_quit=on_quit, on_open=on_open,
                       restart_exit=False)
    try:
        icon.run(setup=_setup)
    except Exception:  # noqa: BLE001
        raise


def start_tray_thread(port: Optional[int] = None,
                      on_restart: Optional[Callable[[], None]] = None) -> Optional[TrayHandle]:
    """在后台线程启动托盘图标（Windows 前台/托盘线程模式；失败静默返回 None，不影响网关启动）。"""
    icon = create_icon(port, on_restart)
    if icon is None:
        return None

    def _serve() -> None:
        try:
            icon.run(setup=_setup)
        except Exception:  # noqa: BLE001
            pass

    thread = threading.Thread(target=_serve, name="retrosyn-tray", daemon=True)
    thread.start()
    return TrayHandle(icon, thread)
