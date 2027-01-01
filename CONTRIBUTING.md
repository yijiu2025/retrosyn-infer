# 参与贡献 retrosyn-infer

感谢你愿意为 RetroSyn 模型服务出一份力。本指南覆盖本地开发、提交与 PR 流程。开始之前，请先阅读[行为守则](CODE_OF_CONDUCT.md)。

> **安全漏洞请勿提交公开 Issue** —— 报告方式见 [SECURITY.md](SECURITY.md)。
> **无障碍相关问题**的报告方式见 [ACCESSIBILITY.md](ACCESSIBILITY.md)。

## 项目一览

RetroSyn 模型服务（`retrosyn-infer`）是 RetroSyn 的本地逆合成模型服务：
Python 3.10 + FastAPI + PyTorch（CPU / CUDA）+ RDKit + PyG，单文件夹、零 `.env`。

| 部分 | 位置 | 说明 |
| --- | --- | --- |
| 网关入口 | `app/main.py`、`app/api/routes/unified.py` | 唯一对外接口 `POST /`（`action` 参数区分服务），网关 `:8001` 秒起 |
| 模型 worker | `app/workers/`、`app/services/model_manager.py` | 每个模型常驻在独立子进程（`127.0.0.1:8111~8114`） |
| 管理后台 | `app/admin_ui/` | 静态页 + 原生 JS → `/admin`（模型管理 / Key 管理 / 接口文档 / 系统设置 / 日志） |
| 启动与安装 | `start.sh` / `start.bat`、`scripts/bootstrap.py`、`app/launcher.py`、`app/envprobe.py` | 便携 Python 自举、安装方式选择、托盘与容器环境探测 |
| 模型与权重 | `core/`（RetroChimera / ForwardChimera 上游源码）、`scripts/download_model.py` | 权重不随仓库分发，`models/` 首次使用时下载或导入 |
| 文档 | `docs/`、`README.md`（英文）、`README.zh-CN.md`（中文）、`README-快速开始.txt` | 安装、Docker、Linux / macOS 指引与 FAQ；更新元数据在 `docs/public/endpoint.json` |

**相关仓库**（不在本仓库提交，改动请去对应仓库）：

| 仓库 | 内容 |
| --- | --- |
| [yijiu2025/retrosyn](https://github.com/yijiu2025/retrosyn) | 根仓库：部署脚本、项目文档（`docs/retrosyn/`）与 `model-backend/` 所在的 monorepo 根（历史 `endpoint.json` 遗留，更新元数据已迁到本仓库 `docs/public/endpoint.json`） |
| [yijiu2025/retrosyn-backend](https://github.com/yijiu2025/retrosyn-backend) | 云端后端（Fastify），负责账号、节点注册、算力调度与回写兼容 |
| [yijiu2025/CoreFlow](https://github.com/yijiu2025/CoreFlow) | 管理后台与 SSO（CoreFlow 全栈框架） |
| [yijiu2025/retrosyn-web](https://github.com/yijiu2025/retrosyn-web) | 前端（Vue 3 + Tauri） |

## 本地开发

### 环境要求

- **Windows 10/11 x64**，或 **Linux x64 / arm64**、**macOS**（Apple Silicon 走 Rosetta 2 的 x86_64 便携 Python）
- 首次安装需要联网（`scripts/bootstrap.py` 会自动下载便携 Python 3.10 与依赖）
- 模型权重另需下载（约 272 MB 起，见 README 第 5 节）
- 提交代码前建议在 **CPU 环境**跑通一次 `scripts/bootstrap.py --check`

### 快速开始

```bash
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer

# Windows：双击 start.bat（或命令行 start.bat）
# Linux / macOS：
chmod +x start.sh scripts/*.sh
./start.sh --install=direct        # 装运行环境并启动网关（装完自动接续启动）
# 或等价的自动选择：
./start.sh --install=direct --mode=auto
```

- 先跳过安装、只进管理后台：`./start.sh --install=skip`，之后在安装页或后台「运行环境」页安装。
- 依赖校验：`python scripts/bootstrap.py --check`；安装流程演练：`python scripts/bootstrap.py --rehearse --port 18081`。
- 开发期运行时目录：`runtime/`、`data/`、`models/` **不进 git**（见 `.gitignore`），不要把它们提交进仓库。

### 常用命令

| 命令 | 用途 |
| --- | --- |
| `./start.sh --install=direct` | 终端直装并启动（Linux / macOS） |
| `./start.sh` | 按设备环境自动选运行方式（托盘 / 后台 / 前台） |
| `python scripts/bootstrap.py --check` | 校验依赖是否齐全（`deps ok` / `ready`） |
| `python scripts/bootstrap.py --rehearse --port 18081` | 安装流程演练（不落正式目录） |
| `python scripts/download_model.py --model uspto50k` | 命令行下载模型权重（自动选源） |
| `python scripts/reset-admin-password.py --new-password <pw>` | 重置管理密码（不重启网关） |
| `python scripts/build_rule_cache.py` | 预生成规则解析缓存 |
| `python scripts/build-portable.py --out ../dist/RetroSyn-Node-X.Y.Z --zip` | 生成单文件夹便携包与 zip（保留 `*.sh` 可执行位） |
| `python -m app.launcher --tray-host` | 以托盘宿主方式启动（Windows / macOS / Linux 桌面） |

## 代码规范

- **Python**：3.10 兼容；网关入口不 `import torch`（模型只能在 worker 子进程里加载，保证 `:8001` 秒起）；改动依赖清单时保持 `scripts/bootstrap.py` 与 `Dockerfile` 一致（版本号与索引地址同一份事实来源）。
- **前端资源**（`app/admin_ui/`）：原生 ES 模块 + 无构建步骤，改完用 `node --check app/admin_ui/core/app.js` 等做语法校验，并刷新 `/admin?v=...` 确认缓存版本号已更新。
- **脚本**：`start.sh` 与 `scripts/bootstrap.py` 是跨平台入口，改动后至少跑一次 `bash -n start.sh`、`python -m py_compile scripts/bootstrap.py scripts/build-portable.py`，并在 Windows + Linux（或 WSL）各验证一遍启动链路。
- **文档**：改行为请同步更新 `README.md`（英文）与 `README.zh-CN.md`（中文）、`docs/DOCKER.md`、`docs/LINUX-MACOS-INSTALL.md` 对应章节。

## 提交规范

采用 Conventional Commits：`type(scope): 描述`

**type 取值**：`feat` / `fix` / `perf` / `refactor` / `style` / `test` / `docs` / `chore` / `ci` / `revert`

- **破坏性变更**：标题加 `!`（如 `feat!:`），或在 footer 行首写 `BREAKING CHANGE: 说明`
- **关联 Issue**：footer 写 `Closes #123` / `Refs #456`
- 一次提交只做一件事；不要提交 `runtime/`、`data/`、`models/`、`*.zip` 或任何密钥

### 发版

发版由维护者执行，贡献者**不需要自行发版**。流程：确认版本号 → 同步三处版本（`app/config.py VERSION`、`app/admin_ui/index.html?v=`、`README.md` / `README.zh-CN.md` 版本口径）→ 发版说明；GitHub Release 与 `endpoint.json`（`docs/public/endpoint.json`，见 `docs/engineering/release.md`）。

## Pull Request 流程

1. **开分支**：从 `main` 切出 `feat/xxx`、`fix/xxx`、`docs/xxx` 等分支，一个 PR 只做一件事。
2. **小步提交**：提交信息符合上文规范。
3. **自验**：按改动范围跑下文「验证清单」，在 PR 描述里贴出命令与结果。
4. **填模板**：按 `.github/PULL_REQUEST_TEMPLATE.md` 逐项填写。
5. **接受审查**：维护者审查后合并；涉及模型接口 / 安装器 / 镜像发布流程的改动请额外说明影响面。

### 验证清单

```bash
# Python 语法与导入
python -m py_compile app/main.py app/config.py scripts/bootstrap.py scripts/build-portable.py
# 启动脚本语法
bash -n start.sh
# 前后端资源语法（app/admin_ui 原生模块）
node --check app/admin_ui/core/app.js
node --check app/admin_ui/core/ui.js
# 依赖自检（需已装运行环境）
python scripts/bootstrap.py --check
# 启动冒烟（另开终端）
curl -fsS http://127.0.0.1:8001/v1/health
```

- 改了 `Dockerfile` / `docker-compose.yml` / `docker/entrypoint.sh` 时，至少在本地 `docker build` 或引用仓库 Actions 结果说明。
- UI 改动请附截图（管理后台 `/admin`，桌面与窄屏各一张，深色可选）。

## Issue 指南

- 缺陷报告、功能建议请使用对应的 Issue 模板（中文即可）。
- 提交前先搜索现有 Issue，避免重复。
- **日志、截图务必脱敏**：不要包含 API Key、管理密码、设备码、个人数据。
- 安全漏洞走 [SECURITY.md](SECURITY.md) 的私密渠道，不要开公开 Issue。

## 文档

文档都在仓库内（`README.md`、`README.zh-CN.md`、`README-快速开始.txt`、`docs/*.md`），改文档同样走 PR；发现文档与实现不符，欢迎直接修正并在 PR 中说明。文档站（若已部署）见仓库 Pages 地址。

## 许可证

本项目采用 [MIT](LICENSE)。你提交的贡献将按 MIT 进行许可与分发。

> 说明：`core/` 下 RetroChimera / ForwardChimera 上游源码保留其原始许可（MIT），模型权重为 MIT 许可（见 README 第 5 节）。
