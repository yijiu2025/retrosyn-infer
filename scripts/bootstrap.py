"""RetroSyn 节点 · 在线环境安装器（纯标准库，零前置依赖）。

首次在新设备打开 start.bat / start.sh 时自动运行：
  1. 检查同文件夹 runtime/ 中的 Python 与全部依赖是否齐全，并检测 NVIDIA GPU；
  2. 展示「安装前确认」Web 页面（显示检测结果与安装计划），**必须点击「确定安装」才开始安装**；
  3. 在线下载便携 Python 3.10（python-build-standalone，约 35MB；支持多线程分片下载 + 断点续传）并解压到 runtime/；
  4. 通过 Web 进度页面实时显示下载 / 安装进度与日志；
  5. 安装 torch（GPU 版或 CPU 版）与全部运行时/化学依赖。
     **安装器绝不自动下载或安装模型权重**：自动安装阶段只安装 Python 依赖包（PyTorch、
     RDKit、graphium 等），模型权重必须由用户在管理后台「模型管理 → 导入模型」手动安装。
     请勿在此流程中加入任何自动拉取模型权重的逻辑。
  6. 校验通过后以退出码 42 退出，由 start.bat / start.sh 自动启动管理后台。

Usage:
    python scripts/bootstrap.py            # 仅检测并打开确认页，点击「确定安装」后才安装
    python scripts/bootstrap.py --check    # 仅检查并打印状态
    python scripts/bootstrap.py --force    # 强制重新校验/补装依赖（跳过确认）
    python scripts/bootstrap.py --confirmed # 已在前一步确认，直接进入安装（供 start.bat 衔接）
    python scripts/bootstrap.py --rehearse [--port 18081]  # 手动演练模式：模拟安装/终止/清理，不修改真实环境
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
BOOT_DIR = DATA_DIR / "bootstrap"
RUNTIME_DIR = ROOT / "runtime"
LOG_FILE = BOOT_DIR / "install.log"
PY_LOG_FILE = BOOT_DIR / "bootstrap-py.log"
CONFIRM_FILE = BOOT_DIR / "confirmed"
PY_ERR_FILE = BOOT_DIR / "bootstrap-py.error"
VERSION = "0.4.0"
PY_TAG = "cpython-3.10.15+20241016"
PY_RELEASE = "20241016"

PY_ASSETS = {
    ("win32", "AMD64"): "cpython-3.10.15+20241016-x86_64-pc-windows-msvc-install_only.tar.gz",
    ("linux", "x86_64"): "cpython-3.10.15+20241016-x86_64-unknown-linux-gnu-install_only.tar.gz",
    ("linux", "aarch64"): "cpython-3.10.15+20241016-aarch64-unknown-linux-gnu-install_only.tar.gz",
    ("darwin", "arm64"): "cpython-3.10.15+20241016-aarch64-apple-darwin-install_only.tar.gz",
    ("darwin", "x86_64"): "cpython-3.10.15+20241016-x86_64-apple-darwin-install_only.tar.gz",
}
PY_BASE_URL = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/" + PY_RELEASE + "/"
)
# 便携 Python 下载源模板：优先国内 CDN（npmmirror，实测可达数 MB/s），自动测速选最快，失败自动切换下一源。
# 第三方代理（ghproxy）仅作最后兜底，官方 GitHub 放第二。
PY_MIRROR_TEMPLATES: List[Tuple[str, str]] = [
    ("npmmirror", "https://registry.npmmirror.com/-/binary/python-build-standalone/" + PY_RELEASE + "/"),
    ("github", PY_BASE_URL),
    ("ghproxy", "https://gh-proxy.com/" + PY_BASE_URL),
]


def py_url_candidates(asset: str) -> List[Tuple[str, str]]:
    """返回 (源名称, 下载地址) 候选列表，由测速排序后使用。"""
    return [(name, base + asset) for name, base in PY_MIRROR_TEMPLATES]

MIRRORS = {
    "pypi": "https://pypi.org/simple",
    "tsinghua": "https://pypi.tuna.tsinghua.edu.cn/simple",
    "aliyun": "https://mirrors.aliyun.com/pypi/simple",
    "ustc": "https://pypi.mirrors.ustc.edu.cn/simple",
    "tencent": "https://mirrors.cloud.tencent.com/pypi/simple",
}

# 镜像测速配置：按「索引页 + 包文件」加权测速，自动选最快的一个。
# 注意：pip 镜像与 PyTorch wheel 索引是两套地址，PyTorch CUDA 版轮子只存在于官方/交大镜像。
MIRROR_CANDIDATES: List[Tuple[str, str]] = [
    ("aliyun", MIRRORS["aliyun"]),
    ("tsinghua", MIRRORS["tsinghua"]),
    ("ustc", MIRRORS["ustc"]),
    ("tencent", MIRRORS["tencent"]),
    ("pypi", MIRRORS["pypi"]),
]
# PyTorch 轮子索引：必须是 PEP 503 索引（<index>/torch/ 子页列出 wheel），
# SJTU 与官方源可用；阿里云 pytorch-wheels 只是文件目录页（无 torch/ 子页，pip 解析不到），
# 不能放进候选（否则会被误选导致 torch==2.2.2+cu121 安装失败）。
TORCH_INDEX = {
    "cpu": ["https://mirror.sjtu.edu.cn/pytorch-wheels/cpu", "https://download.pytorch.org/whl/cpu"],
    "gpu": ["https://mirror.sjtu.edu.cn/pytorch-wheels/cu121", "https://download.pytorch.org/whl/cu121"],
}
# PyG 预编译扩展（torch-scatter/torch-sparse/torch-cluster）的 wheel 索引：
# 这些包在 PyPI 上只有源码包，且 setup.py 在隔离构建环境里 `import torch` 会直接失败，
# 必须从与所装 torch 版本匹配的 PyG 索引按 find-links 取预编译 wheel。
PYG_WHEEL = {
    "cpu": "https://data.pyg.org/whl/torch-2.2.0+cpu.html",
    "gpu": "https://data.pyg.org/whl/torch-2.2.0+cu121.html",
}
# 镜像测速用的探测包（体积足够大、各镜像都有，用于给出稳定的吞吐量）
SPEED_PROBE_PACKAGES = ["numpy", "scipy"]
SPEED_TIMEOUT = 4.0          # 单次探测总时限（秒）：读满 max_bytes 或到时限即停
SPEED_MAX_BYTES = 256 * 1024  # 单次探测最多读多少字节（避免浪费流量）
INDEX_PAGE_PROBE_BYTES = 4 * 1024 * 1024  # 索引子页读取上限 4MB（torch cpu 子页约 370~450KB，目标 wheel 链接在靠后位置）
SPEED_TEST_DEADLINE = 12.0   # 全部候选源测速的总等待上限，避免单个慢源把安装页拖成「卡住」
GOOD_PROBE_SPEED = 100 * 1024  # 实测达到该速度（字节/秒）即认可该源，可提前结束其余探测
AUTO_MIRROR_CACHE_SECONDS = 6 * 3600  # 自动测速结果在进程内复用的时长
PKG_REPORT_SIMPLE_TIMEOUT = 90.0  # 解析普通 PyPI 依赖的单个镜像总时限（秒），超时自动换下一个镜像

# 下载线程数：GitHub 直连单连接较慢，多线程分片下载显著提速
DL_THREADS = 6
DL_MIN_CHUNK = 1024 * 1024
# pip 依赖下载并发数（每个文件内部还可分片）
PKG_THREADS = 8
PKG_PARALLEL_FILES = 4
PKG_MIN_CHUNK = 1024 * 1024
# 多线程下载阶段心跳间隔（秒）：探测源/等首字节期间也会刷新页面与日志，避免长时间「没动静」
PKG_HEARTBEAT_SECONDS = 5.0

# 必需依赖：(pip 包名, import 模块名)
# 注意：retrochimera（源码在 core/）在 import 阶段就会 import pytorch_lightning
# 与 torchmetrics，缺失会导致「CPU 版装完也跑不起来」，因此必须列入必需依赖。
REQUIRED_PACKAGES: List[Tuple[str, str]] = [
    ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn"),
    ("pydantic", "pydantic"),
    ("python-multipart", "multipart"),
    ("httpx", "httpx"),
    ("psutil", "psutil"),
    ("numpy==1.26.4", "numpy"),
    ("rdkit==2023.9.6", "rdkit"),
    ("rdchiral==1.1.0", "rdchiral"),
    ("syntheseus==0.8.0", "syntheseus"),
    ("omegaconf", "omegaconf"),
    ("h5py", "h5py"),
    ("joblib", "joblib"),
    ("loky", "loky"),
    ("more_itertools", "more_itertools"),
    ("pebble~=5.2.0", "pebble"),
    ("scipy", "scipy"),
    ("tqdm", "tqdm"),
    ("networkx", "networkx"),
    ("pandas", "pandas"),
    ("scikit-learn", "sklearn"),
    ("PyYAML", "yaml"),
    ("requests", "requests"),
    # retrochimera 推理链（CPU 版也必须装，否则模型无法加载）
    ("pytorch-lightning==2.2.2", "pytorch_lightning"),
    ("torchmetrics<0.11.0", "torchmetrics"),
    # GNN 编码器链：retrochimera_uspto50k 的 ckpt 用 GPS_PNA（graphium）作为 encoder，
    # 缺 graphium / torch_geometric / PyG 扩展都会在加载模型时报 ModuleNotFoundError。
    ("torch_geometric==2.5.2", "torch_geometric"),
    ("torch_scatter", "torch_scatter"),
    ("torch_sparse", "torch_sparse"),
    ("torch_cluster", "torch_cluster"),
    ("syntheseus-graphium==0.1.0", "graphium"),
    ("lightning==2.2.2", "lightning"),
    ("fastparquet", "fastparquet"),
    ("mup", "mup"),
    ("loguru", "loguru"),
    ("platformdirs", "platformdirs"),
    ("datamol", "datamol"),
    ("matplotlib", "matplotlib"),
    # Windows 系统托盘常驻图标（后台运行时右下角图标，左键打开管理后台）
    ("pystray", "pystray"),
    ("pillow", "PIL"),
]

BASE_REQUIREMENTS = [
    spec for spec, _ in REQUIRED_PACKAGES
    if not spec.startswith(("torch==", "torchvision=="))
]
if sys.platform == "darwin":
    # macOS x86_64：cryptography 51.x 只发布 arm64 轮子（不再有 x86_64 / universal2），
    # pip 会回退源码构建，需要 Rust（便携 Python 环境里没有）而在「Preparing metadata」
    # 阶段卡死/失败。它是 google-auth ← gcsfs ← syntheseus-graphium 的传递依赖，
    # 这里固定到仍提供 macosx_10_9_universal2 轮子的 44.0.2。
    BASE_REQUIREMENTS = BASE_REQUIREMENTS + ["cryptography==44.0.2"]
if sys.platform.startswith("linux"):
    # Linux 图形桌面的系统托盘（pystray 的 Xorg 后端需要 python-xlib）；
    # 服务器 / 容器内不会启用托盘，安装该纯 Python 包无副作用。
    BASE_REQUIREMENTS = BASE_REQUIREMENTS + ["python-xlib"]

# 管理后台（网关进程）最小运行依赖：只够启动 FastAPI + 化学工具，不含 PyTorch / 模型链。
# 「跳过完整安装」时只装这一组，PyTorch 与模型依赖可稍后在 Web「设置 → 本机运行环境」补装
# （POST /admin/api/environment/install → bootstrap.py --repair）。
_GATEWAY_MODULES = ("fastapi", "uvicorn", "pydantic", "multipart", "httpx", "psutil", "numpy", "rdkit")
GATEWAY_PACKAGES: List[Tuple[str, str]] = [
    (spec, mod) for spec, mod in REQUIRED_PACKAGES if mod in _GATEWAY_MODULES
]
GATEWAY_REQUIREMENTS = [spec for spec, _ in GATEWAY_PACKAGES]

STATE: Dict[str, Any] = {
    "status": "checking",
    "percent": 0.0,
    "step": "正在检查运行环境",
    "detail": "",
    "mode": "auto",
    "effective_mode": "",
    "mirror": "auto",
    "gpu": {},
    "plan": {},
    "runtime_python": "",
    "models_dir": "",
    "missing": [],
    "logs": [],
    "error": "",
    "started_at": time.time(),
    "confirmed": False,
    "can_cancel": False,
    "cancelled": False,
    "rehearse": False,
    "done": False,
    "admin_ready": False,
    "skipped": False,
    "can_skip": True,
    "skip_reason": "",
    "download": None,
}
_LOCK = threading.Lock()
_INSTALL_STARTED = False
_SKIP_STARTED = False
_INSTALL_THREAD: Optional[threading.Thread] = None
# --repair（管理后台「补装/修复运行环境」）时把 STATE 持续写入该文件，供网关轮询进度；普通模式为 None
STATUS_FILE: Optional[Path] = None
# 是否响应 data/bootstrap/cancel.flag（管理后台「离线导入 GPU 安装包」的取消按钮写入该文件）
CANCEL_FLAG_WATCH = False
CANCEL = threading.Event()
ACTIVE_PROCS: List[subprocess.Popen] = []
RUNTIME_CREATED_BY_INSTALL = False
REHEARSE = False
REHEARSE_PORT = 18081

# 页面关闭检测：页面每 700ms 轮询 /api/status；若安装中连续 PAGE_ALIVE_TIMEOUT 秒
# 没有任何轮询（浏览器标签被关闭 / 进程被杀），自动按「终止安装 + 清理残留」处理。
PAGE_ALIVE_TIMEOUT = 8.0
PAGE_CLOSED = False


class InstallCancelled(Exception):
    """用户主动终止安装。"""


def _check_cancel() -> None:
    if CANCEL.is_set():
        raise InstallCancelled("用户已终止安装")
    # 离线 GPU 包导入等由管理后台触发的任务：后台「取消」写 cancel.flag；
    # 只在明确开启监视的子进程任务里检查（普通安装流程仍由页面心跳/按钮控制 CANCEL 事件）。
    if CANCEL_FLAG_WATCH and (BOOT_DIR / "cancel.flag").is_file():
        try:
            (BOOT_DIR / "cancel.flag").unlink()
        except OSError:
            pass
        CANCEL.set()
        raise InstallCancelled("用户已取消")


def _kill_proc(proc: subprocess.Popen) -> None:
    """连同子进程一起结束 pip，避免残留后台进程。"""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=5, **_nowin())
        else:
            import signal
            try:
                # 子进程以 start_new_session 启动（自成进程组），用 killpg 才能把
                # pip 派生的构建/下载子进程一并杀掉；若未建独立组则退回 kill。
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def _nowin() -> Dict[str, Any]:
    """Windows 下隐藏子进程控制台窗口（CREATE_NO_WINDOW），其它平台返回空。"""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _subproc_kwargs() -> Dict[str, Any]:
    """Popen 的平台差异参数。

    - Windows：传 CREATE_NO_WINDOW，避免管理后台（pythonw 无控制台进程）触发
      bootstrap 时弹出 cmd 黑窗；pip 输出已通过管道读取，不需要可见控制台。
    - Linux/macOS：用独立进程组，便于终止时连同子进程一起清掉。
    """
    if os.name == "nt":
        return _nowin()
    return {"start_new_session": True}


def _env_with_scripts(py: Optional[Path] = None) -> Dict[str, str]:
    """返回子进程环境变量，并把目标 Python 的 Scripts 目录补进 PATH。

    便携 Python 放在 runtime/ 下，其 Scripts（Windows）或 bin（POSIX）目录不在系统 PATH 里；
    不补的话 pip 每次安装带入口脚本的包（sympy→isympy.exe、numpy→f2py.exe、torch→torchrun.exe）
    都会打印「... is installed in ... which is not on PATH」的 WARNING，既吵又容易让用户以为
    安装出错；同时安装后这些脚本也无法直接按名字调用。
    """
    env = os.environ.copy()
    try:
        base = Path(py).resolve().parent if py else None
    except OSError:
        base = None
    cands: List[Path] = []
    if base is not None:
        cands = [base / "Scripts", base] if os.name == "nt" else [base / "bin", base]
    path_key = "PATH"
    old = env.get(path_key, "")
    parts = [p for p in old.split(os.pathsep) if p]
    added = []
    for c in cands:
        s = str(c)
        if c.is_dir() and s not in parts and s not in added:
            added.append(s)
    if added:
        env[path_key] = os.pathsep.join(added + parts)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _kill_all_procs() -> None:
    for p in list(ACTIVE_PROCS):
        if p is not None and p.poll() is None:
            _kill_proc(p)


def set_confirmed(mode: str = "auto", mirror: str = "auto", models_dir: str = "") -> None:
    """记录用户已点击「确定安装」，用于 start.bat 衔接时避免重复确认。"""
    try:
        BOOT_DIR.mkdir(parents=True, exist_ok=True)
        CONFIRM_FILE.write_text(
            json.dumps({"at": time.time(), "mode": mode, "mirror": mirror,
                        "models_dir": models_dir}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def load_confirmed() -> Optional[Dict[str, Any]]:
    try:
        if not CONFIRM_FILE.is_file():
            return None
        data = json.loads(CONFIRM_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or time.time() - float(data.get("at", 0)) > 12 * 3600:
            return None
        return data
    except Exception:  # noqa: BLE001
        return None


def clear_confirmed() -> None:
    try:
        CONFIRM_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def skip_file() -> Path:
    """「跳过完整安装」标记文件路径（随 BOOT_DIR 变化，REHEARSE 时也指向演练目录）。"""
    return BOOT_DIR / "skip.flag"


def set_skip_flag(reason: str = "") -> None:
    """记录用户选择「先跳过完整安装、进入管理后台稍后补装」。

    该文件会被 start.bat / start.sh 读取：存在时不再把基础依赖检查失败当作
    阻塞条件，直接尝试拉起管理后台（缺 torch/模型时网关仍可启动并展示设置页）。
    """
    try:
        BOOT_DIR.mkdir(parents=True, exist_ok=True)
        skip_file().write_text(json.dumps({"at": time.time(), "reason": reason}, ensure_ascii=False),
                               encoding="utf-8")
    except OSError:
        pass


def clear_skip_flag() -> None:
    try:
        skip_file().unlink(missing_ok=True)
    except OSError:
        pass


def save_models_dir(models_dir: str) -> None:
    """把安装阶段选择的模型权重目录写入 Web 启动配置（DB 优先，之后仍可在 Web 设置更改）。"""
    if REHEARSE:
        return
    text = str(models_dir or "").strip()
    if not text:
        return
    if "\x00" in text or any(ch in text for ch in '<>"|?*'):
        raise ValueError("模型权重目录包含非法字符")

    BOOT_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DATA_DIR / "infer.sqlite3"), timeout=3.0)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.execute(
            "INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ("rs:MODELS_DIR", json.dumps(text, ensure_ascii=False)),
        )
        con.commit()
    finally:
        con.close()
    set_state(models_dir=text)


def cleanup_residuals(remove_incomplete_runtime: bool = True) -> List[str]:
    """删除安装中断残留：.part、临时压缩包、解压临时目录、wheel 缓存、取消标记。

    注意：
    - 不能删除 confirmed —— 用户点击「确定安装」后 start.bat 会重新进入
      bootstrap.py，若在这里删掉确认文件，流程会退回确认页、丢失已选模型目录。
      confirmed 只在安装成功或被用户终止时由 clear_confirmed() 显式清理。
    - 这里只删「临时/半成品」产物；已装好的 runtime/ 按 python.exe 是否存在判定。
    - Windows 上文件可能被刚结束的 pip/杀毒短暂占用（WinError 5/32），统一带重试，
      避免「点了清理但删不掉」。
    """
    removed: List[str] = []
    if BOOT_DIR.is_dir():
        # 注意：skip.flag 不在此列——每次启动 --check 都会调用本函数，删了会让「跳过安装」
        # 状态丢失（管理后台仍在跑但 start.bat 又弹回安装页）。它只在完整安装成功时清除。
        for pattern in ("*.part", "*.part.*", "*.tar.gz", "start.flag", "cancel.flag",
                        "cleanup.flag", "report-*.json"):
            for p in sorted(BOOT_DIR.glob(pattern)):
                if _unlink_retry(p):
                    removed.append(p.name)
        for pat in ("dl-*", "wheels-*", "gpu-pkg-*"):
            for p in sorted(BOOT_DIR.glob(pat)):
                if p.is_dir() and _rmtree_retry(p):
                    removed.append(p.name)
    for p in sorted(ROOT.glob("runtime-extract-*")):
        if p.is_dir() and _rmtree_retry(p):
            removed.append(p.name)
    if remove_incomplete_runtime and not REHEARSE and RUNTIME_DIR.exists() and runtime_python() is None:
        if _rmtree_retry(RUNTIME_DIR):
            removed.append("runtime/")
    return removed


def _unlink_retry(path: Path, tries: int = 6, delay: float = 0.25) -> bool:
    """删除单个文件，Windows 上被占用时短暂重试；成功（或本就不存在）返回 True。"""
    for i in range(tries):
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if i == tries - 1:
                return False
            time.sleep(delay)
    return False


def _rmtree_retry(path: Path, tries: int = 8, delay: float = 0.3) -> bool:
    """递归删除目录，带重试（处理 pip 退出瞬间句柄未释放 / 只读文件）；成功或不存在返回 True。"""
    for i in range(tries):
        if not path.exists():
            return True
        try:
            def _onerror(func: Any, p: str, _exc: Any) -> None:
                try:
                    os.chmod(p, 0o700)
                    func(p)
                except OSError:
                    pass

            shutil.rmtree(path, onerror=_onerror)
            if not path.exists():
                return True
        except OSError:
            pass
        time.sleep(delay)
    return not path.exists()


def _finalize_cancel(reason: str = "用户终止安装") -> Dict[str, Any]:
    """统一的终止收尾：确保残留目录被彻底清理（含重试），并刷新状态。"""
    removed: List[str] = []
    try:
        _kill_all_procs()
    except Exception:  # noqa: BLE001
        pass
    # 等待被杀进程句柄释放后再清理，避免 Windows 上删不掉刚被 pip 占用的文件
    time.sleep(0.4)
    try:
        if RUNTIME_CREATED_BY_INSTALL and not REHEARSE and RUNTIME_DIR.exists():
            _rmtree_retry(RUNTIME_DIR)
        removed = cleanup_residuals(remove_incomplete_runtime=True)
    finally:
        clear_confirmed()
    return {"removed": removed, "reason": reason}


def request_cancel(reason: str = "用户终止安装") -> Dict[str, Any]:
    """终止正在进行的安装，并清理所有未完成产物（幂等，可被页面按钮/关页检测重复调用）。"""
    global _INSTALL_STARTED, RUNTIME_CREATED_BY_INSTALL, PAGE_CLOSED
    CANCEL.set()
    if reason != "用户终止安装":
        PAGE_CLOSED = True
    removed = _finalize_cancel(reason)["removed"]
    _INSTALL_STARTED = False
    set_state(status="cancelled", percent=0.0, step="已终止安装",
              detail="残留文件已清理，可重新点击「确定安装」",
              can_cancel=False, cancelled=True, confirmed=False, error="")
    log(reason + "，已清理残留：" + (", ".join(removed) or "无"))
    return {"ok": True, "removed": removed, "status": "cancelled"}


def build_plan(py: Optional[Path], deps: Dict[str, Any], gpu: Dict[str, Any],
               mode: str, mirror: str, force: bool) -> Dict[str, Any]:
    """构建安装计划。mode=auto 时按检测结果自动选择：支持 GPU 默认 GPU，否则 CPU。"""
    if mode == "gpu":
        effective = "gpu" if gpu.get("can_gpu", gpu.get("available")) else "cpu"
    elif mode == "cpu":
        effective = "cpu"
    else:
        effective = "gpu" if gpu.get("can_gpu") else "cpu"
    need_python = py is None or force
    torch_label = (
        "GPU 版 PyTorch 2.2.2+cu121（CUDA 12.1，GPU 首选）" if effective == "gpu"
        else "CPU 版 PyTorch 2.2.2（无可用 GPU 时默认）"
    )
    return {
        "need_python": need_python,
        "python_mb": 35 if need_python else 0,
        "torch": torch_label,
        "packages": len(BASE_REQUIREMENTS),
        "mode": mode,
        "effective_mode": effective,
        "mirror": mirror or "auto",
        "mirror_resolved": _MIRROR_CACHE.get("data", [{}])[0].get("name") if _MIRROR_CACHE.get("data") else "",
        "estimated_mb": (35 if need_python else 0) + (2100 if effective == "gpu" else 260),
        "gpu_name": gpu.get("name") or "未检测到",
        "gpu_optional": True,
    }


# --------------------------------------------------------------------------- 基础工具
def _status_payload() -> Dict[str, Any]:
    """供 /api/status 与 --repair 状态文件使用的状态快照（持锁拷贝）。"""
    with _LOCK:
        data = dict(STATE)
        data["logs"] = list(STATE["logs"])
    return data


def _write_status_file() -> None:
    """--repair 模式把状态写入 data/bootstrap/status.json，供管理后台轮询进度。"""
    if STATUS_FILE is None:
        return
    try:
        tmp = STATUS_FILE.with_name(STATUS_FILE.name + ".tmp")
        tmp.write_text(json.dumps(_status_payload(), ensure_ascii=False, default=str), encoding="utf-8")
        os.replace(tmp, STATUS_FILE)
    except OSError:
        pass


def log(msg: str) -> None:
    line = time.strftime("%H:%M:%S") + "  " + msg
    with _LOCK:
        STATE["logs"].append(line)
        if len(STATE["logs"]) > 120:
            del STATE["logs"][:-100]
    try:
        BOOT_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001
        pass
    _write_status_file()


def set_state(**kwargs: Any) -> None:
    with _LOCK:
        STATE.update(kwargs)
    _write_status_file()


def _run_with_watchdog(proc: subprocess.Popen, prefix: str, timeout: float,
                       on_line: Optional[Any] = None) -> int:
    """读取子进程输出直到退出；超过 timeout 秒未退出则强杀并返回 -9。

    不用 `for raw in proc.stdout` 直接读：当子进程阻塞在连接超时/重试时，管道里
    没有数据，`for` 会一直卡住，导致外层 wait(timeout=...) 永远执行不到（实测黑洞
    索引 100 秒仍不返回）。这里用后台线程逐行读取 + 主线程按 deadline 轮询。
    """
    import queue as _queue

    q: "_queue.Queue[Any]" = _queue.Queue()

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                q.put(raw)
        except Exception:  # noqa: BLE001
            pass
        finally:
            q.put(None)

    threading.Thread(target=_reader, daemon=True).start()
    t0 = time.time()
    last_activity = t0
    while True:
        try:
            item = q.get(timeout=0.3)
        except _queue.Empty:
            item = "__empty__"
        now = time.time()
        if item == "__empty__":
            if now - t0 >= timeout:
                try:
                    _kill_proc(proc)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    proc.wait(timeout=5)
                except Exception:  # noqa: BLE001
                    pass
                return -9
            if now - last_activity >= 5.0:
                try:
                    set_state(detail=f"{prefix} · 已等待 {int(now - t0)} 秒"
                                     f"（暂无新输出，镜像可能较慢；超时 {int(timeout)} 秒后自动换源）")
                except Exception:  # noqa: BLE001
                    pass
            continue
        if item is None:
            break
        _check_cancel()
        last_activity = now
        if on_line is not None:
            try:
                on_line(str(item).rstrip("\r\n"), now)
            except Exception:  # noqa: BLE001
                pass
    try:
        return proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            _kill_proc(proc)
        except Exception:  # noqa: BLE001
            pass
        return -9


def _kv_setting(con: Any, name: str) -> str:
    """读取 Web 设置（rs:<NAME>），兼容旧版 env:RETROSIN_<NAME>。"""
    for key in ("rs:" + name, "env:RETROSIN_" + name):
        row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        if row:
            val = json.loads(row[0]) if isinstance(row[0], str) else row[0]
            return str(val or "").strip()
    return ""


def gateway_port() -> int:
    if REHEARSE:
        return REHEARSE_PORT
    try:
        db = DATA_DIR / "infer.sqlite3"
        if db.is_file():
            con = sqlite3.connect("file:" + db.as_posix() + "?mode=ro", uri=True, timeout=1.0)
            try:
                val = _kv_setting(con, "PORT")
                if val:
                    return int(val)
            finally:
                con.close()
    except Exception:  # noqa: BLE001
        pass
    return 8001


def runtime_python() -> Optional[Path]:
    if os.name == "nt":
        cand = RUNTIME_DIR / "python.exe"
        return cand if cand.is_file() else None
    for rel in ("bin/python", "bin/python3", "python"):
        cand = RUNTIME_DIR / rel
        if cand.is_file():
            return cand
    return None


def _portable_platform_key() -> Tuple[str, str]:
    """便携 Python 的目标平台键。

    Apple Silicon（darwin arm64）：PyG 扩展（torch_scatter / torch_sparse / torch_cluster）
    在 data.pyg.org 只有 macosx_11_0_x86_64 预编译轮子、没有 arm64 轮子；源码编译又依赖
    Xcode 工具链。统一改用 x86_64 便携 Python + Rosetta 2 运行（CPU 推理可用），
    避免正版 Apple Silicon Mac 在 PyG 扩展步骤必然失败。
    """
    plat, mach = sys.platform, platform.machine()
    if plat == "darwin" and mach == "arm64":
        return (plat, "x86_64")
    return (plat, mach)


def _rosetta_ready() -> bool:
    """Apple Silicon 上是否已安装 Rosetta 2（运行 x86_64 依赖的前提）。"""
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return True
    try:
        r = subprocess.run(["/usr/bin/arch", "-x86_64", "/usr/bin/true"],
                           capture_output=True, timeout=8, **_nowin())
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


_darwin_gpu_cache: Dict[str, Any] = {"at": 0.0, "names": []}


def _nvidia_smi_path() -> Optional[str]:
    """查找 nvidia-smi：PATH 优先，找不到时兜底常见安装位置（Linux 驱动目录 / Windows System32 / WSL）。"""
    exe = shutil.which("nvidia-smi")
    if exe:
        return exe
    cands: List[str] = []
    if os.name == "nt":
        for env_key in ("SystemRoot", "windir"):
            base = os.environ.get(env_key)
            if base:
                cands.append(os.path.join(base, "System32", "nvidia-smi.exe"))
        cands.append(r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe")
    else:
        cands += [
            "/usr/bin/nvidia-smi",
            "/usr/local/bin/nvidia-smi",
            "/usr/local/nvidia/bin/nvidia-smi",
            "/opt/nvidia/bin/nvidia-smi",
            "/usr/lib/wsl/lib/nvidia-smi",
        ]
    for cand in cands:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _darwin_nvidia_names() -> List[str]:
    """macOS 下从 system_profiler 读取 NVIDIA 显卡型号。

    仅用于提示「机器上有显卡但 macOS 无法用 CUDA」，不能作为可用 GPU 加速。
    结果缓存 60 秒，避免安装页反复轮询时重复调用 system_profiler。
    """
    now = time.time()
    if _darwin_gpu_cache["names"] and now - float(_darwin_gpu_cache["at"] or 0.0) < 60.0:
        return list(_darwin_gpu_cache["names"])
    names: List[str] = []
    try:
        r = subprocess.run(
            ["system_profiler", "SPDisplaysDataType"],
            capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace", **_nowin(),
        )
        for line in (r.stdout or "").splitlines():
            m = re.match(r"\s*(?:Chipset Model|芯片组型号)\s*:\s*(.+?)\s*$", line)
            if m and "nvidia" in m.group(1).lower() and m.group(1) not in names:
                names.append(m.group(1))
    except Exception:  # noqa: BLE001
        names = []
    _darwin_gpu_cache["at"] = now
    _darwin_gpu_cache["names"] = names
    return list(names)


def _linux_nvidia_pci_name() -> str:
    """Linux 下用 lspci 找 NVIDIA 显卡型号（区分「没有显卡」与「有显卡但缺驱动 / nvidia-smi 不在 PATH」）。"""
    try:
        lspci = shutil.which("lspci") or "/usr/sbin/lspci"
        if not os.path.isfile(lspci):
            return ""
        r = subprocess.run([lspci], capture_output=True, text=True, timeout=5,
                           encoding="utf-8", errors="replace", **_nowin())
        for line in (r.stdout or "").splitlines():
            low = line.lower()
            if "nvidia" in low and ("vga" in low or "3d controller" in low or "display" in low):
                # 形如 "01:00.0 VGA compatible controller: NVIDIA Corporation AD104 [GeForce RTX 4070] (rev a1)"
                tail = line.split(": ", 1)[-1].strip()
                m = re.search(r"\[([^\]]+)\]", tail)
                if m and any(k in m.group(1) for k in ("GeForce", "RTX", "GTX", "Quadro", "Tesla", "NVIDIA")):
                    name = m.group(1).strip()
                    if not name.upper().startswith("NVIDIA"):
                        name = "NVIDIA " + name
                    return name[:80]
                return ("NVIDIA " + tail if not tail.lower().startswith("nvidia") else tail)[:80]
    except Exception:  # noqa: BLE001
        pass
    return ""


def detect_gpu() -> Dict[str, Any]:
    """检测可用的 GPU 加速能力（按平台给出对应提示）。

    - Linux / Windows：存在 NVIDIA GPU 且驱动 CUDA ≥ 12.1 时首选 GPU 版（recommended=gpu），否则 CPU。
    - macOS：系统本身不支持 NVIDIA CUDA（无论是否插着 NVIDIA 显卡），始终 CPU 版，并在 reason 里说明原因。
    """
    info: Dict[str, Any] = {"available": False, "name": "", "vram_gb": 0.0, "driver": "",
                            "cuda": "", "recommended": "cpu", "can_gpu": False, "reason": ""}
    smi = _nvidia_smi_path()
    if not smi:
        if sys.platform == "darwin":
            names = _darwin_nvidia_names()
            if names:
                info["name"] = names[0]
                info["reason"] = (
                    "检测到 %s，但 macOS 不支持 NVIDIA CUDA（没有 nvidia-smi 驱动），无法使用 NVIDIA GPU 加速；"
                    "将安装 macOS 版 PyTorch（Apple 芯片可用时自动启用 MPS 加速，否则 CPU 运行）；"
                    "如需 NVIDIA GPU 加速请在 Linux 或 Windows 上运行" % names[0]
                )
            else:
                info["reason"] = (
                    "macOS 不支持 NVIDIA CUDA 加速，将安装 macOS 版 PyTorch"
                    "（Apple 芯片 MPS 可用时自动启用，否则 CPU 运行）；"
                    "如需 NVIDIA GPU 加速请在 Linux 或 Windows 上运行"
                )
            return info
        if sys.platform.startswith("linux"):
            hw = _linux_nvidia_pci_name()
            if hw:
                info["name"] = hw
                info["reason"] = (
                    "检测到 NVIDIA 显卡（%s），但未找到 nvidia-smi：NVIDIA 驱动未安装或不在 PATH，"
                    "将安装 CPU 版；安装驱动（CUDA ≥ 12.1）后重新运行 ./start.sh 即可自动识别 GPU" % hw
                )
            else:
                info["reason"] = "未检测到 NVIDIA 显卡与 nvidia-smi，将安装 CPU 版（可随时在 Web 设置中换装 GPU 版）"
            return info
        info["reason"] = "未检测到 nvidia-smi（未安装 NVIDIA 显卡驱动），将安装 CPU 版（可随时在 Web 设置中换装 GPU 版）"
        return info
    try:
        r = subprocess.run([smi], capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace", **_nowin())
        text = (r.stdout or "") + (r.stderr or "")
        if r.returncode != 0:
            info["reason"] = "nvidia-smi 不可用，将安装 CPU 版"
            return info
        cuda_match = re.search(r"CUDA Version:\s*([0-9]+(?:\.[0-9]+)?)", text)
        if not cuda_match:
            # 新版驱动（NVIDIA-SMI 5xx/6xx）改为 "CUDA UMD Version: x.y" / "CUDA Driver Version: x.y"
            cuda_match = re.search(
                r"CUDA(?:\s+(?:UMD|Driver))?\s+Version\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)", text)
        if cuda_match:
            info["cuda"] = cuda_match.group(1)
        q = subprocess.run(
            [smi, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace", **_nowin(),
        )
        first = (q.stdout or "").strip().splitlines()[0] if q.stdout.strip() else ""
        parts = [x.strip() for x in first.split(",")]
        if len(parts) >= 1:
            info["name"] = parts[0]
        if len(parts) >= 2:
            try:
                info["vram_gb"] = round(float(parts[1]) / 1024.0, 1)
            except ValueError:
                pass
        if len(parts) >= 3:
            info["driver"] = parts[2]
        info["available"] = bool(info["name"])
        cuda_ok = True
        if info["available"] and info["cuda"]:
            try:
                cuda_ok = tuple(int(x) for x in info["cuda"].split(".")) >= (12, 1)
            except ValueError:
                cuda_ok = True
        info["can_gpu"] = bool(info["available"] and cuda_ok)
        if info["can_gpu"]:
            # 支持 GPU 时默认设为 GPU 首选；用户仍可在页面手动改选 CPU
            info["recommended"] = "gpu"
            info["reason"] = "检测到可用 NVIDIA GPU，默认首选 GPU 版（CUDA 12.1）；也可手动改选 CPU 版"
        elif info["available"]:
            info["reason"] = "驱动 CUDA 版本低于 12.1，GPU 版不可用（将安装 CPU 版）"
        else:
            info["reason"] = "未识别到可用 GPU，将安装 CPU 版"
        return info
    except Exception as exc:  # noqa: BLE001
        info["reason"] = "GPU 检测失败：" + str(exc)[:120]
        return info


def _probe_cuda(py: Path) -> Optional[bool]:
    """单独探测 torch + CUDA 状态。返回 None 表示 torch 未安装。"""
    code = (
        "import json\n"
        "try:\n"
        "    import torch\n"
        "    print(json.dumps({'installed': True, 'cuda': bool(torch.cuda.is_available()), 'version': getattr(torch, '__version__', '')}))\n"
        "except Exception as exc:\n"
        "    print(json.dumps({'installed': False, 'cuda': False, 'error': str(exc)[:160]}))\n"
    )
    try:
        r = subprocess.run([str(py), "-c", code], capture_output=True, text=True, timeout=120,
                           encoding="utf-8", errors="replace", **_nowin())
        if r.returncode != 0:
            return None
        data = json.loads((r.stdout or "").strip().splitlines()[-1])
        if not data.get("installed"):
            return None
        return bool(data.get("cuda"))
    except Exception:  # noqa: BLE001
        return None


def check_deps(py: Path) -> Dict[str, Any]:
    """在目标 Python 中检查所有依赖是否可 import，并探测 torch/CUDA。"""
    code = (
        "import importlib.util, json, sys\n"
        "mods = " + json.dumps([m for _, m in REQUIRED_PACKAGES]) + "\n"
        "missing = []\n"
        "for m in mods:\n"
        "    try:\n"
        "        if importlib.util.find_spec(m) is None: missing.append(m)\n"
        "    except Exception: missing.append(m)\n"
        "torch_installed = False\n"
        "cuda = False\n"
        "torch_version = ''\n"
        "try:\n"
        "    import torch\n"
        "    torch_installed = True\n"
        "    torch_version = str(getattr(torch, '__version__', ''))\n"
        "    cuda = bool(torch.cuda.is_available())\n"
        "except Exception: pass\n"
        "print(json.dumps({'missing': missing, 'cuda': cuda, 'torch': torch_installed, 'torch_version': torch_version, 'python': sys.version.split()[0]}))\n"
    )
    try:
        r = subprocess.run([str(py), "-c", code], capture_output=True, text=True, timeout=180,
                           encoding="utf-8", errors="replace", **_nowin())
        if r.returncode != 0:
            return {"ok": False, "missing": [m for _, m in REQUIRED_PACKAGES], "cuda": False,
                    "torch": False, "torch_version": "", "python": "", "error": r.stderr[-300:]}
        data = json.loads(r.stdout.strip().splitlines()[-1])
        data["ok"] = not data["missing"]
        return data
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "missing": [m for _, m in REQUIRED_PACKAGES], "cuda": False,
                "torch": False, "torch_version": "", "python": "", "error": str(exc)[:200]}


def check_gateway(py: Optional[Path] = None) -> Dict[str, Any]:
    """检查「管理后台（网关）能否启动」所需的最小依赖：不含 PyTorch 与模型链。

    只要 FastAPI/uvicorn/rdkit 等核心包可 import，网关就能启动并展示设置页；
    此时即使用户跳过了完整安装，也可以先进入管理后台，稍后在「设置 → 本机运行环境」补装。
    """
    py = py or runtime_python()
    mods = [m for _, m in GATEWAY_PACKAGES]
    if py is None:
        return {"ok": False, "missing": mods, "python": "", "torch": False}
    code = (
        "import importlib.util, json, sys\n"
        "missing = []\n"
        "for m in " + json.dumps(mods) + ":\n"
        "    try:\n"
        "        if importlib.util.find_spec(m) is None: missing.append(m)\n"
        "    except Exception: missing.append(m)\n"
        "print(json.dumps({'missing': missing, 'python': sys.version.split()[0]}))\n"
    )
    try:
        r = subprocess.run([str(py), "-c", code], capture_output=True, text=True, timeout=60,
                           encoding="utf-8", errors="replace", **_nowin())
        if r.returncode != 0:
            return {"ok": False, "missing": mods, "python": "", "error": r.stderr[-300:]}
        data = json.loads(r.stdout.strip().splitlines()[-1])
        data["ok"] = not data["missing"]
        return data
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "missing": mods, "python": "", "error": str(exc)[:200]}


# --------------------------------------------------------------------------- 镜像测速（自动选最快）
_MIRROR_CACHE: Dict[str, Any] = {"at": 0.0, "data": None}
_TORCH_INDEX_CACHE: Dict[str, Dict[str, Any]] = {}


def _http_get(url: str, timeout: float, limit: int = 0, method: str = "GET", deadline: float = 0.0):
    """带 UA 的简单 GET（limit>0 时最多读取 limit 字节）；返回 (bytes, headers)。

    deadline>0 时为「总时限」：从发起请求开始计时，到时限即停（socket 超时只约束单次
    读阻塞，慢速滴流仍可能拖很久）。仅读满 limit / 到 deadline 就返回已读部分；
    一个字节都没读到且超时则抛异常。调用方自行容忍短数据。
    """
    req = urllib.request.Request(
        url, method=method,
        headers={"User-Agent": "RetroSyn-Node-Bootstrap/" + VERSION, "Accept": "*/*"},
    )
    if deadline <= 0:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(limit) if limit > 0 else resp.read()
            return data, resp.headers
    end = time.time() + deadline
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        chunks: List[bytes] = []
        got = 0
        while got < limit:
            left = end - time.time()
            if left <= 0:
                break
            try:
                want = min(65536, limit - got)
                # read1：有数据就返回，避免 read(n) 等满 n 字节导致 deadline 失效
                chunk = resp.read1(want) if hasattr(resp, "read1") else resp.read(want)
            except (socket.timeout, TimeoutError):
                break
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
        data = b"".join(chunks)
        if not data:
            raise TimeoutError("no data within %.1fs" % deadline)
        return data, resp.headers


def _speed_probe(url: str, timeout: float, max_bytes: int) -> Tuple[float, "int"]:
    """实测单个 URL 的下载速度（字节/秒）+ 读取字节数；失败返回 (0.0, 0)。

    以「读到 max_bytes 或到总时限」中先发生者为准：慢源读满 max_bytes 才停会
    把探测拖到超时；提前返回时按已读字节/耗时折算，仍然是真实吞吐。
    """
    t0 = time.time()
    try:
        data, _headers = _http_get(url, timeout, limit=max_bytes, deadline=max(1.0, timeout))
        got = len(data)
        used = max(0.05, time.time() - t0)
        if got <= 0:
            return 0.0, 0
        return got / used, got
    except Exception:  # noqa: BLE001
        return 0.0, 0


def _pick_probe_link(text: str, simple: str) -> str:
    """从索引页 HTML 里挑一个可测速的包文件链接（优先 .whl，其次 .tar.gz）。"""
    hrefs = [h.split("#")[0].split("?")[0] for h in re.findall(r'href="([^"]+)"', text)]
    whl = [h for h in hrefs if h.split("?")[0].lower().endswith(".whl")]
    tar = [h for h in hrefs if h.split("?")[0].lower().endswith((".tar.gz", ".tgz", ".zip"))]
    picked = (whl or tar or [None])[0]
    if not picked:
        return ""
    if picked.startswith("//"):
        return urllib.parse.urlparse(simple).scheme + ":" + picked
    if picked.startswith("/"):
        parsed = urllib.parse.urlparse(simple)
        return parsed.scheme + "://" + parsed.netloc + picked
    if not picked.startswith("http"):
        return urllib.parse.urljoin(simple, picked)
    return picked


def _probe_index_speed(base: str, timeout: float, max_bytes: int) -> Tuple[float, int]:
    """直接测「索引页 + 包文件」的综合速度，避免只测索引导致预估失真。

    索引页只读前 INDEX_PAGE_PROBE_BYTES 字节（首个 wheel 链接在前部，读整页只会被慢源拖死），
    且每次网络操作都有总时限，单个慢镜像不会拖住整轮测速。
    """
    simple = base.rstrip("/") + "/"
    try:
        html, _ = _http_get(simple + SPEED_PROBE_PACKAGES[0] + "/", timeout,
                            limit=INDEX_PAGE_PROBE_BYTES, deadline=min(timeout, 3.0))
        if not html:
            return 0.0, 0
        link = _pick_probe_link(html.decode("utf-8", "replace"), simple)
        if not link:
            # 索引页没解析到包文件就无法测真实吞吐（如返回 HTML 错误页/跳转页），
            # 不能拿索引页大小当成下载速度，否则会误选慢源。
            return 0.0, 0
        pkg_speed, got = _speed_probe(link, timeout, max_bytes)
        if got <= 0:
            return 0.0, 0
        return pkg_speed, got
    except Exception:  # noqa: BLE001
        return 0.0, 0


def _probe_one(base: str, timeout: float, max_bytes: int, tries: int = 2) -> Tuple[float, int]:
    """同一镜像重试几次取最快值：镜像偶发慢响应/超时会低估真实速度。"""
    best_speed, best_bytes = 0.0, 0
    for _i in range(max(1, tries)):
        speed, got = _probe_index_speed(base, timeout, max_bytes)
        if speed > best_speed:
            best_speed, best_bytes = speed, got
        if speed > 0:
            break
    return best_speed, best_bytes


def speed_test_mirrors(candidates: Optional[List[Tuple[str, str]]] = None,
                       timeout: float = 0, max_bytes: int = 0) -> List[Dict[str, Any]]:
    """并行测速所有候选镜像，返回按速度降序排列的结果（带 6 小时进程内缓存）。

    总等待有上限（SPEED_TEST_DEADLINE）：到点仍未返回的慢源按 0 处理，不阻塞安装流程。
    """
    global _MIRROR_CACHE
    now = time.time()
    if candidates is None and _MIRROR_CACHE["data"] and now - float(_MIRROR_CACHE["at"]) < AUTO_MIRROR_CACHE_SECONDS:
        return list(_MIRROR_CACHE["data"])
    pool = candidates if candidates is not None else MIRROR_CANDIDATES
    timeout = timeout or SPEED_TIMEOUT
    max_bytes = max_bytes or SPEED_MAX_BYTES
    results: List[Dict[str, Any]] = []
    budget = max(SPEED_TEST_DEADLINE, timeout + 1.0)
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=min(5, max(1, len(pool))))
    try:
        futs = {ex.submit(_probe_one, url, timeout, max_bytes): (name, url) for name, url in pool}
        done_names: set = set()
        try:
            for fut in concurrent.futures.as_completed(futs, timeout=budget):
                name, url = futs[fut]
                done_names.add(name)
                try:
                    speed, got = fut.result()
                except Exception:  # noqa: BLE001
                    speed, got = 0.0, 0
                results.append({"name": name, "url": url, "speed": round(speed / 1024 / 1024, 2),
                                "bytes": got})
        except concurrent.futures.TimeoutError:
            pass  # 到总时限仍未返回的慢源按 0 分处理
        for name, url in pool:
            if name not in done_names:
                results.append({"name": name, "url": url, "speed": 0.0, "bytes": 0})
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    results.sort(key=lambda x: (-x["speed"], x["name"]))
    if candidates is None:
        _MIRROR_CACHE = {"at": now, "data": list(results)}
    return results


def pick_mirror(prefer: str = "auto", log_result: bool = True) -> str:
    """返回镜像名：prefer 为具体名时直接用，auto 时实测选最快（失败回退 pypi）。"""
    if prefer and prefer != "auto":
        return prefer if prefer in MIRRORS else "pypi"
    try:
        rows = speed_test_mirrors()
    except Exception:  # noqa: BLE001
        rows = []
    if log_result:
        detail = " · ".join(f"{r['name']}={r['speed']:.2f}MB/s" for r in rows[:5])
        log("镜像测速完成：" + (detail or "全部失败，回退官方源"))
    for r in rows:
        if r["speed"] > 0 and r["name"] in MIRRORS:
            return r["name"]
    return "pypi"


def _pypi_index_candidates(preferred: str = "") -> List[str]:
    """解析普通 PyPI 依赖时可用的索引顺序：测速最快镜像优先，其次用户传入的索引与官方源。

    安装主流程的 index 由 pick_mirror 选出，正常就是测速最快的那个；但用户显式指定
    --mirror 或测速被缓存/失败时，index 可能不是最快的（例如 pypi.org 0.06MB/s）。
    这里重新按缓存/测速结果排序，把最快的放前面，并保留 preferred 与 pypi 作为兜底。
    没有测速缓存时（例如 --repair 之外的单独调用）主动测一次，避免盲选慢源。
    官方 pypi.org 放最后：实测它解析同样的 8 个依赖可能耗 4 分钟（其他镜像 8~13 秒）。
    """
    out: List[str] = []
    if not _MIRROR_CACHE.get("data"):
        try:
            speed_test_mirrors()
        except Exception:  # noqa: BLE001
            pass
    if _MIRROR_CACHE.get("data"):
        for r in _MIRROR_CACHE["data"]:
            if r.get("speed", 0) > 0 and r.get("name") in MIRRORS and r.get("name") != "pypi":
                url = MIRRORS[r["name"]]
                if url not in out:
                    out.append(url)
    if preferred and preferred not in out and preferred != MIRRORS["pypi"]:
        out.append(preferred)
    if MIRRORS["pypi"] not in out:
        out.append(MIRRORS["pypi"])
    return out


# PyTorch 轮子索引候选（按速度自动选择）：
# 必须是 pip 能解析的 PEP 503 索引（<index>/<包名>/ 子页列出该包全部 wheel）。
# 注意：mirrors.aliyun.com/pytorch-wheels/... 只是网页版文件目录（平铺列 .whl 链接，
# 没有 torch/ 包名子页，请求 /torch/ 返回 404），pip --index-url 解析不到任何版本，
# 不能作为 PyTorch 索引候选；SJTU 与官方源是标准 PEP 503 索引。
TORCH_INDEX = {
    "cpu": [
        "https://mirror.sjtu.edu.cn/pytorch-wheels/cpu",
        "https://download.pytorch.org/whl/cpu",
    ],
    "gpu": [
        "https://mirror.sjtu.edu.cn/pytorch-wheels/cu121",
        "https://download.pytorch.org/whl/cu121",
    ],
}


def _index_has_target(url: str, pkg: str, tag: str, timeout: float = 12.0) -> Optional[bool]:
    """校验索引（PEP 503）在 <index>/<pkg>/ 子页确实列出目标 wheel。

    只看根页不够：SJTU/官方根页只列包名子目录、不含具体文件名；
    而阿里云目录页虽然含文件名却无法被 pip 解析。所以统一按 pip 的解析方式
    检查 <index>/<pkg>/ 子页，并兼容 + / %2B / &#43; 三种编码。

    目标 wheel 链接在子页靠后位置（torch 的 cpu 子页约 370~450KB 才出现
    torch-2.2.2+cpu），所以读页要给足 4MB 上限 + 总时限；不能只读前 256KB，
    否则会把「页面靠后」误判成「缺失」。

    在页面未读完整（短于 Content-Length，说明被时限截断）时返回 None 表示无法判定，
    调用方按「未知」处理而不是按「缺失」；读取失败/被截断一律不当作「确认缺失」。
    """
    base = url.rstrip("/") + "/"
    sub = base + pkg + "/"
    try:
        html, headers = _http_get(sub, timeout, limit=INDEX_PAGE_PROBE_BYTES,
                                  deadline=min(timeout, 8.0))
        text = html.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return None
    # 文件名可能被 HTML 转义（+ → &#43;）或 URL 编码（%2B）
    needles = [f"{pkg}-{tag}", f"{pkg}-{tag}".replace("+", "&#43;"), f"{pkg}-{tag}".replace("+", "%2B")]
    if any(n in text for n in needles):
        return True
    try:
        expect = int(headers.get("Content-Length") or 0)
    except Exception:  # noqa: BLE001
        expect = 0
    if expect and len(html) < expect:
        return None  # 页面没读完（被时限截断），不能判定为缺失
    return False


def _probe_torch_speed(base: str, pkg: str, timeout: float, max_bytes: int) -> Tuple[float, int]:
    """测 PyTorch 索引的真实吞吐：取 <index>/<pkg>/ 子页里第一个 .whl 链接下载 max_bytes。

    不能复用 _probe_index_speed（它测 numpy/scipy，对 PyTorch 轮子速度无代表性，
    且官方索引页体积大、解析慢）。
    """
    simple = base.rstrip("/") + "/"
    try:
        html, _ = _http_get(simple + pkg + "/", timeout,
                            limit=INDEX_PAGE_PROBE_BYTES, deadline=min(timeout, 6.0))
        if not html:
            return 0.0, 0
        link = _pick_probe_link(html.decode("utf-8", "replace"), simple)
        if not link:
            return 0.0, 0
        return _speed_probe(link, timeout, max_bytes)
    except Exception:  # noqa: BLE001
        return 0.0, 0


def _torch_needles(tag: str) -> List[str]:
    """目标 wheel 在索引页里的三种可能写法：+ / &#43; / %2B。"""
    return ["torch-" + tag, "torch-" + tag.replace("+", "&#43;"), "torch-" + tag.replace("+", "%2B")]


def _probe_torch_index_one(cand: str, tag: str) -> Dict[str, Any]:
    """并行探测单个 PyTorch 索引：读一次 <index>/torch/ 子页同时完成「校验 + 测速」。

    此前校验与测速各读一次子页（每源两次整页读取），官方源慢时单源耗时 21s；
    合并后每个候选只读一次页面 + 下载 256KB 实测，并用总时限截断。

    ok 三态：True=含目标；False=确认不含；None=页面没读完（被时限截断）无法判定。
    """
    simple = cand.rstrip("/") + "/"
    try:
        html, headers = _http_get(simple + "torch/", SPEED_TIMEOUT * 2,
                                  limit=INDEX_PAGE_PROBE_BYTES, deadline=min(SPEED_TIMEOUT * 2, 8.0))
        text = html.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return {"name": cand, "speed": 0.0, "bytes": 0, "ok": None}
    ok: Optional[bool] = any(n in text for n in _torch_needles(tag))
    if not ok:
        try:
            expect = int(headers.get("Content-Length") or 0)
        except Exception:  # noqa: BLE001
            expect = 0
        if expect and len(html) < expect:
            ok = None  # 页面没读完，不能判定为缺失
        else:
            ok = False
    link = _pick_probe_link(text, simple)
    if not link:
        return {"name": cand, "speed": 0.0, "bytes": 0, "ok": ok}
    speed, got = _speed_probe(link, SPEED_TIMEOUT, SPEED_MAX_BYTES)
    return {"name": cand, "speed": speed, "bytes": got, "ok": ok}


def pick_torch_index(kind: str, log_result: bool = True) -> str:
    """为 PyTorch 轮子选最快索引（SJTU / 官方），带 6 小时缓存。

    各候选并行探测（含总时限）；一旦某个候选「含目标 + 实测速度达标」就立即采用并
    结束其余探测（官方源常见 0.03~0.06MB/s，等它只会白等十几秒）。
    此前串行逐个跑「校验 + 测速」，实测整段 17~54 秒，页面看起来像卡住。
    """
    key = "gpu" if kind == "gpu" else "cpu"
    now = time.time()
    cached = _TORCH_INDEX_CACHE.get(key)
    if cached and now - float(cached.get("at", 0)) < AUTO_MIRROR_CACHE_SECONDS:
        return str(cached.get("url"))
    tag = "2.2.2+cu121" if key == "gpu" else "2.2.2+cpu"
    url = TORCH_INDEX[key][0]
    try:
        cands = list(TORCH_INDEX[key])
        rows: List[Dict[str, Any]] = []
        budget = max(SPEED_TEST_DEADLINE, SPEED_TIMEOUT + 1.0)
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(cands)))
        try:
            futs = {ex.submit(_probe_torch_index_one, cand, tag): cand for cand in cands}
            done = set()
            chosen = ""
            try:
                for fut in concurrent.futures.as_completed(futs, timeout=budget):
                    cand = futs[fut]
                    done.add(cand)
                    try:
                        row = fut.result()
                    except Exception:  # noqa: BLE001
                        row = {"name": cand, "speed": 0.0, "bytes": 0, "ok": False}
                    rows.append(row)
                    # 已确认含目标且速度达标 → 直接采用，不再等慢源
                    if row.get("ok") and row.get("speed", 0) >= GOOD_PROBE_SPEED:
                        chosen = str(row["name"])
                        break
            except concurrent.futures.TimeoutError:
                pass
            if not chosen:
                # ok=True（确认含目标）优先；ok=None（页面被时限截断、无法判定，可能
                # 只是慢源没读完）仅作兜底，不把未知当成「缺失」直接排除
                valid = [r for r in rows if r.get("ok") is True]
                unknown = [r for r in rows if r.get("ok") is None]
                if valid:
                    valid_speed = [r for r in valid if r["speed"] > 0]
                    url = valid_speed[0]["name"] if valid_speed else valid[0]["name"]
                else:
                    unknown_speed = [r for r in unknown if r["speed"] > 0]
                    if unknown_speed:
                        url = unknown_speed[0]["name"]
            else:
                url = chosen
            # 日志补全未完成的候选（被提前结束或超时），标注未测便于排查
            measured = {r["name"] for r in rows}
            for cand in cands:
                if cand not in measured:
                    rows.append({"name": cand, "speed": 0.0, "bytes": 0, "ok": None, "skipped": True})
            rows.sort(key=lambda x: (0 if x.get("ok") is True else (1 if x.get("ok") is None else 2),
                                     -x.get("speed", 0), x["name"]))
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
        if log_result:
            parts = []
            for r in rows:
                if r.get("skipped"):
                    parts.append(f"{r['name']}=未测（已选定更快源）")
                else:
                    state = "含目标" if r.get("ok") is True else ("未知" if r.get("ok") is None else "缺失")
                    parts.append(f"{r['name']}={state}/{r['speed'] / 1024 / 1024:.2f}MB/s")
            log("PyTorch 索引测速：" + " · ".join(parts) + " → 选用 " + url)
    except Exception:  # noqa: BLE001
        pass
    _TORCH_INDEX_CACHE[key] = {"at": now, "url": url}
    return url


# --------------------------------------------------------------------------- 下载（多线程分片 + 断点续传 + 单连接回退）
def _parse_total_from_content_range(value: str) -> int:
    m = re.match(r"bytes\s+\d+-\d+/(\d+)", value or "")
    return int(m.group(1)) if m else 0


def _probe_download(url: str, timeout: float = 25.0) -> Tuple[int, bool]:
    """返回 (总字节数, 是否支持 Range)。"""
    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(url, method=method,
                                         headers={"User-Agent": "RetroSyn-Node-Bootstrap/" + VERSION,
                                                  "Range": "bytes=0-0" if method == "GET" else "bytes=0-"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if method == "GET":
                    total = _parse_total_from_content_range(resp.headers.get("Content-Range", ""))
                    return total, (resp.status == 206 and total > 0)
                length = int(resp.headers.get("Content-Length") or 0)
                accept = (resp.headers.get("Accept-Ranges") or "").lower()
                return length, (accept == "bytes" and length > 0)
        except Exception:  # noqa: BLE001
            continue
    return 0, False


def _download_single(url: str, target: Path, on_progress: Any = None,
                     on_bytes: Optional[Any] = None) -> None:
    """回退用单连接下载（支持基于已有 .part 的断点续传）。

    on_progress(detail, speed) 每 0.35s 回调一次（可为 None）；
    on_bytes(inc, total) 每写入一块数据回调一次，用于汇总字节级进度。
    """
    req_headers = {"User-Agent": "RetroSyn-Node-Bootstrap/" + VERSION}
    exist = target.stat().st_size if target.is_file() else 0
    if exist > 0:
        req_headers["Range"] = f"bytes={exist}-"
    req = urllib.request.Request(url, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            total = 0
            if resp.status == 206:
                total = _parse_total_from_content_range(resp.headers.get("Content-Range", ""))
                mode = "ab"
            else:
                exist = 0
                total = int(resp.headers.get("Content-Length") or 0)
                mode = "wb"
            done = exist
            t0 = time.time()
            last_report = 0.0
            with target.open(mode) as fh:
                while True:
                    _check_cancel()
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if on_bytes is not None:
                        try:
                            on_bytes(len(chunk), total)
                        except Exception:  # noqa: BLE001
                            pass
                    now = time.time()
                    if now - last_report >= 0.35:
                        if on_progress is not None:
                            speed = done / max(0.1, now - t0) / 1024 / 1024
                            size_txt = (f"已下载 {done / 1024 / 1024:.1f} MB / {total / 1024 / 1024:.1f} MB"
                                        if total else f"已下载 {done / 1024 / 1024:.1f} MB")
                            on_progress(size_txt, speed)
                        last_report = now
    except Exception:
        raise


def _download_part(url: str, part: Path, start: int, end: int, total: int,
                    on_progress: Any, idx: int) -> None:
    """下载单个分片 [start, end]；失败抛异常，上层回退单连接。"""
    have = part.stat().st_size if part.is_file() else 0
    expected = end - start + 1
    if have >= expected:
        on_progress(0, 0.0)
        return
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "RetroSyn-Node-Bootstrap/" + VERSION,
                 "Range": f"bytes={start + have}-{end}"},
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        if resp.status != 206:
            raise RuntimeError("服务器不支持分片下载")
        mode = "ab" if have > 0 else "wb"
        with part.open(mode) as fh:
            while True:
                _check_cancel()
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                on_progress(len(chunk), 0.0)
    if part.stat().st_size < expected:
        raise RuntimeError(f"分片 {idx} 不完整：{part.stat().st_size}/{expected}")


def _download_python_from(name: str, url: str, target: Path, tmp_dir: Path, on_progress: Any) -> None:
    """从单个下载源下载便携 Python：优先多线程分片（支持续传），失败回退单连接。"""
    single_tmp = target.with_name(target.name + ".part")
    total, can_range = _probe_download(url)
    use_multi = bool(total and can_range and total >= DL_MIN_CHUNK * 2)
    progress_lock = threading.Lock()
    state = {"done": 0, "t0": time.time(), "last": 0.0}

    def report(inc: int, _ignored: float = 0.0) -> None:
        with progress_lock:
            state["done"] += inc
            now = time.time()
            if now - state["last"] < 0.35 and state["done"] < total:
                return
            state["last"] = now
            done = state["done"]
            speed = done / max(0.1, now - state["t0"]) / 1024 / 1024
            prefix = "[" + name + "] "
            if total:
                on_progress(done / total * 100.0,
                            prefix + f"已下载 {done / 1024 / 1024:.1f} MB / {total / 1024 / 1024:.1f} MB · {speed:.1f} MB/s")
            else:
                on_progress(0.0, prefix + f"已下载 {done / 1024 / 1024:.1f} MB · {speed:.1f} MB/s")

    try:
        if use_multi:
            threads = max(2, min(DL_THREADS, total // DL_MIN_CHUNK or 2))
            chunk = (total + threads - 1) // threads
            jobs: List[Tuple[int, Path, int, int]] = []
            for i in range(threads):
                start = i * chunk
                end = min(total - 1, start + chunk - 1)
                if start > end:
                    break
                jobs.append((i, tmp_dir / f"part-{i:02d}", start, end))
            log(f"启用多线程分片下载（{name}）：{len(jobs)} 线程 · 每片约 {chunk / 1024 / 1024:.1f} MB")
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
                    futs = []
                    for i, part, start, end in jobs:
                        futs.append(pool.submit(_download_part, url, part, start, end, total, report, i))
                    for fut in concurrent.futures.as_completed(futs):
                        fut.result()
                got = sum(p.stat().st_size for _, p, _, _ in jobs)
                if got != total:
                    raise RuntimeError(f"分片合并前大小不一致：{got}/{total}")
                with target.open("wb") as out:
                    for _, part, _, _ in jobs:
                        with part.open("rb") as fh:
                            shutil.copyfileobj(fh, out, 1024 * 1024)
                if target.stat().st_size != total:
                    raise RuntimeError("合并后文件大小不一致")
                log(f"多线程下载完成（{name}）：{total / 1024 / 1024:.1f} MB")
                return
            except InstallCancelled:
                target.unlink(missing_ok=True)
                raise
            except Exception as exc:  # noqa: BLE001
                log("多线程下载失败，回退单连接重试：" + str(exc)[:160])
                target.unlink(missing_ok=True)
                for p in tmp_dir.glob("part-*"):
                    p.unlink(missing_ok=True)
        log(f"单连接下载（{name}）")
        _download_single(url, single_tmp, lambda detail, speed: on_progress(
            (single_tmp.stat().st_size / total * 100.0) if total else 0.0, "[" + name + "] " + detail))
        os.replace(single_tmp, target)
    except Exception:
        try:
            target.unlink(missing_ok=True)
            single_tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _rank_python_sources(candidates: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """并行探测各下载源（可达性 + 1MB 实测速度），返回按速度降序的候选列表。

    带总时限：到点仍未测完的慢源（如 GitHub 直连/代理）按 0 分排在后面，
    由下载阶段按顺序回退，不拖住「开始下载」这一步。
    """
    def probe(item: Tuple[str, str]) -> Tuple[float, str, str]:
        name, url = item
        speed = 0.0
        try:
            total, can_range = _probe_download(url, timeout=6.0)
            if total <= 0:
                return 0.0, name, url
            if can_range:
                speed, got = _speed_probe(url, 3.0, min(1024 * 1024, total + 1))
                if got <= 0:
                    speed = 0.0
        except Exception:  # noqa: BLE001
            speed = 0.0
        return speed, name, url

    rows: List[Tuple[float, str, str]] = []
    done_names: set = set()
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=min(4, max(1, len(candidates))))
    try:
        futs = {ex.submit(probe, item): item for item in candidates}
        try:
            for fut in concurrent.futures.as_completed(futs, timeout=8.0):
                row = fut.result()
                done_names.add(row[1])
                rows.append(row)
        except concurrent.futures.TimeoutError:
            pass
    except Exception:  # noqa: BLE001
        pass
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    for name, url in candidates:
        if name not in done_names:
            rows.append((0.0, name, url))
    rows.sort(key=lambda r: -r[0])
    if rows and any(r[0] > 0 for r in rows):
        log("Python 下载源测速：" + " · ".join(
            f"{name}={speed / 1024 / 1024:.2f}MB/s" if speed > 0 else f"{name}=不可用"
            for speed, name, _ in rows))
    return [(name, url) for _speed, name, url in rows]


def download_python(on_progress: Any) -> Path:
    """在线下载便携 Python。多源测速选最快 + 多线程分片下载，失败自动切换下一源/单连接。"""
    if not _rosetta_ready():
        raise RuntimeError(
            "检测到 Apple Silicon（arm64）：当前依赖（torch_scatter / torch_sparse / torch_cluster）"
            "只提供 x86_64 macOS 预编译轮子，需要 Rosetta 2 运行 x86_64 便携 Python。"
            "请先执行：softwareupdate --install-rosetta --agree-to-license，然后重新运行 ./start.sh"
        )
    key = _portable_platform_key()
    asset = PY_ASSETS.get(key)
    if not asset:
        raise RuntimeError("暂不支持当前系统/架构：" + str(key) + "（" + platform.platform() + "）")
    BOOT_DIR.mkdir(parents=True, exist_ok=True)
    target = BOOT_DIR / asset
    if target.is_file() and target.stat().st_size > 0:
        log("复用已下载的 Portable Python 包")
        return target
    log("下载便携 Python：" + asset)
    ranked = _rank_python_sources(py_url_candidates(asset))
    last_err: Optional[Exception] = None
    for name, url in ranked:
        _check_cancel()
        log("使用下载源 " + name + "：" + url)
        tmp_dir = BOOT_DIR / ("dl-" + str(os.getpid()) + "-" + name)
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            _download_python_from(name, url, target, tmp_dir, on_progress)
            if not target.is_file() or target.stat().st_size <= 0:
                raise RuntimeError("下载结果为空")
            log("Python 下载完成（" + name + "）：" + str(round(target.stat().st_size / 1024 / 1024, 1)) + " MB")
            return target
        except InstallCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            log("下载源 " + name + " 失败，尝试下一个：" + str(exc)[:160])
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    raise RuntimeError("所有下载源均失败：" + (str(last_err)[:200] if last_err else "未知错误"))


def extract_python(archive: Path) -> Path:
    log("解压便携 Python 到 runtime/")
    tmp_dir = ROOT / ("runtime-extract-" + str(os.getpid()))
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True)
    global RUNTIME_CREATED_BY_INSTALL
    try:
        with tarfile.open(archive, "r:gz") as tf:
            for member in tf.getmembers():
                _check_cancel()
                parts = Path(member.name).parts
                if not parts or ".." in parts:
                    continue
                tf.extract(member, tmp_dir)
        _check_cancel()
        inner = tmp_dir / "python"
        if not inner.is_dir():
            inner = tmp_dir
        RUNTIME_CREATED_BY_INSTALL = not RUNTIME_DIR.exists()
        if RUNTIME_DIR.exists():
            shutil.rmtree(RUNTIME_DIR, ignore_errors=True)
        shutil.move(str(inner), str(RUNTIME_DIR))
        try:
            archive.unlink()
        except OSError:
            pass
        py = runtime_python()
        if py is None:
            raise RuntimeError("解压后未找到 runtime/python 可执行文件")
        log("便携 Python 就绪：" + str(py))
        return py
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# --------------------------------------------------------------------------- pip 安装
def _fmt_size(n: float) -> str:
    n = float(n or 0)
    if n >= 1024 * 1024 * 1024:
        return f"{n / 1024 / 1024 / 1024:.2f} GB"
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{int(n)} B"


def _parse_size_text(text: str) -> float:
    """把 '2454.8 MB' / '1.2 GB' / '61040' 解析成字节数。

    pip 的下载提示使用十进制单位（1 MB = 1000×1000 字节），而 ``Progress <n> of <total>``
    里给的是精确字节数；这里必须按十进制换算，否则「已知待下载总量」会比实际多 7%。
    """
    s = (text or "").strip().replace(",", "")
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([KMG]i?B|[KMG]B?|B)?", s, re.I)
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = (m.group(2) or "B").upper().replace("I", "")
    mult = {"B": 1.0, "KB": 1000.0, "MB": 1000.0 ** 2, "GB": 1000.0 ** 3}.get(unit, 1.0)
    return val * mult


def pip_install(py: Path, args: List[str], step_start: float, step_end: float, label: str) -> None:
    """安装一组 pip 依赖：优先「多线程分片下载 + 本地离线安装」，失败自动回退 pip 直连。

    多线程路径：pip --dry-run --report 拿 URL 清单 → PKG_THREADS 分片并发下载 →
    pip install --no-index --find-links <dir>；下载进度复用页面 #dlbox。
    """
    wheel_dir = BOOT_DIR / ("wheels-" + str(os.getpid()))
    if not args:
        return
    try:
        log(label + "（多线程下载）：" + " ".join(args[:6]) + (" ..." if len(args) > 6 else ""))
        files = pkg_thread_download(py, args, step_start, min(step_end, step_start + (step_end - step_start) * 0.62),
                                    label, wheel_dir=wheel_dir)
        if files:
            _pip_install_stream(py, ["--no-index", "--find-links", str(wheel_dir)] + args,
                                step_start + (step_end - step_start) * 0.62, step_end, label + "（本地安装）")
            return
    except InstallCancelled:
        raise
    except Exception as exc:  # noqa: BLE001
        log(label + " 多线程下载不可用，回退 pip 直连：" + str(exc)[:200])
    finally:
        # 本地 wheel 目录只服务本次安装，装完即清理，避免旧版本残留下次被复用
        try:
            shutil.rmtree(wheel_dir, ignore_errors=True)
        except OSError:
            pass
    _pip_install_stream(py, args, step_start, step_end, label)


def _pip_supports_progress_bar(py: Path) -> bool:
    """判断目标 Python 的 pip 是否支持 `--progress-bar raw`（旧版 pip 只接受 on/off）。"""
    try:
        r = subprocess.run([str(py), "-m", "pip", "install", "--help"], capture_output=True, text=True,
                           timeout=30, encoding="utf-8", errors="replace", **_nowin())
        text = (r.stdout or "") + (r.stderr or "")
        # 兼容两种 help 输出：新版列 "on|off|raw"，旧版只列 "on|off"
        return "--progress-bar" in text and "raw" in text
    except Exception:  # noqa: BLE001
        return False


def _pip_install_stream(py: Path, args: List[str], step_start: float, step_end: float, label: str) -> None:
    """（回退路径）直接跑 pip install，解析 raw 进度条。

    pip 在非 TTY 管道下默认不输出进度条；这里用 ``--progress-bar raw`` 让 pip 周期性输出
    ``Progress <downloaded> of <total>``，再按当前文件估算整体进度。
    若目标 Python 的 pip 不支持该参数（如旧版 pip / 特殊 venv 触发 argparse 退出码 2），
    自动退回不带进度条的调用，保证仍能安装成功。
    """
    # 网络不稳（尤其海外镜像）时 pip 默认 15s 超时 / 5 次重试仍可能半途 ReadTimeout：
    # 放宽到 timeout 60s、retries 5，避免 178MB 的 torch 轮子下载到 90% 才失败
    net_args = ["--retries", "5", "--timeout", "60"]
    cmd = [str(py), "-m", "pip", "install", "--no-cache-dir", "--progress-bar", "raw",
           "--no-warn-script-location", "--disable-pip-version-check"] + net_args + args
    use_raw_bar = True
    if not _pip_supports_progress_bar(py):
        use_raw_bar = False
        cmd = [str(py), "-m", "pip", "install", "--no-cache-dir",
               "--no-warn-script-location", "--disable-pip-version-check"] + net_args + args
        log(label + "：当前 pip 不支持 --progress-bar，已切换为无进度条安装")
    log(label + "：" + " ".join(args[:6]) + (" ..." if len(args) > 6 else ""))
    env = _env_with_scripts(py)
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1, env=env, **_subproc_kwargs(),
    )
    ACTIVE_PROCS.append(proc)
    t0 = time.time()
    last = step_start
    tail: List[str] = []
    # 解析 pip raw 进度：当前文件已下载/总量 + 累计已下载体积
    cur_file = ""          # 当前下载的包名
    cur_total = 0.0        # 当前文件总字节
    cur_done = 0.0         # 当前文件已下载字节
    bytes_done_total = 0.0  # 本次 pip_install 累计已下载字节（跨文件）
    bytes_total_seen = 0.0  # 已“看到”的总大小（估算用，只增不减）
    file_bytes: Dict[str, float] = {}   # 每个文件记录最大已下载字节，避免 raw 进度回退重复累加
    files_seen = 0
    last_report = 0.0
    last_step_log = t0
    assert proc.stdout is not None

    def _pct() -> float:
        # 用 step 区间做平滑：下载/安装阶段占 70%，收尾占 30%
        if bytes_total_seen > 0:
            return min(0.92, bytes_done_total / max(1.0, bytes_total_seen))
        return 0.0

    try:
        for raw in proc.stdout:
            _check_cancel()
            line = raw.rstrip("\r\n")
            if not line.strip():
                continue
            tail.append(line[:300])
            if len(tail) > 40:
                del tail[:-40]

            # 1) "Downloading xxx.whl (2454.8 MB)" / "Using cached ... (1.2 GB)"
            m = re.search(r"(?:Downloading|Using cached)\s+(\S+)\s+\(([0-9.,]+\s*[KMGT]?i?B)\)", line, re.I)
            if m:
                raw_name, size_txt = m.group(1), m.group(2)
                # URL 形式的下载地址（例如 PyTorch 官方索引）只保留文件名并解码 %2B
                cur_file = urllib.parse.unquote(raw_name.split("?")[0].rstrip("/").split("/")[-1]) or raw_name
                cur_total = _parse_size_text(size_txt)
                if cur_file not in file_bytes:
                    # 只统计真正的包文件（.whl / .tar.gz / .zip），忽略 PEP 658 的 *.whl.metadata
                    # 探测文件（几十 KB），否则「已知待下载总量」会虚高、百分比失真。
                    if not cur_file.endswith(".metadata") and cur_file.endswith((".whl", ".tar.gz", ".zip", ".tgz")):
                        files_seen += 1
                        bytes_total_seen += cur_total
                    file_bytes[cur_file] = 0.0
                cur_done = file_bytes.get(cur_file, 0.0)
                log("  「" + label + "」下载 " + cur_file.split("/")[-1] + "（" + _fmt_size(cur_total) + "）")

            # 2) "Progress 10240 of 61040"
            pm = re.match(r"^\s*Progress\s+(\d+)\s+of\s+(\d+)", line)
            if pm:
                cur_done = float(pm.group(1))
                if pm.group(2) and float(pm.group(2)) > 0:
                    cur_total = float(pm.group(2))
                if cur_file:
                    prev = file_bytes.get(cur_file, 0.0)
                    if cur_done > prev:
                        bytes_done_total += (cur_done - prev)
                        file_bytes[cur_file] = cur_done
            elif re.match(r"^\s*[-|]\s*[0-9.]+/[0-9.]+\s*[KMG]?B", line):
                # 非 raw 模式的 tqdm 进度条兜底解析
                pass

            if any(k in line for k in ("Collecting ", "Installing collected", "Successfully installed",
                                       "ERROR:", "WARNING:", "Saved ", "Found existing installation")):
                if "ERROR:" in line or "WARNING:" in line:
                    log(line[:220])
                elif line.strip().startswith("Installing collected"):
                    log("正在安装已下载的包…")
                elif line.strip().startswith("Successfully installed"):
                    log("安装完成：" + line[len("Successfully installed"):].strip()[:200])
                elif line.strip().startswith("Collecting "):
                    log(line.strip()[:200])

            # 3) 更新页面状态：按进度比例映射到 [step_start, step_end]
            now = time.time()
            if now - last_report >= 0.35:
                last_report = now
                frac = _pct()
                pct = step_start + (step_end - step_start) * frac
                if pct > last:
                    last = pct
                    if cur_total > 0 and cur_file:
                        detail = (f"{cur_file.split('/')[-1]}：已下载 {_fmt_size(cur_done)} / 共 {_fmt_size(cur_total)}"
                                  f"（{cur_done / cur_total * 100:.1f}%）")
                    else:
                        detail = f"已下载 {_fmt_size(bytes_done_total)}"
                    dl = {
                        "file": cur_file.split("/")[-1] if cur_file else "",
                        "done": cur_done,
                        "total": cur_total,
                        "pct": round(cur_done / cur_total * 100, 1) if cur_total else 0,
                        "done_total": bytes_done_total,
                        "total_seen": bytes_total_seen,
                        "files": files_seen,
                    }
                    set_state(percent=round(min(step_end - 0.5, last), 1), detail=detail, download=dl)
                # 每 8 秒把明细写进日志，避免页面日志区看不到下载进展
                if now - last_step_log >= 8.0 and cur_total > 0:
                    last_step_log = now
                    log("  " + label + "进度：" + _fmt_size(cur_done) + " / " + _fmt_size(cur_total) +
                        f"（{cur_done / cur_total * 100:.1f}%）")
        rc = proc.poll()
        if rc is None:
            # 子进程退出后若仍有孙进程/句柄未关闭，wait(timeout=10) 可能超时；
            # 而更早时若流提前结束，也应拿到真实退出码而不是当成成功。
            try:
                rc = proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
                rc = proc.poll()
                if rc is None:
                    raise RuntimeError(label + "失败：pip 进程在输出结束后仍未退出（可能被安全软件拦截或网络卡死）")
        _check_cancel()
        if rc != 0:
            detail = " | ".join(tail[-4:])
            log(label + " 输出末尾：" + detail[:400])
            log(label + " 诊断：rc=" + str(rc) + " cmd=" + " ".join(cmd) + " cwd=" + os.getcwd())
            raise RuntimeError(label + "失败（pip 退出码 " + str(rc) + "）：" + detail[:200])
        # 阶段完成：把进度顶到当前 step 上限，并清掉下载明细避免页面残留上一包的 100%
        set_state(percent=round(step_end - 0.5, 1), detail=label + " 完成", download=None)
    finally:
        if proc.poll() is None and CANCEL.is_set():
            _kill_proc(proc)
        try:
            ACTIVE_PROCS.remove(proc)
        except ValueError:
            pass


# --------------------------------------------------------------------------- 依赖多线程下载
# torch==2.2.2+cu121 / torchvision==0.17.2+cu121 这类「带本地版本号」的轮子只存在于
# PyTorch 官方 / SJTU 等专用索引，而这些索引都没有 PEP 658 元数据（.metadata 404），
# pip --dry-run 为了解析依赖会先把整个 2.4GB 轮子下载下来（已实测），这就是安装页
# 长时间停在「解析依赖清单」且前端无任何反馈的根因。这里直接按 PEP 503 索引页解析
# 目标轮子 URL（轮子文件名带 python tag + abi tag + 平台 tag，文件内嵌 METADATA 的
# Requires-Dist 是固定可枚举的），再用普通 pip dry-run 解析其余普通 PyPI 包。
# torch 2.2.2 的固定运行时依赖（来自轮子 METADATA 的 Requires-Dist，平台条件已展开）
_TORCH_COMMON_DEPS = ["filelock", "typing-extensions>=4.8.0", "sympy", "networkx", "jinja2", "fsspec"]
_NVIDIA_DEPS = [
    "nvidia-cuda-nvrtc-cu12==12.1.105",
    "nvidia-cuda-runtime-cu12==12.1.105",
    "nvidia-cuda-cupti-cu12==12.1.105",
    "nvidia-cudnn-cu12==8.9.2.26",
    "nvidia-cublas-cu12==12.1.3.1",
    "nvidia-cufft-cu12==11.0.2.54",
    "nvidia-curand-cu12==10.3.2.106",
    "nvidia-cusolver-cu12==11.4.5.107",
    "nvidia-cusparse-cu12==12.1.0.106",
    "nvidia-nccl-cu12==2.19.3",
    "nvidia-nvtx-cu12==12.1.105",
]
_TORCHVISION_DEPS = ["numpy", "pillow!=8.3.*,>=5.3.0"]


def _py_tag_candidates() -> List[str]:
    """当前便携 Python 的 tag 优先级（cp310-cp310 / cp310-abi3 / cp310-none）与平台 tag。"""
    import sysconfig

    ver = f"cp{sys.version_info.major}{sys.version_info.minor}"
    plat = sysconfig.get_platform().replace("-", "_").replace(".", "_")
    # 便携 Python 是官方 CPython，sysconfig 平台即 wheel 平台 tag（win_amd64 / linux_x86_64）
    return [f"{ver}-{ver}-{plat}", f"{ver}-abi3-{plat}", f"{ver}-none-{plat}"]


def _find_torch_wheel_url(index_url: str, pkg: str, version: str,
                          timeout: float = 20.0) -> Optional[Tuple[str, str]]:
    """在 PEP 503 索引子页里找到当前 Python 可用的目标轮子，返回 (完整 URL, sha256)。

    索引页锚点形如 ``href="/pytorch-wheels/cu121/torch-2.2.2%2Bcu121-cp310-cp310-win_amd64.whl#sha256=..."``；
    同一个 tab 的 href 里的 #sha256 正好可作下载后的完整性校验。
    """
    simple = index_url.rstrip("/") + "/" + pkg + "/"
    try:
        html, _ = _http_get(simple, timeout, limit=INDEX_PAGE_PROBE_BYTES, deadline=10.0)
    except Exception:  # noqa: BLE001
        return None
    text = html.decode("utf-8", "replace")
    tags = _py_tag_candidates()
    prefix = pkg.lower() + "-" + version.lower() + "-"
    for m in re.finditer(r'href="([^"]+)"', text):
        raw_href = m.group(1)
        href, _, frag = raw_href.partition("#")
        fname = urllib.parse.unquote(href.split("?")[0].rstrip("/").split("/")[-1])
        low = fname.lower()
        if not low.endswith(".whl"):
            continue
        # 文件名：torch-2.2.2+cu121-cp310-cp310-win_amd64.whl（本地版本号可能被编码成 %2B）
        # 注意 version 已含本地版本号（2.2.2+cu121），这里用 "-" 收尾避免 torch-2.2.20 误匹配
        if not low.startswith(prefix):
            continue
        if not any(tag in fname for tag in tags):
            continue
        # 只排除「不是当前平台」的轮子：Windows/Linux 用不到 macosx；
        # 注意 Linux 的 torch 轮子正是 manylinux*（此前无脑跳过 manylinux 导致 Linux 上
        # 快速锁定永远失败、被迫回退 pip 直连单连接下载，速度慢且易 ReadTimeout）
        if "macosx" in fname and not sys.platform.startswith("darwin"):
            continue
        if sys.platform.startswith("linux") and not ("manylinux" in fname or "linux" in fname):
            continue
        if sys.platform.startswith("win") and "manylinux" in fname:
            continue
        url = href
        if url.startswith("//"):
            url = "https:" + url
        elif url.startswith("/"):
            parsed = urllib.parse.urlparse(index_url)
            url = parsed.scheme + "://" + parsed.netloc + url
        elif not url.startswith("http"):
            url = urllib.parse.urljoin(simple, url)
        sha = ""
        if frag.startswith("sha256="):
            sha = frag[len("sha256="):].strip().lower()
        return url, sha
    return None


def _resolve_torch_fast(py: Path, specs: List[str], index_url: str,
                        extra_index: str = "", log_label: str = "") -> Optional[List[Dict[str, Any]]]:
    """为带本地版本号的 torch/torchvision 安装快速构造下载清单，绕开整包下载元数据。

    只在目标索引确实能找到当前 Python 的轮子时生效；否则返回 None，由调用方决定回退策略
    （pkg_thread_download 会直接走 pip 直连，不再静默回退到会整包下载 2.4GB 轮子的 dry-run）。
    返回项与 _pkg_report 的输出格式一致（name/version/url/filename/sha256）。
    """
    want: List[Tuple[str, str, str]] = []
    for spec in specs:
        low = spec.lower()
        if low.startswith("torch==") and "+" in spec:
            want.append(("torch", "2.2.2", spec.split("==", 1)[1].split("+", 1)[1]))
        elif low.startswith("torchvision==") and "+" in spec:
            want.append(("torchvision", "0.17.2", spec.split("==", 1)[1].split("+", 1)[1]))
    # 只有「全部 specs 都是 torch/torchvision 这样的本地版本」才走快速路径；
    # 混入普通包（如 PyG 扩展）时交回 pip 常规解析，避免依赖枚举不完整。
    if not want or len(want) != len(specs):
        return None
    if any(k not in ("cpu", "cu121") for _n, _v, k in want):
        return None
    # 不再要求 extra_index 非空：PyPI 镜像（或用户配置）缺失时仍可用默认源解析普通依赖
    items: List[Dict[str, Any]] = []
    # 读索引子页要快：两个目标轮子并行查找；任何一步失败都返回原因，便于调用方决定回退策略
    fail_reason = ""
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            futs = [ex.submit(_find_torch_wheel_url, index_url, name, ver + "+" + k)
                    for name, ver, k in want]
            found_list = []
            for fut in futs:
                try:
                    found_list.append(fut.result(timeout=45.0))
                except Exception:  # noqa: BLE001
                    found_list.append(None)
        for (name, ver, k), found in zip(want, found_list):
            if not found:
                fail_reason = ("索引页未找到 " + name + "==" + ver + "+" + k + " 的当前平台轮子"
                               "（" + index_url + "）")
                break
            url, sha = found
            fn = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
            items.append({"name": name, "version": ver + "+" + k, "url": url,
                          "filename": fn, "sha256": sha})
    except Exception as exc:  # noqa: BLE001
        fail_reason = "读取 PyTorch 索引页失败：" + str(exc)[:160]
    if not items or len(items) != len(want):
        if log_label:
            log(log_label + "：快速锁定轮子不可用（" + (fail_reason or "未知原因") + "）")
        return None
    # torch 运行时依赖（Linux CUDA 还需 nvidia-* 库）；torchvision 依赖 numpy + pillow
    deps: List[str] = list(_TORCH_COMMON_DEPS)
    if any(k == "cu121" for _n, _v, k in want) and sys.platform.startswith("linux"):
        deps += _NVIDIA_DEPS
    deps += _TORCHVISION_DEPS
    dep_args = list(dict.fromkeys(deps))
    # 普通依赖走最快 PyPI 镜像（此前盲信 --extra-index-url，pypi.org 慢时会卡住数分钟）；
    # 这里按测速选最快镜像，失败再退回传入的 extra_index。
    dep_index = ""
    if log_label:
        log(log_label + "：正在解析普通依赖（" + " / ".join(dep_args) + "）")
    set_state(detail="正在解析普通依赖清单（" + str(len(dep_args)) + " 个包）")
    dep_items: Optional[List[Dict[str, Any]]] = None
    for cand in _pypi_index_candidates(extra_index):
        dep_items = _pkg_report_simple(py, dep_args, cand, log_label)
        if dep_items is not None:
            dep_index = cand
            break
    if dep_items is None:
        if log_label:
            log(log_label + "：普通依赖解析失败（镜像不可用或超时），回退 pip 直连安装")
        return None
    if log_label and dep_index:
        log(log_label + "：普通依赖解析使用 " + dep_index)
    all_items = items + dep_items
    seen = set()
    out: List[Dict[str, Any]] = []
    for it in all_items:
        key = (it["name"].lower(), it["version"])
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    if log_label:
        log(log_label + "：已按索引页直接锁定 " + "、".join(it["filename"] for it in items) +
            " 与 " + str(max(0, len(out) - len(items))) + " 个普通依赖，跳过整包下载轮子元数据")
    return out


def _pkg_report_simple(py: Path, specs: List[str], index_url: str,
                       log_label: str = "") -> Optional[List[Dict[str, Any]]]:
    """只解析普通 PyPI 包（有 PEP 658 元数据，无需整包下载）的依赖清单。

    关键：不能加 ``--quiet``。此前静默消费 pip 输出、且无任何超时/心跳，遇到慢镜像
    （pypi.org 0.06MB/s）时用户会看到「多线程下载」这一行后长时间毫无反馈（实测 4.5 分钟）。
    现在把 pip 的输出实时映射到页面 detail 与日志，并加总超时（默认 90 秒）与每 5 秒心跳。
    """
    if not specs:
        return []
    report = BOOT_DIR / ("report-simple-" + str(os.getpid()) + ".json")
    bar_args = ["--progress-bar", "raw"] if _pip_supports_progress_bar(py) else []
    cmd = [str(py), "-m", "pip", "install", "--dry-run",
           "--disable-pip-version-check", "--no-warn-script-location"] + bar_args + ["--report", str(report),
           "-i", index_url] + specs
    env = _env_with_scripts(py)
    label = log_label or "依赖解析"
    t0 = time.time()
    last_log = 0.0
    last_report = 0.0
    tail: List[str] = []
    files_seen = 0
    bytes_seen = 0.0
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", bufsize=1, env=env, **_subproc_kwargs())
    ACTIVE_PROCS.append(proc)
    timeout = PKG_REPORT_SIMPLE_TIMEOUT

    def _on_line(line: str, now: float) -> None:
        nonlocal last_log, last_report, files_seen, bytes_seen
        if not line.strip():
            return
        tail.append(line[:240])
        if len(tail) > 12:
            del tail[:-12]
        m = re.search(r"(?:Downloading|Using cached)\s+(\S+)\s+\(([0-9.,]+\s*[KMGT]?i?B)\)", line, re.I)
        if m:
            fname = urllib.parse.unquote(m.group(1).split("?")[0].rstrip("/").split("/")[-1]) or m.group(1)
            size = _parse_size_text(m.group(2))
            files_seen += 1
            bytes_seen += size
            if now - last_log >= 1.0:
                last_log = now
                log("  解析普通依赖（" + label + "）：" + fname + "（" + _fmt_size(size) + "）")
        elif any(k in line for k in ("Collecting ", "ERROR:", "WARNING:", "Successfully installed",
                                     "Requirement already satisfied")):
            if "ERROR:" in line or "WARNING:" in line or line.strip().startswith("Collecting "):
                if now - last_log >= 0.8 or "ERROR:" in line:
                    last_log = now
                    log("  pip: " + line.strip()[:200])
        if now - last_report >= 0.4:
            last_report = now
            set_state(detail=("正在解析普通依赖清单（" + label + "）：已读取 " +
                              str(int(files_seen)) + " 个文件" +
                              ("（" + _fmt_size(bytes_seen) + "）" if bytes_seen > 0 else "") +
                              " · " + str(int(now - t0)) + " 秒"))

    try:
        rc = _run_with_watchdog(proc, "正在解析普通依赖清单（" + label + "）", timeout, _on_line)
        if rc == -9:
            log("  解析普通依赖超时（>" + str(int(timeout)) + " 秒）：" + index_url)
            return None
        if rc != 0:
            log("  解析普通依赖失败（pip 退出码 " + str(rc) + "）：" + " | ".join(tail[-2:])[:200])
            return None
        data = json.loads(report.read_text(encoding="utf-8"))
        out: List[Dict[str, Any]] = []
        for item in data.get("install", []):
            meta = item.get("metadata") or {}
            di = item.get("download_info") or {}
            url = str(di.get("url") or "")
            archive = di.get("archive_info") or {}
            hashes = archive.get("hashes") or {}
            sha = str(hashes.get("sha256") or "").lower()
            if not sha:
                raw_hash = str(archive.get("hash") or "")
                if raw_hash.startswith("sha256="):
                    sha = raw_hash[len("sha256="):].lower()
            name = str(meta.get("name") or "package")
            version = str(meta.get("version") or "")
            filename = (urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
                        if url else f"{name}-{version}")
            out.append({"name": name, "version": version, "url": url,
                        "filename": filename, "sha256": sha})
        return out
    except InstallCancelled:
        raise
    except subprocess.TimeoutExpired:
        log("  解析普通依赖超时（>" + str(int(timeout)) + " 秒）：" + index_url)
        return None
    except Exception:  # noqa: BLE001
        return None
    finally:
        if proc.poll() is None and CANCEL.is_set():
            _kill_proc(proc)
        elif proc.poll() is None:
            # 超时/异常返回时 pip 可能仍在后台下载，必须连同子进程一起结束，避免残留占用
            try:
                _kill_proc(proc)
            except Exception:  # noqa: BLE001
                pass
        try:
            ACTIVE_PROCS.remove(proc)
        except ValueError:
            pass
        try:
            report.unlink(missing_ok=True)
        except OSError:
            pass


def _pkg_report(py: Path, args: List[str], report: Path, timeout: float = 600.0) -> List[Dict[str, Any]]:
    """用 pip --dry-run --report 只解析元数据，拿到「本次真正需要安装」的包与精确下载地址。

    注意：不要加 `--ignore-installed`。那会把已安装的包（例如 numpy==1.26.4）
    也当成待安装，从而在下一次安装时把版本顶掉。不加该参数时，pip 只解析缺失/待升级
    的包，`install[].download_info.url` 里只包含真正需要下载的文件。

    为什么以前会「卡住且前端看不见」：镜像（清华/中科大/SJTU 等）大多没有 PEP 658
    `.metadata` 文件，pip 为解析依赖只能把整包轮子（GPU 版 torch 约 2.4GB）下载下来读
    METADATA。这里把 pip 的输出实时映射到安装页的 detail / 日志，并给出阶段进度。
    """
    set_state(step="安装依赖", detail="正在解析依赖清单（首次需读取 PyTorch 轮子元数据，可能需要数分钟）",
              download=None)
    log("正在解析依赖清单（pip --dry-run）…")
    bar_args = ["--progress-bar", "raw"] if _pip_supports_progress_bar(py) else []
    cmd = [str(py), "-m", "pip", "install", "--dry-run",
           "--disable-pip-version-check", "--no-warn-script-location"] + bar_args + ["--report", str(report)] + args
    env = _env_with_scripts(py)
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1, env=env, **_subproc_kwargs(),
    )
    ACTIVE_PROCS.append(proc)
    tail: List[str] = []
    last_report = 0.0
    last_log = 0.0
    progress: Dict[str, float] = {"done": 0.0, "total": 0.0, "files": 0.0,
                                  "file_bytes_done": 0.0, "file_bytes_total": 0.0}
    t0 = time.time()

    def _on_line(line: str, now: float) -> None:
        nonlocal last_log, last_report
        if not line.strip():
            return
        tail.append(line[:300])
        if len(tail) > 20:
            del tail[:-20]
        # 1) 新文件开始下载 / 使用缓存
        m = re.search(r"(?:Downloading|Using cached)\s+(\S+)\s+\(([0-9.,]+\s*[KMGT]?i?B)\)", line, re.I)
        if m:
            raw_name, size_txt = m.group(1), m.group(2)
            fname = urllib.parse.unquote(raw_name.split("?")[0].rstrip("/").split("/")[-1]) or raw_name
            size = _parse_size_text(size_txt)
            if not fname.endswith(".metadata"):
                progress["files"] += 1
                progress["total"] += size
            progress["file_bytes_done"] = 0.0
            progress["file_bytes_total"] = size
            if now - last_log >= 6.0 or progress["files"] <= 3:
                last_log = now
                log("  解析依赖：" + ("下载元数据 " if fname.endswith(".metadata") else "读取 ") +
                    fname + "（" + _fmt_size(size) + "）")
        # 2) raw 进度 "Progress <done> of <total>"
        pm = re.match(r"^\s*Progress\s+(\d+)\s+of\s+(\d+)", line)
        if pm:
            cur, tot = float(pm.group(1)), float(pm.group(2))
            inc = max(0.0, cur - progress["file_bytes_done"])
            progress["file_bytes_done"] = cur
            if tot > 0 and not progress["file_bytes_total"]:
                progress["file_bytes_total"] = tot
            progress["done"] += inc
            if now - last_report >= 0.35:
                last_report = now
                pct = (min(99.0, progress["done"] / progress["total"] * 100.0)
                       if progress["total"] > 0 else 0.0)
                detail = ("正在解析依赖清单：已读取 " + _fmt_size(progress["done"]) +
                          (" / 约 " + _fmt_size(progress["total"]) if progress["total"] > 0 else "") +
                          f"（{int(progress['files'])} 个文件 · {pct:.0f}%）")
                set_state(detail=detail)
            return
        # 3) 其他关键行：收集/已安装/安装中/错误
        if any(k in line for k in ("Collecting ", "ERROR:", "WARNING:", "Installing collected",
                                   "Successfully installed")):
            if now - last_log >= 1.5 or "ERROR:" in line or "WARNING:" in line:
                last_log = now
                log("  pip: " + line.strip()[:200])
        if now - last_report >= 0.35 and progress["done"] > 0:
            last_report = now
            pct = (min(99.0, progress["done"] / progress["total"] * 100.0)
                   if progress["total"] > 0 else 0.0)
            set_state(detail=("正在解析依赖清单：已读取 " + _fmt_size(progress["done"]) +
                              (" / 约 " + _fmt_size(progress["total"]) if progress["total"] > 0 else "") +
                              f"（{int(progress['files'])} 个文件 · {pct:.0f}%）"))

    try:
        rc = _run_with_watchdog(proc, "正在解析依赖清单（pip --dry-run）", timeout, _on_line)
        if rc == -9:
            raise RuntimeError("解析依赖清单超时（>" + str(int(timeout)) + " 秒）：网络可能较慢或被阻断")
        _check_cancel()
        if rc != 0:
            raise RuntimeError("解析依赖清单失败（pip 退出码 " + str(rc) + "）：" + " | ".join(tail[-3:])[:200])
        set_state(detail="依赖清单解析完成，开始多线程下载")
        log("依赖清单解析完成，用时 " + str(round(time.time() - t0, 1)) + " 秒")
    finally:
        if proc.poll() is None:
            # 异常/超时退出时 pip 可能仍在后台下载，必须连同子进程一起结束，避免残留占用
            try:
                _kill_proc(proc)
            except Exception:  # noqa: BLE001
                pass
        try:
            ACTIVE_PROCS.remove(proc)
        except ValueError:
            pass
    data = json.loads(report.read_text(encoding="utf-8"))
    out: List[Dict[str, Any]] = []
    for item in data.get("install", []):
        meta = item.get("metadata") or {}
        di = item.get("download_info") or {}
        url = str(di.get("url") or "")
        archive = di.get("archive_info") or {}
        hashes = archive.get("hashes") or {}
        sha = str(hashes.get("sha256") or "").lower()
        if not sha:
            raw_hash = str(archive.get("hash") or "")
            if raw_hash.startswith("sha256="):
                sha = raw_hash[len("sha256="):].lower()
        name = str(meta.get("name") or "package")
        version = str(meta.get("version") or "")
        filename = (urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
                    if url else f"{name}-{version}")
        out.append({"name": name, "version": version, "url": url, "filename": filename, "sha256": sha})
    return out


def _sha256_file(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            _check_cancel()
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _pkg_download_one(item: Dict[str, Any], dest_dir: Path,
                      on_bytes: Optional[Any] = None,
                      on_event: Optional[Any] = None) -> Path:
    """下载单个依赖包到 dest_dir（多线程分片；不支持分片时单连接）。

    on_bytes(inc:int, total:int) 会在每读到一块数据时被调用（多线程下载时并发调用，
    回调方需自行加锁），用于刷新安装页进度与限速日志。
    on_event(kind:str, **info) 上报阶段事件（probe/part_start/merge/fallback/single_start/
    done/skip），供外层输出进度日志，避免探测或首字节等待期间页面毫无反馈。
    """
    url = str(item.get("url") or "")
    filename = str(item.get("filename") or "")
    name = str(item.get("name") or filename)
    if not url or not filename:
        raise RuntimeError("依赖清单缺少下载地址：" + name)

    def _evt(kind: str, **info: Any) -> None:
        if on_event is None:
            return
        try:
            on_event(kind, info)
        except Exception:  # noqa: BLE001
            pass

    target = dest_dir / filename
    if target.is_file() and target.stat().st_size > 0:
        if not item.get("sha256") or _sha256_file(target) == str(item.get("sha256")).lower():
            _evt("skip", size=target.stat().st_size)
            if on_bytes:
                try:
                    on_bytes(target.stat().st_size, target.stat().st_size)
                except Exception:  # noqa: BLE001
                    pass
            return target

    def _cb(inc: int, tot: int = 0) -> None:
        if on_bytes:
            try:
                on_bytes(int(inc), int(tot))
            except Exception:  # noqa: BLE001
                pass

    _check_cancel()
    _evt("probe_start")
    total, can_range = _probe_download(url, timeout=20.0)
    use_multi = bool(total and can_range and total >= PKG_MIN_CHUNK * 2)
    _evt("probe", total=total, can_range=can_range, multi=use_multi)
    part_tmp = target.with_name(target.name + ".part")
    merged = False
    if use_multi:
        # 分片阈值 PKG_MIN_CHUNK 设为 1MB，小包直接单连接（少了 20s HEAD/GET 探测等待）
        threads = max(2, min(PKG_THREADS, total // PKG_MIN_CHUNK or 2))
        chunk = (total + threads - 1) // threads
        jobs: List[Tuple[int, Path, int, int]] = []
        for i in range(threads):
            start = i * chunk
            end = min(total - 1, start + chunk - 1)
            if start > end:
                break
            jobs.append((i, dest_dir / f".{filename}.part{i:02d}", start, end))
        _evt("part_start", total=total, threads=len(jobs))
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
                futs = [pool.submit(_download_part, url, part, start, end, total, _cb, i)
                        for i, part, start, end in jobs]
                for fut in concurrent.futures.as_completed(futs):
                    fut.result()
            got = sum(p.stat().st_size for _, p, _, _ in jobs)
            if got != total:
                raise RuntimeError("分片不完整")
            _evt("merge", total=total)
            with target.open("wb") as out:
                for _, part, _, _ in jobs:
                    with part.open("rb") as fh:
                        shutil.copyfileobj(fh, out, 1024 * 1024)
            if target.stat().st_size != total:
                raise RuntimeError("合并后大小不一致")
            merged = True
        except InstallCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            # 分片失败（如服务器限流/单连接被中断）时回退单连接，避免整个依赖安装失败
            _evt("fallback", reason=str(exc)[:120])
            try:
                part_tmp.unlink(missing_ok=True)
            except OSError:
                pass
        finally:
            for _i, part, _s, _e in jobs:
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
    if not merged:
        _evt("single_start", total=total)
        _download_single(url, part_tmp, None,
                         lambda inc, tot=0: _cb(inc, tot or total))
        os.replace(part_tmp, target)
    want_sha = str(item.get("sha256") or "").lower()
    if want_sha:
        got_sha = _sha256_file(target).lower()
        if got_sha != want_sha:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            raise RuntimeError("文件校验失败（sha256 不一致）：" + filename)
    _evt("done", size=target.stat().st_size)
    return target


def pkg_thread_download(py: Path, args: List[str], step_start: float, step_end: float,
                        label: str, wheel_dir: Optional[Path] = None) -> List[Path]:
    """多线程下载全部待安装依赖到本地目录，返回下载好的文件列表。

    流程：pip --dry-run --report 取清单 → 并发分片下载 → 校验大小/哈希。
    失败时抛异常，由上层回退到 pip 直连安装。
    """
    BOOT_DIR.mkdir(parents=True, exist_ok=True)
    work = wheel_dir or (BOOT_DIR / "wheels")
    work.mkdir(parents=True, exist_ok=True)
    # 从 args 里拆出 -i/--index-url、--extra-index-url 与真正的包规格（其余是 pip 选项）
    pkgs: List[str] = []
    idx_url = ""
    extra_idx = ""
    skip_next = False
    for i, a in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if a in ("-i", "--index-url") and i + 1 < len(args):
            idx_url = args[i + 1]
            skip_next = True
        elif a.startswith("--index-url="):
            idx_url = a.split("=", 1)[1]
        elif a == "--extra-index-url" and i + 1 < len(args):
            extra_idx = args[i + 1]
            skip_next = True
        elif a.startswith("--extra-index-url="):
            extra_idx = a.split("=", 1)[1]
        elif a.startswith("-"):
            # 例如 -f / --find-links 及其取值、--no-cache-dir 等
            if a in ("-f", "--find-links") and i + 1 < len(args):
                skip_next = True
        else:
            pkgs.append(a)
    items: Optional[List[Dict[str, Any]]] = None
    if pkgs and idx_url:
        set_state(step=STATE.get("step") or "安装依赖",
                  detail="正在解析 PyTorch 轮子清单（直接读取索引页，无需整包下载）")
        log(label + "：正在读取 PyTorch 索引页并锁定轮子（" + idx_url + "）…")
        items = _resolve_torch_fast(py, pkgs, idx_url, extra_idx or idx_url, label)
        if items is None:
            # 快速锁定失败时不要静默回退到 _pkg_report：后者带 torch 规格跑 pip --dry-run，
            # 在没有 PEP 658 元数据的 PyTorch 索引上会整包下载 2.4GB 轮子，页面上看起来
            # 就是「卡住几分钟无反馈」。这里改为显式日志 + 直接走 pip 直连（进度条实时可见）。
            log(label + "：快速锁定不可用，改用 pip 直连安装（进度条实时可见）")
            set_state(detail=label + "：快速锁定不可用，改用 pip 直连安装（进度条实时可见）")
            return []
    if items is None:
        report = BOOT_DIR / ("report-" + str(os.getpid()) + ".json")
        try:
            items = _pkg_report(py, args, report)
        finally:
            try:
                report.unlink(missing_ok=True)
            except OSError:
                pass
    if not items:
        return []
    files: List[Path] = []
    done_jobs = 0
    lock = threading.Lock()
    total_files = len(items)
    total_bytes_seen = 0.0
    done_bytes = 0.0
    seen_names: Dict[str, float] = {}
    known_bytes = 0.0  # 磁盘上已就绪（跳过下载）的包合计字节
    last_report = 0.0
    last_log = time.time()
    t0 = time.time()
    cur_name = [""]
    cur_stage = ["准备下载"]
    cur_stage_since = [t0]
    # 明确不自动安装模型权重：此处仅下载 BASE_REQUIREMENTS 里的运行时/化学依赖。
    log(label + "：共 " + str(total_files) + " 个包，使用多线程下载（每包 " + str(PKG_THREADS) +
        " 线程，同时 " + str(PKG_PARALLEL_FILES) + " 个包）")
    log(label + "：开始并发下载，进度与心跳每约 5 秒刷新（含连接/首字节等待），请稍候…")
    if label == "安装运行时与化学依赖":
        log("说明：本阶段只下载 Python 依赖包，不会自动安装模型权重；模型需在管理后台「模型管理 → 导入模型」手动安装")
    errors: List[str] = []

    # 探测阶段没有字节到达：这里主动写一行日志，让日志与页面立即看到「开始处理某个包」
    def _stage(name: str, text: str) -> None:
        with lock:
            cur_name[0] = name
            prev = cur_stage[0]
            cur_stage[0] = text
            cur_stage_since[0] = time.time()
        if cur_stage[0] != prev and ("探测" in prev or "探测" in text or "准备" in prev or "准备" in text):
            log(f"  {name}：{text}")

    def _set_download() -> Dict[str, Any]:
        total_est = max(total_bytes_seen, done_bytes, known_bytes)
        return {"file": cur_name[0] or label,
                "done": round(done_bytes, 1), "total": round(total_est, 1),
                "pct": round(min(100.0, done_bytes / max(1.0, total_est) * 100.0), 1),
                "done_total": round(done_bytes, 1), "total_seen": round(total_est, 1),
                "files": total_files}

    def _summary(stage_note: str = "") -> str:
        total_est = max(total_bytes_seen, done_bytes, known_bytes)
        txt = (f"{label}：已下载 {_fmt_size(done_bytes)} / 共 {_fmt_size(total_est)}"
               f" · 已完成 {done_jobs}/{total_files} 个包")
        if cur_stage[0]:
            txt += f" · {cur_stage[0]}"
        if stage_note:
            txt += f"（{stage_note}）"
        return txt

    def _on_file_total(name: str, total: float) -> None:
        """登记某个包的总字节数（同一包多次回调只记一次），用于估算总进度。"""
        nonlocal total_bytes_seen
        if total <= 0:
            return
        with lock:
            if name not in seen_names:
                seen_names[name] = total
                total_bytes_seen += total

    def _bytes(inc: int, total: float = 0.0, name: str = "") -> None:
        nonlocal done_bytes, last_report, last_log
        if inc <= 0 and total <= 0:
            return
        now = time.time()
        with lock:
            if name:
                cur_name[0] = name
            if total > 0 and name and name not in seen_names:
                seen_names[name] = total
                total_bytes_seen += total
            done_bytes += max(0, inc)
            if now - last_report < 0.35:
                return
            last_report = now
            total_est = max(total_bytes_seen, done_bytes, known_bytes)
            frac = min(0.9, done_bytes / max(1.0, total_est))
            pct = step_start + (step_end - step_start) * frac
            detail = (f"{label}：已下载 {_fmt_size(done_bytes)} / 共 {_fmt_size(total_est)}"
                      + f" · 已完成 {done_jobs}/{total_files} 个包"
                      + (f" · 当前 {cur_name[0]}" if cur_name[0] else ""))
            set_state(percent=round(min(step_end - 0.5, pct), 1), detail=detail,
                      download=_set_download())
            if now - last_log >= 8.0:
                last_log = now
                log(f"  {label}进度：已下载 {_fmt_size(done_bytes)} / 共 {_fmt_size(total_est)}"
                    + f" · 已完成 {done_jobs}/{total_files} 个包")

    def _heartbeat() -> None:
        """独立心跳线程：只要下载还在进行就至少每 5 秒刷新一次页面与日志，
        确保探测下载源、等待连接/首字节等「还没有数据到达」的阶段也能看到进展。"""
        nonlocal last_log, last_report
        with lock:
            last_log = time.time()
        while not stop_evt.is_set():
            if stop_evt.wait(PKG_HEARTBEAT_SECONDS):
                break
            now = time.time()
            with lock:
                waited = now - cur_stage_since[0]
                note = f"已等待 {int(waited)} 秒" if waited >= PKG_HEARTBEAT_SECONDS else ""
                detail = _summary(note)
                set_state(detail=detail, download=_set_download())
                if now - last_log >= 4.0:
                    last_log = now
                    last_report = now
                    tip = ""
                    if "探测" in cur_stage[0]:
                        tip = "（若长时间停在此处，说明镜像响应慢，超时后会自动回退）"
                    elif "等待" in cur_stage[0] or "准备" in cur_stage[0]:
                        tip = "（正在连接服务器或等待首批数据，稍候会自动刷新）"
                    log("  " + detail + tip)

    def _worker(item: Dict[str, Any]) -> None:
        nonlocal done_jobs, total_bytes_seen, known_bytes
        name = str(item.get("name") or "")
        with lock:
            cur_name[0] = name

        def _cb(inc: int, tot: int = 0) -> None:
            _bytes(int(inc), float(tot or 0), name)

        def _on_evt(kind: str, info: Dict[str, Any]) -> None:
            nonlocal known_bytes
            if kind == "probe_start":
                _stage(name, "正在探测下载源")
            elif kind == "probe":
                total = float(info.get("total") or 0)
                if total > 0:
                    _on_file_total(name, total)
                _stage(name, f"正在探测下载源（已获取大小 {_fmt_size(total)}，判断是否支持分片）"
                       if total > 0 else "正在探测下载源（未获取到大小，将按单连接下载）")
            elif kind == "part_start":
                log(f"  开始下载 {name}（{_fmt_size(info.get('total'))}，{int(info.get('threads') or PKG_THREADS)} 线程分片）")
                _stage(name, f"正在下载（{_fmt_size(info.get('total'))}）")
            elif kind == "merge":
                _stage(name, "正在合并分片")
                log(f"  {name} 分片下载完成，正在合并（{_fmt_size(info.get('total'))}）")
            elif kind == "fallback":
                log(f"  {name} 分片下载失败，回退单连接重试：{str(info.get('reason') or '')[:120]}")
                _stage(name, "分片失败，正在回退单连接下载")
            elif kind == "single_start":
                log(f"  开始单连接下载 {name}（{_fmt_size(info.get('total')) if info.get('total') else '大小未知'}）")
                _stage(name, f"正在单连接下载（{_fmt_size(info.get('total')) if info.get('total') else '大小未知'}）")
            elif kind == "skip":
                with lock:
                    known_bytes += float(info.get("size") or 0)
                log(f"  {name} 已在本地缓存，跳过下载（{_fmt_size(info.get('size'))}）")
            elif kind == "done":
                log(f"  已下载 {name}（{_fmt_size(info.get('size'))}）")

        try:
            target = _pkg_download_one(item, work, _cb, _on_evt)
            with lock:
                files.append(target)
                done_jobs += 1
                frac = done_jobs / max(1, total_files)
                pct = step_start + (step_end - step_start) * frac
                set_state(percent=round(min(step_end - 0.5, max(pct, (STATE.get("percent") or 0))), 1),
                          detail=f"{label}：已完成 {done_jobs}/{total_files} 个包（{name}）",
                          download=_set_download())
        except InstallCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            errors.append(name + "：" + str(exc)[:160])
            raise

    stop_evt = threading.Event()
    hb = threading.Thread(target=_heartbeat, daemon=True)
    hb.start()
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=PKG_PARALLEL_FILES) as pool:
            futs = [pool.submit(_worker, it) for it in items]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()
    except InstallCancelled:
        raise
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("多线程下载依赖失败：" + (errors[0] if errors else str(exc))[:200]) from exc
    finally:
        stop_evt.set()
        hb.join(timeout=1.0)
    log(f"  {label}：全部 {total_files} 个包下载完成，共 {_fmt_size(done_bytes)}，"
        f"耗时 {max(1, int(time.time() - t0))} 秒")
    set_state(percent=round(step_end - 0.5, 1), detail=label + " 下载完成（多线程）", download=None)
    return files


def install_deps(py: Path, mode: str, mirror: str, gpu: Dict[str, Any]) -> None:
    """安装依赖：自动选最快镜像；auto=按检测结果默认 GPU（支持时），否则 CPU。"""
    if mirror and mirror != "auto":
        set_state(step="安装依赖", detail="正在测速镜像（" + str(mirror) + "）")
    else:
        set_state(step="安装依赖", detail="正在测速并选择最快镜像")
    mirror = pick_mirror(mirror)
    index = MIRRORS.get(mirror, MIRRORS["pypi"])
    common = ["-i", index]
    set_state(mirror=mirror)
    log("选用 PyPI 镜像：" + str(mirror) + "（" + index + "）")
    # 记录安装前的 torch 变体：若本次把 CPU 版换成 GPU 版（或反过来），
    # 之前装好的 PyG 扩展（pt22cpu / pt22cu121）与新 torch 的 ABI 不匹配，
    # 且 pip 会因「已满足」不重装，必须在装主依赖前先卸载，让 pip 按新变体重新取轮子。
    before_variant = str(torch_status(py).get("variant") or "none")
    if before_variant == "none":
        # torch_status 在旧 torch 无法导入时为 none：用版本号兜底判断
        try:
            v = subprocess.run([str(py), "-m", "pip", "show", "torch"], capture_output=True, text=True,
                               timeout=30, encoding="utf-8", errors="replace", **_nowin())
            low = (v.stdout or "").lower()
            if "version:" in low:
                before_variant = "gpu" if ("+cu" in low) else "cpu"
        except Exception:  # noqa: BLE001
            pass

    def _install_torch(kind: str) -> None:
        label = "安装 GPU 版 PyTorch" if kind == "gpu" else "安装 CPU 版 PyTorch"
        # macOS：PyTorch 官方只发布无本地版本号的轮子（torch==2.2.2 / torchvision==0.17.2），
        # 不存在 +cpu/+cu121 变体，pytorch 的 CPU/CUDA 索引也不提供 macosx 轮子；
        # 此前硬编码 torch==2.2.2+cpu 会让 macOS 完整安装在 PyTorch 步骤直接失败。
        if sys.platform == "darwin":
            if kind == "gpu":
                raise RuntimeError("macOS 不支持 CUDA 版 PyTorch，请使用 CPU 模式")
            dep_idx = index
            try:
                cands = _pypi_index_candidates(index)
                if cands:
                    dep_idx = cands[0]
            except Exception:  # noqa: BLE001
                pass
            log(label + "（macOS）使用 PyPI 镜像：" + dep_idx)
            args = ["torch==2.2.2", "torchvision==0.17.2", "--index-url", dep_idx]
            try:
                files = pkg_thread_download(py, args, 46.0, 74.0, label)
                if files:
                    pip_install(py, ["--no-index", "--find-links", str(BOOT_DIR / "wheels"),
                                     "torch==2.2.2", "torchvision==0.17.2"],
                                46.0, 74.0, label)
                    return
            except Exception as exc:  # noqa: BLE001
                log(label + "：多线程下载失败，回退 pip 直连：" + str(exc)[:160])
            pip_install(py, args, 46.0, 74.0, label)
            return
        set_state(detail="正在选择 PyTorch 轮子索引（" + ("CUDA 12.1" if kind == "gpu" else "CPU") + " 版）")
        src = pick_torch_index(kind)
        log(label + " 使用索引：" + src)
        # 普通依赖（filelock/sympy/numpy 等）不依赖 CUDA 索引，用测速最快的 PyPI 镜像；
        # 此前这里直接用主流程 index，pypi.org 偶尔测速排第一但解析极慢（实测 4 分钟），
        # 会让安装页停在「多线程下载」这一行毫无反馈。这里统一改走测速最快的非官方镜像。
        dep_idx = index
        try:
            cands = _pypi_index_candidates(index)
            if cands:
                dep_idx = cands[0]
        except Exception:  # noqa: BLE001
            pass
        if kind == "gpu":
            args = ["torch==2.2.2+cu121", "torchvision==0.17.2+cu121",
                    "--index-url", src, "--extra-index-url", dep_idx]
        else:
            args = ["torch==2.2.2+cpu", "torchvision==0.17.2+cpu",
                    "--index-url", src, "--extra-index-url", dep_idx]
        # 优先多线程分片下载（带进度与重试）；快速锁定失败时回退 pip 直连（进度条实时可见）
        try:
            files = pkg_thread_download(py, args, 46.0, 74.0, label)
            if files:
                # 本地已有全部轮子（含普通依赖），离线安装，不再访问网络
                specs = [a for a in args if not a.startswith("-") and "==" in a]
                pip_install(py, ["--no-index", "--find-links", str(BOOT_DIR / "wheels")] + specs,
                            46.0, 74.0, label)
                return
        except Exception as exc:  # noqa: BLE001
            log(label + "：多线程下载失败，回退 pip 直连：" + str(exc)[:160])
        pip_install(py, args, 46.0, 74.0, label)

    # 默认 auto：支持 GPU 时首选 CUDA 版；显式 cpu 时才装 CPU 版
    want_gpu = bool(
        (mode == "gpu" or mode == "auto")
        and gpu.get("can_gpu", gpu.get("available"))
    )
    installed_kind = "cpu"
    if want_gpu:
        log("计划安装 GPU 版 PyTorch（CUDA 12.1），检测到：" + str(gpu.get("name")))
        try:
            _install_torch("gpu")
            installed_kind = "gpu"
        except InstallCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            log("GPU 版 PyTorch 安装失败，改用 CPU 版兜底：" + str(exc)[:200])
            _install_torch("cpu")
            installed_kind = "cpu"
    else:
        log("计划安装 CPU 版 PyTorch（未检测到可用 GPU 或已手动选 CPU；可随时在 Web 设置中换装 GPU 版）")
        _install_torch("cpu")
    # 若本次 torch 变体与安装前不同（CPU ↔ GPU 切换），先卸载旧变体的 PyG 扩展，
    # 否则 pip 会认为它们「已满足」而保留不匹配的二进制（pt22cpu / pt22cu121）。
    pyg_names = ["torch-scatter", "torch-sparse", "torch-cluster"]
    if before_variant != "none" and before_variant != installed_kind:
        log("检测到 PyTorch 变体由 " + before_variant.upper() + " 切换为 " + installed_kind.upper() +
            "，先卸载旧版 PyG 扩展以按新变体重装")
        try:
            _pip_run(py, ["uninstall", "-y"] + pyg_names, 73.0, 74.0, "卸载旧版 PyG 扩展")
        except InstallCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            log("卸载旧版 PyG 扩展失败（继续安装）：" + str(exc)[:200])
    # PyG 扩展（torch-scatter/sparse/cluster）在 PyPI 只有源码包，隔离构建会因缺 torch 失败；
    # 用与「实际装上的 torch 变体」匹配的 PyG 预编译 wheel 索引作为 find-links，让 pip 直接取现成轮子。
    pyg_links = ["-f", PYG_WHEEL[installed_kind]]
    pip_install(py, common + pyg_links + BASE_REQUIREMENTS, 74.0, 95.0, "安装运行时与化学依赖")


def _ensure_cuda_torch(py: Path, mode: str, gpu: Dict[str, Any], mirror: str) -> None:
    """仅在用户显式选 GPU 时校验 CUDA 可用性；CPU 方案不触发任何补装。

    CPU 方案下绝不重复下载 2.4GB 的 CUDA 版 torch（此前 81% 卡住的根因之一）。
    """
    if mode != "gpu" or not gpu.get("available"):
        return
    if _probe_cuda(py) is True:
        return
    log("CUDA 校验未通过，尝试重新安装 GPU 版 PyTorch（CUDA 12.1）…")
    src = pick_torch_index("gpu")
    pip_install(py, [
        "torch==2.2.2+cu121", "torchvision==0.17.2+cu121",
        "--index-url", src, "--extra-index-url", pick_mirror_index(),
    ], 80.0, 95.0, "重装 GPU 版 PyTorch")
    try:
        if _probe_cuda(py) is True:
            log("GPU 版 PyTorch 校验通过：CUDA 可用")
            return
        log("警告：GPU 版 PyTorch 已安装但 torch.cuda.is_available() 仍为 False（请检查 NVIDIA 驱动）")
    except Exception as exc:  # noqa: BLE001
        log("探测 CUDA 状态失败：" + str(exc)[:160])


# --------------------------------------------------------------------------- 安装主流程
def _rehearse_install() -> None:
    """手动演练：完整走状态机与进度，但零下载、零写入真实 runtime/依赖。"""
    stages = [
        (8.0, "下载便携 Python", "已下载 2.8 MB / 35.0 MB · 28.0 MB/s（演练模拟）"),
        (22.0, "下载便携 Python", "已下载 7.7 MB / 35.0 MB · 28.0 MB/s（演练模拟）"),
        (35.0, "下载便携 Python", "已下载 35.0 MB / 35.0 MB · 28.0 MB/s（演练模拟）"),
        (40.0, "解压运行环境", "解压到 runtime/（演练模拟）"),
        (52.0, "安装 PyTorch", "Collecting torch==2.2.2+cu121（演练模拟）"),
        (68.0, "安装依赖", "Downloading torch-2.2.2+cu121（演练模拟）"),
        (84.0, "安装依赖", "Installing collected packages（演练模拟）"),
        (96.0, "校验安装结果", "导入核心模块（演练模拟）"),
    ]
    for pct, step, detail in stages:
        _check_cancel()
        set_state(percent=pct, step=step, detail=detail)
        log(f"[演练] {step} {pct:.0f}% · {detail}")
        time.sleep(1.1)
    _check_cancel()
    log("[演练] 安装完成并校验通过；未修改真实 runtime 与依赖，可直接进入管理后台测试。")
    set_state(percent=100.0, step="演练完成", detail="未修改真实环境，可点击「完成」关闭页面",
              status="done", done=True, can_cancel=False)


def _ensure_python_for_install() -> Path:
    """返回可用的便携 Python；不存在则下载并解压。"""
    py = runtime_python()
    if py is not None:
        log("已存在便携 Python，跳过下载：" + str(py))
        return py

    def on_dl_percent(pct: float, detail: str) -> None:
        # 下载阶段占总进度 2%~36%
        set_state(percent=round(2.0 + pct * 0.34, 1), step="下载便携 Python", detail=detail)

    archive = download_python(on_dl_percent)
    set_state(percent=37.0, step="解压运行环境", detail="")
    return extract_python(archive)


def _do_gateway_install(mirror: str = "auto") -> None:
    """「跳过完整安装」时只装最小网关依赖，随后以 skipped 状态退出交给 start.bat 拉起管理后台。

    这样用户可以先进入管理后台（设置页可查看环境并补装 PyTorch / 模型依赖），
    不必等 2.3GB 的 GPU 版 PyTorch 下载完。全新机器没有便携 Python 时仍需先下载约 35MB Python。
    """
    try:
        _check_cancel()
        gpu = detect_gpu()
        set_state(status="installing", mode="gateway", effective_mode="gateway", mirror=mirror,
                  gpu=gpu, error="", done=False, confirmed=True, can_cancel=True, cancelled=False,
                  download=None, skipped=False)
        log("已选择「先跳过完整安装，进入管理后台后补装」：仅安装最小网关依赖（不装 PyTorch / 模型链）")
        py = _ensure_python_for_install()
        _check_cancel()
        set_state(percent=45.0, step="安装网关最小依赖", detail="正在测速并选择最快镜像", runtime_python=str(py))
        mirror_name = pick_mirror(mirror)
        index = MIRRORS.get(mirror_name, MIRRORS["pypi"])
        set_state(mirror=mirror_name)
        log("选用 PyPI 镜像：" + str(mirror_name) + "（" + index + "）")
        set_state(step="安装网关最小依赖", detail="正在安装 FastAPI / uvicorn / rdkit 等核心包")
        pip_install(py, ["-i", index] + GATEWAY_REQUIREMENTS, 46.0, 94.0, "安装网关最小依赖")
        _check_cancel()
        set_state(percent=96.0, step="校验网关依赖", detail="检查管理后台启动所需模块", download=None)
        gw = check_gateway(py)
        if not gw.get("ok"):
            raise RuntimeError("网关最小依赖校验未通过，缺失模块：" + ", ".join(gw.get("missing") or []))
        set_skip_flag("user_skip")
        clear_confirmed()
        log("网关最小依赖已就绪（" + str(gw.get("python")) + "）；PyTorch 与模型依赖可在管理后台「设置 → 本机运行环境」补装")
        set_state(percent=100.0, step="已跳过完整安装", status="skipped", done=True, skipped=True,
                  admin_ready=True, can_cancel=False, download=None,
                  detail="管理后台即将启动；PyTorch 与模型依赖可在「设置 → 本机运行环境」补装",
                  runtime_python=str(py), missing=[m for _, m in REQUIRED_PACKAGES
                                                    if m not in [x for _, x in GATEWAY_PACKAGES]])
    except InstallCancelled:
        request_cancel()
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)[:500] or type(exc).__name__
        log("网关最小依赖安装失败：" + msg)
        log(traceback.format_exc(limit=6))
        try:
            BOOT_DIR.mkdir(parents=True, exist_ok=True)
            PY_ERR_FILE.write_text(msg + "\n" + traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        set_state(status="error", error=msg, step="网关依赖安装失败", detail=msg, can_cancel=False)


def repair_install(target: str = "full", mode: str = "auto", mirror: str = "auto",
                   models_dir: str = "", force: bool = False) -> int:
    """由管理后台「设置 → 补装/修复运行环境」调用（bootstrap.py --repair）。

    与首次安装共用鉴定/下载/安装逻辑，但不启动 HTTP 服务、不受页面关闭检测影响；
    进度写入 data/bootstrap/repair-status.json 供管理后台轮询。返回 0 成功，1 失败。
    """
    global REHEARSE

    try:
        gpu = detect_gpu()
        want_gateway = target == "gateway"
        if mode == "auto":
            effective = "gpu" if gpu.get("can_gpu") else "cpu"
        elif mode == "gpu":
            effective = "gpu" if gpu.get("can_gpu", gpu.get("available")) else "cpu"
        else:
            effective = "cpu"
        set_state(status="installing", percent=1.0, step="准备补装运行环境", detail="正在检查当前环境",
                  mode=("gateway" if want_gateway else mode), effective_mode=("gateway" if want_gateway else effective),
                  mirror=mirror, gpu=gpu, error="", done=False, skipped=False, confirmed=True,
                  can_cancel=True, cancelled=False, download=None, logs=[],
                  models_dir=models_dir or STATE.get("models_dir", ""))
        log("补装/修复运行环境：目标=" + ("网关最小依赖" if want_gateway else "完整环境（PyTorch 与模型链）") +
            " · 方案=" + ("GATEWAY" if want_gateway else effective.upper()) + " · 镜像=" + str(mirror))
        py = _ensure_python_for_install()
        _check_cancel()
        deps = check_deps(py)
        set_state(percent=30.0, step="检查当前环境",
                  detail=("缺失模块：" + ", ".join(deps.get("missing") or [])) if deps.get("missing") else "核心依赖已齐全",
                  runtime_python=str(py), missing=deps.get("missing") or [])
        if want_gateway:
            gw = check_gateway(py)
            if gw.get("ok") and not force:
                clear_confirmed()
                set_state(status="done", percent=100.0, step="网关依赖已就绪",
                          detail="管理后台所需核心依赖已齐全", done=True, can_cancel=False, download=None)
                log("网关最小依赖已就绪，无需补装")
                return 0
            set_state(percent=45.0, step="安装网关最小依赖", detail="正在测速并选择最快镜像")
            mirror_name = pick_mirror(mirror)
            index = MIRRORS.get(mirror_name, MIRRORS["pypi"])
            set_state(mirror=mirror_name)
            pip_install(py, ["-i", index] + GATEWAY_REQUIREMENTS, 46.0, 94.0, "安装网关最小依赖")
            set_state(percent=96.0, step="校验网关依赖", detail="检查管理后台启动所需模块", download=None)
            gw2 = check_gateway(py)
            if not gw2.get("ok"):
                raise RuntimeError("网关最小依赖校验未通过，缺失模块：" + ", ".join(gw2.get("missing") or []))
            clear_confirmed()
            set_state(status="done", percent=100.0, step="补装完成", detail="网关最小依赖已就绪",
                      done=True, can_cancel=False, download=None, missing=[])
            log("网关最小依赖补装完成")
            return 0

        # 完整环境：与首次安装同一路径（可能重装 torch，按 selected mode）
        if deps.get("ok") and not force and not (effective == "gpu" and not deps.get("cuda")):
            clear_confirmed()
            clear_skip_flag()
            set_state(status="done", percent=100.0, step="环境已就绪",
                      detail="全部依赖已齐全，无需补装", done=True, can_cancel=False, download=None)
            log("环境已就绪，无需补装（如需强制重装请加 --force）")
            return 0
        set_state(percent=45.0, step="安装依赖", detail="正在测速并选择最快镜像")
        install_deps(py, effective, mirror, gpu)
        _check_cancel()
        set_state(percent=96.0, step="校验安装结果", detail="导入核心模块并检查 CUDA", download=None)
        _ensure_cuda_torch(py, effective, gpu, mirror)
        final = check_deps(py)
        if not final.get("ok"):
            raise RuntimeError("依赖校验未通过，缺失模块：" + ", ".join(final.get("missing") or []))
        clear_confirmed()
        clear_skip_flag()
        set_state(percent=100.0, step="补装完成", detail="全部依赖已就绪", status="done",
                  done=True, can_cancel=False, download=None, missing=[],
                  effective_mode=("gpu" if (effective == "gpu" and final.get("cuda")) else "cpu"))
        log("补装完成并校验通过：" + str(final.get("python")) +
            " · torch=" + str(final.get("torch_version") or "?") +
            " · CUDA=" + str(final.get("cuda")))
        return 0
    except InstallCancelled:
        try:
            request_cancel()
        except Exception:  # noqa: BLE001
            pass
        return 1
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)[:500] or type(exc).__name__
        log("补装失败：" + msg)
        log(traceback.format_exc(limit=6))
        try:
            BOOT_DIR.mkdir(parents=True, exist_ok=True)
            PY_ERR_FILE.write_text(msg + "\n" + traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        set_state(status="error", error=msg, step="补装失败", detail=msg, can_cancel=False)
        return 1


def do_install(mode: str = "auto", mirror: str = "auto", force: bool = False,
               models_dir: str = "") -> None:
    """安装主流程。

    **默认按配置自动选择**：mode=auto 时，若本机检测到可用 NVIDIA GPU（CUDA ≥ 12.1）
    则首选 GPU 版（CUDA 12.1）torch；否则回退 CPU 版。用户显式选 cpu 时才强制 CPU。
    """
    try:
        _check_cancel()
        gpu = detect_gpu()
        if mode == "auto":
            effective = "gpu" if gpu.get("can_gpu") else "cpu"
        elif mode == "gpu":
            effective = "gpu" if gpu.get("can_gpu", gpu.get("available")) else "cpu"
        else:
            effective = "cpu"
        set_state(status="installing", mode=mode, effective_mode=effective, mirror=mirror,
                  gpu=gpu, error="", done=False, confirmed=True, can_cancel=True, cancelled=False, download=None,
                  models_dir=models_dir or STATE.get("models_dir", ""))
        log("GPU 检测：" + json.dumps(gpu, ensure_ascii=False))
        log("安装方案：" + effective.upper() + " · 镜像：" + str(mirror))
        if REHEARSE:
            _rehearse_install()
            return

        py = runtime_python()
        deps = check_deps(py) if py else {"ok": False, "missing": [m for _, m in REQUIRED_PACKAGES],
                                          "torch": False, "cuda": False}
        want_cuda = effective == "gpu"
        need_torch_fix = bool(deps.get("ok") and want_cuda and not deps.get("cuda"))
        ready = bool(py and deps.get("ok") and not need_torch_fix and not force)

        _check_cancel()
        if ready:
            log("环境已就绪，无需安装：" + str(deps.get("python")) +
                (" · CUDA 可用" if deps.get("cuda") else " · CPU 模式"))
            clear_confirmed()
            set_state(percent=100.0, step="环境已就绪", detail="正在启动管理界面…", status="done",
                      runtime_python=str(py), missing=[], done=True, can_cancel=False)
            return

        if py is None:
            py = _ensure_python_for_install()
        else:
            log("已存在便携 Python，跳过下载：" + str(py))

        _check_cancel()
        set_state(percent=45.0, step="安装依赖", detail="正在测速并选择最快镜像", runtime_python=str(py))
        install_deps(py, effective, mirror, gpu)

        _check_cancel()
        set_state(percent=96.0, step="校验安装结果", detail="导入核心模块并检查 CUDA", download=None)
        _ensure_cuda_torch(py, effective, gpu, mirror)
        final = check_deps(py)
        if not final.get("ok"):
            raise RuntimeError("依赖校验未通过，缺失模块：" + ", ".join(final.get("missing") or []))
        if want_cuda and not final.get("cuda"):
            log("提示：GPU 已检测到，但 torch.cuda.is_available() 为 False；将按 CPU 模式运行可在设置中调整。")
        log("安装完成并校验通过：" + str(final.get("python")) +
            " · torch=" + str(final.get("torch_version") or "?") +
            " · CUDA=" + str(final.get("cuda")))
        clear_confirmed()
        clear_skip_flag()
        set_state(percent=100.0, step="安装完成", detail="即将打开管理界面", status="done",
                  runtime_python=str(py), missing=[], done=True, can_cancel=False, download=None,
                  skipped=False, effective_mode=("gpu" if (want_cuda and final.get("cuda")) else "cpu"))
    except InstallCancelled:
        request_cancel()
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)[:500] or type(exc).__name__
        log("安装失败：" + msg)
        log(traceback.format_exc(limit=6))
        try:
            BOOT_DIR.mkdir(parents=True, exist_ok=True)
            PY_ERR_FILE.write_text(msg + "\n" + traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        set_state(status="error", error=msg, step="安装失败", detail=msg, can_cancel=False)


# --------------------------------------------------------------------------- GPU 版按需安装 / 卸载
def torch_status(py: Optional[Path] = None) -> Dict[str, Any]:
    """读取当前 torch 变体：cpu / gpu / none。"""
    py = py or runtime_python()
    if py is None:
        return {"installed": False, "variant": "none", "version": "", "cuda": False}
    code = (
        "import json, importlib.util\n"
        "torch_installed = importlib.util.find_spec('torch') is not None\n"
        "version, cuda = '', False\n"
        "if torch_installed:\n"
        "    try:\n"
        "        import torch\n"
        "        version = str(getattr(torch, '__version__', ''))\n"
        "        cuda = bool(torch.cuda.is_available())\n"
        "    except Exception: pass\n"
        "variant = ('gpu' if ('cu' in version or cuda) else ('cpu' if torch_installed else 'none'))\n"
        "print(json.dumps({'installed': torch_installed, 'variant': variant, 'version': version, 'cuda': cuda}))\n"
    )
    try:
        r = subprocess.run([str(py), "-c", code], capture_output=True, text=True, timeout=180,
                           encoding="utf-8", errors="replace", **_nowin())
        if r.returncode != 0:
            return {"installed": False, "variant": "none", "version": "", "cuda": False}
        return json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return {"installed": False, "variant": "none", "version": "", "cuda": False}


def switch_torch(variant: str) -> int:
    """按需切换 torch 变体：gpu=安装 CUDA 版；cpu=卸载 GPU 版并装回 CPU 版。

    CPU → GPU 只是可选加速；GPU → CPU 用于「撤掉已安装的 GPU 版」。
    PyG 扩展（torch-scatter/sparse/cluster）是按 torch 变体分别编译的（pt22cpu / pt22cu121），
    因此切换时必须先卸载再按目标变体重装，否则会加载到不匹配的二进制。
    返回 0 表示成功。
    """
    py = runtime_python()
    if py is None:
        log("切换 torch 变体失败：尚未安装便携 Python，请先完成首次环境安装")
        return 1
    variant = "gpu" if variant == "gpu" else "cpu"
    log("切换 PyTorch 变体 → " + variant.upper())
    pyg_names = ["torch-scatter", "torch-sparse", "torch-cluster"]
    try:
        if variant == "gpu":
            if sys.platform == "darwin":
                raise RuntimeError(
                    "macOS 不支持 CUDA 版 PyTorch，无法切换到 GPU 版（当前环境保持不变；"
                    "Apple 芯片的 MPS 加速会在 macOS 版 PyTorch 上自动启用，无需切换）"
                )
            gpu = detect_gpu()
            if not gpu.get("can_gpu", gpu.get("available")):
                raise RuntimeError(
                    "本机未检测到可用 NVIDIA GPU（或驱动 CUDA < 12.1），无法安装 GPU 版；"
                    "当前版本保持不变，继续使用 CPU 版即可"
                )
            _pip_run(py, ["uninstall", "-y"] + ["torch", "torchvision"] + pyg_names,
                     8.0, 20.0, "卸载 CPU 版 PyTorch 与 PyG 扩展")
            src = pick_torch_index("gpu")
            pip_install(py, ["torch==2.2.2+cu121", "torchvision==0.17.2+cu121",
                             "--index-url", src, "--extra-index-url", pick_mirror_index()],
                        20.0, 72.0, "安装 GPU 版 PyTorch")
            pip_install(py, [p for p in pyg_names] + ["-f", PYG_WHEEL["gpu"]],
                        72.0, 90.0, "安装 GPU 版 PyG 扩展")
            st = torch_status(py)
            log("GPU 版安装完成：" + json.dumps(st, ensure_ascii=False))
            return 0 if st.get("variant") == "gpu" else 2
        # 回退 CPU：先卸载 CUDA 版与对应扩展，再装 CPU 版
        _pip_run(py, ["uninstall", "-y"] + ["torch", "torchvision"] + pyg_names,
                 8.0, 20.0, "卸载 GPU 版 PyTorch 与 PyG 扩展")
        src = pick_torch_index("cpu")
        pip_install(py, ["torch==2.2.2+cpu", "torchvision==0.17.2+cpu",
                         "--index-url", src, "--extra-index-url", pick_mirror_index()],
                    20.0, 72.0, "安装 CPU 版 PyTorch")
        pip_install(py, [p for p in pyg_names] + ["-f", PYG_WHEEL["cpu"]],
                    72.0, 90.0, "安装 CPU 版 PyG 扩展")
        st = torch_status(py)
        log("已回到 CPU 版：" + json.dumps(st, ensure_ascii=False))
        return 0 if st.get("variant") == "cpu" else 2
    except InstallCancelled:
        return 130
    except Exception as exc:  # noqa: BLE001
        log("切换 torch 变体失败：" + str(exc)[:300])
        return 1


def pick_mirror_index() -> str:
    """返回给 --extra-index-url 用的 PyPI 镜像地址：优先测速最快镜像，官方 pypi 最后兜底。"""
    try:
        cands = _pypi_index_candidates("")
        if cands:
            return cands[0]
    except Exception:  # noqa: BLE001
        pass
    return MIRRORS.get(pick_mirror("auto", log_result=False), MIRRORS["pypi"])


# --------------------------------------------------------------------------- 离线导入 GPU 安装包
# 用途：离线环境 / 内网机器无法在线下载 2.3GB 的 GPU 版 torch，可先在能联网的机器上
# 下载好 cp310 的 GPU wheel（torch 2.2.2+cu121、torchvision 0.17.2+cu121、PyG 三件套
# torch_scatter/torch_sparse/torch_cluster 的 +pt22cu121），打进 zip 或放在目录里导入。
# 与原项目 F:/retrochimera 的 gpu-pkgs.zip 不同：那边是 cp39 的「已安装目录树」(--target)，
# 依赖 sitecustomize.py 覆盖 sys.path；本节点是单一 Python 3.10 运行时，直接 pip 离线安装到
# runtime 的 site-packages，因此只接受 cp310 的 wheel 安装包。
_GPU_PKG_PYG = ("torch-scatter", "torch-sparse", "torch-cluster")
_GPU_PKG_TORCH_RE = re.compile(r"^2\.2\.2\+(cu\d+)$", re.I)
_GPU_PKG_VISION_RE = re.compile(r"^0\.17\.2\+(cu\d+)$", re.I)
# 离线 GPU 包预检的安全阈值（防解压炸弹 / 磁盘写满）：wheel 自身是压缩包，正常压缩比约 1.0。
_GPU_PKG_MAX_TOTAL_BYTES = 6 * 1024 * 1024 * 1024    # 全部 wheel 解压前体积上限
_GPU_PKG_MAX_FILE_BYTES = 4 * 1024 * 1024 * 1024     # 单个 wheel 体积上限
_GPU_PKG_MAX_RATIO = 20.0                            # 压缩比上限（仅对 >1GB 的包生效）
_GPU_PKG_DISK_FACTOR = 2.2                           # 安装到 site-packages 后约为 wheel 的 2.2 倍（torch 还含共享库展开）
_GPU_PKG_DISK_MARGIN = 300 * 1024 * 1024             # 额外余量
_GPU_PKG_SHA256_NAMES = ("SHA256SUMS", "SHA256SUMS.txt")


def _wheel_parse(filename: str) -> Optional[Dict[str, Any]]:
    """解析 wheel 文件名（PEP 427）：name-version(-build)-python-abi-platform.whl。

    兼容文件名被 URL 编码的情况（如 `2.2.2%2Bcu121` → `2.2.2+cu121`）。
    """
    if not str(filename).lower().endswith(".whl"):
        return None
    base = urllib.parse.unquote(Path(str(filename).replace("\\", "/")).name)
    parts = base[:-4].split("-")
    if len(parts) == 6:
        name, ver, build = parts[0], parts[1], parts[2]
    elif len(parts) == 5:
        name, ver, build = parts[0], parts[1], ""
    else:
        return None
    if not name or not ver:
        return None
    return {
        "name": name,
        "norm": name.lower().replace("_", "-"),
        "version": ver,
        "build": build,
        "py": parts[-3],
        "abi": parts[-2],
        "plat": parts[-1],
    }


def _wheel_tag_check(info: Dict[str, Any]) -> Tuple[bool, str]:
    """检查 wheel 的 Python/ABI/平台标签是否与当前解释器兼容，返回 (是否兼容, 原因)。"""
    import sysconfig

    cur_ver = f"cp{sys.version_info.major}{sys.version_info.minor}"
    cur_plat = sysconfig.get_platform().replace("-", "_").replace(".", "_")
    py_tags = [x for x in str(info.get("py") or "").lower().split(".") if x]
    abi_tags = [x for x in str(info.get("abi") or "").lower().split(".") if x]
    plat_tags = [x for x in str(info.get("plat") or "").lower().split(".") if x]
    combo_ok = False
    for p in py_tags:
        for a in abi_tags:
            if a == "none" and p in ("py3", f"py{sys.version_info.major}{sys.version_info.minor}", cur_ver):
                combo_ok = True
            elif a == "abi3" and p == cur_ver:
                combo_ok = True
            elif a == "abi3" and p.startswith("cp3") and p[3:].isdigit() and int(p[3:]) <= sys.version_info.minor:
                combo_ok = True
            elif a == cur_ver and p == cur_ver:
                combo_ok = True
    if not combo_ok:
        return False, f"Python/ABI 标签不匹配（文件为 {info.get('py')}-{info.get('abi')}，当前需要 {cur_ver}）"
    plat_ok = False
    for pl in plat_tags:
        if pl == "any" or pl == cur_plat:
            plat_ok = True
        elif cur_plat.startswith("linux") and (pl.startswith("linux_") or pl.startswith("manylinux")):
            plat_ok = True
        elif cur_plat.startswith("macosx") and pl.startswith("macosx"):
            plat_ok = True
    if not plat_ok:
        return False, f"平台标签不匹配（文件为 {info.get('plat')}，当前平台为 {cur_plat}）"
    return True, ""


def _prepare_gpu_wheels(source: Path, tmp_root: Path) -> Tuple[Path, List[Path]]:
    """从 zip 或目录收集 GPU wheel，返回 (wheel 所在目录, wheel 路径列表)。

    - zip：仅提取 *.whl（防路径穿越，按 basename 扁平存放）；识别原项目的已安装目录树 zip 并给出明确提示；
    - 目录：收集所有 *.whl；若都在同一目录直接复用（不复制 GB 级文件），否则复制到临时目录。
    """
    if source.is_dir():
        all_wheels = sorted(p for p in source.rglob("*.whl") if p.is_file())
        if all_wheels:
            parents = {p.parent for p in all_wheels}
            if len(parents) == 1:
                return next(iter(parents)), all_wheels
            wheels_dir = tmp_root / "wheels"
            wheels_dir.mkdir(parents=True, exist_ok=True)
            for w in all_wheels:
                shutil.copy2(w, wheels_dir / w.name)
            return wheels_dir, sorted(wheels_dir.glob("*.whl"))
        if any(source.glob("**/torch/__init__.py")) or (source / "torch" / "__init__.py").is_file():
            raise RuntimeError(
                "这是已安装好的 GPU 包目录树（含 torch/ 等模块，类似原项目的 gpu-pkgs），并非 wheel 安装包；"
                "且原项目的包编译于其它 Python 版本（如 cp39），无法用于当前运行时。"
                "请导入包含 cp310 wheel 的 zip 或目录。")
        raise RuntimeError("目录内没有找到任何 .whl 文件：" + str(source))
    if source.suffix.lower() != ".zip":
        raise RuntimeError("GPU 安装包仅支持 .zip（内含 .whl）或包含 .whl 的目录：" + str(source))
    try:
        zf = zipfile.ZipFile(source)
    except zipfile.BadZipFile as exc:
        raise RuntimeError("文件不是有效的 zip 压缩包（可能下载不完整或已损坏）") from exc
    except OSError as exc:
        raise RuntimeError(f"无法读取压缩包：{exc}") from exc
    with zf:
        infos = zf.infolist()
        if not infos:
            raise RuntimeError("压缩包是空的")
        names = [i.filename.replace("\\", "/") for i in infos]
        bad = [n for n in names if n.startswith("/") or ".." in Path(n).parts]
        if bad:
            raise RuntimeError("压缩包包含非法路径：" + bad[0])
        wheel_infos = [i for i in infos if i.filename.lower().endswith(".whl") and not i.is_dir()]
        if not wheel_infos:
            if any(n.endswith("torch/__init__.py") or "/torch/__init__.py" in n or n.endswith("torch/version.py")
                   or "/torch/lib/" in n for n in names):
                raise RuntimeError(
                    "这个 zip 是已安装好的 GPU 包目录树（类似原项目的 gpu-pkgs.zip：内含 torch/ 等模块而非 .whl），"
                    "且原项目的包是 cp39 编译，与本节点运行时（Python 3.10）不兼容，无法导入。"
                    "请准备包含 cp310 wheel 的 GPU 安装包（torch 2.2.2+cu121、torchvision 0.17.2+cu121 与 "
                    "torch_scatter / torch_sparse / torch_cluster 的 +pt22cu121 wheel）。")
            raise RuntimeError("压缩包内没有 .whl 文件；GPU 安装包应包含 torch、torchvision 与 PyG 扩展的 .whl 轮子")
        wheels_dir = tmp_root / "wheels"
        wheels_dir.mkdir(parents=True, exist_ok=True)
        total = max(1, sum(max(0, int(i.file_size or 0)) for i in wheel_infos))
        done = 0
        last = 0.0
        seen: Dict[str, Path] = {}
        set_state(step="解压 GPU 安装包", detail=f"共 {len(wheel_infos)} 个 wheel（{_fmt_size(total)}）")
        for info in wheel_infos:
            _check_cancel()
            base = Path(info.filename.replace("\\", "/")).name
            if base in seen:
                log("压缩包内有重名 wheel，已跳过：" + base)
                done += max(0, int(info.file_size or 0))
                continue
            out = wheels_dir / base
            seen[base] = out
            with zf.open(info) as fsrc, out.open("wb") as fdst:
                while True:
                    _check_cancel()
                    buf = fsrc.read(4 * 1024 * 1024)
                    if not buf:
                        break
                    fdst.write(buf)
                    done += len(buf)
                    now = time.time()
                    if now - last >= 0.3:
                        last = now
                        pct = 2.0 + 26.0 * min(1.0, done / total)
                        set_state(percent=round(pct, 1),
                                  detail=f"正在解压：{base}（{_fmt_size(done)} / {_fmt_size(total)}）")
        wheels = sorted(wheels_dir.glob("*.whl"))
        if not wheels:
            raise RuntimeError("压缩包内没有可用的 .whl 文件")
        return wheels_dir, wheels


def _installed_dist_versions(py: Path, names: List[str]) -> Dict[str, str]:
    """在目标 Python 内读取指定发行版的已安装版本（不 import torch，读取 dist-info 元数据）。"""
    code = (
        "import importlib.metadata as m, json\n"
        "out = {}\n"
        "for n in " + json.dumps(names) + ":\n"
        "    try:\n"
        "        out[n] = m.version(n)\n"
        "    except Exception:\n"
        "        out[n] = ''\n"
        "print(json.dumps(out))\n"
    )
    try:
        r = subprocess.run([str(py), "-c", code], capture_output=True, text=True, timeout=60,
                           encoding="utf-8", errors="replace", **_nowin())
        if r.returncode == 0 and (r.stdout or "").strip():
            data = json.loads(r.stdout.strip().splitlines()[-1])
            if isinstance(data, dict):
                return {str(k): str(v or "") for k, v in data.items()}
    except Exception:  # noqa: BLE001
        pass
    return {}


def _plan_gpu_install(wheels: List[Path], installed: Dict[str, str]) -> Dict[str, Any]:
    """校验 wheel 集合并生成离线安装计划；任何不匹配都抛出带可操作提示的 RuntimeError。"""
    parsed: List[Dict[str, Any]] = []
    problems: List[str] = []
    for w in wheels:
        info = _wheel_parse(w.name)
        if info is None:
            problems.append(f"{w.name}：不是标准 wheel 文件名")
            continue
        ok, why = _wheel_tag_check(info)
        info["path"] = str(w)
        info["file"] = w.name
        if not ok:
            problems.append(f"{w.name}：{why}")
        parsed.append(info)
    if problems:
        hint = ""
        if any(("cp39" in p) or ("cp38" in p) or ("cp311" in p) or ("cp37" in p) for p in problems):
            hint = "\n（提示：原项目的 gpu-pkgs 是 cp39 的已安装目录树，不能直接用于本节点的 Python 3.10 运行时，"
            hint += "需要 cp310 的 GPU wheel 安装包）"
        raise RuntimeError(
            "安装包内有与当前运行时（Python %d.%d）不匹配的 wheel%s：\n  %s" % (
                sys.version_info.major, sys.version_info.minor, hint, "\n  ".join(problems[:10])))
    by: Dict[str, List[Dict[str, Any]]] = {}
    for info in parsed:
        by.setdefault(info["norm"], []).append(info)

    def _pick(norm: str, prefer_cu: bool = False) -> Optional[Dict[str, Any]]:
        items = by.get(norm) or []
        if prefer_cu:
            cu_items = [x for x in items if "+cu" in str(x["version"]).lower()]
            if cu_items:
                items = cu_items
        return items[0] if items else None

    torch_info = _pick("torch", prefer_cu=True)
    vision_info = _pick("torchvision", prefer_cu=True)
    if torch_info is None:
        raise RuntimeError("安装包内缺少 torch 的 wheel（需要 torch-2.2.2+cu121-cp310-…-win_amd64.whl）")
    if vision_info is None:
        raise RuntimeError("安装包内缺少 torchvision 的 wheel（需要 torchvision-0.17.2+cu121-cp310-…-win_amd64.whl）")
    tv = str(torch_info["version"])
    vv = str(vision_info["version"])
    if "+cpu" in tv.lower():
        raise RuntimeError(f"这是 CPU 版 torch（{tv}），不是 GPU 安装包；请使用 torch-2.2.2+cu121 的 wheel")
    mt = _GPU_PKG_TORCH_RE.match(tv)
    if not mt:
        raise RuntimeError(f"不支持的 torch 版本：{tv}（本节点 GPU 包要求 torch==2.2.2+cu121）")
    cuda = mt.group(1).lower()
    if cuda != "cu121":
        raise RuntimeError(f"不支持的 CUDA 版本：{tv}（本节点要求 cu121，即 torch==2.2.2+cu121）")
    mv = _GPU_PKG_VISION_RE.match(vv)
    if not mv or mv.group(1).lower() != cuda:
        raise RuntimeError(f"torchvision 版本 {vv} 与 torch {tv} 不匹配（需要 torchvision==0.17.2+{cuda}）")
    pyg: Dict[str, str] = {}
    have_pyg = [n for n in _GPU_PKG_PYG if n in by]
    if have_pyg and len(have_pyg) < len(_GPU_PKG_PYG):
        missing = [n for n in _GPU_PKG_PYG if n not in by]
        raise RuntimeError("安装包内 PyG 扩展不完整：缺少 " + "、".join(missing) +
                           " 的 wheel（torch_scatter / torch_sparse / torch_cluster 三个需一并提供，版本后缀 +pt22" + cuda + "）")
    for n in _GPU_PKG_PYG:
        items = by.get(n) or []
        if not items:
            continue
        ver_ok = [x for x in items if str(x["version"]).lower().endswith("+pt22" + cuda)]
        if not ver_ok:
            raise RuntimeError(f"{items[0]['file']} 版本为 {items[0]['version']}，与 torch 2.2.2+{cuda} 不匹配"
                               f"（需要 +pt22{cuda} 后缀）")
        pyg[n] = str(ver_ok[0]["version"])
    specs: List[str] = [f"torch=={tv}", f"torchvision=={vv}"]
    if pyg:
        for n in _GPU_PKG_PYG:
            specs.append(f"{n}=={pyg[n]}")
        uninstall = ["torch", "torchvision"] + list(_GPU_PKG_PYG)
    else:
        bad_pyg = []
        for n in _GPU_PKG_PYG:
            cur = str(installed.get(n) or "")
            if not cur.lower().endswith("+pt22" + cuda):
                bad_pyg.append(f"{n}={cur or '未安装'}")
        if bad_pyg:
            raise RuntimeError(
                "安装包内未包含 PyG 扩展 wheel（torch_scatter / torch_sparse / torch_cluster），"
                "且当前环境的 PyG 不是与 torch 2.2.2+" + cuda + " 匹配的 GPU 版（" + "，".join(bad_pyg) + "）。"
                "请把三个 +pt22" + cuda + " 的 wheel 一并放入安装包后重试。")
        uninstall = ["torch", "torchvision"]
    return {
        "torch": tv,
        "torchvision": vv,
        "cuda": cuda,
        "pyg": pyg,
        "specs": specs,
        "uninstall": uninstall,
        "wheel_dir": str(Path(torch_info["path"]).parent),
    }


def _gpu_pkg_disk_target() -> Path:
    """离线 GPU 包安装后占用的磁盘位置（用于校验剩余空间）。"""
    return RUNTIME_DIR if RUNTIME_DIR.is_dir() else ROOT


def _parse_gpu_manifest(raw: Any, name: str) -> Dict[str, Any]:
    """解析 SHA256SUMS 清单文本（每行 `<64位hex>  <文件名>`，支持 * 前缀与引号）。"""
    text = raw.decode("utf-8-sig", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    entries: Dict[str, str] = {}
    bad: List[str] = []
    for ln, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            bad.append(str(ln))
            continue
        fname = parts[1].strip().strip('"')
        if fname.startswith("*"):
            fname = fname[1:]
        entries[Path(fname.replace("\\", "/")).name] = parts[0].lower()
    return {"name": name, "entries": entries, "bad_lines": bad}


def _find_gpu_manifest(source: Path) -> Optional[Dict[str, Any]]:
    """查找安装包内的 SHA256SUMS / SHA256SUMS.txt（zip 内或目录内）；没有返回 None。"""
    limit = 2 * 1024 * 1024
    try:
        if source.is_dir():
            for p in source.rglob("*"):
                if p.is_file() and p.name.upper() in ("SHA256SUMS", "SHA256SUMS.TXT"):
                    if p.stat().st_size > limit:
                        return {"name": p.name, "entries": {}, "bad_lines": [], "error": "校验清单文件过大"}
                    return _parse_gpu_manifest(p.read_bytes(), p.name)
            return None
        with zipfile.ZipFile(source) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                base = Path(info.filename.replace("\\", "/")).name
                if base.upper() in ("SHA256SUMS", "SHA256SUMS.TXT"):
                    if int(info.file_size or 0) > limit:
                        return {"name": base, "entries": {}, "bad_lines": [], "error": "校验清单文件过大"}
                    return _parse_gpu_manifest(zf.read(info), base)
    except Exception:  # noqa: BLE001
        return None
    return None


def _zip_entry_sha256(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> str:
    """流式计算 zip 内单个条目的 SHA256。"""
    import hashlib

    h = hashlib.sha256()
    with zf.open(info) as fh:
        while True:
            _check_cancel()
            buf = fh.read(4 * 1024 * 1024)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _verify_gpu_pkg_manifest(manifest: Dict[str, Any], wheel_items: List[Dict[str, Any]],
                             deep: bool = True) -> List[str]:
    """按清单校验 wheel（结构覆盖 + 可选 SHA256 逐文件比对）；返回问题列表。"""
    problems: List[str] = []
    if manifest.get("error"):
        return [f"{manifest.get('name') or 'SHA256SUMS'}：{manifest['error']}"]
    name = str(manifest.get("name") or "SHA256SUMS")
    bad = manifest.get("bad_lines") or []
    if bad:
        problems.append(f"{name} 第 {', '.join(bad[:5])} 行格式不合法（应为「<sha256>  <文件名>」）")
    entries = manifest.get("entries") or {}
    uncovered = [str(w["file"]) for w in wheel_items if str(w["file"]) not in entries]
    if uncovered:
        problems.append(f"{name} 未覆盖以下 wheel：" + "、".join(uncovered[:6]) +
                        (" 等" if len(uncovered) > 6 else ""))
    if not deep:
        return problems
    for item in wheel_items:
        exp = entries.get(str(item["file"]))
        if not exp:
            continue
        try:
            if item.get("path") is not None:
                got = _sha256_file(Path(item["path"]))
            elif item.get("zf") is not None and item.get("info") is not None:
                got = _zip_entry_sha256(item["zf"], item["info"])
            else:
                continue
        except InstallCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{item['file']}：无法读取（{str(exc)[:120]}）")
            continue
        if got.lower() != str(exp).lower():
            problems.append(
                f"{item['file']}：SHA256 不匹配（清单 {str(exp)[:16]}…，实际 {got[:16]}…），文件可能损坏")
    return problems


def check_gpu_package(source: str, deep: bool = True) -> Dict[str, Any]:
    """只读预检离线 GPU 安装包（zip 或 wheel 目录），不修改任何文件、不联网。

    校验项：路径 → 压缩包完整/路径穿越/解压炸弹 → 磁盘余量 → 可选 SHA256SUMS 清单
    （覆盖全部 wheel，deep 时逐文件比对哈希）→ wheel 标签与版本矩阵（torch 2.2.2+cu121、
    torchvision 0.17.2+cu121、PyG 三件套 +pt22cu121，或当前环境已装匹配 GPU 版 PyG）。
    永不抛异常（取消除外）：返回 {ok, problems, warnings, checks, wheels, plan, ...}，
    供管理后台同步展示（POST /admin/api/environment/gpu-package/check）。
    """
    out: Dict[str, Any] = {
        "ok": False, "source": "", "kind": "", "problems": [], "warnings": [],
        "checks": [], "wheels": [], "plan": {}, "total_mb": 0.0,
        "disk_free_gb": 0.0, "need_gb": 0.0, "sha256_manifest": "",
    }
    problems: List[str] = out["problems"]
    warnings: List[str] = out["warnings"]
    checks: List[Dict[str, Any]] = out["checks"]

    def add_check(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    raw = str(source or "").strip().strip('"')
    if not raw:
        problems.append("请先选择或填写 GPU 安装包（.zip 或 wheel 目录）路径")
        add_check("路径", False, "未填写路径")
        return out
    src = Path(raw).expanduser()
    out["source"] = str(src)
    if not src.exists():
        problems.append("找不到 GPU 安装包：" + str(src))
        add_check("路径", False, "文件或目录不存在")
        return out
    if src.is_dir():
        out["kind"] = "dir"
    elif src.is_file():
        out["kind"] = "zip"
    else:
        problems.append("不是有效的文件或目录：" + str(src))
        add_check("路径", False, "既不是文件也不是目录")
        return out
    if out["kind"] == "zip" and src.suffix.lower() != ".zip":
        problems.append("GPU 安装包仅支持 .zip（内含 .whl）或包含 .whl 的目录：" + str(src))
        add_check("路径", False, "后缀不是 .zip")
        return out
    add_check("路径", True, ("目录 " if out["kind"] == "dir" else "压缩包 ") + str(src))

    # 1) 收集 wheel 条目（zip 内或目录内），并做结构与规模检查
    wheel_items: List[Dict[str, Any]] = []
    zf: Optional[zipfile.ZipFile] = None
    try:
        if out["kind"] == "zip":
            try:
                zf = zipfile.ZipFile(src)
            except zipfile.BadZipFile:
                problems.append("文件不是有效的 zip 压缩包（可能下载不完整或已损坏）")
                add_check("压缩包结构", False, "不是有效的 zip 文件")
                return out
            except OSError as exc:
                problems.append(f"无法读取压缩包：{exc}")
                add_check("压缩包结构", False, "无法读取文件")
                return out
            infos = zf.infolist()
            if not infos:
                problems.append("压缩包是空的")
                add_check("压缩包结构", False, "压缩包为空")
                return out
            names = [i.filename.replace("\\", "/") for i in infos]
            bad = [n for n in names if n.startswith("/") or ".." in Path(n).parts]
            if bad:
                problems.append("压缩包包含非法路径：" + bad[0])
            wheel_infos = [i for i in infos if i.filename.lower().endswith(".whl") and not i.is_dir()]
            if not wheel_infos:
                if any(n.endswith("torch/__init__.py") or "/torch/__init__.py" in n
                       or n.endswith("torch/version.py") or "/torch/lib/" in n for n in names):
                    problems.append(
                        "这个 zip 是已安装好的 GPU 包目录树（类似原项目的 gpu-pkgs.zip：内含 torch/ 等模块而非 .whl），"
                        "且原项目的包是 cp39 编译，与本节点运行时（Python 3.10）不兼容，无法导入。"
                        "请准备包含 cp310 wheel 的 GPU 安装包（torch 2.2.2+cu121、torchvision 0.17.2+cu121 与 "
                        "torch_scatter / torch_sparse / torch_cluster 的 +pt22cu121 wheel）。")
                else:
                    problems.append("压缩包内没有 .whl 文件；GPU 安装包应包含 torch、torchvision 与 PyG 扩展的 .whl 轮子")
                add_check("压缩包结构", False, "压缩包内没有可用的 .whl 文件")
                return out
            seen: Dict[str, int] = {}
            for info in wheel_infos:
                raw_name = info.filename.replace("\\", "/")
                base = Path(raw_name).name
                size = max(0, int(info.file_size or 0))
                if raw_name.startswith("/") or ".." in Path(raw_name).parts:
                    # 非法路径条目本身就是问题，不参与后续兼容性判断（解压时会被拒绝）
                    continue
                if base in seen:
                    warnings.append(f"压缩包内有重名 wheel，安装时只使用第一个：{base}")
                    continue
                seen[base] = size
                wheel_items.append({"file": base, "size": size, "info": info, "path": None,
                                    "compress": max(0, int(info.compress_size or 0))})
            if not wheel_items:
                problems.append("压缩包内没有可用的 .whl 文件（可能全部位于非法路径下）")
                add_check("压缩包结构", False, "没有可用的 .whl 文件")
                return out
            total = sum(int(w["size"]) for w in wheel_items)
            ratio = float(total) / max(1, sum(int(w.get("compress") or 0) for w in wheel_items))
            out["total_mb"] = round(total / 1048576.0, 1)
            oversized = [w["file"] for w in wheel_items if int(w["size"]) > _GPU_PKG_MAX_FILE_BYTES]
            if oversized:
                problems.append("wheel 体积异常（单文件超过 4GB）：" + "、".join(oversized[:3]) + "，疑似损坏或解压炸弹")
            if total > _GPU_PKG_MAX_TOTAL_BYTES:
                problems.append(f"压缩包内 wheel 解压后合计 {out['total_mb']:.1f} MB，超过上限 6144 MB，拒绝解压")
            if total > 1024 * 1024 * 1024 and ratio > _GPU_PKG_MAX_RATIO:
                problems.append(f"压缩比异常（{ratio:.1f}x），疑似解压炸弹：压缩包只有 {src.stat().st_size / 1048576:.1f} MB，"
                                f"却声明解压出 {out['total_mb']:.1f} MB")
            if not problems:
                add_check("压缩包结构", True, f"{len(wheel_items)} 个 wheel，合计 {out['total_mb']:.1f} MB")
            manifest = _find_gpu_manifest(src)
        else:
            all_wheels = sorted(p for p in src.rglob("*.whl") if p.is_file())
            if not all_wheels:
                if any(src.glob("**/torch/__init__.py")) or (src / "torch" / "__init__.py").is_file():
                    problems.append(
                        "这是已安装好的 GPU 包目录树（含 torch/ 等模块，类似原项目的 gpu-pkgs），并非 wheel 安装包；"
                        "且原项目的包编译于其它 Python 版本（如 cp39），无法用于当前运行时。"
                        "请导入包含 cp310 wheel 的 zip 或目录。")
                else:
                    problems.append("目录内没有找到任何 .whl 文件：" + str(src))
                add_check("压缩包结构", False, "目录内没有可用的 .whl 文件")
                return out
            seen = {}
            for p in all_wheels:
                if p.name in seen:
                    problems.append(f"目录内有重名 wheel（不同子目录）：{p.name}，无法确定使用哪一个")
                    continue
                seen[p.name] = p.stat().st_size
                wheel_items.append({"file": p.name, "size": p.stat().st_size, "info": None,
                                    "path": str(p), "compress": 0})
            total = sum(int(w["size"]) for w in wheel_items)
            out["total_mb"] = round(total / 1048576.0, 1)
            oversized = [w["file"] for w in wheel_items if int(w["size"]) > _GPU_PKG_MAX_FILE_BYTES]
            if oversized:
                problems.append("wheel 体积异常（单文件超过 4GB）：" + "、".join(oversized[:3]))
            if total > _GPU_PKG_MAX_TOTAL_BYTES:
                problems.append(f"目录内 wheel 合计 {out['total_mb']:.1f} MB，超过上限 6144 MB")
            if not problems:
                add_check("压缩包结构", True, f"{len(wheel_items)} 个 wheel，合计 {out['total_mb']:.1f} MB")
            manifest = _find_gpu_manifest(src)

        # 2) 磁盘余量（解压临时目录 + 安装到 site-packages，约 wheel 体积的 2.2 倍 + 余量）
        disk_target = _gpu_pkg_disk_target()
        free = 0
        try:
            free = int(shutil.disk_usage(str(disk_target)).free)
        except OSError:
            free = 0
        need = int(total * _GPU_PKG_DISK_FACTOR) + _GPU_PKG_DISK_MARGIN
        out["disk_free_gb"] = round(free / 1073741824.0, 1)
        out["need_gb"] = round(need / 1073741824.0, 1)
        if free and free < need:
            problems.append(f"磁盘空间不足：安装后预计需要约 {out['need_gb']:.1f} GB，当前可用 {out['disk_free_gb']:.1f} GB"
                            f"（{disk_target}）")
            add_check("磁盘余量", False, f"可用 {out['disk_free_gb']:.1f} GB，需要约 {out['need_gb']:.1f} GB")
        else:
            add_check("磁盘余量", True, f"可用 {out['disk_free_gb']:.1f} GB，需要约 {out['need_gb']:.1f} GB")

        # 3) 可选 SHA256SUMS 清单（结构覆盖 + deep 时逐文件比对）
        if manifest is None:
            out["sha256_manifest"] = "absent"
            add_check("SHA256 清单", True, "未提供 SHA256SUMS（可选；有清单时会做逐文件哈希校验）")
        else:
            m_problems = _verify_gpu_pkg_manifest(manifest, wheel_items, deep=deep)
            if m_problems:
                out["sha256_manifest"] = "invalid"
                problems.extend(m_problems)
                add_check("SHA256 清单", False, f"{manifest.get('name') or 'SHA256SUMS'} 校验未通过")
            else:
                out["sha256_manifest"] = "verified"
                add_check("SHA256 清单", True,
                          f"{manifest.get('name') or 'SHA256SUMS'} 已覆盖全部 {len(wheel_items)} 个 wheel"
                          + ("，逐文件 SHA256 校验通过" if deep else ""))

        # 4) wheel 文件名 / 标签 / 版本矩阵（复用安装时的同一套规划逻辑）
        paths_for_plan = [Path(w["path"]) if w.get("path") else Path(w["file"]) for w in wheel_items]
        infos_parsed: List[Dict[str, Any]] = []
        for w in wheel_items:
            info = _wheel_parse(str(w["file"]))
            if info is None:
                problems.append(f"{w['file']}：不是标准 wheel 文件名")
                continue
            ok_tag, why = _wheel_tag_check(info)
            if not ok_tag:
                problems.append(f"{w['file']}：{why}")
            infos_parsed.append({"file": w["file"], "name": info["name"], "version": info["version"],
                                 "mb": round(int(w["size"]) / 1048576.0, 1)})
        out["wheels"] = infos_parsed
        if not problems:
            has_pyg = any((_wheel_parse(str(w["file"])) or {}).get("norm") in _GPU_PKG_PYG for w in wheel_items)
            installed: Dict[str, str] = {}
            if not has_pyg:
                py = runtime_python()
                if py is not None:
                    installed = _installed_dist_versions(py, list(_GPU_PKG_PYG))
            try:
                plan = _plan_gpu_install(paths_for_plan, installed)
                out["plan"] = {k: plan.get(k) for k in ("torch", "torchvision", "cuda", "pyg", "specs")}
                specs = plan.get("specs") or []
                add_check("wheel 兼容性与版本", True, "确定安装：" + "、".join(str(s) for s in specs))
            except RuntimeError as exc:
                msg = str(exc)
                problems.extend([ln.strip() for ln in msg.splitlines() if ln.strip()][:8])
                add_check("wheel 兼容性与版本", False, "wheel 版本或平台标签不匹配（详见问题列表）")
        else:
            add_check("wheel 兼容性与版本", False, "前置校验未通过，已跳过")
        out["ok"] = not problems
        return out
    except InstallCancelled:
        raise
    except Exception as exc:  # noqa: BLE001
        problems.append(f"预检 GPU 安装包时出错：{str(exc)[:300] or type(exc).__name__}")
        add_check("预检", False, "内部错误")
        out["ok"] = False
        return out
    finally:
        if zf is not None:
            try:
                zf.close()
            except Exception:  # noqa: BLE001
                pass


def install_gpu_package(source: str) -> int:
    """离线导入 GPU 安装包（bootstrap.py --install-gpu-package <zip|目录>）。

    安装包为含 cp310 GPU wheel 的 zip 或目录：torch 2.2.2+cu121、torchvision 0.17.2+cu121，
    以及 PyG 三件套（torch_scatter / torch_sparse / torch_cluster 的 +pt22cu121 wheel；
    若当前环境已装匹配的 GPU 版 PyG 可省略）。完全离线：pip 使用 --no-index --find-links。
    返回 0 成功、1 失败/取消；进度写入 data/bootstrap/gpu-package-status.json 供管理后台轮询。
    """
    global CANCEL_FLAG_WATCH
    CANCEL_FLAG_WATCH = True
    py = runtime_python()
    if py is None:
        log("导入 GPU 安装包失败：尚未安装便携 Python，请先完成首次环境安装")
        set_state(status="error", error="尚未安装便携 Python，请先完成首次环境安装",
                  step="导入 GPU 安装包失败", can_cancel=False)
        return 1
    src = Path(str(source or "").strip().strip('"')).expanduser()
    tmp_root = BOOT_DIR / ("gpu-pkg-" + str(os.getpid()))
    try:
        CANCEL.clear()
        try:
            (BOOT_DIR / "cancel.flag").unlink(missing_ok=True)
        except OSError:
            pass
        set_state(status="installing", percent=1.0, step="准备导入 GPU 安装包",
                  detail="正在检查安装包与运行环境", error="", done=False, cancelled=False,
                  confirmed=True, can_cancel=True, download=None, logs=[])
        log("离线导入 GPU 安装包：" + str(src))
        if not src.exists():
            raise RuntimeError("找不到 GPU 安装包：" + str(src))
        gpu = detect_gpu()
        log("本机 GPU 检测：" + json.dumps(gpu, ensure_ascii=False))
        if not gpu.get("available"):
            log("提示：当前未检测到可用 NVIDIA GPU；仍会安装 GPU 版 PyTorch，但 torch.cuda.is_available() 可能为 False")
        # 同步预检（与 /admin/api/environment/gpu-package/check 同一套逻辑）：
        # 压缩包结构 / 路径穿越 / 解压炸弹 / 磁盘余量 / SHA256SUMS 清单 / wheel 版本矩阵。
        # 这里 deep=False 只做清单结构校验；实际文件 SHA256 在解压后按写入磁盘的文件比对，
        # 避免对 GB 级 zip 重复解压两遍。
        chk = check_gpu_package(str(src), deep=False)
        _check_cancel()
        for cname, cok, cdet in [(c["name"], c["ok"], c["detail"]) for c in chk.get("checks") or []]:
            log("预检 · " + cname + "：" + ("通过" if cok else "未通过") + ("（" + cdet + "）" if cdet else ""))
        if not chk.get("ok"):
            raise RuntimeError("GPU 安装包校验未通过：\n  " + "\n  ".join(chk.get("problems") or ["未知问题"]))
        src_manifest = _find_gpu_manifest(src)
        tmp_root.mkdir(parents=True, exist_ok=True)
        wheel_dir, wheels = _prepare_gpu_wheels(src, tmp_root)
        _check_cancel()
        set_state(percent=30.0, step="校验 GPU 安装包",
                  detail=f"已收集 {len(wheels)} 个 wheel，正在校验版本与平台标签")
        log("已收集 wheel：" + ", ".join(w.name for w in wheels[:10]) + (" ..." if len(wheels) > 10 else ""))
        # SHA256SUMS 清单：按解压后的实际文件逐文件校验（目录模式同时覆盖源目录内的清单）
        manifest = _find_gpu_manifest(wheel_dir) or src_manifest
        if manifest is not None:
            final_items = [{"file": w.name, "path": str(w)} for w in wheels]
            m_problems = _verify_gpu_pkg_manifest(manifest, final_items, deep=True)
            if m_problems:
                raise RuntimeError("GPU 安装包 SHA256 校验未通过：\n  " + "\n  ".join(m_problems))
            log("SHA256SUMS 逐文件校验通过：" + str(manifest.get("name") or "SHA256SUMS"))
        installed: Dict[str, str] = {}
        has_pyg_wheels = any((_wheel_parse(w.name) or {}).get("norm") in _GPU_PKG_PYG for w in wheels)
        if not has_pyg_wheels:
            installed = _installed_dist_versions(py, list(_GPU_PKG_PYG))
        plan = _plan_gpu_install(wheels, installed)
        set_state(percent=34.0, detail="校验通过：" + ", ".join(plan["specs"]))
        log("安装计划（完全离线，不访问网络）：" + " ".join(plan["specs"]))
        _check_cancel()
        # 1) 卸载旧版本（torch / torchvision，必要时含 PyG 三件套）
        set_state(step="卸载旧版 PyTorch / PyG", detail="移除 " + ", ".join(plan["uninstall"]))
        _pip_run(py, ["uninstall", "-y"] + plan["uninstall"], 34.0, 40.0, "卸载旧版 PyTorch / PyG 扩展")
        _check_cancel()
        # 2) 离线安装（--no-index 禁止联网；--only-binary 避免尝试从源码构建）
        set_state(step="离线安装 GPU 版 PyTorch", detail="正在从本地 wheel 安装（不访问网络）")
        _pip_install_stream(py, ["--no-index", "--only-binary=:all:", "--find-links", str(wheel_dir)]
                            + plan["specs"], 40.0, 92.0, "离线安装 GPU 版 PyTorch")
        _check_cancel()
        # 3) 安装后校验
        set_state(percent=93.0, step="校验 GPU 版安装结果", detail="正在导入 torch 探测 CUDA", download=None)
        st = torch_status(py)
        log("安装后 torch 状态：" + json.dumps(st, ensure_ascii=False))
        if st.get("variant") != "gpu":
            raise RuntimeError("GPU 包安装完成但 torch 不是 GPU 版：" + json.dumps(st, ensure_ascii=False))
        final = check_deps(py)
        missing = final.get("missing") or []
        if missing:
            log("提示：运行环境仍缺少模块（不属于 GPU 安装包内容，可在设置页「补装/修复运行环境」）：" +
                ", ".join(missing[:12]))
        else:
            clear_skip_flag()
        if not st.get("cuda"):
            log("提示：torch.cuda.is_available() 为 False（未检测到可用 NVIDIA GPU 或驱动版本过低），"
                "GPU 版已安装但可能只能以 CPU 运行")
        set_state(status="done", percent=100.0, step="GPU 安装包导入完成",
                  detail="torch=" + str(st.get("version") or "?") +
                         (" · CUDA 可用" if st.get("cuda") else " · CUDA 不可用"),
                  done=True, can_cancel=False, cancelled=False, download=None, missing=missing)
        log("GPU 安装包导入完成并校验通过：torch=" + str(st.get("version") or "?") +
            " · CUDA=" + str(bool(st.get("cuda"))) + " · 缺失模块=" + (", ".join(missing) or "无"))
        return 0
    except InstallCancelled:
        set_state(status="cancelled", step="已取消导入", detail="已取消导入 GPU 安装包",
                  done=False, can_cancel=False, cancelled=True, error="", download=None)
        log("已取消导入 GPU 安装包")
        return 1
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)[:600] or type(exc).__name__
        log("导入 GPU 安装包失败：" + msg)
        log(traceback.format_exc(limit=6))
        try:
            BOOT_DIR.mkdir(parents=True, exist_ok=True)
            PY_ERR_FILE.write_text(msg + "\n" + traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        set_state(status="error", error=msg, step="导入 GPU 安装包失败", detail=msg,
                  can_cancel=False, done=False, download=None)
        return 1
    finally:
        try:
            _rmtree_retry(tmp_root)
        except Exception:  # noqa: BLE001
            pass


def _pip_run(py: Path, sub_args: List[str], step_start: float, step_end: float, label: str) -> None:
    """执行 pip 子命令（uninstall 等非安装操作），带日志透传。"""
    cmd = [str(py), "-m", "pip"] + sub_args + ["--disable-pip-version-check"]
    env = _env_with_scripts(py)
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", bufsize=1, env=env, **_subproc_kwargs())
    ACTIVE_PROCS.append(proc)
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            _check_cancel()
            line = raw.rstrip("\r\n")
            if line.strip():
                log("  " + line[:220])
        rc = proc.wait(timeout=600)
        if rc != 0:
            raise RuntimeError(label + "失败（pip 退出码 " + str(rc) + "）")
        set_state(percent=round(step_end - 0.5, 1), detail=label + " 完成", download=None)
    finally:
        try:
            ACTIVE_PROCS.remove(proc)
        except ValueError:
            pass


# --------------------------------------------------------------------------- Web 进度界面
PAGE_FILE = Path(__file__).resolve().parent / "install-page.html"
PAGE_HTML = PAGE_FILE.read_text(encoding="utf-8") if PAGE_FILE.is_file() else "<html><body>安装页面缺失：" + str(PAGE_FILE) + "</body></html>"


class Handler(BaseHTTPRequestHandler):
    last_query: Dict[str, str] = {}
    # 记录当前页面的心跳时间：浏览器关闭时页面发出的心跳停止，安装器据此自动终止安装并清理
    page_alive: float = 0.0
    page_seen: bool = False

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _send(self, code: int, body: bytes, ctype: str = "text/plain; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/api/status"):
            Handler.page_alive = time.time()
            Handler.page_seen = True
        if path == "/":
            Handler.last_query = {
                k: (v[0] if v else "")
                for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()
            }
            injected = "<script>window.RS_BOOT_QUERY=" + json.dumps(
                Handler.last_query, ensure_ascii=False
            ).replace("</", "<\\/") + ";</script>"
            page = PAGE_HTML.replace("</head>", injected + "</head>", 1)
            self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/api/pick-result":
            self._send(200, json.dumps({"pending": True}).encode("utf-8"), "application/json")
        elif path == "/api/status":
            with _LOCK:
                data = dict(STATE)
                data["logs"] = list(STATE["logs"])
                torch_cached = STATE.get("torch") or {}
            data["torch"] = torch_cached
            data["port"] = gateway_port()
            data["query"] = Handler.last_query
            self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json")
        else:
            msg = ("<html><body style='font:15px/1.7 sans-serif;padding:40px'>"
                   "<h2>RetroSyn 环境尚未安装完成</h2><p>请先 <a href='/'>打开安装进度页</a> 等待依赖安装完毕，"
                   "管理界面将在安装后自动打开。</p></body></html>").encode("utf-8")
            self._send(503, msg, "text/html; charset=utf-8")

    def do_POST(self) -> None:
        global _INSTALL_STARTED
        path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            body = {}
        if path == "/api/pick-folder":
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            from app.services import folder_picker

            out = folder_picker.pick_folder(
                initial=str(body.get("initial") or ""),
                title=str(body.get("title") or "选择模型权重目录"),
            )
            self._send(200, json.dumps({"ok": True, **out}, ensure_ascii=False).encode("utf-8"), "application/json")
            return
        if path == "/api/cancel":
            self._send(200, json.dumps(request_cancel(), ensure_ascii=False).encode("utf-8"), "application/json")
            return
        if path == "/api/cleanup":
            removed = cleanup_residuals(remove_incomplete_runtime=True)
            clear_confirmed()
            log("已清理残留文件：" + (", ".join(removed) or "无"))
            self._send(200, json.dumps({"ok": True, "removed": removed}, ensure_ascii=False).encode("utf-8"), "application/json")
            return
        if path == "/api/skip":
            # 「跳过完整安装」：只装最小网关依赖，先让管理后台跑起来；PyTorch/模型依赖稍后在设置页补装
            if _INSTALL_STARTED and STATE.get("status") in ("installing", "verifying", "done", "skipped"):
                self._send(409, b'{"ok":false,"error":"installation already in progress"}', "application/json")
                return
            if STATE.get("status") in ("done", "skipped"):
                self._send(409, b'{"ok":false,"error":"installation already finished"}', "application/json")
                return
            mirror = str(body.get("mirror") or "auto")
            CANCEL.clear()
            _INSTALL_STARTED = True
            set_state(status="installing", percent=1.0, step="跳过完整安装", detail="准备下载便携 Python（约 35MB）与最小网关依赖（约 60MB）",
                      error="", confirmed=True, cancelled=False, can_cancel=True, can_skip=False,
                      skipped=False, mode="gateway", mirror=mirror, download=None)
            log("用户已点击「跳过完整安装」：仅安装最小网关依赖，PyTorch 与模型依赖稍后在管理后台补装")
            threading.Thread(target=_do_gateway_install, args=(mirror,), daemon=True).start()
            self._send(200, b'{"ok": true}', "application/json")
            return
        if path != "/api/start":
            self._send(404, b"not found")
            return
        if _INSTALL_STARTED and STATE.get("status") in ("installing", "verifying"):
            self._send(409, b'{"ok":false,"error":"installation already in progress"}', "application/json")
            return
        mode = str(body.get("mode") or "auto")
        mirror = str(body.get("mirror") or "auto")
        force = bool(body.get("force"))
        models_dir = str(body.get("models_dir") or "").strip()
        try:
            save_models_dir(models_dir)
        except ValueError as exc:
            self._send(400, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8"), "application/json")
            return
        CANCEL.clear()
        _INSTALL_STARTED = True
        set_confirmed(mode, mirror, models_dir)
        set_state(status="installing", percent=1.0, step="正在启动安装", detail="",
                  error="", confirmed=True, cancelled=False, can_cancel=True, can_skip=False,
                  mode=mode, mirror=mirror)
        log("用户已点击「确定安装」，开始安装（模式=" + mode + "，镜像=" + mirror +
            ("，模型目录=" + models_dir if models_dir else "") + "）")
        threading.Thread(target=do_install, args=(mode, mirror, force, models_dir), daemon=True).start()
        self._send(200, b'{"ok": true}', "application/json")


def _desktop_gui() -> bool:
    """当前是否为可拉起浏览器的图形桌面会话（容器 / SSH / 无 DISPLAY 的服务器为 False）。"""
    try:
        root = str(ROOT)
        if root not in sys.path:
            sys.path.insert(0, root)
        from app.envprobe import gui_session

        return gui_session()
    except Exception:  # noqa: BLE001
        if sys.platform == "win32":
            return True
        if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY") or os.environ.get("SSH_CLIENT"):
            return False
        if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
            return False
        if sys.platform == "darwin":
            return True
        if sys.platform.startswith("linux"):
            return bool(
                os.environ.get("DISPLAY")
                or os.environ.get("WAYLAND_DISPLAY")
                or os.environ.get("XDG_CURRENT_DESKTOP")
            )
        return False


def _wait_and_open(port: int, path: str = "/", timeout: float = 45.0) -> int:
    """等待本机端口就绪后打开浏览器，避免打开过早显示「无法访问」。"""
    import socket
    import webbrowser

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.05)
    else:
        return 1
    try:
        webbrowser.open("http://127.0.0.1:" + str(port) + path)
        return 0
    except Exception:  # noqa: BLE001
        return 1


def _make_server(port: int) -> ThreadingHTTPServer:
    """绑定 127.0.0.1:port；失败重试数次（Windows 上缩小 SO_REUSEADDR 冲突面）。"""
    last_err: Optional[Exception] = None
    for _ in range(25):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            srv.allow_reuse_address = True
            # Linux 上 ThreadingHTTPServer 默认 daemon_threads=True，但显式声明避免
            # 退出时被阻塞的 handler 线程拖住（页面轮询/长连接）。
            srv.daemon_threads = True
            return srv
        except OSError as exc:
            last_err = exc
            time.sleep(0.2)
    assert last_err is not None
    raise last_err


def serve(open_browser: bool = True) -> None:
    port = gateway_port()
    try:
        server = _make_server(port)
    except OSError as exc:
        print("[RetroSyn] 端口 " + str(port) + " 已被占用：" + str(exc), flush=True)
        if runtime_python() and check_deps(runtime_python()).get("ok"):
            raise SystemExit(42)
        raise
    log("安装进度页已打开：http://127.0.0.1:" + str(port))
    # 图形桌面（Windows / macOS / Linux 桌面）自动打开安装确认页；无桌面、SSH、容器只打印 URL
    if not REHEARSE and open_browser and _desktop_gui():
        threading.Thread(target=_wait_and_open, args=(port, "/"), daemon=True).start()

    def _watch_page_closed() -> None:
        """页面关闭检测：安装进行中若页面心跳停止（标签/窗口被关闭），自动终止并清理。"""
        while True:
            time.sleep(1.0)
            if REHEARSE or not Handler.page_seen or PAGE_CLOSED:
                continue
            st = STATE.get("status")
            if st not in ("installing", "verifying", "extracting"):
                continue
            # 「跳过完整安装」是后台快速通道（且往往发生在 bootstrap.ps1 交接后尚未来得及
            # 打开页面的窗口期），不因页面心跳缺失而中止，避免误杀；用户可点「终止」取消。
            if STATE.get("mode") == "gateway":
                continue
            alive = Handler.page_alive
            if alive > 0 and time.time() - alive > PAGE_ALIVE_TIMEOUT:
                log("检测到安装页面已关闭（%.0f 秒无心跳），自动终止安装并清理残留" % PAGE_ALIVE_TIMEOUT)
                CANCEL.set()
                try:
                    request_cancel("用户关闭安装页面")
                except Exception as exc:  # noqa: BLE001
                    log("关页清理失败：" + str(exc)[:160])

    def _watch_done() -> None:
        """安装完成后先让页面看到 done 状态，再关闭安装器释放端口。

        不在这里假定 /admin 已就绪：前端会拨打 /admin/api/whoami，
        只有正式管理后台（由 start.bat/start.sh 随后启动）真正起来后才跳转。
        """
        while True:
            time.sleep(0.5)
            if STATE.get("status") in ("done", "skipped") and not REHEARSE:
                time.sleep(1.6)
                log("安装器退出，正在启动管理界面…")
                # 强制结束整个进程：ThreadingHTTPServer 的 handler 线程可能仍在阻塞 poll，
                # 延迟退出会拖慢 start.bat 拉起正式管理界面。
                os._exit(42)

    threading.Thread(target=_watch_page_closed, daemon=True).start()
    threading.Thread(target=_watch_done, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _write_error_file(text: str) -> None:
    try:
        BOOT_DIR.mkdir(parents=True, exist_ok=True)
        PY_ERR_FILE.write_text(text, encoding="utf-8")
    except OSError:
        pass


def direct_install(mode: str = "auto", mirror: str = "auto", models_dir: str = "",
                   force: bool = False) -> int:
    """命令行直接安装（bootstrap.py --direct）：不启动 Web 服务、不需要浏览器。

    在当前终端实时打印安装进度（百分比 / 当前步骤 / 当前下载文件），完整日志写入
    data/bootstrap/install.log。成功返回 42（与 Web 安装完成一致，供 start.sh 继续拉起服务），
    失败返回 1。
    """
    effective_mode = mode if mode in ("auto", "gpu", "cpu") else "auto"
    mirror = mirror or "auto"
    # 先探测 GPU，把「最终会装哪个版本」明确打印出来（--mode=gpu 但本机不可用时不静默降级）
    gpu = detect_gpu()
    can_gpu = bool(gpu.get("can_gpu"))
    if effective_mode == "cpu":
        chosen = "cpu"
        why = "已指定 CPU 版"
    elif effective_mode == "gpu":
        if can_gpu:
            chosen = "gpu"
            why = "已指定 GPU 版（CUDA 12.1）"
        else:
            chosen = "cpu"
            why = ("指定了 GPU 版，但本机不可用（" + str(gpu.get("reason") or "未检测到可用 NVIDIA GPU") +
                   "），已自动回退 CPU 版并继续安装（无需手动处理）")
    else:
        chosen = "gpu" if can_gpu else "cpu"
        why = ("自动选择 GPU 版：" if can_gpu else "自动选择 CPU 版：") + str(gpu.get("reason") or "")
    print("[RetroSyn] PyTorch 版本：" + ("GPU 版（CUDA 12.1，约 2.3 GB）" if chosen == "gpu" else "CPU 版（约 143 MB）") +
          " — " + why, flush=True)
    effective_mode = chosen
    if models_dir:
        try:
            save_models_dir(models_dir)
        except Exception as exc:  # noqa: BLE001
            log("模型目录无效，已忽略：" + str(exc))
            models_dir = ""
    log("直接安装模式（终端）：不需要浏览器与安装页，进度实时打印到本终端")
    log("安装参数：模式=" + effective_mode + " · 镜像=" + mirror +
        (" · 模型目录=" + models_dir if models_dir else ""))
    stop = threading.Event()

    def _print_progress() -> None:
        last: Any = None
        while not stop.is_set():
            pct = STATE.get("percent")
            step = str(STATE.get("step") or "")
            detail = str(STATE.get("detail") or "")
            dl = STATE.get("download") or {}
            key = (pct, step, detail, dl.get("file"), dl.get("done"), dl.get("total"))
            if pct is not None and key != last:
                last = key
                line = "  [%5.1f%%] %s" % (float(pct), step or str(STATE.get("status") or ""))
                if detail:
                    line += " — " + detail[:180]
                if dl.get("file"):
                    line += "  (" + str(dl.get("file"))
                    if dl.get("done") and dl.get("total"):
                        line += " " + str(dl.get("done")) + "/" + str(dl.get("total"))
                    line += ")"
                print(line, flush=True)
            stop.wait(0.5)

    worker = threading.Thread(target=do_install, args=(effective_mode, mirror, force, models_dir), daemon=True)
    monitor = threading.Thread(target=_print_progress, daemon=True)
    monitor.start()
    worker.start()
    while worker.is_alive():
        worker.join(timeout=0.5)
    stop.set()
    monitor.join(timeout=1.0)
    status = str(STATE.get("status") or "")
    if status == "done":
        print("[RetroSyn] 直接安装完成：" + str(STATE.get("detail") or "全部依赖已就绪"), flush=True)
        return 42
    err = str(STATE.get("error") or "").strip() or ("安装状态=" + (status or "unknown"))
    print("[RetroSyn] 直接安装失败：" + err, flush=True)
    print("[RetroSyn] 详细日志：data/bootstrap/install.log 与 data/bootstrap/bootstrap-py.log", flush=True)
    return 1


def main() -> int:
    global BOOT_DIR, LOG_FILE, CONFIRM_FILE, REHEARSE, REHEARSE_PORT, _INSTALL_STARTED, STATUS_FILE
    ap = argparse.ArgumentParser(description="RetroSyn 在线环境安装器")
    ap.add_argument("--check", action="store_true", help="仅检查环境，不启动 Web 服务")
    ap.add_argument("--probe-gpu", action="store_true", help="只探测本机 GPU 能力并输出 key=value 行后退出（供 start.sh 交互菜单使用）")
    ap.add_argument("--force", action="store_true", help="强制重新校验/补装依赖（跳过确认）")
    ap.add_argument("--confirmed", action="store_true", help="已在前一步确认，直接进入安装")
    ap.add_argument("--skip", action="store_true", help="跳过完整安装：仅安装最小网关依赖以便先进入管理后台，稍后在设置页补装")
    ap.add_argument("--repair", action="store_true", help="由管理后台调用：后台补装/修复运行环境（不启动安装页）")
    ap.add_argument("--repair-target", choices=["full", "gateway"], default="full", help="--repair 的目标：full=完整环境，gateway=仅网关最小依赖")
    ap.add_argument("--mode", choices=["auto", "gpu", "cpu"], default="", help="安装时使用的 PyTorch 方案（auto/gpu/cpu；不传则沿用上次确认值或 auto）")
    ap.add_argument("--mirror", default="", help="安装时使用的 PyPI 镜像（不传则沿用上次确认值或 auto：测速选最快）")
    ap.add_argument("--models-dir", default="", help="固定模型权重目录（配合 --auto / --direct 使用）")
    ap.add_argument("--auto", action="store_true", help="全自动安装：不等待页面点击「确定安装」，直接开始安装（无浏览器场景也生效）")
    ap.add_argument("--direct", action="store_true", help="命令行直接安装：不启动 Web 安装页，在当前终端实时显示进度；成功返回 42 让 start.sh 继续拉起服务")
    ap.add_argument("--no-open", action="store_true", help="不要自动打开浏览器（由 bootstrap.ps1 交接时使用）")
    ap.add_argument("--rehearse", action="store_true", help="手动演练模式：模拟安装/终止/清理，不修改真实环境")
    ap.add_argument("--port", type=int, default=18081, help="演练模式使用的端口（默认 18081）")
    ap.add_argument("--switch-torch", choices=["cpu", "gpu"], help="按需切换 PyTorch 变体后退出（gpu=装 CUDA 版；cpu=卸载 GPU 版回到 CPU）")
    ap.add_argument("--install-gpu-package", default="", help="由管理后台调用：离线导入 GPU 安装包（包含 cp310 GPU wheel 的 .zip 或目录）后退出")
    ap.add_argument("--check-gpu-package", default="", help="只读预检 GPU 安装包（zip 或 wheel 目录），输出 JSON 后退出")
    ap.add_argument("--no-deep", action="store_true", help="--check-gpu-package 时跳过逐文件 SHA256 计算（只校验清单结构与覆盖）")
    args = ap.parse_args()
    if args.probe_gpu:
        g = detect_gpu()
        for k in ("can_gpu", "available"):
            print("%s=%d" % (k, 1 if g.get(k) else 0))
        for k in ("name", "driver", "cuda", "reason"):
            print("%s=%s" % (k, str(g.get(k) or "").replace("\n", " ")))
        return 0
    if args.check_gpu_package:
        try:
            res = check_gpu_package(args.check_gpu_package, deep=not args.no_deep)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "problems": ["预检失败：" + str(exc)[:300]], "warnings": [], "checks": []}
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if args.switch_torch:
        BOOT_DIR.mkdir(parents=True, exist_ok=True)
        return switch_torch(args.switch_torch)
    if args.install_gpu_package:
        BOOT_DIR.mkdir(parents=True, exist_ok=True)
        try:
            with PY_LOG_FILE.open("a", encoding="utf-8") as fh:
                fh.write("\n==== " + time.strftime("%Y-%m-%d %H:%M:%S") +
                         " bootstrap.py --install-gpu-package " + str(args.install_gpu_package) + "\n")
        except OSError:
            pass
        STATUS_FILE = BOOT_DIR / "gpu-package-status.json"
        try:
            STATUS_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        return install_gpu_package(args.install_gpu_package)
    REHEARSE = args.rehearse
    REHEARSE_PORT = args.port
    if REHEARSE:
        BOOT_DIR = DATA_DIR / "bootstrap-rehearse"
        LOG_FILE = BOOT_DIR / "install.log"
        CONFIRM_FILE = BOOT_DIR / "confirmed"
    BOOT_DIR.mkdir(parents=True, exist_ok=True)
    # 启动即写自有日志，避免 bootstrap.py 静默退出时无从排查。
    try:
        with PY_LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write("\n==== " + time.strftime("%Y-%m-%d %H:%M:%S") +
                     " bootstrap.py 启动 args=" + json.dumps(sys.argv[1:], ensure_ascii=False) +
                     " cwd=" + os.getcwd() + " py=" + sys.executable + "\n")
    except OSError:
        pass
    if args.direct:
        return direct_install(mode=(args.mode or "auto"), mirror=(args.mirror or "auto"),
                              models_dir=args.models_dir, force=args.force)
    if args.repair:
        # 管理后台后台补装：进度持续写入独立状态文件供轮询，不启动 HTTP 安装页
        STATUS_FILE = BOOT_DIR / "repair-status.json"
        try:
            STATUS_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        return repair_install(target=args.repair_target, mode=(args.mode or "auto"), mirror=(args.mirror or "auto"), force=args.force)
    # 启动时清理上次中断留下的临时下载/解压文件，保证零残留（但保留 confirmed）
    stale = cleanup_residuals(remove_incomplete_runtime=False)
    if stale:
        log("已清理上次中断残留：" + ", ".join(stale))
    if not args.check:
        log("bootstrap.py 运行中：python=" + str(sys.version.split()[0]) + " · 可执行文件=" + sys.executable)
    gpu = detect_gpu()
    py = runtime_python()
    deps = {"ok": False, "missing": [m for _, m in REQUIRED_PACKAGES]} if REHEARSE else (
        check_deps(py) if py else {"ok": False, "missing": [m for _, m in REQUIRED_PACKAGES]})
    preview = gpu.get("recommended", "cpu")
    # 已就绪判定：若默认首选 GPU 且当前只有 CPU 版 torch，则视为还需补装 GPU 版
    need_torch_fix = bool(
        deps.get("ok") and preview == "gpu" and gpu.get("can_gpu", gpu.get("available"))
        and not deps.get("cuda")
    )
    ready = (not REHEARSE) and bool(py and deps.get("ok") and not need_torch_fix and not args.force)
    plan = build_plan(py, deps, gpu, "auto", "auto", args.force)
    models_dir = ""
    if not REHEARSE:
        try:
            db = DATA_DIR / "infer.sqlite3"
            if db.is_file():
                con = sqlite3.connect("file:" + db.as_posix() + "?mode=ro", uri=True, timeout=1.0)
                try:
                    models_dir = _kv_setting(con, "MODELS_DIR")
                finally:
                    con.close()
        except Exception:  # noqa: BLE001
            pass
    if args.models_dir:
        models_dir = args.models_dir
    set_state(gpu=gpu, runtime_python=str(py or ""), missing=deps.get("missing") or [],
              plan=plan, os=platform.platform(), effective_mode=plan["effective_mode"],
              models_dir=models_dir, rehearse=REHEARSE)
    log("检查环境：Python=" + str(deps.get("python") or "未安装") + " 依赖齐全=" + str(deps.get("ok")) +
        " GPU=" + gpu.get("recommended", "cpu") + " 就绪=" + str(ready) + (" 演练模式" if REHEARSE else ""))
    if args.check:
        print(json.dumps({"python": py and str(py), "deps": deps, "gpu": gpu, "ready": ready}, ensure_ascii=False, indent=2))
        return 0 if ready else 1

    if args.skip:
        # Windows 无 Python 阶段（bootstrap.ps1）已解压便携 Python 并选择跳过完整安装
        _INSTALL_STARTED = True
        CANCEL.clear()
        mirror = str(args.mirror or "auto")
        set_state(status="installing", percent=1.0, step="跳过完整安装",
                  detail="准备下载便携 Python（约 35MB）与最小网关依赖（约 60MB）",
                  error="", confirmed=True, cancelled=False, can_cancel=True, can_skip=False,
                  skipped=False, mode="gateway", mirror=mirror, download=None)
        log("已在前一步选择「跳过完整安装」：仅安装最小网关依赖")
        threading.Thread(target=_do_gateway_install, args=(mirror,), daemon=True).start()
    elif ready:
        set_state(status="done", percent=100.0, step="环境已就绪", detail="正在启动管理界面…",
                  confirmed=True, done=True, can_cancel=False)
    else:
        conf = None if (args.force or REHEARSE) else load_confirmed()
        if args.confirmed or conf or args.auto:
            _INSTALL_STARTED = True
            mode = args.mode or str((conf or {}).get("mode") or "auto")
            mirror = args.mirror or str((conf or {}).get("mirror") or "auto")
            models_dir = args.models_dir or str((conf or {}).get("models_dir") or "") or models_dir
            save_models_dir(models_dir)
            set_confirmed(mode, mirror, models_dir)
            set_state(status="installing", percent=1.0, step="已确认，正在启动安装", detail="",
                      confirmed=True, can_cancel=True, models_dir=models_dir or STATE.get("models_dir", ""))
            log(("检测到 --auto：全自动安装，无需页面确认，直接开始" if args.auto and not (args.confirmed or conf)
                 else "检测到已确认标记，继续安装") +
                "（模式=" + mode + "，镜像=" + mirror +
                ("，模型目录=" + models_dir if models_dir else "") + "）")
            threading.Thread(target=do_install, args=(mode, mirror, args.force, models_dir), daemon=True).start()
        else:
            set_state(status="confirm", percent=0.0, step="等待确认安装",
                      detail="检查完成，点击「确定安装」后才会开始下载与安装", confirmed=False, can_cancel=False)
            log("等待用户在 Web 页面点击「确定安装」")
    serve(open_browser=not args.no_open)
    # 仅当环境真正就绪（启动时 ready，或本次安装成功 done）才返回 42 交给启动器拉起管理界面；
    # 用户终止/安装失败时返回非 0，避免 start.bat 无限重进安装页。
    env_ready = bool(ready) or (STATE.get("status") in ("done", "skipped") and not REHEARSE)
    if REHEARSE:
        return 0
    return 42 if env_ready else 1


def _run() -> int:
    try:
        return main()
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        tb = traceback.format_exc()
        _write_error_file(tb)
        try:
            BOOT_DIR.mkdir(parents=True, exist_ok=True)
            with PY_LOG_FILE.open("a", encoding="utf-8") as fh:
                fh.write("启动失败：\n" + tb)
        except OSError:
            pass
        print("[RetroSyn] 安装器启动失败：" + tb, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(_run())
