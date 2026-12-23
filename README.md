# retrosyn model-backend

RetroSyn 模型提供后端（`retrosyn-infer`）：FastAPI + RetroChimera，支持多用户与本地/云端同一套代码。

## 结构（骨架阶段）

- `core/`：RetroChimera 上游源码副本（来自 F:\retrochimera\core，v1.3.0，保留原 LICENSE/NOTICE）
- `app/main.py`：FastAPI 入口（RSIP v1 骨架，`/v1/health`、`/v1/models`）
- `app/config.py`：环境变量配置（默认模型 `uspto50k`，模型目录/端口/token/OCR 开关）
- `app/api/routes/`：路由骨架
- `app/schemas/`、`app/services/`、`app/workers/`：后续补充（模型管理/作业/化学工具/OCR/可行性/Provider）
- `models/`：模型权重挂载目录（9GB，**不入 git**）
- `guide/requirements.md`：需求文档

## 本地启动（骨架）

```bash
cd E:\retrosyn\model-backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8001
```

当前骨架 `/v1/health` 返回服务/协议版本，`/v1/models` 检查 `models/` 下模型目录是否存在。
模型完整依赖/权重/OCR 在后续阶段接入，详见 `../docs/retrosyn/09-inference-service.md`。
