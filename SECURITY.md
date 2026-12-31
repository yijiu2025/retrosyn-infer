# 安全策略（Security Policy）

## 报告渠道

**请勿为安全漏洞开设公开 issue。** 统一走 GitHub 私密漏洞报告（GHSA）：

> <https://github.com/yijiu2025/retrosyn-infer/security/advisories/new>

> ⚠️ 维护者注意：该链接需先在 Settings → Code security → Private vulnerability reporting 点 **Enable** 才可用（未开启会 404）。公开仓库默认支持此功能。

报告请包含：受影响的接口 / 模块（如 `POST /` 的某个 `action`、管理后台 `/admin`、安装器脚本）、复现步骤、影响评估（能做什么 / 拿到什么）、你的环境信息（OS / Python / 版本号）。

## 响应时限

| 阶段 | 承诺 |
| --- | --- |
| 确认收悉 | 48 小时 |
| 评估结论（含定级与修复计划） | 10 个工作日 |
| 协同披露 | 修复发布后 90 天内，或双方另行约定 |

修复发布后，将在 Release 说明与致谢名单中提及报告者（除非你要求匿名）。

## 支持版本

只维护**最新 `main` 分支 / 最新 tag 对应的版本**。请先在最新版本上复现再报告；更早版本的问题一般不回填。版本口径：服务版本见 `app/config.py` 的 `VERSION`，安装器版本见 `scripts/bootstrap.py` 的 `VERSION`。

## 本仓库的漏洞判定范围

RetroSyn 模型服务是**本地推理服务**：默认只监听 `127.0.0.1:8001`，单机、单用户、无多租户。判定口径如下，避免无效报告：

### 在范围内

- **鉴权绕过**：`POST /` 与 `/v1/*` 的 API Key（`Authorization: Bearer` / `X-API-Key`）校验缺陷；管理后台 `/admin/api/*` 的管理密码 / 会话校验缺陷；未授权读取或修改 `data/infer.sqlite3` 中的 Key、管理密码、设置
- **任意文件读取 / 写入**：模型权重路径、`models/` 目录、安装包 zip 导入、`--models-dir` / `--from-zip` 参数等处的路径穿越
- **远程代码执行 / 命令注入**：作业（jobs）参数、模型名、下载 URL、代理设置等传入子进程 / shell / `eval` 的注入
- **依赖链漏洞**：`requirements.txt` / 安装器锁定的依赖中可被本服务利用的 CVE
- **供应链**：`.github/workflows/docker.yml` 的镜像发布、安装器下载源（便携 Python / wheel / 模型权重）校验（MD5 / sha256）被绕过或可被中间人替换
- **信息泄漏**：密钥、API Key、令牌进入日志、错误响应、管理后台页面或默认绑定地址泄漏到公网

### 不在范围内（预期设计，不算漏洞）

- **本机默认无密码的首次使用**：管理密码由首次访问 `/admin` 的用户自行设置，API Key 由本机管理后台签发；这是单机本地服务的信任模型
- **把服务直接暴露到公网导致的未授权访问**：README 与 `docs/DOCKER.md` 已说明公网需置于 TLS 反向代理并限制来源 IP；默认 `api_key_required=true`，但监听 `0.0.0.0` 且未设置 Key 时不构成漏洞
- **模型权重本身的许可问题**：RetroChimera 权重为 MIT 许可（见 README 第 5 节），归属与再分发请直接看上游说明
- **单纯的功能建议、性能问题或文档笔误**：请开普通 issue
- **第三方服务自身的问题**：figshare / ModelScope / Docker Hub 等，请报告给对应厂商

## 处理流程

确认 → 定级 → 修复分支 → 安全发布 → 公开披露与致谢。高危问题在修复发布前，维护者会尽量提前通知已知的部署方。

## 禁止事项

- 修复发布前公开传播漏洞细节或利用代码
- 未经授权对他人部署的实例进行扫描 / 渗透测试
- 在报告中包含真实用户数据、生产密钥或任何敏感信息（提供脱敏复现即可）

## 加固参考

- README 第 6 节「打开管理后台」、第 14 节「远程访问与安全」（覆盖 API Key、公网暴露、反向代理）
- [`docs/DOCKER.md`](docs/DOCKER.md) 第 6 节「远程访问与安全」
- `.github/workflows/docker.yml`：镜像发布流程（GHCR + Docker Hub，`permissions: contents: read, packages: write`）
