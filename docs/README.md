# retrosyn-infer 文档

> **文档站入口**：[VitePress 文档站](https://yijiu2025.github.io/retrosyn-infer/)（本地 `npm run docs:dev`；构建 `npm run docs:build`，Windows 下需 `MSYS_NO_PATHCONV=1 DOCS_BASE=/retrosyn-infer/ npm run docs:build`）。
> 安装 / 接口 / 模型 / 工程的主线细节在文档站，本文件是仓库内文档地图。

## 文档站（VitePress，`docs/` 目录）

- **指南**（`docs/guide/`）：[项目简介](./guide/introduction.md)、[快速开始](./guide/quick-start.md)、[安装与启动（Windows）](./guide/install-windows.md)、[安装与启动（Linux / macOS）](./guide/install-linux-macos.md)、[放入模型权重](./guide/models.md)、[管理后台](./guide/admin.md)、[Docker 部署](./guide/docker.md)、[GPU 加速与换装](./guide/gpu.md)
- **参考**（`docs/reference/`）：[推理接口 POST /](./reference/api.md)、[模型清单与资源需求](./reference/models.md)、[配置与数据目录](./reference/config.md)、[FAQ](./reference/faq.md)
- **工程**（`docs/engineering/`）：[镜像发布与双库推送](./engineering/docker-publish.md)、[版本与发版](./engineering/release.md)、[目录结构与开发](./engineering/development.md)、[安全策略](./engineering/security.md)
- **静态资产**：`docs/public/payment.html`（赞助支持，部署后 `/payment.html`；页内二维码在 `docs/public/donate/`）、`docs/public/logo.svg`、`docs/public/endpoint.json`（线上更新元数据，部署后 `/endpoint.json`）

站点配置在 `docs/.vitepress/config.mjs`（导航 / 侧边栏唯一来源，改目录先改这里）；首页 `docs/index.md`。GitHub Pages 由 `.github/workflows/docs-pages.yml` 在 `docs/**` / `README.md` / `README.zh-CN.md` / `package.json` 变更时自动构建部署。

**更新标志**：`docs/public/endpoint.json` 随站点发布到 https://yijiu2025.github.io/retrosyn-infer/endpoint.json（模型服务自更新的 `release` 段读取它，含 `download_url` / `sha256`）。

## 仓库内文档（不进 VitePress 站）

| 文档 | 内容 |
| --- | --- |
| [DOCKER.md](./DOCKER.md) | Docker 部署完整版：双库镜像、容器行为、环境变量、离线权重、本地构建、实测验证记录（文档站 `指南 · Docker 部署` 是其摘要） |
| [LINUX-MACOS-INSTALL.md](./LINUX-MACOS-INSTALL.md) | Linux / macOS 安装排障细节（XDG、桌面检测、Rosetta 2、端口占用等） |
| [installer-fixes-2026-12-27.md](./installer-fixes-2026-12-27.md) | 2026-12-27 安装器与后台修复记录（含设置页分阶段加载实测） |
| [huggingface-retrosynthesis-survey-2026-12-27.md](./huggingface-retrosynthesis-survey-2026-12-27.md) | 逆合成开源模型 / 数据集调研（历史快照，不再维护） |

## 仓库根目录的社区文档

| 文档 | 内容 |
| --- | --- |
| [README.md](../README.md) / [README.zh-CN.md](../README.zh-CN.md) | 英文 / 中文完整说明（顶部互相切换；安装、接口、GPU、FAQ、Docker 镜像、赞助与公众号、相关项目、许可证） |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | 本地开发、常用命令、代码与提交规范、PR 流程 |
| [SECURITY.md](../SECURITY.md) | 漏洞报告渠道与判定范围（文档站 `工程 · 安全策略` 是其摘要） |
| [CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md) | 社区行为守则（Contributor Covenant 2.1 改编） |
| [ACCESSIBILITY.md](../ACCESSIBILITY.md) | 无障碍承诺与报告方式（WCAG 2.1 AA） |
| [SUPPORT.md](../SUPPORT.md) | 支持渠道指引（Issue / Discussions / 安全 / 其他仓库） |
| [LICENSE](../LICENSE) | MIT 许可（`core/` 上游源码保留原始许可） |
| [README-快速开始.txt](../README-快速开始.txt) | 便携包内附的纯文本快速开始 |

## 共置文档（与代码同目录）

- `scripts/` 下脚本头部注释（`bootstrap.py`、`download_model.py`、`build-portable.py` 的用法说明即脚本 docstring）
- `app/schemas/infer.py` —— 统一推理参数表（唯一事实来源，管理后台「接口文档」实时读取它）
- `docs/.vitepress/config.mjs` —— 文档站导航 / 侧边栏 / 主题配置
