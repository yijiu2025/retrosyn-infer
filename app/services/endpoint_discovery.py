"""固定公开地址分发：从不变的 GitHub 地址拉取最新云端服务器地址。

设计要点：
- 配置文件只含公开地址（api_base / oauth_base / admin_base / notice），不含任何密钥。
- 多源按序尝试：GitHub Pages → GitHub raw → jsDelivr CDN；拉取结果缓存 5 分钟并落盘，
  离线时仍可用上一次成功配置或内置兜底地址。
- 只接受 http(s)://主机[:端口] 形式的源地址，拒绝路径、查询与凭据。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict

from app.services import store

ENDPOINT_URLS = [
    "https://yijiu2025.github.io/retrosyn/endpoint.json",
    "https://raw.githubusercontent.com/yijiu2025/retrosyn/main/endpoint.json",
    "https://cdn.jsdelivr.net/gh/yijiu2025/retrosyn@main/endpoint.json",
]
CACHE_TTL_S = 300.0
KV_CACHE = "cloud:endpoint_cache"

_lock = threading.RLock()
_last_fetch_at = 0.0
_last_result: Dict[str, Any] = {}


def normalize_origin(url: str) -> str:
    raw = str(url or "").strip().rstrip("/")
    p = urllib.parse.urlparse(raw)
    if p.scheme not in ("http", "https") or not p.netloc or p.username or p.password or p.path not in ("", "/") or p.query or p.fragment:
        raise ValueError("地址仅支持 http(s)://主机[:端口]")
    return f"{p.scheme}://{p.netloc}"


def cached() -> Dict[str, Any]:
    try:
        data = store.kv_get(KV_CACHE, {}) or {}
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def last_result() -> Dict[str, Any]:
    with _lock:
        return dict(_last_result)


def fetch(force: bool = False) -> Dict[str, Any]:
    """返回 {ok, config, source, fetched_at, updated_at, errors}。"""
    global _last_fetch_at, _last_result
    with _lock:
        now = time.time()
        if not force and _last_result and now - _last_fetch_at < CACHE_TTL_S:
            return dict(_last_result)
        errors = []
        for url in ENDPOINT_URLS:
            try:
                # 分钟级 query 绕过 GitHub Pages / raw 的 5 分钟 CDN 缓存，不影响内容语义
                target = url + ("?t=" + str(int(now // 60)) if "github.io" in url or "raw.githubusercontent.com" in url else "")
                req = urllib.request.Request(
                    target,
                    headers={"Accept": "application/json", "Cache-Control": "no-cache"},
                )
                with urllib.request.urlopen(req, timeout=6.0) as resp:
                    body = json.loads(resp.read().decode("utf-8", errors="replace"))
                if not isinstance(body, dict):
                    raise ValueError("配置不是 JSON 对象")
                release = body.get("release")
                cfg = {
                    "api_base": normalize_origin(body.get("api_base")),
                    "oauth_base": str(body.get("oauth_base") or "").strip(),
                    "admin_base": str(body.get("admin_base") or "").strip(),
                    "notice": str(body.get("notice") or "").strip(),
                    "updated_at": str(body.get("updated_at") or "").strip(),
                    "version": body.get("version", 1),
                    "release": release if isinstance(release, dict) else {},
                }
                result = {
                    "ok": True,
                    "config": cfg,
                    "source": url,
                    "fetched_at": now,
                    "updated_at": cfg["updated_at"],
                    "notice": cfg["notice"],
                    "release": cfg["release"],
                    "errors": errors,
                }
                _last_fetch_at = now
                _last_result = result
                try:
                    store.kv_set(KV_CACHE, cfg)
                except Exception:  # noqa: BLE001
                    pass
                return dict(result)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{url}: {type(exc).__name__}")
        cfg = cached()
        result = {
            "ok": bool(cfg.get("api_base")),
            "config": cfg,
            "source": "local_cache" if cfg.get("api_base") else "none",
            "fetched_at": _last_fetch_at,
            "updated_at": cfg.get("updated_at", ""),
            "notice": cfg.get("notice", ""),
            "release": cfg.get("release", {}) if isinstance(cfg.get("release"), dict) else {},
            "errors": errors,
        }
        _last_result = result
        _last_fetch_at = now
        return dict(result)
