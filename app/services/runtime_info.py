"""运行时信息：CPU / 内存 / GPU（nvidia-smi，可选，5 秒缓存）。"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import threading
import time
from typing import Any, Dict, Optional

_gpu_cache: Dict[str, Any] = {"at": 0.0, "data": None}
_gpu_lock = threading.Lock()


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
        if not force and _gpu_cache["data"] is not None and now - _gpu_cache["at"] < 5.0:
            return _gpu_cache["data"]
    data: Optional[Dict[str, Any]] = None
    exe = shutil.which("nvidia-smi")
    if exe:
        try:
            out = subprocess.run(
                [
                    exe,
                    "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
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
        except Exception:  # noqa: BLE001
            data = None
    with _gpu_lock:
        _gpu_cache["at"] = now
        _gpu_cache["data"] = data
    return data


def cpu_count() -> int:
    return os.cpu_count() or 1


def platform_info() -> Dict[str, Any]:
    return {
        "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "cpu_count": cpu_count(),
    }


def hostname() -> str:
    return platform.node() or "retrosyn-node"
