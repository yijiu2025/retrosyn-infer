"""诊断与上报设备码体系：让服务器知道有多少人搭建了后端在用，并可按设备码定位报错。

- 每台设备首次启动生成永久设备码 `RS-XXXXXXXX-XXXXXXXX-XXXXXXXX`（存 SQLite `diag:device_code`），
  并在 Web「设置 · 本机运行环境」展示；用户有问题把设备码发给开发者，开发者即可检索该设备日志。
- 所有对云端的请求（存在心跳、异常明细、匿名算力令牌）都携带 `X-RetroSyn-Device-Code` 与 `device_code` 字段。
- 匿名存在上报（`/api/retrosyn/v1/node/presence`）：只报设备存在与是否提供算力，不含用户身份。
- 异常与 Bug 明细上报（`/api/retrosyn/v1/node/report`）：**允许匿名上报**，无需登录云端账号；
  由 Web 设置「异常与 Bug 自动上报」控制，令牌/密码/邮箱/用户目录双重脱敏。
- 服务端按 `设备码 + 错误指纹` 去重（同一错误只记一次），并每日清理过期记录，防止一直报错打满服务器。
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from app import config
from app.services import cloud_sync, event_log, store

MAX_BODY = 16 * 1024
MAX_QUEUE = 20
QUEUE_TTL_S = 7 * 86400
THROTTLE_S = 300.0

_SECURITY = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
_SECURITY_HEX = re.compile(r"\b[0-9a-fA-F]{32,64}\b")
_SECURITY_PATTERNS = [
    (re.compile(r"(sk-rs-[0-9a-fA-F]{8,})"), "<API_KEY>"),
    (re.compile(r"(nsk_(?:anon_)?[0-9a-zA-Z]{8,})"), "<NODE_TOKEN>"),
    (re.compile(r"(RS-(?:[0-9A-F]{8}-){2}[0-9A-F]{8}|RS-(?:[0-9A-F]{4}-){2}[0-9A-F]{4})"), "<DEVICE_CODE>"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1<TOKEN>"),
    (re.compile(r"([?&](?:token|key|access_token|refresh_token|password)=)[^&\s]+", re.I), r"\1<REDACTED>"),
    (re.compile(r"((?:password|passwd|secret|token|api_key|authorization)\s*[:=]\s*)[^\s,;}\]]+", re.I), r"\1<REDACTED>"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "<EMAIL>"),
    (re.compile(r"([A-Za-z]:\\Users\\)[^\\\s]+", re.I), r"\1<USER>"),
    (re.compile(r"(/home/|/Users/)[^/\s]+"), r"\1<USER>"),
]

_lock = threading.Lock()
_recent: Dict[str, float] = {}


def device_code() -> str:
    """每台设备永久唯一码，首次调用生成并持久化到本机 SQLite。"""
    existing = store.kv_get("diag:device_code", "")
    if isinstance(existing, str) and existing.startswith("RS-"):
        return existing
    fresh = "RS-" + "-".join(secrets.token_hex(4).upper() for _ in range(3))
    store.kv_set("diag:device_code", fresh)
    return fresh


def device_headers() -> Dict[str, str]:
    """所有发往云端的请求统一携带设备码。"""
    return {"X-RetroSyn-Device-Code": device_code()}


def node_id() -> str:
    """脱敏节点哈希：由设备码派生，不直接暴露设备码，便于服务端去重统计。"""
    return hashlib.sha256(device_code().encode("utf-8")).hexdigest()[:24]


def enabled() -> bool:
    """异常与 Bug 明细自动上报开关（匿名允许，无需登录）。"""
    from app.services import boot_config

    raw = store.kv_get(boot_config.kv_key("AUTO_REPORT"), None)
    if raw is None:
        raw = store.kv_get("cfg:telemetry_enabled", None)
    return True if raw is None else str(raw).strip().lower() in ("1", "true", "yes", "on")


def presence_enabled() -> bool:
    """匿名「只报存在」开关：不登录也允许，绝不附带具体用户记录或积分。"""
    from app.services import boot_config

    raw = store.kv_get(boot_config.kv_key("ANON_PRESENCE"), None)
    return True if raw is None else str(raw).strip().lower() in ("1", "true", "yes", "on")


def set_enabled(value: bool) -> bool:
    from app.services import boot_config

    store.kv_set(boot_config.kv_key("AUTO_REPORT"), bool(value))
    store.kv_set("cfg:telemetry_enabled", bool(value))
    return bool(value)


def set_presence_enabled(value: bool) -> bool:
    from app.services import boot_config

    store.kv_set(boot_config.kv_key("ANON_PRESENCE"), bool(value))
    return bool(value)


def report_presence() -> Dict[str, Any]:
    """匿名存在心跳：只发送设备码、版本、平台摘要与是否提供算力。"""
    if not presence_enabled():
        return {"ok": False, "sent": False, "reason": "disabled"}
    payload = {
        "device_code": device_code(),
        "node_id": node_id(),
        "version": config.VERSION,
        "platform": snapshot().get("platform") or {},
        "provider_enabled": runtime_config_provider_enabled(),
    }
    return _post_to("/api/retrosyn/v1/node/presence", payload)


def runtime_config_provider_enabled() -> bool:
    try:
        from app.services import runtime_config

        return bool(runtime_config.get("provider_enabled"))
    except Exception:  # noqa: BLE001
        return False


def redact(text: Any) -> str:
    out = str(text or "")
    for pattern, repl in _SECURITY_PATTERNS:
        out = pattern.sub(repl, out)
    # 兜底清洗裸 UUID 与长十六进制串，防止设备码或令牌随日志外泄
    out = _SECURITY.sub("<UUID>", out)
    out = _SECURITY_HEX.sub("<HEX>", out)
    return out[:MAX_BODY]


def _queue_dir() -> Path:
    d = config.data_dir() / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _enqueue(payload: Dict[str, Any]) -> None:
    try:
        d = _queue_dir()
        files = sorted(d.glob("*.json"))
        for old in files[:-MAX_QUEUE + 1]:
            try:
                old.unlink()
            except OSError:
                pass
        name = f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}.json"
        (d / name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def pending_count() -> int:
    try:
        return len(list(_queue_dir().glob("*.json")))
    except Exception:  # noqa: BLE001
        return 0


def snapshot() -> Dict[str, Any]:
    """脱敏后的运行环境摘要（不含路径、密钥与用户数据）。"""
    try:
        from app.services import runtime_info

        platform = runtime_info.platform_info()
    except Exception:  # noqa: BLE001
        platform = {}
    events = []
    try:
        for ev in event_log.recent(limit=6, level="error"):
            events.append({
                "level": ev.get("level"),
                "source": redact(ev.get("source")),
                "message": redact(ev.get("message"))[:400],
            })
    except Exception:  # noqa: BLE001
        pass
    return {
        "version": config.VERSION,
        "platform": {k: v for k, v in platform.items() if k in ("os", "python", "cpu_count")},
        "recent_errors": events,
    }


def _post_to(path: str, payload: Dict[str, Any], max_body: int = MAX_BODY) -> Dict[str, Any]:
    base = cloud_sync.server()
    url = base.rstrip("/") + path
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "RetroSyn-Node/" + config.VERSION,
        **device_headers(),
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(body) > max_body:
        body = json.dumps({**payload, "stack": "", "diagnostics": {"trimmed": True}}, ensure_ascii=False).encode("utf-8")[:max_body]
    try:
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            ok = 200 <= resp.status < 300
            return {"ok": ok, "sent": ok, "reason": "ok" if ok else "http_error"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {"ok": False, "sent": False, "reason": "offline"}


def _post(payload: Dict[str, Any]) -> bool:
    if not enabled():
        return False
    return bool(_post_to("/api/retrosyn/v1/node/report", payload).get("sent"))


def _send(payload: Dict[str, Any], queue_on_fail: bool, throttle: bool) -> Dict[str, Any]:
    if not enabled():
        return {"ok": False, "sent": False, "reason": "disabled"}
    fp = hashlib.sha256((device_code() + "|" + str(payload.get("kind")) + "|" + str(payload.get("message"))).encode("utf-8")).hexdigest()[:16]
    now = time.time()
    with _lock:
        if throttle and now - _recent.get(fp, 0.0) < THROTTLE_S:
            return {"ok": True, "sent": False, "reason": "throttled"}
        _recent[fp] = now
    ok = _post(payload)
    if not ok and queue_on_fail:
        _enqueue(payload)
    return {"ok": ok, "sent": ok, "reason": "ok" if ok else "queued"}


def report(kind: str, message: str, stack: str = "", extras: Optional[Dict[str, Any]] = None,
           queue_on_fail: bool = True, throttle: bool = True) -> Dict[str, Any]:
    payload = {
        "device_code": device_code(),
        "node_id": node_id(),
        "version": config.VERSION,
        "kind": str(kind or "error")[:24],
        "message": redact(message)[:1000],
        "stack": redact(stack)[:8000],
        "diagnostics": snapshot(),
        "extras": {str(k)[:40]: redact(v)[:300] for k, v in (extras or {}).items()},
        "ts": int(time.time()),
    }
    return _send(payload, queue_on_fail=queue_on_fail, throttle=throttle)


def flush_pending(limit: int = 5) -> Dict[str, Any]:
    """重试本地待发队列；成功即删除，过期丢弃。"""
    if not enabled():
        return {"ok": False, "sent": 0, "pending": pending_count(), "reason": "disabled"}
    sent = 0
    now = time.time()
    try:
        files = sorted(_queue_dir().glob("*.json"))
    except Exception:  # noqa: BLE001
        return {"ok": False, "sent": 0, "pending": 0}
    for path in files[:limit]:
        try:
            age = now - path.stat().st_mtime
            if age > QUEUE_TTL_S:
                path.unlink()
                continue
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                path.unlink()
                continue
            payload["device_code"] = device_code()
            payload["node_id"] = node_id()
            if _post(payload):
                path.unlink()
                sent += 1
            else:
                break
        except Exception:  # noqa: BLE001
            break
    return {"ok": True, "sent": sent, "pending": pending_count()}


def status() -> Dict[str, Any]:
    return {
        "enabled": enabled(),
        "presence_enabled": presence_enabled(),
        "device_code": device_code(),
        "reason": "" if enabled() else "异常明细自动上报已关闭（可在 Web 设置中开启）",
        "endpoint": cloud_sync.server().rstrip("/") + "/api/retrosyn/v1/node/report",
        "presence_endpoint": cloud_sync.server().rstrip("/") + "/api/retrosyn/v1/node/presence",
        "pending": pending_count(),
        "node_id": node_id(),
        "version": config.VERSION,
    }
