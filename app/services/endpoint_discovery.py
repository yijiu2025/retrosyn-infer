"""固定公开地址分发：从不变的 GitHub 地址拉取最新云端服务器地址。

设计要点：
- 配置文件只含公开地址（api_base / oauth_base / admin_base / notice），不含任何密钥。
- 多源按序尝试：GitHub Pages → GitHub raw → jsDelivr CDN；拉取结果缓存 5 分钟并落盘，
  离线时仍可用上一次成功配置或内置兜底地址。
- 只接受 http(s)://主机[:端口] 形式的源地址，拒绝路径、查询与凭据。
- 网络请求不与读缓存共用一把锁：管理后台等页面用 `snapshot()` 立即拿到当前配置，
  过期时由后台线程刷新，不会因为外网慢/断网把页面拖住十几秒。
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
#: 单源 HTTP 超时：三个源串行最坏约 3×3.5s ≈ 10.5s，低于管理后台前端 12s 默认请求超时
HTTP_TIMEOUT_S = 3.5
KV_CACHE = "cloud:endpoint_cache"

_lock = threading.RLock()
#: 仅网络抓取使用；`last_result()` / `cached()` / `snapshot()` 读取时绝不等待它
_net_lock = threading.Lock()
_last_fetch_at = 0.0
_last_result: Dict[str, Any] = {}
_async_running = False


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


def _result_from_cache(errors: list) -> Dict[str, Any]:
    cfg = cached()
    return {
        "ok": bool(cfg.get("api_base")),
        "config": cfg,
        "source": "local_cache" if cfg.get("api_base") else "none",
        "fetched_at": _last_fetch_at,
        "updated_at": cfg.get("updated_at", ""),
        "notice": cfg.get("notice", ""),
        "release": cfg.get("release", {}) if isinstance(cfg.get("release"), dict) else {},
        "errors": list(errors),
    }


def _kick_refresh() -> None:
    """后台线程刷新一次（同一时刻最多一个），调用方不等待结果。"""
    global _async_running
    with _lock:
        if _async_running or _net_lock.locked():
            # 已有线程在抓取：不必再起一个，等它写回缓存即可
            return
        _async_running = True

    def _run() -> None:
        global _async_running
        try:
            fetch(force=False)
        except Exception:  # noqa: BLE001
            pass
        finally:
            with _lock:
                _async_running = False

    threading.Thread(target=_run, name="endpoint-refresh", daemon=True).start()


def snapshot() -> Dict[str, Any]:
    """非阻塞读取：立即返回当前已知配置，缺失/过期时后台刷新（不等待网络）。

    用于管理后台等页面展示：离线最坏情况下也不会阻塞请求线程。
    """
    now = time.time()
    with _lock:
        fresh = bool(_last_result) and (now - _last_fetch_at) < CACHE_TTL_S
        base = dict(_last_result) if _last_result else None
    if fresh and base is not None:
        return base
    if base is None:
        base = _result_from_cache([])
    _kick_refresh()
    return base


def fetch(force: bool = False) -> Dict[str, Any]:
    """返回 {ok, config, source, fetched_at, updated_at, errors}。

    `force=True` 时同步拉取网络（用户主动刷新地址）；默认按 TTL 复用内存结果。
    网络 I/O 只在 `_net_lock` 内进行，不持有 `_lock`，因此读缓存的接口不会被慢网络阻塞。
    """
    global _last_fetch_at, _last_result
    now = time.time()
    with _lock:
        if not force and _last_result and now - _last_fetch_at < CACHE_TTL_S:
            return dict(_last_result)
    with _net_lock:
        now = time.time()
        with _lock:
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
                with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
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
                with _lock:
                    _last_fetch_at = time.time()
                    _last_result = result
                try:
                    store.kv_set(KV_CACHE, cfg)
                except Exception:  # noqa: BLE001
                    pass
                return dict(result)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{url}: {type(exc).__name__}")
        result = _result_from_cache(errors)
        with _lock:
            _last_result = result
            # 失败也记时间：离线时 5 分钟内不再重复重试，避免每次请求都卡十几秒
            _last_fetch_at = time.time()
        return dict(result)
