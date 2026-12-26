# retrosyn model-backend（retrosyn-infer）

RetroSyn 模型服务（RSIP v1）：**本地自用 API 为主，共享算力（Provider）为辅**。
只负责逆合成模型（单步预测 / 多步路线搜索 / 正向可行性 / 化学工具 / OCR），不存业务数据与 LLM Key。

- 网关 `:8001` 秒起（不 import torch），多模型常驻在独立 worker 子进程（127.0.0.1:8111/8112/8113）
- 请求带 `model` 参数即可切换模型（不重复加载）；支持按配置预加载 / 懒加载 / 手动加载 / 卸载
- 自带**本机管理后台** `http://127.0.0.1:8001/admin`（概览 / 用量管理 / 模型管理 / 算力共享 / 任务中心 / Key 管理中心 / 接口文档 / 日志 / 设置·接入）；「接口文档」菜单提供每个模型的能力与资源估算、四种模式的完整请求参数与返回数据格式、错误码和可复制示例，数据由 `GET /admin/api/docs` 实时生成
- 框架设计见 `../docs/retrosyn/17-model-side-framework.md`

## 快速启动（Windows 本机）

```bat
cd E:\retrosyn\model-backend
scripts\start-model.cmd
```

`start-model.cmd` 默认使用 conda 环境 `retrochimera`、模型目录 `F:\retrochimera\models`、端口 `8001`。
也可以手动启动（PowerShell / Git Bash）：

```bash
cd E:/retrosyn/model-backend
export PATH="/c/ProgramData/miniconda3/envs/retrochimera/Library/bin:/c/ProgramData/miniconda3/envs/retrochimera/Scripts:$PATH"
export RETROSIN_MODELS_DIR="F:/retrochimera/models"
python -m uvicorn app.main:app --host 0.0.0.0 --port 8001
```

启动后打开管理后台：<http://127.0.0.1:8001/admin>。**首次访问需设置管理密码**（PBKDF2 哈希存入 SQLite；也可预设 `RETROSIN_ADMIN_TOKEN` 覆盖），之后每次进入均需输入密码；会话令牌 7 天有效，改密后旧会话立即失效。

**忘记管理密码**：在模型机本地执行 `python scripts/reset-admin-password.py --new-password 新密码`（或 `--reset` 清除密码，下次打开 `/admin` 重新设置），无需旧密码、不重启网关、不影响 API Key 与用量数据；也可设置环境变量 `RETROSIN_ADMIN_TOKEN` 后重启网关直接登录。

## Linux 服务器部署

代码与进程模型不依赖 Windows，可直接部署到 Linux（Ubuntu 22.04+ / CUDA 12.1）：

```bash
# 1) 安装 conda 环境（torch 2.2.2+cu121、retrochimera、syntheseus、rdkit、fastapi、uvicorn、psutil）
#    模型权重与规则库放到服务器目录，例如 /data/retrochimera/models
export RETROSIN_MODELS_DIR=/data/retrochimera/models
export RETROSIN_DATA_DIR=/data/retrosyn/model-backend/data
export RETROSIN_RULE_WORKERS=2        # 每个规则服务进程约 4~5GB 内存，按内存调整
cd /opt/retrosyn/model-backend

# 2) 可选：预生成规则解析缓存（把 SMARTS 解析从首次加载移到准备阶段）
python scripts/build_rule_cache.py

# 3) 启动网关（也可 systemd 托管，指定 User/WorkingDirectory/Environment）
bash scripts/start-model.sh
```

- 网关对外只监听 `RETROSIN_HOST:RETROSIN_PORT`（默认 `0.0.0.0:8001`），worker 仅绑定 `127.0.0.1:8111~8114`；Linux 上每个 worker 使用独立进程组，卸载/取消会连带终止其规则子进程。
- 规则缓存位于 `$RETROSIN_DATA_DIR/rule_cache/`，可在部署时一并拷贝过去（以 `template_lib.json` 的 size+mtime 为指纹，版本变化自动失效）。
- Linux 默认 `fork` 启动规则子进程，worker 主进程会预装缓存补丁，子进程继承后同样命中缓存并上报真实进度。
- 远程访问管理后台与 `/v1`：设置 `RETROSIN_ADMIN_TOKEN`（管理密码）与 `RETROSIN_INFER_TOKEN`，并在管理后台创建 API Key；本机回环不再免 Key（默认 `api_key_required=true`）。

## 前端 / 后端如何接入（像大模型 API 一样）

1. 在管理后台「Key 管理中心」新建 API Key（`sk-rs-...`）；首次设置管理密码时会自动生成一把默认 Key，可直接复制填入主服务 `RETROSIN_INFER_TOKEN`。
2. 配置两件事：
   - Base URL：`http://<模型机>:8001`
   - API Key：`sk-rs-...`（`Authorization: Bearer <key>`，也兼容 `X-API-Key`）；**默认强制鉴权（含本机回环）**，所有 `/v1` 调用按 Key 记入「用量管理」；可在「Key 管理中心」临时关闭强制 Key（仅本机匿名可用）
3. **先主动获取当前已启动、可直接调用的模型**：
   ```bash
   curl http://127.0.0.1:8001/v1/models/available -H "Authorization: Bearer <API Key>"
   curl http://127.0.0.1:8001/v1/hardware   # 实时设备内存/CPU/GPU 与推荐运行模型
   ```
   返回的 `models` 是**当前已启动**的模型（最多 4 个：3 个逆合成 + 1 个独立正向），`assigned_model` 为默认指派模型；每项同时给出 `load_seconds`（启动耗时）与 `last_call_ms`（最近调用耗时）。
   请求里省略 `model` 用指派模型，带 `model` 可在 `models` 列表内任选；**请求未启动模型直接 403 `MODEL_NOT_READY`，不会自动加载**（默认 `lazy_load=false`）。模型加载/卸载仅限管理后台，`POST /v1/models/load|unload` 始终 403。
4. 发起请求：

```bash
# 统一入口：单步 / 多步 / 独立正向预测 / 路线可行性共用 /v1/infer，用 mode 与参数区分
curl -X POST http://127.0.0.1:8001/v1/infer \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <API Key>" \
  -d '{"mode": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}'
# 同一入口做多步搜索（省略 mode 且带 max_routes 时也会自动判定为 search）
curl -X POST http://127.0.0.1:8001/v1/infer \
  -H "Content-Type: application/json" \
  -d '{"mode": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}'
# 多步搜索使用预设（fast 等价上游 CLI 默认，同进程复用模型，默认零落盘，统计随响应返回）
curl -X POST http://127.0.0.1:8001/v1/infer \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <API Key>" \
  -d '{"mode": "search", "preset": "fast", "model": "uspto50k", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60, "stop_on_first_solution": true}'
# 独立正向模型：自己写反应物，直接预测产物（可选 product 做命中校验）
curl -X POST http://127.0.0.1:8001/v1/forward \
  -H "Content-Type: application/json" \
  -d '{"reactants": "CC(=O)OC(=O)C.Oc1ccccc1C(=O)O", "top_k": 5}'
# 同一入口做路线可行性评分（需已加载独立正向模型 forward_pistachio）
curl -X POST http://127.0.0.1:8001/v1/infer \
  -H "Content-Type: application/json" \
  -d '{"mode": "feasibility", "steps": [{"product": "CC(=O)Oc1ccccc1C(=O)O", "reactants": ["CC(=O)Cl", "O=C(O)c1ccccc1O"]}], "top_k": 5}'

# 异步作业（CoreFlow 现有用法；不传 model 即使用指派模型）
curl -X POST http://127.0.0.1:8001/v1/jobs \
  -H "Content-Type: application/json" \
  -d '{"kind": "predict", "params": {"smiles": "CC(=O)Oc1ccccc1C(=O)O"}}'
curl http://127.0.0.1:8001/v1/jobs/<job_id>
# SSE 进度流（支持 Last-Event-ID 断点续传）
curl -N http://127.0.0.1:8001/v1/jobs/<job_id>/events
```

Node 端（CoreFlow）继续使用 `RETROSIN_INFER_URL=http://127.0.0.1:8001` 与 `RETROSIN_INFER_TOKEN`；请求体 `model` 可省略（用指派模型）或指定 `GET /v1/models/available` 返回的已启动模型。统一信封返回 `elapsed_ms` / `call_ms`（调用耗时）、`queue_ms`（排队耗时）与 `load_seconds`（模型启动耗时）。

## 接口一览（RSIP v1）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/v1/health` | 公开健康检查：版本、模型就绪数、队列、共享算力状态 |
| GET | `/v1/hardware` | 设备内存 / CPU / GPU / 磁盘 + 各模型可运行性与推荐排序 |
| GET | `/v1/models/available` | **调用方获取本机可用模型**：`assigned_model` / `models` / `allow_model_switch` / 硬件摘要 |
| GET | `/v1/models` | 模型目录 + 实时状态（含 `runtime` 旧字段与 `data[]` OpenAI 风格） |
| POST | `/v1/models/load` | 默认 403（使用者不可切换模型）；仅后台开启 `allow_model_switch` 后允许 |
| POST | `/v1/models/unload` | 默认 403（使用者不可切换模型）；仅管理后台可变更模型状态 |
| POST | `/v1/infer` | **统一推理入口**：`{model?, mode?: "predict"\|"search"\|"feasibility"\|"forward", ...}` → `{ok, mode, model, job_id, elapsed_ms, result}`；省略 mode 按参数自动判定 |
| POST | `/v1/predict` | 同步单步预测（兼容别名，旧返回形状） |
| POST | `/v1/search` | 同步多步路线搜索（兼容别名，旧返回形状） |
| POST | `/v1/forward` | 独立正向预测（等价于 `mode="forward"`，返回 `result.products`） |
| POST | `/v1/jobs` | 异步作业 `{kind: "predict"\|"search"\|"feasibility"\|"forward", params, model?, client_request_id?}` |
| GET | `/v1/jobs/{id}/events` | SSE 作业进度流（`snapshot/progress/log/done/failed/cancelled`，支持 `Last-Event-ID`） |
| GET | `/v1/jobs/{id}` | 作业状态/进度/结果/错误 |
| POST | `/v1/jobs/{id}/cancel` | 取消作业 |
| GET | `/v1/me` | 当前 Key 归属、今日用量、每日配额 |
| POST | `/v1/chem/parse\|depict\|descriptors\|ocr` | 化学工具（与模型无关） |
| — | `/admin`、`/admin/api/*` | 管理后台（需管理密码登录） |

错误统一返回 `{ "ok": false, "error": "人话消息", "message": "...", "detail": "...", "code": "MODEL_NOT_READY" }`。

## 模型预判、指派与常驻

- **加载前预判**：启动 worker 前读取实时可用内存与空闲显存，按模型峰值估算 + 安全余量判断（`RETROSIN_MEMORY_GUARD=true`），不足直接返回 503 `INSUFFICIENT_MEMORY` / `NO_GPU`，**绝不启动进程**；关闭守卫时仅去掉余量，仍按裸峰值硬拦。正向模型加载前同样预判。
- **硬件推荐**：`GET /v1/hardware` 或 `GET /admin/api/hardware` 返回 CPU / 内存 / GPU / 磁盘与各模型的 `can_run_now` / `can_run_idle` / 推荐排序；管理后台「模型管理」直接显示推荐首选与资源不足原因。
- **首次启动自动推荐**：未手工配置 `RETROSIN_DEFAULT_MODEL` / `RETROSIN_PRELOAD_MODELS` 且数据库无默认模型覆盖时，网关首次启动会按硬件推荐首选自动设置 `default_model` 与 `preload_models`（只执行一次），之后重启不会覆盖你在后台的选择。
- **调用权限**：`RETROSIN_LOCAL_MODELS` 指定本机可调用模型（空 = 全部已登记模型）；`RETROSIN_ALLOW_MODEL_SWITCH=true`（默认）时可在 `GET /v1/models/available` 返回的已启动模型间用 `model` 参数选择，未启动模型直接报错；加载/卸载仅限管理后台。
- 默认按硬件推荐预加载一个模型（启用规则缓存后实测：`uspto50k` 约 21 秒、`pistachio` 约 98 秒；`uspto_full` 规则更多，仍需约 2~3 分钟）；其余按需加载。
- **加载提速（规则解析缓存）**：上游 `Rewrite.__getstate__()` 只保存 SMARTS 字符串，反序列化时会逐条重新用 RDKit 解析（pistachio 14.6 万条约占 2~4 分钟）。worker 的规则子进程会把已解析的 `Rewrite.__dict__` pickle 到 **`$RETROSIN_DATA_DIR/rule_cache/rewrite-<指纹>.pkl`**（默认 `data/rule_cache/`，以 `template_lib.json` 的 size+mtime 为指纹，规则库更新自动失效）；再次加载直接读缓存，无需重复解析。可提前运行 `python scripts/build_rule_cache.py` 预热，避免第一次加载还要顺带写缓存。
- **多步搜索模式（`search_backend`）**：`mode=search` 支持 `search_backend="resident"`（默认）与 `search_backend="cli"`（上游 CLI 等价模式），**两者共用同一个 `/v1/infer` 接口、同一个常驻 worker 进程与已加载模型**，无需额外启动、无需卸载常驻模型。上游 `core/retrochimera/cli/run_search.py` 底层同样是 `RetroStarSearch.run_from_mol` + `iter_routes_time_order`；CLI 等价模式只把估值切为上游默认的 `ConstantNodeEvaluator(0.0)`（`value_fn="constant"`），并在 `data/cli_search/<job_id>` 落盘 `stats.json` 与 `graph.pkl`（响应中 `result.cli_results_dir` 给出路径，2 天自动清理）。该模式固定 `algorithm=retro_star`、不支持 `use_forward_filter`；需要复杂度启发式或正向过滤时用默认的 `resident`。如需原样复现上游 CLI 进程，可手工运行 `python -m app.workers.cli_search_runner`。
- **真实进度与 ETA**：规则子进程通过 `$RETROSIN_DATA_DIR/state/rule-progress-<model>.json` 上报缓存读取字节数与规则重建条数（真实百分比），网关合并到 `/admin/api/models` 与 `/admin/api/overview` 的 `progress`/`phase`，并结合 `state/load_history.json` 的最近成功加载耗时给出 `eta_seconds`（预计剩余，估算值）；加载中后台每 1.2 秒静默刷新，完成后自动更新状态并提示，无需手动刷新页面。
- **GPU 与计算精度**：CUDA 可用时 worker 默认使用 `cuda:0`（RTX 4070 实测 `template_localization` 权重占约 3.7GB 显存），并启用 TF32 张量核（`torch.set_float32_matmul_precision("high")`）与 `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` 减少显存碎片。
- `RETROSIN_PRELOAD_MODELS=all` 可启动时加载全部已安装模型（需足够内存，守卫会拦截）。
- `lazy_load=false`（默认）：请求未启动模型直接报错，不自动加载；先调用 `GET /v1/models/available` 获取已启动模型。
- `max_resident`（默认 3，仅计逆向模型）超限时自动卸载最久未用且空闲的非默认模型；`idle_unload_s` 可设空闲卸载。
- **正向模型独立进程**：`forward_pistachio` 与逆向模型解耦，跑在独立 worker（端口 8114，与上游 `ForwardChimeraDeNovoModel` 独立 checkpoint 对齐），在管理后台「模型管理」单独加载/卸载，不作为可选逆合成模型、不参与注册上报：
  - `mode="forward"` / `POST /v1/forward`：直接预测自己写的反应物 → top-k 产物（`reactants` 支持 `"A.B"` 或数组，可选 `product` 做命中校验返回 `matched`/`score`/`status`）；
  - `mode="feasibility"`：调用独立正向 worker 对路线各步评分；
  - `mode="search"` + `use_forward_filter=true`：逆向 worker 通过 `ForwardHTTPProxy` 调用独立正向 worker，进程内不加载正向权重。
- 可行性过滤按 `RETROSIN_FORWARD_FILTER_BATCH`（默认 4）分块校验，且独立正向 worker 每次推理后释放 CUDA 缓存；早期 batch=8 且不释放缓存时实测常驻 RSS 达 14GB、显存近 10GB，会挤爆 loky 规范化子进程，优化后常驻 RSS 约 1.8GB、三进程并存仍剩 10GB 空闲显存。

## 搜索预设与细粒度参数

`preset` 统一多步搜索策略，所有档位共用同一常驻 worker 与已加载模型；`search_backend=cli/resident` 保留为旧别名（`cli → fast`，`resident → balanced`）：

- `fast`（默认）：`retro_star + constant + prevent_repeat_mol_in_trees=true`，等价上游 CLI；
- `balanced`：`retro_star + complexity`；`broad`：`bfs`；`verified`：在 `fast` 基础上启用独立正向模型过滤；
- `mcts`：上游 `MolSetMCTS + MolSetGraph`，`ReactionModelProbPolicy` 复用逆向模型、`HasSolutionValueFunction` 奖励、`pucb_bound`；路线提取沿 MolSetGraph 有向边还原反应步骤；
- `pdvn`：上游 `PDVN_MCTS + AndOrGraph`，可合成性/成本双价值与 `c_dead` 死胡同惩罚。

显式参数优先于预设，可覆盖 `value_fn`、`algorithm`、`use_forward_filter`、`and_node_cost_fn_class`、`limit_iterations`、`limit_graph_nodes`、`stop_on_first_solution`、`expand_purchasable_target`、`prevent_repeat_mol_in_trees`、`remove_stereo_from_targets`，以及 MCTS 的 `mcts_bound_constant` / `mcts_bound_function` / `mcts_min_num_visit_to_expand` / `mcts_value_constant` 与 PDVN 的 `pdvn_c_dead` / `pdvn_bound_constant` / `pdvn_value_syn_constant` / `pdvn_and_cost_constant`；`canonicalize_inventory` 为兼容开关（本服务库存比对始终 canonical）。MCTS/PDVN 不额外加载策略权重，固定关闭正向过滤，建议配合 `stop_on_first_solution=true` 与较短 `time_limit` 使用。详见后台「接口文档」。

## 共享算力（Provider）

默认关闭。在后台「算力共享」填后台服务器地址（如 `http://1.2.3.4:3000`）与 Provider Token 并启用后，模型侧会出站调用
`{server}/api/retrosyn/v1/provider/register|heartbeat|claim|jobs/{id}/progress|result|fail|release`。

- **只上报注册模型**：`RETROSIN_PROVIDER_MODELS`（后台「算力共享 · 注册上报的模型」）指定向服务端注册的模型，未指定时自动按硬件推荐注册；注册/心跳携带 `registered_models` / `shared_models`、逐模型内存·显存·能力估算与 `hardware` 摘要，服务端据此按节点情况配置调度；社区任务仅会派发给共享了所需模型的节点。
- **本地优先**：本地有作业或模型加载中时不接单（`idle_only=true`）；执行中本地来了任务会 `release` 回队。
- **异常不影响本地**：后台未实现（404）→ `unsupported`，Token 无效（401/403）→ `unauthorized`，连不上 → `offline`，5→10→20→40→60 秒退避重连，后台补齐接口后自动恢复。

## 目录结构

```
model-backend/
├─ app/
│  ├─ main.py                # 网关 FastAPI（组装路由、生命周期、错误处理）
│  ├─ config.py              # 环境变量 + .env 读取
│  ├─ errors.py              # AppError / 统一错误体
│  ├─ api/
│  │  ├─ deps.py             # Bearer / Admin 鉴权
│  │  └─ routes/{health,models,jobs,chem,admin}.py
│  ├─ admin_ui/              # /admin 静态页面（index.html / admin.css / admin.js）
│  ├─ services/
│  │  ├─ catalog.py          # 模型目录 / 安装检测 / 端口与资源需求
│  │  ├─ hardware.py         # 设备探测 + 内存/显存预判 + 模型推荐
│  │  ├─ access.py           # 本机可用模型与「不可切换模型」约束
│  │  ├─ runtime_config.py   # env 默认 + SQLite 覆盖
│  │  ├─ store.py            # SQLite：usage_events / users / kv / events
│  │  ├─ event_log.py        # 日志（写库 + 标准输出 + logging 桥接）
│  │  ├─ model_manager.py    # worker 进程池：加载/卸载/淘汰/内存守卫/监控
│  │  ├─ worker_client.py    # 网关 ↔ worker 内部 HTTP
│  │  ├─ job_manager.py      # 每模型队列 / 本地优先 / 同步等待 / 取消 / 统计
│  │  ├─ provider_agent.py   # 共享算力出站代理
│  │  ├─ runtime_info.py     # CPU/内存/GPU 信息
│  │  ├─ rules_limit.py      # 规则子进程数补丁
│  │  ├─ model_runtime.py    # 模型加载/推理/搜索（worker 内使用）
│  │  └─ chem_toolkit.py     # RDKit 化学工具
│  ├─ workers/model_worker.py  # 单模型常驻 worker 进程
│  └─ schemas/infer.py    # 统一推理参数表（mode 字段/默认值/边界，网关与 worker 共用）
├─ scripts/start-model.cmd   # Windows 启动脚本
├─ core/                     # RetroChimera 上游源码
├─ data/                     # gitignored：infer.sqlite3 / state / logs
└─ models/                   # 权重目录（默认；可用 RETROSIN_MODELS_DIR 覆盖）
```

## 配置

见 `.env.example` 与 `../docs/retrosyn/17-model-side-framework.md` 第 8 节。常用项：
`RETROSIN_MODELS_DIR`、`RETROSIN_DEFAULT_MODEL`、`RETROSIN_PRELOAD_MODELS`、`RETROSIN_MAX_RESIDENT_MODELS`、`RETROSIN_RULE_WORKERS`、`RETROSIN_INFER_TOKEN`、`RETROSIN_ADMIN_TOKEN`。

## 公网部署、用户绑定与数据留存

- **默认只监听 `127.0.0.1`**，公网场景请置于 TLS 反向代理后并限制来源 IP；不要直接把 `:8001` 裸奔公网。
- `/docs`、`/openapi.json` 默认关闭；`/v1/health` 未鉴权时只返回最小存活信息；CORS 默认不注册（仅在 `RETROSIN_CORS_ORIGINS` 配置白名单时启用）；管理凭据只允许走 Header，禁止 `?token=`。
- 非回环永不匿名放行；按 Key 限频 `RETROSIN_KEY_RATE_PER_MIN`（默认 600/分）与并发 `RETROSIN_KEY_MAX_CONCURRENT`（默认 4）；OCR 上传上限 `RETROSIN_OCR_MAX_MB`（默认 10MB）。
- **用户绑定**：主后端以服务令牌 `RETROSIN_INFER_TOKEN` 代调时带 `X-External-Uid: <user.uid>`，模型侧自动绑定/复用 `users.external_uid` 并按该用户记用量与配额；普通 Key 携带该头无效，不能伪造归属。主后端还可用 `RETROSIN_ADMIN_API_TOKEN` 调用 `POST /admin/api/users/by-external` 为合作方签发专用直连 Key。
- **只提供算力**：`search_backend=cli` 默认不落盘，统计直接进 `result.stats`；`usage_events` 按 `RETROSIN_USAGE_TTL_DAYS`（默认 30 天）滚动清理；`retention.py` 每小时清理过期 `cli_search/` 与超限日志；`rule_cache/` 与 `state/` 属算力基础设施，与用户数据分离。
