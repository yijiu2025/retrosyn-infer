"""便携版统一启动入口：按 Web 设置中的 host/port 启动网关。

启动器（start.bat / start.sh）捕获退出码 42 自动重启，使「设置」页的重启生效项
无需用户手动改命令行参数即可应用。
"""
from __future__ import annotations

import os
import sys
import socket
import threading
import time
import webbrowser

import uvicorn

from app import config

# 中文路径/日志兼容：网关及后续所有子进程统一 UTF-8
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass


def _open_admin_once(port: int) -> None:
    """等待端口就绪后打开管理界面（仅 Windows 或有桌面的 Linux/macOS）。

    无桌面 Linux（服务器 / SSH / 容器）不调用 webbrowser，避免触发 xdg-open 报错或卡住；
    用户通过终端提示的 URL 访问安装/管理页面即可。
    """
    if sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_CURRENT_DESKTOP")
    ):
        return

    def _open() -> None:
        deadline = time.time() + 60.0
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.05)
        else:
            return
        time.sleep(0.05)
        try:
            webbrowser.open(f"http://127.0.0.1:{port}/admin")
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_open, daemon=True).start()


def main() -> None:
    host = config.gateway_host()
    port = config.gateway_port()
    print(f"[retrosyn-infer] 启动配置：{host}:{port}（模型目录 {config.models_dir()}，数据目录 {config.data_dir()}）", flush=True)
    if host in ("127.0.0.1", "localhost", "::1"):
        _open_admin_once(port)
    else:
        print(f"[retrosyn-infer] 非回环监听：请在浏览器访问 http://127.0.0.1:{port}/admin 或 http://{host}:{port}/admin", flush=True)
    uvicorn.run("app.main:app", host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
