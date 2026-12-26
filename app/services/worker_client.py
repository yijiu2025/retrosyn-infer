"""网关 → worker 内部 HTTP 客户端（127.0.0.1 短连接，带 X-Worker-Token）。"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

from app.errors import AppError

WORKER_TOKEN_ENV = "RETROSIN_WORKER_TOKEN"


def worker_token() -> str:
    return (os.environ.get(WORKER_TOKEN_ENV) or "").strip()


def call_worker(
    port: int,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    method: str = "POST",
    timeout: float = 30.0,
) -> Dict[str, Any]:
    """调用 worker 的 HTTP 接口。网络异常转 AppError(503)，worker 业务错误按其状态码转。"""
    url = f"http://127.0.0.1:{port}{path}"
    data = None
    headers = {"Accept": "application/json"}
    token = worker_token()
    if token:
        headers["X-Worker-Token"] = token
    if method.upper() != "GET":
        data = json.dumps(payload or {}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 固定本机回环地址
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            body = json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001
            body = {"error": raw or str(exc)}
        message = body.get("error") or body.get("message") or body.get("detail") or f"worker 返回 {exc.code}"
        if exc.code == 409:
            raise AppError(str(message), 503, "MODEL_NOT_READY", body) from exc
        if exc.code == 400:
            raise AppError(str(message), 400, "BAD_REQUEST", body) from exc
        raise AppError(str(message), 500, "WORKER_ERROR", body) from exc
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
        raise AppError(f"模型 worker 不可达（端口 {port}）：{exc}", 503, "WORKER_UNAVAILABLE") from exc
    except json.JSONDecodeError as exc:
        raise AppError(f"模型 worker 响应无法解析：{exc}", 502, "WORKER_BAD_RESPONSE") from exc


def worker_health(port: int, timeout: float = 1.5) -> bool:
    try:
        out = call_worker(port, "/health", method="GET", timeout=timeout)
        return bool(out.get("ok"))
    except Exception:  # noqa: BLE001
        return False
