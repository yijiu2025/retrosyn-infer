"""模型权重导入安装服务（Web 管理后台 · 模型管理）。

作用：把浏览器 / 磁盘上已有的模型权重 zip（与 `scripts/download_model.py` 下载的
官方压缩包一致，如 `retrochimera_uspto50k.zip`）导入到 `模型权重目录/<dirname>`，
无需再打开命令行执行 `--from-zip`。

设计要点：
- 复用 `scripts/download_model.py` 的 `MODELS`、`is_installed`、`configured_models_dir`
  （与命令行工具、catalog 的目录名保持同一份真相）；
- 支持指定 key，或按文件名 / 压缩包结构自动识别模型（`models.json` → 逆向；
  `*.ckpt/*.pt/*.pth` → 正向）；
- 解压前校验：zip 结构/路径穿越、解压炸弹上限（总解压体积、压缩比）、内容结构、
  目标是否已安装（覆盖需 force=True）、强制官方 MD5（与 `MODELS[key]["md5"]` 比对，
  不再提供“关闭严格校验”开关）、磁盘余量、
  `models.json` 合法性与类名/子模型目录、权重/词表/模板库/规则库文件是否齐全且唯一；
- 解压到临时目录 `<dirname>.importing`，完成后校验权重文件，再原子替换正式目录；
  失败或取消时清理临时目录，若覆盖旧目录则恢复旧版本；
- 全程后台线程执行，状态写入进程内字典供 `/admin/api/models/import/status` 轮询；
- 官方 MD5 严格校验固定开启（`strict_md5` 参数仅为兼容旧调用保留，传 False 也按 True 处理）；
  目标模型已安装时必须显式传 `force=True`（前端会二次确认），否则以 ALREADY_INSTALLED 拒绝；
- 导入完成后清除 `catalog` 的安装/缓存，管理后台模型卡片立即可加载。
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from app import config

# --------------------------------------------------------------------------- schemas（与 retrochimera.inference 同名类）
# 这里不 import retrochimera（依赖 torch/rdkit），用静态表校验 models.json 中的类名。
_REVERSE_MODEL_CLASSES = {
    "SmilesTransformerModel",
    "TemplateLocalizationModel",
    "TemplateClassificationModel",
    "RetroChimeraModel",
    "BasicTemplateClassificationModel",
    "RetroChimeraDeNovoModel",
    "RetroChimeraEditModel",
}
_FORWARD_MODEL_CLASSES = {
    "SmilesTransformerForwardModel",
    "ForwardChimeraDeNovoModel",
}
#: 解压炸弹上限：单文件 16GB、总解压 32GB、总压缩比 120x（正常模型 zips 约 1.2~1.9x）
_MAX_FILE_BYTES = 16 * 1024 * 1024 * 1024
_MAX_TOTAL_BYTES = 32 * 1024 * 1024 * 1024
_MAX_RATIO = 120.0
_DISK_MARGIN_BYTES = 512 * 1024 * 1024
_MODELS_JSON_MAX_BYTES = 8 * 1024 * 1024
_RULEBASE_MAX_PREVIEW = 2 * 1024 * 1024  # 规则库只读前 2MB 校验 JSON 行
_LOWER_LIMIT = 1024 * 1024  # 小于 1MB 的 zip 不计算压缩比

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
# 官方 MD5 缓存：key=(路径, 大小, mtime_ns) → md5，避免预检与启动导入重复哈希数 GB 文件
_MD5_CACHE: Dict[Any, str] = {}
_MD5_LOCK = threading.Lock()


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
    """带业务码的导入前校验错误（由路由层转成 AppError）。

    extra 可选携带结构化信息（如 ALREADY_INSTALLED 时带上 key/label/target/installed），
    供 `/admin/api/models/import/check` 在失败响应里返回给前端弹覆盖确认窗。
    """

    def __init__(self, message: str, code: str = "IMPORT_INVALID", status: int = 400,
                 extra: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.extra = dict(extra or {})


def busy() -> bool:
    with _STATE_LOCK:
        return bool(_STATE["running"])


# --------------------------------------------------------------------------- 识别与校验
def _norm(text: str) -> str:
    return "".join(ch for ch in str(text).strip().lower() if ch.isalnum())


def _official_md5(dm: Any, src: Path) -> str:
    """计算（并缓存）压缩包 MD5；同一文件（路径+大小+mtime 相同）预检与导入只算一次。"""
    try:
        st = src.stat()
        cache_key = (str(src.resolve()), int(st.st_size), int(st.st_mtime_ns))
    except OSError:
        return str(dm.md5_of(src) or "")
    with _MD5_LOCK:
        hit = _MD5_CACHE.get(cache_key)
    if hit:
        return hit
    actual = str(dm.md5_of(src) or "").lower()
    with _MD5_LOCK:
        _MD5_CACHE[cache_key] = actual
    return actual


def detect_key(zip_path: Path, zip_names: Optional[List[str]] = None) -> str:
    """按文件名 / 顶层目录 / 压缩包内文件结构推断模型 key；无法唯一确定时返回空串。"""
    dm = _download_module()
    models = dm.MODELS
    stem = _norm(zip_path.stem)
    # 1) 文件名本身：retrochimera_uspto50k.zip / uspto50k.zip / uspto50k (1).zip
    #    按 key/dirname 的归一化长度降序匹配，避免短 key（pistachio）抢先命中长 key
    #    （forward_pistachio / forwardchimera_denovo_pistachio）的子串。
    ordered = sorted(models.items(),
                     key=lambda kv: max(len(_norm(str(kv[0]))), len(_norm(str(kv[1].get("dirname") or "")))),
                     reverse=True)
    for key, meta in ordered:
        nk = _norm(key)
        nd = _norm(str(meta.get("dirname") or ""))
        if (nk and stem.startswith(nk)) or (nd and stem.startswith(nd)) or \
                (nk and nk in stem) or (nd and nd in stem):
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
    """校验压缩包并计算解压清单（剥掉单层顶层目录，与 download_model.extract_zip 规则一致）。

    同时做解压炸弹防护：单文件体积、总解压体积、总压缩比超阈值直接拒绝（ImportError_）。
    """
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
        here = {i.filename.replace("\\", "/"): i for i in infos}
        tops = {n.replace("\\", "/").split("/", 1)[0] for n in names if n.strip("/\\")}
        single_dir = len(tops) == 1 and any("/" in n.replace("\\", "/") for n in names)
        prefix = (next(iter(tops)) + "/") if single_dir else ""
        entries: List[zipfile.ZipInfo] = []
        rel_names: List[str] = []
        rel_to_info: Dict[str, zipfile.ZipInfo] = {}
        bytes_total = 0
        compress_total = 0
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
            rel_to_info[name] = info
            bytes_total += max(0, int(info.file_size or 0))
            compress_total += max(0, int(info.compress_size or 0))
        if not entries:
            raise ImportError_("压缩包内没有可解压的文件", "EMPTY_ZIP", 400)
        # 解压炸弹防护（GB 级官方包实测压缩比约 1.2~1.9x）
        big = [n for n, i in rel_to_info.items() if int(i.file_size or 0) > _MAX_FILE_BYTES]
        if big:
            raise ImportError_(f"压缩包内文件体积异常（超过 16GB）：{big[0]}，疑似损坏或解压炸弹", "ZIP_BOMB", 400)
        if bytes_total > _MAX_TOTAL_BYTES:
            raise ImportError_(
                f"压缩包解压后体积异常（{bytes_total / 1073741824:.1f} GB，超过上限 32 GB），拒绝解压",
                "ZIP_BOMB", 400)
        ratio = float(bytes_total) / max(1, compress_total)
        if bytes_total > _LOWER_LIMIT and ratio > _MAX_RATIO:
            raise ImportError_(
                f"压缩比异常（{ratio:.0f}x），疑似解压炸弹：压缩包只有 {zip_path.stat().st_size / 1048576:.1f} MB，"
                f"却声明解压出 {bytes_total / 1048576:.1f} MB", "ZIP_BOMB", 400)
        return {
            "entries": entries, "names": rel_names, "all_names": names,
            "rel_to_info": rel_to_info, "bytes_total": bytes_total,
            "compress_total": compress_total, "ratio": ratio,
        }


def _read_zip_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    """读取 zip 条目内容（最多 limit 字节，防止超大文件占用内存）。"""
    with zf.open(info) as fh:
        return fh.read(limit + 1)


def _parse_sums(text: str) -> List[float]:
    out: List[float] = []
    for tok in text.replace(",", " ").split():
        try:
            v = float(tok)
        except ValueError:
            return []
        if v != v or v in (float("inf"), float("-inf")):
            return []
        out.append(v)
    return out


def _validate_subdir(kind: str, cls_name: str, rel_names: List[str], subdir: str) -> List[str]:
    """校验子模型目录内的文件是否满足加载器要求（与 retrochimera.inference 一致）。"""
    prefix = (subdir.rstrip("/") + "/") if subdir else ""
    files = [n[len(prefix):] for n in rel_names if n.startswith(prefix) and "/" not in n[len(prefix):]]
    lows = [f.lower() for f in files]
    probs: List[str] = []

    def need_unique(exts: tuple, what: str) -> None:
        hits = [f for f in files if f.lower().endswith(exts)]
        if not hits:
            probs.append(f"子目录 {subdir or '(根目录)'} 缺少 {what}（{' / '.join(exts)}）")
        elif len(hits) > 1:
            probs.append(f"子目录 {subdir or '(根目录)'} 有多个 {what}（{'、'.join(hits[:4])}），加载器要求唯一一个")

    if cls_name in ("SmilesTransformerModel", "SmilesTransformerForwardModel",
                    "RetroChimeraDeNovoModel", "ForwardChimeraDeNovoModel"):
        need_unique((".ckpt", ".pt", ".pth"), "模型权重")
        need_unique((".txt",), "词表文件（vocab.txt）")
    elif cls_name in ("TemplateLocalizationModel", "TemplateClassificationModel",
                      "BasicTemplateClassificationModel", "RetroChimeraEditModel"):
        need_unique((".ckpt", ".pt", ".pth"), "模型权重")
        if "template_lib.json" not in lows:
            probs.append(f"子目录 {subdir or '(根目录)'} 缺少规则库 template_lib.json")
    return probs


def _validate_template_lib(raw: bytes, where: str) -> List[str]:
    """抽样校验 template_lib.json（JSON Lines：每行含 smarts / rule_id）。"""
    text = raw.decode("utf-8", "replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return [f"{where}/template_lib.json 为空"]
    probs: List[str] = []
    for idx, line in enumerate(lines[:3], 1):
        try:
            obj = json.loads(line)
        except ValueError:
            probs.append(f"{where}/template_lib.json 第 {idx} 行不是合法 JSON（规则库可能损坏）")
            break
        if not isinstance(obj, dict) or "smarts" not in obj or "rule_id" not in obj:
            probs.append(f"{where}/template_lib.json 第 {idx} 行缺少 smarts / rule_id 字段（规则库格式不符）")
            break
    return probs


def _validate_models_json(zf: zipfile.ZipFile, rel_to_info: Dict[str, zipfile.ZipInfo],
                          rel_names: List[str]) -> Dict[str, Any]:
    """解析并校验 models.json：类名、权重列表、子目录与子模型文件。"""
    out: Dict[str, Any] = {"problems": [], "warnings": [], "classes": {}, "subdirs": []}
    probs: List[str] = out["problems"]
    warns: List[str] = out["warnings"]
    info = rel_to_info.get("models.json")
    if info is None:
        probs.append("压缩包根目录缺少 models.json")
        return out
    if int(info.file_size or 0) > _MODELS_JSON_MAX_BYTES:
        probs.append(f"models.json 过大（{int(info.file_size or 0) / 1048576:.1f} MB），疑似损坏")
        return out
    try:
        raw = _read_zip_member(zf, info, _MODELS_JSON_MAX_BYTES)
        if len(raw) > _MODELS_JSON_MAX_BYTES:
            probs.append("models.json 超过 8 MB 上限")
            return out
        data = json.loads(raw.decode("utf-8-sig"))
    except ValueError as exc:
        probs.append(f"models.json 不是合法 JSON：{str(exc)[:120]}")
        return out
    except Exception as exc:  # noqa: BLE001
        probs.append(f"无法读取 models.json：{str(exc)[:120]}")
        return out
    if not isinstance(data, dict) or not data:
        probs.append("models.json 内容格式不正确（应为 {子模型目录: [类名, 权重列表]}）")
        return out
    subs = set()
    for key, val in data.items():
        if not isinstance(key, str) or not key or "/" in key or "\\" in key or key in (".", ".."):
            probs.append(f"models.json 含非法子模型目录名：{key!r}")
            continue
        subs.add(key)
        if not (isinstance(val, list) and len(val) == 2):
            probs.append(f"models.json 中 {key} 的值格式不正确（应为 [类名, 权重列表]）")
            continue
        cls_name, weights = val[0], val[1]
        if not isinstance(cls_name, str) or cls_name not in _REVERSE_MODEL_CLASSES:
            probs.append(f"models.json 中 {key} 引用了未知模型类：{cls_name!r}（可用：{'、'.join(sorted(_REVERSE_MODEL_CLASSES))}）")
            continue
        out["classes"][key] = cls_name
        if isinstance(weights, list):
            if not weights or not all(isinstance(w, (int, float)) and not isinstance(w, bool) for w in weights):
                probs.append(f"models.json 中 {key} 的权重列表为空或含非数字项")
        elif isinstance(weights, str):
            if not _parse_sums(weights):
                probs.append(f"models.json 中 {key} 的权重不是有效数字列表")
        else:
            probs.append(f"models.json 中 {key} 的权重应为数字列表")
        prefix = key + "/"
        if not any(n.startswith(prefix) for n in rel_names):
            probs.append(f"models.json 引用了子模型目录 {key}/，但压缩包内不存在该目录")
            continue
        out["subdirs"].append(key)
        probs.extend(_validate_subdir("reverse", cls_name, rel_names, key))
        if cls_name in ("TemplateLocalizationModel", "TemplateClassificationModel",
                        "BasicTemplateClassificationModel", "RetroChimeraEditModel"):
            lib = rel_to_info.get(key + "/template_lib.json")
            if lib is not None:
                try:
                    raw_lib = _read_zip_member(zf, lib, _RULEBASE_MAX_PREVIEW)
                    probs.extend(_validate_template_lib(raw_lib, key))
                except Exception as exc:  # noqa: BLE001
                    probs.append(f"无法读取 {key}/template_lib.json：{str(exc)[:80]}")
    if out["subdirs"] and "smiles_transformer" not in subs and "template_localization" not in subs:
        warns.append("models.json 未包含 smiles_transformer / template_localization 这两个标准子模型，请确认模型包是否正确")
    return out


def _validate_forward_root(rel_names: List[str]) -> List[str]:
    """校验正向模型包（根目录应唯一 combined.ckpt 与唯一 vocab.txt）。"""
    probs: List[str] = []
    roots = [n for n in rel_names if "/" not in n]
    ck = [n for n in roots if n.lower().endswith((".ckpt", ".pt", ".pth"))]
    txt = [n for n in roots if n.lower().endswith(".txt")]
    if not ck:
        probs.append("正向模型包缺少权重文件（应包含 combined.ckpt / *.pt / *.pth）")
    elif len(ck) > 1:
        probs.append("正向模型包有多个权重文件（" + "、".join(ck[:4]) + "），加载器要求唯一一个 *.ckpt")
    if not txt:
        probs.append("正向模型包缺少词表文件 vocab.txt（加载器要求唯一的 *.txt）")
    elif len(txt) > 1:
        probs.append("正向模型包有多个 *.txt 文件（" + "、".join(txt[:4]) + "），加载器要求唯一词表")
    return probs


def _content_checks(zip_path: Path, scan: Dict[str, Any], key: str, kind: str) -> Dict[str, Any]:
    """打开压缩包做结构内容校验（models.json / 子模型文件 / 正向词表）。"""
    out: Dict[str, Any] = {"problems": [], "warnings": [], "classes": {}}
    with zipfile.ZipFile(zip_path) as zf:
        if kind == "forward":
            out["problems"] = _validate_forward_root(scan["names"])
        else:
            res = _validate_models_json(zf, scan["rel_to_info"], scan["names"])
            out["problems"] = res["problems"]
            out["warnings"] = res["warnings"]
            out["classes"] = res["classes"]
    return out


def prepare(zip_path: str, key: str = "", force: bool = False, strict_md5: bool = True) -> Dict[str, Any]:
    """导入前同步校验（不修改磁盘）；返回识别结果与计划，校验失败抛 ImportError_。

    严格校验官方 MD5 固定开启：`strict_md5` 参数仅为兼容旧调用保留，传 False 也按 True 处理。
    """
    strict_md5 = True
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

    def _ident(installed_flag: bool = False) -> Dict[str, Any]:
        """已识别出模型时的上下文字段：校验失败也回传给前端，便于显示正确安装路径。"""
        return {"key": key, "label": str(meta.get("label") or key), "dirname": dirname,
                "kind": kind, "target": str(target), "source": str(src),
                "installed": bool(installed_flag), "force": bool(force)}

    # 结构校验：解压后必须能找到权重文件
    names_lower = [n.lower() for n in scan["names"]]
    if kind == "forward":
        if not any(n.endswith((".ckpt", ".pt", ".pth")) for n in names_lower):
            raise ImportError_(
                f"压缩包内容与 {key} 不匹配：正向模型需要 *.ckpt / *.pt / *.pth 权重文件（如 combined.ckpt）",
                "WRONG_CONTENT", 422, extra=_ident())
    else:
        if "models.json" not in names_lower:
            raise ImportError_(
                f"压缩包内容与 {key} 不匹配：未在压缩包内找到 models.json，请确认是否选错了模型包",
                "WRONG_CONTENT", 422, extra=_ident())
    # 深度结构校验：models.json 类名/权重列表、子模型目录、权重/词表/规则库文件唯一性、正向词表
    content = _content_checks(src, scan, key, kind)
    if content["problems"]:
        raise ImportError_(
            "压缩包内容校验未通过：" + "；".join(content["problems"][:6]),
            "WRONG_CONTENT", 422, extra=_ident())
    # 磁盘余量（解压到目标目录旁的临时目录，再原子替换）
    try:
        disk = shutil.disk_usage(str(target.parent))
        free = int(disk.free)
    except OSError:
        free = 0
    need = int(scan["bytes_total"]) + _DISK_MARGIN_BYTES
    if free and free < need:
        raise ImportError_(
            f"目标磁盘空间不足：解压需要约 {need / 1073741824:.1f} GB（含 0.5 GB 余量），"
            f"当前可用 {free / 1073741824:.1f} GB（{target.parent}）",
            "NO_SPACE", 400, extra=_ident())
    # 严格校验官方 MD5（固定开启）：与官方 zip 的 MD5 比对，不一致直接拒绝
    expected = str(meta.get("md5") or "").strip().lower()
    actual = str(_official_md5(dm, src) or "").lower()
    md5_check: Dict[str, Any] = {"mode": "unavailable", "expected": expected, "actual": actual}
    if expected:
        md5_check["mode"] = "verified"
        if actual != expected:
            raise ImportError_(
                f"压缩包 MD5 与官方不一致（期望 {expected[:12]}…，实际 {actual[:12]}…），"
                "文件可能已损坏或不是官方原包，请重新下载后再导入",
                "MD5_MISMATCH", 422, extra=_ident())
    installed = bool(dm.is_installed(target, kind))
    checks: List[Dict[str, Any]] = []

    def _add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    _add("路径", True, str(src))
    _add("压缩包结构", True,
         f"{len(scan['names'])} 个文件，解压后约 {scan['bytes_total'] / 1048576:.1f} MB（压缩比 {scan['ratio']:.1f}x）")
    _add("内容结构", True,
         ("正向模型：权重 + 词表齐全" if kind == "forward"
          else "models.json 合法，子模型：" + "、".join(f"{k}→{v}" for k, v in (content.get("classes") or {}).items())))
    _add("磁盘余量", True,
         f"可用 {free / 1073741824:.1f} GB，需要约 {need / 1073741824:.1f} GB（{target.parent}）")
    _add("官方 MD5", md5_check["mode"] != "unavailable",
         {"verified": "与官方 MD5 一致", "unavailable": "该模型未登记官方 MD5，跳过比对"}.get(md5_check["mode"], "跳过"))
    result = {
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
        "strict_md5": True,
        "md5": md5_check,
        "checks": checks,
        "problems": [],
        "warnings": list(content.get("warnings") or []),
        "classes": content.get("classes") or {},
    }
    # 已安装且未确认覆盖：拒绝导入，但把完整校验清单（路径/结构/内容/余量/MD5）一并回传，
    # 供前端先展示「文件信息验证」再弹覆盖二次确认窗
    if installed and not force:
        raise ImportError_(
            f"{meta.get('label') or key} 已安装（{target}），确认覆盖需二次确认后再导入",
            "ALREADY_INSTALLED", 409, extra=dict(result))
    return result


def check(zip_path: str, key: str = "", force: bool = False, strict_md5: bool = True) -> Dict[str, Any]:
    """只读预检（供 /admin/api/models/import/check 调用）：永不抛 ImportError_，问题放入 problems。"""
    try:
        plan = prepare(zip_path, key, force, strict_md5)
    except ImportError_ as exc:
        out = {
            "ok": False,
            "ok_import": False,
            "source": str(zip_path or ""),
            "key": str(key or ""),
            "problems": [exc.message],
            "warnings": [],
            "checks": [],
            "code": exc.code,
            "status": exc.status,
        }
        # 附带 key/label/target/installed 等结构信息，便于前端弹覆盖确认窗 / 显示安装路径
        # （已识别出模型时，以 extra 里的真实 key 覆盖占位的 "auto"；ALREADY_INSTALLED 时
        #  extra 还带完整 checks/warnings，一并透传给前端展示校验清单）
        for k, v in (exc.extra or {}).items():
            if k in ("ok", "ok_import", "problems", "code", "status"):
                continue
            out[k] = v
        out.setdefault("installed", False)
        out.setdefault("warnings", [])
        return out
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "ok_import": False,
            "source": str(zip_path or ""),
            "key": str(key or ""),
            "problems": [f"预检失败：{str(exc)[:200] or type(exc).__name__}"],
            "warnings": [],
            "checks": [],
            "code": "CHECK_FAILED",
            "status": 500,
        }
    busy = False
    with _STATE_LOCK:
        busy = bool(_STATE["running"])
    out = dict(plan)
    out.update({
        "ok": True,
        "ok_import": True,
        "problems": [],
        "already_running": busy,
        "code": "",
        "status": 200,
    })
    if busy:
        out["warnings"] = list(out.get("warnings") or []) + ["已有模型导入任务正在运行，需等待完成后再开始导入"]
    return out


# --------------------------------------------------------------------------- 执行
def start(zip_path: str, key: str = "", force: bool = False, strict_md5: bool = True) -> Dict[str, Any]:
    """同步完成校验后启动后台解压线程；返回任务状态初始快照。"""
    global _THREAD
    with _STATE_LOCK:
        if _STATE["running"]:
            raise ImportError_("已有模型导入任务在运行，请等待完成", "IMPORT_BUSY", 409)
    plan = prepare(zip_path, key, force, strict_md5)
    _CANCEL.clear()
    _set(running=True, key=plan["key"], label=plan["label"], dirname=plan["dirname"],
         source=plan["source"], target=plan["target"], phase="preparing", percent=1.0,
         detail="正在校验压缩包并准备解压", error="", result="", force=plan["force"],
         files_done=0, files_total=plan["files_total"], bytes_done=0,
         bytes_total=plan["bytes_total"], zip_bytes=plan["zip_bytes"],
         started_at=time.time(), done_at=0.0, logs=[])
    _log(f"开始导入模型 {plan['key']} ← {plan['source']}（{plan['zip_bytes'] / 1048576:.1f} MB，"
         f"{plan['files_total']} 个文件）")
    if plan.get("md5", {}).get("mode") == "verified":
        _log("官方 MD5 校验通过：" + str(plan["md5"].get("actual") or "")[:12] + "…")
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


def needs_models_running_check(loaded_keys: List[str], key: str) -> bool:
    """辅助：目标模型正在运行/加载时不允许覆盖安装（由路由层传入 loaded_keys）。"""
    return bool(loaded_keys) and str(key) in (loaded_keys or [])
