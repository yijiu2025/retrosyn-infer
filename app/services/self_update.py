"""Web 一键更新：下载 release 包 → 校验 → 备份 → 覆盖 → 重启（可终止 / 可回退 / 零残留）。

安全边界：
- 下载地址来自固定 GitHub endpoint.json 的 release 段，仅允许 https 或本机回环；
- 可选 sha256 强校验；zip 必须包含 app/main.py，且拒绝路径穿越与覆盖 data/models/runtime/.env；
- 更新前完整备份受管文件，任意步骤失败或用户终止即回滚并清理临时文件，不留半安装状态；
- 成功更新后保留最近一份备份供「回退到上一版本」，其余备份与下载包自动清理。

自动更新：默认只在后台检查并提示，不自动安装；仅当用户在管理后台「关于」页主动开启
「自动下载更新」（runtime_config.auto_update）时，后台定时检查发现新版本后才会自动执行
begin_update()（仍走同一套下载/校验/备份/回滚/重启流程，且每个版本只自动尝试一次）。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional

from app import config
from app.services import diagnostics, endpoint_discovery, event_log, runtime_config

MANAGED_DIRS = ("app", "core", "guide", "scripts")
MANAGED_FILES = ("start.bat", "start.sh", "requirements.txt", "README.md", "README.en.md")
PROTECTED_PREFIXES = ("data/", "models/", "runtime/", ".env", ".git/", "portable.json")
MAX_DOWNLOAD = 8 * 1024 * 1024 * 1024  # 8GB（含便携 Python 的完整包）
MAX_ZIP_UNCOMPRESSED = 2 * 1024 * 1024 * 1024  # 解压总量上限 2GB，防 zip 炸弹
MAX_ZIP_FILE = 512 * 1024 * 1024  # 单文件上限 512MB

_lock = threading.RLock()
_cancel = threading.Event()
_state: Dict[str, Any] = {
    "status": "idle", "progress": 0, "message": "", "version": "", "updated_at": 0,
    "launcher_managed": False,
    "can_cancel": False, "has_backup": False, "backup_tag": "", "residual_files": [],
}
_cleaned_once = False


class UpdateCancelled(Exception):
    """用户主动终止更新。"""


def _check_cancel() -> None:
    if _cancel.is_set():
        raise UpdateCancelled("用户已终止更新")


def update_dir() -> Path:
    d = config.data_dir() / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def state_file() -> Path:
    return update_dir() / "state.json"


def _load_state() -> Dict[str, Any]:
    global _state
    try:
        data = json.loads(state_file().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _state = {**_state, **data}
    except Exception:  # noqa: BLE001
        pass
    return dict(_state)


def _save_state(status: str, progress: int = 0, message: str = "", version: str = "",
                **extra: Any) -> Dict[str, Any]:
    global _state
    _state = {
        "status": status,
        "progress": progress,
        "message": diagnostics.redact(message)[:500],
        "version": version,
        "updated_at": int(time.time()),
        "launcher_managed": os.environ.get("RETROSIN_LAUNCHER") == "1",
        "can_cancel": status in ("downloading", "applying"),
        "has_backup": bool(_latest_backup()),
        "backup_tag": (_latest_backup().name.replace("backup_", "") if _latest_backup() else ""),
        "residual_files": _residual_files(),
        **extra,
    }
    try:
        state_file().write_text(json.dumps(_state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return dict(_state)


def _backups() -> list[Path]:
    return sorted((p for p in update_dir().glob("backup_*") if p.is_dir()),
                  key=lambda p: p.stat().st_mtime, reverse=True)


def _latest_backup() -> Optional[Path]:
    bs = _backups()
    return bs[0] if bs else None


def _residual_files() -> list[str]:
    d = update_dir()
    return sorted(p.name for p in d.iterdir()
                  if p.is_file() and p.name != "state.json" and p.suffix in (".zip", ".part", ".tmp"))


def cleanup_update_residuals(keep_backups: int = 1) -> Dict[str, Any]:
    """清理下载包/残留文件，仅保留最近一份备份用于回退。"""
    removed: list[str] = []
    d = update_dir()
    for p in sorted(d.iterdir()):
        if p.is_file() and p.name != "state.json" and p.suffix in (".zip", ".part", ".tmp"):
            try:
                p.unlink()
                removed.append(p.name)
            except OSError:
                pass
    for old in _backups()[keep_backups:]:
        try:
            shutil.rmtree(old)
            removed.append(old.name)
        except OSError:
            pass
    return {"ok": True, "removed": removed, "has_backup": bool(_latest_backup())}


def release_info(force: bool = False) -> Dict[str, Any]:
    res = endpoint_discovery.fetch(force=force)
    rel = res.get("release") or {}
    return {
        "version": str(rel.get("version") or "").strip(),
        "download_url": str(rel.get("download_url") or rel.get("url") or "").strip(),
        "sha256": str(rel.get("sha256") or "").strip().lower(),
        "size": rel.get("size") or "",
        "notes": str(rel.get("notes") or "").strip(),
        "force": bool(rel.get("force")),
        "channel": str(rel.get("channel") or "stable"),
        "source": res.get("source") or "",
    }


def _validate_url(url: str) -> None:
    p = urllib.parse.urlparse(url)
    if p.scheme == "https" and p.netloc:
        return
    if p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost", "::1"):
        return
    raise ValueError("更新包地址必须为 https 或本机回环地址")


#: GitHub 下载地址的国内加速镜像（按序回退）：直接拼接原始 URL 转发
#: 仅保留实测可用的镜像；ghfast.top 实测不可达，已移除。
GH_MIRRORS = (
    "https://ghproxy.net/",
    "https://gh-proxy.com/",
)
#: GitHub 资源域名 → 对应 jsDelivr 无法转发 release 资产，仅镜像前缀可用
_GITHUB_HOSTS = ("github.com", "objects.githubusercontent.com", "githubusercontent.com")


def candidate_urls(url: str) -> list[str]:
    """为更新包地址生成候选下载列表：原始地址优先，GitHub 资源追加国内加速镜像。

    非 GitHub 地址（如自有服务器）只返回原始地址；镜像仅在原始地址失败时依次尝试。
    """
    raw = str(url or "").strip()
    out = [raw] if raw else []
    p = urllib.parse.urlparse(raw)
    host = (p.hostname or "").lower()
    if raw and any(host == h or host.endswith("." + h) for h in _GITHUB_HOSTS):
        for prefix in GH_MIRRORS:
            cand = prefix.rstrip("/") + "/" + raw
            if cand not in out:
                out.append(cand)
    return out


# ---------------------------------------------------------------------------
# 定时检查更新（默认只发现并提示；开启 auto_update 后才自动下载替换）
# ---------------------------------------------------------------------------
CHECK_INTERVAL_S = 6 * 3600  # 每 6 小时检查一次
_check_started = False
_auto_attempted: Dict[str, float] = {}  # 每个版本只自动尝试一次（失败不循环重试，避免反复重启）
_check_state: Dict[str, Any] = {
    "checked_at": 0.0,
    "latest": "",
    "update_available": False,
    "force": False,
    "notes": "",
    "download_url": "",
    "size": "",
    "published_at": "",
    "offline": False,
    "source": "",
}
_check_lock = threading.Lock()


def _ver_tuple(v: str) -> tuple[int, int, int]:
    parts: list[int] = []
    for piece in str(v or "").strip().lstrip("vV").split("."):
        num = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(num or 0))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def check_info(force: bool = False) -> Dict[str, Any]:
    """检查是否有新版本（不安装）。结果同时用于后台定时检查与 /update/check 接口。"""
    res = endpoint_discovery.fetch(force=force) if force else endpoint_discovery.snapshot()
    rel = res.get("release") or {}
    latest = str(rel.get("version") or "").strip()
    current = str(config.VERSION)
    available = bool(latest) and _ver_tuple(latest) > _ver_tuple(current)
    min_ver = str(rel.get("min_version") or "").strip()
    force_update = bool(rel.get("force")) or (bool(min_ver) and _ver_tuple(current) < _ver_tuple(min_ver))
    info = {
        "ok": True,
        "current": current,
        "latest": latest or current,
        "update_available": available,
        "force": bool(available and force_update),
        "published_at": str(rel.get("published_at") or ""),
        "notes": str(rel.get("notes") or ""),
        "download_url": str(rel.get("download_url") or rel.get("url") or ""),
        "sha256": str(rel.get("sha256") or "").lower(),
        "size": rel.get("size") or "",
        "can_auto_update": bool(rel.get("download_url") or rel.get("url")),
        "channel": str(rel.get("channel") or "stable"),
        "source": res.get("source") or "",
        "offline": not res.get("ok"),
        "mirrors": candidate_urls(str(rel.get("download_url") or rel.get("url") or "")),
    }
    with _check_lock:
        _check_state.update({
            "checked_at": time.time(),
            "latest": info["latest"],
            "update_available": available,
            "force": info["force"],
            "notes": info["notes"],
            "download_url": info["download_url"],
            "size": info["size"],
            "published_at": info["published_at"],
            "offline": info["offline"],
            "source": info["source"],
        })
    return info


def check_state() -> Dict[str, Any]:
    """最近一次后台定时检查的结果（前端轮询用，不触发网络请求）。"""
    with _check_lock:
        return dict(_check_state)


def start_checker() -> None:
    """后台线程定时检查更新；发现新版本时写一条事件日志，供前端轮询后弹出更新提示。

    若设置里开启「自动下载更新」（默认为关），发现新版本且可自动更新时自动开始下载并替换文件；
    每个版本只自动尝试一次，失败不循环重试；下载后仍可手动终止或回退。
    """
    global _check_started
    with _check_lock:
        if _check_started:
            return
        _check_started = True

    def _run() -> None:
        # 启动后先等 gateway 初始化完成，再错开首轮检查
        time.sleep(8.0)
        while True:
            try:
                prev = check_state()
                info = check_info(force=True)
                if info.get("update_available") and (not prev.get("update_available") or prev.get("latest") != info.get("latest")):
                    event_log.log_event("info", "update", f"发现新版本 v{info['latest']}（当前 v{info['current']}），可在后台确认后更新")
                    _maybe_auto_update(info)
            except Exception as exc:  # noqa: BLE001
                _log_warning(f"定时检查更新异常: {exc}")
            time.sleep(CHECK_INTERVAL_S)

    threading.Thread(target=_run, name="self-update-checker", daemon=True).start()


def _maybe_auto_update(info: Dict[str, Any]) -> bool:
    """「自动下载更新」开启时后台自动执行更新（发现新版即开始，不等待用户在后台确认）。"""
    if not info or not info.get("update_available"):
        return False
    try:
        if not bool(runtime_config.get("auto_update")):
            return False
    except Exception:  # noqa: BLE001
        return False
    if not info.get("can_auto_update") or not info.get("download_url"):
        return False
    latest = str(info.get("latest") or "")
    if latest in _auto_attempted:
        return False
    _auto_attempted[latest] = time.time()
    try:
        out = begin_update(force=False)
    except Exception as exc:  # noqa: BLE001
        event_log.log_event("warn", "update", f"自动更新启动失败：{type(exc).__name__}: {exc}")
        return False
    if out.get("ok"):
        event_log.log_event("info", "update", f"已开启「自动下载更新」，正在自动更新到 v{latest}")
        return True
    reason = out.get("reason") or ""
    if not out.get("busy"):
        event_log.log_event("warn", "update", f"自动更新未启动：{reason}")
    return False


def _log_warning(msg: str) -> None:
    try:
        import logging
        logging.getLogger(__name__).warning(msg)
    except Exception:  # noqa: BLE001
        pass


def _backup(tag: str) -> Path:
    dst = update_dir() / ("backup_" + tag)
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    for name in MANAGED_DIRS:
        src = config.ROOT / name
        if src.is_dir():
            shutil.copytree(
                src, dst / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".env", ".env.*")
            )
    for name in MANAGED_FILES:
        src = config.ROOT / name
        if src.is_file():
            shutil.copy2(src, dst / name)
    return dst


def _restore(backup: Path) -> None:
    for name in MANAGED_DIRS:
        target = config.ROOT / name
        if target.exists():
            shutil.rmtree(target)
        src = backup / name
        if src.is_dir():
            shutil.copytree(src, target)
    for name in MANAGED_FILES:
        src = backup / name
        if src.is_file():
            shutil.copy2(src, config.ROOT / name)


def _validate_zip_entry(info: zipfile.ZipInfo) -> None:
    """校验单个 zip 条目：路径穿越、符号链接、解压体积上限。"""
    name = info.filename.replace("\\", "/")
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        raise ValueError("更新包包含符号链接")
    # Windows 盘符路径（如 C:/...）在 Path 中被视为绝对路径，会绕过 config.ROOT 逃逸
    if name.startswith("/") or (len(name) >= 2 and name[1] == ":") or Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError("更新包包含非法路径")
    if info.file_size > MAX_ZIP_FILE:
        raise ValueError("更新包单文件过大")


def _apply_zip(zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if "app/main.py" not in [i.filename.replace("\\", "/") for i in infos]:
            raise ValueError("更新包结构不合法（缺少 app/main.py）")
        # 先全量校验所有条目（路径 / 符号链接 / 体积）再落盘：
        # 避免尾部非法条目导致前面文件已被覆盖、留下半安装状态或解压炸弹
        total_uncompressed = 0
        for info in infos:
            _check_cancel()
            _validate_zip_entry(info)
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_ZIP_UNCOMPRESSED:
                raise ValueError("更新包解压总量超过上限")
        for info in infos:
            _check_cancel()
            name = info.filename.replace("\\", "/")
            first = Path(name).parts[0] if Path(name).parts else ""
            if name.startswith(".env") or first in ("data", "models", "runtime", ".git", "portable.json"):
                continue
            target = config.ROOT / name
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with zf.open(info) as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_ZIP_FILE:
                        raise ValueError("更新包单文件解压超过上限")
                    dst.write(chunk)


def _download_one(url: str, tmp: Path, expected_sha256: str) -> None:
    """从单个候选地址下载到临时文件；失败抛异常由调用方换下一个源。"""
    req = urllib.request.Request(url, headers={"User-Agent": "RetroSyn-Updater/" + config.VERSION})
    digest = hashlib.sha256()
    total = 0
    with urllib.request.urlopen(req, timeout=60.0) as resp, open(tmp, "wb") as out:
        length = int(resp.headers.get("Content-Length") or 0)
        if length > MAX_DOWNLOAD:
            raise ValueError("更新包超过 8GB 上限")
        while True:
            _check_cancel()
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_DOWNLOAD:
                raise ValueError("更新包超过 8GB 上限")
            digest.update(chunk)
            out.write(chunk)
            pct = min(55, int(total / length * 55)) if length else 25
            _save_state("downloading", pct, f"正在下载更新包（{total // 1024 // 1024} MB）")
    _check_cancel()
    actual = digest.hexdigest()
    if expected_sha256 and actual != expected_sha256:
        raise ValueError("更新包 SHA-256 校验失败，已中止")


def _download(url: str, target: Path, expected_sha256: str) -> None:
    """按候选源依次尝试下载更新包；GitHub 地址自动追加国内加速镜像回退。

    只有全部源都失败才抛异常；单个源失败（超时/403/校验失败）自动换下一个。
    """
    tmp = target.with_suffix(".zip.part")
    cands = candidate_urls(url)
    last_err: Optional[Exception] = None
    tried: list[str] = []
    try:
        for i, cand in enumerate(cands):
            try:
                _validate_url(cand)
                if len(cands) > 1:
                    _save_state("downloading", 1, f"正在下载更新包（第 {i + 1}/{len(cands)} 个源）")
                _download_one(cand, tmp, expected_sha256)
                if len(cands) > 1:
                    event_log.log_event("info", "update", f"更新包已从第 {i + 1} 个源下载成功")
                os.replace(tmp, target)
                _save_state("downloading", 60, "校验通过，准备备份当前版本")
                return
            except UpdateCancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                tried.append((urllib.parse.urlparse(cand).hostname or "?"))
                last_err = exc
                try:
                    if tmp.exists():
                        tmp.unlink()
                except OSError:
                    pass
                continue
        if len(cands) > 1:
            raise RuntimeError(f"全部 {len(cands)} 个下载源均失败（{', '.join(tried)}）：{type(last_err).__name__}: {last_err}")
        raise last_err if last_err is not None else RuntimeError("没有可用的下载地址")
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _run(url: str, version: str, sha256: str) -> None:
    backup: Optional[Path] = None
    zip_path = update_dir() / ("release_" + (version or "latest").replace("/", "_") + ".zip")
    try:
        _validate_url(url)
        _download(url, zip_path, sha256)
        with _lock:
            backup = _backup(str(int(time.time())))
        _save_state("applying", 80, "已备份当前版本，正在替换文件", version)
        with _lock:
            _apply_zip(zip_path)
        _save_state("applied", 100, "更新完成，正在重启服务", version)
        try:
            diagnostics.report("feedback", "节点自动更新成功", extras={"from": config.VERSION, "to": version})
        except Exception:  # noqa: BLE001
            pass
        cleanup_update_residuals(keep_backups=1)
        if os.environ.get("RETROSIN_LAUNCHER") == "1":
            threading.Timer(0.5, lambda: os._exit(42)).start()
    except UpdateCancelled:
        with _lock:
            if backup is not None and backup.is_dir():
                _restore(backup)
        cleanup_update_residuals(keep_backups=1)
        _save_state("cancelled", 0, "已终止更新，已恢复原版本并清理临时文件", version)
    except Exception as exc:  # noqa: BLE001
        with _lock:
            if backup is not None and backup.is_dir():
                try:
                    _restore(backup)
                    msg = f"更新失败并已回滚：{type(exc).__name__}: {exc}"
                except Exception as rb_exc:  # noqa: BLE001
                    msg = f"更新失败且回滚异常：{type(exc).__name__}: {exc} / {rb_exc}"
            else:
                msg = f"更新失败：{type(exc).__name__}: {exc}"
        cleanup_update_residuals(keep_backups=1)
        _save_state("failed", 0, msg, version)
        diagnostics.report("error", msg, extras={"target_version": version})


def begin_update(force: bool = False) -> Dict[str, Any]:
    cur = _load_state()
    if cur.get("status") in ("downloading", "applying"):
        return {"ok": False, "busy": True, "state": cur}
    rel = release_info(force=force)
    if not rel["download_url"]:
        return {"ok": False, "reason": "当前版本未配置更新包地址（download_url）", "release": rel}
    _validate_url(rel["download_url"])
    cleanup_update_residuals(keep_backups=1)
    _cancel.clear()
    _save_state("downloading", 1, "已开始下载更新", rel["version"])
    threading.Thread(target=_run, args=(rel["download_url"], rel["version"], rel["sha256"]),
                     daemon=True, name="self-update").start()
    return {"ok": True, "state": _load_state(), "release": rel}


def cancel_update() -> Dict[str, Any]:
    """终止进行中的更新：中断下载/替换、恢复备份、删除下载包。"""
    cur = _load_state()
    if cur.get("status") not in ("downloading", "applying"):
        return {"ok": False, "reason": "当前没有进行中的更新", "state": cur}
    _cancel.set()
    with _lock:
        backup = _latest_backup()
        if cur.get("status") == "applying" and backup is not None:
            try:
                _restore(backup)
            except Exception as exc:  # noqa: BLE001
                cleanup_update_residuals(keep_backups=1)
                return {"ok": False, "reason": f"恢复备份失败：{exc}", "state": cur}
        cleaned = cleanup_update_residuals(keep_backups=1)
    _save_state("cancelled", 0, "已终止更新，已恢复原版本并清理临时文件", cur.get("version", ""))
    return {"ok": True, "state": _load_state(), "removed": cleaned["removed"]}


def rollback_update() -> Dict[str, Any]:
    """回退到更新前保留的备份版本，并清理备份与下载残留。"""
    with _lock:
        backup = _latest_backup()
        if backup is None:
            return {"ok": False, "reason": "没有可回退的备份"}
        try:
            _restore(backup)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": f"回退失败：{exc}"}
        cleanup_update_residuals(keep_backups=0)
    _save_state("rolled_back", 0, "已回退到更新前版本，重启后生效")
    if os.environ.get("RETROSIN_LAUNCHER") == "1":
        threading.Timer(0.5, lambda: os._exit(42)).start()
    return {"ok": True, "state": _load_state()}


def status() -> Dict[str, Any]:
    global _cleaned_once
    if not _cleaned_once:
        _cleaned_once = True
        cleanup_update_residuals(keep_backups=1)
    st = _load_state()
    st["launcher_managed"] = bool(st.get("launcher_managed")) or os.environ.get("RETROSIN_LAUNCHER") == "1"
    st["current"] = config.VERSION
    st["can_auto_update"] = bool(release_info()["download_url"])
    st["can_cancel"] = st.get("status") in ("downloading", "applying")
    st["has_backup"] = bool(_latest_backup())
    st["backup_tag"] = (_latest_backup().name.replace("backup_", "") if _latest_backup() else "")
    st["residual_files"] = _residual_files()
    return st
