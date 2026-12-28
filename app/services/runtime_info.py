"""运行时信息：CPU / 内存 / GPU（nvidia-smi，可选，15 秒缓存）。"""
from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import threading
import time
from typing import Any, Dict, Optional

from app.services.proc import no_window_kwargs

_gpu_cache: Dict[str, Any] = {"at": 0.0, "data": None}
_gpu_lock = threading.Lock()

#: nvidia-smi 结果缓存时长：概览页 5 秒轮询 + 算力共享心跳都会读 GPU 信息，
#: 拉长缓存可减少子进程调用次数（同时所有调用都带 CREATE_NO_WINDOW 不弹窗）。
_GPU_CACHE_TTL_S = 15.0

_platform_cache: Dict[str, Any] = {"at": 0.0, "data": None}
_platform_lock = threading.Lock()


def invalidate_gpu_cache() -> None:
    """清空 GPU 缓存（安装 GPU 版 PyTorch / 修复环境后让状态立即刷新）。"""
    with _gpu_lock:
        _gpu_cache["at"] = 0.0
        _gpu_cache["data"] = None


def memory_info() -> Dict[str, Any]:
    """返回 total_gb / available_gb / used_gb / percent。"""
    try:
        import psutil  # type: ignore

        vm = psutil.virtual_memory()
        return {
            "total_gb": round(vm.total / 1e9, 1),
            "available_gb": round(vm.available / 1e9, 1),
            "used_gb": round((vm.total - vm.available) / 1e9, 1),
            "percent": round(vm.percent, 1),
        }
    except Exception:  # noqa: BLE001
        pass
    try:
        if os.name == "nt":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            total = st.ullTotalPhys
            avail = st.ullAvailPhys
            return {
                "total_gb": round(total / 1e9, 1),
                "available_gb": round(avail / 1e9, 1),
                "used_gb": round((total - avail) / 1e9, 1),
                "percent": round((total - avail) / max(total, 1) * 100, 1),
            }
    except Exception:  # noqa: BLE001
        pass
    return {"total_gb": 0.0, "available_gb": 0.0, "used_gb": 0.0, "percent": 0.0}


def gpu_info(force: bool = False) -> Optional[Dict[str, Any]]:
    """通过 nvidia-smi 读取 GPU 名称/显存/利用率；无 NVIDIA GPU 返回 None。"""
    now = time.time()
    with _gpu_lock:
        cached_at = float(_gpu_cache["at"] or 0.0)
        # 注意：即使没有 NVIDIA GPU（data 为 None）也缓存 TTL，避免每 5 秒反复探测
        if not force and cached_at and now - cached_at < _GPU_CACHE_TTL_S:
            return _gpu_cache["data"]
    data: Optional[Dict[str, Any]] = None
    exe = shutil.which("nvidia-smi")
    if exe:
        try:
            # 关键：网关运行在 pythonw（无控制台）进程里，不传 CREATE_NO_WINDOW
            # 会让 Windows 为 nvidia-smi 新建可见控制台窗口 → 页面上看就是 cmd 黑窗一闪。
            out = subprocess.run(
                [
                    exe,
                    "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
                **no_window_kwargs(),
            )
            line = (out.stdout or "").strip().splitlines()
            if line:
                parts = [p.strip() for p in line[0].split(",")]
                if len(parts) >= 6:
                    data = {
                        "name": parts[0],
                        "memory_total_mb": int(float(parts[1])),
                        "memory_used_mb": int(float(parts[2])),
                        "memory_free_mb": int(float(parts[3])),
                        "utilization": int(float(parts[4])),
                        "temperature": int(float(parts[5])),
                    }
                    # 顺带带上驱动支持的 CUDA 版本（5 分钟内存缓存 + 落盘缓存），
                    # 避免设置页判断「能否装 GPU 版」时再单独跑一次 nvidia-smi。
                    try:
                        from app.services import torch_probe

                        data["cuda"] = torch_probe.nvidia_cuda_version()
                    except Exception:  # noqa: BLE001
                        data["cuda"] = ""
        except Exception:  # noqa: BLE001
            data = None
    with _gpu_lock:
        _gpu_cache["at"] = now
        _gpu_cache["data"] = data
    return data


def cpu_count() -> int:
    return os.cpu_count() or 1


def _os_label() -> str:
    """系统版本（Windows 下避免 platform.system() 首次触发控制台版本探测子进程）。

    Python 标准库 platform.system()/release() 在 Windows 上第一次调用会执行一次
    控制台版本探测（约 80ms；从无控制台的 pythonw 调用且不走我们的 no_window_kwargs
    时还可能闪一次黑窗）。这里直接用 sys.getwindowsversion() 推算，零子进程。
    """
    if os.name == "nt":
        try:
            import sys

            if hasattr(sys, "getwindowsversion"):
                w = sys.getwindowsversion()
                build = int(getattr(w, "build", 0) or 0)
                major = int(getattr(w, "major", 0) or 0)
                minor = int(getattr(w, "minor", 0) or 0)
                if major >= 10 and build >= 22000:
                    return "Windows 11"
                if major >= 10:
                    return "Windows 10"
                return f"Windows {major}.{minor}" if minor else f"Windows {major}"
        except Exception:  # noqa: BLE001
            pass
    try:
        return f"{platform.system()} {platform.release()}".strip()
    except Exception:  # noqa: BLE001
        return "Unknown"


def platform_info() -> Dict[str, Any]:
    """系统信息（内存缓存 10 分钟，避免重复调用标准库的版本探测子进程）。"""
    now = time.time()
    with _platform_lock:
        cached = _platform_cache["data"]
        if cached is not None and now - _platform_cache["at"] < 600.0:
            return cached
    info = {
        "os": _os_label(),
        "python": platform.python_version(),
        "cpu_count": cpu_count(),
    }
    with _platform_lock:
        _platform_cache["data"] = info
        _platform_cache["at"] = now
    return info


_hostname_cache = {"value": ""}


def hostname() -> str:
    """主机名（不用 platform.node()：Windows 下它会触发一次控制台版本探测子进程）。"""
    if _hostname_cache["value"]:
        return _hostname_cache["value"]
    name = ""
    try:
        if os.name == "nt":
            name = str(os.environ.get("COMPUTERNAME") or "").strip()
        if not name:
            name = socket.gethostname() or ""
    except Exception:  # noqa: BLE001
        name = ""
    name = name or "retrosyn-node"
    _hostname_cache["value"] = name
    return name
