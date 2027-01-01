"""事件日志：写 SQLite `events`（后台「日志」页）并同时打标准输出。"""
from __future__ import annotations

import logging
import re
import sys
import threading
import time
from typing import List

from app.services import store

# 已知可自愈 / 预期内的异常：只保留本地事件日志，不自动上报到云端。
# 只做「降噪」不做「隐瞒」——云端仍能通过用户手动反馈看到；未知异常继续完整上报。
_NOT_REPORTABLE_PATTERNS = (
    # 共享算力连接瞬断：客户端已按 5→10→20→40→60s 退避自动重连，属常态网络抖动
    re.compile(r"共享算力连接异常"),
    # 模型进程健康检查未通过：_health_sweep 会自动重启/接管恢复
    re.compile(r"进程异常，已标记 failed"),
    re.compile(r"进程无响应，已自动重启"),
    # 节点凭证失效/自动重新签发：_repair_auth_credentials 已自愈
    re.compile(r"节点凭证.*(已自动|重新签发)"),
    # 本机网络/代理层瞬断（超时、连接被重置、上游网关 5xx 的 upstream connect failed）
    re.compile(r"无法连接后台[：:].*(timed out|timeout|Connection|连接|refused|reset|unreachable|getaddrinfo)", re.I),
    re.compile(r"upstream connect failed", re.I),
    re.compile(r"远程主机强迫关闭了一个现有的连接", re.I),
)


def is_reportable(source: str, message: str, level: str = "error") -> bool:
    """返回 False 表示该事件属于已知可自动处理项，不应自动上报云端。"""
    text = str(message or "")
    if any(p.search(text) for p in _NOT_REPORTABLE_PATTERNS):
        return False
    return True


def _auto_report_error(source: str, message: str) -> None:
    """错误事件自动上报（异步、脱敏、按指纹节流）；任何异常都吞掉，绝不影响日志本身。"""
    try:
        if not is_reportable(source, message):
            return
        from app.services import diagnostics

        diagnostics.report_async("error", message, extras={"source": source})
    except Exception:  # noqa: BLE001
        pass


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
    # 仅 error / critical 主动上报；info / warn（如连接退避、作业外部取消）不打扰服务器
    if level in ("error", "critical"):
        _auto_report_error(source, message)


class _EventLogHandler(logging.Handler):
    """把 app.* 的 Python logging 记录转发进 events 表（只收 WARNING 及以上，避免刷屏）。"""

    def emit(self, record: logging.LogRecord) -> None:  # pragma: no cover
        try:
            if record.levelno < logging.WARNING:
                return
            msg = self.format(record)
            store.add_event(record.levelname.lower(), "python", msg)
            if record.levelno >= logging.ERROR:
                _auto_report_error("python", msg)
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
