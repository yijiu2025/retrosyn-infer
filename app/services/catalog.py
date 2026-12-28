"""模型目录：key / 目录名 / 预估内存 / worker 端口。"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from app import config

_size_cache: Dict[str, int] = {}
_size_lock = threading.Lock()


@dataclass(frozen=True)
class ModelSpec:
    key: str
    label: str
    desc: str
    dirname: str
    est_memory_gb: float  # 峰值系统内存（GB，含规则库与 checkpoint）
    port_offset: int
    tier: str = "reverse"  # reverse | forward
    est_vram_gb: float = 1.6  # 峰值显存（GB）
    est_load_s: int = 30  # 首次加载预估秒数
    capability: int = 1  # 能力档位（用于硬件推荐排序，越大越强）


REVERSE_MODELS: List[ModelSpec] = [
    ModelSpec(
        key="uspto50k",
        label="USPTO-50K",
        desc="默认 · 轻量基准模型，启动最快（约 20 秒），适合本地与低显存",
        dirname="retrochimera_uspto50k",
        est_memory_gb=2.6,
        est_vram_gb=1.8,
        est_load_s=25,
        capability=1,
        port_offset=1,
    ),
    ModelSpec(
        key="pistachio",
        label="Pistachio",
        desc="主推 · 性能最强（USPTO 全量训练），规则缓存命中后约 100 秒，内存约 10GB",
        dirname="retrochimera_pistachio",
        est_memory_gb=10.5,
        est_vram_gb=5.0,
        est_load_s=100,
        capability=3,
        port_offset=2,
    ),
    ModelSpec(
        key="uspto_full",
        label="USPTO-FULL",
        desc="中等 · USPTO 全量训练，规则库 22.8 万条，规则缓存命中后约 2 分钟，内存约 10GB",
        dirname="retrochimera_uspto_full",
        est_memory_gb=10.5,
        est_vram_gb=5.0,
        est_load_s=140,
        capability=2,
        port_offset=3,
    ),
]

FORWARD_MODEL = ModelSpec(
    key="forward_pistachio",
    label="ForwardChimera（独立正向模型）",
    desc="独立进程 · 给定前体预测产物，并服务多步搜索可行性过滤与路线评分，不作为逆合成模型",
    dirname="forwardchimera_denovo_pistachio",
    # 实测：未释放 CUDA 缓存 + batch=8 时 RSS 达 14GB、显存近 10GB，会挤爆 loky
    # 规范化子进程；改为 batch=4 且每次推理后 empty_cache 后常驻 RSS 约 1.8GB、
    # 显存约 1.2GB。这里按多步过滤峰值留足余量取 4.0GB / 3.0GB。
    est_memory_gb=4.0,
    est_vram_gb=3.0,
    est_load_s=5,
    capability=0,
    port_offset=4,
    tier="forward",
)

BY_KEY: Dict[str, ModelSpec] = {s.key: s for s in REVERSE_MODELS}
FORWARD_BY_KEY: Dict[str, ModelSpec] = {FORWARD_MODEL.key: FORWARD_MODEL}


def get_spec(key: str) -> Optional[ModelSpec]:
    return BY_KEY.get(key) or FORWARD_BY_KEY.get(key)


def reverse_keys() -> List[str]:
    return [s.key for s in REVERSE_MODELS]


def model_dir(spec: ModelSpec) -> Path:
    return config.models_dir() / spec.dirname


_installed_cache: Dict[str, tuple] = {}
_installed_lock = threading.Lock()


def is_installed(spec: ModelSpec) -> bool:
    """模型目录存在且含权重文件视为已安装（30 秒缓存，避免每次查询反复扫磁盘）。

    逆向模型（retrochimera_*）目录里带 `models.json`；
    正向模型（forwardchimera_*）只有一个 `combined.ckpt` + `vocab.txt`，没有 models.json。
    """
    now = time.time()
    with _installed_lock:
        hit = _installed_cache.get(spec.key)
        if hit and now - hit[0] < 30.0:
            return hit[1]
    path = model_dir(spec)
    installed = False
    if path.is_dir():
        if (path / "models.json").is_file():
            installed = True
        elif spec.tier == "forward":
            installed = any(path.glob("*.ckpt")) or any(path.glob("*.pt")) or any(path.glob("*.pth"))
    with _installed_lock:
        _installed_cache[spec.key] = (now, installed)
    return installed


def dir_size_bytes(spec: ModelSpec) -> int:
    """目录总大小（进程内缓存，避免每次状态查询遍历 GB 级目录）。"""
    with _size_lock:
        cached = _size_cache.get(spec.key)
    if cached is not None:
        return cached
    path = model_dir(spec)
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
    except OSError:
        total = 0
    with _size_lock:
        _size_cache[spec.key] = total
    return total


def invalidate_caches(key: Optional[str] = None) -> None:
    """模型权重目录发生变化（导入/覆盖/删除）后清除安装状态与大小缓存。

    key 为空时清空全部模型缓存；否则只清指定模型。
    """
    with _installed_lock:
        if key:
            _installed_cache.pop(key, None)
        else:
            _installed_cache.clear()
    with _size_lock:
        if key:
            _size_cache.pop(key, None)
        else:
            _size_cache.clear()


def worker_port(spec: ModelSpec) -> int:
    return config.worker_port_base() + spec.port_offset


def spec_public(spec: ModelSpec) -> dict:
    return {
        "key": spec.key,
        "label": spec.label,
        "desc": spec.desc,
        "dirname": spec.dirname,
        "port": worker_port(spec),
        "tier": spec.tier,
        "est_memory_gb": spec.est_memory_gb,
        "est_vram_gb": spec.est_vram_gb,
        "est_load_s": spec.est_load_s,
        "capability": spec.capability,
    }
