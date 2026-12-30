# Hugging Face 逆合成资源调研报告

> 调研时间：2026-12-27（数据为当日快照，下载量/点赞数会变化）
> 场景：RetroSyn 模型后端（`model-backend`，`retrosyn-infer`）选型参考
> 结论先行：
> 1. `Zenodo-ML/Can-SMILES-Fragmentation-Retrosynthetic-String-Blocks` **不是一个可用于逆合成预测的模型**：它是 Hugging Face **dataset**，里面的 "retrosynthetic analysis" 用的是基于 SMARTS 规则的 **R-BRICS** 算法，不是神经网络；配套的 MolGPT 检查点是无条件分子生成模型，也不是逆合成模型。可以下载做数据/预处理研究（CC-BY-4.0），但**不能直接拿来当逆合成模型用**，不建议接入 RetroSyn。
> 2. Hugging Face 上**没有官方 RetroChimera 权重**（微软只放在 GitHub + figshare + Microsoft Foundry）；能拿来的是第三方重新封装的社区镜像数据集 `Ian-L/backwards-models-v2`，格式是 syntheseus bundle，非官方 zip。
> 3. HF 上的逆合成模型大致分四类：T5 序列模型（`ReactionT5v2` 系，最轻、最好接）、单步 LLM（`C3LM` / `DianShi-RetroStepLM` / `RetroDFM-R` / `granite-chem` 等，5–16 GB，需新增 `transformers` 依赖）、多步 Agent（`RetroAgent` / `RetroPlanner` / `ReTRACE`，只是策略权重，需要整套工具服务）、以及实验性小模型。
> 4. 若要给 RetroSyn 再加一个开源逆向模型，**唯一低风险候选是 `sagawa/ReactionT5v2-retrosynthesis-USPTO_50k`**（MIT、758 MB、T5 小模型、USPTO-50k top-1 71.2% / top-5 88.2%）；其余 LLM 系要么体积大、要么没有概率输出、要么需要额外推理框架。

---

## 一、用户问的那个仓库：`Zenodo-ML/Can-SMILES-Fragmentation-Retrosynthetic-String-Blocks`

### 1.1 它是什么

| 项 | 值 |
| --- | --- |
| HF 类型 | **Dataset**（不是 model，没有权重、没有 `config.json`、没有推理接口） |
| 作者 | Etienne Reboul、Harish Prabakaran、Antoine Taly（Université Paris Cité / CNRS，另有 McGill 的 Jérôme Waldispühl） |
| 原始出处 | Zenodo record **21175959**，DOI `10.5281/zenodo.21175959`，2026-07-05 创建，CC-BY-4.0 |
| 对应论文 | bioRxiv 预印本 *Can SMILES be fragmented into a concatenable ordered sequence of retrosynthetically interesting string block?*（`10.64898/2026.08.25.747180`） |
| 许可 | CC-BY-4.0（可分发/商用，需署名） |
| 体积/规模 | 128.6 MB（3 个 parquet），共 2,406,525 行 |
| 下载量 | 41（HF dataset，2026-12-27 快照；0 点赞） |

三个配置（都是 `train` split，无验证/测试集）：

| config | 文件 | 行数 | 列（字段） | 说明 |
| --- | --- | --- | --- | --- |
| `blocked_smiles`（默认） | `blocked_smiles.parquet` 100.4 MB | 1,936,962 | `ref_smiles`, `smiles`, `smiles_blocked`, `mem_score`, `unique_id_seq`, `retro_bond_ratio`, `nb_block_cq_ok`, `fragmentation_success`, `retrosynthetic_success` | 对 MOSES 全量分子做"随机 SMILES 采样 + 按断键位置切块"的结果 |
| `mcts_results` | `mcts_results.parquet` 23.0 MB | 349,918 | `smiles`, `score`, `n_blocks`, `fragment_ids`, `canonical_smiles` | 用块 SMILES 做 MCTS 从头设计的采样结果 |
| `unique_fragments` | `unique_fragments.parquet` 5.3 MB | 119,645 | `block`, `can_smiles`, `unique_id`, `begin_tag`, `end_tag`, `MolWt`, `nHDonors`, `nHAcceptors`, `nRotatableBonds`, `CrippenlogP`, `TPSA`, `status`, `first/last_connected_can_idx` | 去重后的"字符串块"库 |

数据质量（HF 数据集统计接口实测）：

- `fragmentation_success` / `retrosynthetic_success`：True 1,928,855 条、False 8,107 条（成功率 **99.58%**），即 85% 的 MOSES 分子能实现"完全覆盖所有逆合成断键"的字符串块切分。
- `nb_block_cq_ok`：中位数 5（每条分子平均切成 5 块左右）；`retro_bond_ratio` 中位数 1.0。

### 1.2 为什么不能当"逆合成模型"用

- 论文里"自动逆合成分析"用的是 **R-BRICS**（revised BRICS，基于 SMARTS 的官能团/键规则断键，Zhang et al., *ChemMedChem* 2023），**不是学习模型**；`retrosynthetic_success` 表示"这个分子的某条 SMILES 能在字符串上把 R-BRICS 给出的所有可断键位置切开"，是**字符串表示层的性质**，与"预测前体分子"是两回事。
- 它配套的 MolGPT 检查点刻在**另一个 Zenodo 文件** `checkpoints_molgpt.zip`（749.4 MB，md5 `78ea1048b0e525af521b51ca3efc413b`）里，解压只有 3 个 `.pt`：`molgpt_smiles_selection.pt`（77 MB）、`molgpt_block.pt`（811 MB）、`molgpt_classic.pt`（26 MB），**MolGPT 是无条件 de novo 分子生成模型**（8 层 decoder，约 600 万参数），不是逆合成模型。HF 上的这个 dataset 只搬了 3 个 parquet，**不含 checkpoint**（README 提到的 zip 在 Zenodo 上，不在 HF）。
- 论文自己的结论也偏负面：把 block 当 LLM 的 token 会因词表膨胀（119,645 个 block）导致性能下降，只有"用分块算法选出 SMILES、仍用默认 SMILES 分词器"才带来收益。对我们的后端没有直接可复用的推理能力。

### 1.3 能不能用 / 怎么用

| 问题 | 回答 |
| --- | --- |
| 能下载吗 | 能。HF 直链 `https://huggingface.co/datasets/Zenodo-ML/Can-SMILES-Fragmentation-Retrosynthetic-String-Blocks/resolve/main/<file>.parquet`；或 Zenodo `https://zenodo.org/api/records/21175959/files/<file>/content`。本机测过 Zenodo 对 `checkpoints_molgpt.zip` 支持 `Range`（206 Partial Content），断点续传可行 |
| 许可允许吗 | 允许（CC-BY-4.0，署名即可；商用也允许） |
| 对 RetroSyn 有用吗 | **没有直接用途**（不能产出反应预测）。潜在间接用途只有两个实验方向：① `unique_fragments` 的 block 库做自定义 tokenizer/特征；② `smiles_blocked` 做"可断键 SMILES"作为模型输入的对比实验。论文结论对这两个方向都不算乐观 |
| 建议 | **不下载、不接入**。如果做研究想复现，`pip install datasets` 后 `load_dataset("Zenodo-ML/Can-SMILES-Fragmentation-Retrosynthetic-String-Blocks", "unique_fragments")` 即可；本机 `runtime/python.exe` 目前没有 `datasets`/`pyarrow`，需要另装（不进后端运行环境） |

### 1.4 附：Zenodo 上同项目的其他文件（如需完整复现）

| 文件 | 大小 | 作用 |
| --- | --- | --- |
| `checkpoints_molgpt.zip` | 749,359,576 B | 3 个 MolGPT 检查点 |
| `molgpt_samples.zip` | 38,446,243 B | MolGPT 采样结果 |
| `blocked_smiles.parquet` | 162,478,004 B | Zenodo 原版（比 HF 版大，HF 版做了重编码） |
| `mcts_results.parquet` | 22,966,589 B | 同上 |
| `unique_fragments.parquet` | 5,259,778 B | 同上 |

另外 Zenodo `18874641`（DOI `10.5281/zenodo.18874641`）是该论文的"MOSES 全量随机 SMILES 枚举"数据集：99 个 parquet，每片 370–780 MB，合计约 47 GB，**体积很大，不建议下载**。

---

## 二、Hugging Face 上有哪些逆合成相关的模型

检索口径：`GET https://huggingface.co/api/models?filter=retrosynthesis` → **52 个模型**（合计下载 45,372 次）；另用 `search=retrosynthesis / ReactionT5 / retro / reaction / chemistry / molecule` 交叉补漏。以下按"能不能用于单步逆合成预测"分类，**下载量为 2026-12-27 快照**。

### 2.1 经典序列模型 / T5 系（最轻、最容易接）

| 模型 | 体积 | 许可 | 下载 | 备注 |
| --- | --- | --- | --- | --- |
| `sagawa/ReactionT5v2-retrosynthesis-USPTO_50k` | 758 MB | MIT | 367 | **USPTO-50k 微调**；卡片自报 USPTO-50k top-1 71.2% / top-2 81.4% / top-3 84.9% / top-5 88.2%。基于 T5-base 结构（12 层、d_model 768、词表 268 的 SMILES 专用 tokenizer），单文件 758 MB、按 fp32 推算约 1.9 亿参数 |
| `sagawa/ReactionT5v2-retrosynthesis` | 758 MB | MIT | 444（5 赞） | 在 ORD 上训练 + USPTO-50k test 去泄漏；卡片自报在 USPTO-50k 上只有 top-1 13.8% / top-5 26.2%（分布外），论文见 *J. Cheminform.* 2025, 17:126 |
| `sagawa/ReactionT5v2-forward` | 758 MB | MIT | 1604（7 赞） | **正向**（反应物→产物），不是逆合成；同族还有 `sagawa/ReactionT5v2-yield` |
| `QizhiPei/3d-molt5-base-uspto-retro` | 978 MB | MIT | 12 | 3D-MolT5（arXiv:2406.05797），用 3D 结构信息做条件；权重为 `pytorch_model.bin` |
| `OsBaran/t5-base-retrosynthesis-fast-prototype` | 851 MB | apache-2.0 | 16 | 1 epoch 原型，卡片无有用指标 |
| `sagawa/ReactionT5v1-retrosynthesis` | 965 MB | MIT | 67 | 旧版，卡片自己标注"精度更差，请用 v2" |
| `Aurigene-AI/ReactionT5v2-retrosynthesis` / `introvoyz041/...` / `Iambackup/...` | 758 MB | MIT | 22 / 12 / 9 | ReactionT5v2 的 fork/镜像，无新东西 |
| `ali1810/retrosynthesis-opennmt` | 85 MB | MIT | 0 | OpenNMT 老式 seq2seq，84 MB `rxn_model_step_8000.pt`，无模型卡 |

### 2.2 单步逆合成 LLM（体积大、需新增 `transformers` 依赖）

| 模型 | 基座 / 体积 | 许可 | 下载 | 要点 |
| --- | --- | --- | --- | --- |
| `insilicomedicine/C3LM` | LFM2-2.6B / 5.2 GB | **LFM Open License v1.0（非 OSI 开源）** | 27 | CREED + USPTO-full SFT；输出格式特殊（输入要先做 `isolate_sequence()` 把 SMILES 切成 `<sm_C>` 这类 token，答案包在 `<smiles>` 里）；config 要求 `transformers>=5.0` |
| `DianShiGroup/DianShi-RetroStepLM-Direct` | Qwen3-4B-Base / 7.7 GB | apache-2.0 | 49 | 中间标签（synthon + leaving group）监督，无需模板检索；推荐 vLLM beam search；config 要求 `transformers>=4.57.6`；有配套 `DianShiGroup/DianShi-RetroPlanSystem-Assets` 数据集 |
| `OpenDFM/RetroDFM-R-8B` | Qwen3-8B / 15.6 GB | **apache-2.0**（旧版 `RetroDFM-R-v0-8B` 是 GPL-3.0，别拿错） | 54 | RL + CoT 推理，答案在 `<answer>`；arXiv:2507.17448；同族 MLX/GGUF 可在 `introvoyz041` / `mradermacher` 下找到 |
| `KU-AGI/RetroReasoner-RL` | Qwen3-8B / 15.6 GB | apache-2.0 | 35 | 模型卡"coming soon"；注意 `KU-AGI/RetroReasoner-RoundTrip-8B` 是**正向**模型，别混 |
| `ibm-research/granite-chem` | Granite-3.3-8B / 16.0 GB | apache-2.0 | 335 | 多任务（逆合成/正向/NMR/问答），可 `enable_thinking=False`；有在线 Space；arXiv:2612.15588 |
| `rhoahndur/retrosynthesis-qwen3-4b` | Qwen3-4B / 7.8 GB | apache-2.0 | 26（GGUF 变体 166 / 296） | GRPO + RDKit 奖励，USPTO-50K 数据；输出纯 SMILES |
| `LOGOS-Hub/LOGOSv1-8B`（+ 1B/3B/v1.5） | Qwen3/Llama 类 / 15.6 GB | cc-by-4.0 | 54（19 赞） | 通用科学语言模型，含逆合成能力但非专精；GGUF 变体下载很高（`mradermacher/LOGOSv1.5-*` ~2500–15700） |
| `kssrikar4/RetroGPT` | 自定义 Transformer / 294 MB | MPL-2.0 | 12 | 需 `trust_remote_code`；卡片称 top-1 59.2%（自建测试） |
| `Sumeetkulk/numol-retrosynthesis-merged-model` | ChemDFM 13B 合并 / 15.3 GB | **AGPL-3.0** | 8 | 基于 `Sumeetkulk` 的 Numol；许可对商用不友好 |

### 2.3 多步规划 Agent（只有"策略权重"，不能单独推理）

| 模型 | 基座 / 体积 | 许可 | 下载 | 说明 |
| --- | --- | --- | --- | --- |
| `sxkdz/RetroAgent` | Qwen3-4B-Instruct / 7.7 GB | apache-2.0 | 44（2 赞） | AND-OR 图搜索的 agent 策略，必须配合它的 tool server；COLM 2026 |
| `KU-AGI/RetroPlanner` | gpt-oss-20b / **39.9 GB** | apache-2.0 | 25 | 控制"搜索板"的 20B MoE 策略，**不做单步预测**，需要 vLLM + 特定 TRITON kernel；配套 GitHub `KU-AGI/RetroPlanner` |
| `FineEnvs/retroenv-qwen3.8-27b-grpo`（+`-nothink`） | Qwen3.8-27B / 53 GB | apache-2.0 | 656（2 赞） | RetroEnv 环境 GRPO 后的合并 LoRA；配套 `LiteFold/RetroEnv-Curated` 数据集 |
| `jxtse/ReTRACE-27B-latest` | Qwen3.8-27B LoRA / 111 MB | apache-2.0 | 27 | 只是 LoRA adapter（`peft`），需配基座；arXiv:2610.24744 |
| `perrylin315/RetroTrace-models` | DeepSeek-R1-Distill-7B 资产包 / 319 MB | mit | 0 | 图预测器 + Edit/Product LoRA + reranker 的自定义打包，不是即用模型 |

### 2.4 其他 / 实验性 / 非即用

| 模型 | 许可 | 下载 | 说明 |
| --- | --- | --- | --- |
| `kssrikar4/Latent-Space-Retrosynthesis` | GPL-3.0 | 32 | 52 MB，`feature-extraction`，不是可直接预测前体的模型 |
| `jcorreia11/Rxn-SMARTS-Embeddings` | mit | 0 | SMARTS 自监督 embedding（RetroRules 酶反应模板），是特征模型不是预测器 |
| `sauravroy34/Olmo-1b-50k-retrosynthesis` | 无 | 0 | 26 MB LoRA，无模型卡 |
| `rxn4chemistry/rxn-sandbox` | openmdw-1.1 | 0 | 只是 RXN 的离线沙盒部署仓库（0 权重），不是模型 |
| `Protolaw/retrocomposite-models` | 无 | 0 | 空仓库，"为未来 checkpoint 预留" |
| `lowdown-labs/fela-chemistry` | other | 101 | gated，要申请，非主流 |
| `FineEnvs/...checkpoints` | apache-2.0 | 0 | 训练中间 checkpoint，未合并 |

### 2.5 RetroChimera：HF 上没有官方权重

- 官方发布渠道只有：GitHub `microsoft/retrochimera`（MIT）+ **figshare**（就是我们现有的 4 个 zip）+ Microsoft Foundry 目录。在 HF 搜 `retrochimera` **模型 0 条**。
- HF 上唯一相关的是第三方 Space `Corollary-Labs/retrochimera-online`（static 类型的前端页面，每天免费 3 次；不是权重，也不是可部署代码）。
- **社区镜像数据集**（推荐了解，但不建议直接当权重源）：
  - `Ian-L/backwards-models-v2`（194 下载，license `other`）：syntheseus 打包格式，含 `checkpoints/retrochimera_hybrid/{pistachio,uspto_50k,uspto_full}`、`retrochimera_template`、`retrochimera_transformer`、`reactiont5v2`、`aizynthfinder`、`askcos_*`（3 个变体）、`chemformer`、`rsgpt`；pistachio 的 `retrochimera_hybrid` 含 `smiles_transformer/model.safetensors`（269 MB）+ `template_localization/model.safetensors`（2.55 GB）+ `aux/`、`manifest.json`、`SHA256SUMS`。
  - README 明确提示：**ASKCOS Reaxys 衍生的模型是 CC-BY-NC-4.0（非商用）**，其它上游模型可能有更严格条款；`Ian-L/syntheseus-runtime` 数据集整体是 **CC-BY-NC-4.0**。
  - 实测从本机拉该数据集速度约 **178 KB/s**（30 秒 5.4 MB），非常慢；而 figshare → `ndownloader.figshare.com` 虽然也慢（约 50 KB/s），但官方 zip 的 MD5 与格式更可信。
  - 结论：**RetroChimera 仍以官方 figshare zip 为唯一可信来源**，社区镜像只适合"批量/离线"研究，且商用要逐项核对 `manifest.json` 的许可。

### 2.6 附：HF 上带 `retrosynthesis` 标签的数据集（33 个）

| 数据集 | 许可 | 下载 | 规模/用途 |
| --- | --- | --- | --- |
| `insilicomedicine/CREED` | **CC-BY-NC-4.0** | 394 | >2200 万反应，虚拟合成穷举枚举 |
| `insilicomedicine/URSA-benchmarking-sets` | apache-2.0 | 877 | 逆合成 benchmark 集 |
| `insilicomedicine/chemcensor` | — | 772 | ChemCensor 相关 |
| `LiteFold/RetroEnv-Curated` | cc-by-4.0 | 921 | RL 环境任务（10K–100K） |
| `LiteFold/RetroEnv` | — | 857 | 同上 |
| `DianShiGroup/DianShi-RetroPlanSystem-Assets` | other | 98 | 多步规划运行资产 + 测试目标 |
| `QizhiPei/e3fp-mol-instructions-retrosynthesis` | — | 290 | 128,684 条指令微调样本 |
| `QizhiPei/e3fp-mol-instructions-forward-reaction-prediction` | — | 386 | 正向 |
| `OsBaran/Retrosynthesis_Dataset` | — | 317 | 22,124 条（字段 `input_polymer`，偏聚合物） |
| `MalavP/USPTO-3M` / `pingzhili/uspto-50k` / `pingzhili/uspto-full` | 各自 | 627 / 3210 / 8235 | 训练底料 |
| `open-reaction-database/ord-data` | cc-by-sa-4.0 | 17,863 | ORD 原始反应库 |
| `Solshine/organic-chemistry-synthesis-planning-corpus` | other | 828 | **gated**，要登录申请 |
| `rhoahndur/retrosyn-targets` | — | 50 | 35k/5k/10k 指令对 |

---

## 三、与 RetroSyn 后端的适配性评估

### 3.1 当前后端的事实约束

- 模型入口：`app/services/model_runtime.py` 的 `MODELS` 只有 3 个逆向模型（`pistachio` / `uspto50k` / `uspto_full`），加载方式写死 `RetroChimeraModel(model_dir=path)`，预测接口返回 `syntheseus` 的 `SingleProductReaction`（`{"reaction": str(p), "probability": p.metadata["probability"]}`）。
- 多步搜索依赖 syntheseus 的 `ReactionModelLogProbCost`、MCTS/Retro*/PDVN 等，**上层要的是每条候选反应的标量概率**，不是一条自由文本。
- 便携运行时实装：`torch 2.2.2+cpu`、`rdkit 2023.09.6`、`syntheseus 0.8.0`；**没有 `transformers`、`safetensors`、`pyarrow`、`datasets`**（实测 import 失败）。`syntheseus.reaction_prediction.inference` 内置封装里也**没有** T5/ReactionT5 类，只有 Chemformer/GLN/Graph2Edits/LocalRetro/MEGAN/MHNreact/RetroKNN/RootAligned/RetroChimera 等。
- 内存/显存守卫：`uspto50k` 约 2.6 GB 内存、`pistachio` 约 10.5 GB 内存；`lazy_load=false`、`max_resident=3`、单模型加载进独立 worker 进程。

### 3.2 四类 HF 资源接入代价

| 类别 | 代表 | 接入代价 | 结论 |
| --- | --- | --- | --- |
| T5 单步序列模型 | `ReactionT5v2-retrosynthesis-USPTO_50k` | **低**：新增 `transformers`+`safetensors` 依赖（约几十 MB），写一个 `T5BackwardReactionModel` 包装把 beam 分数转成概率，再注册进 `MODELS`。模型 758 MB，CPU 可跑 | **可行，推荐作为下一步实验** |
| 单步 LLM | `C3LM` / `DianShi-RetroStepLM` / `RetroDFM-R` / `granite-chem` / `qwen3-4b` | **中高**：5–16 GB 权重；bf16 需要 GPU（CPU 上 4B 模型推理要几十秒/条）；输出是自然语言 + `<answer>`/`<smiles>` 需要正则抽取；**没有校准概率**，多步搜索的 `LogProbCost` 只能拿 token log-prob 近似；各模型 chat template / prompt 完全不同；且 `C3LM` 的 `config.json` 写 `transformers_version: 5.0.0`、`DianShi` 写 `4.57.6`，与现有 `torch 2.2.2 + cu121` 的固定组合有兼容风险（升级 torch 会破坏 CPU/GPU 换装链路） | 暂不建议进主流程；可作为"可选增强"独立 worker |
| 多步 Agent | `RetroAgent` / `RetroPlanner` / `ReTRACE` | **高**：本身不是单步模型，需要 tool server / AND-OR 内存图 / 特定 vLLM kernel（`RetroPlanner` 要 TRITON MoE 后端，否则输出乱码），与 RetroSyn 自己的搜索框架重复 | 不适配 |
| 数据集 / 特征模型 | `Can-SMILES-...`、`CREED`、`URSA`、`Rxn-SMARTS-Embeddings` | 不涉及推理接口；可用于评测或微调 | 仅研究用途 |

### 3.3 若要接，推荐的具体动作（按优先级）

1. **`sagawa/ReactionT5v2-retrosynthesis-USPTO_50k`（首选）**
   - 许可 MIT、758 MB；输入是 canonical SMILES 字符串，输出前体 SMILES（点分隔）；
   - 需要给 `syntheseus` 写一个薄封装：`model.generate(..., num_return_sequences=k, output_scores=True)` → 取每个 beam 的 score → softmax 成 `probability` → 构造成 `SingleProductReaction`；
   - 词表只有 268 个 token（SMILES 原子级 tokenizer），实现简单；
   - 在现有 CPU 环境跑得动（按 758 MB fp32 约 1.9 亿参数估），可作为一个"轻量备选"，与 `uspto50k`（RetroChimera，2.6 GB 内存）形成档位。
2. **`QizhiPei/3d-molt5-base-uspto-retro`（备选）**：MIT、978 MB，但需要额外提供 3D 构象/原子特征，输入准备复杂。
3. **`OpenDFM/RetroDFM-R-8B`（实验）**：若已有 GPU 环境（≥16 GB 显存），许可干净（apache-2.0）、有 CoT 可解释输出，但只能当"重排/补充候选"，不要替换主模型。
4. **不建议**：`C3LM`（LFM 非开源许可）、`numol`（AGPL-3.0）、`RetroPlanner`/`RetroAgent`（架构不匹配）、`RetroChimera` 的社区镜像（许可混杂、格式二次封装、速度慢）。

### 3.4 风险提示

- 现有运行时没有 `transformers`/`safetensors`，**首次接入 T5 需要新增依赖**：预计 `transformers`+`tokenizers`+`safetensors`+`huggingface_hub` 约 40–60 MB 下载；要同步更新 `scripts/bootstrap.py` 的 `REQUIRED_PACKAGES` 并验证 CPU/GPU 两种 torch 组合。
- HF 在本机的拉取速度不稳定：实测 API 正常（2.3 s），下载社区镜像约 178 KB/s（30 s 拿 5.4 MB）—— 而 figshare 官方 `ndownloader.figshare.com` 也仅约 50 KB/s。**若要把 T5 权重做进"一键安装"，建议同时提供自建镜像**（复用 README 5.4 的 `RETROSIN_MODEL_MIRROR` 思路，按 `{name}` 模板托管 `model.safetensors` + 配置文件）。
- 内存/显存前置：T5 模型（约 0.6B 参数，fp32 约 2.4 GB）在 CPU 上预计 2–3 GB 内存，需实测是否触发 0.8 GB 余量的内存守卫。

---

## 四、结论一览

| 问题 | 结论 |
| --- | --- |
| `Zenodo-ML/Can-SMILES-Fragmentation-Retrosynthetic-String-Blocks` 能不能用 | **不能当逆合成模型**。它是 CC-BY-4.0 的**数据集**（3 个 parquet，128.6 MB，240 万行），靠 R-BRICS 规则断键，不是预测模型；配套 MolGPT 是无条件生成模型，也不在 HF 仓库里 |
| 有没有其他途径保存 / 用它 | 有：HF 直链或 Zenodo 21175959；但建议不下载、不接入 |
| HF 上有没有官方 RetroChimera | **没有**；官方只在 GitHub（MIT）+ figshare + Microsoft Foundry。HF 只有第三方 Space（试用）和社区 syntheseus 打包镜像 `Ian-L/backwards-models-v2` |
| HF 上最值得看的逆合成模型 | `sagawa/ReactionT5v2-retrosynthesis-USPTO_50k`（MIT，758 MB，top-1 71.2 / top-5 88.2%）、`QizhiPei/3d-molt5-base-uspto-retro`（MIT，978 MB）、`OpenDFM/RetroDFM-R-8B`（apache-2.0，15.6 GB） |
| 什么时候需要动代码 | 只有当要新增 T5/LLM 模型时才需要改 `model_runtime.py` + `bootstrap.py` 依赖；这份报告本身**不修改任何代码** |

---

*数据来源：Hugging Face API（`/api/models`、`/api/datasets`、`/api/models/{id}/tree/main`、`/api/spaces`）、datasets-server `?config=...`、Zenodo API（record 21175959 / 18874641）、bioRxiv 全文（`10.64898/2026.08.25.747180`）、微软 RetroChimera 博客（2026-09-21）。下载量/点赞数为 2026-12-27 快照。*
