# 推理接口（POST /）

**所有服务走同一个接口**：`POST http://127.0.0.1:8001/`，通过 JSON 体的 `action` 参数区分。
`/v1/infer`、`/v1/predict`、`/v1/search`、`/v1/forward`、`/v1/jobs`、`/v1/models/available`、`/v1/health` 等兼容路径仍然存在（行为一致），但仅作内部兼容保留，不作为对外文档入口。

## 鉴权

默认 `api_key_required=true`：除 `/v1/health` 与 `/admin` 外，所有接口需带

```http
Authorization: Bearer sk-rs-你的Key
# 或
X-API-Key: sk-rs-你的Key
```

Key 在管理后台 **「Key 管理」** 创建（首次进入后台会生成一个默认 Key，只显示一次）。默认限速 600 次/分钟、单 Key 并发 4（后台可调）。

## 通用约定

- 请求：`Content-Type: application/json`，体为 JSON 对象；**不支持 `multipart/form-data`**（直接 `400 BAD_CONTENT_TYPE`，图片 OCR 由前端本地完成）。
- 先查可用模型：`{"action": "models/available"}` → 返回 `assigned_model`（默认指派）与 `models`（**当前已启动**的模型 key 列表）。
- **默认 `lazy_load=false`**：请求未启动的模型直接 `403 MODEL_NOT_READY`，不会自动加载。

## action 一览

| action | 说明 |
| --- | --- |
| `predict`（或 `infer` + `mode=predict`） | 单步逆合成预测 |
| `infer` + `mode=search`（或 `search`） | 多步合成路线搜索 |
| `forward` | 独立正向预测（需 `forward_pistachio`） |
| `feasibility` | 路线可行性评分（需 `forward_pistachio`） |
| `models/available` | 当前已启动、可直接调用的模型、默认指派模型与硬件摘要 |
| `models` | 模型目录 + 实时状态（含 `data[]` OpenAI 风格） |
| `hardware` | CPU / 内存 / GPU / 磁盘 + 各模型可运行性与推荐排序 |
| `health` | 健康检查（未鉴权只返回最小存活信息） |
| `me` | 当前 Key 归属、今日用量与配额 |
| `jobs` | 提交异步作业 |
| `job` / `job/cancel` / `job/events` | 查询 / 取消 / SSE 进度流 |
| `chem/parse` | 解析分子文本（SMILES / InChI / 名称 等，`text`、可选 `format`） |
| `chem/depict` | 渲染 2D 结构（`smiles`，`format=svg|png`） |
| `chem/descriptors` | 批量计算 RDKit 描述符（`smiles: string[]`） |

不传 `action`（或 `action=infer`）时，网关按请求里出现的字段自动判定 `predict / search / feasibility / forward`（例如出现 `max_routes` 即走多步搜索）。

## 单步预测 predict

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}'
```

| 参数 | 类型 | 默认 | 范围 | 说明 |
| --- | --- | --- | --- | --- |
| `smiles` | string | 必填 | — | 目标产物 SMILES |
| `num_results` | int | 5 | 1 ~ 20 | 返回候选数 |
| `model` | string | 默认模型 | — | 指定已启动的逆向模型 |

返回：`{ok, mode:"predict", model, job_id, elapsed_ms, call_ms, queue_ms, load_seconds, result:{reactions:[...]}}`。

## 多步搜索 search

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "infer", "mode": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60, "preset": "fast", "stop_on_first_solution": true}'
```

常用参数：

| 参数 | 类型 | 默认 | 范围 / 取值 | 说明 |
| --- | --- | --- | --- | --- |
| `smiles` | string | 必填 | — | 目标分子 |
| `max_routes` | int | 5 | 1 ~ 20 | 最多返回路线数 |
| `max_calls` | int | 60 | 5 ~ 400 | 模型调用次数上限 |
| `time_limit` | float | 120 | 10 ~ 600 秒 | 单次搜索时间上限 |
| `max_depth` | int | 3 | 1 ~ 8 | 路线最大深度 |
| `max_heavy_atoms` | int | 0（自动） | 0 ~ 40 | 可购买原料的重原子数上限；0=按目标大小自动取 10~40，显式 1~40 优先生效 |
| `preset` | string | `fast` | `fast` / `balanced` / `broad` / `verified` / `mcts` / `pdvn` | 预设档位；显式参数优先级更高 |
| `use_forward_filter` | bool | false | — | 用正向模型做前体过滤（需 `forward_pistachio`） |
| `forward_top_k` | int | 5 | 1 ~ 50 | 正向过滤返回数 |
| `purchasable` / `required_materials` | string[] | [] | — | 可购买 / 必需原料清单 |
| `stop_on_first_solution` | bool | false | — | 找到第一条路线即停 |
| `algorithm` | string | `retro_star` | `retro_star` / `bfs` / `mcts` / `pdvn` | 搜索算法 |
| `value_fn` | string | `constant` | `constant` / `complexity` | 价值函数 |
| `search_backend` | string | 空 | 空 / `resident` / `cli` | 兼容旧别名（`cli`→`fast`，`resident`→`balanced`） |

此外还有 `limit_iterations` / `limit_graph_nodes` / `expand_purchasable_target` / `prevent_repeat_mol_in_trees` / `canonicalize_inventory` / `remove_stereo_from_targets`，以及 MCTS（`mcts_*`）与 PDVN（`pdvn_*`）超参，完整清单见管理后台 **「接口文档」** 页或仓库 `app/schemas/infer.py`（唯一事实来源）。

## 独立正向预测 forward

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "forward", "reactants": "CC(=O)OC(=O)C.Oc1ccccc1C(=O)O", "top_k": 5}'
```

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `reactants` | string[] 或 `A.B` 字符串 | 必填 | 反应物 |
| `product` | string | 空 | 传入则做命中校验，返回 `matched` / `score` / `status` |
| `top_k` | int | 5 | 1 ~ 50 |

返回 `result.products: [{smiles, probability}]`。需先启动 `forward_pistachio`。

## 可行性评分 feasibility

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "feasibility", "steps": [{"product": "CC(=O)Oc1ccccc1C(=O)O", "reactants": ["CC(=O)Cl", "O=C(O)c1ccccc1O"]}], "top_k": 5}'
```

`steps: [{product, reactants, conditions?}]`，或单步快捷写法 `smiles` + `reactants`；`top_k` 默认 5（1 ~ 50）。

## 异步作业

```bash
# 提交
curl -X POST http://127.0.0.1:8001/ -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "jobs", "kind": "search", "params": {"smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}}'
# 查询 / 取消 / 进度流
curl -X POST http://127.0.0.1:8001/ -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" -d '{"action": "job", "job_id": "<job_id>"}'
curl -X POST http://127.0.0.1:8001/ -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" -d '{"action": "job/cancel", "job_id": "<job_id>"}'
curl -N -X POST http://127.0.0.1:8001/ -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" -d '{"action": "job/events", "job_id": "<job_id>"}'
```

`kind` 取 `predict / search / forward / feasibility`，`params` 与同步推理参数一致；`job/events` 返回 `text/event-stream`。作业默认保留 3600 秒（`RETROSIN_JOB_TTL_S`）。

## 健康检查

```bash
GET  http://127.0.0.1:8001/v1/health
POST http://127.0.0.1:8001/  -d '{"action":"health"}'
```

返回：

```json
{"status":"ok","service":"retrosyn-infer","version":"0.3.16","protocol_version":1,"auth_required":true}
```

`status` 反映网关存活；模型是否就绪看 `models/available`（或后台「模型管理」）。公开更多细节需在设置里开启 `RETROSIN_PUBLIC_HEALTH_DETAIL`。

## 错误

统一格式：`{"ok": false, "error": "人话消息", "message": "...", "detail": "...", "code": "..."}`

| HTTP | code | 含义 |
| --- | --- | --- |
| 400 | `BAD_ACTION` | 不支持的 action |
| 400 | `BAD_PARAM` / `BAD_MODE` | 参数不合法 / mode 不在四种之内 |
| 400 | `BAD_CONTENT_TYPE` | 传了 `multipart/form-data`（不支持图片上传） |
| 401 | `UNAUTHORIZED` / `KEY_DISABLED` | 缺少或无效 API Key |
| 403 | `MODEL_NOT_READY` | 请求了未启动的模型（先在「模型管理」加载） |
| 409 | `MODELS_RUNNING` | 有模型运行中，不能执行当前操作（如离线导入 GPU 包） |
| 503 | `NO_READY_MODEL` | 没有任何已启动模型 |
| 503 | `INSUFFICIENT_MEMORY` / `NO_GPU` | 内存守卫拦截（内存 / 显存不足） |
| 503 | `ENV_NOT_READY` | 运行环境不完整（缺 PyTorch 或依赖），需先修复环境 |

## 化学工具

| action | 请求体 | 返回 |
| --- | --- | --- |
| `chem/parse` | `{"action":"chem/parse","text":"aspirin","format":null}` | 解析结果（SMILES 等） |
| `chem/depict` | `{"action":"chem/depict","smiles":"CCO","format":"svg"}` | 2D 结构图（svg / png） |
| `chem/descriptors` | `{"action":"chem/descriptors","smiles":["CCO","c1ccccc1"]}` | `{"ok":true,"results":[{smiles, ...descriptors}]}` |

化学工具由 RDKit 提供，与模型是否加载无关。
