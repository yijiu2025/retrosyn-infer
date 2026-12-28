"""模型权重导入安装服务（Web 管理后台 · 模型管理）。

作用：把浏览器 / 磁盘上已有的模型权重 zip（与 `scripts/download_model.py` 下载的
官方压缩包一致，如 `retrochimera_uspto50k.zip`）导入到 `模型权重目录/<dirname>`，
无需再打开命令行执行 `--from-zip`。

设计要点：
- 复用 `scripts/download_model.py` 的 `MODELS`、`is_installed`、`configured_models_dir`
  （与命令行工具、catalog 的目录名保持同一份真相）；
- 支持指定 key，或按文件名 / 压缩包结构自动识别模型（`models.json` → 逆向；
  `*.ckpt/*.pt/*.pth` → 正向）；
- 解压到临时目录 `<dirname>.importing`，完成后校验权重文件，再原子替换正式目录；
  失败或取消时清理临时目录，若覆盖旧目录则恢复旧版本；
- 全程后台线程执行，状态写入进程内字典供 `/admin/api/models/import/status` 轮询；
- 不校验 zip 的官方 MD5（用户可能用自建镜像或重新打包），只校验结构合法性
  与解压后的权重文件是否齐全；
- 导入完成后清除 `catalog` 的安装/大小缓存，管理后台模型卡片立即可加载。
"""
from __future__ import annotations

import importlib.util
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from app import config

# --------------------------------------------------------------------------- 复用 download_model
_DM: Any = None
_DM_LOCK = threading.Lock()


def _download_module() -> Any:
    """按路径加载 scripts/download_model.py（纯标准库脚本，不依赖包路径）。"""
    global _DM
    if _DM is not None:
        return _DM
    with _DM_LOCK:
        if _DM is not None:
            return _DM
        script = config.ROOT / "scripts" / "download_model.py"
        if not script.is_file():
            raise RuntimeError(f"缺少模型下载脚本：{script}")
        spec = importlib.util.spec_from_file_location("_retrosin_download_model", str(script))
        if spec is None or spec.loader is None:
            raise RuntimeError("无法加载 scripts/download_model.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _DM = mod
        return mod


def models_meta() -> Dict[str, Dict[str, Any]]:
    """返回 {key: {label, dirname, kind, zip_mb}}，供接口/前端展示。"""
    dm = _download_module()
    out: Dict[str, Dict[str, Any]] = {}
    for key, meta in dm.MODELS.items():
        out[key] = {
            "key": key,
            "label": str(meta.get("label") or key),
            "dirname": str(meta.get("dirname") or ""),
            "kind": str(meta.get("kind") or "reverse"),
            "zip_bytes": int(meta.get("zip_bytes") or 0),
        }
    return out


def default_models_dir() -> Path:
    try:
        return _download_module().configured_models_dir()
    except Exception:  # noqa: BLE001
        return config.models_dir()


# --------------------------------------------------------------------------- 状态机
_STATE: Dict[str, Any] = {
    "running": False,
    "key": "",
    "label": "",
    "dirname": "",
    "source": "",
    "target": "",
    "phase": "",            # preparing | hashing? | extracting | verifying | replacing | done | error | cancelled
    "percent": 0.0,
    "detail": "",
    "error": "",
    "result": "",           # "" | ok | failed | cancelled
    "force": False,
    "files_done": 0,
    "files_total": 0,
    "bytes_done": 0,
    "bytes_total": 0,
    "zip_bytes": 0,
    "started_at": 0.0,
    "done_at": 0.0,
    "logs": [],
}
_STATE_LOCK = threading.Lock()
_CANCEL = threading.Event()
_THREAD: Optional[threading.Thread] = None


def _log(msg: str) -> None:
    line = time.strftime("%H:%M:%S") + "  " + msg
    with _STATE_LOCK:
        _STATE["logs"].append(line)
        if len(_STATE["logs"]) > 60:
            del _STATE["logs"][:-40]


def _set(**kwargs: Any) -> None:
    with _STATE_LOCK:
        _STATE.update(kwargs)


def status() -> Dict[str, Any]:
    """线程安全的当前导入任务状态快照（含 logs 副本）。"""
    with _STATE_LOCK:
        data = dict(_STATE)
        data["logs"] = list(_STATE["logs"])[-20:]
    data["models_dir"] = str(default_models_dir())
    return data


class ImportCancelled(Exception):
    pass


class ImportError_(Exception):
    """带业务码的导入前校验错误（由路由层转成 AppError）。"""

    def __init__(self, message: str, code: str = "IMPORT_INVALID", status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def busy() -> bool:
    with _STATE_LOCK:
        return bool(_STATE["running"])


# --------------------------------------------------------------------------- 识别与校验
def _norm(text: str) -> str:
    return "".join(ch for ch in str(text).strip().lower() if ch.isalnum())


def detect_key(zip_path: Path, zip_names: Optional[List[str]] = None) -> str:
    """按文件名 / 顶层目录 / 压缩包内文件结构推断模型 key；无法唯一确定时返回空串。"""
    dm = _download_module()
    models = dm.MODELS
    stem = _norm(zip_path.stem)
    # 1) 文件名本身：retrochimera_uspto50k.zip / uspto50k.zip / uspto50k (1).zip
    for key, meta in models.items():
        if stem.startswith(_norm(key)) or stem.startswith(_norm(str(meta.get("dirname")))) or \
                _norm(key) in stem or _norm(str(meta.get("dirname"))) in stem:
            return key
    if zip_names is None:
        try:
            with zipfile.ZipFile(zip_path) as zf:
                zip_names = zf.namelist()
        except Exception:  # noqa: BLE001
            return ""
    # 2) 单层顶层目录名与 dirname 对应
    tops = {n.replace("\\", "/").split("/", 1)[0] for n in zip_names if n.strip("/\\")}
    if len(tops) == 1:
        top = _norm(next(iter(tops)))
        for key, meta in models.items():
            if top == _norm(str(meta.get("dirname"))) or top == _norm(key):
                return key
    files = [n.replace("\\", "/") for n in zip_names if not n.endswith("/")]
    lowers = [f.rsplit("/", 1)[-1].lower() for f in files]
    has_models_json = any(x == "models.json" for x in lowers)
    has_forward_weight = any(x.endswith((".ckpt", ".pt", ".pth")) for x in lowers)
    if has_models_json and has_forward_weight:
        return ""  # 结构不明确，交由用户指定
    if has_models_json:
        # 逆向模型包：内容里没有 key 信息，无法区分三个逆向模型
        return ""
    if has_forward_weight:
        fwd = [k for k, m in models.items() if str(m.get("kind")) == "forward"]
        if len(fwd) == 1:
            return fwd[0]
    return ""


def _scan_zip(zip_path: Path) -> Dict[str, Any]:
    """校验压缩包并计算解压清单（剥掉单层顶层目录，与 download_model.extract_zip 规则一致）。"""
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise ImportError_("文件不是有效的 zip 压缩包（可能下载不完整或已损坏）", "BAD_ZIP", 400) from exc
    except OSError as exc:
        raise ImportError_(f"无法读取压缩包：{exc}", "ZIP_UNREADABLE", 400) from exc
    with zf:
        infos = zf.infolist()
        if not infos:
            raise ImportError_("压缩包是空的", "EMPTY_ZIP", 400)
        names = [i.filename for i in infos]
        bad = [n for n in names if n.startswith("/") or n.startswith("\\") or ".." in Path(n.replace("\\", "/")).parts]
        if bad:
            raise ImportError_("压缩包包含非法路径：" + bad[0], "BAD_ZIP_PATH", 400)
        tops = {n.replace("\\", "/").split("/", 1)[0] for n in names if n.strip("/\\")}
        single_dir = len(tops) == 1 and any("/" in n.replace("\\", "/") for n in names)
        prefix = (next(iter(tops)) + "/") if single_dir else ""
        entries: List[zipfile.ZipInfo] = []
        rel_names: List[str] = []
        bytes_total = 0
        for info in infos:
            name = info.filename.replace("\\", "/")
            if name.endswith("/"):
                continue
            if prefix and name.startswith(prefix):
                name = name[len(prefix):]
            if not name or name.startswith("/") or ".." in Path(name).parts:
                continue
            entries.append(info)
            rel_names.append(name)
            bytes_total += max(0, int(info.file_size or 0))
        if not entries:
            raise ImportError_("压缩包内没有可解压的文件", "EMPTY_ZIP", 400)
        return {"entries": entries, "names": rel_names, "all_names": names, "bytes_total": bytes_total}


def prepare(zip_path: str, key: str = "", force: bool = False) -> Dict[str, Any]:
    """导入前同步校验（不修改磁盘）；返回识别结果与计划，校验失败抛 ImportError_。"""
    dm = _download_module()
    src = Path(str(zip_path or "").strip().strip('"')).expanduser()
    if not str(zip_path or "").strip():
        raise ImportError_("请先选择或填写模型压缩包（.zip）路径", "NO_SOURCE", 400)
    if not src.exists():
        raise ImportError_(f"找不到压缩包：{src}", "SOURCE_NOT_FOUND", 400)
    if src.is_dir():
        raise ImportError_(f"请选择 .zip 压缩包文件（当前是目录）：{src}", "SOURCE_IS_DIR", 400)
    if not src.is_file():
        raise ImportError_(f"不是有效的文件：{src}", "SOURCE_NOT_FILE", 400)
    if src.suffix.lower() != ".zip":
        raise ImportError_("仅支持导入 .zip 格式的模型压缩包", "NOT_ZIP", 400)
    if src.stat().st_size <= 0:
        raise ImportError_("压缩包大小为 0，请重新下载", "EMPTY_ZIP", 400)
    scan = _scan_zip(src)
    key = str(key or "").strip().lower()
    if key == "auto" or not key:
        key = detect_key(src, scan["all_names"])
        if not key:
            hint = "、".join(f"{k}（{m['dirname']}）" for k, m in dm.MODELS.items())
            raise ImportError_(
                "无法从文件名或压缩包结构自动识别是哪个模型（逆向模型的三个压缩包都只含 models.json），"
                f"请手动选择模型型号：{hint}",
                "UNKNOWN_MODEL", 422)
    if key not in dm.MODELS:
        raise ImportError_(f"未知模型：{key}（可选：{'、'.join(dm.MODELS)}）", "UNKNOWN_MODEL", 400)
    meta = dm.MODELS[key]
    dirname = str(meta["dirname"])
    kind = str(meta["kind"])
    target = default_models_dir() / dirname
    # 结构校验：解压后必须能找到权重文件
    names_lower = [n.lower() for n in scan["names"]]
    if kind == "forward":
        if not any(n.endswith((".ckpt", ".pt", ".pth")) for n in names_lower):
            raise ImportError_(
                f"压缩包内容与 {key} 不匹配：正向模型需要 *.ckpt / *.pt / *.pth 权重文件（如 combined.ckpt）",
                "WRONG_CONTENT", 422)
    else:
        if "models.json" not in names_lower:
            raise ImportError_(
                f"压缩包内容与 {key} 不匹配：未在压缩包内找到 models.json，请确认是否选错了模型包",
                "WRONG_CONTENT", 422)
    installed = bool(dm.is_installed(target, kind))
    if installed and not force:
        raise ImportError_(
            f"{key} 已安装（{target}）；如需覆盖重装请勾选「覆盖已安装模型」后重试",
            "ALREADY_INSTALLED", 409)
    return {
        "key": key,
        "label": str(meta.get("label") or key),
        "dirname": dirname,
        "kind": kind,
        "source": str(src),
        "target": str(target),
        "zip_bytes": int(src.stat().st_size),
        "files_total": len(scan["names"]),
        "bytes_total": int(scan["bytes_total"]),
        "installed": installed,
        "force": bool(force),
    }


# --------------------------------------------------------------------------- 执行
def start(zip_path: str, key: str = "", force: bool = False) -> Dict[str, Any]:
    """同步完成校验后启动后台解压线程；返回任务状态初始快照。"""
    global _THREAD
    with _STATE_LOCK:
        if _STATE["running"]:
            raise ImportError_("已有模型导入任务在运行，请等待完成", "IMPORT_BUSY", 409)
    plan = prepare(zip_path, key, force)
    _CANCEL.clear()
    _set(running=True, key=plan["key"], label=plan["label"], dirname=plan["dirname"],
         source=plan["source"], target=plan["target"], phase="preparing", percent=1.0,
         detail="正在校验压缩包并准备解压", error="", result="", force=plan["force"],
         files_done=0, files_total=plan["files_total"], bytes_done=0,
         bytes_total=plan["bytes_total"], zip_bytes=plan["zip_bytes"],
         started_at=time.time(), done_at=0.0, logs=[])
    _log(f"开始导入模型 {plan['key']} ← {plan['source']}（{plan['zip_bytes'] / 1048576:.1f} MB，"
         f"{plan['files_total']} 个文件）")
    th = threading.Thread(target=_worker, args=(plan,), name="model-import", daemon=True)
    _THREAD = th
    th.start()
    return status()


def cancel() -> Dict[str, Any]:
    with _STATE_LOCK:
        running = bool(_STATE["running"])
    if running:
        _CANCEL.set()
        _log("收到取消请求，正在中止导入…")
    return status()


def _worker(plan: Dict[str, Any]) -> None:
    dm = _download_module()
    src = Path(plan["source"])
    target = Path(plan["target"])
    key = str(plan["key"])
    kind = str(plan["kind"])
    tmp = target.parent / (target.name + ".importing")
    old = target.parent / (target.name + ".old-import")
    t0 = time.time()
    moved_old = False

    def _cleanup_tmp() -> None:
        for p in (tmp,):
            if p.exists():
                try:
                    shutil.rmtree(p, ignore_errors=True)
                except OSError:
                    pass

    try:
        # 1) 预先清理残留临时目录（上次异常中断遗留）
        _cleanup_tmp()
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        _set(phase="extracting", percent=2.0, detail="正在解压模型权重")
        scan = _scan_zip(src)
        total = max(1, int(scan["bytes_total"]))
        names_len = len(scan["names"])
        done_bytes = 0
        done_files = 0
        last_report = 0.0
        with zipfile.ZipFile(src) as zf:
            for info, name in zip(scan["entries"], scan["names"]):
                if _CANCEL.is_set():
                    raise ImportCancelled()
                out = tmp / name
                out.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as fsrc, out.open("wb") as fdst:
                    while True:
                        if _CANCEL.is_set():
                            raise ImportCancelled()
                        buf = fsrc.read(4 * 1024 * 1024)
                        if not buf:
                            break
                        fdst.write(buf)
                        done_bytes += len(buf)
                        now = time.time()
                        if now - last_report >= 0.25:
                            last_report = now
                            pct = 2.0 + 86.0 * min(1.0, done_bytes / total)
                            _set(percent=round(pct, 1), files_done=done_files,
                                 bytes_done=done_bytes,
                                 detail=f"正在解压：{name.rsplit('/', 1)[-1]}"
                                        f"（{done_files + 1}/{names_len} 个文件）")
                done_files += 1
        # 2) 校验解压结果
        if _CANCEL.is_set():
            raise ImportCancelled()
        _set(phase="verifying", percent=90.0, files_done=done_files, bytes_done=total,
             detail="正在校验权重文件是否齐全")
        if not dm.is_installed(tmp, kind):
            need = "combined.ckpt / *.pt / *.pth" if kind == "forward" else "models.json"
            raise ImportError_(f"解压完成但未找到权重文件（需要 {need}），压缩包可能不完整或选错了模型",
                               "WRONG_CONTENT", 422)
        # 3) 原子替换正式目录（先移走旧目录，失败可恢复）
        _set(phase="replacing", percent=94.0, detail="正在替换模型目录")
        if target.exists():
            try:
                target.rename(old)
                moved_old = True
            except OSError as exc:
                raise ImportError_(
                    f"无法替换已有目录 {target}：{exc}（可能模型正在加载或文件被占用，请先卸载模型后重试）",
                    "TARGET_BUSY", 409) from exc
        try:
            tmp.rename(target)
        except OSError as exc:
            if moved_old and old.exists() and not target.exists():
                try:
                    old.rename(target)
                    moved_old = False
                except OSError:
                    pass
            raise ImportError_(f"无法写入模型目录 {target}：{exc}", "REPLACE_FAILED", 500) from exc
        # 4) 清理旧目录与缓存
        if moved_old and old.exists():
            shutil.rmtree(old, ignore_errors=True)
        try:
            from app.services import catalog

            catalog.invalidate_caches(key)
        except Exception:  # noqa: BLE001
            pass
        elapsed = time.time() - t0
        _log(f"{key} 导入完成：{target}（用时 {elapsed:.1f} 秒）")
        _set(running=False, phase="done", percent=100.0, result="ok", error="",
             done_at=time.time(), detail=f"导入完成，用时 {elapsed:.1f} 秒")
    except ImportCancelled:
        _cleanup_tmp()
        _log("已取消导入，临时文件已清理")
        _set(running=False, phase="cancelled", result="cancelled", error="",
             done_at=time.time(), detail="已取消导入，临时文件已清理")
    except Exception as exc:  # noqa: BLE001
        _cleanup_tmp()
        restored = False
        if moved_old and old.exists() and not target.exists():
            try:
                old.rename(target)
                restored = True
            except OSError:
                pass
        tail = "（已恢复原有模型目录）" if restored else ""
        msg = getattr(exc, "message", None) or str(exc) or type(exc).__name__
        _log("导入失败：" + str(msg)[:300] + tail)
        _set(running=False, phase="error", result="failed", error=(str(msg)[:400] + tail),
             done_at=time.time(), detail="导入失败：" + str(msg)[:200])


def cancel_sync(timeout: float = 10.0) -> Dict[str, Any]:
    """请求取消并短暂等待后台线程收尾（便于接口返回最终状态）。"""
    th = _THREAD
    cancel()
    if th is not None and th.is_alive():
        th.join(timeout=timeout)
    return status()
