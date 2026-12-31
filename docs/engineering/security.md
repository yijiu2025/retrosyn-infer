# 安全策略

## 报告漏洞

**请勿通过公开 Issue 报告安全问题。** 请使用 GitHub 私密漏洞报告：

<https://github.com/yijiu2025/retrosyn-infer/security/advisories/new>

报告时尽量包含：影响版本（`GET /v1/health` 或后台「关于」）、复现步骤、影响范围、可能的修复建议。完整策略见仓库根目录 [`SECURITY.md`](https://github.com/yijiu2025/retrosyn-infer/blob/main/SECURITY.md)。

| 阶段 | 时限 |
| --- | --- |
| 确认收到 | 48 小时内 |
| 初步评估与结论 | 10 个工作日内 |
| 协同披露 | 修复发布后 90 天内（或与你另行约定） |

支持版本：最新 `main` 与最新的 `vX.Y.Z` tag；旧版本请先升级再验证。

## 漏洞判定范围

**在范围内**：

- 鉴权绕过（未携带 API Key 访问应受保护的 `POST /` 与 `/v1/*`）；
- 任意文件读写、路径穿越、RCE / 命令注入、SSRF（含模型下载源与自更新校验）；
- 管理后台会话 / 密码逻辑缺陷、API Key 越权；
- 依赖与供应链问题（`Dockerfile` / `scripts/bootstrap.py` 的下载源与校验、GitHub Actions）；
- 敏感信息泄漏（密钥、令牌、日志中的凭据）。

**不在范围内**：

- 本机默认无密码首次使用（设计如此：首次打开 `/admin` 需设置管理密码）；
- 把服务直接暴露公网且未设置 API Key / 未加 TLS 反代（见下方加固建议）；
- 模型权重的许可问题（权重按 MIT 分发，`core/` 上游保留原始许可）；
- 纯功能缺陷、性能问题、文档错别字；
- 第三方服务（GitHub、Docker Hub、ModelScope、figshare、云端共享算力）本身的问题。

## 本项目的安全设计

- 默认只监听 `127.0.0.1:8001`；容器内默认 `0.0.0.0` 但需 `-p` 映射才暴露；
- 默认 `api_key_required=true`：`POST /` 与 `/v1/*` 需 `Authorization: Bearer <Key>` 或 `X-API-Key`（`/v1/health` 与 `/admin` 除外）；
- `/docs` 与 `/openapi.json` **默认关闭**，需在后台开启「公开 OpenAPI 文档」；
- 管理后台首次访问必须设置管理密码（≥ 6 位）；管理密码只存哈希，重置需本机执行脚本；
- API Key 只显示一次，库内存哈希；支持限额与并发上限（默认 600 次/分钟、4 并发）；
- 模型在独立 worker 子进程运行（`127.0.0.1:8111~8114`），网关进程不 `import torch`；
- 自更新：强制校验 `sha256`，更新前备份受管目录，失败自动回滚。

## 部署加固建议

- 只给本机用：保持默认 `127.0.0.1`，或 Docker `-p 127.0.0.1:8001:8001`；
- 局域网 / 服务器：置于 TLS 反向代理（Nginx / Caddy）之后并限制来源 IP；
- 不要在公网直接暴露 `:8001`，不要关闭 `api_key_required`；
- 定期备份 `data/`（仅内网）；删除 `data/` 前确认已不再需要其中的密钥与用量；
- 升级到最新 `main` / tag；关注依赖 CVE（`requirements.txt` 与 `Dockerfile` 同源）。

## 无障碍与行为守则

- 无障碍问题的报告方式见 [`ACCESSIBILITY.md`](https://github.com/yijiu2025/retrosyn-infer/blob/main/ACCESSIBILITY.md)（Issue 标题加 `[无障碍]` 前缀）；
- 社区行为规范见 [`CODE_OF_CONDUCT.md`](https://github.com/yijiu2025/retrosyn-infer/blob/main/CODE_OF_CONDUCT.md)。
