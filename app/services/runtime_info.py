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
_gpu_refreshing = False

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


#: 局域网 IP 缓存：网卡切换/重连后最多 10 秒自动刷新，避免每次接口文档/概览轮询都开 socket。
_LAN_CACHE: Dict[str, Any] = {"at": 0.0, "data": None}
_LAN_CACHE_TTL_S = 10.0
_LAN_LOCK = threading.Lock()


def _is_usable_lan_ip(ip: str) -> bool:
    """过滤回环、链路本地、未指定地址，只保留可供局域网访问的 IPv4。"""
    import ipaddress

    try:
        addr = ipaddress.IPv4Address(str(ip).strip())
    except Exception:
        return False
    if addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast:
        return False
    if not addr.is_private:
        return False
    # 198.18.0.0/15 为基准测试保留段（常被代理 TUN 占用），不是真实局域网地址
    if addr in ipaddress.IPv4Network("198.18.0.0/15"):
        return False
    return True


def _lan_entries() -> list[dict]:
    """枚举本机可用局域网 IPv4 网卡条目（ip / name / virtual），物理网卡优先。"""
    now = time.time()
    with _LAN_LOCK:
        cached = _LAN_CACHE.get("data")
        if cached is not None and now - float(_LAN_CACHE.get("at") or 0.0) < _LAN_CACHE_TTL_S:
            return [dict(x) for x in cached]
    found: list[tuple[str, str]] = []

    def _add(ip: str, name: str = "") -> None:
        s = str(ip or "").strip()
        if s and _is_usable_lan_ip(s) and all(s != x[0] for x in found):
            found.append((s, str(name or "")))

    try:
        import psutil  # type: ignore

        addrs = psutil.net_if_addrs()
        stats = {}
        try:
            stats = psutil.net_if_stats()
        except Exception:
            stats = {}
        for name, items in (addrs or {}).items():
            st = stats.get(name)
            if st is not None and not getattr(st, "isup", True):
                continue
            for it in items or []:
                fam = getattr(it, "family", None)
                if fam == socket.AF_INET:
                    _add(getattr(it, "address", ""), name)
    except Exception:
        pass

    if not found:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                _add(info[0], "")
        except Exception:
            pass

    if not found:
        # 无 psutil / 特殊网卡：UDP connect 只查路由表，不产生真实流量
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(("10.255.255.255", 1))
                _add(s.getsockname()[0], "")
            finally:
                s.close()
        except Exception:
            pass

    virtual_words = (
        "vethernet", "vmware", "vmnet", "virtualbox", "vbox", "hyper-v", "docker", "wsl",
        "tailscale", "zerotier", "utun", "tun", "tap", "bridge", "loopback", "bluetooth",
        "vpn", "clash", "meta", "mihomo", "wintun", "wireguard", "虚拟", "docker0", "br-",
    )

    def _is_virtual(name: str) -> bool:
        low = name.lower()
        return any(w in low for w in virtual_words)

    def _rank(item: tuple[str, str]) -> tuple:
        ip, name = item
        parts = [int(p) for p in ip.split(".")] if ip.count(".") == 3 else [0, 0, 0, 0]
        if parts[0] == 192 and parts[1] == 168:
            tier = 0
        elif parts[0] == 10:
            tier = 1
        elif parts[0] == 172 and 16 <= parts[1] <= 31:
            tier = 2
        elif parts[0] == 198 and parts[1] == 18:
            tier = 4  # 代理 TUN 常用基准测试网段
        else:
            tier = 3
        return (1 if _is_virtual(name) else 0, tier, parts)

    found.sort(key=_rank)
    entries = [{"ip": ip, "name": name, "virtual": _is_virtual(name)} for ip, name in found]
    with _LAN_LOCK:
        _LAN_CACHE["at"] = now
        _LAN_CACHE["data"] = [dict(x) for x in entries]
    return entries


def lan_ipv4s() -> list[str]:
    """本机可用局域网 IPv4 列表（物理网卡优先）。"""
    return [e["ip"] for e in _lan_entries()]


def access_urls(port: int, listen_host: str) -> Dict[str, Any]:
    """按当前监听地址与端口计算可用接入地址（多 IP / 局域网访问）。"""
    listen = str(listen_host or "").strip() or "127.0.0.1"
    low = listen.lower()
    try:
        p = int(port)
    except Exception:
        p = 8001
    wildcard = listen in ("0.0.0.0", "::", "*") or low in ("0.0.0.0", "[::]", "::")
    loopback = low in ("127.0.0.1", "localhost", "::1") or listen.startswith("127.")

    def _url(host: str) -> str:
        if ":" in host and not host.startswith("["):
            return f"http://[{host}]:{p}"
        return f"http://{host}:{p}"

    lans = _lan_entries()
    urls: list[Dict[str, Any]] = []

    def _push(host: str, kind: str, label: str, extra: Optional[Dict[str, Any]] = None) -> None:
        u = _url(host)
        if all(x["url"] != u for x in urls):
            item: Dict[str, Any] = {"url": u, "kind": kind, "label": label}
            if extra:
                item.update(extra)
            urls.append(item)

    if wildcard or loopback:
        _push("127.0.0.1", "local", "本机")
    if wildcard:
        for e in lans:
            _push(e["ip"], "lan", "虚拟网卡" if e["virtual"] else "局域网", {"virtual": bool(e["virtual"]), "adapter": e["name"]})
    elif not loopback:
        _push(listen, "custom", "监听地址")
    lan_urls = [
        {
            "url": _url(e["ip"]),
            "kind": "lan",
            "label": "虚拟网卡" if e["virtual"] else "局域网",
            "ip": e["ip"],
            "virtual": bool(e["virtual"]),
            "adapter": e["name"],
        }
        for e in lans
    ]
    return {
        "listen_host": listen,
        "lan_enabled": wildcard,
        "port": p,
        "urls": urls,
        "lan_urls": lan_urls,
    }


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


def _probe_gpu() -> Optional[Dict[str, Any]]:
    """同步探测一次 GPU（冷启动 / force 刷新走这里，可能耗时约 0.2 秒）。"""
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
    return data


def _refresh_gpu_cache() -> None:
    """后台单飞刷新 GPU 缓存，完成后清除刷新标记。"""
    global _gpu_refreshing
    try:
        data = _probe_gpu()
        with _gpu_lock:
            _gpu_cache["at"] = time.time()
            _gpu_cache["data"] = data
    finally:
        with _gpu_lock:
            _gpu_refreshing = False


def gpu_info(force: bool = False) -> Optional[Dict[str, Any]]:
    """读取 GPU 信息（nvidia-smi）。

    - 缓存命中（15 秒内）：直接返回；
    - 缓存过期（stale-while-revalidate）：立即返回旧值，同时后台单飞刷新，请求线程永不等待 nvidia-smi；
    - 冷启动或 force=True：同步探测一次。
    """
    global _gpu_refreshing
    now = time.time()
    with _gpu_lock:
        cached_at = float(_gpu_cache["at"] or 0.0)
        # 即使没有 NVIDIA GPU（data 为 None）也会记录 at，同样享受缓存
        if not force and cached_at:
            if now - cached_at < _GPU_CACHE_TTL_S:
                return _gpu_cache["data"]
            if not _gpu_refreshing:
                _gpu_refreshing = True
                threading.Thread(target=_refresh_gpu_cache, name="gpu-refresh", daemon=True).start()
            return _gpu_cache["data"]
    data = _probe_gpu()
    with _gpu_lock:
        _gpu_cache["at"] = time.time()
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
