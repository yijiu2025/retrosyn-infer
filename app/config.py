"""服务配置：环境变量 + `.env`（网关与 worker 共用）。

所有配置都有默认值，本地开发可以零配置启动（`scripts/start-model.cmd` 会给出常用值）。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent
VERSION = "0.2.0"
PROTOCOL_VERSION = 1


def _load_dotenv() -> None:
    path = ROOT / ".env"
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()


def env_str(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def env_int(name: str, default: int) -> int:
    try:
        raw = os.environ.get(name, "")
        return int(raw.strip()) if str(raw).strip() else default
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    try:
        raw = os.environ.get(name, "")
        return float(raw.strip()) if str(raw).strip() else default
    except ValueError:
        return default


def data_dir() -> Path:
    raw = env_str("RETROSIN_DATA_DIR")
    return Path(raw) if raw else ROOT / "data"


def models_dir() -> Path:
    raw = env_str("RETROSIN_MODELS_DIR") or env_str("RETRO_MODELS_DIR")
    return Path(raw) if raw else ROOT / "models"


def service_token() -> str:
    return env_str("RETROSIN_INFER_TOKEN")


def admin_token() -> str:
    return env_str("RETROSIN_ADMIN_TOKEN")


def admin_api_token() -> str:
    """主后端调用模型侧管理 API（签发用户 Key 等）的独立服务端令牌。"""
    return env_str("RETROSIN_ADMIN_API_TOKEN")


def public_docs() -> bool:
    """是否公开 /docs 与 /openapi.json；公网部署默认关闭。"""
    return env_bool("RETROSIN_PUBLIC_DOCS", False)


def public_health_detail() -> bool:
    """是否向未鉴权调用方公开 /v1/health 的详细模型/队列信息；默认仅返回最小存活信息。"""
    return env_bool("RETROSIN_PUBLIC_HEALTH_DETAIL", False)


def cors_origins() -> List[str]:
    """允许的跨域来源白名单；为空则不注册 CORS 中间件（拒绝浏览器跨域）。"""
    raw = env_str("RETROSIN_CORS_ORIGINS")
    return [x.strip().rstrip("/") for x in raw.split(",") if x.strip()]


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
    return env_str("RETROSIN_HOST", "0.0.0.0")


def gateway_port() -> int:
    return env_int("RETROSIN_PORT", 8001)


def ocr_enabled() -> bool:
    return env_bool("RETROSIN_OCR_ENABLED", True)
