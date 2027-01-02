"""本地模型节点 ↔ RetroSyn 云端账号绑定与共享数据同步。

设计要点：
- 登录复用通用 OAuth 2.1 登录界面（oauth-web/oauth21，本地同源 iframe），
  登录成功后由页面 postMessage 下发凭据：
  · JWT 模式：access_token + refresh_token → 直接 Bearer 调用云端业务接口；
  · Session 模式（生产默认）：session_token → 本地网关按框架正规链路调用
    `/api/auth/v1/bind-session` 换取 sid/sid_r/device_id Cookie，之后以 Cookie
    调用云端业务接口。两种模式都**不做会话换签**，也不碰管理后台会话。
- 凭据与云端快照只保存在本机 SQLite `kv`（与 provider_token / 管理密码同级），
  不写入浏览器，不打印日志；仅允许 http/https 服务器地址。
- 登录与未登录都支持算力共享：
  · 已登录：自动签发并绑定归属该账号的节点令牌（nsk_…），贡献与积分计入当前账号；
  · 未登录：自动申请匿名算力令牌（只提供算力，不归属任何用户、不计积分）。
- **节点令牌一律由流程自动签发**，界面不展示、不提供手动填写入口，后端也拒绝任何
  手动写入（PUT /admin/api/settings 的 provider_token 一律忽略）。关闭共享算力或
  退出登录会撤销令牌；重新登录会换发托管令牌（贡献从此计入账号）。
- 未登录时：本地 /v1 推理照常可用；允许只上报「有这样一个节点存在」（匿名存在计数），
  也可提供共享算力，但不产生用户归属、积分或具体用户记录。
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

from app.services import endpoint_discovery, event_log, runtime_config, store

DEFAULT_SERVER = "http://103.236.82.211:5005"
CLIENT_ID = "model-retrosyn"
# 登录来源标记：随所有出站请求发送，云端 bind-session 据此区分网页端与本地模型服务登录
LOGIN_CLIENT = "model-service"
# 模型管理后台登录来源：管理后台里的云端登录（/auth/mini-login 内嵌 oauth21）记为 model-admin，
# 与用户前端登录（web）、本地模型服务普通出站请求（model-service）区分，设备列表显示「模型服务后台」
ADMIN_LOGIN_CLIENT = "model-admin"
SYNC_INTERVAL_S = 60.0

_K = {
    "server": "cloud:server",
    "server_manual": "cloud:server_manual",
    "access": "cloud:access_token",
    "refresh": "cloud:refresh_token",
    "expires": "cloud:expires_at",
    "cookie": "cloud:session_cookie",
    "device_id": "cloud:device_id",
    "ua": "cloud:user_agent",
    "user": "cloud:user",
    "sync": "cloud:sync",
    "error": "cloud:last_error",
    "auto": "cloud:auto_sync",
    "node_id": "cloud:node_public_id",
    "node_token": "cloud:node_token",
    "provider_follow": "cloud:provider_server_follow",
    "anon_token": "cloud:anonymous_node_token",
    "device_owner": "cloud:device_owner",
    "my_devices": "cloud:my_devices",
}

_log = logging.getLogger(__name__)
_lock = threading.RLock()
_started = False


def _kv(key: str, default: Any = None) -> Any:
    try:
        return store.kv_get(_K[key], default)
    except Exception as exc:  # noqa: BLE001
        _log.warning("读取云端配置失败 %s: %s", key, exc)
        return default


def _set(key: str, value: Any) -> None:
    try:
        store.kv_set(_K[key], value)
    except Exception as exc:  # noqa: BLE001
        _log.warning("写入云端配置失败 %s: %s", key, exc)


def _del(key: str) -> None:
    try:
        store.kv_delete(_K[key])
    except Exception as exc:  # noqa: BLE001
        _log.warning("删除云端配置失败 %s: %s", key, exc)


def _sync_provider_server(base: str) -> None:
    """跟随云端地址时，让出站代理的后台地址与云端地址保持单一来源。"""
    if not _kv("provider_follow", True):
        return
    try:
        if str(runtime_config.get("provider_server") or "").rstrip("/") != base:
            runtime_config.set("provider_server", base)
            from app.services import provider_agent

            provider_agent.agent.reload()
    except Exception as exc:  # noqa: BLE001
        _log.warning("同步共享算力后台地址失败: %s", exc)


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
        if runtime_config.get("provider_enabled"):
            try:
                disable_node_sharing(base=old_base)
            except Exception as exc:  # noqa: BLE001
                _log.warning("切换服务器时关闭旧节点共享失败: %s", exc)
        _clear_session("云端服务器地址已自动更新，请重新登录")
        _set("server", new_base)
        _sync_provider_server(new_base)
        event_log.log_event("info", "cloud", f"云端服务器地址已自动更新：{old_base} → {new_base}")
    elif not _kv("server"):
        _set("server", new_base)
        _sync_provider_server(new_base)
    return res


def _has_credential() -> bool:
    return bool(_kv("access") or _kv("cookie"))


def _request(
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    token: str = "",
    base: str = "",
    timeout: float = 10.0,
    cookie: str = "",
    device_id: str = "",
    origin: str = "",
    ua: str = "",
    client: str = "",
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, Any]]:
    url = normalize_server(base or server()) + path
    req_headers: Dict[str, str] = {
        "Accept": "application/json",
        "X-RetroSyn-Client": (client or LOGIN_CLIENT),
    }
    if headers:
        req_headers.update(headers)
    try:
        from app.services import diagnostics
        req_headers.setdefault("X-RetroSyn-Device-Code", diagnostics.device_code())
    except Exception:  # noqa: BLE001
        pass
    data = None
    if method.upper() != "GET":
        data = json.dumps(payload or {}).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    if token:
        req_headers["Authorization"] = "Bearer " + token
    if cookie:
        req_headers["Cookie"] = cookie
    if device_id:
        req_headers["x-device-id"] = device_id
    if origin:
        req_headers["Origin"] = origin
        req_headers["Referer"] = origin + "/auth/"
    if ua:
        req_headers["User-Agent"] = ua
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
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


def _is_missing_route(code: int, body: Any) -> bool:
    """云端尚未升级到当前版本：Fastify 默认 404 文案 "Route ... not found"。"""
    if code != 404:
        return False
    text = str((body or {}).get("message") or "") if isinstance(body, dict) else ""
    return ("not found" in text.lower()) or ("404" in text)


def cloud_node_name() -> str:
    """节点名称由系统统一分配（固定为「主机名」），不再提供自定义入口。"""
    return (socket.gethostname() or "本机算力节点").strip()[:100]


def _device_code() -> str:
    try:
        from app.services import diagnostics
        return diagnostics.device_code()
    except Exception:  # noqa: BLE001
        return ""


def _apply_node_token(plain: str, public_id: str, base: str) -> None:
    """把签发的节点令牌写入本机配置并让出站代理重连（单一入口，避免各处重复）。"""
    runtime_config.set("provider_token", plain)
    runtime_config.set("provider_server", base)
    _set("node_token", plain)
    if public_id:
        _set("node_id", public_id)
    from app.services import provider_agent

    provider_agent.agent.reload()


def ensure_signed_in_node() -> Dict[str, Any]:
    """已登录但尚无节点 ID 时补一次自动签发（兼容旧版本登录态，不要求先开启共享算力）。"""
    if not _has_credential():
        return {"ok": False, "reason": "not_logged_in"}
    if str(_kv("node_id") or "") and str(_kv("node_token") or ""):
        return {"ok": True, "mode": "managed", "node_public_id": str(_kv("node_id") or "")}
    node = ensure_node_token(force=True)
    if not node.get("ok"):
        reg = register_local_device()
        if reg.get("ok") and str(_kv("node_id") or ""):
            node = {"ok": True, "mode": "managed", "node_public_id": str(_kv("node_id") or "")}
    return node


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


def _bind_session(
    session_token: str, base: str, ua: str = "", device_id: str = "", client: str = ""
) -> Dict[str, Any]:
    """Prod Session 模式：用 oauth21 下发的临时 session_token 换正式会话 Cookie。

    与父应用（retroweb / firewall / scaffold）完全一致：调用框架
    `/api/auth/v1/bind-session`，由 origin-guard 的同源规则放行（本请求由本地
    网关以云端自身 Origin 发出），拿到 sid/sid_r/device_id Cookie 后保存在本机。
    """
    token = str(session_token or "").strip()
    if not token:
        raise RuntimeError("登录响应缺少 session_token")
    url = base + "/api/auth/v1/bind-session"
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Origin": base,
        "Referer": base + "/auth/",
    }
    if ua:
        headers["User-Agent"] = ua
    if device_id:
        headers["x-device-id"] = device_id
    # 登录来源显式标记：云端 bind-session 据此把本次登录记为对应来源（缺省 model-service，
    # 管理后台登录传 model-admin），与网页端登录（web）区分开；设备码头同时保留（云端兜底用）。
    headers["X-RetroSyn-Client"] = (client or LOGIN_CLIENT)
    try:
        from app.services import diagnostics
        headers.update(diagnostics.device_headers())
    except Exception:  # noqa: BLE001
        pass
    req = urllib.request.Request(
        url,
        data=json.dumps({"session_token": token}).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12.0) as resp:
            status_code = resp.status
            raw = resp.read().decode("utf-8", errors="replace")
            set_cookies = resp.headers.get_all("Set-Cookie") or []
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001
            body = {}
        raise RuntimeError(_msg(body) or f"绑定云端会话失败 HTTP {exc.code}") from exc
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise RuntimeError(f"无法连接云端服务器：{reason}") from exc
    try:
        body = json.loads(raw) if raw else {}
    except Exception:  # noqa: BLE001
        body = {}
    if status_code != 200 or body.get("code") not in (None, 0, 200):
        raise RuntimeError(_msg(body) or f"绑定云端会话失败 HTTP {status_code}")
    pairs: Dict[str, str] = {}
    for line in set_cookies:
        first = str(line).split(";", 1)[0].strip()
        if "=" in first:
            k, v = first.split("=", 1)
            k = k.strip()
            if k in ("sid", "sid_r", "device_id") or k.startswith("sid_"):
                pairs[k] = v.strip()
    cookie = "; ".join(f"{k}={v}" for k, v in pairs.items())
    if not any(k == "sid" or k.startswith("sid_") for k in pairs):
        raise RuntimeError("云端未下发会话 Cookie，请确认服务器登录配置")
    _set("server", base)
    _set("access", "")
    _set("refresh", "")
    _set("expires", 0)
    _set("cookie", cookie)
    _set("ua", ua)
    _set("device_id", pairs.get("device_id") or device_id)
    _set("error", "")
    return _unwrap(body)


def _clear_session(reason: str = "") -> None:
    """清空登录会话凭据。

    只清账号会话相关的键；**永久设备身份**（`node_id`）与已签发的节点令牌不清，
    保证同一台设备在登录 / 登出 / 会话过期后 publicId 始终不变。
    """
    _del("access")
    _del("refresh")
    _del("expires")
    _del("cookie")
    _del("device_id")
    _del("ua")
    _del("user")
    _del("sync")
    _del("device_owner")
    _del("my_devices")
    if reason:
        _set_error(reason)


def _refresh_if_needed() -> bool:
    token = _kv("access") or ""
    cookie = _kv("cookie") or ""
    if cookie and not token:
        return True  # Session Cookie 由云端维持有效期；失效时由业务接口 401 触发重新登录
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


def _api(
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    method: str = "GET",
    *,
    base: str = "",
) -> Tuple[int, Dict[str, Any]]:
    if not _has_credential() or not _refresh_if_needed():
        return 401, {"message": "未登录或登录已失效"}
    # sid_r 的 path 收窄在刷新端点，业务接口只应携带 sid / sid_<app> / device_id；
    # 浏览器不会在业务请求里发送 sid_r，Python 客户端也必须遵循同样的最小暴露面。
    cookie = "; ".join(
        part for part in str(_kv("cookie") or "").split(";")
        if part.strip() and not part.strip().startswith("sid_r=")
    )
    return _request(
        method,
        path,
        payload,
        token=str(_kv("access") or ""),
        cookie=cookie,
        device_id=str(_kv("device_id") or ""),
        ua=str(_kv("ua") or ""),
        base=base,
        timeout=10.0,
    )


def sync_now() -> Dict[str, Any]:
    """拉取用户资料、积分账户与算力贡献快照；网络异常不强制登出，401/403 才失效。"""
    if not _has_credential():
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
        my_devices: Any = []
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

        d_code, d_body = _api("/api/retrosyn/v1/my-devices")
        if d_code == 200:
            _data = _unwrap(d_body)
            my_devices = _data.get("items") or _data.get("devices") or []
        elif d_code in (401, 403):
            _clear_session("云端登录已失效，请重新登录")
            return status(sync=False)
        elif not _is_missing_route(d_code, d_body):
            _set_error("模型设备同步失败：" + (_msg(d_body) or f"HTTP {d_code}"))

        snap = {
            "synced_at": time.time(),
            "credits": credits,
            "my_devices": my_devices if isinstance(my_devices, list) else [],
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
        _set("my_devices", snap["my_devices"])
        try:
            from app.services import diagnostics
            my_code = diagnostics.device_code()
        except Exception:  # noqa: BLE001
            my_code = ""
        for item in snap["my_devices"]:
            if not isinstance(item, dict):
                continue
            if my_code and (item.get("deviceCode") == my_code or item.get("device_code") == my_code):
                _set("device_owner", {
                    "public_id": str(item.get("publicId") or ""),
                    "name": str(item.get("name") or ""),
                    "registered": True,
                    "direct_enabled": bool(item.get("directEnabled")),
                    "base_url": str(item.get("baseUrl") or ""),
                })
                break
        return status(sync=False)


def ensure_anonymous_node_token(force: bool = False) -> Dict[str, Any]:
    """未登录时申请匿名算力令牌：只提供算力，不归属任何用户、不计积分。

    登录与未登录都支持算力共享；登录后由 ensure_node_token() 换发归属账号的
    托管令牌，贡献与积分计入当前账号（登录本身不要求先关闭共享）。
    force=True：忽略本地已有令牌并向服务端重新申请（旧令牌被撤销/失效时自动修复）。
    """
    from app.services import diagnostics

    if _has_credential():
        return {"ok": False, "reason": "logged_in"}
    current = str(runtime_config.get("provider_token") or "").strip()
    anon = str(_kv("anon_token") or "").strip()
    if current and not force:
        return {"ok": True, "mode": "anonymous" if current == anon else "manual"}
    base = server()
    payload = {
        "device_code": diagnostics.device_code(),
        "node_id": diagnostics.node_id(),
        "node_name": cloud_node_name(),
    }
    code, body = _request(
        "POST", "/api/retrosyn/v1/node/anonymous-token", payload,
        base=base, timeout=10.0, headers=diagnostics.device_headers(),
    )
    if code != 200:
        return {"ok": False, "reason": "create_failed", "message": _msg(body) or f"HTTP {code}"}
    data = _unwrap(body)
    plain = str(data.get("nodeToken") or "")
    if not plain:
        return {"ok": False, "reason": "empty_token", "message": "服务器未返回匿名算力令牌"}
    runtime_config.set("provider_token", plain)
    runtime_config.set("provider_server", base)
    _set("anon_token", plain)
    public_id = str(data.get("public_id") or "")
    if public_id:
        # 匿名共享同样是该设备的固定身份：记录节点 ID，登录后原地升级为托管行（publicId 不变）
        _set("node_id", public_id)
    from app.services import provider_agent

    provider_agent.agent.reload()
    event_log.log_event("info", "cloud", "已启用匿名算力节点（不登录、不归属用户、不计积分）")
    return {"ok": True, "mode": "anonymous", "public_id": public_id}


def _enable_shared_on_server(public_id: str, cfg: Dict[str, Any]) -> None:
    """开启共享时把服务端节点的 sharedEnabled 打开（按固定 publicId）。"""
    if not public_id:
        return
    _api(
        "/api/retrosyn/v1/provider-nodes/" + urllib.parse.quote(public_id, safe=""),
        {
            "sharedEnabled": True,
            "idleOnly": bool(cfg.get("provider_idle_only", True)),
            "maxConcurrency": int(cfg.get("provider_max_concurrency") or 1),
        },
        method="PATCH",
    )


def ensure_node_token(force: bool = False) -> Dict[str, Any]:
    """已登录且开启共享算力时，自动签发并绑定归属当前账号的节点令牌。

    - 已有旧版手动令牌：登录后以账号签发的托管令牌为准直接替换（手动令牌不再保留）。
    - 已有匿名令牌（未登录时共享）：登录后换发托管令牌，贡献从此计入当前账号。
    - 未登录时共享算力由 ensure_anonymous_node_token() 负责（不归属、不计积分）。
    """
    if not _has_credential():
        return {"ok": False, "reason": "not_logged_in"}
    cfg = runtime_config.all_values()
    if not force and not cfg.get("provider_enabled"):
        return {"ok": False, "reason": "provider_disabled"}
    base = server()
    if (cfg.get("provider_server") or "").rstrip("/") != base:
        return {
            "ok": False,
            "reason": "server_mismatch",
            "message": "共享算力后台地址与云端账号地址不一致，请在「算力共享」页恢复「跟随云端地址」后重试",
        }
    current_token = str(cfg.get("provider_token") or "")
    managed = str(_kv("node_token") or "")
    node_id = str(_kv("node_id") or "")
    # 节点令牌只由登录流程自动签发：若本地残留与托管令牌不一致的令牌（旧版手动填写），
    # 以登录态签发的托管令牌为准覆盖，不接受任何手动令牌。
    if current_token and current_token == managed and node_id and not force:
        return {"ok": True, "mode": "managed", "node_public_id": node_id}

    # 设备身份固定：后端按永久设备码幂等复用同一行（publicId 永不变），
    # 统一走 /my-devices/register：同设备码已有匿名/托管行则原地复用或升级，不再另建新节点。
    reg = register_local_device()
    if reg.get("ok") and str(_kv("node_id") or "") and str(_kv("node_token") or ""):
        public_id = str(_kv("node_id") or "")
        return {"ok": True, "mode": "managed", "node_public_id": public_id}

    # 仅当云端不支持设备登记接口（旧版本）时，才退回 POST /provider-nodes。
    # 自动签发节点令牌（明文仅返回一次），立刻写入本机配置并让 provider_agent 重连
    name = cloud_node_name()
    code, body = _api("/api/retrosyn/v1/provider-nodes", {"name": name, "device_code": _device_code()}, method="POST")
    if code != 200:
        if _is_missing_route(code, body):
            _set_error("")
            return {"ok": False, "reason": "unsupported", "message": "当前云端暂不支持自动签发节点，已跳过（不影响本地推理）"}
        msg = _msg(body) or f"签发节点令牌失败 HTTP {code}"
        _set_error(msg)
        return {"ok": False, "reason": "create_failed", "message": msg}
    data = _unwrap(body)
    plain = str(data.get("nodeToken") or "")
    if not plain:
        return {"ok": False, "reason": "empty_token", "message": "服务器未返回节点令牌"}
    public_id = str(data.get("publicId") or "")
    _apply_node_token(plain, public_id, base)
    # 开启共享时同步打开服务端的节点共享开关
    if cfg.get("provider_enabled") and public_id:
        _enable_shared_on_server(public_id, cfg)
    event_log.log_event("info", "cloud", f"已自动绑定云端算力节点：{name}")
    return {"ok": True, "mode": "managed", "node_public_id": public_id}


def register_local_device() -> Dict[str, Any]:
    """本地登录云端账号后，凭已登录会话自动把本机设备登记到该账号名下。

    同一个账号两边都登录，归属直接由登录态确定，不需要绑定码或认领。
    以永久设备码为幂等键，重复登录只更新归属元数据，不产生重复设备。
    """
    from app.services import diagnostics

    if not _has_credential():
        return {"ok": False, "reason": "not_logged_in", "message": "请先在「云端账号」通过通用 oauth21 登录"}
    payload = {"device_code": diagnostics.device_code(), "name": cloud_node_name()}
    code, body = _api("/api/retrosyn/v1/my-devices/register", payload, method="POST")
    if code != 200:
        if _is_missing_route(code, body):
            # 云端尚未升级（无该路由）：不影响登录与本地推理，只是设备列表暂不可用
            _set_error("")
            return {"ok": False, "reason": "unsupported", "message": "当前云端暂不支持本机设备自动登记，已跳过"}
        msg = _msg(body) or f"登记本机设备失败 HTTP {code}"
        _set_error(msg)
        return {"ok": False, "reason": "register_failed", "message": msg}
    data = _unwrap(body)
    device = data.get("device") or {}
    _set("device_owner", {
        "public_id": str(device.get("publicId") or ""),
        "name": str(device.get("name") or payload["name"]),
        "registered": True,
        "direct_enabled": bool(device.get("directEnabled")),
        "base_url": str(device.get("baseUrl") or ""),
    })
    token = str(data.get("nodeToken") or "")
    public_id = str(device.get("publicId") or "")
    if token:
        # 登录流程自动签发并绑定节点令牌（不接受手动填写，直接以本次签发的托管令牌为准）
        _apply_node_token(token, public_id, server())
    # 登录后按设备固定身份恢复共享：若本机仍开启共享算力，把服务端 sharedEnabled 打开
    # （退出/关闭共享时服务端开关被清掉，重新登录复用同一 publicId 需重新打开）
    cfg = runtime_config.all_values()
    if public_id and cfg.get("provider_enabled") and token:
        _enable_shared_on_server(public_id, cfg)
    event_log.log_event("info", "cloud", f"本机模型设备已自动归属当前云端账号：{payload['name']}")
    return {"ok": True, "device": device, "public_id": public_id}


def refresh_my_devices() -> Dict[str, Any]:
    """刷新当前账号下的模型设备列表与本机设备归属状态。"""
    if not _has_credential():
        return status(sync=False)
    code, body = _api("/api/retrosyn/v1/my-devices")
    if code != 200:
        return status(sync=False)
    data = _unwrap(body)
    devices = data.get("items") or data.get("devices") or []
    if isinstance(devices, list):
        _set("my_devices", devices)
        try:
            from app.services import diagnostics
            my_code = diagnostics.device_code()
        except Exception:  # noqa: BLE001
            my_code = ""
        for item in devices:
            if not isinstance(item, dict):
                continue
            if my_code and (item.get("deviceCode") == my_code or item.get("device_code") == my_code):
                _set("device_owner", {
                    "public_id": str(item.get("publicId") or ""),
                    "name": str(item.get("name") or ""),
                    "registered": True,
                    "direct_enabled": bool(item.get("directEnabled")),
                    "base_url": str(item.get("baseUrl") or ""),
                })
                break
    return status(sync=False)


def status(sync: bool = True, refresh_node: bool = False) -> Dict[str, Any]:
    cfg = runtime_config.all_values()
    logged_in = _has_credential()
    if logged_in and sync:
        return sync_now()
    # 一次读取全部 kv，避免下方十余次 _kv() 各自开 SQLite 连接（单次请求可省 40~60ms）
    try:
        allkv = store.kv_all()
    except Exception as exc:  # noqa: BLE001
        _log.warning("读取云端配置失败: %s", exc)
        allkv = {}

    def kv(key: str, default: Any = None) -> Any:
        return allkv.get(_K[key], default)

    snap = kv("sync") or {}
    node_id = str(kv("node_id") or "")
    managed = str(kv("node_token") or "")
    anon = str(kv("anon_token") or "")
    current_token = str(cfg.get("provider_token") or "")
    # 绑定态：登录签发的托管令牌（managed）或未登录申请的匿名令牌（anonymous）
    provider_bound = bool(current_token) and current_token == managed and bool(node_id)
    provider_anonymous = bool(anon) and current_token == anon
    manual_legacy = bool(current_token) and current_token not in (managed, anon)
    ep = endpoint_discovery.last_result()
    try:
        from app.services import diagnostics
        local_device_code = diagnostics.device_code()
    except Exception:  # noqa: BLE001
        local_device_code = ""
    return {
        "ok": True,
        "logged_in": logged_in,
        "server": server(),
        "default_server": DEFAULT_SERVER,
        "endpoint": {
            "auto": not bool(kv("server_manual")),
            "source": ep.get("source") or "local_cache",
            "urls": endpoint_discovery.ENDPOINT_URLS,
            "fetched_at": ep.get("fetched_at") or 0,
            "updated_at": (ep.get("config") or {}).get("updated_at") or "",
            "notice": (ep.get("config") or {}).get("notice") or "",
        },
        "client_id": CLIENT_ID,
        "auth_mode": ("session" if kv("cookie") else ("jwt" if kv("access") else "")),
        "user": kv("user") or {},
        "credits": snap.get("credits") or {},
        "contribution": snap.get("contribution") or {},
        "my_devices": kv("my_devices") or [],
        "device_owner": kv("device_owner") or {},
        "device_code": local_device_code,
        "synced_at": snap.get("synced_at") or 0,
        "last_error": kv("error") or "",
        "auto_sync": bool(kv("auto", True)),
        "node_public_id": node_id,
        "provider_bound": provider_bound or provider_anonymous,
        "provider_anonymous": provider_anonymous,
        "provider_bound_mode": (
            "anonymous" if provider_anonymous
            else ("managed" if provider_bound else ("legacy_manual" if manual_legacy else "none"))
        ),
        "provider_enabled": bool(cfg.get("provider_enabled")),
        "provider_server_follow": bool(kv("provider_follow", True)),
        "provider_server": cfg.get("provider_server") or "",
        "node_name": cfg.get("node_name") or "",
        "local_only_notice": "未登录云端账号：本地推理可正常使用；可直接开启算力共享（匿名提供，不归属账号、不计积分）；登录后自动换发账号节点令牌，贡献与积分计入当前账号",
    }


def set_server(url: str) -> Dict[str, Any]:
    base = normalize_server(url)
    _set("server_manual", True)
    if base != server():
        # 换服务器等于换身份源：先关闭旧节点共享，再清掉旧令牌与节点绑定
        if runtime_config.get("provider_enabled"):
            disable_node_sharing()
        _clear_session("服务器地址已变更，请重新登录")
        _set("server", base)
    _sync_provider_server(base)
    return status(sync=False)


def use_auto_server() -> Dict[str, Any]:
    _del("server_manual")
    discover_endpoint(force=True)
    _sync_provider_server(server())
    return status(sync=False)


def public_host() -> str:
    """云端服务主机名（界面只展示可读名称，不展示完整地址/端口）。"""
    try:
        from urllib.parse import urlparse

        return urlparse(server() or "").hostname or ""
    except Exception:  # noqa: BLE001
        return ""


def set_provider_server_follow(enabled: bool) -> Dict[str, Any]:
    """设置共享算力后台地址是否跟随云端账号地址（单一来源，消除地址冲突）。"""
    follow = bool(enabled)
    _set("provider_follow", follow)
    if follow:
        _sync_provider_server(server())
    return status(sync=False)


def disable_node_sharing(base: str = "") -> Dict[str, Any]:
    """关闭共享算力的服务端对称动作：释放任务 → 关闭 sharedEnabled → 停止本地代理。

    设备身份固定：只清**本次签发的会话令牌**（`node_token` / `anon_token`），
    永远不清除 `node_id`（云端 publicId）。同一设备再次开启共享或重新登录时，
    复用同一 publicId，不会在管理后台出现第二条节点。
    """
    from app.services import provider_agent

    target = normalize_server(base or server())
    managed = str(_kv("node_token") or "")
    node_id = str(_kv("node_id") or "")
    current = str(runtime_config.get("provider_token") or "")
    is_managed = bool(managed) and current == managed
    is_anon = bool(str(_kv("anon_token") or "")) and current == str(_kv("anon_token") or "")

    # 1) 在令牌仍有效时释放全部在途社区任务（回队，不丢任务）
    provider_agent.agent.release_active("共享算力已关闭")
    # 2) 通知服务端关闭该节点的共享开关
    pid = node_id
    if pid and is_managed and _has_credential():
        code, body = _api(
            "/api/retrosyn/v1/provider-nodes/" + urllib.parse.quote(pid, safe=""),
            {"sharedEnabled": False},
            method="PATCH",
            base=target,
        )
        if code not in (200, 204):
            msg = _msg(body) or f"HTTP {code}"
            _set_error("关闭服务端节点共享失败：" + msg)
            event_log.log_event("warn", "cloud", f"关闭服务端节点共享失败：{msg}")
    # 3) 停止本地代理并清掉本次会话令牌；node_id 保留（设备身份固定）
    if current:
        runtime_config.set("provider_token", "")
    _del("node_token")
    _del("anon_token")
    provider_agent.agent.reload()
    event_log.log_event("info", "cloud", "共享算力已关闭，服务端节点共享与节点令牌已同步撤销")
    return {"ok": True, "shared_enabled_cleared": bool(pid and (is_managed or is_anon))}


def adopt_tokens(
    access_token: str,
    refresh_token: str = "",
    expires_in: Any = 0,
    url: str = "",
    session_token: str = "",
    user_agent: str = "",
    device_id: str = "",
    client: str = "",
) -> Dict[str, Any]:
    """接收通用 oauth21 登录界面下发的凭据，验证后同步共享数据。

    登录 UI 完全复用 oauth-web/oauth21（本地同源 iframe），这里只负责在服务端
    校验凭据有效性、持久化并绑定算力节点，不自行实现任何登录表单或密码校验。
    JWT 模式收 access_token；生产 Session 模式收 session_token 并走 bind-session。
    """
    access = str(access_token or "").strip()
    s_token = str(session_token or "").strip()
    if not access and not s_token:
        raise RuntimeError("登录响应缺少 accessToken / session_token")
    base = normalize_server(url or server())
    ua = str(user_agent or "")[:300]
    dev = str(device_id or "")[:120]
    # 登录来源：管理后台显式传 model-admin；未传时缺省 model-service（仅影响日志/来源标记）
    src = str(client or "").strip().lower()
    if src not in ("web", "model-service", "model-admin"):
        src = LOGIN_CLIENT
    if s_token and not access:
        _bind_session(s_token, base, ua=ua, device_id=dev, client=src)
        mode = "session"
    else:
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
        mode = "jwt"
    # 向目标服务器验证凭据，避免把无效/错服务器登录态写入本机
    code, body = _api("/api/retrosyn/v1/me")
    if code != 200:
        _clear_session("")
        raise RuntimeError(_msg(body) or f"云端登录校验失败 HTTP {code}")
    _set("user", (_unwrap(body).get("user") or {}))
    _sync_provider_server(base)
    status(sync=True)
    # 登录即自动签发：先登记本机设备（幂等，同设备码只更新归属），再确保节点令牌与节点 ID 就绪。
    # 未开启共享算力时也要签发节点 ID（账号中心展示、后续开启共享直接复用），
    # 因此这里强制 ensure_node_token(force=True)，与「登录就自动签发好」保持一致。
    reg = register_local_device()
    node = ensure_node_token(force=True)
    if not node.get("ok") and not node.get("node_public_id"):
        # 旧云端没有 provider-nodes 签发路由时，回退用设备登记返回的令牌（register 内部已写入 node_id）
        node = {"ok": bool(reg.get("ok")), "mode": "managed" if reg.get("ok") else "none",
                "node_public_id": str(_kv("node_id") or ""), "message": str(node.get("message") or "")}
    event_log.log_event("info", "cloud", f"已通过通用 oauth21 登录界面接入云端（{mode}），本机设备已自动归属当前账号")
    out = status(sync=False)
    out["node_binding"] = node
    out["device_registration"] = reg
    return {"ok": True, "status": "authorized", "auth_mode": mode, **out}


def logout(revoke: bool = True) -> Dict[str, Any]:
    access = str(_kv("access") or "")
    refresh = str(_kv("refresh") or "")
    base = server()
    was_sharing = bool(runtime_config.get("provider_enabled"))
    # 注销账号令牌：先关闭本地共享并撤销托管节点令牌，再撤销登录凭据。
    # 设备身份固定：退出登录不换发匿名令牌（旧行为会换发并生成第二条匿名节点），
    # 设备 publicId 保留在本机；重新登录后在同一行上继续使用，不会漂移。
    if was_sharing or _kv("node_token") or _kv("anon_token"):
        disable_node_sharing(base=base)
    if revoke and _kv("cookie"):
        # 只发送 sid / sid_<app>；sid_r 不走业务 Cookie 头（云端登出由服务端按 sid 精确吊销）
        logout_cookie = "; ".join(
            part for part in str(_kv("cookie") or "").split(";")
            if part.strip() and not part.strip().startswith("sid_r=")
        )
        code, body = _request(
            "POST",
            "/api/auth/v1/logout",
            {"app": CLIENT_ID},
            cookie=logout_cookie,
            device_id=str(_kv("device_id") or ""),
            ua=str(_kv("ua") or ""),
            base=base,
            timeout=6.0,
        )
        if not (200 <= code < 300):
            raise RuntimeError(_msg(body) or f"云端退出失败 HTTP {code}，请重试")
    elif revoke and access:
        code, body = _request("POST", "/api/oauth2.1/revoke", {"token": refresh or access, "client_id": CLIENT_ID}, base=base, timeout=6.0)
        if not (200 <= code < 300):
            raise RuntimeError(_msg(body) or f"云端退出失败 HTTP {code}，请重试")
    _clear_session("")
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
        if not _kv("auto", True):
            return
        if not _has_credential():
            # 未登录：本地推理不受影响；默认开启共享算力时自动申请匿名节点令牌
            # （只提供算力，不归属账号、不计积分）；登录后再由 ensure_node_token 换发托管令牌
            if runtime_config.get("provider_enabled") and not str(runtime_config.get("provider_token") or "").strip():
                try:
                    res = ensure_anonymous_node_token()
                    if not res.get("ok") and res.get("reason") not in ("logged_in", "manual"):
                        _log.warning("匿名算力令牌申请失败: %s", res.get("message") or res.get("reason"))
                except Exception as exc:  # noqa: BLE001
                    _log.warning("匿名算力令牌申请失败: %s", exc)
            return
        try:
            sync_now()
            # 待发队列重试：旧云端不支持节点上报（404）时 flush_pending 会直接返回，不产生额外请求风暴
            try:
                from app.services import diagnostics

                if diagnostics.pending_count() > 0:
                    diagnostics.flush_pending(limit=3)
            except Exception as exc:  # noqa: BLE001
                _log.debug("待发队列刷新失败: %s", exc)
            if _has_credential():
                # 已登录：确保节点 ID 与托管令牌已自动签发（不要求先开启共享算力）
                try:
                    ensure_signed_in_node()
                except Exception as exc:  # noqa: BLE001
                    _log.warning("自动确保节点签发失败: %s", exc)
            if runtime_config.get("provider_enabled") and _has_credential():
                # 已登录：节点令牌由登录流程自动签发/续绑（贡献与积分计入当前账号）
                ensure_node_token()
        except Exception as exc:  # noqa: BLE001
            _set_error(f"自动同步异常：{type(exc).__name__}: {exc}")

    def _loop() -> None:
        while True:
            time.sleep(SYNC_INTERVAL_S)
            try:
                _once()
            except Exception as exc:  # noqa: BLE001
                _set_error(f"自动同步异常：{type(exc).__name__}: {exc}")
                _log.warning("自动同步异常: %s", exc)

    def _init() -> None:
        """启动后立即执行一次：先同步 / 自动签发节点令牌，再刷新云端地址（不等待 60s）。

        顺序不能反：discover_endpoint 最坏会串行尝试多个外网源（数十秒），
        若放在前面会拖住默认开启的匿名算力令牌签发，导致算力共享迟迟上不了线。
        """
        try:
            _once()
        except Exception as exc:  # noqa: BLE001
            _log.warning("启动云端同步异常: %s", exc)
        try:
            discover_endpoint(force=True)
        except Exception as exc:  # noqa: BLE001
            _log.warning("云端地址自动发现异常: %s", exc)

    threading.Thread(target=_init, name="gateway-cloud-sync-init", daemon=True).start()
    threading.Thread(target=_loop, name="gateway-cloud-sync", daemon=True).start()

    def _endpoint_loop() -> None:
        while True:
            time.sleep(300.0)
            try:
                discover_endpoint(force=False)
            except Exception as exc:  # noqa: BLE001
                _log.warning("云端地址自动发现异常: %s", exc)

    threading.Thread(target=_endpoint_loop, name="gateway-endpoint-discovery", daemon=True).start()
