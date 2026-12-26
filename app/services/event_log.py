"""事件日志：写 SQLite `events`（后台「日志」页）并同时打标准输出。"""
from __future__ import annotations

import logging
import sys
import threading
import time
from typing import List

from app.services import store


def log_event(level: str, source: str, message: str) -> None:
    level = (level or "info").lower()
    try:
        store.add_event(level, source, message)
    except Exception:
        pass
    try:
        print(f"[{time.strftime('%H:%M:%S')}] [{level.upper()}] [{source}] {message}", flush=True)
    except Exception:
        pass


class _EventLogHandler(logging.Handler):
    """把 app.* 的 Python logging 记录转发进 events 表（只收 WARNING 及以上，避免刷屏）。"""

    def emit(self, record: logging.LogRecord) -> None:  # pragma: no cover
        try:
            if record.levelno < logging.WARNING:
                return
            store.add_event(record.levelname.lower(), "python", self.format(record))
        except Exception:
            pass


_installed = False
_install_lock = threading.Lock()


def install_logging_bridge() -> None:
    global _installed
    with _install_lock:
        if _installed:
            return
        root = logging.getLogger()
        if root.level == 0 or root.level > logging.INFO:
            root.setLevel(logging.INFO)
        handler = _EventLogHandler()
        handler.setLevel(logging.WARNING)
        handler.setFormatter(logging.Formatter("%(name)s: %(message)s"))
        root.addHandler(handler)
        _installed = True


def recent(limit: int = 100, level: str = "") -> List[dict]:
    return store.list_events(limit=limit, level=level)
