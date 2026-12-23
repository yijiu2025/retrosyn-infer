"""服务配置（环境变量驱动；本地与云端使用同一套代码）。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    """运行配置：模型目录、默认模型、OCR 与协议版本。"""

    host: str = os.environ.get("RETROSIN_HOST", "0.0.0.0")
    port: int = int(os.environ.get("RETROSIN_PORT", "8001"))
    models_dir: Path = Path(os.environ.get("RETROSIN_MODELS_DIR") or (Path(__file__).resolve().parent.parent / "models"))
    default_model: str = os.environ.get("RETROSIN_DEFAULT_MODEL", "uspto50k")
    protocol_version: int = 1
    auth_token: str = os.environ.get("RETROSIN_INFER_TOKEN", "")
    ocr_enabled: bool = _env_bool("RETROSIN_OCR_ENABLED", True)


settings = Settings()

MODEL_CATALOG = (
    ("uspto50k", "USPTO-50K（默认，轻量）", "retrochimera_uspto50k"),
    ("pistachio", "Pistachio（主推，性能最强）", "retrochimera_pistachio"),
    ("uspto_full", "USPTO-FULL（全量 USPTO）", "retrochimera_uspto_full"),
)
FORWARD_MODEL = ("forward_pistachio", "ForwardChimera（正向可行性）", "forwardchimera_denovo_pistachio")


def model_status() -> list[dict]:
    """返回模型目录与安装状态（骨架阶段只检查目录是否存在）。"""
    items = []
    for key, label, dirname in MODEL_CATALOG:
        path = settings.models_dir / dirname
        items.append(
            {
                "key": key,
                "label": label,
                "installed": path.is_dir(),
                "state": "idle" if path.is_dir() else "unavailable",
                "current": key == settings.default_model,
            }
        )
    return items


def forward_status() -> dict:
    """返回正向模型安装状态。"""
    key, label, dirname = FORWARD_MODEL
    path = settings.models_dir / dirname
    return {
        "key": key,
        "label": label,
        "installed": path.is_dir(),
        "state": "idle" if path.is_dir() else "unavailable",
    }
