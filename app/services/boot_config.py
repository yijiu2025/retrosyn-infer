"""Web 可编辑的本机设置（`rs:<NAME>` 存 SQLite kv，重启保留）。

设计原则：
- 便携版单文件夹部署零 `.env`、零环境变量：所有用户可见设置都在管理后台「设置」页完成。
- 读取优先级：SQLite `rs:<NAME>` > 旧版 `env:RETROSIN_<NAME>`（首次保存自动迁移）> 内置默认值。
- 与 `runtime_config.SCHEMA`（即时生效的运行设置）不重叠；重叠项统一由 runtime_config 管理。
- 与云端通信所需的密钥一律通过主动登录获取，不存在静态服务端令牌。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from app import config
from app.errors import AppError
from app.services import store

# (key, label, group, type, default, restart_required, description, secret)
# key 为短名，落库为 `rs:<key>`；对应环境变量兼容名为 `RETROSIN_<key>`（仅供子进程透传，不要求用户设置）。
SCHEMA: List[tuple] = [
    ("HOST", "监听地址", "basic", "str", "127.0.0.1", True, "127.0.0.1 仅本机可访问；改为 0.0.0.0 允许局域网内其他设备通过本机 IP 访问（需重启；若系统弹出防火墙提示请允许）", False),
    ("PORT", "服务端口", "basic", "int", 8001, True, "网关与本机管理后台端口（1~65535）", False),
    ("MODELS_DIR", "模型权重目录", "basic", "dir", "", True, "留空使用单文件夹内 models/；支持中文路径", False),
    ("AUTOSTART", "开机自启", "basic", "bool", True, False, "开启后开机/登录时自动启动本服务（Windows 写入当前用户启动文件夹、macOS 写 LaunchAgent、Linux 写 systemd 用户服务；均不要求管理员权限，容器内不适用），默认开启", False),
    ("WORKER_PORT_BASE", "Worker 端口起点", "basic", "int", 8110, True, "模型 worker 实际占用为「起点 +1 ~ +4」", False),
    ("RULE_WORKERS", "规则子进程数", "basic", "int", 1, True, "每个规则子进程约 4~8GB 内存，按机器内存调整", False),
    ("FORWARD_CANON_WORKERS", "正向规范化子进程", "models", "int", 2, True, "Windows 建议 2，避免子进程过多", False),
    ("PUBLIC_DOCS", "公开 OpenAPI 文档", "security", "bool", False, False, "关闭时 /docs 与 /openapi.json 返回 404", False),
    ("PUBLIC_HEALTH_DETAIL", "公开详细健康信息", "security", "bool", False, False, "关闭时未鉴权仅返回最小存活信息", False),
    ("KEY_RATE_PER_MIN", "单 Key 每分钟请求上限", "security", "int", 600, False, "按 Key 防刷限速（1~60000）", False),
    ("KEY_MAX_CONCURRENT", "单 Key 并发上限", "security", "int", 4, False, "同一 Key 同时执行的请求数（1~64）", False),
    ("KEEP_CLI_GRAPHS", "保留 CLI 图文件", "models", "bool", False, False, "默认不落盘，统计随响应返回", False),
    ("CLI_RESULTS_TTL_S", "临时结果保留秒数", "models", "int", 86400, False, "CLI 等价模式结果自动清理时间（60~604800 秒）", False),
    ("USAGE_TTL_DAYS", "用量明细保留天数", "models", "int", 30, False, "模型侧只提供算力，不长期积累用户记录", False),
    ("USAGE_MAX_ROWS", "用量明细最大行数", "models", "int", 100000, False, "超出后滚动清理最旧记录", False),
    ("FORWARD_FILTER_BATCH", "正向过滤批大小", "models", "int", 4, False, "可行性过滤每批候选反应数（1~16）", False),
    ("JOB_TTL_S", "内存作业保留秒数", "models", "int", 3600, False, "已完成作业在内存中的保留时间", False),
]

BY_NAME = {row[0]: row for row in SCHEMA}
EDITABLE = set(BY_NAME)
RESTART_REQUIRED = {row[0] for row in SCHEMA if row[5]}


def kv_key(name: str) -> str:
    """Web 设置落库键名（不带 RETROSIN_ 前缀）。"""
    return "rs:" + name.removeprefix("RETROSIN_").removeprefix("RS_")


def _default(name: str) -> Any:
    row = BY_NAME[name]
    default = row[4]
    if row[3] in ("path", "dir") and name == "MODELS_DIR":
        return str(config.ROOT / "models")
    return default


def _read_raw(name: str) -> str:
    """返回实际生效的原始字符串（Web 设置 > 旧版 env: 键 > 内置默认）。"""
    val = config.env_str(name)
    return val if val else str(_default(name))


def _mask(name: str, value: str) -> str:
    if not value:
        return ""
    if len(value) <= 10:
        return "已设置"
    return value[:4] + "…" + value[-4:]


def _validate(name: str, value: Any) -> str:
    row = BY_NAME[name]
    kind = row[3]
    if kind == "bool":
        raw = value.strip().lower() if isinstance(value, str) else str(bool(value)).lower()
        return "true" if raw in ("1", "true", "yes", "on") else "false"
    if kind == "int":
        try:
            n = int(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise AppError(f"{row[1]} 必须是整数", 400, "INVALID_SETTING") from exc
        lo, hi = 1, 65535
        if name == "PORT":
            lo, hi = 1, 65535
        elif name == "WORKER_PORT_BASE":
            lo, hi = 1024, 60000
        elif name == "KEY_MAX_CONCURRENT":
            lo, hi = 1, 64
        elif name == "FORWARD_FILTER_BATCH":
            lo, hi = 1, 16
        elif name == "FORWARD_CANON_WORKERS":
            lo, hi = 1, 8
        elif name == "CLI_RESULTS_TTL_S":
            lo, hi = 60, 604800
        elif name == "USAGE_TTL_DAYS":
            lo, hi = 1, 3650
        elif name == "USAGE_MAX_ROWS":
            lo, hi = 1000, 10000000
        else:
            hi = 60000
        if n < lo or n > hi:
            raise AppError(f"{row[1]} 需在 {lo} ~ {hi} 之间", 400, "INVALID_SETTING")
        return str(n)
    text = str(value if value is not None else "").strip()
    if len(text) > 400:
        raise AppError(f"{row[1]} 过长", 400, "INVALID_SETTING")
    if name == "HOST":
        import ipaddress
        import re

        if not text:
            return "127.0.0.1"
        if any(ch.isspace() for ch in text) or "://" in text or "/" in text:
            raise AppError("监听地址只填 IP 或主机名（如 127.0.0.1、0.0.0.0），不要带 http:// 或端口", 400, "INVALID_SETTING")
        try:
            ipaddress.ip_address(text)
        except Exception:
            if text.lower() != "localhost" and not re.fullmatch(
                r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?)*", text
            ):
                raise AppError("监听地址格式不正确：请填写 127.0.0.1、0.0.0.0 或本机局域网 IP", 400, "INVALID_SETTING")
        return text
    if kind in ("path", "dir"):
        if "\x00" in text or any(ch in text for ch in '<>"|?*'):
            raise AppError(f"{row[1]} 包含非法字符", 400, "INVALID_SETTING")
        if text and not Path(text).is_absolute():
            candidate = (config.ROOT / text).resolve()
            if config.ROOT.resolve() not in candidate.parents and candidate != config.ROOT.resolve():
                raise AppError(f"{row[1]} 不能越出应用目录", 400, "INVALID_SETTING")
    return text


def public_values() -> Dict[str, Dict[str, Any]]:
    """后台展示用（键名为短名，前端表单直接使用）。"""
    out: Dict[str, Dict[str, Any]] = {}
    for name, label, group, kind, _default_val, restart, desc, secret in SCHEMA:
        raw = _read_raw(name)
        if kind == "bool":
            value: Any = raw.lower() in ("1", "true", "yes", "on")
        elif kind == "int":
            try:
                value = int(raw)
            except ValueError:
                value = _default(name)
        elif secret:
            value = _mask(name, raw)
        else:
            value = raw
        out[name] = {
            "label": label,
            "group": group,
            "type": "secret" if secret else kind,
            "value": value,
            "set": bool(raw) if secret else None,
            "restart": restart,
            "desc": desc,
            "default": _default(name),
        }
    return out


def _normalize_key(key: str) -> str:
    if key in BY_NAME:
        return key
    if key.startswith("RETROSIN_"):
        short = key[len("RETROSIN_"):]
        if short in BY_NAME:
            return short
    raise AppError("包含未知配置项：" + key, 400, "INVALID_SETTING")


def set_values(payload: Dict[str, Any]) -> Dict[str, Any]:
    """批量写入 Web 设置；清理旧版 env: 键，返回变更与重启提示。"""
    normalized = {_normalize_key(k): v for k, v in (payload or {}).items()}
    changed: List[str] = []
    issued: Dict[str, str] = {}
    restart: List[str] = []
    for name, value in normalized.items():
        text = _validate(name, value)
        key = kv_key(name)
        old = store.kv_get(key, "")
        if old != text:
            if text:
                store.kv_set(key, text)
            else:
                store.kv_delete(key)
            changed.append(name)
            if name in RESTART_REQUIRED:
                restart.append("RETROSIN_" + name)
    # 清理旧版 env:RETROSIN_* 键，避免遗留配置覆盖新值
    for name in EDITABLE:
        legacy = "env:RETROSIN_" + name
        if store.kv_get(legacy, None) is not None:
            store.kv_delete(legacy)
    config.reload_boot()
    if "MODELS_DIR" in changed:
        # 模型权重目录变了：安装状态 / 目录大小缓存（按 key 缓存 30s）必须立刻失效，
        # 否则切目录后状态接口会短暂沿用旧目录的结果
        try:
            from app.services import catalog

            catalog.invalidate_caches()
        except Exception:  # noqa: BLE001
            pass
    from app.services import runtime_config

    runtime_config._invalidate()
    if changed:
        event_log_info("修改本机设置：" + ", ".join(changed))
    return {"changed": changed, "restart_required": restart, "issued": issued, "values": public_values()}


def event_log_info(message: str) -> None:
    try:
        from app.services import event_log

        event_log.log_event("info", "admin", message)
    except Exception:  # noqa: BLE001
        pass


def effective_env() -> Dict[str, str]:
    """返回当前生效设置（仅本机诊断与子进程透传使用，不外发）。"""
    return {"RETROSIN_" + name: _read_raw(name) for name in EDITABLE}
