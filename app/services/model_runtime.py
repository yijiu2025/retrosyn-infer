# -*- coding: utf-8 -*-
"""模型运行时 —— 与 Web 框架无关的纯逻辑（模型定义 + 推理 + 搜索）。

为什么单独一个模块
------------------
模型现在跑在**独立常驻服务**里（`web/model_server.py`，默认 127.0.0.1:8001），
API 服务（`web/app.py`）只通过 HTTP 转接，自己**不再加载模型**。

于是有两份代码都要用到「模型怎么找、怎么加载、怎么推理、怎么搜索」：

    model_server.py  →  真正加载 + 执行
    app.py           →  只读模型清单（给 /api/models 那张状态矩阵）

🔴 所以本模块**绝不能有 Flask 副作用**（不建 app、不注册路由、不起线程）：
   `model_server.py` 要在**单线程阶段** import 它并加载模型，才能安全 spawn
   规则子进程 —— 一旦顶部顺带建了 Flask / 起了线程，Windows 的 spawn 就会死锁
   （这是本项目最贵的一个坑，见 app.py 顶部与 model_server.py 的注释）。

🔴 也绝不能 import app.py：那会把 Flask app、jobhub、llm 全拖进来，子进程
   re-import 时重复执行一遍。
"""
from __future__ import annotations

import math
import os
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
PARENT = os.path.dirname(os.path.dirname(_HERE))  # model-backend 根

# --- 上游源码（core/）挂载兜底 ---------------------------------------------
# 与 app.py 同一套逻辑：正常已 `pip install -e core`，这里再兜一层，
# 避免换机器时只报一句 ModuleNotFoundError 看不出缘由。
_CORE_DIR = os.path.join(PARENT, "core")
if os.path.isdir(_CORE_DIR) and _CORE_DIR not in sys.path:
    sys.path.append(_CORE_DIR)


# --------------------------------------------------------------------------
# 模型目录：**默认按相对位置推导，可用环境变量覆盖**
# --------------------------------------------------------------------------
# 🔴 曾经写死 `F:\retrochimera\models\...` ⇒ 换台机器/换盘符就直接崩，
#    而且报错是"找不到模型文件"，看不出是路径问题。
#    现在的解析顺序（先到先用）：
#      ① 环境变量 RETRO_MODELS_DIR      （整个模型根目录，推荐：换机只改这一处）
#      ② 各模型单独的 RETRO_MODEL_<KEY> （只想挪某一个时用）
#      ③ <仓库根>/models/<key>           （默认：web/ 的上一层）
def models_root() -> str:
    """模型根目录。"""
    return os.environ.get("RETROSIN_MODELS_DIR") or os.path.join(PARENT, "models")


def model_path(env_key: str, dirname: str) -> str:
    """单个模型的目录：环境变量优先，否则 <模型根>/<dirname>。"""
    return os.environ.get(env_key) or os.path.join(models_root(), dirname)


#: 可用模型表。新增模型只需在这里加一条 + 把目录放进 models/。
#:
#: `figshare_file` 是官方 checkpoint 的 figshare **文件 id**（不是文章 id）——
#: `scripts/download_model.py` 靠它一条命令把缺失的模型拉下来（可断点续传）。
#: 三个官方 checkpoint 分别挂在文章 30591107 / 30601718 / 30597563 下。
MODELS = {
    "pistachio": {
        "path": model_path("RETRO_MODEL_PISTACHIO", "retrochimera_pistachio"),
        "label": "Pistachio（主推，性能最强）",
        "figshare_file": 59468882,
        "zip_bytes": 4213968927,
    },
    "uspto50k": {
        "path": model_path("RETRO_MODEL_USPTO50K", "retrochimera_uspto50k"),
        "label": "USPTO-50K（基准模型，较弱）",
        "figshare_file": 59511926,
        "zip_bytes": 284852815,
    },
    # 🔴 USPTO-FULL 与 Pistachio 同族（都是 USPTO 全量训练），但**模板库小得多**，
    #    所以比 Pistachio 弱、比 USPTO-50K 强，介于两者之间。checkpoint 压缩包
    #    4.6 GB（解压后 ~4.6 GB，含 template_classification + template_localization
    #    两个子模型），本机 models/ 里默认没有 —— 用 scripts/download_model.py 拉。
    "uspto_full": {
        "path": model_path("RETRO_MODEL_USPTO_FULL", "retrochimera_uspto_full"),
        "label": "USPTO-FULL（全量 USPTO，中等）",
        "figshare_file": 59494598,
        "zip_bytes": 4607889148,
    },
}

#: 正向模型表 —— **不参与逆合成搜索的模型选择**，它只给「可行性过滤」当一个判别器：
#: 把逆向模型给出的每条候选反应，交给正向模型算「这些前体真能生成该产物吗」，
#: 不在 top-k 里的候选直接扔掉（syntheseus 的 ForwardReactionFilterModel）。
#:
#: 🔴 为什么单独一张表、不塞进 MODELS：MODELS 里每一行都是「可以当搜索主模型」的
#:    逆向模型，前端那张状态矩阵会把它渲染成一格可选的"预测模型"。正向模型不是
#:    可选项而是**附件**，混进去就会出现「选中 ForwardChimera 去跑逆合成」这种
#:    必然失败的组合。
FORWARD_MODELS = {
    "forward_pistachio": {
        "path": model_path("RETRO_MODEL_FORWARD", "forwardchimera_denovo_pistachio"),
        "label": "ForwardChimera（Pistachio 预训练）",
        # 该 checkpoint 只有一个 835 MB 的压缩包，里面是 smiles_transformer 的
        # combined.ckpt + vocab.txt（目录结构与逆向的 SmilesTransformerModel 同构）。
        "figshare_file": 66654872,
        "zip_bytes": 835317085,
    },
}


def _pick_key(env_name: str, table: dict, default: str) -> str:
    """解析「预加载哪个」：环境变量优先，`none/0/false/off` 表示不预加载。

    🔴 `"none"` 这类字面值必须在这里就解析成空串：从前 model_server 直接用
       `os.environ.get()`，于是 `RETRO_PRELOAD=none` 被当成模型名传下去 →
       「未知模型: none」。
    """
    key = str(os.environ.get(env_name, default)).strip()
    if key.lower() in ("", "none", "0", "false", "off"):
        return ""
    return key if key in table else default


#: 默认预加载哪个逆向模型（可用 RETRO_PRELOAD 覆盖；none/0/false 表示不预加载）
def default_model_key() -> str:
    return _pick_key("RETROSIN_PRELOAD", MODELS, os.environ.get("RETROSIN_DEFAULT_MODEL", "uspto50k"))


#: 默认加载哪个正向模型。🔴 **默认不预加载**（空串）：它只服务于一个可选开关，
#: 而每次加载都要额外吃约 1 GB 内存 —— 没打算用可行性过滤的人不该替它买单。
#: 想让它一启动就绪：`set RETRO_PRELOAD_FORWARD=forward_pistachio`。
def default_forward_key() -> str:
    return _pick_key("RETRO_PRELOAD_FORWARD", FORWARD_MODELS, "")


def forward_models_catalog() -> list:
    """正向模型的静态清单（不触发加载），形状与 models_catalog() 一致。"""
    out = []
    for key, info in FORWARD_MODELS.items():
        path = info["path"]
        exists = os.path.isdir(path) and bool(os.listdir(path))
        out.append(
            {
                "key": key,
                "label": info["label"],
                "path": path,
                "exists": exists,
                "size_bytes": dir_size_bytes(path) if exists else 0,
            }
        )
    return out


def dir_size_bytes(path: str) -> int:
    """目录总大小（用于状态矩阵里显示模型体积）。失败返回 0。"""
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
    except OSError:
        pass
    return total


def models_catalog() -> list:
    """静态清单（不触发加载）：每个模型是否存在、多大、路径在哪。

    这是「状态矩阵」的**静态半边**；动态半边（加载到哪一步了）由
    `ModelHost.status()` 与模型服务的 state 文件提供。
    """
    out = []
    for key, info in MODELS.items():
        path = info["path"]
        exists = os.path.isdir(path) and bool(os.listdir(path))
        out.append(
            {
                "key": key,
                "label": info["label"],
                "path": path,
                "exists": exists,
                "size_bytes": dir_size_bytes(path) if exists else 0,
            }
        )
    return out


# --------------------------------------------------------------------------
# 纯算子：分子规范化 / 库存判定 / 价值函数
# --------------------------------------------------------------------------
_canon_cache: dict = {}


def canon_smiles(smi):
    """把 SMILES 规范化成 RDKit canonical 形式；无法解析返回 None。

    为什么必须规范化：搜索过程中模型返回的分子写法，和用户手工输入/从
    ChemDraw 复制的写法经常不同（原子顺序、等价分支的书写顺序都可能不一样），
    直接做字符串比较会导致「指定的起始物料」几乎永远匹配不上，白名单形同虚设。
    """
    if not smi:
        return None
    if smi in _canon_cache:
        return _canon_cache[smi]
    try:
        from rdkit import Chem

        mol = Chem.MolFromSmiles(smi)
        result = Chem.MolToSmiles(mol) if mol is not None else None
    except Exception:  # noqa: BLE001
        result = None
    _canon_cache[smi] = result
    return result


def make_inventory(max_heavy_atoms=10, purchasable=None):
    """构造分子库存判定器。

    max_heavy_atoms: 重原子数不超过该值的分子视为「可购买」。
    purchasable:     额外指定的可购买分子 SMILES 列表。命中即视为可购买
                     （搜索**不再往下拆它**），与上面的重原子规则是「或」关系。
                     比较用 canonical SMILES，因此写法不同也能正确匹配。
    """
    from rdkit import Chem
    from syntheseus.search.mol_inventory import BaseMolInventory

    extra = {c for c in (canon_smiles(s) for s in (purchasable or [])) if c}

    class HeuristicInventory(BaseMolInventory):
        def is_purchasable(self, mol) -> bool:
            if extra:
                canon = canon_smiles(mol.smiles)
                if canon is not None and canon in extra:
                    return True
            try:
                m = Chem.MolFromSmiles(mol.smiles)
                return m is not None and m.GetNumHeavyAtoms() <= max_heavy_atoms
            except Exception:  # noqa: BLE001
                return False

    return HeuristicInventory()


def make_value_function(kind, inventory, max_heavy_atoms):
    """构造 Retro* 的 value function：估计「从该分子出发还需要几步」。

    - "constant"   : 恒为 0。这是 syntheseus 的最简默认值，效果等于关闭启发式
                     引导，搜索退化为纯粹按反应概率（-logP）做 best-first。
    - "complexity" : 按重原子数估计剩余步数——分子越大，通常越需要多拆几步。
                     搜索因此会优先处理「已经接近可购买」的分支，在预算有限时
                     更容易把某一条分支一路走通，而不是把预算平摊在所有分支上。

    该值是「代价估计」，越大表示越不值得优先扩展。启发式以 1 步为下界
    （任何不可购买的分子至少还要 1 步），不会低估，因此不会牺牲找到可行路线的能力。
    """
    from syntheseus.search.node_evaluation.common import ConstantNodeEvaluator

    if kind != "complexity":
        return ConstantNodeEvaluator(0.0)

    from rdkit import Chem
    from syntheseus.search.graph.and_or import OrNode
    from syntheseus.search.node_evaluation.base import NoCacheNodeEvaluator

    atoms_per_step = 5.0  # 每多 5 个重原子，估计多需要 1 步

    class ComplexityValueFunction(NoCacheNodeEvaluator[OrNode]):
        def _evaluate_nodes(self, nodes, graph=None):
            values = []
            for node in nodes:
                mol = getattr(node, "mol", None)
                if mol is None:
                    values.append(0.0)
                    continue
                try:
                    if inventory.is_purchasable(mol):
                        values.append(0.0)
                        continue
                    rd_mol = Chem.MolFromSmiles(mol.smiles)
                    n_atoms = (
                        rd_mol.GetNumHeavyAtoms() if rd_mol is not None else max_heavy_atoms
                    )
                except Exception:  # noqa: BLE001
                    values.append(1.0)
                    continue
                values.append(1.0 + max(0, n_atoms - max_heavy_atoms) / atoms_per_step)
            return values

    return ComplexityValueFunction()


def wrap_with_forward_filter(backward_model, forward_model, top_k: int = 5):
    """把逆向模型包一层「正向可行性过滤」，供搜索使用。

    机制（syntheseus 自带，不是自研）：逆向模型每吐出一条候选反应，就用正向模型
    「这些前体 → 目标产物」再预测一次；只有当产物命中了正向模型 top-k 的输出，
    这条候选才被保留。目的是砍掉**幻觉前体** —— 逆向模型（尤其是样板库小的）经常
    给出化学上根本走不通的前体组合，它们会白白吃掉搜索预算、把树撑歪。

    返回的包装对象是一个 `BackwardReactionModel`，可以直接交给 RetroStarSearch；
    它还额外暴露 `acceptance_rate`（通过率），用来回答「过滤到底滤掉了多少」。

    🔴 两条必须知道的语义：
    ① 构造这个包装对象会**顺带 `backward_model.reset()`**（syntheseus 的
       `FilteredBackwardReactionModel.reset` 就是这么写的）。所以调用方**必须**
       在构造完成之后再去读 `num_calls()` 作为预算基线 —— 反过来读到的会是
       构造前的旧计数，预算立刻算错。
    ② `num_calls()` 是包装层自己的计数，与底层逆向模型各算各的。预算基线取
       **真正交给搜索器的那个对象**（`run_retro_search` 里就是 `search_model`），
       这样开不开过滤都是同一套语义。
    """
    if forward_model is None:
        raise RuntimeError(
            "可行性过滤需要一个正向模型作判据，但当前没有加载独立的正向模型。"
            "请在管理后台「正向模型」卡片点「加载」，并确认 RETROSIN_FORWARD_PORT 已指向该进程。"
        )
    from syntheseus.reaction_prediction.filters.forward import ForwardReactionFilterModel
    from syntheseus.reaction_prediction.filters.wrapper import FilteredBackwardReactionModel

    batch = int(os.environ.get("RETROSIN_FORWARD_FILTER_BATCH", "8") or 8)

    class _ChunkedForwardFilter(ForwardReactionFilterModel):
        """把 ForwardReactionFilterModel 的整批前向校验拆成小批。

        🔴 为什么必须拆：syntheseus 原版 `_get_acceptance` 把当次所有候选反应
           **一次性** 丢给正向模型。一次搜索里逆向模型一次能吐 50+ 条候选，
           正向模型内部 augmentation=10 × beam=20，等于同时解码上千条序列，
           单次调用在 12GB 卡上就要 20GB+ 显存 ⇒ 直接 OOM（且 try/except 拦不住
           里的 CUDA 分配失败，整个请求 500）。按 8 条一批拆开后，实测峰值约
           4GB（uspto50k + 正向模型同时常驻），结果与一次性校验一致（只是
           批内多了几次小 kernel，耗时可控）。
        """

        def _get_acceptance(self, reactions):
            chunk_size = max(1, batch)
            accepted = []
            for i in range(0, len(reactions), chunk_size):
                chunk = reactions[i : i + chunk_size]
                preds = self.forward_model(
                    [rxn.reactants for rxn in chunk], num_results=self.top_k
                )
                accepted.extend(
                    any(rxn.product in pred.products for pred in plist)
                    for rxn, plist in zip(chunk, preds)
                )
            return accepted

    return FilteredBackwardReactionModel(
        backward_model=backward_model,
        filter_models={
            "forward": _ChunkedForwardFilter(forward_model=forward_model, top_k=int(top_k))
        },
    )


# --------------------------------------------------------------------------
# 搜索算法注册表
# --------------------------------------------------------------------------
# 🔴 只登记**不需要任何额外训练产物**就能跑的算法 —— 也就是客户端换个下拉就能切。
#    MCTS / PDVN-MCTS 使用上游默认 policy=ReactionModelProbPolicy（直接复用已加载的
#    逆向模型给候选打分，不需要 PDVN 策略权重文件），因此同样可以零额外产物运行。
#    key -> (展示名, 一句话说明)。后端在这里做**唯一**的合法性判定，
#    非法值一律退回默认算法（`run_retro_search` 里的 `if algorithm not in ...`）。
SEARCH_ALGORITHMS = {
    "retro_star": ("Retro*", "最佳优先：按「剩余步数估计 + 反应代价」挑最有望的节点先展开（AndOrGraph）"),
    "bfs": ("广度优先 BFS", "逐层铺开：不做取舍，覆盖最全，但调用预算吃得很凶（AndOrGraph）"),
    "mcts": ("蒙特卡洛树 MCTS", "P-UCB 平衡探索与利用，按「分子集合」逐条模拟展开（MolSetGraph）"),
    "pdvn": ("PDVN-MCTS", "双价值（可合成性 + 成本）+ 死胡同惩罚的 AND/OR 树搜索（AndOrGraph）"),
}
DEFAULT_SEARCH_ALGORITHM = "retro_star"

# 搜索预设：面向普通用户的一键档位；显式传入的同名字段优先级更高。
# "fast" 与上游 core/retrochimera/cli/run_search.py 默认配置等价。
SEARCH_PRESETS = {
    "fast": {
        "algorithm": "retro_star",
        "value_fn": "constant",
        "prevent_repeat_mol_in_trees": True,
        "and_node_cost_fn_class": "ReactionModelLogProbCost",
    },
    "balanced": {
        "algorithm": "retro_star",
        "value_fn": "complexity",
        "prevent_repeat_mol_in_trees": False,
        "and_node_cost_fn_class": "ReactionModelLogProbCost",
    },
    "broad": {
        "algorithm": "bfs",
        "value_fn": "complexity",
        "prevent_repeat_mol_in_trees": False,
        "and_node_cost_fn_class": "ReactionModelLogProbCost",
    },
    "verified": {
        "algorithm": "retro_star",
        "value_fn": "constant",
        "use_forward_filter": True,
        "prevent_repeat_mol_in_trees": True,
        "and_node_cost_fn_class": "ReactionModelLogProbCost",
    },
    # 与上游 syntheseus/cli/search.py 的 MCTSConfig / PDVNConfig 默认值对齐
    "mcts": {
        "algorithm": "mcts",
        "value_fn": "constant",
        "use_forward_filter": False,
        "prevent_repeat_mol_in_trees": True,
        "mcts_bound_constant": 1.0,
        "mcts_bound_function": "pucb_bound",
        "mcts_min_num_visit_to_expand": 1,
        "mcts_reward_function_class": "HasSolutionValueFunction",
        "mcts_policy_class": "ReactionModelProbPolicy",
        "mcts_value_constant": 0.5,
    },
    "pdvn": {
        "algorithm": "pdvn",
        "value_fn": "constant",
        "use_forward_filter": False,
        "prevent_repeat_mol_in_trees": True,
        "pdvn_c_dead": 5.0,
        "pdvn_bound_constant": 100.0,
        "pdvn_bound_function": "pucb_bound",
        "pdvn_value_syn_constant": 0.5,
        "pdvn_value_cost_constant": 0.0,
        "pdvn_and_cost_constant": 0.1,
    },
}
DEFAULT_SEARCH_PRESET = "fast"

# run_retro_search 的基线默认值，保证 resolve 后的参数字典键完整
BASE_SEARCH_DEFAULTS = {
    "algorithm": "retro_star",
    "value_fn": "complexity",
    "use_forward_filter": False,
    "prevent_repeat_mol_in_trees": False,
    "and_node_cost_fn_class": "ReactionModelLogProbCost",
    "stop_on_first_solution": False,
    "expand_purchasable_target": False,
    "remove_stereo_from_targets": False,
    "canonicalize_inventory": False,
    "limit_iterations": 1_000_000,
    "limit_graph_nodes": 100_000_000,
    "mcts_bound_constant": 1.0,
    "mcts_bound_function": "pucb_bound",
    "mcts_min_num_visit_to_expand": 1,
    "mcts_reward_function_class": "HasSolutionValueFunction",
    "mcts_policy_class": "ReactionModelProbPolicy",
    "mcts_value_constant": 0.5,
    "pdvn_c_dead": 5.0,
    "pdvn_bound_constant": 100.0,
    "pdvn_bound_function": "pucb_bound",
    "pdvn_value_syn_constant": 0.5,
    "pdvn_value_cost_constant": 0.0,
    "pdvn_and_cost_constant": 0.1,
}

# AND 节点代价函数白名单（对应上游 and_node_cost_fn_class）
AND_NODE_COST_FNS = ("ReactionModelLogProbCost", "ConstantNodeEvaluator")
MCTS_BOUND_FNS = ("pucb_bound", "uct_bound")
MCTS_REWARD_FNS = ("HasSolutionValueFunction", "ConstantNodeEvaluator")
MCTS_POLICY_FNS = ("ReactionModelProbPolicy",)


ALGORITHM_TO_PRESET = {"bfs": "broad", "mcts": "mcts", "pdvn": "pdvn"}


def resolve_search_params(params: dict) -> tuple[dict, str]:
    """把 `preset` / 遗留 `search_backend` 展开成具体搜索参数。

    - search_backend="cli" 兼容映射为 preset="fast"（同源同进程，不再有引擎分叉）
    - 显式 algorithm 与 preset 冲突时切换到算法对应的预设，保证回显一致
    - 显式传入的字段覆盖 preset 默认值
    """
    src = dict(params or {})
    preset = str(src.get("preset") or "").strip().lower()
    explicit_alg = str(src.get("algorithm") or "").strip().lower()
    if explicit_alg not in SEARCH_ALGORITHMS:
        explicit_alg = ""
    if preset not in SEARCH_PRESETS:
        backend = str(src.get("search_backend") or "").strip().lower()
        if explicit_alg in ALGORITHM_TO_PRESET:
            preset = ALGORITHM_TO_PRESET[explicit_alg]
        elif backend == "cli":
            preset = "fast"
        elif backend == "resident" and "value_fn" not in src and "algorithm" not in src:
            preset = "balanced"
        else:
            preset = DEFAULT_SEARCH_PRESET
    elif explicit_alg in ALGORITHM_TO_PRESET and SEARCH_PRESETS[preset]["algorithm"] != explicit_alg:
        preset = ALGORITHM_TO_PRESET[explicit_alg]
    defaults = dict(BASE_SEARCH_DEFAULTS)
    defaults.update(SEARCH_PRESETS[preset])
    defaults.update({k: v for k, v in src.items() if v is not None and k != "preset"})
    return defaults, preset


def _make_node_evaluator(class_name, *, constant=0.0, allowed=()):
    """按上游 `node_evaluation.common` 类名构造评估器（白名单，避免任意类实例化）。"""
    from syntheseus.search.node_evaluation import common as eval_common
    from syntheseus.search.utils.misc import lookup_by_name

    name = class_name if class_name in allowed else allowed[0]
    if name == "ConstantNodeEvaluator":
        return lookup_by_name(eval_common, name)(constant=float(constant))
    return lookup_by_name(eval_common, name)()


def _lookup_bound_function(class_name):
    """上游 MCTS 的 bound_function：pucb_bound / uct_bound。"""
    from syntheseus.search.algorithms.mcts import base as mcts_base
    from syntheseus.search.utils.misc import lookup_by_name

    name = class_name if class_name in MCTS_BOUND_FNS else "pucb_bound"
    return lookup_by_name(mcts_base, name)


def _build_searcher(algorithm, *, reaction_model, mol_inventory, value_fn,
                    max_heavy_atoms, and_node_cost_fn=None, options=None, **common):
    """按算法名构造搜索器。各算法**共用同一套** `SearchAlgorithm` 构造参数
    （`limit_reaction_model_calls` / `time_limit_s` / `max_expansion_depth` …），
    差别只在算法专属入参 —— 所以这里是一个 switch 而不是几条搜索流程。

    🔴 为什么必须分开构造、不能统一传 `value_function=...`：
        `SearchAlgorithm.__init__` 收的是 **kwargs 直通 `object.__init__`**，
        多传一个它不认识的 `value_function` 会直接 TypeError。专属参数分别来自
        `ValueFunctionMixin`（Retro*/MCTS）和 `BaseMCTS`（MCTS/PDVN）。
    """
    options = options or {}
    if algorithm == "bfs":
        from syntheseus.search.algorithms.breadth_first import AndOr_BreadthFirstSearch

        return AndOr_BreadthFirstSearch(
            reaction_model=reaction_model,
            mol_inventory=mol_inventory,
            **common,
        )

    if algorithm == "mcts":
        from syntheseus.search.algorithms.mcts.molset import MolSetMCTS
        from syntheseus.search.node_evaluation.common import ConstantNodeEvaluator

        # 上游 MCTSConfig 默认：value_function=ConstantNodeEvaluator(0.5)、
        # reward_function=HasSolutionValueFunction、policy=ReactionModelProbPolicy、
        # bound_function=pucb_bound、bound_constant=1.0。policy 直接复用逆向模型打分，
        # 不需要任何额外的 PDVN 策略权重文件。
        return MolSetMCTS(
            reaction_model=reaction_model,
            mol_inventory=mol_inventory,
            value_function=ConstantNodeEvaluator(float(options.get("mcts_value_constant", 0.5))),
            reward_function=_make_node_evaluator(
                options.get("mcts_reward_function_class", "HasSolutionValueFunction"),
                constant=1.0,
                allowed=MCTS_REWARD_FNS,
            ),
            policy=_make_node_evaluator(
                options.get("mcts_policy_class", "ReactionModelProbPolicy"),
                allowed=MCTS_POLICY_FNS,
            ),
            bound_function=_lookup_bound_function(options.get("mcts_bound_function", "pucb_bound")),
            bound_constant=float(options.get("mcts_bound_constant", 1.0)),
            min_num_visit_to_expand=max(1, int(options.get("mcts_min_num_visit_to_expand", 1))),
            **common,
        )

    if algorithm == "pdvn":
        from syntheseus.search.algorithms.pdvn import PDVN_MCTS
        from syntheseus.search.node_evaluation.common import ConstantNodeEvaluator

        # 上游 PDVNConfig 默认：双价值 ConstantNodeEvaluator(0.5)/(0.0)、
        # and_node_cost_fn=ConstantNodeEvaluator(0.1)、c_dead=5.0、
        # bound_constant=100.0、policy=ReactionModelProbPolicy。
        return PDVN_MCTS(
            reaction_model=reaction_model,
            mol_inventory=mol_inventory,
            c_dead=float(options.get("pdvn_c_dead", 5.0)),
            value_function_syn=ConstantNodeEvaluator(float(options.get("pdvn_value_syn_constant", 0.5))),
            value_function_cost=ConstantNodeEvaluator(float(options.get("pdvn_value_cost_constant", 0.0))),
            and_node_cost_fn=ConstantNodeEvaluator(float(options.get("pdvn_and_cost_constant", 0.1))),
            policy=_make_node_evaluator("ReactionModelProbPolicy", allowed=MCTS_POLICY_FNS),
            bound_function=_lookup_bound_function(options.get("pdvn_bound_function", "pucb_bound")),
            bound_constant=float(options.get("pdvn_bound_constant", 100.0)),
            **common,
        )

    from syntheseus.search.algorithms.best_first.retro_star import RetroStarSearch
    from syntheseus.search.node_evaluation.common import ReactionModelLogProbCost

    return RetroStarSearch(
        reaction_model=reaction_model,
        mol_inventory=mol_inventory,
        value_function=make_value_function(value_fn, mol_inventory, max_heavy_atoms),
        and_node_cost_fn=and_node_cost_fn or ReactionModelLogProbCost(),
        **common,
    )


def _reaction_step(rxn):
    """把单条 SingleProductReaction 转成前端统一的 step 形状。"""
    try:
        prob = rxn.metadata.get("probability")
    except Exception:  # noqa: BLE001
        prob = None
    reactants = sorted(m.smiles for m in rxn.reactants)
    return {
        "product": rxn.product.smiles,
        "reactants": reactants,
        "reactants_joined": ".".join(reactants),
        "probability": float(prob) if prob is not None else None,
    }


def _molset_route_steps(nodes, graph):
    """从 MolSetGraph 的一条已解路线（MolSetNode 集合）中按边顺序还原反应步骤。

    MolSetGraph 与 AndOrGraph 的核心区别：
      - AndOrGraph 的 AndNode 自带 `reaction` 属性，一条路线是 AndNode 集合；
      - MolSetGraph 的节点是「待分解分子集合」，反应挂在**有向边**上，每展开一步
        只从集合中挑一个产物替换成它的反应物，因此一条路线是从 root 到叶的
        线性节点链，步骤必须沿边 `graph.edges[cur, nxt]["reaction"]` 依次取出。
    """
    node_set = set(nodes)
    root = graph.root_node
    if root not in node_set:
        return []
    steps = []
    cur = root
    seen = {cur}
    while True:
        succ = [c for c in graph.successors(cur) if c in node_set and c not in seen]
        if len(succ) != 1:
            break
        nxt = succ[0]
        edge = graph._graph.get_edge_data(cur, nxt) or {}
        rxn = edge.get("reaction")
        if rxn is None:
            break
        steps.append(_reaction_step(rxn))
        seen.add(nxt)
        cur = nxt
    return steps


def extract_routes(graph, *, max_routes=5, required_materials=None):
    """从 syntheseus AndOrGraph / MolSetGraph 提取路线，统一输出形状。

    返回 (routes, starting_materials, filtered_out)。
    """
    from syntheseus.search.analysis.route_extraction import iter_routes_time_order
    from syntheseus.search.graph.and_or import AndNode
    from syntheseus.search.graph.molset import MolSetNode

    routes = []
    for nodes in iter_routes_time_order(graph, max_routes=max_routes):
        if any(isinstance(n, MolSetNode) for n in nodes):
            steps = _molset_route_steps(nodes, graph)
        else:
            steps = [_reaction_step(n.reaction) for n in nodes if isinstance(n, AndNode)]
        if steps:
            probs = [s["probability"] for s in steps if s["probability"] is not None]
            total = 1.0
            for p in probs:
                total *= p
            routes.append(
                {
                    "steps": steps,
                    "num_steps": len(steps),
                    "total_probability": total if probs else None,
                    "material_count": sum(
                        1
                        for s in steps
                        for r in s["reactants"]
                        if not any(r == t["product"] for t in steps)
                    ),
                }
            )

    # ---- 「路线必须包含指定原料」过滤 ----
    filtered_out = 0
    if required_materials:
        required_set = set(required_materials)
        kept = []
        for rt in routes:
            present = set()
            for step in rt["steps"]:
                present.add(step["product"])
                present.update(step["reactants"])
            present_canon = {c for c in (canon_smiles(x) for x in present) if c}
            if required_set.issubset(present_canon):
                kept.append(rt)
        filtered_out = len(routes) - len(kept)
        routes = kept

    # 按总概率降序
    routes.sort(key=lambda r: (r["total_probability"] is None, -(r["total_probability"] or 0)))

    # 路线里出现的所有分子（用于标注起始物料）
    all_products = {s["product"] for r in routes for s in r["steps"]}
    starting_materials = set()
    for r in routes:
        for s in r["steps"]:
            for react in s["reactants"]:
                if react not in all_products:
                    starting_materials.add(react)
    return routes, sorted(starting_materials), filtered_out


def _target_heavy_atom_count(smiles: str) -> int:
    """目标分子的重原子数（用于自适应库存阈值；解析失败返回 0）。"""
    try:
        from rdkit import Chem

        mol = Chem.MolFromSmiles(str(smiles or ""))
        if mol is not None:
            return int(mol.GetNumHeavyAtoms())
    except Exception:  # noqa: BLE001
        pass
    return 0


def auto_max_heavy_atoms(target_heavy_atoms: int) -> int:
    """按目标分子大小自适应「可购买原料」重原子阈值。

    - 小分子（≤20 重原子）：沿用上游默认的 10；
    - 更大的分子：取目标重原子数的 80%（上限 40）。

    为什么需要自适应：默认阈值 10 对 50 重原子的大分子（如 PROTAC 类）过于苛刻——
    模型最先预测出的前体往往仍有 30~50 个重原子，永远无法被判定为可购买原料，
    只能继续向下拆，在几秒~几百秒的预算内几乎必然 0 路线。提高阈值后，几十个
    重原子的关键中间体可作为路线终点，能稳定搜出 1~3 步路线，再用这些中间体
    继续分段搜索即可。显式传入 `max_heavy_atoms`（1~40）仍然优先，不启用自适应。
    """
    try:
        h = int(target_heavy_atoms or 0)
    except (TypeError, ValueError):
        h = 0
    if h <= 20:
        return 10
    return max(10, min(40, int(round(h * 0.8))))


def diagnose_empty_search(
    *,
    target_heavy_atoms: int,
    max_heavy_atoms: int,
    max_heavy_atoms_source: str,
    max_calls: int,
    calls_used: int,
    time_limit: float,
    search_s: float,
    max_depth: int,
    stats: Optional[dict] = None,
    filtered_out: int = 0,
) -> dict:
    """0 条路线时给出可操作的原因诊断与参数推荐（不会空手而归）。"""
    stats = stats or {}
    H = int(target_heavy_atoms or 0)
    calls_used = int(calls_used or 0)
    max_calls = int(max_calls or 0)
    time_limit = float(time_limit or 0.0)
    search_s = float(search_s or 0.0)
    max_depth = int(max_depth or 0)
    max_heavy_atoms = int(max_heavy_atoms or 0)
    auto_heavy = auto_max_heavy_atoms(H)
    reasons: list[dict] = []
    suggestions: list[str] = []
    rec: dict = {}

    def add_reason(code: str, text: str) -> None:
        reasons.append({"code": code, "text": text})

    if int(filtered_out or 0) > 0:
        add_reason(
            "required_materials",
            f"搜索找到了路线，但被「必需原料」条件过滤掉了 {int(filtered_out)} 条",
        )
        suggestions.append("放宽或清空 required_materials 后重试")

    time_hit = time_limit > 0 and search_s >= max(1.0, time_limit - 1.0)
    calls_hit = max_calls > 0 and calls_used >= max_calls - 1
    inventory_tight = H > 0 and max_heavy_atoms < auto_heavy

    if time_hit:
        add_reason(
            "time_limit",
            f"已达到时间上限（{time_limit:g} 秒，实际搜索 {search_s:.1f} 秒），"
            f"期间只完成了 {calls_used} 次模型调用（上限 {max_calls} 次）",
        )
        if time_limit >= 180:
            new_time = min(600, max(180, int(round(time_limit * 2))))
        else:
            new_time = 180
        if new_time > time_limit:
            rec["time_limit"] = float(new_time)
            suggestions.append(f"把时间上限提高到 {new_time} 秒")
    if calls_hit:
        add_reason("call_limit", f"已达到模型调用上限（{calls_used}/{max_calls} 次）")
        new_calls = min(400, max(100, max_calls * 2))
        rec["max_calls"] = int(new_calls)
        suggestions.append(f"把调用上限提高到 {new_calls} 次")
    if inventory_tight:
        add_reason(
            "inventory_too_small",
            f"目标分子有 {H} 个重原子，而「原料重原子上限」只有 {max_heavy_atoms}："
            f"模型预测出的较大前体（通常仍有几十个重原子）都无法被当作可购买原料，"
            f"搜索只能继续向下拆分，预算内很难走到 ≤{max_heavy_atoms} 重原子的终点",
        )
        rec["max_heavy_atoms"] = int(auto_heavy)
        suggestions.append(
            f"把原料重原子上限提高到 {auto_heavy}（按目标大小自动推荐），"
            f"允许几十个重原子的关键中间体作为原料"
        )
        if H >= 21 and max_depth < 3:
            rec["max_depth"] = 3
            suggestions.append("把最大深度提高到 3，保证 2~3 步的大分子断键路线能展开")
        if time_limit > 0 and time_limit < 180 and "time_limit" not in rec:
            rec["time_limit"] = 180.0
            suggestions.append("把时间上限提高到 180 秒，给大分子多步展开留出预算")
        if max_calls > 0 and max_calls < 60 and "max_calls" not in rec:
            rec["max_calls"] = 60
            suggestions.append("把调用上限提高到 60 次")
        if max_depth <= 3:
            new_depth = min(8, max(4, max_depth + 1))
            suggestions.append(
                f"若希望保留小原料阈值（≤{max_heavy_atoms}），需要同时把最大深度提高到 {new_depth} 以上、"
                f"时间上限提高到 300 秒以上（大分子拆到小片段通常要 5 步以上）"
            )
    elif H >= 21 and max_depth < 3:
        add_reason(
            "depth_limit",
            f"目标分子有 {H} 个重原子，但最大深度只有 {max_depth}："
            f"大分子通常需要更多步才能形成完整路线",
        )
        rec["max_depth"] = 3
        suggestions.append("把最大深度提高到 3")

    if calls_used == 0 or (not stats.get("and_nodes") and not reasons):
        add_reason(
            "no_prediction",
            "模型没有为该目标预测出可用的前体反应（可能超出模型覆盖范围，或立体化学/结构导致模板匹配失败）",
        )
        suggestions.append(
            "先用「单步预测」确认该目标能否给出候选前体；如带立体化学，可尝试开启 remove_stereo_from_targets 后重试"
        )
    if bool(stats.get("target_in_inventory")) and not reasons:
        add_reason(
            "target_is_purchasable",
            "目标本身已被判定为可购买原料，但搜索未展开出 0 步路线",
        )
        rec["expand_purchasable_target"] = True
        suggestions.append("开启 expand_purchasable_target 或检查搜索预设后重试")
    if not reasons:
        add_reason(
            "exhausted",
            f"搜索在预算内结束（用时 {search_s:.1f} 秒、模型调用 {calls_used} 次、"
            f"展开 {int(stats.get('expansions') or 0)} 个节点），但未形成完整路线树",
        )
        if H > 20:
            suggestions.append("可尝试放宽原料重原子上限、提高最大深度/时间上限，或换用 balanced / mcts 预设")
            if max_depth < 3:
                rec["max_depth"] = 3
            if time_limit > 0 and time_limit < 180:
                rec["time_limit"] = 180.0
            if max_calls > 0 and max_calls < 60:
                rec["max_calls"] = 60

    if max_heavy_atoms_source == "auto" and inventory_tight:
        # 理论上不会发生（auto 值就是 auto_heavy），保留兜底提示
        suggestions.append("已启用自动原料重原子阈值，仍失败时请提高时间上限或最大深度")

    summary = "；".join(r["text"] for r in reasons)
    if suggestions:
        summary += "。建议：" + "；".join(suggestions[:2])
    return {
        "has_routes": False,
        "summary": summary,
        "reasons": reasons,
        "suggestions": suggestions,
        "recommended_params": rec,
        "can_retry": bool(rec),
    }


def run_retro_search(model, *, smiles, max_routes=5, max_calls=60, time_limit=180.0,
                     max_depth=3, max_heavy_atoms=0, value_fn="complexity",
                     purchasable=None, required_materials=None,
                     use_forward_filter=False, forward_top_k=5, forward_model=None,
                     algorithm="retro_star", save_graph=False, cli_results_dir=None,
                     preset="balanced", limit_iterations=1_000_000, limit_graph_nodes=100_000_000,
                     stop_on_first_solution=False, expand_purchasable_target=False,
                     prevent_repeat_mol_in_trees=False, canonicalize_inventory=False,
                     remove_stereo_from_targets=False, and_node_cost_fn_class="ReactionModelLogProbCost",
                     mcts_bound_constant=1.0, mcts_bound_function="pucb_bound",
                     mcts_min_num_visit_to_expand=1, mcts_reward_function_class="HasSolutionValueFunction",
                     mcts_policy_class="ReactionModelProbPolicy", mcts_value_constant=0.5,
                     pdvn_c_dead=5.0, pdvn_bound_constant=100.0, pdvn_bound_function="pucb_bound",
                     pdvn_value_syn_constant=0.5, pdvn_value_cost_constant=0.0,
                     pdvn_and_cost_constant=0.1):
    """按 `algorithm` 跑一次多步搜索并提取路线（**纯函数，只依赖传入的 model 对象**）。

    🔴 为什么接受「model 对象」而不是 model_key：
       搜索任务要在**模型服务进程**里跑（复用那里已加载的模型，不在别处
       再载一份）。同步 /api/search 走 HTTP 转发后同样落到这里。
       两者共用这一份逻辑，避免「异步任务和同步接口各写一遍、结果不一致」。

    use_forward_filter / forward_top_k / forward_model：
       见 `wrap_with_forward_filter`。关上时（默认）`forward_model` 传什么都会被忽略。

    algorithm：
       搜索算法，见 `SEARCH_ALGORITHMS`。两种算法共用同一套 `SearchAlgorithm`
       构造参数（详见 `_build_searcher`），差异只在要不要 value function /
       AND 节点代价，所以这里是「选一个构造子」而不是写两条搜索流程。

    返回 dict（不含 jsonify 包装）：{ok, target, model, routes, starting_materials,
    purchasable, required_materials, filtered_out, algorithm, value_fn, forward_filter,
    forward_top_k, acceptance_rate, stats, load_seconds, search_seconds}。
    异常由调用方决定如何呈现。
    """
    from syntheseus import Molecule
    from syntheseus.search.graph.and_or import AndNode, OrNode

    # 参数保护（与 /api/search 同一套边界，别让服务端收到越界值）
    max_routes = max(1, min(int(max_routes), 20))
    max_calls = max(5, min(int(max_calls), 400))
    time_limit = max(10.0, min(float(time_limit), 600.0))
    max_depth = max(1, min(int(max_depth), 8))
    # max_heavy_atoms: 0 / None / "auto" 表示按目标大小自适应（见 auto_max_heavy_atoms）；
    # 显式传入 1~40 则按调用方给定值使用（兼容旧调用，不改变显式语义）。
    _heavy_raw = max_heavy_atoms
    if isinstance(_heavy_raw, str) and _heavy_raw.strip().lower() in ("", "auto", "0"):
        _heavy_raw = 0
    try:
        max_heavy_atoms = int(_heavy_raw) if _heavy_raw is not None else 0
    except (TypeError, ValueError):
        max_heavy_atoms = 0
    max_heavy_atoms = max(0, min(max_heavy_atoms, 40))
    forward_top_k = max(1, min(int(forward_top_k), 50))
    limit_iterations = max(1, min(int(limit_iterations), 10_000_000))
    limit_graph_nodes = max(1, min(int(limit_graph_nodes), 1_000_000_000))
    if algorithm not in SEARCH_ALGORITHMS:
        algorithm = DEFAULT_SEARCH_ALGORITHM
    if value_fn not in ("constant", "complexity"):
        value_fn = "complexity"
    if and_node_cost_fn_class not in AND_NODE_COST_FNS:
        and_node_cost_fn_class = "ReactionModelLogProbCost"
    mcts_bound_function = mcts_bound_function if mcts_bound_function in MCTS_BOUND_FNS else "pucb_bound"
    mcts_reward_function_class = (
        mcts_reward_function_class if mcts_reward_function_class in MCTS_REWARD_FNS else "HasSolutionValueFunction"
    )
    mcts_policy_class = mcts_policy_class if mcts_policy_class in MCTS_POLICY_FNS else "ReactionModelProbPolicy"
    pdvn_bound_function = pdvn_bound_function if pdvn_bound_function in MCTS_BOUND_FNS else "pucb_bound"
    if algorithm in ("mcts", "pdvn"):
        # MCTS 与 PDVN 都用 ReactionModelProbPolicy（P-UCB 要求 policy_score），
        # 且上游默认用 ConstantNodeEvaluator 估值，不兼容 Retro* 的复杂度启发式。
        value_fn = "constant"
        use_forward_filter = False

    # 上游 remove_stereo_from_targets：去掉目标立体化学后再搜索（返回原始与规范化目标）
    original_smiles = smiles
    if remove_stereo_from_targets:
        from syntheseus import Molecule
        from syntheseus.cli.search import remove_stereo_information

        smiles = remove_stereo_information(Molecule(smiles)).smiles

    # ---- 可购买原料阈值：大分子自动放宽，避免默认 10 直接把所有大前体判成不可购买 ----
    target_heavy_atoms = _target_heavy_atom_count(smiles)
    if max_heavy_atoms <= 0:
        max_heavy_atoms = auto_max_heavy_atoms(target_heavy_atoms)
        max_heavy_atoms_source = "auto"
    else:
        max_heavy_atoms_source = "explicit"
    if max_heavy_atoms <= 0:  # SMILES 解析失败等极端情况兜底
        max_heavy_atoms = 10

    inventory = make_inventory(max_heavy_atoms, purchasable)
    # 本服务库存比对始终使用 canonical SMILES，等价于上游 canonicalize_inventory=True。

    # ---- 可行性过滤：把逆向模型包一层（不启用时 search_model 就是原模型） ----
    # 🔴 包装要在**读预算基线之前**完成：构造包装会 reset 底层模型（见
    #    wrap_with_forward_filter 的注释），反过来的话基线会拿到旧计数。
    wrapped = False
    search_model = model
    if use_forward_filter:
        search_model = wrap_with_forward_filter(model, forward_model, top_k=forward_top_k)
        wrapped = True

    # 🔴 预算是「本次搜索新增」的调用数，**绝不能**把 max_calls 直接交给 syntheseus。
    #    should_stop_search 比的是 reaction_model.num_calls() >= limit，而
    #    num_calls() 返回的是**缓存未命中累计数** —— 只在 reaction_model.reset()
    #    时才归零。官方 CLI 每次搜索前都会调 alg.reset()
    #    （syntheseus/cli/search.py，它内部就是 self.reaction_model.reset()），
    #    所以那边天然是「每次」语义。我们的模型服务是**常驻**的（见 model_server.py），
    #    一旦漏掉这一步，这个计数就跨搜索一路上涨：涨过 max_calls 之后，每次搜索
    #    开局即被判「预算耗尽」⇒ **0 秒 0 结果**。
    #    （用户报的「多步拆分没结果」正是这个 —— 不是拆不通，是预算被历史调用吃掉了：
    #     实测 max_calls<=80 恒 0 秒 or_nodes=1，max_calls=120 才跑得动。）
    #    这里用「当前基线 + 本次预算」表达同一含义，同时**不清 cache** ——
    #    跨搜索复用同一分子的预测结果能显著加速「换参数重跑同一目标」。
    _calls_base = search_model.num_calls()
    from syntheseus.search.node_evaluation.common import ConstantNodeEvaluator, ReactionModelLogProbCost

    and_node_cost_fn = (
        ConstantNodeEvaluator(0.0)
        if and_node_cost_fn_class == "ConstantNodeEvaluator"
        else ReactionModelLogProbCost()
    )
    alg_options = {
        "mcts_bound_constant": mcts_bound_constant,
        "mcts_bound_function": mcts_bound_function,
        "mcts_min_num_visit_to_expand": mcts_min_num_visit_to_expand,
        "mcts_reward_function_class": mcts_reward_function_class,
        "mcts_policy_class": mcts_policy_class,
        "mcts_value_constant": mcts_value_constant,
        "pdvn_c_dead": pdvn_c_dead,
        "pdvn_bound_constant": pdvn_bound_constant,
        "pdvn_bound_function": pdvn_bound_function,
        "pdvn_value_syn_constant": pdvn_value_syn_constant,
        "pdvn_value_cost_constant": pdvn_value_cost_constant,
        "pdvn_and_cost_constant": pdvn_and_cost_constant,
    }
    t1 = time.time()
    searcher = _build_searcher(
        algorithm,
        reaction_model=search_model,
        mol_inventory=inventory,
        value_fn=value_fn,
        max_heavy_atoms=max_heavy_atoms,
        and_node_cost_fn=and_node_cost_fn,
        options=alg_options,
        limit_reaction_model_calls=_calls_base + max_calls,
        time_limit_s=time_limit,
        max_expansion_depth=max_depth,
        limit_iterations=limit_iterations,
        limit_graph_nodes=limit_graph_nodes,
        stop_on_first_solution=bool(stop_on_first_solution),
        expand_purchasable_target=bool(expand_purchasable_target),
        prevent_repeat_mol_in_trees=bool(prevent_repeat_mol_in_trees),
    )
    graph, _ = searcher.run_from_mol(Molecule(smiles))
    search_s = time.time() - t1

    # ---- 提取路径 ----
    from syntheseus.search.graph.molset import MolSetNode

    or_nodes = [n for n in graph.nodes() if isinstance(n, OrNode)]
    and_nodes = [n for n in graph.nodes() if isinstance(n, AndNode)]
    molset_nodes = [n for n in graph.nodes() if isinstance(n, MolSetNode)]
    graph_type = "MolSetGraph" if molset_nodes else "AndOrGraph"
    routes, starting_materials, filtered_out = extract_routes(
        graph, max_routes=max_routes, required_materials=required_materials
    )

    result = {
        "ok": True,
        "target": smiles,
        "routes": routes,
        "starting_materials": sorted(starting_materials),
        "purchasable": sorted(purchasable or []),
        "required_materials": sorted(required_materials or []),
        "filtered_out": filtered_out,
        # 跑的到底是哪个算法：同一个分子换个算法结果会差很多，没有它用户只能猜
        "preset": preset,
        "algorithm": algorithm,
        "graph_type": graph_type,
        "value_fn": value_fn,
        "and_node_cost_fn_class": and_node_cost_fn_class,
        "remove_stereo_from_targets": bool(remove_stereo_from_targets),
        "original_target": original_smiles,
        "mcts_bound_function": mcts_bound_function if algorithm == "mcts" else None,
        "mcts_bound_constant": float(mcts_bound_constant) if algorithm == "mcts" else None,
        "pdvn_c_dead": float(pdvn_c_dead) if algorithm == "pdvn" else None,
        "pdvn_bound_constant": float(pdvn_bound_constant) if algorithm == "pdvn" else None,
        # 可行性过滤：开没开、判据用的 top-k、以及**实际通过率**。
        # acceptance_rate 是「候选反应里有多少条通过了正向校验」—— 它把「过滤真的
        # 在起作用」和「过滤器把一切都放行了（等价于没开）」区分开。缺了它，用户
        # 只能看到路线条数变化，猜不出过滤器有没有生效。
        "forward_filter": wrapped,
        "forward_top_k": forward_top_k if wrapped else None,
        "acceptance_rate": round(search_model.acceptance_rate, 4) if wrapped else None,
        # 大分子自适应：实际生效的原料重原子上限及其来源（auto=按目标大小自动推荐，explicit=调用方指定）
        "target_heavy_atoms": target_heavy_atoms,
        "max_heavy_atoms": max_heavy_atoms,
        "max_heavy_atoms_source": max_heavy_atoms_source,
        "stats": {
            "or_nodes": len(or_nodes),
            "and_nodes": len(and_nodes),
            "molset_nodes": len(molset_nodes),
            "graph_type": graph_type,
            "expansions": len(and_nodes) + max(0, len(molset_nodes) - 1),
            "max_heavy_atoms": max_heavy_atoms,
            "target_heavy_atoms": target_heavy_atoms,
            # 上游 stats.json 等价字段直接随响应返回，不写磁盘也能看到完整统计
            "index": 0,
            "smiles": smiles,
            "target_in_inventory": inventory.is_purchasable(Molecule(smiles)),
            "rxn_model_calls_used": int(search_model.num_calls() - _calls_base),
            "num_nodes_in_final_tree": len(graph),
            "soln_time_wallclock": round(search_s, 3),
            "soln_time_rxn_model_calls": int(search_model.num_calls() - _calls_base),
        },
        "search_seconds": round(search_s, 1),
    }

    # 0 条路线时给出原因诊断与可执行推荐（前端展示 + 一键重试；API 调用方同样可读）
    if not routes:
        result["no_result"] = diagnose_empty_search(
            target_heavy_atoms=target_heavy_atoms,
            max_heavy_atoms=max_heavy_atoms,
            max_heavy_atoms_source=max_heavy_atoms_source,
            max_calls=max_calls,
            calls_used=result["stats"]["rxn_model_calls_used"],
            time_limit=time_limit,
            search_s=search_s,
            max_depth=max_depth,
            stats=result["stats"],
            filtered_out=filtered_out,
        )

    # 可选落盘：默认关闭（模型服务只提供算力，不积累用户文件）。
    # 仅当管理员在 Web「设置」开启「保留 CLI 图文件」时写 stats.json / graph.pkl，
    # 并由 retention.py 按 TTL 自动清理。
    if save_graph and cli_results_dir:
        try:
            import json
            import pickle
            from pathlib import Path

            out_dir = Path(cli_results_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            stats = dict(result["stats"])
            stats.update(
                {
                    "soln_time_rxn_model_calls": None,
                    "engine": "resident_cli_equivalent",
                }
            )
            (out_dir / "stats.json").write_text(
                json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            with open(out_dir / "graph.pkl", "wb") as f_graph:
                pickle.dump(graph, f_graph)
            result["stats"] = stats
            result["cli_results_dir"] = str(out_dir)
        except Exception as exc:  # noqa: BLE001
            # 落盘失败不影响主路线结果
            result["graph_save_error"] = str(exc)

    return result


# --------------------------------------------------------------------------
# 规则子进程清理（Ctrl+C / 关窗口时 finalize 来不及执行 ⇒ 这里显式回收）
# --------------------------------------------------------------------------
# 背景：RetroChimera 的 RuleApplicationServer 会 spawn 若干子进程（每个约 4.4 GB），
# 官方在 __init__ 里注册了 weakref.finalize 做清理，但 **Ctrl+C 或直接关窗口时
# finalize 来不及执行** → 子进程变成孤儿、并在控制台刷出满屏
# "BrokenPipeError: [WinError 109] 管道已结束" 的 traceback（看着像崩溃，其实无害）。
def iter_rule_servers(obj, seen=None, depth=0):
    """在模型对象里找出所有 RuleApplicationServer 实例。

    实测结构（retrochimera 1.3.0）：
        RetroChimeraModel
          └─ _models: list[BackwardReactionModel]
               ├─ TemplateClassificationModel._server = RuleApplicationServer
               └─ TemplateLocalizationModel._server   = RuleApplicationServer
    所以必须同时遍历「属性」和「容器元素」，否则一个都找不到。
    """
    if seen is None:
        seen = set()
    if obj is None or depth > 7 or id(obj) in seen:
        return
    seen.add(id(obj))

    # 命中目标
    if type(obj).__name__ == "RuleApplicationServer":
        yield obj
        return

    # 容器：list / tuple / set / dict value
    if isinstance(obj, dict):
        for v in list(obj.values()):
            yield from iter_rule_servers(v, seen, depth + 1)
        return
    if isinstance(obj, (list, tuple, set, frozenset)):
        for v in list(obj):
            yield from iter_rule_servers(v, seen, depth + 1)
        return

    # 只下潜到自定义对象，避免遍历 torch/numpy 的大对象图
    mod = type(obj).__module__ or ""
    if mod.startswith(("torch", "numpy", "rdkit", "syntheseus")):
        return

    # 1) 已知属性名
    for attr in ("_server", "_rule_model", "_reaction_model", "model", "_model", "_models"):
        try:
            child = getattr(obj, attr, None)
        except Exception:  # noqa: BLE001
            continue
        if child is not None:
            yield from iter_rule_servers(child, seen, depth + 1)

    # 2) 兜底：按属性名模糊扫描（属性名单可能随版本变化）
    try:
        attrs = vars(obj)
    except Exception:  # noqa: BLE001
        attrs = {}
    for name, child in list(attrs.items()):
        if name.startswith("__") or child is None:
            continue
        low = name.lower()
        if ("server" in low or "rule" in low) and name not in (
            "_server", "_rule_model", "_reaction_model", "model", "_model", "_models",
        ):
            yield from iter_rule_servers(child, seen, depth + 1)


def shutdown_rule_servers(*models) -> int:
    """关闭给定模型对象上的所有规则子进程（幂等、绝不抛异常）。返回关闭组数。"""
    closed = 0
    for model in models:
        if model is None:
            continue
        for server in iter_rule_servers(model):
            try:
                if getattr(server, "_running", False):
                    server.close()
                    closed += 1
            except Exception:  # noqa: BLE001
                pass
    return closed


# --------------------------------------------------------------------------
# ModelHost：一次只持有一个已加载模型（内存实测约 18GB/模型，见启动脚本注释）
# --------------------------------------------------------------------------
# 🔴 加载**必须**在进程的单线程阶段完成：RetroChimeraModel 内部要 spawn 规则
#    子进程，而 Windows 的 spawn 在「已有其他线程存活」的进程里会死锁。
#    这就是「换模型 = 重启模型服务进程」而不是「热切换」的原因（见 model_server.py）。
class ModelHost:
    """模型宿主：加载 / 卸载 / 推理 / 搜索，并对外报告阶段。

    state 取值：
        idle     尚未加载任何模型
        loading  正在加载（phase 给出更细的阶段）
        ready    已就绪，可推理
        failed   加载失败（error 给原因）
    """

    def __init__(self) -> None:
        self._model = None
        self.model_key = ""
        self.state = "idle"
        self.phase = ""
        self.error = ""
        self.started_at = 0.0
        self.ready_at = 0.0
        self.load_seconds = 0.0
        #: 加载进度（0~100）。**是估算**不是精确值：三个阶段（import / model / rules）
        #:   各自只给一个锚点，阶段内部按"已耗时占该阶段预估时长"插值，最终封顶 99
        #:   （100 只留给 state == "ready"，见 status()）。前端据此画真进度条。
        self.progress = 0.0
        #: 当前阶段起点（秒级时间戳）。`_progress_now` 用它算「阶段内已耗时」，
        #:   而不是拿「总耗时」直接套 —— 总耗时含前面阶段的时长，直接除会让
        #:   阶段一进来就跳一截（实测 model 阶段一进就 30%+）。
        self._stage_started_at = 0.0
        #: 当前阶段的进度插值元数据（写入 state 文件，网关据此平滑推进，无需 worker 心跳线程）
        self._phase_from = 0.0
        self._phase_to = 0.0
        self._phase_est = 0.0
        #: 实际推理设备（cuda:0 / mps / cpu）；MPS 自检失败后自动回退 CPU 并记录 cpu。
        self.device = ""
        #: 一旦 MPS 运行失败回退 CPU，后续重载都直接用 CPU，不再反复尝试 MPS。
        self._force_device = ""

        # 正向模型已拆分为独立进程（app.workers.forward_worker），本宿主只通过
        # HTTP 代理调用，不再持有正向权重与状态。

    # ---------- 加载 / 卸载 ----------
    def load(self, key: str, on_phase=None) -> None:
        """同步加载模型。**只能在单线程阶段调用**（见类注释）。"""
        if key not in MODELS:
            raise ValueError(f"未知模型: {key}")

        def _phase(name: str, text: str) -> None:
            # 🔴 phase 存**文案**而不是代号：它会被 API 直接拿去展示
            #    （「模型正在加载中（导入推理依赖…）」）。存 "import" / "model"
            #    这种代号会原样透到用户眼前，看着像报错信息。
            self.phase = text
            # 进度锚点：三个阶段各占一段。这里只在**进入阶段时**给一个下界，
            #    阶段内部的爬升交给 status() 用「阶段内耗时」插值（见 _progress_now）。
            #    🔴 同时重记阶段起点：否则插值拿总耗时直接除，阶段一进就跳一截。
            self.progress = {
                "import": 0.0,
                "model": 8.0,
                "rules": 42.0,
            }.get(name, self.progress)
            self._phase_from = float(self.progress)
            self._phase_to = {
                "import": 8.0,
                "model": 42.0,
                "rules": 98.0,
            }.get(name, self._phase_from)
            self._phase_est = {
                "import": 10.0,
                "model": 28.0,
                "rules": 60.0,
            }.get(name, 0.0)
            self._stage_started_at = time.time()
            if on_phase:
                try:
                    on_phase(name, text)
                except Exception:  # noqa: BLE001
                    pass

        info = MODELS[key]
        path = info["path"]
        if not (os.path.isdir(path) and os.listdir(path)):
            raise FileNotFoundError(f"模型目录不存在或不完整: {path}")

        self.state = "loading"
        self.error = ""
        self.started_at = time.time()
        # 🔴 `model_key` 必须**一进 loading 就设**，不能等加载完才赋值：加载权重那几十秒
        #    （`RetroChimeraModel(...)` 阻塞）里 state 文件的 `model` 字段一直是空串，
        #    model_client 据此算出的 `current` 也是空 ⇒ 前端 `models` 三行全 idle、
        #    「当前选中模型」state 是 idle ⇒ 进度条（只在 state==='loading' 时渲染）
        #    永远不出现。提前设上，加载全程 `model` 都有值、进度条才出得来。
        self.model_key = key
        _phase("import", "导入推理依赖（retrochimera / syntheseus）")
        # 防御：若 worker 仍以 pythonw 启动，把 loky 子进程解释器换成 python.exe，
        # 避免 Windows 下规范化子进程一启动就被系统终止（见 proc.fix_loky_executable）。
        try:
            from app.services.proc import fix_loky_executable

            fix_loky_executable()
        except Exception:  # noqa: BLE001
            pass
        # MPS 遇到不支持的算子时允许 PyTorch 自动把该算子放回 CPU 执行（须在 import torch 前设置）
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        import torch

        if torch.cuda.is_available():
            # RTX 30/40 系启用 TF32 张量核，精度损失极小、矩阵乘明显提速
            torch.set_float32_matmul_precision("high")
        from retrochimera.utils.device import resolve_device
        from retrochimera import RetroChimeraModel

        _phase("model", f"加载模型权重：{os.path.basename(path)}")

        def _build_model(dev: str) -> Any:
            return RetroChimeraModel(model_dir=path, device=dev)

        want_device = "cpu" if self._force_device == "cpu" else resolve_device()
        model: Any = None
        if want_device == "mps":
            # macOS / Apple 芯片：优先尝试 MPS；加载后先做一次极小自检推理，
            # 遇到不支持算子或驱动异常自动回退 CPU，保证模型一定能用。
            try:
                print("[worker] 检测到 Apple MPS，尝试使用 MPS 加速推理…", flush=True)
                model = _build_model("mps")
                from syntheseus import Molecule

                smoke = model([Molecule("CCO")], num_results=1)
                if not smoke or not smoke[0]:
                    raise RuntimeError("MPS 自检未返回候选结果")
                print("[worker] MPS 自检通过，模型将以 MPS 加速运行", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"[worker] MPS 不可用（{type(exc).__name__}: {str(exc)[:200]}），自动回退 CPU 运行", flush=True)
                if model is not None:
                    try:
                        shutdown_rule_servers(model)
                    except Exception:  # noqa: BLE001
                        pass
                    model = None
                try:
                    import gc

                    gc.collect()
                    if hasattr(torch, "mps") and hasattr(torch.mps, "empty_cache"):
                        torch.mps.empty_cache()
                except Exception:  # noqa: BLE001
                    pass
                self._force_device = "cpu"
                want_device = "cpu"
                model = _build_model("cpu")
        else:
            model = _build_model(want_device)
        self.device = want_device
        print(f"[worker] 推理设备：{self.device}", flush=True)

        _phase("rules", "启动规则应用子进程")
        self._model = model
        self.model_key = key
        self.load_seconds = round(time.time() - self.started_at, 1)
        self.ready_at = time.time()
        self.phase = ""
        self.state = "ready"

    def unload(self) -> None:
        """释放模型与规则子进程。"""
        try:
            shutdown_rule_servers(self._model)
        finally:
            self._model = None
            self.model_key = ""
            self.state = "idle"
            self.phase = ""
            self.ready_at = 0.0
            self.progress = 0.0
            self._stage_started_at = 0.0
            self.device = ""

    # ---------- 推理 / 搜索 ----------
    def _require(self):
        if self.state != "ready" or self._model is None:
            raise RuntimeError(
                f"模型未就绪（当前状态：{self.state}"
                + (f"，{self.error}" if self.error else "")
                + "）"
            )
        return self._model

    def _switch_to_cpu(self) -> None:
        """MPS 运行期失败时自动切回 CPU：卸载当前模型并用 CPU 重新加载一次。"""
        if not (self.device or "").startswith("mps"):
            return
        key = self.model_key
        print("[worker] MPS 推理失败，自动切换 CPU 重新加载模型后重试…", flush=True)
        self._force_device = "cpu"
        try:
            self.unload()
        except Exception:  # noqa: BLE001
            pass
        self.load(key)

    def _call_model(self, fn):
        """执行模型调用；若在 MPS 上抛错则自动回退 CPU 重载并重试一次。"""
        try:
            return fn(self._require())
        except Exception as exc:  # noqa: BLE001
            if not (self.device or "").startswith("mps"):
                raise
            print(f"[worker] MPS 运行异常（{type(exc).__name__}: {str(exc)[:200]}），回退 CPU 重试", flush=True)
            self._switch_to_cpu()
            return fn(self._require())

    def predict(self, smiles: str, num_results: int) -> list:
        """单步逆合成预测。返回 [{reaction, probability}, ...]。"""
        from syntheseus import Molecule

        preds = self._call_model(lambda model: model([Molecule(smiles)], num_results=num_results))
        # 🔴 str(p) 是**反应 SMILES**（reactants>>product），不是纯前体；
        #    反应物侧的拆解在上层（jobhub 的 runner）做（reaction -> precursor_list）。
        return [
            {"reaction": str(p), "probability": float(p.metadata["probability"])}
            for p in preds[0]
        ]

    def search(self, params: dict) -> dict:
        """多步路线搜索。params 见 run_retro_search 的签名（含 `algorithm`）。

        正向模型已拆分为独立进程（app.workers.forward_worker）：开启
        `use_forward_filter` 时这里注入 `ForwardHTTPProxy`，由网关通过
        `RETROSIN_FORWARD_PORT` 告知独立正向 worker 的地址，不在本进程加载权重。
        """
        model = self._require()
        params = dict(params)
        if params.get("use_forward_filter"):
            from app.services import forward_runtime as fr

            port = int(os.environ.get("RETROSIN_FORWARD_PORT") or 0)
            if not port:
                raise RuntimeError(
                    "正向模型已拆分为独立进程，但尚未配置 RETROSIN_FORWARD_PORT；"
                    "请先在管理后台加载正向模型。"
                )
            params["forward_model"] = fr.ForwardHTTPProxy(port, top_k=params.get("forward_top_k", 5))
        else:
            params["forward_model"] = None
        backend = str(params.pop("search_backend", "resident") or "resident").strip().lower()
        out = self._call_model(lambda m: run_retro_search(m, **params))
        if backend == "cli":
            out["search_backend"] = "cli"
        return out

    # ---------- 状态 ----------
    def status(self) -> dict:
        out = {
            "state": self.state,
            "model": self.model_key,
            "phase": self.phase,
            "error": self.error,
            "load_seconds": self.load_seconds,
            "progress": self._progress_now(),
            "device": self.device or "",
        }
        if self.started_at:
            if self.state == "loading":
                out["elapsed"] = round(time.time() - self.started_at, 1)
            elif self.ready_at:
                out["elapsed"] = round(self.ready_at - self.started_at, 1)
        return out

    def _progress_now(self) -> float:
        """当前加载进度（0~100）。三个阶段锚点：import→8 / model→42 / rules→98，
        100 只属于 ready。前两段按阶段耗时插值估算；规则阶段（最耗时）由规则子进程
        通过 `load_progress` 上报真实百分比（网关会据此覆盖本值），这里只作无上报时的兜底。

        🔴 必须用 `_stage_started_at`（阶段起点）算阶段内耗时，**不能**用
           `time.time() - started_at`（总耗时）：总耗时含前面阶段的时长，直接除会让
           阶段一进来就跳一截。"""
        if self.state == "ready":
            return 100.0
        if self.state != "loading" or not self.started_at:
            return self.progress
        if self._stage_started_at:
            stage_elapsed = max(0.0, time.time() - self._stage_started_at)
        else:
            # 阶段起点还没记（理论上 load() 第一个 _phase 就会记）—— 兜底用总耗时
            stage_elapsed = max(0.0, time.time() - self.started_at)
        # 三段各自的预估时长（秒）与目标上界（优先用 _phase 记录的插值元数据）
        lo, hi, est = float(self._phase_from), float(self._phase_to), float(self._phase_est)
        if hi <= lo or est <= 0:
            if self.progress < 8.0:
                lo, hi, est = 0.0, 8.0, 10.0
            elif self.progress < 42.0:
                lo, hi, est = 8.0, 42.0, 28.0
            else:
                lo, hi, est = 42.0, 98.0, 60.0
        # 预估时长内线性推进到阶段区间的 70%；超出预估后改为指数渐近（永不僵在阶段上限），
        # 冷启动读盘慢于预估时进度条仍持续缓慢前进，不会卡在 42% 不动直到加载完成。
        if stage_elapsed <= est:
            frac = 0.7 * (stage_elapsed / max(est, 0.001))
        else:
            frac = 1.0 - 0.3 * math.exp(-(stage_elapsed - est) / max(est * 0.6, 1.0))
        return min(hi, lo + (hi - lo) * frac)
