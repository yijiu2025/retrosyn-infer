---
title: 一个 POST 走天下：统一推理网关的路由、鉴权与错误信封
description: 为什么把 predict / infer / forward / feasibility / chem / jobs 全部收口到 POST /？拆解 action 路由、两种 API Key 头、统一错误信封与 SSE 进度流。
outline: [2, 3]
---

# 一个 POST 走天下：统一推理网关的路由、鉴权与错误信封

很多模型服务会为每个功能暴露一个独立路径：`/predict`、`/search`、`/forward`、`/jobs`、`/chem/depict`…… 功能越多，调用方要记的路径、请求体结构和响应格式就越多。

`retrosyn-infer` 的做法是：**对外只有一个 `POST /`**，所有能力通过 JSON 里的 `action` 字段区分。

## 请求长什么样

一个最小请求：

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}'
```

多步搜索只是换一个 `action` 与几个字段：

```json
{
  "action": "infer",
  "mode": "search",
  "smiles": "CC(=O)Oc1ccccc1C(=O)O",
  "preset": "fast",
  "max_routes": 3,
  "time_limit": 60
}
```

统一入口带来的好处很直接：客户端只有一个 base URL；鉴权、限速、日志、CORS 只需处理一次；新增能力不需要调用方引入新的 SDK。

## action 是如何分组的

按用途可以把动作分成五组：

| 分组 | action | 说明 |
| --- | --- | --- |
| 推理 | `predict`、`infer`（`mode=search` / `predict`）、`forward`、`feasibility` | 单步预测、多步搜索、正向预测、路线可行性 |
| 模型与设备 | `models/available`、`models`、`hardware` | 可用模型、模型目录与实时状态、硬件可运行性 |
| 作业 | `jobs`、`job`、`job/cancel`、`job/events` | 提交异步任务、查询、取消、SSE 进度流 |
| 化学工具 | `chem/parse`、`chem/depict`、`chem/descriptors` | RDKit 解析、2D 结构渲染、批量描述符 |
| 状态与账户 | `health`、`me` | 健康检查、Key 归属与今日用量 |

当请求不传 `action` 或只传 `action: "infer"` 时，网关会根据体里出现的字段推断具体模式：出现 `max_routes` 走多步搜索，出现 `mode: "predict"` 或只给 `num_results` 走单步预测。这让老脚本迁移更平滑，但生产调用仍建议显式写明 `action`。

::: tip 兼容路径仍保留
`/v1/infer`、`/v1/health`、`/v1/models/available` 等路径还在，行为与新入口一致，仅作内部兼容保留；新接入一律使用 `POST /`。
:::

## 鉴权：两种头，一套 Key

默认开启 `api_key_required`，除 `/v1/health` 与管理后台 `/admin` 外都需要携带 Key：

```http
Authorization: Bearer sk-rs-你的Key
# 或者
X-API-Key: sk-rs-你的Key
```

Key 在管理后台「Key 管理」创建。这里有几个容易忽略的细节：

- Key 只在创建时完整显示一次，后续列表只展示脱敏前缀；
- 每个 Key 可以有独立的名称、配额与启用状态，便于按项目或人区分；
- 默认限速 600 次/分钟、单 Key 并发 4，可在后台调整；
- 管理后台还提供本机计费开关与节点令牌，用于共享算力场景；余额为 0 时调用会返回 `402`。

## 响应信封：成功与失败都长得一样

同步推理成功时，响应始终包含这些顶层字段：

```json
{
  "ok": true,
  "mode": "predict",
  "model": "pistachio",
  "job_id": "…",
  "elapsed_ms": 412,
  "call_ms": 398,
  "queue_ms": 2,
  "load_seconds": 0,
  "result": {
    "reactions": []
  }
}
```

调用方不需要根据 action 猜字段：`ok` 判断成败，`mode` 判断实际走的模式，`elapsed_ms` 看端到端耗时，`queue_ms` 看是否在排队，`load_seconds` 仅在本次请求触发了加载时非零。

失败时保持同一套外壳，把失败原因放进错误对象，HTTP 状态码同时给出语义：

```json
{
  "ok": false,
  "error": {
    "code": "MODEL_NOT_READY",
    "message": "模型尚未加载，请先在管理后台加载或调用 jobs 前确认模型状态"
  }
}
```

## 错误码：先区分「你的问题」还是「服务状态」

排查调用失败时，按 HTTP 状态码分层最省时间：

| 状态码 | 典型 code | 通常原因 |
| --- | --- | --- |
| `400` | `BAD_CONTENT_TYPE`、参数校验失败 | 没传 `application/json`，或字段缺失、类型不对 |
| `401` / `403` | 未授权、`MODEL_NOT_READY` | Key 无效 / 未启用；或目标模型未加载且未开启懒加载 |
| `402` | 余额不足 | 本机计费开启且 Key 余额为 0 |
| `503` | `INSUFFICIENT_MEMORY`、`NO_GPU` | 硬件余量不足，内存守卫在启动 worker 前直接拒绝 |
| `5xx` | 内部错误 | 模型进程异常，查看管理后台「运行日志」 |

几个高频误区：

- **`403 MODEL_NOT_READY` 不是 Key 错了**。默认 `lazy_load=false`，权重装好但没点「加载」，请求就会被拒绝；先查 `models/available`。
- **`503 INSUFFICIENT_MEMORY` 不会触发任何加载动作**。内存守卫在启动进程前先算账，避免把机器拖进交换区；关掉其他占用或换更小的模型。
- **`400 BAD_CONTENT_TYPE` 多半来自表单上传**。接口只收 JSON 对象，图片 OCR 等前置处理应在客户端完成后再把结构化结果传进来。

## 异步作业与 SSE

耗时较长的多步搜索可以走作业接口，把「提交」与「取结果」分开：

```json
{ "action": "jobs", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "mode": "search" }
```

响应会返回 `job_id` 与初始状态；之后用 `job` 查询快照、`job/cancel` 取消、`job/events` 订阅 SSE 进度流。进度流是标准 `text/event-stream`，适合在前端直接展示搜索进度，而不必轮询。

## 用 JavaScript 调用

```js
async function callRetroSyn(body, key) {
  const res = await fetch('http://127.0.0.1:8001/', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${key}`
    },
    body: JSON.stringify(body)
  });
  const data = await res.json();
  if (!data.ok) {
    throw new Error(`${res.status} ${data.error?.code || 'UNKNOWN'}: ${data.error?.message || '请求失败'}`);
  }
  return data.result;
}
```

## 设计取舍

把全部能力收口到一个路径也有代价：路由分发改成了基于 JSON 字段的字符串匹配，类型系统无法在路由层约束每种 action 的参数；因此它更依赖：

1. 管理后台「接口文档」页作为实时、唯一的字段说明来源；
2. 网关层对每个 action 做显式参数校验，未知字段尽早报 `400`；
3. 统一的错误信封，保证客户端只需一套解析逻辑。

如果未来开放更多面向公网的粗粒度资源（例如文件上传、结构图下载），仍然可以按 REST 资源风格新增独立路径，但推理类动作会继续收敛在 `POST /` 下。

## 下一步

- [推理接口（POST /）](/reference/api)：完整 action 列表与示例
- [从零完成第一次逆合成调用](/articles/first-retrosynthesis-call)：照着做跑通一次调用
- [多模型常驻与内存守卫](/articles/memory-guard-models)：理解 `403` / `503` 背后的机制
