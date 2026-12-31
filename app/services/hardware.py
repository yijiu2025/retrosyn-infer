"""设备硬件探测与模型运行预判（内存 / CPU / GPU / 磁盘 → 推荐模型）。

设计原则
--------
1. **加载前预判**：`assert_can_load(key)` 用**实时**可用内存与空闲显存做硬校验，
   不足时直接抛 503，绝不启动 worker 子进程（避免 OOM 或长时间假死）。
2. **推荐排序**：`recommendations()` 同时给出「当前可加载」与「整机硬件可运行」
   两个判断，避免已有模型占用资源时把硬件本身 capable 的模型误标为不推荐。
3. **零重型依赖**：只用 `psutil`（有 Win32 兜底）+ `nvidia-smi`，不 import torch。
"""
from __future__ import annotations

import os
import platform
import shutil
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from app import config
from app.errors import AppError
from app.services import catalog, runtime_info

# 缓存整机静态信息（CPU 型号 / 磁盘），避免每次状态查询跑子进程
_static_cache: Dict[str, Any] = {"at": 0.0, "data": None}
_device_cache: Dict[str, Any] = {"at": 0.0, "data": None}
_static_lock = threading.Lock()

#: 安全余量（GB）：在模型峰值估算之外再预留，避免系统抖动导致 OOM
RAM_MARGIN_GB = 0.8
VRAM_MARGIN_GB = 0.5


def _cpu_model() -> str:
    try:
        if os.name == "posix" and os.path.isfile("/proc/cpuinfo"):
            for line in open("/proc/cpuinfo", encoding="utf-8", errors="replace"):
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
        if os.name == "nt":
            # 优先读注册表（零子进程、零耗时），拿不到再用 PROCESSOR_IDENTIFIER 兜底；
            # 不再调用 platform.processor()/platform.win32_ver()：部分 Python 版本上
            # 会触发 cmd /c ver 或 wmic 子进程（约 100ms；从 pythonw 调用还可能闪黑窗）。
            try:
                import winreg

                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                ) as key:
                    name = str(winreg.QueryValueEx(key, "ProcessorNameString")[0] or "").strip()
                if name:
                    return name
            except Exception:  # noqa: BLE001
                pass
            ident = str(os.environ.get("PROCESSOR_IDENTIFIER") or "").strip()
            if ident:
                return ident
        model = platform.processor()
        if model and model.strip():
            return model.strip()
    except Exception:  # noqa: BLE001
        pass
    return "未知 CPU"


def _disk_info() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for label, path in (("models", config.models_dir()), ("data", config.data_dir())):
        try:
            usage = shutil.disk_usage(str(path))
            out[label] = {
                "path": str(path),
                "total_gb": round(usage.total / 1e9, 1),
                "free_gb": round(usage.free / 1e9, 1),
            }
        except OSError:
            out[label] = {"path": str(path), "total_gb": 0.0, "free_gb": 0.0}
    return out


def invalidate_cache() -> None:
    """清空整机信息缓存（切换 PyTorch 变体 / 补装环境 / 导入 GPU 包后调用，保证立即看到新状态）。"""
    with _static_lock:
        _device_cache["at"] = 0.0
        _device_cache["data"] = None
        _static_cache["at"] = 0.0
        _static_cache["data"] = None
    try:
        runtime_info.invalidate_gpu_cache()
    except Exception:  # noqa: BLE001
        pass


def device_info(force_gpu: bool = False) -> Dict[str, Any]:
    """读取内存 / CPU / GPU / 磁盘（整机 2 秒缓存，GPU 5 秒缓存可 force 刷新）。"""
    now = time.time()
    if not force_gpu:
        with _static_lock:
            cached_device = _device_cache["data"]
            if cached_device and now - _device_cache["at"] < 2.0:
                return cached_device
    with _static_lock:
        cached = _static_cache["data"]
        if cached and now - _static_cache["at"] < 600.0:
            static = cached
        else:
            static = {"cpu_model": _cpu_model(), "cpu_count": runtime_info.cpu_count(), "platform": runtime_info.platform_info()}
            _static_cache["data"] = static
            _static_cache["at"] = now
    mem = runtime_info.memory_info()
    gpu = runtime_info.gpu_info(force=force_gpu)
    result = {
        "cpu": {
            "model": static["cpu_model"],
            "cores": static["cpu_count"],
            "os": static["platform"]["os"],
            "python": static["platform"]["python"],
            "recommended_min_cores": 4,
            "sufficient": static["cpu_count"] >= 4,
        },
        "memory": mem,
        "gpu": gpu,
        "gpu_vram_total_gb": round(gpu["memory_total_mb"] / 1024.0, 1) if gpu else 0.0,
        "gpu_vram_free_gb": round(gpu["memory_free_mb"] / 1024.0, 1) if gpu else 0.0,
        "disk": _disk_info(),
        "hostname": runtime_info.hostname(),
    }
    if not force_gpu:
        with _static_lock:
            _device_cache["data"] = result
            _device_cache["at"] = now
    return result


def _need(spec: catalog.ModelSpec, *, margin: bool = True) -> Tuple[float, float]:
    return (
        spec.est_memory_gb + (RAM_MARGIN_GB if margin else 0.0),
        spec.est_vram_gb + (VRAM_MARGIN_GB if margin else 0.0),
    )


def _torch_available() -> bool:
    """运行环境里是否真的装好了 torch（用于判断能否纯 CPU 推理）。"""
    try:
        import importlib.util

        return importlib.util.find_spec("torch") is not None
    except Exception:  # noqa: BLE001
        return False


def evaluate(
    key: str,
    *,
    info: Optional[Dict[str, Any]] = None,
    state: Optional[str] = None,
    margin: bool = True,
) -> Dict[str, Any]:
    """评估单个模型在当前设备上的可运行性与推荐程度。

    默认策略：没有 NVIDIA GPU 也能运行（只是慢），只有「连 CPU 都不够（内存不足）」
    时才判定不可运行；有可用 GPU 时优先按 GPU 评估。
    """
    spec = catalog.get_spec(key)
    if spec is None:
        raise AppError(f"未知模型：{key}", 400, "UNKNOWN_MODEL")
    info = info or device_info()
    installed = catalog.is_installed(spec)
    need_ram, need_vram = _need(spec, margin=margin)
    mem = info["memory"]
    gpu = info["gpu"]
    available_ram = float(mem.get("available_gb") or 0.0)
    total_ram = float(mem.get("total_gb") or 0.0)
    free_vram = float(info["gpu_vram_free_gb"] or 0.0)
    total_vram = float(info["gpu_vram_total_gb"] or 0.0)

    reasons: List[str] = []
    env_reason = ""
    if not installed:
        reasons.append("权重未安装")
    use_gpu = gpu is not None and total_vram + 0.01 >= need_vram
    if use_gpu:
        if free_vram + 0.01 < need_vram:
            reasons.append(f"当前空闲显存不足：需约 {need_vram:.1f}GB，空闲 {free_vram:.1f}GB")
    else:
        # CPU 兜底：没有 NVIDIA GPU 或显存不足时改走 CPU，只需校验内存。
        if not _torch_available():
            env_reason = "运行环境缺少 PyTorch（前往「系统设置 → 运行环境」点击「补装运行环境」/「校验并修复环境」，或重新双击 start.bat / start.sh）"
            reasons.append(env_reason)
        need_ram = float(getattr(spec, "est_memory_gb", 0.0) or 0.0) + (RAM_MARGIN_GB if margin else 0.0)
    if total_ram + 0.01 < need_ram:
        reasons.append(f"设备内存不足：需约 {need_ram:.1f}GB，总内存 {total_ram:.1f}GB")
    elif available_ram + 0.01 < need_ram:
        reasons.append(f"当前可用内存不足：需约 {need_ram:.1f}GB，可用 {available_ram:.1f}GB")

    # 整机能力（资源全空闲时能否跑）
    idle_reasons = [r for r in reasons if "当前空闲" not in r and "当前可用" not in r]
    can_run_idle = not idle_reasons
    can_run_now = not reasons
    return {
        "key": spec.key,
        "label": spec.label,
        "tier": spec.tier,
        "installed": installed,
        "state": state,
        "can_run_now": can_run_now,
        "can_run_idle": can_run_idle,
        "env_issue": bool(env_reason),
        "env_reason": env_reason,
        "recommended": installed and can_run_idle and spec.tier == "reverse",
        "reason": "；".join(reasons) if reasons else ("资源满足（GPU 加速）" if use_gpu else "资源满足（CPU 模式）"),
        "est_ram_gb": round(need_ram, 1),
        "est_vram_gb": round(need_vram, 1),
        "est_load_s": spec.est_load_s,
        "capability": spec.capability,
        "compute": "gpu" if use_gpu else "cpu",
    }


def assert_can_load(key: str, *, margin: bool = True) -> None:
    """加载前硬校验：内存 / 显存不足直接拒绝，不启动 worker。

    `margin=False` 时只按模型裸峰值估算判定（后台关闭「严格内存守卫」时仍会阻止硬不足）。
    """
    spec = catalog.get_spec(key)
    if spec is None:
        raise AppError(f"未知模型：{key}", 400, "UNKNOWN_MODEL")
    if not catalog.is_installed(spec):
        return  # 交给原有的「模型目录不存在」报错
    info = device_info(force_gpu=True)
    ev = evaluate(key, info=info, margin=margin)
    if ev["can_run_now"]:
        return
    need_ram, need_vram = _need(spec, margin=margin)
    if ev.get("env_issue"):
        # 缺 PyTorch / 运行环境不完整不是「资源不足」：文案与错误码都要指向可操作的修复入口，
        # 否则用户会被「请先卸载空闲模型」误导。
        raise AppError(
            f"运行环境不完整，已阻止启动 {spec.label}：{ev['env_reason']}。",
            503,
            "ENV_NOT_READY",
            detail={
                "model": key,
                "env_issue": True,
                "reasons": ev["reason"].split("；"),
                "fix_page": "settings",
                "fix_tab": "env",
            },
        )
    code = "INSUFFICIENT_MEMORY"
    raise AppError(
        f"资源不足，已阻止启动 {spec.label}：{ev['reason']}。"
        "请先卸载空闲模型或改用更轻量的模型。",
        503,
        code,
        detail={
            "model": key,
            "required_ram_gb": round(need_ram, 1),
            "available_ram_gb": info["memory"].get("available_gb"),
            "required_vram_gb": round(need_vram, 1),
            "free_vram_gb": info["gpu_vram_free_gb"],
            "gpu": (info["gpu"] or {}).get("name"),
            "reasons": ev["reason"].split("；"),
        },
    )


def recommendations(state_by_key: Optional[Dict[str, str]] = None, *, force_gpu: bool = False) -> Dict[str, Any]:
    """完整设备画像 + 逐模型评估 + 推荐排序。"""
    info = device_info(force_gpu=force_gpu)
    state_by_key = state_by_key or {}
    items = [evaluate(k, info=info, state=state_by_key.get(k)) for k in catalog.reverse_keys()]
    items.append(evaluate(catalog.FORWARD_MODEL.key, info=info, state=state_by_key.get(catalog.FORWARD_MODEL.key)))
    ranked = sorted(
        [it for it in items if it["tier"] == "reverse" and it["can_run_idle"]],
        key=lambda x: (-x["capability"], x["est_load_s"], x["key"]),
    )
    runnable_now = [it["key"] for it in items if it["can_run_now"] and it["tier"] == "reverse"]
    return {
        "device": info,
        "models": items,
        "recommended_models": [it["key"] for it in ranked],
        "recommended_primary": ranked[0]["key"] if ranked else None,
        "runnable_models": runnable_now,
        "forward_runnable": next((it["can_run_now"] for it in items if it["tier"] == "forward"), False),
        "margins": {"ram_gb": RAM_MARGIN_GB, "vram_gb": VRAM_MARGIN_GB},
    }
