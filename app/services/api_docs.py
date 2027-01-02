"""管理后台「接口文档」结构化数据（单一事实来源）。

直接读取 `app.schemas.infer.MODE_SCHEMAS`、`catalog`、`hardware`、`runtime_config`，
避免文档与真实实现漂移。返回给 /admin/api/docs，由后台静态页渲染。
"""
from __future__ import annotations

from typing import Any, Dict, List

from app import config
from app.schemas.infer import MODE_SCHEMAS
from app.services import access as access_policy, catalog, hardware, model_manager, runtime_config

PARAM_DESC: Dict[str, Dict[str, str]] = {
    "predict": {
        "smiles": "目标产物 SMILES（必填）",
        "num_results": "返回候选前体数量（1~20）",
    },
    "search": {
        "smiles": "目标产物 SMILES（必填）",
        "max_routes": "最多提取路线数（1~20）",
        "max_calls": "逆合成模型最大调用次数（5~400）",
        "time_limit": "搜索时间上限（秒，10~600）",
        "max_depth": "最大逆推深度（1~8）",
        "max_heavy_atoms": "起始物料重原子上限（0=自动：按目标大小取 10~40；显式 1~40 优先）",
        "preset": "搜索预设档位：fast（默认，等价上游 CLI）/ balanced（复杂度启发式）/ broad（BFS）/ verified（正向过滤）/ mcts（MolSetGraph 蒙特卡洛树）/ pdvn（双价值 AND/OR 树）；显式参数覆盖预设",
        "value_fn": "节点估值函数（Retro*）：constant（纯按反应概率 best-first）/ complexity（按重原子数启发式）；mcts/pdvn 固定使用上游 ConstantNodeEvaluator",
        "mcts_bound_constant": "MCTS 探索常数（上游 mcts_config.bound_constant，默认 1.0）",
        "mcts_bound_function": "MCTS 子节点选择上界函数：pucb_bound（默认，配合 ReactionModelProbPolicy）/ uct_bound",
        "mcts_min_num_visit_to_expand": "MCTS 节点展开前的最小访问次数（默认 1）",
        "mcts_reward_function_class": "MCTS 奖励函数：HasSolutionValueFunction（默认）/ ConstantNodeEvaluator",
        "mcts_policy_class": "MCTS 策略：ReactionModelProbPolicy（复用逆向模型概率，无需额外权重）",
        "mcts_value_constant": "MCTS 节点价值常数（上游默认 0.5）",
        "pdvn_c_dead": "PDVN 死胡同代价 c_dead（默认 5.0，越大越回避死路）",
        "pdvn_bound_constant": "PDVN 选择上界常数（上游默认 100.0）",
        "pdvn_bound_function": "PDVN 上界函数：pucb_bound（默认）/ uct_bound",
        "pdvn_value_syn_constant": "PDVN 可合成性估值常数（默认 0.5）",
        "pdvn_value_cost_constant": "PDVN 成本估值常数（默认 0.0）",
        "pdvn_and_cost_constant": "PDVN 反应代价常数（默认 0.1）",
        "purchasable": "可购买原料 SMILES 列表（字符串或数组，点号分隔亦可）",
        "required_materials": "路线必须包含的原料 SMILES 列表",
        "algorithm": "搜索算法：retro_star / bfs / mcts（MolSetGraph）/ pdvn（AndOrGraph）；未显式指定时由 preset 决定",
        "use_forward_filter": "启用正向模型可行性过滤（需独立正向模型就绪）",
        "forward_top_k": "正向过滤保留的 top-k（1~50）",
        "limit_iterations": "最大搜索迭代次数（1~10000000，上游 limit_iterations）",
        "limit_graph_nodes": "最大图节点数（1~1000000000，上游 limit_graph_nodes）",
        "stop_on_first_solution": "找到首条可行路线即停止（上游同名参数）",
        "expand_purchasable_target": "目标本身可购买时仍继续展开（上游同名参数）",
        "prevent_repeat_mol_in_trees": "禁止同一分子在同一路线树中重复出现（上游同名参数，fast/verified 预设默认 true）",
        "canonicalize_inventory": "兼容开关：本服务库存比对始终使用 canonical SMILES，等价于 true",
        "remove_stereo_from_targets": "去掉目标立体化学后再搜索（上游同名参数，默认 false）",
        "and_node_cost_fn_class": "AND 节点代价函数：ReactionModelLogProbCost（默认）/ ConstantNodeEvaluator",
        "search_backend": "兼容旧别名：cli → preset=fast；resident → preset=balanced（仅当未显式指定 preset/value_fn/algorithm）",
    },
    "feasibility": {
        "steps": "路线步骤数组 [{step_index, product, reactants, conditions?}]",
        "smiles": "单步快捷写法：目标产物 SMILES",
        "reactants": "单步快捷写法：前体列表，与 smiles 合成为一条 step",
        "top_k": "正向模型每步保留的候选产物数（1~50）",
    },
    "forward": {
        "reactants": "反应物 SMILES 列表（必填，字符串用点号分隔或数组）",
        "product": "可选，期望产物 SMILES，用于命中校验",
        "top_k": "返回预测产物数量（1~50）",
    },
}

# 多步搜索参数与上游 syntheseus/cli/search.py（及 retrochimera/cli/run_search.py）的对应关系。
# 目的：明确区分「上游真实配置项」与「本项目服务层扩展」，避免把自研启发式误认为上游能力。
UPSTREAM_PARAM_MAP: List[Dict[str, str]] = [
    {"param": "smiles", "upstream": "search_target", "kind": "上游映射", "note": "单目标 SMILES；上游也支持 search_targets_file 批量文件"},
    {"param": "max_routes", "upstream": "num_routes_to_plot", "kind": "上游映射", "note": "同为 iter_routes_time_order 提取上限；上游该项还会调用 graphviz 绘图，本服务只提取不绘图"},
    {"param": "max_calls", "upstream": "limit_reaction_model_calls", "kind": "上游映射", "note": "常驻 worker 用「基线 + max_calls」表达每次预算，不清空跨请求预测缓存"},
    {"param": "time_limit", "upstream": "time_limit_s", "kind": "上游映射", "note": "搜索墙钟时间上限（秒）"},
    {"param": "max_depth", "upstream": "*_config.max_expansion_depth", "kind": "上游映射", "note": "retro_star / mcts / pdvn 各自传入同一个 max_expansion_depth（上游默认值分别为 10 / 20 / 10）"},
    {"param": "max_heavy_atoms", "upstream": "—", "kind": "服务层扩展", "note": "上游只认显式 inventory_smiles_file；本服务用重原子数阈值做内置库存判定"},
    {"param": "value_fn", "upstream": "retro_star_config.value_function_class", "kind": "部分扩展", "note": "constant=上游默认 ConstantNodeEvaluator(0.0)；complexity 是本服务自研的 ComplexityValueFunction，上游无此类"},
    {"param": "purchasable", "upstream": "inventory_smiles_file", "kind": "上游概念 + 本地实现", "note": "上游从 .smi 文件加载 SmilesListInventory；本服务直接接收 SMILES 数组并与重原子规则取并集"},
    {"param": "required_materials", "upstream": "—", "kind": "服务层扩展", "note": "路线提取后按指定原料做后置过滤，上游 CLI 无此参数"},
    {"param": "algorithm", "upstream": "search_algorithm", "kind": "上游枚举 + 扩展", "note": "retro_star / mcts / pdvn 与上游 SearchAlgorithmClass 一一对应；bfs 来自 syntheseus 库的 AndOr_BreadthFirstSearch（上游 CLI 未暴露）"},
    {"param": "use_forward_filter", "upstream": "forward_filter.model_class", "kind": "上游映射", "note": "上游 FilteredBackwardReactionModel + ForwardReactionFilterModel；本服务转发到独立正向模型 worker 并分块校验防 OOM"},
    {"param": "forward_top_k", "upstream": "forward_filter.top_k", "kind": "上游映射", "note": "正向过滤 top-k 命中判据"},
    {"param": "preset", "upstream": "—", "kind": "服务层扩展", "note": "一键档位：fast（等价上游 CLI 默认）/ balanced / broad / verified / mcts（上游 MCTSConfig）/ pdvn（上游 PDVNConfig）；显式参数覆盖预设"},
    {"param": "search_backend", "upstream": "—", "kind": "兼容别名", "note": "历史开关：cli → preset=fast，resident → preset=balanced；不再区分进程或引擎"},
    {"param": "limit_iterations", "upstream": "limit_iterations", "kind": "上游映射", "note": "搜索迭代上限，默认 1000000"},
    {"param": "limit_graph_nodes", "upstream": "limit_graph_nodes", "kind": "上游映射", "note": "图节点上限，默认 100000000"},
    {"param": "stop_on_first_solution", "upstream": "stop_on_first_solution", "kind": "上游映射", "note": "首解即停，适合移动端快速给路线"},
    {"param": "expand_purchasable_target", "upstream": "expand_purchasable_target", "kind": "上游映射", "note": "目标已在库存中时仍强制展开"},
    {"param": "prevent_repeat_mol_in_trees", "upstream": "prevent_repeat_mol_in_trees", "kind": "上游映射", "note": "禁止路线树内重复分子；上游默认 true，fast/verified 预设为 true"},
    {"param": "canonicalize_inventory", "upstream": "canonicalize_inventory", "kind": "上游兼容", "note": "本服务库存比对始终 canonical，等价于 true"},
    {"param": "remove_stereo_from_targets", "upstream": "remove_stereo_from_targets", "kind": "上游映射", "note": "去目标立体化学，会改变搜索输入，默认 false"},
    {"param": "and_node_cost_fn_class", "upstream": "retro_star_config.and_node_cost_fn_class", "kind": "上游映射", "note": "ReactionModelLogProbCost / ConstantNodeEvaluator（白名单）"},
    {"param": "mcts_bound_constant", "upstream": "mcts_config.bound_constant", "kind": "上游映射", "note": "MCTS P-UCB 探索常数，默认 1.0"},
    {"param": "mcts_bound_function", "upstream": "mcts_config.bound_function_class", "kind": "上游映射", "note": "pucb_bound（默认）/ uct_bound"},
    {"param": "mcts_min_num_visit_to_expand", "upstream": "BaseMCTS.min_num_visit_to_expand", "kind": "上游映射", "note": "节点展开前最小访问次数，默认 1"},
    {"param": "mcts_reward_function_class", "upstream": "mcts_config.reward_function_class", "kind": "上游映射", "note": "HasSolutionValueFunction（默认）/ ConstantNodeEvaluator"},
    {"param": "mcts_policy_class", "upstream": "mcts_config.policy_class", "kind": "上游映射", "note": "ReactionModelProbPolicy，复用逆向模型打分，不需要额外策略权重文件"},
    {"param": "mcts_value_constant", "upstream": "mcts_config.value_function_kwargs.constant", "kind": "上游映射", "note": "MCTS 价值常数，默认 0.5"},
    {"param": "pdvn_c_dead", "upstream": "pdvn_config.c_dead", "kind": "上游映射", "note": "死胡同代价，默认 5.0"},
    {"param": "pdvn_bound_constant", "upstream": "pdvn_config.bound_constant", "kind": "上游映射", "note": "PDVN 选择上界常数，默认 100.0"},
    {"param": "pdvn_bound_function", "upstream": "pdvn_config.bound_function_class", "kind": "上游映射", "note": "pucb_bound（默认）/ uct_bound"},
    {"param": "pdvn_value_syn_constant", "upstream": "pdvn_config.value_function_syn_kwargs.constant", "kind": "上游映射", "note": "可合成性价值常数，默认 0.5"},
    {"param": "pdvn_value_cost_constant", "upstream": "pdvn_config.value_function_cost_kwargs.constant", "kind": "上游映射", "note": "成本价值常数，默认 0.0"},
    {"param": "pdvn_and_cost_constant", "upstream": "pdvn_config.and_node_cost_fn_kwargs.constant", "kind": "上游映射", "note": "反应代价常数，默认 0.1"},
]

MODE_META: List[Dict[str, Any]] = [
    {
        "mode": "predict",
        "title": "单步逆合成预测",
        "desc": "给定目标产物，预测一步反应的候选前体及概率；走常驻逆向 worker，延迟最低。",
        "model_kind": "reverse",
        "default_model": "跟随默认逆向模型（按硬件推荐）",
        "result_schema": {
            "model": "实际使用的模型 key",
            "target": "规范化后的目标产物 SMILES",
            "reactions": "[{reaction: 'A.B>>C', reactants: ['A','B'], product: 'C', probability: 0.87}]",
        },
        "example_request": {"mode": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5},
        "example_response": {
            "ok": True,
            "mode": "predict",
            "model": "uspto50k",
            "job_id": "job_...",
            "elapsed_ms": 185.4,
            "call_ms": 185.4,
            "queue_ms": 0.0,
            "load_seconds": 0.0,
            "result": {
                "model": "uspto50k",
                "target": "CC(=O)Oc1ccccc1C(=O)O",
                "reactions": [
                    {
                        "reaction": "CC(=O)Cl.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O",
                        "reactants": ["CC(=O)Cl", "O=C(O)c1ccccc1O"],
                        "product": "CC(=O)Oc1ccccc1C(=O)O",
                        "probability": 0.868,
                    }
                ],
            },
        },
    },
    {
        "mode": "search",
        "title": "多步路线搜索",
        "desc": "从目标产物逆向搜索完整合成路线；所有 preset 共用同一常驻进程、同一 API 与已加载模型，秒级返回，统计随响应返回且不落盘。",
        "model_kind": "reverse",
        "default_model": "跟随默认逆向模型（按硬件推荐）",
        "result_schema": {
            "model": "实际使用的模型 key",
            "target": "目标产物 SMILES（去立体后）",
            "original_target": "原始目标 SMILES",
            "preset": "fast / balanced / broad / verified / mcts / pdvn",
            "value_fn": "constant / complexity（mcts/pdvn 固定 constant）",
            "algorithm": "retro_star / bfs / mcts / pdvn",
            "graph_type": "AndOrGraph（retro_star/bfs/pdvn）或 MolSetGraph（mcts）",
            "and_node_cost_fn_class": "AND 节点代价函数",
            "search_backend": "兼容旧别名（仅旧请求携带）",
            "routes": "[{steps: [{product, reactants, reactants_joined, probability}], num_steps, total_probability, material_count}]",
            "starting_materials": "路线中不再作为任何步骤产物的起始原料 SMILES 列表",
            "stats": "搜索统计（调用数、展开节点数、Acceptance 等）",
            "search_seconds": "纯搜索耗时（秒）",
            "cli_results_dir": "仅管理员在 Web「设置」开启「保留 CLI 图文件」时返回：stats.json / graph.pkl 输出目录",
            "filtered_out": "被 required_materials 过滤掉的路线数",
        },
        "example_request": {
            "mode": "search",
            "preset": "fast",
            "smiles": "CC(=O)Oc1ccccc1C(=O)O",
            "max_routes": 3,
            "max_calls": 10,
            "time_limit": 30,
            "max_depth": 2,
        },
        "example_response": {
            "ok": True,
            "mode": "search",
            "model": "uspto50k",
            "job_id": "job_...",
            "elapsed_ms": 2100.0,
            "call_ms": 2100.0,
            "queue_ms": 0.0,
            "load_seconds": 0.0,
            "result": {
                "model": "uspto50k",
                "target": "CC(=O)Oc1ccccc1C(=O)O",
                "search_backend": "cli",
                "algorithm": "retro_star",
                "value_fn": "constant",
                "routes": [
                    {
                        "num_steps": 1,
                        "total_probability": 0.868,
                        "material_count": 2,
                        "steps": [
                            {
                                "product": "CC(=O)Oc1ccccc1C(=O)O",
                                "reactants": ["CC(=O)Cl", "O=C(O)c1ccccc1O"],
                                "reactants_joined": "CC(=O)Cl.O=C(O)c1ccccc1O",
                                "probability": 0.868,
                            }
                        ],
                    }
                ],
                "starting_materials": ["CC(=O)Cl", "O=C(O)c1ccccc1O"],
                "stats": {"rxn_model_calls_used": 10, "num_nodes_in_final_tree": 42, "soln_time_wallclock": 2.1},
                "search_seconds": 2.1,
            },
        },
    },
    {
        "mode": "feasibility",
        "title": "路线可行性评分",
        "desc": "用独立正向模型对已有路线的每一步「前体 → 产物」复算命中程度，不做搜索。需要加载 forward_pistachio。",
        "model_kind": "forward",
        "default_model": "forward_pistachio",
        "result_schema": {
            "forward_model": "forward_pistachio",
            "overall_score": "各步平均分（0~1）",
            "step_count": "步骤总数",
            "passed_steps": "status=ok 的步骤数",
            "steps": "[{step_index, product, reactants, status, score, matched_product, forward_top_k, details:{top_products}}]",
            "issues": "异常/未复现步骤说明",
            "top_k": "每步正向候选数",
        },
        "example_request": {
            "mode": "feasibility",
            "steps": [
                {"step_index": 1, "product": "CC(=O)Oc1ccccc1C(=O)O", "reactants": ["CC(=O)Cl", "O=C(O)c1ccccc1O"]}
            ],
            "top_k": 5,
        },
        "example_response": {
            "ok": True,
            "mode": "feasibility",
            "model": "forward_pistachio",
            "result": {
                "forward_model": "forward_pistachio",
                "overall_score": 0.92,
                "step_count": 1,
                "passed_steps": 1,
                "steps": [
                    {
                        "step_index": 1,
                        "status": "ok",
                        "score": 0.92,
                        "matched_product": "CC(=O)Oc1ccccc1C(=O)O",
                        "details": {"top_products": [{"smiles": "CC(=O)Oc1ccccc1C(=O)O", "probability": 0.92}]},
                    }
                ],
                "issues": [],
                "top_k": 5,
            },
        },
    },
    {
        "mode": "forward",
        "title": "独立正向预测",
        "desc": "给定自己写的反应物预测最可能的产物；可传 product 做命中校验。适合验证手工反应。",
        "model_kind": "forward",
        "default_model": "forward_pistachio",
        "result_schema": {
            "forward_model": "forward_pistachio",
            "reactants": "规范化后的反应物列表",
            "products": "[{smiles, probability}]",
            "top_products": "同 products",
            "product": "传入的期望产物（未传则为 null）",
            "matched": "命中产物 SMILES 或 null",
            "score": "命中概率，未命中为 0.0",
            "status": "传 product 时为 ok / not_reproduced",
            "issues": "校验问题列表",
        },
        "example_request": {
            "mode": "forward",
            "reactants": ["CC(=O)Cl", "O=C(O)c1ccccc1O"],
            "product": "CC(=O)Oc1ccccc1C(=O)O",
            "top_k": 5,
        },
        "example_response": {
            "ok": True,
            "mode": "forward",
            "model": "forward_pistachio",
            "result": {
                "forward_model": "forward_pistachio",
                "reactants": ["CC(=O)Cl", "O=C(O)c1ccccc1O"],
                "products": [{"smiles": "CC(=O)Oc1ccccc1C(=O)O", "probability": 0.92}],
                "top_products": [{"smiles": "CC(=O)Oc1ccccc1C(=O)O", "probability": 0.92}],
                "product": "CC(=O)Oc1ccccc1C(=O)O",
                "matched": "CC(=O)Oc1ccccc1C(=O)O",
                "score": 0.92,
                "status": "ok",
                "issues": [],
            },
        },
    },
]

UNIFIED_ACTIONS: List[Dict[str, str]] = [
    {"action": "infer（默认，可省略）", "auth": "是", "desc": "统一推理：mode 选择 predict / search / feasibility / forward，返回统一信封；懒加载开启时可按需自动加载模型"},
    {"action": "predict / search / feasibility / forward", "auth": "是", "desc": "action 直接指定推理模式，等价于 infer + mode，返回统一信封"},
    {"action": "models/available", "auth": "是", "desc": "当前可调用模型（已就绪 models + 懒加载开启时可按需加载的 lazy_models）与默认模型（推理前先查询）"},
    {"action": "models", "auth": "是", "desc": "已登记模型目录、安装状态、加载状态、预估资源与可懒加载标记"},
    {"action": "hardware", "auth": "是", "desc": "CPU / GPU / 内存实时信息与逐模型硬件推荐"},
    {"action": "health", "auth": "否（最小）", "desc": "未鉴权仅返回存活信息；带 Key 或本机请求返回模型池、队列与运行时间"},
    {"action": "me", "auth": "是", "desc": "当前 API Key 归属、配额、今日用量与 Key 积分（credits: enabled/balance/cost）"},
    {"action": "jobs", "auth": "是", "desc": "提交异步作业，返回 job_id；懒加载开启时支持未加载模型（入队后自动加载再执行）"},
    {"action": "job", "auth": "是", "desc": "按 job_id 查询作业状态、进度、结果、错误"},
    {"action": "job/events", "auth": "是", "desc": "按 job_id 建立 SSE 进度流（snapshot/progress/log/done/failed/cancelled），支持 Last-Event-ID"},
    {"action": "job/cancel", "auth": "是", "desc": "按 job_id 取消排队或运行中的作业"},
    {"action": "chem/parse", "auth": "是", "desc": "SMILES / MOL 解析与规范化"},
    {"action": "chem/depict", "auth": "是", "desc": "结构式渲染（SVG/PNG Data URL）"},
    {"action": "chem/descriptors", "auth": "是", "desc": "分子式、分子量、LogP 等描述符"},
]

ERROR_CODES: List[Dict[str, str]] = [
    {"code": "401 UNAUTHORIZED", "desc": "缺少或无效 API Key（本地直连 /v1 必须携带；共享算力节点用节点令牌，见认证说明）"},
    {"code": "403 KEY_DISABLED", "desc": "API Key 已停用"},
    {"code": "402 INSUFFICIENT_CREDITS", "desc": "Key 积分余额不足（仅当模型侧管理后台开启「Key 积分」时生效）：余额为 0 或低于单次扣分，请在管理后台「Key 管理」为该 Key 充值后再调用"},
    {"code": "429 QUOTA_EXCEEDED", "desc": "该 Key 今日配额已用尽"},
    {"code": "429 RATE_LIMITED / CONCURRENCY_LIMITED", "desc": "单 Key 每分钟频率或并发作业数超限"},
    {"code": "400 BAD_MODE / BAD_PARAM / MISSING_SMILES", "desc": "参数不合法或缺少必填项"},
    {"code": "400 MODEL_KIND_MISMATCH", "desc": "正向/逆向模型用错模式"},
    {"code": "403 MODEL_NOT_READY", "desc": "模型未启动且不满足懒加载条件：懒加载关闭，或该模型未安装 / 硬件不可运行 / 有同模型作业正在执行"},
    {"code": "403 MODEL_SWITCH_DISABLED", "desc": "未开启「允许调用方按 model 参数选择模型」时指定了非默认模型"},
    {"code": "503 NO_READY_MODEL", "desc": "当前没有任何可调用模型（懒加载关闭且无已加载模型，或所有已安装模型均不可运行）"},
    {"code": "503 FORWARD_NOT_READY", "desc": "独立正向模型未就绪（懒加载关闭且未加载）"},
    {"code": "503 MODEL_LOAD_FAILED", "desc": "懒加载时模型启动失败或超时"},
    {"code": "422 VALIDATION_ERROR", "desc": "请求体结构不符合校验规则"},
    {"code": "503 JOB_FAILED / RETROSIN_INFER_UNAVAILABLE", "desc": "作业执行失败或上游不可达"},
    {"code": "504 TIMEOUT", "desc": "同步请求等待超时，作业已取消"},
]

# 管理后台「API 使用文档」顶部摘要：一句话讲清，详细规则按需展开（见 auth.rules）
AUTH_NOTE = "本地调用需带 API Key；共享算力节点用自动签发的节点令牌，不需要 API Key。"
AUTH_RULES = [
    "本地调用需带 Authorization: Bearer <API Key> 或 X-API-Key，在「Key 管理」创建与停用。",
    "共享算力用自动签发的节点令牌（nsk_ / nsk_anon_）领取任务并上报，不占 Key 配额。",
    "Key 积分（可选）仅本地 Key 计费，余额为 0 拒绝调用（402）；云端积分不互通，调试 / 社区任务不计费。",
]



def _params_for(mode: str) -> List[Dict[str, Any]]:
    desc_map = PARAM_DESC.get(mode, {})
    out: List[Dict[str, Any]] = []
    for name, spec in MODE_SCHEMAS[mode].items():
        out.append(
            {
                "name": name,
                "type": spec.get("type", "str"),
                "required": bool(spec.get("required")),
                "default": spec.get("default"),
                "min": spec.get("min"),
                "max": spec.get("max"),
                "enum": list(spec["enum"]) if spec.get("enum") else None,
                "desc": desc_map.get(name, ""),
            }
        )
    return out


def build_docs(base_url: str, snippets: Dict[str, str] | None = None, access_info: Dict[str, Any] | None = None) -> Dict[str, Any]:
    mgr = model_manager.manager
    default = access_policy.assigned_model()
    states = {s.spec.key: s.state for s in mgr.slots.values()}
    rec = hardware.recommendations(state_by_key=states)
    rec_by_key = {it["key"]: it for it in rec["models"]}
    status_by_key = {it["key"]: it for it in mgr.status_list()}
    reverse_keys = catalog.reverse_keys()

    models: List[Dict[str, Any]] = []
    for spec in (*catalog.REVERSE_MODELS, catalog.FORWARD_MODEL):
        st = status_by_key.get(spec.key, {})
        hw = rec_by_key.get(spec.key, {})
        is_reverse = spec.tier == "reverse"
        models.append(
            {
                "key": spec.key,
                "label": spec.label,
                "desc": spec.desc,
                "tier": spec.tier,
                "dirname": spec.dirname,
                "est_memory_gb": spec.est_memory_gb,
                "est_vram_gb": spec.est_vram_gb,
                "est_load_s": spec.est_load_s,
                "capability": spec.capability,
                "installed": bool(catalog.is_installed(spec)),
                "state": st.get("state"),
                "load_seconds": st.get("load_seconds"),
                "is_default": spec.key == default,
                "modes": ["predict", "search"] if is_reverse else ["forward", "feasibility"],
                "cli_supported": is_reverse,
                "can_run_now": bool(hw.get("can_run_now")),
                "can_run_idle": bool(hw.get("can_run_idle")),
                "lazy_loadable": bool(hw.get("can_run_idle")) and st.get("state") != "ready" and st.get("state") not in ("loading", "failed", "unloading"),
                "hardware_reason": hw.get("reason", ""),
                "recommended": spec.key == rec.get("recommended_primary"),
            }
        )

    modes = []
    for meta in MODE_META:
        item = dict(meta)
        item["params"] = _params_for(meta["mode"])
        modes.append(item)

    dev = rec["device"]
    cpu = dev.get("cpu") or {}
    mem = dev.get("memory") or {}
    gpu = dev.get("gpu") or {}
    device_summary = " · ".join(
        p
        for p in [
            f"{cpu.get('model', 'CPU')}（{cpu.get('cores', '?')} 核）" if cpu else "",
            f"内存 {mem.get('total_gb', '?')} GB（可用 {mem.get('available_gb', '?')} GB）" if mem else "",
            f"{gpu.get('name', 'GPU')} · 显存 {dev.get('gpu_vram_total_gb', '?')} GB" if gpu else "",
        ]
        if p
    )

    return {
        "ok": True,
        "service": "RetroSyn Infer",
        "version": config.VERSION,
        "protocol": "RSIP v1",
        "base_url": base_url,
        "endpoint_url": base_url,
        "v1_url": base_url,
        "access_urls": (access_info or {}).get("urls") or [],
        "lan_urls": (access_info or {}).get("lan_urls") or [],
        "listen_host": (access_info or {}).get("listen_host") or "",
        "lan_enabled": bool((access_info or {}).get("lan_enabled")),
        "actions": UNIFIED_ACTIONS,
        "device_summary": device_summary,
        "auth": {
            "required": bool(runtime_config.get("api_key_required")),
            "header": "Authorization: Bearer <API Key>",
            "alt_header": "X-API-Key: <API Key>",
            "key_credit": {
                "enabled": bool(runtime_config.get("key_credit_enabled")),
                "cost": int(runtime_config.get("key_credit_cost") or 0),
                "unit": "积分/次",
                "note": "仅开启「积分限制」的本地 Key 生效，与云端积分不互通",
            },
            "note": AUTH_NOTE,
            "rules": AUTH_RULES,
            "provider_note": "节点令牌自动签发，无需本地 API Key",
        },
        "default_model": default,
        "allow_model_switch": access_policy.allow_switch(),
        "lazy_load": access_policy.lazy_enabled(),
        "idle_unload_s": int(runtime_config.get("idle_unload_s") or 0),
        "available_models": access_policy.local_models(),
        "lazy_models": access_policy.lazy_models(),
        "callable_models": access_policy.callable_models(),
        "device": rec["device"],
        "models": models,
        "modes": modes,
        "endpoints": UNIFIED_ACTIONS,
        "envelope": {
            "sync": {
                "ok": "bool，是否成功",
                "mode": "predict | search | feasibility | forward",
                "model": "实际执行模型 key",
                "job_id": "作业 ID",
                "elapsed_ms": "总耗时（毫秒）",
                "call_ms": "调用耗时（毫秒）",
                "queue_ms": "排队耗时（毫秒）",
                "load_seconds": "该模型最近一次加载耗时（秒，0 表示已常驻）",
                "result": "按 mode 区分的结果对象，见下方各模式返回格式",
            },
            "async_submit": {"ok": True, "job_id": "str", "status": "queued | running", "model": "str", "kind": "str"},
            "job_snapshot": {
                "job_id": "str",
                "kind": "str",
                "status": "queued | running | done | failed | cancelled",
                "model": "str",
                "progress": "{phase, percent, elapsed_s, ...}",
                "logs": "最近 30 条日志",
                "result": "同同步信封的 result",
                "error": "错误文本或 null",
                "error_code": "错误码或 null",
                "duration_ms": "执行耗时（毫秒）",
                "load_seconds": "模型加载耗时（秒）",
            },
        },
        "error_codes": ERROR_CODES,
        "upstream_param_map": UPSTREAM_PARAM_MAP,
        "cli_notes": [
            # 界面不展示服务器地址：文档里的接口处统一用占位符，客户端复制时再替换为当前地址
            "所有 preset 共用同一个 POST {base_url}/ 接口（action=infer），同一个常驻 worker 进程与同一份已加载模型，无需启动/卸载任何东西，秒级出结果。",
            "preset=fast（默认）与上游 core/retrochimera/cli/run_search.py 等价：retro_star + constant（ConstantNodeEvaluator(0.0)）+ prevent_repeat_mol_in_trees=true，底层同为 RetroStarSearch.run_from_mol + iter_routes_time_order。",
            "preset=balanced 使用 complexity 启发式；broad 切 BFS；verified 在 fast 基础上启用独立正向模型过滤。也可直接用 algorithm / value_fn / and_node_cost_fn_class / limit_iterations 等细粒度参数覆盖预设。",
            "preset=mcts 对应上游 SearchAlgorithmClass.mcts（MolSetMCTS + MolSetGraph）：节点是「待分解分子集合」，反应挂在有向边上，按 P-UCB 逐条模拟展开；路线提取已适配 MolSetGraph，沿 root→叶的边依次还原反应步骤。",
            "preset=pdvn 对应上游 SearchAlgorithmClass.pdvn（PDVN_MCTS + AndOrGraph）：维护可合成性与成本双价值，c_dead 控制死胡同惩罚；两者均用 ReactionModelProbPolicy 复用已加载逆向模型，无需额外训练权重，且当前固定关闭正向过滤。",
            "模型服务只提供算力：默认不落盘任何用户文件，上游等价统计（rxn_model_calls_used / num_nodes_in_final_tree / soln_time_wallclock / soln_time_rxn_model_calls）直接在 result.stats 返回；仅管理员在 Web「设置」开启「保留 CLI 图文件」才写 stats.json / graph.pkl，并由 retention 按 TTL 自动清理。",
            "search_backend=cli 与 resident 保留为旧别名（分别映射 preset=fast / balanced），不影响历史调用。",
            "如需完全原样执行上游 CLI 进程（例如复现官方脚本日志/可视化），可手工运行 python -m app.workers.cli_search_runner；日常 API 调用不需要。",
        ],
        "snippets": snippets or {},
    }


def get_docs(request) -> Dict[str, Any]:
    from app.api.routes.admin import access

    # 不返回任何真实服务器地址：统一用占位符，前端展示/复制时再按当前访问来源注入
    info = access(request)
    net = {
        "urls": info.get("access_urls") or [],
        "lan_urls": info.get("lan_urls") or [],
        "listen_host": info.get("listen_host") or "",
        "lan_enabled": bool(info.get("lan_enabled")),
    }
    return build_docs("{base_url}", info.get("snippets") or {}, net)
