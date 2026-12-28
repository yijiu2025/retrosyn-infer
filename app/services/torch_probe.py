"""PyTorch / CUDA 环境探测（不阻塞请求线程）。

网关进程**不能** `import torch`（DLL 被长期占用会导致离线换装 GPU 包失败），
所以 CUDA 可用性只能用子进程探测（实测 torch import + CUDA 初始化约 2.1 秒），
结果按 torch 版本缓存到内存 + SQLite kv：
- `cuda_available(version)` 立即返回已知结果；没有缓存时后台起线程探测，不阻塞接口；
- 网关启动后 `warm()` 预热一次，用户打开设置页时通常已有结果；
- 换装 / 修复 / 导入 GPU 包完成后调用 `invalidate()`，下一次自动重新探测。
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, Tuple

from app import config
from app.services import proc, store

KV_KEY = "cache:torch_cuda"
#: 内存缓存有效期；持久化缓存（跨重启）有效期
MEM_TTL_S = 300.0
DISK_TTL_S = 86400.0

_lock = threading.RLock()
#: {"version": str, "cuda": bool, "at": float} ；at == 0 表示无结果
_cache: Dict[str, Any] = {"version": "", "cuda": False, "at": 0.0, "disk": False}
_probing_version = ""
_disk_loaded = False

_nvidia_lock = threading.Lock()
_nvidia_cache: Dict[str, Any] = {"at": 0.0, "cuda": ""}
_NVIDIA_TTL_S = 300.0


def invalidate() -> None:
    """清空内存与持久化缓存（环境变更后立即重新探测）。"""
    with _lock:
        _cache.update(version="", cuda=False, at=0.0, disk=False)
    with _nvidia_lock:
        _nvidia_cache.update(at=0.0, cuda="")
    try:
        store.kv_delete(KV_KEY)
    except Exception:  # noqa: BLE001
        pass


def _load_disk_locked() -> None:
    global _disk_loaded
    if _disk_loaded:
        return
    _disk_loaded = True
    try:
        data = store.kv_get(KV_KEY, {})
        if isinstance(data, dict) and data.get("version"):
            _cache.update(
                version=str(data.get("version") or ""),
                cuda=bool(data.get("cuda")),
                at=float(data.get("at") or 0.0),
                disk=True,
            )
    except Exception:  # noqa: BLE001
        pass


def _probe(version: str) -> bool:
    """子进程探测 torch.cuda.is_available()。"""
    cuda = False
    try:
        import subprocess
        import sys

        script = config.ROOT / "scripts" / "bootstrap.py"
        if not script.is_file():
            return False
        code = (
            "import json\n"
            "try:\n"
            "    import torch\n"
            "    print(json.dumps({'cuda': bool(torch.cuda.is_available())}))\n"
            "except Exception:\n"
            "    print(json.dumps({'cuda': False}))\n"
        )
        r = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=60,
            encoding="utf-8",
            errors="replace",
            cwd=str(config.ROOT),
            **proc.no_window_kwargs(),
        )
        if r.returncode == 0 and (r.stdout or "").strip():
            cuda = bool(json.loads(r.stdout.strip().splitlines()[-1]).get("cuda"))
    except Exception:  # noqa: BLE001
        cuda = False
    return cuda


def _kick_probe(version: str) -> None:
    global _probing_version
    with _lock:
        if _probing_version == version:
            return
        _probing_version = version

    def _run() -> None:
        global _probing_version
        cuda = _probe(version)
        now = time.time()
        with _lock:
            _cache.update(version=version, cuda=cuda, at=now, disk=False)
            _probing_version = ""
        try:
            store.kv_set(KV_KEY, {"version": version, "cuda": cuda, "at": now})
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_run, name="torch-cuda-probe", daemon=True).start()


def cuda_available(torch_version: str, *, max_age: float = MEM_TTL_S) -> Tuple[bool, bool]:
    """返回 (cuda 可用, 是否仍在后台探测)。

    永不阻塞：有该版本的新鲜缓存（内存 / 持久化）直接返回；否则返回上次已知值
    （没有则 False）并启动后台探测。
    """
    if not torch_version:
        return False, False
    now = time.time()
    with _lock:
        _load_disk_locked()
        if _cache["version"] == torch_version and _cache["at"]:
            fresh = (now - float(_cache["at"])) < (DISK_TTL_S if _cache.get("disk") else max_age)
            if fresh:
                return bool(_cache["cuda"]), False
            # 有过期结果：先用旧值展示，同时后台刷新
            stale = bool(_cache["cuda"])
            _kick_probe(torch_version)
            return stale, True
    _kick_probe(torch_version)
    return False, True


def warm() -> None:
    """启动预热：仅当已安装 GPU 版 torch 且无新鲜缓存时后台探测一次。"""
    info = torch_module_info()
    if info["variant"] == "gpu" and info["version"]:
        cuda_available(info["version"])


def torch_module_info() -> Dict[str, Any]:
    """仅用 importlib 读已装 torch 版本与变体（不 import torch，约 1~2ms）。"""
    out: Dict[str, Any] = {"installed": False, "variant": "none", "version": ""}
    try:
        import importlib.metadata
        import importlib.util

        if importlib.util.find_spec("torch") is None:
            return out
        try:
            version = str(importlib.metadata.version("torch") or "")
        except importlib.metadata.PackageNotFoundError:
            version = ""
        out.update(
            installed=True,
            variant="gpu" if "+cu" in version.lower() else "cpu",
            version=version or "?",
        )
    except Exception:  # noqa: BLE001
        pass
    return out


NVIDIA_KV_KEY = "cache:nvidia_cuda"
_NVIDIA_DISK_TTL_S = 21600.0


def nvidia_cuda_version(force: bool = False) -> str:
    """驱动支持的 CUDA 版本（nvidia-smi 首行 "CUDA Version: x.y"）。

    内存缓存 5 分钟；无内存缓存时回退到落盘缓存（6 小时，驱动很少变化），
    避免每次重启网关/打开设置页都跑一次 nvidia-smi。
    """
    now = time.time()
    with _nvidia_lock:
        if not force and _nvidia_cache["at"] and now - float(_nvidia_cache["at"]) < _NVIDIA_TTL_S:
            return str(_nvidia_cache["cuda"] or "")
    if not force:
        try:
            disk = store.kv_get(NVIDIA_KV_KEY, {})
            if isinstance(disk, dict) and now - float(disk.get("at") or 0.0) < _NVIDIA_DISK_TTL_S:
                val = str(disk.get("cuda") or "")
                with _nvidia_lock:
                    _nvidia_cache["at"] = now
                    _nvidia_cache["cuda"] = val
                return val
        except Exception:  # noqa: BLE001
            pass
    cuda = ""
    try:
        import re
        import shutil
        import subprocess

        exe = shutil.which("nvidia-smi")
        if exe:
            r = subprocess.run(
                [exe],
                capture_output=True,
                text=True,
                timeout=5,
                encoding="utf-8",
                errors="replace",
                **proc.no_window_kwargs(),
            )
            m = re.search(r"CUDA Version:\s*([0-9]+(?:\.[0-9]+)?)", (r.stdout or "") + (r.stderr or ""))
            if not m:
                # 新版驱动（NVIDIA-SMI 5xx/6xx）不再打印 "CUDA Version: x.y"，改为
                # "CUDA UMD Version: x.y" / "CUDA Driver Version: x.y"（数值同驱动支持的最高 CUDA）
                m = re.search(
                    r"CUDA(?:\s+(?:UMD|Driver))?\s+Version\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)",
                    (r.stdout or "") + (r.stderr or ""),
                )
            cuda = m.group(1) if m else ""
    except Exception:  # noqa: BLE001
        cuda = ""
    now = time.time()
    with _nvidia_lock:
        _nvidia_cache["at"] = now
        _nvidia_cache["cuda"] = cuda
    try:
        store.kv_set(NVIDIA_KV_KEY, {"cuda": cuda, "at": now})
    except Exception:  # noqa: BLE001
        pass
    return cuda
