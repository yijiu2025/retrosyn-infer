"""上游 CLI 多步搜索执行器（独立子进程入口）。

真正调用 `core/retrochimera/cli/run_search.py` 的 `main()`（即
`syntheseus.cli.search.main`），而不是另写一套搜索逻辑：
  - 模型由上游 `get_model` 从 `model_dir` 加载；
  - 搜索由上游 RetroStarSearch / run_from_mol 执行；
  - 结果由上游写入 `stats.json` / `graph.pkl`；
  - 本执行器只负责参数转换、复用规则解析缓存，并把 graph.pkl 转成
    与 `/v1/infer mode=search`（常驻引擎）一致的 JSON 契约。

用法（由 app.services.cli_search 自动拉起，一般不需手工执行）：
    python -m app.workers.cli_search_runner \
        --smiles "CC(=O)Oc1ccccc1C(=O)O" \
        --model-dir "F:/retrochimera/models/retrochimera_uspto50k" \
        --results-dir "E:/retrosyn/model-backend/data/cli_search/<job_id>" \
        --max-calls 40 --time-limit 90 --max-depth 3 --max-heavy-atoms 10
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "core"
for _p in (str(ROOT), str(CORE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_WORKER_TOKEN_ENV = "RETROSIN_WORKER_TOKEN"


def _install_patches() -> None:
    """规则子进程数限制 + 规则 SMARTS 解析缓存（与 model_worker 一致）。"""
    try:
        from app.services.rules_limit import apply_rule_worker_limit

        apply_rule_worker_limit()
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.services.rule_cache import install as install_rule_cache

        install_rule_cache()
    except Exception:  # noqa: BLE001
        pass


def _patch_inventory(max_heavy_atoms: int) -> None:
    """让上游的 SmilesListInventory 同时支持「重原子数 <= N 视为可购买」。

    上游 CLI 只认 `inventory_smiles_file` 里的显式 SMILES 列表；常驻引擎用的是
    `max_heavy_atoms` 启发式。补上后，CLI 引擎不用用户手工准备库存文件也能跑通，
    且与常驻引擎的停止条件保持一致。
    """
    from rdkit import Chem
    from syntheseus.search.mol_inventory import BaseMolInventory, SmilesListInventory

    extra: set = set()

    def _read_inventory_file(path: str | Path) -> None:
        nonlocal extra
        extra = set()
        with open(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                mol = Chem.MolFromSmiles(s)
                if mol is not None:
                    extra.add(Chem.MolToSmiles(mol))
                else:
                    extra.add(s)

    class _HybridInventory(BaseMolInventory):
        def is_purchasable(self, mol) -> bool:  # noqa: ANN001
            from app.services.model_runtime import canon_smiles

            if extra and canon_smiles(mol.smiles) in extra:
                return True
            try:
                m = Chem.MolFromSmiles(mol.smiles)
                return m is not None and m.GetNumHeavyAtoms() <= max_heavy_atoms
            except Exception:  # noqa: BLE001
                return False

    def _make_inventory(smiles_file: str | Path, **_kwargs) -> BaseMolInventory:  # noqa: ANN003
        _read_inventory_file(smiles_file)
        return _HybridInventory()

    # 上游 run_from_config 里写的是 `mol_inventory = SmilesListInventory.load_from_file(...)`
    # 直接把类方法换成工厂函数，返回混合库存实例。
    SmilesListInventory.load_from_file = staticmethod(_make_inventory)  # type: ignore[assignment]


def _argv_from_args(args: argparse.Namespace, inventory_file: Path, results_dir: Path) -> List[str]:
    use_gpu = "true" if args.use_gpu else "false"
    argv = [
        f"search_target={args.smiles}",
        f"model_class={args.model_class}",
        f"model_dir={args.model_dir}",
        f"inventory_smiles_file={inventory_file.as_posix()}",
        f"results_dir={results_dir.as_posix()}",
        "append_timestamp_to_dir=false",
        "save_graph=true",
        "num_routes_to_plot=0",  # 不画 PDF（未装 graphviz 时上游会直接报错）
        "canonicalize_inventory=false",
        f"use_gpu={use_gpu}",
        f"time_limit_s={args.time_limit}",
        f"limit_reaction_model_calls={args.max_calls}",
        f"retro_star_config.max_expansion_depth={args.max_depth}",
        # 上游没有 ComplexityValueFunction，用默认 ConstantNodeEvaluator
        "retro_star_config.value_function_class=ConstantNodeEvaluator",
        "retro_star_config.value_function_kwargs.constant=0.0",
    ]
    return argv


def main() -> int:
    parser = argparse.ArgumentParser(description="RetroSyn upstream CLI search runner")
    parser.add_argument("--smiles", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--results-dir", required=True)
    parser.add_argument("--model-class", default="RetroChimera")
    parser.add_argument("--max-routes", type=int, default=5)
    parser.add_argument("--max-calls", type=int, default=60)
    parser.add_argument("--time-limit", type=float, default=120.0)
    parser.add_argument("--max-depth", type=int, default=3)
    parser.add_argument("--max-heavy-atoms", type=int, default=10)
    parser.add_argument("--purchasable", nargs="*", default=[])
    parser.add_argument("--required-materials", nargs="*", default=[])
    parser.add_argument("--use-gpu", action="store_true", default=True)
    parser.add_argument("--no-gpu", dest="use_gpu", action="store_false")
    args = parser.parse_args()

    from app.services import ascii_path

    args.model_dir = ascii_path.native_cli_path(args.model_dir)
    os.environ.setdefault("RETROSIN_LOAD_MODEL", args.model_class.lower())
    _install_patches()

    results_dir = Path(ascii_path.native_cli_path(args.results_dir))
    results_dir.mkdir(parents=True, exist_ok=True)
    inventory_file = results_dir / "inventory.smi"
    inventory_file.write_text("\n".join(args.purchasable or []), encoding="utf-8")

    _patch_inventory(args.max_heavy_atoms)

    print("CLI_SEARCH_PHASE=上游 CLI 已启动，正在加载模型", flush=True)
    from retrochimera.cli.run_search import main as cli_main

    t0 = time.time()
    # retrochimera.cli.run_search.main 内部已固定 config_cls=SearchConfig
    cli_main(_argv_from_args(args, inventory_file, results_dir))
    search_seconds = round(time.time() - t0, 1)
    print("CLI_SEARCH_PHASE=上游 CLI 搜索完成，正在提取路线", flush=True)

    # 上游结果目录：results_dir / <model_class.name>（append_timestamp_to_dir=false）
    run_dir = results_dir / args.model_class
    stats_path = run_dir / "stats.json"
    graph_path = run_dir / "graph.pkl"
    stats: Dict[str, Any] = {}
    if stats_path.is_file():
        stats = json.loads(stats_path.read_text(encoding="utf-8"))

    routes: List[Dict[str, Any]] = []
    starting_materials: List[str] = []
    filtered_out = 0
    or_nodes = and_nodes = 0
    if graph_path.is_file():
        with open(graph_path, "rb") as fh:
            graph = pickle.load(fh)
        from syntheseus.search.graph.and_or import AndNode, OrNode

        or_nodes = sum(1 for n in graph.nodes() if isinstance(n, OrNode))
        and_nodes = sum(1 for n in graph.nodes() if isinstance(n, AndNode))
        from app.services.model_runtime import extract_routes

        routes, starting_materials, filtered_out = extract_routes(
            graph, max_routes=args.max_routes, required_materials=args.required_materials or None
        )

    result = {
        "ok": True,
        "target": args.smiles,
        "routes": routes,
        "starting_materials": starting_materials,
        "purchasable": args.purchasable or [],
        "required_materials": args.required_materials or [],
        "filtered_out": filtered_out,
        "algorithm": "retro_star",
        "value_fn": "constant",
        "forward_filter": False,
        "forward_top_k": None,
        "acceptance_rate": None,
        "search_backend": "cli",
        "stats": {
            "or_nodes": or_nodes,
            "and_nodes": and_nodes,
            "expansions": and_nodes,
            "max_heavy_atoms": args.max_heavy_atoms,
            "cli_rxn_model_calls_used": stats.get("rxn_model_calls_used"),
            "cli_num_nodes_in_final_tree": stats.get("num_nodes_in_final_tree"),
            "cli_soln_time_wallclock": stats.get("soln_time_wallclock"),
        },
        "search_seconds": search_seconds,
        "cli_results_dir": run_dir.as_posix(),
    }
    result_file = results_dir / "result.json"
    result_file.write_text(json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"CLI_SEARCH_RESULT={result_file.as_posix()}", flush=True)
    return 0


if __name__ == "__mp_main__":
    # Windows spawn 的规则子进程会重新导入本模块作为 __mp_main__；
    # 在此安装规则解析缓存与子进程数限制，供后续规则库加载命中。
    _install_patches()


if __name__ == "__main__":
    raise SystemExit(main())
