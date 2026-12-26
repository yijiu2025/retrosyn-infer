"""预生成规则库 SMARTS 解析缓存（可选，用于首次加载前预热）。

用法：
    python scripts/build_rule_cache.py                 # 全部已安装逆向模型
    python scripts/build_rule_cache.py pistachio       # 指定模型

缓存由 worker 子进程在首次加载时自动生成；本脚本只是提前做好，避免第一次加载变慢。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "core")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app import config  # noqa: E402
from app.services import catalog, rule_cache  # noqa: E402


def main() -> None:
    os.environ.setdefault("RETROSIN_MODELS_DIR", str(config.models_dir()))
    os.environ.setdefault("RETROSIN_DATA_DIR", str(config.data_dir()))
    keys = sys.argv[1:] or catalog.reverse_keys()
    for key in keys:
        spec = catalog.get_spec(key)
        if spec is None or not catalog.is_installed(spec):
            print(f"[skip] {key}: 未安装", flush=True)
            continue
        lib_dir = catalog.model_dir(spec) / "template_localization"
        if not (lib_dir / "template_lib.json").is_file():
            print(f"[skip] {key}: 无规则库", flush=True)
            continue
        t0 = time.time()
        path = rule_cache.cache_file(lib_dir)
        if path.is_file():
            print(f"[hit]  {key}: {path.name} ({path.stat().st_size / 1024**2:.1f} MB)", flush=True)
            continue
        print(f"[build] {key}: 正在解析规则 SMARTS 并生成缓存…", flush=True)
        path = rule_cache.build_cache(lib_dir)
        print(
            f"[done] {key}: {path.name} ({path.stat().st_size / 1024**2:.1f} MB) "
            f"用时 {time.time() - t0:.1f}s",
            flush=True,
        )


if __name__ == "__main__":
    main()
