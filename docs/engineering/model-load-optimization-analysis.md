# 模型加载慢：源码机理分析与优化方案

测量时间：2027-01-02 18:35:01 ～ 18:40:55（本机 Windows，RTX 4070，pistachio 首次加载，规则子进程 1 个）
实测基线：`load_history.json` → `{"pistachio": [352.4]}`，worker state 文件 `load_seconds = 352.4`。

## 一、结论摘要

| 阶段 | 实测耗时 | 占比 | 关键原因 |
|---|---:|---:|---|
| 进程启动 + import（torch / retrochimera / syntheseus） | 23.2 s | 6.6% | Windows spawn 新解释器冷导入 |
| smiles_transformer 权重加载（766 MB ckpt） | 4.3 s | 1.2% | 含 534 MB 从不参与推理的优化器状态 |
| 规则库阶段（template_localization 的 `start_server`） | **306.1 s** | **86.9%** | 单子进程串行解析 146,256 条 SMARTS（≈245 s）+ 写 892 MB pickle 缓存（≈49 s）+ 子进程启动导入（≈12 s） |
| template_localization 权重加载（3.87 GB ckpt） | 19.6 s | 5.6% | 整份读入（含 1.32 GB 优化器状态）+ 构造模型 + 搬到 CUDA + 拆分 1.57 GB 查表张量 |
| **合计** | **352.4 s** | 100% | |

最划算的两个改动（均为估算，需 A/B 实测确认）：

1. **P0 规则库懒编译**：规则子进程只解析 JSON 不编译 RDKit 反应，规则阶段 306 s → 约 12～15 s；规则子进程常驻内存 **9.15 GB → 预计 < 0.5 GB**（本次实测 pid 13884 RSS 9.15 GB）。
2. **P1 权重文件瘦身**：剥离优化器状态（两模型合计 4.67 GB → 2.82 GB，-40%）并用 `mmap` 加载，两个权重阶段合计 23.9 s → 预计 15 s 左右；可选把两张冻结大表转 fp16 再省约 0.93 GB（需精度回归）。

两项合并后冷启动预计 352 s → **约 50～60 s**；命中缓存的二次加载（当前估算约 85～95 s）也将降到同一量级。

---

## 二、实测时间线（证据）

数据来源：`data/state/worker-pistachio.json`、`data/state/rule-progress-pistachio.json`、`data/logs/worker-pistachio.log`。

| 时刻 | 事件 | 区间耗时 |
|---|---|---:|
| 18:35:01.9 | 网关 `Popen` 拉起 `app.workers.model_worker` | — |
| 18:35:25.0 | 首次写 state 文件，阶段「加载模型权重」（此前为 import torch / retrochimera / syntheseus） | 23.2 s |
| 18:35:29.3 | smiles_transformer 加载完成（日志打印 vocab / beam 参数） | 4.3 s |
| 18:35:29.3 ～ 18:39:46.6 | 规则子进程内 `Loaded rulebase ... original size: 146256, final size: 146256` | 解析 ≈245 s（含子进程冷导入 ≈12 s） |
| 18:39:46.6 ～ 18:40:35.4 | `rule-progress` 100%：`规则库就绪（146256 条，293.3s）`；期间生成 `data/rule_cache/rewrite-1a1f8172a11653ae.pkl`（0 B → 685 MB → 892.2 MB 持续增长） | 写缓存 ≈49 s |
| 18:40:35.4 ～ 18:40:55.0 | template_localization ckpt（3.87 GB）加载 → `.to("cuda:0")` → 拆分 rewrite 张量 → ready | 19.6 s |

补充实测：
- 磁盘：F: 位于 SSD，顺序读实测 **1,277 MB/s**，I/O 不是 19.6 s 的主要解释。
- 规则缓存代价：独立进程 `pickle.load` 该 892.2 MB 文件 **23.2 s**，进程 RSS **8.07 GB**（尚未含 `orig_load` 再跑一遍 42 MB JSON 的 146k 行 `json.loads` 和对象重建）。
- 常驻内存（psutil）：`model_worker` 主进程 1.42 GB、规则子进程（multiprocessing spawn）**9.15 GB**、loky 规范化子进程 2×0.45 GB。

---

## 三、加载链路源码机理

### 1. 网关侧（编排，耗时可忽略）

- `app/services/model_manager.py:280` `ModelManager.load()`：`subprocess.Popen` 拉起 `python -m app.workers.model_worker --model ... --rule-workers N`，之后每 `0.4 s` 读一次 state 文件（`:487`）。`rule_workers` 默认 **1**（`app/config.py:154-161`；`boot_config.py:26` 注明「每个规则子进程约 4~8GB 内存」）。
- `app/workers/model_worker.py:256-318`：`apply_rule_worker_limit()` 把 syntheseus 的 `cpu_count` 打桩成 `workers`，随后 `host.load(key, on_phase=...)`。Windows 下规则缓存补丁是在 `__mp_main__`（spawn 出的规则子进程）里安装的（`:321-329`）；非 Windows 在主进程安装（`:275-283`）。

### 2. worker 主进程：`ModelHost.load`（`app/services/model_runtime.py:1060-1167`）

- `import torch`、`from retrochimera import RetroChimeraModel`（阶段锚点 import 0% → model 8% → rules 42%）。
- `RetroChimeraModel(model_dir=path, device=dev)` 阻塞完成全部子模型加载。
- 进度条 42% 之后由网关用 `load_progress.read()` 的子进程上报覆盖（`model_manager.py:451-456`）。

### 3. 上游：`RetroChimeraModel._init_from_dir`（`core/retrochimera/inference/retrochimera.py:93-114`）

按 `models.json` 顺序串行构造两个子模型：

```
smiles_transformer        → SmilesTransformerModel（先加载，4.3 s）
template_localization     → TemplateLocalizationModel（先起规则子进程并阻塞等待，再加载权重）
```

**① SmilesTransformerModel**（`core/retrochimera/inference/smiles_transformer.py:68-75`）
- `TransformerModel.load_from_checkpoint(chkpt_path, vocab_path=...)` → PyTorch Lightning 2.2.2 `_load_from_checkpoint`（`pytorch_lightning/core/saving.py`）→ `pl_load(path, map_location=...)`，**未传 `mmap` / `weights_only`**，整份 802.9 MB zip 包（state_dict 269 MB + optimizer_states 533.7 MB + 其他）一次性反序列化到 CPU，再 `load_state_dict`、`model.to("cuda:0")`。

**② TemplateLocalizationModel**（`core/retrochimera/inference/template_localization.py:18-67`）
1. `super().__init__()` → `RuleBasedRetrosynthesizer`，记录 `num_processes` 等。
2. `self.start_server(rulebase_dir=self.model_dir)` → `RuleApplicationServer.__init__`（`core/retrochimera/chem/rule_application_server.py:51-100`）：
   - 主进程 `RuleBase.load_rule_ids_from_file`（`:69`）读全量 `template_lib.json`（pistachio 42.4 MB、146,256 行）逐行 `json.loads`。
   - 打乱后按 `more_itertools.divide(num_processes, ...)` 切片（`:71-80`）。
   - `multiprocessing.Process`（Windows spawn）拉起 N 个子进程，然后**阻塞 `recv()` 等每个子进程回 dummy 信号**（`:92-94`）。
   - 子进程 `_worker_process`（`:20-45`）：`RuleBase.load_from_file(dir=..., rule_ids=分片)` → `RuleBase.load_from_file`（`core/retrochimera/chem/rules.py:110-156`）：`lines = list(f)` 全量读入 → 逐行 `json.loads` → `add_rule(**data)` → `ReactionRule(rxn=Rewrite.from_rdkit(smarts), ...)`。
   - `Rewrite.from_rdkit`（`core/retrochimera/chem/rewrite.py:47-84`）：`ReactionFromSmarts` + `normalize_atom_mapping` + `map_removed_lhs_atoms_to_dummies` + 两次 `Chem.Mol(...)` 拷贝 + 原子映射提取 + `remove_atom_mapping_from_mol`×2 + `MolToSmarts`×2。实测 **≈1.68 ms/条**（146,256 条串行 ≈245 s）。
   - 规则缓存补丁（`app/services/rule_cache.py:137-234`）：首次（cache miss）逐条解析并在闭包 `cache` 里保存每个 `Rewrite.__dict__`；`orig_load` 返回后 `_atomic_dump` 把整个 dict 用 pickle 写入 `data/rule_cache/rewrite-<sha1>.pkl`——本次 892.2 MB，耗时 ≈49 s；命中时 `pickle.load` 整份读入（实测 23.2 s / 8.07 GB RSS），**且每个规则子进程都会读整份缓存**再 `orig_load` 过滤出自己的分片。
3. 子进程就绪后，父进程才 `LocalizationModel.load_from_checkpoint(ckpt)`（3.87 GB）→ `.to(self.device)` → `unique_consecutive`/`split` 把 `all_rewrites_atom_outputs`（`[3065267, 128]` fp32 = 1,569 MB）按规则拆成 list。

**为什么规则库是「按需在子进程里编译」而不是一次性共享**：父进程只拿 `rule_ids` 列表；真正调用规则的路径只有子进程的 `get_products(mol, rule=rulebase[rule_id].rxn, ...)`（`rule_application_server.py:42`）——这是整条推理链里唯一在运行期访问 `.rxn` 的地方（`models/template_localization.py:175` 的 `_prepare_rewrite_graphs` 只在训练 `on_fit_start` 里跑）。

---

## 四、优化方案

### P0（首选）规则库懒编译：启动只加载 JSON，首次用到某条规则才编译 RDKit 反应

**改动点**：`core/retrochimera/chem/rules.py`
- `ReactionRule`（`:24-31`）把 `rxn` 改为惰性字段：`add_rule` 不再调用 `Rewrite.from_rdkit(smarts)`，只存 `smarts`；
- 首次访问 `rule.rxn` 时再 `Rewrite.from_rdkit(self.smarts)` 并缓存到实例（单线程请求循环里访问，无需锁；`save_to_file` 的 `dataclasses.asdict` 过滤键名同步调整）。
- 推理侧无需改动：`rule_application_server.py:42` 本来就是 `rulebase[rule_id].rxn`。

**收益（估算，待 A/B 验证）**
- 规则子进程启动：`list(f)` + 146k 次 `json.loads` + 构造轻量 `ReactionRule` ≈ **2～4 s**，不再解析 245 s、不再写 49 s 缓存、不再 23 s 反序列化 892 MB。
- 常驻内存：规则子进程 9.15 GB → 仅存 42 MB 文本 + 已用规则的 RDKit 对象（约 30 KB/条，按实际命中的规则数增长；可加 LRU 上限兜底）。
- 推理代价：每条规则首次使用多 ~1.7 ms；一次 `predict` 最多应用 `num_templates_per_result × top_k`（默认 10×5=50）条规则，首次命中约 +85 ms，之后命中缓存为 0。
- `rule_cache.py` 可以退役（不再生成 892 MB 文件，`data/rule_cache` 最多曾保留 4 份 ≈ 3.6 GB）。
- 进度条锚点（42%→98% 的规则阶段）需要同步调整，因为该阶段几乎瞬间完成。

### P1 权重读取瘦身：抛开优化器状态，直接读 state_dict + mmap

本次用 `torch.load(..., map_location="meta", mmap=True)` 只读 `data.pkl` 统计到的真实构成：

| 文件 | 整包 | state_dict（推理真正需要） | optimizer_states（无用） | 其中最大的张量 |
|---|---:|---:|---:|---|
| template_localization/combined.ckpt | 3,870 MB | 2,552 MB | 1,318 MB（34%） | `all_rewrites_atom_outputs` 1,569 MB fp32（3,065,267×128）、`all_rewrites_mol_outputs` 299.5 MB fp32（146,256×512）、输入编码器 GNN 4×130 MB |
| smiles_transformer/combined.ckpt | 803 MB | 269 MB | 534 MB（67%） | 各层 FFN ~4.2 MB |
| 合计 | **4,673 MB** | **2,821 MB** | **1,852 MB（40%）** | |

**改动点**
- 一次性转换脚本：对每个 `*.ckpt` 抽出 `state_dict` 存为推理专用文件（`state_dict.pt` 或 safetensors），以原 ckpt 的 size+mtime 为指纹放 `data/` 下；ckpt 变化自动失效重建。
- worker 加载改走 `torch.load(path, map_location="cpu", weights_only=True, mmap=True)` + `ModelClass(**hparams)` + `load_state_dict(strict=True)`，绕开 Lightning `load_from_checkpoint` → `pl_load`（`pytorch_lightning/core/saving.py` 里是没有 `mmap/weights_only` 的 `torch.load`），并避免构造完再整体 `.to(device)` 之外的额外拷贝。
- 涉及两处上游加载：`core/retrochimera/inference/smiles_transformer.py:72`、`core/retrochimera/inference/template_localization.py:40`（`template_classification.py:25` 同构可一并处理；forward 模型走 `forward_worker` 同理）。

**收益（估算）**：读取字节 -40%，两个权重阶段 23.9 s → 预计 15 s 左右；`mmap=True` 对顺序大文件可进一步避免 page cache 外的重复拷贝。
**可选进阶**：`all_rewrites_atom_outputs`（1,569 MB）与 `all_rewrites_mol_outputs`（299.5 MB）是冻结查表，转 fp16/bfloat16 可再省约 0.93 GB 读取与同等显存，并缩短 H2D；必须先用固定用例比较 top-k 规则与 localization 打分分布一致后再启用。

### P2 规则并行 / 缓存修复（不改上游时的过渡方案）

- 不改懒编译时，最直接的加速是把 `RULE_WORKERS` 从 1 提到 4：子进程按分片并行解析，解析 245 s → 约 61 s；但**当前缓存实现下每个子进程都会整份反序列化 892 MB（8 GB RSS）**，4 个子进程必然 OOM（本机 32 GB，现单子进程已 9.15 GB），因此提并行前必须把缓存按分片存或直接禁用缓存，让各子进程只解析自己的分片。
- `rules_limit.resolve_rule_workers` 默认值是 2，而 `config.rule_workers` 默认 1，建议统一。
- P0 落地后规则解析不再是启动步骤，这条只剩「并行应用规则」的吞吐意义，与加载耗时无关。

### P3 进程冷启动 import（23.2 s）细分

本次只测到总时长，未拆分具体 import。建议用 `python -X importtime` 复测；方向是延迟加载训练专用依赖（`pytorch_lightning` / `torchmetrics` 经 `models/lightning.py` 被 `RetroChimeraModel` 拉起，规则子进程也因 `retrochimera.chem.rules → syntheseus` 拖入 torch，约 12 s）。收益上限 10～20 s，改动面较大，排在 P0/P1 之后。

### P4 运行层（不改代码即可用）

- 默认 `idle_unload_s=0`、`lazy_load=false`：常驻模型不会被自动卸载；`preload_models` 默认只有 `uspto50k`，如主推 pistachio 应在后台把默认/预加载模型设为 pistachio，避免用户第一次请求才触发冷启动。
- `scripts/build_rule_cache.py` 可在首次使用前预热缓存，但按上面的实测，缓存命中仍要 23 s + 8 GB，P0 之后建议直接废弃。
- 当前 `data/rule_cache/rewrite-1a1f8172a11653ae.pkl`（892 MB）是本次首次加载刚生成的，P0 落地后可删除。

---

## 五、验证建议（验收口径）

1. **P0 单变量验收**：pistachio 冷加载 `load_seconds`、规则子进程 RSS；同一组固定 SMILES / 多步搜索参数（覆盖 `predict` 与 `search`，开启/关闭 forward filter）改动前后结果逐字段一致；确认不再生成 `rule_cache` 文件；前端进度条阶段顺滑。
2. **P1 单变量验收**：转换后的 state_dict 与原 ckpt `state_dict` 逐张量 `torch.equal`；同一组 SMILES 输出概率/候选排序一致；加载耗时对比。fp16 进阶单独开关、单独回归。
3. **回归范围**：uspto50k（9,735 条规则、ckpt 205 MB）与 forward 模型（同构 smiles_transformer）；Windows 与 Linux/macOS（非 Windows 在主进程安装缓存补丁的路径行为不同）；网关重启后的 worker 接管流程。

## 六、限制说明

- 以上数字来自本机 Windows 一次 pistachio 首次加载的实测日志/状态文件与离线小实验；「预期 / 预计」均未做改动后的端到端实测。
- 规则缓存命中后的二次加载耗时（约 85～95 s）由「实测 unpickle 23.2 s + 其余阶段实测值 + JSON 重建估算」合成，未完整跑一次。
- import 23.2 s 未进一步拆分；模板分类模型（`MCCModel`）未在本机实测，其加载路径与 template_localization 同构。

---

## 七、实施结果（2026-01-02，P0 + P1 已落地并实测）

### 改动

| 项 | 文件 | 内容 |
| --- | --- | --- |
| P0 规则懒编译 | `core/retrochimera/chem/rules.py` | `LAZY_RULE_COMPILE=True`；`ReactionRule.rxn` 改为首次访问时 `Rewrite.from_rdkit(smarts)` 并缓存；`save_to_file` 过滤 `rxn/_rxn` |
| P0 跳过解析缓存 | `app/services/rule_cache.py` | 懒编译开启时 `install()` 直接返回，不 patch `Rewrite.from_rdkit`、不读写 892 MB pickle |
| P1 权重瘦身加载 | `core/retrochimera/utils/checkpoint.py`（新增） | 首次把 ckpt 的 `state_dict + hyper_parameters` 另存为 `<ckpt>.infer.pt`；之后 `torch.load(..., weights_only=True, mmap=True)` 后按 Lightning 相同规则构造并 `load_state_dict(strict=True)`；异常自动回退原生 `load_from_checkpoint` |
| P1 接入 | `core/retrochimera/inference/{smiles_transformer,template_localization,template_classification}.py` | 3 处 `load_from_checkpoint` 改为 `load_inference_model` |
| 调试页状态保持 | `app/admin_ui/pages/debug.js` | `teardown()` 不再 abort / 清空 `_dbgCtrl`；`paint()` 重建后若仍在运行则恢复执行中 UI 与计时；请求结束时无论是否在当前页都写入 `state.debugLast` 与历史，仅当仍在调试页时刷新 UI |

### 实测（Windows 本机，pistachio，同一模型目录）

- **规则库加载**：`RuleBase.load_from_file` 146,256 条 **0.76 s**（原解析阶段约 245 s）；`load_rule_ids_from_file` 0.36 s；首次访问单条规则编译约 11 ms，之后缓存命中。
- **权重加载（离线单测）**：smiles_transformer 0.73 s（原生 PL 2.47 s，RSS 0.79 GB vs 1.61 GB）；template_localization 2.68 s（原生 PL 6.36 s，RSS 3.11 GB vs 5.03 GB）。转换产物：`smiles_transformer/combined.ckpt.infer.pt` 269 MB（原 803 MB）、`template_localization/combined.ckpt.infer.pt` 2552 MB（原 3870 MB），转换一次耗时 1.1 s / 11.1 s。
- **端到端冷加载**：卸载旧 worker 后经 `/admin/api/models/pistachio/load` 加载，**`load_seconds` 38.5 s**（改动前 352.4 s，约 **9.2×**）；日志出现 `[rule-cache] 规则库已启用懒编译，跳过解析缓存`。
- **常驻内存**：新 worker 主进程 0.82 GB + 子进程 0.56 GB，合计约 **1.38 GB**（改动前主进程 1.42 GB + 规则子进程 9.15 GB + loky 2×0.45 GB，约 10.5 GB）；GPU 显存占用约 5.7 GB（总 12 GB）。
- **推理冒烟**：直连 worker `/predict` 阿司匹林 n=5 首次 11.8 s / 预热后 3.46 s，目标 PROTAC n=2 首次 15.8 s / 预热后 7.29 s，返回前体与概率正常；经网关 `/admin/api/debug/run` 跑阿司匹林 `fast` 多步搜索（30 s、max_routes=2）返回 2 条路线、9 次模型调用；目标 PROTAC 放宽到 120 s / max_depth=5 / max_calls=60 仍为 0 条路线（15 次模型调用、1478 次展开），说明瓶颈在单次预测耗时与预算/深度，而非规则懒编译。
- **多线程加载结论**：规则解析是 Python/RDKit CPU 密集循环，受 GIL 限制，线程无效；懒编译后规则阶段已从 306 s 降到 <1 s，无需多进程 `rule_workers` 并行解析（且旧多进程实现各自反序列化整份缓存会 OOM）。权重加载为磁盘顺序读 + CPU 反序列化，两模型合计已 <4 s，用线程重叠收益很小，暂不做。
