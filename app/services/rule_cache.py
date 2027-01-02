"""规则库解析缓存：跳过 RDKit 重复解析 SMARTS，显著缩短模型加载时间。

背景
----
上游 `Rewrite.__getstate__()` 只保存 SMARTS 字符串，`__setstate__` 反序列化时会
再次调用 `Rewrite.from_rdkit()`，所以直接 pickle `RuleBase` 并不能省掉解析开销。
实测 `Rewrite.from_rdkit` 约 1.4~1.8 ms/条，pistachio 的 146256 条规则需要
2~4 分钟，是模型加载（约 130s）中最大的一块。

做法
----
缓存每个已解析 `Rewrite` 的 `__dict__`（其中 RDKit Mol / ChemicalReaction 均可 pickle），
以 `template_lib.json` 的 size + mtime_ns 为指纹，命中时直接重建 `Rewrite` 对象：
从 ~200s 的 RDKit 解析降到 ~30s 的 pickle 加载。规则库文件变化时缓存自动失效。

安装时机
--------
只在 `app/workers/model_worker.py` 以 `__mp_main__` 身份被 spawn 时安装补丁，
避免在主进程单线程阶段提前 import torch（Windows spawn 死锁约束）。
"""
from __future__ import annotations

import hashlib
import os
import pickle
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from app.services import load_progress

_INSTALLED = False
_RULE_TOTAL_CACHE: Dict[str, int] = {}


def cache_dir() -> Path:
    from app import config

    return config.data_dir() / "rule_cache"


def _fingerprint(lib_path: Path) -> Tuple[str, int, int]:
    st = lib_path.stat()
    return (lib_path.name, st.st_size, st.st_mtime_ns)


def cache_file(rulebase_dir: str | Path, filename: str = "template_lib.json") -> Path:
    lib = Path(rulebase_dir) / filename
    name, size, mtime_ns = _fingerprint(lib)
    tag = hashlib.sha1(f"{name}|{size}|{mtime_ns}".encode("utf-8")).hexdigest()[:16]
    return cache_dir() / f"rewrite-{tag}.pkl"


def _atomic_dump(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            pickle.dump(data, fh, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    # 只保留最近 4 份缓存，避免规则库多次更新后占满磁盘
    try:
        files = sorted(cache_dir().glob("rewrite-*.pkl"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[4:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def build_cache(rulebase_dir: str | Path, filename: str = "template_lib.json", limit: int = 0) -> Path:
    """独立预生成规则解析缓存（可用于首次启动前预热，避免阻塞第一次加载）。"""
    from retrochimera.chem.rules import RuleBase
    from retrochimera.chem.rewrite import Rewrite

    rulebase_dir = Path(rulebase_dir)
    path = cache_file(rulebase_dir, filename)
    if path.is_file():
        return path

    cache: Dict[str, Any] = {}
    orig = Rewrite.from_rdkit

    def _capture(smarts: str) -> Rewrite:
        rw = orig(smarts)
        cache[smarts] = rw.__dict__
        return rw

    Rewrite.from_rdkit = staticmethod(_capture)
    try:
        RuleBase.load_from_file(dir=rulebase_dir, filename=filename)
    finally:
        Rewrite.from_rdkit = staticmethod(orig)
    _atomic_dump(path, cache)
    return path


class _ProgressReader:
    """给 pickle.load 包一层按字节计数的读取器，得到真实的缓存读取百分比。"""

    def __init__(self, fh: Any, total: int, on_progress: Callable[[float], None]) -> None:
        self._fh = fh
        self._total = max(1, total)
        self._read = 0
        self._on_progress = on_progress

    def read(self, n: int = -1) -> bytes:
        chunk = self._fh.read(n)
        if chunk:
            self._read += len(chunk)
            self._on_progress(min(1.0, self._read / self._total))
        return chunk

    def readline(self) -> bytes:
        chunk = self._fh.readline()
        if chunk:
            self._read += len(chunk)
            self._on_progress(min(1.0, self._read / self._total))
        return chunk


def _total_rules(lib: Path) -> int:
    key = f"{lib}|{lib.stat().st_size}|{lib.stat().st_mtime_ns}"
    if key not in _RULE_TOTAL_CACHE:
        with open(lib, "rb") as fh:
            _RULE_TOTAL_CACHE[key] = sum(1 for _ in fh)
    return max(1, _RULE_TOTAL_CACHE[key])


def install() -> bool:
    """在当前（规则子）进程安装解析缓存补丁。返回是否安装成功。"""
    global _INSTALLED
    if _INSTALLED:
        return True
    try:
        from retrochimera.chem import rewrite as rw_mod
        from retrochimera.chem import rules as rules_mod
    except Exception:
        return False
    if getattr(rules_mod, "LAZY_RULE_COMPILE", False):
        # 规则已改为按需懒编译（启动只读 JSON），不再需要解析缓存补丁，
        # 也不再生成/读取数百 MB 的 pickle 缓存文件。
        _INSTALLED = True
        print("[rule-cache] 规则库已启用懒编译，跳过解析缓存", flush=True)
        return True

    orig_from_rdkit: Callable[[str], Any] = rw_mod.Rewrite.from_rdkit
    orig_load = rules_mod.RuleBase.load_from_file
    cache: Dict[str, Any] = {}
    active_path: Optional[Path] = None
    dirty = False
    model_key = os.environ.get("RETROSIN_LOAD_MODEL") or "unknown"
    total_rules = 1
    cached_mode = False
    last_report = 0.0
    report_lock = threading.Lock()

    def _report(percent: float, detail: str, force: bool = False) -> None:
        nonlocal last_report
        now = time.time()
        with report_lock:
            if not force and now - last_report < 0.8:
                return
            last_report = now
        load_progress.publish(model_key, percent, detail, cached_mode)

    def _from_rdkit_cached(smarts: str) -> Any:
        nonlocal dirty
        hit = cache.get(smarts)
        if hit is not None:
            obj = object.__new__(rw_mod.Rewrite)
            object.__setattr__(obj, "__dict__", hit)
        else:
            obj = orig_from_rdkit(smarts)
            cache[smarts] = obj.__dict__
            dirty = True
        # 规则阶段：缓存读取占 0~55%，重建规则对象占 55~100%
        if len(cache) % 400 == 0:
            frac = min(1.0, len(cache) / max(1, total_rules))
            base = 55.0 if cached_mode else 0.0
            span = 45.0 if cached_mode else 100.0
            _report(base + span * frac, f"解析规则库（{'缓存命中' if cached_mode else '首次解析'}）{len(cache)}/{total_rules}")
        return obj

    def _load_cached(
        dir: str | Path,
        filename: str = rules_mod.RuleBase.DEFAULT_FILE_NAME,
        min_rule_support: Optional[int] = None,
        max_num_rules: Optional[int] = None,
        rule_ids: Optional[Any] = None,
    ) -> Any:
        nonlocal active_path, dirty, total_rules, cached_mode
        t0 = time.time()
        try:
            total_rules = _total_rules(Path(dir) / filename)
        except Exception:  # noqa: BLE001
            total_rules = max(1, len(cache))
        _report(0.0, "准备规则库（读取解析缓存）", force=True)
        try:
            active_path = cache_file(dir, filename)
            if active_path.is_file():
                cached_mode = True
                size = active_path.stat().st_size
                with open(active_path, "rb") as fh:
                    reader = _ProgressReader(fh, size, lambda f: _report(f * 55.0, f"读取规则解析缓存 {int(f * 100)}%"))
                    cache.update(pickle.load(reader))
                _report(55.0, f"重建规则对象 0/{total_rules}", force=True)
        except Exception:  # noqa: BLE001
            active_path = None
            cached_mode = False
            cache.clear()
            _report(0.0, "首次解析 SMARTS 规则", force=True)
        result = orig_load(
            dir=dir,
            filename=filename,
            min_rule_support=min_rule_support,
            max_num_rules=max_num_rules,
            rule_ids=rule_ids,
        )
        if dirty and active_path is not None:
            try:
                _atomic_dump(active_path, cache)
            except Exception:  # noqa: BLE001
                pass
        _report(100.0, f"规则库就绪（{len(cache)} 条，{time.time() - t0:.1f}s）", force=True)
        if active_path and active_path.is_file():
            print(f"[rule-cache] 规则库就绪（{len(cache)} 条解析缓存，{time.time() - t0:.1f}s）", flush=True)
        return result

    rw_mod.Rewrite.from_rdkit = staticmethod(_from_rdkit_cached)
    rules_mod.RuleBase.load_from_file = staticmethod(_load_cached)
    _INSTALLED = True
    return True
