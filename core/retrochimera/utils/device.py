"""推理设备选择：CUDA → MPS（macOS / Apple 芯片）→ CPU。

优先级：
1. 显式传入的 ``device`` 参数；
2. 环境变量 ``RETROSIN_DEVICE``（``auto`` / ``cuda`` / ``mps`` / ``cpu``）；
3. 自动：NVIDIA CUDA 可用 → ``cuda:0``；macOS MPS 可用 → ``mps``；否则 ``cpu``。

说明：macOS 上的 PyTorch（含 Apple Silicon 经 Rosetta 运行的 x86_64 轮子）自带 MPS 后端；
本模块只负责判定可用性，MPS 上个别算子不支持时由模型 worker 自动回退 CPU（见
``app/services/model_runtime.py``），不会让请求失败。
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys
from typing import Optional

import torch

_APPLE_SILICON: Optional[bool] = None


def is_apple_silicon() -> bool:
    """是否为 Apple 芯片 Mac（含在 Rosetta 下以 x86_64 运行的情况）。"""
    global _APPLE_SILICON
    if _APPLE_SILICON is not None:
        return _APPLE_SILICON
    result = False
    try:
        if sys.platform == "darwin":
            if platform.machine().lower() in ("arm64", "aarch64"):
                result = True
            else:
                # Rosetta 下 platform.machine() 是 x86_64，需要向系统确认硬件本身是否为 Apple 芯片
                for key in ("hw.optional.arm64", "sysctl.proc_translated"):
                    try:
                        r = subprocess.run(["/usr/sbin/sysctl", "-n", key],
                                           capture_output=True, text=True, timeout=2)
                        if r.returncode == 0 and (r.stdout or "").strip() == "1":
                            result = True
                            break
                    except Exception:  # noqa: BLE001
                        pass
    except Exception:  # noqa: BLE001
        result = False
    _APPLE_SILICON = result
    return result


def mps_available() -> bool:
    """当前 PyTorch / 系统是否真正可用 MPS（Metal）后端。"""
    try:
        mps = getattr(torch.backends, "mps", None)
        if mps is None:
            return False
        return bool(mps.is_built() and mps.is_available())
    except Exception:  # noqa: BLE001
        return False


def _auto_device() -> str:
    try:
        if torch.cuda.is_available():
            return "cuda:0"
    except Exception:  # noqa: BLE001
        pass
    # 仅真正的 Apple 芯片 Mac 自动启用 MPS：Intel Mac / 黑苹果虽可能有 MPS 构建，
    # 驱动层不一定稳定（实测部分环境会直接崩溃），需要时用 RETROSIN_DEVICE=mps 显式开启。
    if mps_available() and is_apple_silicon():
        return "mps"
    return "cpu"


def resolve_device(device: Optional[str] = None) -> str:
    """解析最终推理设备。显式指定的设备不可用时安全回退到 CPU。"""
    raw = device if device is not None else os.environ.get("RETROSIN_DEVICE", "")
    prefer = str(raw or "auto").strip().lower()
    if prefer in ("", "auto"):
        return _auto_device()
    if prefer == "cpu":
        return "cpu"
    if prefer in ("mps", "metal"):
        return "mps" if mps_available() else "cpu"
    if prefer == "cuda" or prefer.startswith("cuda:"):
        try:
            if torch.cuda.is_available():
                return "cuda:0" if prefer == "cuda" else prefer
        except Exception:  # noqa: BLE001
            pass
        return "cpu"
    return _auto_device()
