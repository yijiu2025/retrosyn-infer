"""RSIP v1 统一推理参数表（单一事实来源）。

设计目的
--------
历史上有三处各自维护参数白名单 / 边界：`/v1/search` 全量透传、worker 的
`allowed` 元组、`run_retro_search` 里的 clamp。任何一处改动都会造成漂移。
这里把每个 mode 允许的字段、默认值、边界、枚举集中在一张表里：

* 网关（`/v1/infer` 及兼容别名 `/v1/predict`、`/v1/search`）按表收敛参数；
* worker 侧保留一份 `allowed` 仅作最后兜底，不再承担业务规则；
* 新增参数只需改这一处。

字段规格格式：
    {"type": "int"|"float"|"bool"|"str"|"str_list", "default": ..., "min": ..., "max": ..., "enum": (...)}
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.errors import AppError

MODES = ("predict", "search", "feasibility", "forward")

# 出现在这些字段里即说明调用方想走多步搜索（不传 mode 时自动判定）
SEARCH_ONLY_FIELDS = (
    "preset", "max_routes", "max_calls", "time_limit", "max_depth", "max_heavy_atoms",
    "value_fn", "purchasable", "required_materials", "algorithm",
    "use_forward_filter", "forward_top_k", "search_backend",
    "limit_iterations", "limit_graph_nodes", "stop_on_first_solution",
    "expand_purchasable_target", "prevent_repeat_mol_in_trees",
    "canonicalize_inventory", "remove_stereo_from_targets", "and_node_cost_fn_class",
    "mcts_bound_constant", "mcts_bound_function", "mcts_min_num_visit_to_expand",
    "mcts_reward_function_class", "mcts_policy_class", "mcts_value_constant",
    "pdvn_c_dead", "pdvn_bound_constant", "pdvn_bound_function",
    "pdvn_value_syn_constant", "pdvn_value_cost_constant", "pdvn_and_cost_constant",
)

MODE_SCHEMAS: Dict[str, Dict[str, Dict[str, Any]]] = {
    "predict": {
        "smiles": {"type": "str", "required": True},
        "num_results": {"type": "int", "default": 5, "min": 1, "max": 20},
    },
    "search": {
        "smiles": {"type": "str", "required": True},
        "max_routes": {"type": "int", "default": 5, "min": 1, "max": 20},
        "max_calls": {"type": "int", "default": 60, "min": 5, "max": 400},
        "time_limit": {"type": "float", "default": 180.0, "min": 10.0, "max": 600.0},
        "max_depth": {"type": "int", "default": 3, "min": 1, "max": 8},
        # 0 = 自动：小分子（≤20 重原子）用 10，大分子按目标重原子数的 80% 取 10~40，
        # 避免默认 10 把大分子的所有前体判成不可购买而必然 0 路线；显式传 1~40 优先。
        "max_heavy_atoms": {"type": "int", "default": 0, "min": 0, "max": 40},
        # 预设档位：fast（默认，等价上游 CLI）/ balanced / broad / verified / mcts / pdvn；显式参数优先级更高
        "preset": {"type": "str", "default": "fast", "enum": ("fast", "balanced", "broad", "verified", "mcts", "pdvn")},
        "value_fn": {"type": "str", "default": "constant", "enum": ("constant", "complexity")},
        "purchasable": {"type": "str_list", "default": []},
        "required_materials": {"type": "str_list", "default": []},
        "algorithm": {"type": "str", "default": "retro_star", "enum": ("retro_star", "bfs", "mcts", "pdvn")},
        "use_forward_filter": {"type": "bool", "default": False},
        "forward_top_k": {"type": "int", "default": 5, "min": 1, "max": 50},
        "limit_iterations": {"type": "int", "default": 1_000_000, "min": 1, "max": 10_000_000},
        "limit_graph_nodes": {"type": "int", "default": 100_000_000, "min": 1, "max": 1_000_000_000},
        "stop_on_first_solution": {"type": "bool", "default": False},
        "expand_purchasable_target": {"type": "bool", "default": False},
        "prevent_repeat_mol_in_trees": {"type": "bool", "default": False},
        "canonicalize_inventory": {"type": "bool", "default": False},
        "remove_stereo_from_targets": {"type": "bool", "default": False},
        "and_node_cost_fn_class": {"type": "str", "default": "ReactionModelLogProbCost", "enum": ("ReactionModelLogProbCost", "ConstantNodeEvaluator")},
        # 上游 MCTSConfig 超参（algorithm=mcts / preset=mcts 生效）
        "mcts_bound_constant": {"type": "float", "default": 1.0, "min": 0.01, "max": 100.0},
        "mcts_bound_function": {"type": "str", "default": "pucb_bound", "enum": ("pucb_bound", "uct_bound")},
        "mcts_min_num_visit_to_expand": {"type": "int", "default": 1, "min": 1, "max": 100},
        "mcts_reward_function_class": {"type": "str", "default": "HasSolutionValueFunction", "enum": ("HasSolutionValueFunction", "ConstantNodeEvaluator")},
        "mcts_policy_class": {"type": "str", "default": "ReactionModelProbPolicy", "enum": ("ReactionModelProbPolicy",)},
        "mcts_value_constant": {"type": "float", "default": 0.5, "min": -100.0, "max": 100.0},
        # 上游 PDVNConfig 超参（algorithm=pdvn / preset=pdvn 生效）
        "pdvn_c_dead": {"type": "float", "default": 5.0, "min": 0.0, "max": 100.0},
        "pdvn_bound_constant": {"type": "float", "default": 100.0, "min": 0.01, "max": 1000.0},
        "pdvn_bound_function": {"type": "str", "default": "pucb_bound", "enum": ("pucb_bound", "uct_bound")},
        "pdvn_value_syn_constant": {"type": "float", "default": 0.5, "min": -100.0, "max": 100.0},
        "pdvn_value_cost_constant": {"type": "float", "default": 0.0, "min": -100.0, "max": 100.0},
        "pdvn_and_cost_constant": {"type": "float", "default": 0.1, "min": -100.0, "max": 100.0},
        # 兼容旧别名：cli → preset=fast，resident → preset=balanced（未显式指定 preset 时）
        "search_backend": {"type": "str", "default": "", "enum": ("", "resident", "cli")},
    },
    "feasibility": {
        # 09 文档契约：steps=[{step_index, product, reactants, conditions?}]
        # 也兼容单步快捷写法：smiles（当产物）+ reactants（前体列表）
        "steps": {"type": "steps", "default": []},
        "smiles": {"type": "str", "default": ""},
        "reactants": {"type": "str_list", "default": []},
        "top_k": {"type": "int", "default": 5, "min": 1, "max": 50},
    },
    "forward": {
        # 独立正向模型：给定自己写的反应物预测产物，可选 product 做命中校验
        "reactants": {"type": "str_list", "required": True},
        "product": {"type": "str", "default": ""},
        "top_k": {"type": "int", "default": 5, "min": 1, "max": 50},
    },
}

# 这些字段由 preset 决定默认值；调用方未显式传入时不注入 schema 默认，
# 否则会把 preset 的默认值覆盖掉。
PRESET_CONTROLLED_FIELDS = (
    "preset", "value_fn", "algorithm", "use_forward_filter",
    "prevent_repeat_mol_in_trees", "and_node_cost_fn_class",
    "mcts_bound_constant", "mcts_bound_function", "mcts_min_num_visit_to_expand",
    "mcts_reward_function_class", "mcts_policy_class", "mcts_value_constant",
    "pdvn_c_dead", "pdvn_bound_constant", "pdvn_bound_function",
    "pdvn_value_syn_constant", "pdvn_value_cost_constant", "pdvn_and_cost_constant",
)

# 顶层信封字段（不是作业参数）
ENVELOPE_FIELDS = ("model", "mode", "client_request_id")


def infer_mode(body: Dict[str, Any]) -> str:
    """解析 mode：显式优先，缺省时按参数自动判定。"""
    raw = body.get("mode")
    if raw is not None and str(raw).strip():
        mode = str(raw).strip().lower()
        if mode not in MODES:
            raise AppError(f"mode 仅支持 {', '.join(MODES)}", 400, "BAD_MODE")
        return mode
    if "steps" in body:
        return "feasibility"
    if "reactants" in body and body.get("smiles") is None and body.get("targetSmiles") is None:
        return "forward"
    if "reactants" in body:
        return "feasibility"
    if any(body.get(k) is not None for k in SEARCH_ONLY_FIELDS):
        return "search"
    return "predict"


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    return text not in ("", "0", "false", "no", "off", "none")


def _as_str_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [p.strip() for p in value.split(".") if p.strip()]
    if isinstance(value, Iterable):
        return [str(x).strip() for x in value if str(x or "").strip()]
    return []


def _as_steps(value: Any) -> List[Dict[str, Any]]:
    """规范化 feasibility 的 steps（允许 list 或单条 dict）。"""
    if value is None:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise AppError("steps 必须是数组", 400, "BAD_STEPS")
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(value):
        if not isinstance(item, dict):
            raise AppError(f"steps[{idx}] 必须是对象", 400, "BAD_STEPS")
        step = dict(item)
        step.setdefault("step_index", idx + 1)
        try:
            step["step_index"] = int(step["step_index"])
        except (TypeError, ValueError):
            step["step_index"] = idx + 1
        if "reactants" in step:
            step["reactants"] = _as_str_list(step["reactants"])
        out.append(step)
    return out


def _coerce(spec: Dict[str, Any], value: Any, key: str) -> Any:
    kind = spec["type"]
    try:
        if kind == "int":
            num = int(float(value)) if isinstance(value, str) and "." in value else int(value)
            lo, hi = spec.get("min"), spec.get("max")
            if lo is not None:
                num = max(lo, num)
            if hi is not None:
                num = min(hi, num)
            return num
        if kind == "float":
            num = float(value)
            lo, hi = spec.get("min"), spec.get("max")
            if lo is not None:
                num = max(lo, num)
            if hi is not None:
                num = min(hi, num)
            return num
        if kind == "bool":
            return _as_bool(value)
        if kind == "str":
            return str(value).strip() if value is not None else ""
        if kind == "str_list":
            return _as_str_list(value)
        if kind == "steps":
            return _as_steps(value)
    except (TypeError, ValueError) as exc:
        raise AppError(f"参数 {key} 取值不合法：{value!r}", 400, "BAD_PARAM") from exc
    return value


def normalize_params(mode: str, body: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[str], Optional[str]]:
    """按 schema 表收敛参数，返回 (params, model, client_request_id)。

    * 只保留该 mode 允许的字段（未知字段静默忽略，与旧 worker 白名单行为一致）；
    * 数值按边界 clamp，枚举不在允许集合时回退默认值（与 run_retro_search 一致）；
    * `targetSmiles` 兼容为 `smiles`；
    * `model` / `client_request_id` 从参数里拆到信封层。
    """
    if mode not in MODE_SCHEMAS:
        raise AppError(f"mode 仅支持 {', '.join(MODES)}", 400, "BAD_MODE")
    data = dict(body or {})
    schema = MODE_SCHEMAS[mode]

    model = data.get("model")
    model = str(model).strip() if model is not None and str(model).strip() else None
    client_request_id = data.get("client_request_id")
    client_request_id = str(client_request_id).strip() if client_request_id else None

    params: Dict[str, Any] = {}
    for key, spec in schema.items():
        raw = data.get(key)
        if key == "smiles" and raw is None:
            raw = data.get("targetSmiles")
        if raw is None:
            if spec.get("required"):
                raise AppError(f"{key} 不能为空", 400, "MISSING_SMILES" if key == "smiles" else "MISSING_REACTANTS")
            if key in PRESET_CONTROLLED_FIELDS:
                continue
            if "default" in spec:
                default = spec["default"]
                params[key] = list(default) if isinstance(default, list) else default
            continue
        value = _coerce(spec, raw, key)
        enum = spec.get("enum")
        if enum and value not in enum:
            value = spec["default"]
        params[key] = value

    # 便捷写法：smiles + reactants 自动合成一条 feasibility step
    if mode == "feasibility" and not params.get("steps") and params.get("smiles"):
        reactants = params.get("reactants") or []
        if reactants:
            params["steps"] = [{"step_index": 1, "product": params["smiles"], "reactants": reactants}]

    return params, model, client_request_id


def allowed_fields(mode: str) -> Tuple[str, ...]:
    """供 worker / 文档查询某 mode 的合法参数列表。"""
    return tuple(MODE_SCHEMAS.get(mode, {}).keys())
