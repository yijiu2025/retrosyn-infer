"""运行时配置：内置默认值 + SQLite `kv` 覆盖（后台可视化修改，重启不丢）。

不依赖 FastAPI，可被网关/worker 安全导入；不读取用户环境变量或 .env。
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Any, Dict, List

from app.services import store

# key -> (兼容名, 默认值, 类型)；兼容名仅用于子进程透传，不要求用户设置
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
    # 本地 Key 积分：默认关闭（行为与原版一致，不计费）；开启后仅本地 Key 调用按次扣分，
    # 余额不足拒绝调用。仅作用于本地发布并管理的 API Key，云端账号积分体系不计入、不互通。
    "key_credit_enabled": ("RETROSIN_KEY_CREDIT_ENABLED", False, "bool"),
    "key_credit_cost": ("RETROSIN_KEY_CREDIT_COST", 1, "int"),
    # 共享算力默认开启：未登录也会自动申请匿名节点令牌（提供算力、不归属账号、不计积分），
    # 登录云端账号后自动换发账号节点令牌（贡献与积分计入账号）。可在「算力共享」页关闭。
    "provider_enabled": ("RETROSIN_PROVIDER_ENABLED", True, "bool"),
    "provider_server": ("RETROSIN_PROVIDER_SERVER", "", "str"),
    "provider_token": ("RETROSIN_PROVIDER_TOKEN", "", "str"),
    "provider_idle_only": ("RETROSIN_PROVIDER_IDLE_ONLY", True, "bool"),
    "provider_models": ("RETROSIN_PROVIDER_MODELS", [], "list"),
    "provider_max_concurrency": ("RETROSIN_PROVIDER_MAX_CONCURRENCY", 1, "int"),
    "provider_max_queue": ("RETROSIN_PROVIDER_MAX_QUEUE", 0, "int"),
    "node_name": ("RETROSIN_NODE_NAME", "", "str"),
    # 自动下载更新：默认关闭；开启后后台定时检查发现新版本会自动下载并替换文件
    "auto_update": ("RETROSIN_AUTO_UPDATE", False, "bool"),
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
    "key_credit_enabled",
    "key_credit_cost",
    "provider_enabled",
    "provider_server",
    "provider_token",
    "provider_idle_only",
    "provider_models",
    "provider_max_concurrency",
    "provider_max_queue",
    "auto_update",
}


def _env_default(key: str) -> Any:
    _compat_name, default, kind = SCHEMA[key]
    if kind == "bool":
        return bool(default)
    if kind == "int":
        return int(default)
    if kind == "list":
        return list(default) if isinstance(default, list) else [x for x in str(default).split(",") if x]
    return str(default)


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
    """一次查询缓存全部 kv（2 秒；所有写入路径都会 _invalidate），避免连续开 SQLite 连接。"""
    now = time.time()
    with _kv_lock:
        if _kv_cache["data"] is not None and now - _kv_cache["at"] < 2.0:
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


#: 节点名称由系统统一分配（主机名），不提供自定义入口
NODE_NAME_MAX = 64


def system_node_name() -> str:
    try:
        name = (socket.gethostname() or "").strip()
    except Exception:  # noqa: BLE001
        name = ""
    return (name or "本机算力节点")[:NODE_NAME_MAX]


#: 空闲卸载：0 = 不自动卸载；开启后最小 60 秒（避免秒级频繁卸载/重载），最大 24 小时
IDLE_UNLOAD_MIN_S = 60
IDLE_UNLOAD_MAX_S = 86400


def normalize_idle_unload(value: Any) -> int:
    """把空闲卸载秒数归一：<=0 → 0（不自动卸载）；>0 → 夹在 [60, 86400]。"""
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return 0
    if n <= 0:
        return 0
    return max(IDLE_UNLOAD_MIN_S, min(IDLE_UNLOAD_MAX_S, n))


def get(key: str) -> Any:
    # 节点名称固定为系统分配值：历史自定义值一律忽略（不读、不写、不展示自定义名）
    if key == "node_name":
        return system_node_name()
    if key not in SCHEMA:
        return None
    default = _env_default(key)
    stored = _stored_all().get("cfg:" + key)
    if stored is None:
        return default
    coerced = _coerce(key, stored)
    if key == "idle_unload_s":
        # 兼容历史误存的 1~59 秒：统一按最小 60 秒解释，避免秒级反复卸载
        return normalize_idle_unload(coerced)
    return coerced


#: 社区任务并发硬上限：单节点最多同时持有 2 个社区任务，避免大量接单占着不执行
PROVIDER_MAX_CONCURRENCY_CAP = 2
#: 社区任务排队缓冲上限（已领取但尚未开始执行的社区任务数，0 = 不缓冲，执行槽满即暂停接单）
PROVIDER_MAX_QUEUE_CAP = 8


def set(key: str, value: Any) -> Any:  # noqa: A001
    if key not in EDITABLE:
        raise KeyError(key)
    coerced = _coerce(key, value)
    if key == "provider_max_concurrency":
        coerced = max(1, min(PROVIDER_MAX_CONCURRENCY_CAP, int(coerced or 1)))
    elif key == "provider_max_queue":
        coerced = max(0, min(PROVIDER_MAX_QUEUE_CAP, int(coerced or 0)))
    elif key == "key_credit_cost":
        coerced = max(0, min(100000, int(coerced or 0)))
    elif key == "idle_unload_s":
        coerced = normalize_idle_unload(coerced)
    # 空闲卸载与懒加载强绑定：开启空闲卸载（>0）必须同时开启懒加载；
    # 关闭懒加载时自动关闭空闲卸载（否则卸载后无法再被自动加载）。
    if key == "idle_unload_s" and int(coerced or 0) > 0:
        store.kv_set("cfg:lazy_load", True)
    elif key == "lazy_load" and not bool(coerced):
        store.kv_set("cfg:idle_unload_s", 0)
    store.kv_set("cfg:" + key, coerced)
    _invalidate()
    return coerced


def all_values() -> Dict[str, Any]:
    return {key: get(key) for key in SCHEMA}


def env_overrides() -> Dict[str, Any]:
    """旧版 env:RETROSIN_* 遗留键（后台展示用，保存 Web 设置后自动清除）。"""
    stored = _stored_all()
    return {
        key: env_name
        for key, (env_name, _default, _kind) in SCHEMA.items()
        if stored.get("env:" + env_name)
    }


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
    """后台展示用：节点令牌属于登录态内部凭据，只返回「是否已绑定」布尔值，
    不返回令牌本身、也不返回任何掩码片段。"""
    data = all_values()
    data["provider_token_set"] = bool(str(data.pop("provider_token", "") or ""))
    data["env_overrides"] = env_overrides()
    return data
