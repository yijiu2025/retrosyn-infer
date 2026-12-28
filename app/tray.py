"""Windows 系统托盘常驻图标（后台运行模式下点击打开管理后台）。

设计要点
--------
- 仅 Windows 桌面会话可用，且需要 ``pystray``（Pillow 绘制图标）；不满足时返回 ``None``，
  调用方回退为纯后台 / 前台运行（服务不受影响）。
- 左键单击（菜单默认项）打开管理后台 ``http://127.0.0.1:<port>/admin``；
  右键菜单提供「打开管理后台 / 复制管理地址 / 重启服务 / 退出服务」。
- 托盘图标用 Pillow 现场绘制（不依赖额外图标文件），避免打包遗漏资源。
- 退出菜单调用 ``os._exit(0)`` 结束整个进程（含 uvicorn 线程），避免卡在 uvicorn 关闭流程；
  重启菜单在启动器托管时以退出码 42 退出，由 ``--tray-host`` 宿主拉起新进程。
"""
from __future__ import annotations

import os
import subprocess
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
    """把纯 ASCII 文本写入 Windows 剪贴板（不依赖第三方库）。"""
    if os.name != "nt":
        return False
    try:
        # 托盘线程运行在 pythonw（无控制台）进程里，不传 CREATE_NO_WINDOW 会闪一下 cmd 黑窗
        proc = subprocess.run(["cmd", "/c", "clip"], input=text.encode("ascii", "ignore"),
                              capture_output=True, timeout=5, **no_window_kwargs())
        return proc.returncode == 0
    except Exception:  # noqa: BLE001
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


def _build_icon(port: Optional[int], on_restart: Optional[Callable[[], None]]) -> Any:
    import pystray

    url = _admin_url(port)

    def _open_admin(_icon: Any = None, _item: Any = None) -> None:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass

    def _copy_url(_icon: Any = None, _item: Any = None) -> None:
        _copy_text(url)

    def _restart(_icon: Any = None, _item: Any = None) -> None:
        """重启服务：托管模式下由启动器宿主（退出码 42）重新拉起。

        托盘与网关同进程，必须让整个进程退出才能释放端口与 worker；
        直接 os._exit(42) 会让宿主收到退出码并重启子进程。
        """
        if on_restart is not None:
            try:
                on_restart()
            except Exception:  # noqa: BLE001
                pass
        if os.environ.get("RETROSIN_LAUNCHER") == "1":
            os._exit(42)

    def _quit(_icon: Any = None, _item: Any = None) -> None:
        # 直接结束进程：uvicorn 线程与非守护线程可能阻塞优雅退出
        os._exit(0)

    items: list[Any] = [
        pystray.MenuItem("打开管理后台", _open_admin, default=True),
        pystray.MenuItem("复制管理地址", _copy_url),
    ]
    if on_restart is not None:
        items.append(pystray.MenuItem("重启服务", _restart))
    items.append(pystray.Menu.SEPARATOR)
    items.append(pystray.MenuItem("退出服务", _quit))
    return pystray.Icon("retrosyn", _make_image(), TRAY_TITLE, pystray.Menu(*items))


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
        icon.notify("服务已在后台运行：点击托盘图标打开管理后台", "RetroSyn 模型服务")
    except Exception:  # noqa: BLE001
        pass


def create_icon(port: Optional[int] = None,
                on_restart: Optional[Callable[[], None]] = None) -> Optional[Any]:
    """创建一个尚未运行的托盘图标对象；平台 / 依赖不支持时返回 ``None``。"""
    if os.name != "nt":
        return None
    try:
        return _build_icon(port, on_restart)
    except Exception:  # noqa: BLE001
        return None


def start_tray_thread(port: Optional[int] = None,
                      on_restart: Optional[Callable[[], None]] = None) -> Optional[TrayHandle]:
    """在后台线程启动托盘图标（失败静默返回 None，不影响网关启动）。"""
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
