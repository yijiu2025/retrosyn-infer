"""服务配置：Web 后台 SQLite 设置 > 内置默认值（网关与 worker 共用）。

便携版单文件夹部署零 `.env`、零环境变量：所有用户可见设置都在管理后台「设置」页修改，
存于 `data/infer.sqlite3` 的 `kv` 表。仅系统运行所需变量（UTF-8、启动器标记）
由程序内部设置，不要求用户配置。
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Dict, Optional

ROOT = Path(__file__).resolve().parent.parent
VERSION = "0.3.16"
PROTOCOL_VERSION = 1

_BOOT_KV: Optional[Dict[str, str]] = None
_WEB_KV: Optional[Dict[str, str]] = None


def _web_table() -> Dict[str, str]:
    """只读加载 SQLite kv 中的 Web 设置（`rs:<NAME>`），兼容旧版 `env:RETROSIN_<NAME>`。

    不导入 app.services.store，避免循环依赖；数据库不存在时返回空表（零配置启动）。
    """
    global _BOOT_KV, _WEB_KV
    if _BOOT_KV is not None and _WEB_KV is not None:
        return _WEB_KV
    out: Dict[str, str] = {}
    legacy: Dict[str, str] = {}
    # 数据目录固定为单文件夹内 data/，不允许用环境变量重定向
    db = ROOT / "data" / "infer.sqlite3"
    if db.is_file():
        try:
            con = sqlite3.connect("file:" + db.as_posix() + "?mode=ro", uri=True, timeout=1.0)
            try:
                for key, value in con.execute("SELECT key, value FROM kv WHERE key LIKE 'rs:%' OR key LIKE 'env:RETROSIN_%'"):
                    if not isinstance(key, str) or not isinstance(value, str):
                        continue
                    try:
                        decoded = json.loads(value)
                    except (TypeError, ValueError):
                        decoded = value
                    text = str(decoded).strip() if decoded is not None else ""
                    if key.startswith("rs:"):
                        out[key[3:]] = text
                    elif key.startswith("env:RETROSIN_"):
                        legacy[key[len("env:RETROSIN_"):]] = text
            finally:
                con.close()
        except Exception:  # noqa: BLE001 - 数据库初始化前/损坏时回退默认值
            pass
    # 旧配置仅在 Web 设置尚未写入时兜底，保存一次后自动清除
    for key, text in legacy.items():
        out.setdefault(key, text)
    _BOOT_KV = out
    _WEB_KV = out
    return out


def reload_boot() -> None:
    """后台修改 Web 设置后刷新进程内缓存。"""
    global _BOOT_KV, _WEB_KV
    _BOOT_KV = None
    _WEB_KV = None


def env_str(name: str, default: str = "") -> str:
    key = name[9:] if name.startswith("RETROSIN_") else name
    value = _web_table().get(key)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def env_bool(name: str, default: bool = False) -> bool:
    value = env_str(name)
    if not value:
        return default
    return value.lower() in ("1", "true", "yes", "on")


def env_int(name: str, default: int) -> int:
    try:
        raw = env_str(name)
        return int(raw) if raw else default
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    try:
        raw = env_str(name)
        return float(raw) if raw else default
    except ValueError:
        return default


def data_dir() -> Path:
    """固定相对路径 data/（相对单文件夹根目录），不读取环境变量或 Web 配置。"""
    return ROOT / "data"


def models_dir() -> Path:
    # 系统级环境变量（容器 / 命令行 --models-dir）优先于 Web 设置
    env = (os.environ.get("RETROSIN_MODELS_DIR") or "").strip()
    if env:
        return Path(env)
    raw = env_str("RETROSIN_MODELS_DIR")
    return Path(raw) if raw else ROOT / "models"


def root_native() -> Path:
    """子进程可见的 ASCII 安全根目录路径（仅当路径含中文时建立别名）。"""
    from app.services import ascii_path

    return ascii_path.native_dir(ROOT, "root")


def data_dir_native() -> Path:
    """子进程可见的 ASCII 安全数据目录路径。"""
    from app.services import ascii_path

    return ascii_path.native_dir(data_dir(), "data")


def models_dir_native() -> Path:
    """子进程可见的 ASCII 安全模型目录路径。"""
    from app.services import ascii_path

    return ascii_path.native_dir(models_dir(), "models")


def public_docs() -> bool:
    """是否公开 /docs 与 /openapi.json；公网部署默认关闭。"""
    return env_bool("RETROSIN_PUBLIC_DOCS", False)


def public_health_detail() -> bool:
    """是否向未鉴权调用方公开 /v1/health 的详细模型/队列信息；默认仅返回最小存活信息。"""
    return env_bool("RETROSIN_PUBLIC_HEALTH_DETAIL", False)


def key_rate_per_min() -> int:
    return max(1, env_int("RETROSIN_KEY_RATE_PER_MIN", 600))


def key_max_concurrent() -> int:
    return max(1, env_int("RETROSIN_KEY_MAX_CONCURRENT", 4))


def rule_workers() -> int:
    raw = env_str("RETROSIN_RULE_WORKERS") or env_str("RETRO_RULE_WORKERS")
    try:
        value = int(raw) if raw else 1
    except ValueError:
        value = 1
    return max(1, min(16, value))


def worker_port_base() -> int:
    return env_int("RETROSIN_WORKER_PORT_BASE", 8110)


def job_ttl_s() -> float:
    return env_float("RETROSIN_JOB_TTL_S", 3600.0)


def gateway_host() -> str:
    # 优先级：RETROSIN_HOST 环境变量 / --host > Web 设置 > 容器内默认 0.0.0.0 > 127.0.0.1
    env = (os.environ.get("RETROSIN_HOST") or "").strip()
    if env:
        return env
    web = env_str("RETROSIN_HOST", "")
    if web:
        return web
    from app.envprobe import is_container

    return "0.0.0.0" if is_container() else "127.0.0.1"


def gateway_port() -> int:
    env = (os.environ.get("RETROSIN_PORT") or "").strip()
    if env.isdigit():
        return int(env)
    return env_int("RETROSIN_PORT", 8001)
