# RetroSyn 模型提供后端需求文档（骨架阶段）

## 定位

- 为 RetroSyn 提供逆合成单步预测、多步搜索、正向可行性、结构解析/绘图/描述符与 OCR 识别能力。
- 支持多用户：独立模式（用户/API Key/配额/并发/作业隔离）与网关模式（CoreFlow 服务 token + 签名用户头）。
- 本地与云端部署使用同一份代码，通过环境变量配置模型目录、默认模型（`uspto50k`）、服务地址与 token。
- 支持 `--connect` 社区算力模式：仅空闲时接单；提供者离线不影响业务。

## 接口范围（RSIP v1，后续实现）

`GET /v1/health`、`GET /v1/models`、`POST /v1/models/load|unload`、
`POST /v1/chem/parse|depict|descriptors|ocr`、
`POST /v1/jobs`（kind: predict/search/feasibility）、`GET /v1/jobs/:id`、`POST /v1/jobs/:id/cancel`。

## 约束

- 源码 `core/` 已从 F:\retrochimera\core 复制进本仓；模型权重 9GB 不入库，挂载/下载到 `models/`。
- 拍照识别 v1 使用 OCR；默认模型 uspto50k，全部模型支持手动切换。
- 12 个 LLM 分析模块全部启用（分析编排在 backend/CoreFlow 侧，模型后端只提供 deterministic 数据）。
