"""统一错误类型：路由 / 服务层抛出，main.py 里统一转成 JSON。"""
from __future__ import annotations

from typing import Any, Optional


class AppError(Exception):
    """业务错误：带 HTTP 状态码与机器可读 code。"""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        code: Optional[str] = None,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code or "BAD_REQUEST"
        self.detail = detail


def error_body(err: AppError) -> dict:
    """统一错误体（同时兼容旧 `detail` 与 Node 端读取的 `error`/`message`）。"""
    body = {
        "ok": False,
        "error": err.message,
        "message": err.message,
        "detail": err.detail if err.detail is not None else err.message,
        "code": err.code,
    }
    return body
