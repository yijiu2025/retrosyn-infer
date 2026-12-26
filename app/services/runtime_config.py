"""运行时配置：环境变量默认值 + SQLite `kv` 覆盖（后台可视化修改，重启不丢）。

不依赖 FastAPI，可被网关/worker 安全导入。
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Any, Dict, List

from app import config
from app.services import store

# key -> (env 名, 默认值, 类型)
SCHEMA: Dict[str, tuple] = {
    "default_model": ("RETROSIN_DEFAULT_MODEL", "uspto50k", "str"),
    "preload_models": ("RETROSIN_PRELOAD_MODELS", "uspto50k", "list"),
    "lazy_load": ("RETROSIN_MODEL_LAZY_LOAD", False, "bool"),
    "max_resident": ("RETROSIN_MAX_RESIDENT_MODELS", 3, "int"),
    "idle_unload_s": ("RETROSIN_MODEL_IDLE_UNLOAD_S", 0, "int"),
    "memory_guard": ("RETROSIN_MEMORY_GUARD", True, "bool"),
    "local_models": ("RETROSIN_LOCAL_MODELS", [], "list"),
    "allow_model_switch": ("RETROSIN_ALLOW_MODEL_SWITCH", True, "bool"),
    "api_key_required": ("RETROSIN_API_KEY_REQUIRED", True, "bool"),
    "provider_enabled": ("RETROSIN_PROVIDER_ENABLED", False, "bool"),
    "provider_server": ("RETROSIN_PROVIDER_SERVER", "", "str"),
    "provider_token": ("RETROSIN_PROVIDER_TOKEN", "", "str"),
    "provider_idle_only": ("RETROSIN_PROVIDER_IDLE_ONLY", True, "bool"),
    "provider_models": ("RETROSIN_PROVIDER_MODELS", [], "list"),
    "provider_max_concurrency": ("RETROSIN_PROVIDER_MAX_CONCURRENCY", 1, "int"),
    "node_name": ("RETROSIN_NODE_NAME", "", "str"),
}

# 只允许后台改这些键（模型/共享/节点）
EDITABLE = {
    "default_model",
    "preload_models",
    "lazy_load",
    "max_resident",
    "idle_unload_s",
    "memory_guard",
    "local_models",
    "allow_model_switch",
    "api_key_required",
    "provider_enabled",
    "provider_server",
    "provider_token",
    "provider_idle_only",
    "provider_models",
    "provider_max_concurrency",
    "node_name",
}


def _env_default(key: str) -> Any:
    env_name, default, kind = SCHEMA[key]
    raw = config.os.environ.get(env_name)
    if kind == "bool":
        return config.env_bool(env_name, bool(default))
    if kind == "int":
        return config.env_int(env_name, int(default))
    if kind == "list":
        if raw is None or raw.strip() == "":
            return list(default) if isinstance(default, list) else [x for x in str(default).split(",") if x]
        return [item.strip() for item in raw.split(",") if item.strip()]
    return config.env_str(env_name, str(default))


def _coerce(key: str, value: Any) -> Any:
    kind = SCHEMA[key][2]
    if kind == "bool":
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if kind == "int":
        try:
            return int(value)
        except (TypeError, ValueError):
            return int(_env_default(key))
    if kind == "list":
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        if isinstance(value, (list, tuple)):
            return [str(item).strip() for item in value if str(item).strip()]
        return []
    return str(value).strip() if value is not None else ""


_kv_cache: Dict[str, Any] = {"at": 0.0, "data": None}
_kv_lock = threading.Lock()


def _stored_all() -> Dict[str, Any]:
    """一次查询缓存全部 kv（1 秒），避免 public_settings 连续开 17 次 SQLite 连接。"""
    now = time.time()
    with _kv_lock:
        if _kv_cache["data"] is not None and now - _kv_cache["at"] < 1.0:
            return _kv_cache["data"]
    try:
        data = store.kv_all()
    except Exception:  # noqa: BLE001
        data = {}
    with _kv_lock:
        _kv_cache["data"] = data
        _kv_cache["at"] = now
    return data


def _invalidate() -> None:
    with _kv_lock:
        _kv_cache["at"] = 0.0


def get(key: str) -> Any:
    default = _env_default(key)
    if key not in SCHEMA:
        return default
    stored = _stored_all().get("cfg:" + key)
    if stored is None:
        if key == "node_name" and not default:
            return socket.gethostname()
        return default
    value = _coerce(key, stored)
    if key == "node_name" and not value:
        return socket.gethostname()
    return value


def set(key: str, value: Any) -> Any:  # noqa: A001
    if key not in EDITABLE:
        raise KeyError(key)
    coerced = _coerce(key, value)
    store.kv_set("cfg:" + key, coerced)
    _invalidate()
    return coerced


def all_values() -> Dict[str, Any]:
    return {key: get(key) for key in SCHEMA}


def env_overrides() -> Dict[str, Any]:
    """哪些键被 env 显式设置过（后台展示用）。"""
    out = {}
    for key, (env_name, _default, _kind) in SCHEMA.items():
        raw = config.os.environ.get(env_name)
        if raw is not None and raw.strip() != "":
            out[key] = env_name
    return out


def reset(key: str) -> None:
    store.kv_delete("cfg:" + key)
    _invalidate()


def parse_preload(value: Any) -> List[str]:
    """预加载配置 → 模型 key 列表（支持 'all' / 'none' / 逗号列表）。"""
    from app.services import catalog

    if isinstance(value, str):
        items = [v.strip() for v in value.split(",") if v.strip()]
    elif isinstance(value, (list, tuple)):
        items = [str(v).strip() for v in value if str(v).strip()]
    else:
        items = []
    lowered = [v.lower() for v in items]
    if "none" in lowered or not items:
        return []
    if "all" in lowered:
        return catalog.reverse_keys()
    return [v for v in items if v in catalog.BY_KEY]


def public_settings() -> Dict[str, Any]:
    """后台展示用（token 掩码）。"""
    data = all_values()
    token = data.get("provider_token") or ""
    if token:
        data["provider_token_masked"] = token[:4] + "…" + token[-4:] if len(token) > 8 else "已设置"
        data["provider_token_set"] = True
    else:
        data["provider_token_masked"] = ""
        data["provider_token_set"] = False
    data.pop("provider_token", None)
    data["env_overrides"] = env_overrides()
    return data
