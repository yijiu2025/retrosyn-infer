"""运行环境探测：容器 / SSH / 图形桌面 / 托盘可用性。

统一给启动器（launcher）、托盘（tray）、配置（config）与网关使用，
所有"按设备环境自动选择运行方式"的判断都从这里出发：

- 容器（Docker / Podman / Kubernetes）：无图形桌面，不弹浏览器，前台运行并监听 0.0.0.0；
- SSH 会话：远端无图形桌面，不弹浏览器，给出远程访问指引；
- macOS 图形会话（Aqua）：顶部菜单栏图标；
- Linux 图形会话（X11 / Wayland）：系统托盘图标（需要 python-xlib / PyGObject 与桌面托盘区）；
- Windows：右下角系统托盘图标（start.bat 使用）。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_TRUTHY = ("1", "true", "yes", "on")
_CGROUP_MARKERS = ("docker", "kubepods", "containerd", "libpod", "podman", "lxc")


def is_container() -> bool:
    """是否运行在容器内（Docker / Podman / Kubernetes / LXC）。"""
    if (os.environ.get("RETROSIN_CONTAINER") or "").strip().lower() in _TRUTHY:
        return True
    if (os.environ.get("container") or "").strip():
        return True
    if (os.environ.get("KUBERNETES_SERVICE_HOST") or "").strip():
        return True
    if Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        return True
    for path in ("/proc/1/cgroup", "/proc/self/cgroup"):
        try:
            text = Path(path).read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:
            continue
        if any(marker in text for marker in _CGROUP_MARKERS):
            return True
    return False


def is_ssh() -> bool:
    """是否处于 SSH 远程会话。"""
    return bool(
        os.environ.get("SSH_CONNECTION")
        or os.environ.get("SSH_TTY")
        or os.environ.get("SSH_CLIENT")
    )


def _darwin_gui() -> bool:
    if is_ssh():
        return False
    try:
        out = subprocess.run(
            ["launchctl", "managername"], capture_output=True, text=True, timeout=3
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return True
    if not out:
        return True
    return out == "Aqua"


def _linux_gui() -> bool:
    if is_ssh() or is_container():
        return False
    return bool(
        os.environ.get("DISPLAY")
        or os.environ.get("WAYLAND_DISPLAY")
        or os.environ.get("XDG_CURRENT_DESKTOP")
    )


def gui_session() -> bool:
    """当前是否处于本机图形桌面会话（容器 / SSH / 无 DISPLAY 的服务器均为 False）。"""
    if is_container():
        return False
    if sys.platform == "darwin":
        return _darwin_gui()
    if sys.platform.startswith("linux"):
        return _linux_gui()
    if os.name == "nt":
        return True
    return False


def desktop_kind() -> str:
    """返回运行场景：container / ssh / 无桌面服务器 / 桌面。"""
    if is_container():
        return "container"
    if is_ssh():
        return "ssh"
    if gui_session():
        return "desktop"
    return "headless"


def tray_supported() -> bool:
    """当前环境是否应尝试显示托盘 / 菜单栏图标（仅图形桌面会话）。"""
    return gui_session()


def tray_side() -> str:
    """托盘图标显示位置的文案。"""
    if sys.platform == "darwin":
        return "顶部菜单栏"
    if os.name == "nt":
        return "右下角系统托盘"
    return "系统托盘"
