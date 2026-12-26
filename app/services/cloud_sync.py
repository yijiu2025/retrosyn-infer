"""本地模型节点 ↔ RetroSyn 云端账号绑定与共享数据同步。

设计要点：
- 登录走服务端 OAuth 2.1 设备授权（RFC 8628，client_id=retrosyn）：
  本地节点展示 user_code，用户在服务器网页登录并确认授权，节点轮询拿到短期
  access_token + refresh_token；**不做任何会话换签**，也不碰管理后台会话。
- 令牌与云端快照只保存在本机 SQLite `kv`（与 provider_token / 管理密码同级），
  不写入浏览器，不打印日志；仅允许 http/https 服务器地址。
- 登录后自动同步：用户资料、积分账户、算力贡献总览；开启共享算力时自动签发
  并绑定归属该账号的节点令牌（nsk_…），使贡献与积分可被服务端真实记账。
- 未登录时：所有本地 /v1 推理照常可用，但不向云端上报贡献、不产生积分记录。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

from app.services import endpoint_discovery, event_log, runtime_config, store

DEFAULT_SERVER = "http://103.236.82.211:5005"
CLIENT_ID = "retrosyn"
SYNC_INTERVAL_S = 60.0
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"

_K = {
    "server": "cloud:server",
    "server_manual": "cloud:server_manual",
    "access": "cloud:access_token",
    "refresh": "cloud:refresh_token",
    "expires": "cloud:expires_at",
    "user": "cloud:user",
    "sync": "cloud:sync",
    "error": "cloud:last_error",
    "auto": "cloud:auto_sync",
    "node_id": "cloud:node_public_id",
    "node_token": "cloud:node_token",
}

_lock = threading.RLock()
_pending_devices: Dict[str, Dict[str, Any]] = {}
_started = False


def _kv(key: str, default: Any = None) -> Any:
    try:
        return store.kv_get(_K[key], default)
    except Exception:  # noqa: BLE001
        return default


def _set(key: str, value: Any) -> None:
    try:
        store.kv_set(_K[key], value)
    except Exception:  # noqa: BLE001
        pass


def _del(key: str) -> None:
    try:
        store.kv_delete(_K[key])
    except Exception:  # noqa: BLE001
        pass


def normalize_server(url: str) -> str:
    """仅允许 http/https 源地址（不含路径/查询/凭据），失败抛 ValueError。"""
    raw = str(url or "").strip().rstrip("/")
    if not raw:
        raw = DEFAULT_SERVER
    p = urllib.parse.urlparse(raw)
    if p.scheme not in ("http", "https") or not p.netloc or p.username or p.password or p.path not in ("", "/") or p.query or p.fragment:
        raise ValueError("服务器地址仅支持 http(s)://主机:端口，例如 " + DEFAULT_SERVER)
    return f"{p.scheme}://{p.netloc}"


def server() -> str:
    for candidate in (_kv("server"), endpoint_discovery.cached().get("api_base"), DEFAULT_SERVER):
        if candidate:
            try:
                return normalize_server(candidate)
            except ValueError:
                continue
    return DEFAULT_SERVER


def discover_endpoint(force: bool = False) -> Dict[str, Any]:
    """拉取固定公开地址中的最新云端地址；自动模式下同步切换并重建身份/节点绑定。"""
    res = endpoint_discovery.fetch(force=force)
    if not res["ok"] or _kv("server_manual"):
        return res
    try:
        new_base = normalize_server(res["config"]["api_base"])
    except ValueError:
        return res
    old_base = server()
    if new_base != old_base:
        _clear_session("云端服务器地址已自动更新，请重新登录")
        _set("server", new_base)
        cfg = runtime_config.all_values()
        if (cfg.get("provider_server") or "").rstrip("/") == old_base:
            managed = str(_kv("node_token") or "")
            if managed and str(cfg.get("provider_token") or "") == managed:
                runtime_config.set("provider_token", "")
                _del("node_token")
                _del("node_id")
            runtime_config.set("provider_server", new_base)
            from app.services import provider_agent

            provider_agent.agent.reload()
        event_log.log_event("info", "cloud", f"云端服务器地址已自动更新：{old_base} → {new_base}")
    elif not _kv("server"):
        _set("server", new_base)
    return res


def _request(
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    token: str = "",
    base: str = "",
    timeout: float = 10.0,
) -> Tuple[int, Dict[str, Any]]:
    url = (base or server()) + path
    headers: Dict[str, str] = {"Accept": "application/json"}
    data = None
    if method.upper() != "GET":
        data = json.dumps(payload or {}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            body = json.loads(raw) if raw else {}
            return resp.status, body if isinstance(body, dict) else {"data": body}
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
        try:
            body = json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001
            body = {"message": raw[:200]}
        return exc.code, body if isinstance(body, dict) else {"message": str(body)}
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return 0, {"message": f"无法连接服务器：{reason}"}
    except Exception as exc:  # noqa: BLE001
        return 0, {"message": f"{type(exc).__name__}: {exc}"}


def _unwrap(body: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(body, dict):
        return {}
    if body.get("code") == 200 and isinstance(body.get("data"), dict):
        return body["data"]
    return body


def _msg(body: Dict[str, Any]) -> str:
    if not isinstance(body, dict):
        return ""
    return str(body.get("message") or body.get("error_description") or body.get("error") or "")


def _set_error(msg: str) -> None:
    _set("error", str(msg or "")[:300])


def _save_tokens(data: Dict[str, Any], base: str) -> None:
    access = str(data.get("access_token") or "")
    if not access:
        raise ValueError("授权响应缺少 access_token")
    _set("server", base)
    _set("access", access)
    refresh = data.get("refresh_token")
    if refresh:
        _set("refresh", str(refresh))
    expires_in = float(data.get("expires_in") or 3600)
    _set("expires", time.time() + max(60.0, expires_in - 60.0))
    _set("error", "")


def _clear_session(reason: str = "") -> None:
    _del("access")
    _del("refresh")
    _del("expires")
    _del("user")
    _del("sync")
    _del("node_id")
    if reason:
        _set_error(reason)


def _refresh_if_needed() -> bool:
    token = _kv("access") or ""
    expires = float(_kv("expires") or 0)
    if token and (not expires or time.time() < expires):
        return True
    refresh = _kv("refresh") or ""
    if not refresh:
        if token:
            _clear_session("登录令牌已过期，请重新登录")
        return False
    code, body = _request(
        "POST",
        "/api/oauth2.1/token",
        {"grant_type": "refresh_token", "client_id": CLIENT_ID, "refresh_token": refresh},
        token="",
        timeout=10.0,
    )
    if code == 200 and body.get("access_token"):
        _save_tokens(body, server())
        event_log.log_event("info", "cloud", "云端登录令牌已自动续期")
        return True
    _clear_session("登录已失效，请重新登录")
    return False


def _api(path: str, payload: Optional[Dict[str, Any]] = None, method: str = "GET") -> Tuple[int, Dict[str, Any]]:
    if not _refresh_if_needed():
        return 401, {"message": "未登录或登录已失效"}
    return _request(method, path, payload, token=str(_kv("access") or ""), timeout=10.0)


def sync_now() -> Dict[str, Any]:
    """拉取用户资料、积分账户与算力贡献快照；网络异常不强制登出，401/403 才失效。"""
    if not (_kv("access") or ""):
        return status(sync=False)
    with _lock:
        code, me = _api("/api/retrosyn/v1/me")
        if code in (401, 403):
            _clear_session("云端登录已失效，请重新登录")
            return status(sync=False)
        if code != 200:
            _set_error(_msg(me) or f"同步失败 HTTP {code}")
            return status(sync=False)
        user = (_unwrap(me).get("user") or {})
        _set("user", user)

        credits: Dict[str, Any] = {}
        contribution: Dict[str, Any] = {}
        c_code, c_body = _api("/api/retrosyn/v1/credits")
        if c_code == 200:
            credits = _unwrap(c_body)
        elif c_code in (401, 403):
            _clear_session("云端登录已失效，请重新登录")
            return status(sync=False)
        else:
            _set_error("积分同步失败：" + (_msg(c_body) or f"HTTP {c_code}"))

        t_code, t_body = _api("/api/retrosyn/v1/contribution")
        if t_code == 200:
            contribution = _unwrap(t_body)
        elif t_code in (401, 403):
            _clear_session("云端登录已失效，请重新登录")
            return status(sync=False)
        else:
            _set_error("算力贡献同步失败：" + (_msg(t_body) or f"HTTP {t_code}"))

        snap = {
            "synced_at": time.time(),
            "credits": credits,
            "contribution": {
                "credits": contribution.get("credits", 0),
                "done_jobs": contribution.get("doneJobs", 0),
                "suspicious_jobs": contribution.get("suspiciousJobs", 0),
                "duration_ms": contribution.get("durationMs", 0),
                "online_providers": contribution.get("onlineProviders", 0),
                "shared_models": contribution.get("sharedModels", []),
                "providers": [
                    {
                        "publicId": p.get("publicId"),
                        "name": p.get("name"),
                        "status": p.get("status"),
                        "sharedEnabled": p.get("sharedEnabled"),
                        "lastHeartbeatAt": p.get("lastHeartbeatAt"),
                        "dailyUsed": p.get("dailyUsed"),
                        "dailyJobLimit": p.get("dailyJobLimit"),
                    }
                    for p in (contribution.get("providers") or [])
                ],
                "recent": (contribution.get("recent") or [])[:10],
            },
        }
        _set("sync", snap)
        _set("error", "")
        return status(sync=False)


def ensure_node_token(force: bool = False) -> Dict[str, Any]:
    """已登录且开启共享算力时，自动签发并绑定归属当前账号的节点令牌。"""
    if not (_kv("access") or ""):
        return {"ok": False, "reason": "not_logged_in"}
    cfg = runtime_config.all_values()
    if not force and not cfg.get("provider_enabled"):
        return {"ok": False, "reason": "provider_disabled"}
    base = server()
    if (cfg.get("provider_server") or "").rstrip("/") != base:
        return {"ok": False, "reason": "server_mismatch"}
    current_token = str(cfg.get("provider_token") or "")
    managed = str(_kv("node_token") or "")
    node_id = str(_kv("node_id") or "")
    if current_token and current_token != managed:
        return {"ok": True, "mode": "manual", "reason": "已手动配置节点令牌"}
    if current_token and managed and node_id:
        return {"ok": True, "mode": "managed", "node_public_id": node_id}

    # 自动签发节点令牌（明文仅返回一次），立刻写入本机配置并让 provider_agent 重连
    name = str(cfg.get("node_name") or "本机算力节点")[:100]
    code, body = _api("/api/retrosyn/v1/provider-nodes", {"name": name}, method="POST")
    if code != 200:
        msg = _msg(body) or f"签发节点令牌失败 HTTP {code}"
        _set_error(msg)
        return {"ok": False, "reason": "create_failed", "message": msg}
    data = _unwrap(body)
    plain = str(data.get("nodeToken") or "")
    if not plain:
        return {"ok": False, "reason": "empty_token", "message": "服务器未返回节点令牌"}
    runtime_config.set("provider_token", plain)
    runtime_config.set("provider_server", base)
    _set("node_token", plain)
    _set("node_id", str(data.get("publicId") or ""))
    # 开启共享时同步打开服务端的节点共享开关
    if cfg.get("provider_enabled"):
        pid = str(data.get("publicId") or "")
        if pid:
            _api(
                "/api/retrosyn/v1/provider-nodes/" + urllib.parse.quote(pid, safe=""),
                {"sharedEnabled": True, "idleOnly": bool(cfg.get("provider_idle_only", True))},
                method="PATCH",
            )
    from app.services import provider_agent

    provider_agent.agent.reload()
    event_log.log_event("info", "cloud", f"已自动绑定云端算力节点：{name}")
    return {"ok": True, "mode": "managed", "node_public_id": str(data.get("publicId") or "")}


def status(sync: bool = True, refresh_node: bool = False) -> Dict[str, Any]:
    cfg = runtime_config.all_values()
    token = str(_kv("access") or "")
    logged_in = bool(token)
    if logged_in and sync:
        return sync_now()
    snap = _kv("sync") or {}
    node_id = str(_kv("node_id") or "")
    managed = str(_kv("node_token") or "")
    current_token = str(cfg.get("provider_token") or "")
    provider_bound = bool(current_token) and (current_token != managed or bool(node_id))
    ep = endpoint_discovery.last_result()
    return {
        "ok": True,
        "logged_in": logged_in,
        "server": server(),
        "default_server": DEFAULT_SERVER,
        "endpoint": {
            "auto": not bool(_kv("server_manual")),
            "source": ep.get("source") or "local_cache",
            "urls": endpoint_discovery.ENDPOINT_URLS,
            "fetched_at": ep.get("fetched_at") or 0,
            "updated_at": (ep.get("config") or {}).get("updated_at") or "",
            "notice": (ep.get("config") or {}).get("notice") or "",
        },
        "client_id": CLIENT_ID,
        "user": _kv("user") or {},
        "credits": snap.get("credits") or {},
        "contribution": snap.get("contribution") or {},
        "synced_at": snap.get("synced_at") or 0,
        "last_error": _kv("error") or "",
        "auto_sync": bool(_kv("auto", True)),
        "node_public_id": node_id,
        "provider_bound": provider_bound,
        "provider_bound_mode": ("managed" if managed and current_token == managed else ("manual" if current_token else "none")),
        "provider_enabled": bool(cfg.get("provider_enabled")),
        "node_name": cfg.get("node_name") or "",
        "local_only_notice": "未登录云端账号：本地推理可正常使用，但算力贡献、积分与节点数据无法记录到云端",
    }


def set_server(url: str) -> Dict[str, Any]:
    base = normalize_server(url)
    _set("server_manual", True)
    if base != server():
        # 换服务器等于换身份源：清掉旧令牌与节点绑定，避免误把令牌发错地址
        _clear_session("服务器地址已变更，请重新登录")
        _set("server", base)
    return status(sync=False)


def use_auto_server() -> Dict[str, Any]:
    _del("server_manual")
    discover_endpoint(force=True)
    return status(sync=False)


def start_device_auth(url: str = "") -> Dict[str, Any]:
    base = normalize_server(url or server())
    code, body = _request("POST", "/api/oauth2.1/device_authorization", {"client_id": CLIENT_ID}, base=base, timeout=10.0)
    if code != 200 or not body.get("device_code"):
        raise RuntimeError(_msg(body) or f"发起设备授权失败 HTTP {code}")
    device_code = str(body["device_code"])
    user_code = str(body["user_code"])
    interval = max(2.0, float(body.get("interval") or 5))
    expires_in = float(body.get("expires_in") or 600)
    with _lock:
        now = time.time()
        for k, v in list(_pending_devices.items()):
            if v["expires_at"] < now:
                _pending_devices.pop(k, None)
        _pending_devices[device_code] = {
            "server": base,
            "user_code": user_code,
            "interval": interval,
            "expires_at": now + expires_in,
        }
    # 服务端 ISSUER 默认可能是 localhost，这里按用户配置的真实服务器地址生成可访问链接
    verify = base + "/api/oauth2.1/device?user_code=" + urllib.parse.quote(user_code)
    return {
        "ok": True,
        "device_code": device_code,
        "user_code": user_code,
        "verification_uri": verify,
        "verification_uri_complete": verify,
        "expires_in": int(expires_in),
        "interval": int(interval),
        "server": base,
    }


def poll_device_auth(device_code: str) -> Dict[str, Any]:
    with _lock:
        entry = _pending_devices.get(str(device_code or ""))
    if not entry:
        return {"ok": False, "status": "expired", "message": "授权已过期，请重新发起登录"}
    if entry["expires_at"] < time.time():
        with _lock:
            _pending_devices.pop(device_code, None)
        return {"ok": False, "status": "expired", "message": "授权已过期，请重新发起登录"}
    code, body = _request(
        "POST",
        "/api/oauth2.1/device/token",
        {"grant_type": DEVICE_GRANT, "device_code": device_code, "client_id": CLIENT_ID},
        base=entry["server"],
        timeout=10.0,
    )
    err = str(body.get("error") or "")
    if err == "authorization_pending":
        return {"ok": True, "status": "pending"}
    if err == "slow_down":
        return {"ok": True, "status": "slow_down", "interval": int(entry["interval"] + 5)}
    if err:
        with _lock:
            _pending_devices.pop(device_code, None)
        return {"ok": False, "status": err, "message": _msg(body) or "授权失败，请重新登录"}
    if code != 200 or not body.get("access_token"):
        return {"ok": False, "status": "error", "message": _msg(body) or f"获取令牌失败 HTTP {code}"}

    _save_tokens(body, entry["server"])
    with _lock:
        _pending_devices.pop(device_code, None)
    status(sync=True)
    node = ensure_node_token()
    event_log.log_event("info", "cloud", "已登录云端账号并同步共享数据")
    out = status(sync=False)
    out["node_binding"] = node
    return {"ok": True, "status": "authorized", **out}


def adopt_tokens(access_token: str, refresh_token: str = "", expires_in: Any = 0, url: str = "") -> Dict[str, Any]:
    """接收通用 oauth21 登录界面下发的 OAuth 2.1 令牌，验证后同步共享数据。

    登录 UI 完全复用 oauth-web/oauth21（本地同源 iframe），这里只负责在服务端
    校验令牌有效性、持久化并绑定算力节点，不自行实现任何登录表单或密码校验。
    """
    access = str(access_token or "").strip()
    if not access:
        raise RuntimeError("登录响应缺少 accessToken")
    base = normalize_server(url or server())
    # 先向目标服务器验证令牌，避免把无效/错服务器令牌写入本机
    code, body = _request("GET", "/api/retrosyn/v1/me", token=access, base=base, timeout=12.0)
    if code != 200:
        raise RuntimeError(_msg(body) or f"云端令牌校验失败 HTTP {code}")
    try:
        expires = float(expires_in or 0)
    except (TypeError, ValueError):
        expires = 0.0
    _save_tokens(
        {
            "access_token": access,
            "refresh_token": refresh_token,
            "expires_in": expires or 3600,
        },
        base,
    )
    status(sync=True)
    node = ensure_node_token()
    event_log.log_event("info", "cloud", "已通过通用 oauth21 登录界面接入云端并同步共享数据")
    out = status(sync=False)
    out["node_binding"] = node
    return {"ok": True, "status": "authorized", **out}


def logout(revoke: bool = True) -> Dict[str, Any]:
    access = str(_kv("access") or "")
    refresh = str(_kv("refresh") or "")
    base = server()
    if revoke and access:
        _request("POST", "/api/oauth2.1/revoke", {"token": refresh or access, "client_id": CLIENT_ID}, base=base, timeout=6.0)
    managed = str(_kv("node_token") or "")
    current = str(runtime_config.get("provider_token") or "")
    _clear_session("")
    if managed and current == managed and runtime_config.get("provider_enabled"):
        # 登出后不再让节点以该账号身份接单计费/记贡献
        runtime_config.set("provider_token", "")
        runtime_config.set("provider_enabled", False)
        from app.services import provider_agent

        provider_agent.agent.reload()
    event_log.log_event("info", "cloud", "已退出云端账号，切换为仅本地模式")
    return status(sync=False)


def set_auto_sync(enabled: bool) -> Dict[str, Any]:
    _set("auto", bool(enabled))
    return status(sync=False)


def start() -> None:
    """网关启动时拉起后台同步线程（已登录且开启自动同步时每 60s 同步一次）。"""
    global _started
    with _lock:
        if _started:
            return
        _started = True

    def _once() -> None:
        if not (_kv("access") or "") or not _kv("auto", True):
            return
        try:
            sync_now()
            if runtime_config.get("provider_enabled"):
                ensure_node_token()
        except Exception as exc:  # noqa: BLE001
            _set_error(f"自动同步异常：{type(exc).__name__}: {exc}")

    def _loop() -> None:
        while True:
            time.sleep(SYNC_INTERVAL_S)
            try:
                _once()
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=_loop, name="gateway-cloud-sync", daemon=True).start()

    def _endpoint_loop() -> None:
        discover_endpoint(force=True)
        while True:
            time.sleep(300.0)
            try:
                discover_endpoint(force=False)
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=_endpoint_loop, name="gateway-endpoint-discovery", daemon=True).start()
