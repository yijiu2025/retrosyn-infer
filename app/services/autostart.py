"""开机自启注册（Windows / Linux / macOS；容器内不适用）。

驱动方式（三处协同，注册逻辑只在本模块）：
- 管理后台「设置 → 应用设置 → 开机自启」开关（``boot_config.SCHEMA`` 的 ``AUTOSTART``）；
- 保存设置时立即注册 / 取消注册（``admin.put_boot_settings``）；
- 每次网关启动自动同步一次（``main._bootstrap``）：目录被整体挪动后注册路径自愈。

各平台实现（全部按当前用户注册，不要求管理员权限）：
- Windows：当前用户「启动」文件夹写入 VBS（UTF-16 带 BOM，兼容中文路径），
  静默以 ``pythonw -m app.launcher --tray-host`` 拉起（与 start.bat 行为一致：托盘常驻、无黑窗）；
- macOS：``~/Library/LaunchAgents/cn.retrosyn.modelbackend.plist``（RunAtLoad + KeepAlive）；
- Linux：``systemd`` 用户服务（``~/.config/systemd/user/retrosyn-modelbackend.service``），
  仅在 ``systemctl --user`` 可用时注册；容器内不注册（由容器编排负责拉起）。

注册内容启动的是长驻进程本身（而不是 start.sh / start.bat 包装脚本），
因此「设置页重启生效」（退出码 42）在 systemd ``Restart=on-failure`` 与
launchd ``KeepAlive`` 下同样能被自动拉起。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

from app import config
from app.errors import AppError
from app.services import boot_config

LINUX_UNIT_NAME = "retrosyn-modelbackend.service"
MAC_PLIST_NAME = "cn.retrosyn.modelbackend.plist"
WIN_STARTUP_NAME = "RetroSyn ModelBackend.vbs"

_WIN_MARKER = "RetroSyn-AutoStart"


# ---------------------------------------------------------------------------
# 基础信息
# ---------------------------------------------------------------------------
def _root() -> str:
    return str(Path(config.ROOT).resolve())


def _python_exe() -> str:
    return str(Path(sys.executable).resolve())


def _pythonw_exe() -> str:
    exe = Path(sys.executable).resolve()
    if os.name == "nt":
        cand = exe.with_name("pythonw.exe")
        if cand.is_file():
            return str(cand)
    return str(exe)


def _enabled() -> bool:
    raw = str(boot_config.effective_env().get("RETROSIN_AUTOSTART", "true")).strip().lower()
    return raw in ("1", "true", "yes", "on")


def _support() -> Tuple[bool, str, str]:
    """返回 (是否支持, 注册方式名, 说明)。"""
    try:
        from app.envprobe import is_container

        if is_container():
            return False, "", "容器环境由容器编排负责拉起，不注册开机自启"
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "win32":
        return True, "windows-startup", "当前用户「启动」文件夹（VBS 静默拉起，托盘常驻）"
    if sys.platform == "darwin":
        return True, "launchd-agent", "LaunchAgent（登录时自动启动，KeepAlive 看护）"
    if sys.platform.startswith("linux"):
        if _systemctl_user_ok():
            return True, "systemd-user", "systemd 用户服务（配合 enable-linger 可在未登录时自启）"
        return False, "", "未检测到可用的 systemd 用户会话（systemctl --user 不可用）"
    return False, "", "当前平台暂不支持开机自启"


def _systemctl_user_ok() -> bool:
    exe = shutil.which("systemctl")
    if not exe:
        return False
    try:
        r = subprocess.run(
            [exe, "--user", "is-system-running"],
            capture_output=True, text=True, timeout=6,
        )
    except Exception:  # noqa: BLE001
        return False
    # 0=running；degraded 也算可用（部分服务异常不影响注册用户服务）
    return r.returncode == 0 or "degraded" in (r.stdout or "").lower()


# ---------------------------------------------------------------------------
# Windows：当前用户「启动」文件夹 + VBS
# ---------------------------------------------------------------------------
def _win_startup_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _win_vbs_path() -> Path:
    return _win_startup_dir() / WIN_STARTUP_NAME


def _win_vbs_content() -> str:
    root = _root()
    return (
        f"' {_WIN_MARKER} root={root}\n"
        "Set sh = CreateObject(\"WScript.Shell\")\n"
        "Set fso = CreateObject(\"Scripting.FileSystemObject\")\n"
        f"root = \"{root}\"\n"
        "If Not fso.FolderExists(root & \"\\models\") Then fso.CreateFolder(root & \"\\models\")\n"
        "If Not fso.FolderExists(root & \"\\data\") Then fso.CreateFolder(root & \"\\data\")\n"
        "sh.CurrentDirectory = root\n"
        f"sh.Run \"\"\"{_pythonw_exe()}\"\"\" -m app.launcher --tray-host\", 0, False\n"
    )


def _win_registered() -> bool:
    path = _win_vbs_path()
    if not path.is_file():
        return False
    try:
        text = path.read_bytes().decode("utf-16")
    except Exception:  # noqa: BLE001
        return False
    return f"{_WIN_MARKER} root={_root()}" in text


# ---------------------------------------------------------------------------
# Linux：systemd 用户服务
# ---------------------------------------------------------------------------
def _linux_unit_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg) / "systemd" / "user"


def _linux_unit_path() -> Path:
    return _linux_unit_dir() / LINUX_UNIT_NAME


def _linux_unit_content() -> str:
    return (
        "[Unit]\n"
        "Description=RetroSyn Model Backend\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={_root()}\n"
        f"ExecStart={_python_exe()} -m app.launcher --no-open\n"
        "Environment=RETROSIN_LAUNCHER=1\n"
        "Environment=PYTHONUTF8=1\n"
        "Environment=PYTHONIOENCODING=utf-8\n"
        "Restart=on-failure\n"
        "RestartSec=3\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _linux_registered() -> bool:
    path = _linux_unit_path()
    if not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return False
    return f"WorkingDirectory={_root()}" in text


def _systemctl(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    exe = shutil.which("systemctl")
    if not exe:  # pragma: no cover - _support() 已先过滤
        raise AppError("未找到 systemctl", 400, "AUTOSTART_UNSUPPORTED")
    try:
        r = subprocess.run([exe, "--user", *args], capture_output=True, text=True, timeout=20)
    except Exception as exc:  # noqa: BLE001
        raise AppError(f"systemctl 执行失败：{exc}", 500, "AUTOSTART_FAILED") from exc
    if check and r.returncode != 0:
        detail = (r.stderr or r.stdout or "").strip().splitlines()
        raise AppError(
            "systemctl --user " + " ".join(args) + " 失败：" + (detail[-1] if detail else f"退出码 {r.returncode}"),
            500,
            "AUTOSTART_FAILED",
        )
    return r


# ---------------------------------------------------------------------------
# macOS：LaunchAgent
# ---------------------------------------------------------------------------
def _mac_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / MAC_PLIST_NAME


def _mac_plist_content() -> str:
    args = "".join(f"    <string>{a}</string>\n" for a in [_python_exe(), "-m", "app.launcher", "--no-open"])
    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n"
        "<plist version=\"1.0\">\n"
        "<dict>\n"
        "  <key>Label</key><string>cn.retrosyn.modelbackend</string>\n"
        "  <key>ProgramArguments</key>\n"
        "  <array>\n" + args + "  </array>\n"
        f"  <key>WorkingDirectory</key><string>{_root()}</string>\n"
        "  <key>EnvironmentVariables</key>\n"
        "  <dict>\n"
        "    <key>RETROSIN_LAUNCHER</key><string>1</string>\n"
        "    <key>PYTHONUTF8</key><string>1</string>\n"
        "  </dict>\n"
        "  <key>RunAtLoad</key><true/>\n"
        "  <key>KeepAlive</key><true/>\n"
        "</dict>\n"
        "</plist>\n"
    )


def _mac_registered() -> bool:
    path = _mac_plist_path()
    if not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return False
    return f"<string>{_root()}</string>" in text


# ---------------------------------------------------------------------------
# 注册 / 取消 / 状态
# ---------------------------------------------------------------------------
def _artifact_path(method: str) -> Path:
    if method == "windows-startup":
        return _win_vbs_path()
    if method == "systemd-user":
        return _linux_unit_path()
    if method == "launchd-agent":
        return _mac_plist_path()
    return Path("")


def _registered(method: str) -> bool:
    if method == "windows-startup":
        return _win_registered()
    if method == "systemd-user":
        return _linux_registered()
    if method == "launchd-agent":
        return _mac_registered()
    return False


def _write_artifact(method: str) -> Path:
    path = _artifact_path(method)
    path.parent.mkdir(parents=True, exist_ok=True)
    if method == "windows-startup":
        # UTF-16 带 BOM：wscript 才能正确读取含中文路径的 VBS
        path.write_bytes(_win_vbs_content().encode("utf-16"))
    elif method == "systemd-user":
        path.write_text(_linux_unit_content(), encoding="utf-8")
    elif method == "launchd-agent":
        path.write_text(_mac_plist_content(), encoding="utf-8")
    return path


def _activate(method: str) -> None:
    """写入启动项后让平台感知（Linux 需 daemon-reload + enable；macOS 不立即 load，避免与在跑实例打架）。"""
    if method == "systemd-user":
        _systemctl("daemon-reload")
        _systemctl("enable", LINUX_UNIT_NAME)
        # 未登录也自启：尽力开启 lingering（失败不影响注册本身）
        try:
            user = os.environ.get("USER") or Path.home().name
            loginctl = shutil.which("loginctl")
            if loginctl:
                subprocess.run([loginctl, "enable-linger", user], capture_output=True, text=True, timeout=10)
        except Exception:  # noqa: BLE001
            pass


def _register(method: str) -> Path:
    path = _write_artifact(method)
    _activate(method)
    return path


def _deactivate(method: str) -> None:
    if method == "systemd-user":
        try:
            _systemctl("disable", LINUX_UNIT_NAME, check=False)
        except Exception:  # noqa: BLE001
            pass
    path = _artifact_path(method)
    try:
        if method == "launchd-agent":
            launchctl = shutil.which("launchctl")
            if launchctl and path.is_file():
                subprocess.run([launchctl, "unload", str(path)], capture_output=True, text=True, timeout=10)
        path.unlink(missing_ok=True)  # type: ignore[union-attr]
        if method == "systemd-user":
            _systemctl("daemon-reload", check=False)
    except Exception:  # noqa: BLE001
        pass


def status() -> Dict[str, Any]:
    """后台展示用：是否支持 / 是否开启 / 是否已注册 / 注册位置。"""
    supported, method, detail = _support()
    registered = _registered(method) if supported else False
    out: Dict[str, Any] = {
        "supported": supported,
        "enabled": _enabled(),
        "registered": registered,
        "method": method,
        "detail": detail,
        "platform": sys.platform,
    }
    if supported:
        out["path"] = str(_artifact_path(method))
    return out


def sync_from_config() -> Dict[str, Any]:
    """按当前 ``AUTOSTART`` 配置注册 / 取消注册（设置保存与网关启动时调用）。

    注册失败抛 AppError；不支持的环境静默返回（不视为错误）。
    """
    supported, method, detail = _support()
    enabled = _enabled()
    if not supported:
        return {**status(), "changed": False, "ok": True, "message": detail}
    if enabled:
        if _registered(method):
            # 注册内容已是当前路径：跳过重复写入（目录未挪动时避免每次启动都触碰 systemd）
            return {**status(), "changed": False, "ok": True}
        path = _register(method)
        out = {**status(), "changed": True, "ok": True}
        out["path"] = str(path)
        return out
    _deactivate(method)
    return {**status(), "changed": True, "ok": True}
