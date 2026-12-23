# retrosyn model-backend

模型提供后端初始化位置（待开始开发）。

- 职责：RetroChimera 单步预测/多步搜索/正向可行性、RDKit parse/depict/descriptors、模型生命周期。
- 多用户：独立模式（用户/API Key/配额/并发/作业隔离）与网关模式（CoreFlow 服务 token + 签名用户头）；`/admin` 精简后台（模型/共享/任务/设置/用户令牌）；`--connect` 社区算力（仅空闲接单）。
- 协议：RSIP v1；Docker CPU/GPU 双模式，模型权重挂载卷。
- 设计文档见 `../docs/retrosyn/09-inference-service.md`、`../docs/retrosyn/03-architecture.md`。
