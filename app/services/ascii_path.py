"""中文/非 ASCII 路径兼容层。

背景：模型权重、数据目录或整个安装文件夹可能位于含中文的路径（如
`D:\\模型\\RetroSyn-Node`）。Python 3 自身支持 Unicode 路径，但上游 CLI
（OmegaConf / syntheseus）、部分 C++ 扩展（torch / h5py / RDKit）以及
Windows 下的子进程在遇到非 ASCII 路径时可能解码失败或找不到权重文件。

策略（零拷贝、无需管理员权限）：
1. Windows 优先尝试 `GetShortPathNameW` 获取 8.3 短路径；
2. 若短路径仍含非 ASCII 或不可用，在 ASCII 别名目录下创建指向真实目录的
   NTFS 目录联接（junction）/ POSIX 符号链接（symlink）；
3. 所有传给模型 worker、CLI 子进程、规则子进程的环境变量与命令行路径统一
   使用 ASCII 安全路径，并附带 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`。

真实文件始终留在用户原来的中文目录中，别名只是入口，不复制任何权重。
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys
import threading
import time
from pathlib import Path
from typing import Dict, Optional

_LOCK = threading.RLock()
_CACHE: Dict[str, Path] = {}
_ALIAS_ROOT: Optional[Path] = None


def is_ascii(text: str) -> bool:
    try:
        text.encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def _alias_root() -> Path:
    global _ALIAS_ROOT
    if _ALIAS_ROOT is not None:
        return _ALIAS_ROOT
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP") or str(Path.home())
    else:
        base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    _ALIAS_ROOT = Path(base) / "retrosyn-node" / "alias"
    _ALIAS_ROOT.mkdir(parents=True, exist_ok=True)
    return _ALIAS_ROOT


def _kernel32():
    import ctypes.wintypes as wt

    k = ctypes.windll.kernel32
    k.GetShortPathNameW.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.DWORD]
    k.GetShortPathNameW.restype = wt.DWORD
    k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    k.CreateFileW.restype = wt.HANDLE
    k.DeviceIoControl.argtypes = [
        wt.HANDLE,
        wt.DWORD,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
        ctypes.c_void_p,
    ]
    k.DeviceIoControl.restype = wt.BOOL
    k.CloseHandle.argtypes = [wt.HANDLE]
    k.CloseHandle.restype = wt.BOOL
    return k, wt


def _windows_short_path(path: Path) -> Optional[Path]:
    if os.name != "nt":
        return None
    try:
        k, _ = _kernel32()
        buf = ctypes.create_unicode_buffer(4096)
        n = k.GetShortPathNameW(str(path), buf, len(buf))
        if n and is_ascii(buf.value) and Path(buf.value).is_dir():
            return Path(buf.value)
    except Exception:  # noqa: BLE001
        pass
    return None


def _windows_junction(alias: Path, target: Path) -> bool:
    """用 FSCTL_SET_REPARSE_POINT 创建 NTFS 目录联接（无需管理员权限）。"""
    if os.name != "nt":
        return False
    try:
        kernel32, wt = _kernel32()
        GENERIC_WRITE = 0x40000000
        FILE_SHARE = 0x00000007
        OPEN_EXISTING = 3
        FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
        FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
        FSCTL_SET_REPARSE_POINT = 0x000900A4
        IO_REPARSE_TAG_MOUNT_POINT = 0xA000000C

        class REPARSE_DATA_BUFFER(ctypes.Structure):
            _fields_ = [
                ("ReparseTag", wt.DWORD),
                ("ReparseDataLength", wt.WORD),
                ("Reserved", wt.WORD),
                ("SubstituteNameOffset", wt.WORD),
                ("SubstituteNameLength", wt.WORD),
                ("PrintNameOffset", wt.WORD),
                ("PrintNameLength", wt.WORD),
                ("Flags", wt.DWORD),
                ("PathBuffer", ctypes.c_ubyte * 1),
            ]

        target_abs = os.path.abspath(str(target))
        # NTFS 目录联接的 substitute name 必须是 NT 对象路径 \??\C:\...，而非 Win32 的 \\?\C:\...
        sub_name = ("\\??\\" + target_abs).encode("utf-16-le") + b"\x00\x00"
        print_name = target_abs.encode("utf-16-le") + b"\x00\x00"
        payload = sub_name + print_name
        data_len = 12 + len(payload)  # 8 字节偏移/长度 + 4 字节 Flags + PathBuffer

        raw = ctypes.create_string_buffer(8 + data_len)
        buf = ctypes.cast(raw, ctypes.POINTER(REPARSE_DATA_BUFFER)).contents
        buf.ReparseTag = IO_REPARSE_TAG_MOUNT_POINT
        buf.ReparseDataLength = data_len
        buf.Reserved = 0
        buf.SubstituteNameOffset = 0
        buf.SubstituteNameLength = len(sub_name)
        buf.PrintNameOffset = len(sub_name)
        buf.PrintNameLength = len(print_name)
        ctypes.memmove(ctypes.addressof(buf.PathBuffer), payload, len(payload))

        handle = kernel32.CreateFileW(
            str(alias),
            GENERIC_WRITE,
            FILE_SHARE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS,
            None,
        )
        if not handle or handle == ctypes.c_void_p(-1).value or handle == -1:
            return False
        try:
            returned = wt.DWORD()
            # nInBufferSize 必须包含 8 字节头部：8 + ReparseDataLength
            ok = kernel32.DeviceIoControl(
                handle,
                FSCTL_SET_REPARSE_POINT,
                ctypes.byref(buf),
                8 + data_len,
                None,
                0,
                ctypes.byref(returned),
                None,
            )
            return bool(ok)
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return False


def _sync_hardlinks(dst: Path, src: Path) -> None:
    """同卷硬链接镜像：零额外磁盘空间、无需管理员权限，读写与原始文件互通。"""
    try:
        dst.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    try:
        items = list(src.iterdir())
    except OSError:
        return
    for item in items:
        out = dst / item.name
        try:
            if item.is_dir():
                _sync_hardlinks(out, item)
            elif item.is_file():
                if out.exists():
                    if out.stat().st_ino == item.stat().st_ino:
                        continue
                    out.unlink()
                os.link(item, out)
        except OSError:
            continue


def _hardlink_alias(target: Path, tag: str, digest: str) -> Optional[Path]:
    """在与目标同卷的 ASCII 目录下建立硬链接镜像。"""
    anchor = Path(target.anchor)
    candidates = []
    for parent in target.parents:
        if parent != anchor and is_ascii(str(parent)):
            candidates.append(parent / ".retrosyn-alias")
            break
    candidates.extend([anchor / ".retrosyn-alias", anchor / "retrosyn-alias"])
    for root in candidates:
        try:
            if not is_ascii(str(root)):
                continue
            root.mkdir(parents=True, exist_ok=True)
            probe = root / ".write-probe"
            probe.write_text("1", encoding="ascii")
            probe.unlink()
            alias = root / f"{tag}-{digest}"
            _sync_hardlinks(alias, target)
            if alias.is_dir():
                return alias
        except OSError:
            continue
    return None


def _create_alias(alias: Path, target: Path) -> Optional[str]:
    """返回别名类型：junction / symlink / None。"""
    try:
        if alias.exists() or alias.is_symlink():
            try:
                if alias.resolve() == target.resolve():
                    return "junction" if os.name == "nt" else "symlink"
            except OSError:
                pass
            alias = alias.with_name(alias.name + "-" + hashlib.md5(os.urandom(8)).hexdigest()[:6])
            if alias.exists() or alias.is_symlink():
                return None
        alias.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            alias.mkdir(parents=True, exist_ok=False)
            if _windows_junction(alias, target):
                return "junction"
            try:
                alias.rmdir()
            except OSError:
                pass
            return None
        alias.symlink_to(target, target_is_directory=True)
        return "symlink"
    except Exception:  # noqa: BLE001
        return None


def native_dir(path: Path | str, tag: str = "p") -> Path:
    """返回可供第三方库与子进程安全使用的 ASCII 路径（不改变真实文件位置）。"""
    p = Path(path)
    raw = str(p)
    if is_ascii(raw):
        return p
    key = raw.rstrip("\\/").lower()
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None and hit[0].is_dir():
            if hit[1] == "hardlink" and now - hit[2] > 60.0:
                _sync_hardlinks(hit[0], p)
                _CACHE[key] = (hit[0], hit[1], now)
            return hit[0]
        short = _windows_short_path(p)
        if short is not None:
            _CACHE[key] = (short, "short", now)
            return short
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
        safe_tag = "".join(c if c.isalnum() or c in "-_" else "_" for c in tag)[:24] or "p"
        alias = _alias_root() / f"{safe_tag}-{digest}"
        kind = _create_alias(alias, p)
        if kind:
            _CACHE[key] = (alias, kind, now)
            return alias
        mirror = _hardlink_alias(p, safe_tag, digest)
        if mirror is not None:
            _CACHE[key] = (mirror, "hardlink", now)
            return mirror
    # 全部方案失败时至少保证 UTF-8 模式，回退原路径
    return p


def native_file(path: Path | str) -> Path:
    """文件/目录的 ASCII 安全路径：只对父目录建别名，再拼接原名。"""
    p = Path(path)
    if is_ascii(str(p)):
        return p
    return native_dir(p.parent, "parent") / p.name


def alias_kind(path: Path | str) -> str:
    """返回路径的中文兼容策略：none / short / junction / symlink / hardlink / fallback。"""
    raw = str(path)
    if is_ascii(raw):
        return "none"
    with _LOCK:
        hit = _CACHE.get(raw.rstrip("\\/").lower())
        if hit is not None:
            return hit[1]
    try:
        native_dir(path)
        hit = _CACHE.get(raw.rstrip("\\/").lower())
        return hit[1] if hit else "fallback"
    except OSError:
        return "fallback"


def is_aliased(path: Path | str) -> bool:
    """判断给定路径是否通过 ASCII 别名访问。"""
    return alias_kind(path) not in ("none", "fallback")


def child_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """构造模型 worker / CLI 子进程环境：UTF-8 + ASCII 安全路径。"""
    env = os.environ.copy()
    if extra:
        env.update(extra)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    for key in ("RETROSIN_MODELS_DIR",):
        val = env.get(key, "").strip()
        if val:
            env[key] = str(native_dir(val, key.lower().replace("retrosin_", "")))

    py_path = env.get("PYTHONPATH", "").strip()
    if py_path:
        parts = [str(native_dir(part, "py")) if part.strip() else part for part in py_path.split(os.pathsep)]
        env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def native_cli_path(path: Path | str) -> str:
    """命令行参数中传递的文件/目录路径：使用 ASCII 安全路径，统一正斜杠。"""
    return native_file(path).as_posix()
