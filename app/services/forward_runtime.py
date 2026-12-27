"""正向模型推理逻辑（独立运行时，与逆向模型宿主解耦）。

上游对应 `retrochimera.ForwardChimeraDeNovoModel`（继承
`SmilesTransformerForwardModel` + syntheseus `ExternalForwardReactionModel`）：
它是独立的模型类、独立的 checkpoint、独立的加载过程，本模块只负责把
「前体 → 产物」预测、分步可行性评分、以及跨进程代理封装成统一接口。

- 独立 forward worker 进程直接调用 `predict_batches` / `score_steps` / `forward_predict`；
- 逆向 worker 的多步搜索通过 `ForwardHTTPProxy` 调用独立 forward worker，
  不再在逆向进程内加载正向权重；
- 网关侧不 import torch（见 `app.main` 约定）。
"""
from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Optional, Sequence

from app import config
from app.services import worker_client


def default_batch_size() -> int:
    """单次前向校验的批大小。

    正向模型每输入做 10 次根增强 × 20 beam，8 条一组即 1600 条 Beam 序列，
    在 12GB 显存 / 34GB 内存机器上峰值可达 14GB RSS，并挤爆 loky 规范化子进程。
    默认 4 条（可在管理后台「设置 · 模型与资源 · 正向过滤批大小」调整）。
    """
    try:
        return max(1, int(config.env_int("RETROSIN_FORWARD_FILTER_BATCH", 4)))
    except (TypeError, ValueError):
        return 4


def normalize_reactants(value: Any) -> List[str]:
    """把 str / list[str] 统一成去重的 SMILES 列表。"""
    if value is None:
        return []
    if isinstance(value, str):
        parts = [p.strip() for p in value.split(".") if p.strip()]
    elif isinstance(value, Iterable):
        parts = []
        for item in value:
            if item is None:
                continue
            parts.extend(p.strip() for p in str(item).split(".") if p.strip())
    else:
        parts = [str(value).strip()]
    seen = set()
    out: List[str] = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _products_from_predictions(plist: Iterable[Any], top_k: int) -> List[Dict[str, Any]]:
    """从 syntheseus Reaction 列表中提取去重后的产物及其概率。"""
    best: Dict[str, float] = {}
    for rxn in plist or []:
        meta = getattr(rxn, "metadata", None) or {}
        prob = float(meta.get("probability", meta.get("score", 0.0)) or 0.0)
        for mol in getattr(rxn, "products", []) or []:
            smi = getattr(mol, "smiles", str(mol))
            if smi not in best or prob > best[smi]:
                best[smi] = prob
    return [
        {"smiles": smi, "probability": round(prob, 4)}
        for smi, prob in sorted(best.items(), key=lambda kv: -kv[1])[:top_k]
    ]


def predict_batches(
    forward_model: Any,
    batches: Sequence[Sequence[str]],
    top_k: int = 5,
    batch: Optional[int] = None,
) -> List[List[Dict[str, Any]]]:
    """分块预测多组前体的产物，返回与 batches 等长的 top-k 产物列表。

    `forward_model` 是 syntheseus `ExternalForwardReactionModel`，签名为
    `model([Bag[Molecule], ...], num_results=top_k) -> list[list[Reaction]]`。
    """
    from syntheseus import Bag, Molecule

    top_k = max(1, min(int(top_k or 5), 50))
    chunk_size = batch or default_batch_size()
    batches = [list(b or []) for b in (batches or [])]
    results: List[List[Dict[str, Any]]] = []
    for i in range(0, len(batches), chunk_size):
        chunk = batches[i : i + chunk_size]
        bags = [Bag(Molecule(r) for r in reactants) for reactants in chunk]
        preds = forward_model(bags, num_results=top_k)
        for plist in preds or []:
            results.append(_products_from_predictions(plist, top_k))
    return results


def forward_predict(
    forward_model: Any,
    reactants: Any,
    top_k: int = 5,
    product: str = "",
) -> Dict[str, Any]:
    """给定自己写的反应物，独立预测产物（可选校验目标产物是否命中）。"""
    from syntheseus import Molecule

    top_k = max(1, min(int(top_k or 5), 50))
    reactant_list = normalize_reactants(reactants)
    target = str(product or "").strip()
    issues: List[str] = []
    if not reactant_list:
        raise ValueError("reactants 不能为空")
    try:
        for r in reactant_list:
            Molecule(r)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"reactants 含无法解析的 SMILES：{type(exc).__name__}: {exc}") from exc
    target_obj = None
    if target:
        try:
            target_obj = Molecule(target)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"product 无法解析：{type(exc).__name__}: {exc}") from exc

    products = predict_batches(forward_model, [reactant_list], top_k=top_k)[0]
    matched = None
    score = None
    status = None
    if target_obj is not None:
        matched = next((p["smiles"] for p in products if Molecule(p["smiles"]) == target_obj), None)
        score = next((p["probability"] for p in products if p["smiles"] == matched), 0.0) if matched else 0.0
        status = "ok" if matched else "not_reproduced"
        if not matched:
            issues.append(f"目标产物未出现在正向模型 top-{top_k} 预测中")
    return {
        "ok": True,
        "forward_model": "forward_pistachio",
        "reactants": reactant_list,
        "top_k": top_k,
        "products": products,
        "top_products": products,
        "product": target or None,
        "matched": matched,
        "score": score,
        "status": status,
        "issues": issues,
    }


def score_steps(
    forward_model: Any,
    steps: Sequence[Dict[str, Any]],
    top_k: int = 5,
    batch: Optional[int] = None,
) -> Dict[str, Any]:
    """对已有路线各步「前体 → 产物」复算，给出可行性评分（不做搜索）。"""
    from syntheseus import Molecule

    steps = list(steps or [])
    if not steps:
        raise ValueError("steps 不能为空")
    top_k = max(1, min(int(top_k or 5), 50))
    chunk_size = batch or default_batch_size()

    entries: List[Dict[str, Any]] = []
    for idx, step in enumerate(steps):
        step = dict(step or {})
        try:
            idx_no = int(step.get("step_index", idx + 1))
        except (TypeError, ValueError):
            idx_no = idx + 1
        product = str(step.get("product") or "").strip()
        reactants = normalize_reactants(step.get("reactants") or [])
        base = {
            "step_index": idx_no,
            "product": product,
            "reactants": reactants,
            "conditions": step.get("conditions"),
        }
        try:
            if not product or not reactants:
                raise ValueError("product 或 reactants 为空")
            target = Molecule(product)
            for r in reactants:
                Molecule(r)
        except Exception as exc:  # noqa: BLE001
            entries.append(
                {
                    **base,
                    "status": "invalid_smiles",
                    "score": 0.0,
                    "matched_product": None,
                    "forward_top_k": top_k,
                    "details": {"error": f"SMILES 无法解析：{type(exc).__name__}: {exc}"},
                }
            )
            continue
        entries.append({**base, "_target": target})

    valid = [e for e in entries if "_target" in e]
    preds = predict_batches(
        forward_model,
        [e["reactants"] for e in valid],
        top_k=top_k,
        batch=chunk_size,
    )
    for entry, products in zip(valid, preds):
        target = entry["_target"]
        matched = None
        best_prob = 0.0
        for p in products:
            if Molecule(p["smiles"]) == target and p["probability"] > best_prob:
                matched = p["smiles"]
                best_prob = p["probability"]
        hit = matched is not None
        entry.update(
            {
                "status": "ok" if hit else "not_reproduced",
                "score": round(best_prob if best_prob > 0 else (1.0 if hit else 0.0), 4),
                "matched_product": matched,
                "forward_top_k": top_k,
                "details": {"top_products": products[:top_k]},
            }
        )

    results = [{k: v for k, v in e.items() if not k.startswith("_")} for e in entries]
    issues = []
    for r in results:
        if r["status"] == "invalid_smiles":
            issues.append(f"第 {r['step_index']} 步 SMILES 无法解析")
        elif r["status"] == "not_reproduced":
            issues.append(f"第 {r['step_index']} 步产物未出现在正向模型 top-{top_k} 预测中")
    return {
        "ok": True,
        "forward_model": "forward_pistachio",
        "overall_score": round(sum(r["score"] for r in results) / max(len(results), 1), 4),
        "step_count": len(results),
        "passed_steps": sum(1 for r in results if r["status"] == "ok"),
        "steps": results,
        "issues": issues,
        "top_k": top_k,
    }


class ForwardHTTPProxy:
    """给逆向 worker 的 `wrap_with_forward_filter` 用的跨进程正向模型代理。

    实现 syntheseus `ExternalForwardReactionModel` 的调用约定：
    `proxy([Bag[Molecule], ...], num_results=k)` 返回等长列表，每项含 `.products`。
    实际推理发生在独立的 forward worker 进程，逆向进程内不加载正向权重。
    """

    def __init__(self, port: int, top_k: int = 5, batch: Optional[int] = None) -> None:
        self.port = int(port)
        self.top_k = max(1, min(int(top_k or 5), 50))
        self.batch = batch or default_batch_size()

    def __call__(self, bags: Sequence[Any], num_results: int = 5) -> List[Any]:
        from syntheseus import Molecule

        batches = [[getattr(m, "smiles", str(m)) for m in bag] for bag in (bags or [])]
        if not batches:
            return []
        out: List[Any] = []
        top_k = max(1, min(int(num_results or self.top_k), 50))
        for i in range(0, len(batches), self.batch):
            chunk = batches[i : i + self.batch]
            resp = worker_client.call_worker(
                self.port,
                "/predict/batch",
                {"batches": chunk, "top_k": top_k},
                timeout=120.0,
            )
            preds = resp.get("predictions") or []
            for plist in preds:
                # syntheseus 契约：返回 list[list[ReactionLike]]，每个 ReactionLike 有 .products
                out.append(
                    [SimpleNamespace(products={Molecule(p["smiles"])}) for p in (plist or [])]
                )
        return out
