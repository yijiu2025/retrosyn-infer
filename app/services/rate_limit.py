"""按 Key 的频率与并发限制（纯 ASGI 中间件，兼容 SSE 流式响应）。

设计要点：
- 只限制真正消耗算力的 `/v1` 接口；元数据只读接口与健康检查不限制；
- 以 Bearer 令牌的 SHA-256 作为身份键（不记录明文）；服务令牌（主后端代调）不设并发上限；
- 纯 ASGI 实现，不包 BaseHTTPMiddleware，避免破坏 SSE 长连接与取消传播。
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import defaultdict, deque
from typing import Any, Dict

from app import config
from app.api import deps
from app.errors import AppError

_READONLY_V1 = {
    "/v1/health",
    "/v1/me",
    "/v1/models",
    "/v1/models/available",
    "/v1/hardware",
}


class RateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: Dict[str, deque] = defaultdict(deque)
        self._active: Dict[str, int] = defaultdict(int)
        self._last_prune = 0.0

    def _identify(self, headers: Any) -> tuple[str, bool]:
        if isinstance(headers, dict):
            raw = headers.get(b"authorization") or headers.get(b"x-api-key") or b""
        else:
            lookup = {k.lower(): v for k, v in headers}
            raw = lookup.get(b"authorization") or lookup.get(b"x-api-key") or b""
        token = raw.decode("latin-1").strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            return "anon", False
        return hashlib.sha256(token.encode("utf-8")).hexdigest()[:24], deps._is_service_token(token)

    def acquire(self, ident: str, is_service: bool, rate: int, max_concurrent: int) -> None:
        now = time.time()
        with self._lock:
            if now - self._last_prune > 300:
                self._hits.clear()
                self._last_prune = now
            q = self._hits[ident]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= rate:
                raise AppError(f"请求过于频繁（每分钟上限 {rate} 次），请稍后再试", 429, "RATE_LIMITED")
            q.append(now)
            if not is_service:
                if self._active[ident] >= max_concurrent:
                    # 频率已计入，但并发拒绝需回退该次计数
                    if q and q[-1] == now:
                        q.pop()
                    raise AppError(
                        f"当前 Key 并发数已达上限（{max_concurrent}），请等待现有作业完成",
                        429,
                        "CONCURRENCY_LIMITED",
                    )
                self._active[ident] += 1

    def release(self, ident: str, is_service: bool) -> None:
        if is_service:
            return
        with self._lock:
            if self._active[ident] > 0:
                self._active[ident] -= 1


limiter = RateLimiter()


class RateLimitMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if not path.startswith("/v1/") or path in _READONLY_V1:
            await self.app(scope, receive, send)
            return
        ident, is_service = limiter._identify(scope.get("headers") or {})
        # SSE 长连接只占一个 HTTP 连接，不占 GPU 并发槽
        is_sse = scope.get("method") == "GET" and path.endswith("/events")
        try:
            limiter.acquire(
                ident,
                is_service or is_sse,
                config.key_rate_per_min(),
                config.key_max_concurrent(),
            )
        except AppError as exc:
            body = json.dumps(
                {"ok": False, "error": exc.message, "message": exc.message, "code": exc.code},
                ensure_ascii=False,
            ).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": exc.status_code,
                    "headers": [
                        (b"content-type", b"application/json; charset=utf-8"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        try:
            await self.app(scope, receive, send)
        finally:
            limiter.release(ident, is_service)
