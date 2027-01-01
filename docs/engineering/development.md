# 目录结构与开发

## 仓库结构

```text
retrosyn-infer/
├─ start.bat / start.sh          # Windows / Linux / macOS 启动脚本（缺环境时自动拉起在线安装）
├─ Dockerfile / docker-compose.yml / docker/entrypoint.sh   # 容器镜像与入口
├─ .github/workflows/docker.yml  # 构建并双推 GHCR + Docker Hub
├─ .github/workflows/docs-pages.yml  # VitePress 文档站 → GitHub Pages
├─ scripts/
│  ├─ bootstrap.py               # 在线安装器（纯标准库：便携 Python + 依赖 + GPU/CPU 换装 + 演练）
│  ├─ bootstrap.ps1 / bootstrap-web.ps1 / install-page.html  # Windows 安装确认页
│  ├─ download_model.py          # 模型下载 / 本地 zip 导入（分片断点续传 + MD5）
│  ├─ build_rule_cache.py        # 预生成规则解析缓存
│  ├─ reset-admin-password.py    # 重置管理密码
│  └─ build-portable.py          # 生成单文件夹便携包（zip 保留 *.sh 可执行位）
├─ app/
│  ├─ main.py / config.py / launcher.py / tray.py / envprobe.py
│  ├─ admin_ui/                  # /admin 管理后台静态页与脚本（原生 ES 模块，无构建）
│  ├─ api/routes/                # unified（POST / 唯一入口）、health、models、jobs、chem、admin
│  ├─ services/                  # 模型管理、硬件探测、目录、存储、作业、共享算力、自更新…
│  ├─ workers/                   # 单模型常驻 worker 子进程
│  └─ schemas/infer.py           # 统一推理参数表（唯一事实来源）
├─ core/                         # RetroChimera / ForwardChimera 上游源码（保留原始许可）
├─ docs/                         # 本文档站源码 + 仓库内补充文档（DOCKER.md 等）
├─ runtime/                      # gitignored：首次安装生成的便携 Python + 依赖（约 2 GB）
├─ data/                         # gitignored：infer.sqlite3、日志、规则缓存、安装下载缓存
└─ models/                       # gitignored：模型权重目录（可在后台修改）
```

## 本地开发

### 环境要求

- Windows 10/11 x64，或 Linux x64 / arm64、macOS（Apple Silicon 走 Rosetta 2 的 x86_64 便携 Python）
- 首次安装需联网（`scripts/bootstrap.py` 下载便携 Python 3.10 与依赖）
- 提交前建议在 CPU 环境跑通一次 `scripts/bootstrap.py --check`

```bash
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer

# Linux / macOS
chmod +x start.sh scripts/*.sh
./start.sh --install=direct --mode=auto    # 装环境并自动接续启动
# 或跳过安装只起后台：./start.sh --install=skip

# 依赖校验 / 安装流程演练
./runtime/bin/python scripts/bootstrap.py --check
./runtime/bin/python scripts/bootstrap.py --rehearse --port 18081
```

Windows 直接双击 `start.bat`。`runtime/`、`data/`、`models/` 不进 git（见 `.gitignore`），别提交它们。

### 常用命令

| 命令 | 用途 |
| --- | --- |
| `./start.sh --install=direct` | 终端直装并启动 |
| `./start.sh` | 按设备环境自动选运行方式（托盘 / 后台 / 前台） |
| `python scripts/bootstrap.py --check` | 校验依赖是否齐全 |
| `python scripts/bootstrap.py --rehearse --port 18081` | 安装流程演练（不落正式目录） |
| `python scripts/download_model.py --model uspto50k` | 命令行下载模型权重 |
| `python scripts/reset-admin-password.py --new-password <pw>` | 重置管理密码 |
| `python scripts/build_rule_cache.py` | 预生成规则解析缓存 |
| `python scripts/build-portable.py --zip` | 生成单文件夹便携包 |
| `python -m app.launcher --tray-host` | 以托盘宿主方式启动 |

## 代码规范

- **Python 3.10**；网关入口不 `import torch`（模型只能在 worker 子进程加载，保证 `:8001` 秒起）；改依赖时保持 `scripts/bootstrap.py` 与 `Dockerfile` 一致。
- **前端资源**（`app/admin_ui/`）：原生 ES 模块、无构建步骤；改完 `node --check app/admin_ui/core/app.js`（及改到的 JS）并递增 `index.html` 里的 `?v=` 查询串。
- **脚本**：`start.sh` 与 `scripts/bootstrap.py` 是跨平台入口，改动后至少 `bash -n start.sh`、`python -m py_compile scripts/bootstrap.py scripts/build-portable.py`。
- **文档**：改行为请同步更新 `README.md`（英文）与 `README.zh-CN.md`（中文）、`docs/DOCKER.md`、`docs/LINUX-MACOS-INSTALL.md` 与本文件对应章节。

## 提交规范

Conventional Commits：`<type>(<scope>): <subject>`，type 取 `feat` / `fix` / `docs` / `refactor` / `test` / `chore` / `build` / `ci`；scope 常用 `api`、`admin`、`worker`、`docker`、`docs`、`deps`。示例：`fix(worker): 预热规则缓存后在显存不足时回退 CPU`。

## PR 流程

1. 从 `main` 切分支，一个 PR 只做一件事；
2. 跑通 `CONTRIBUTING.md` 里的验证清单（`py_compile`、`bash -n start.sh`、`node --check app.js`、`bootstrap.py --check`、`curl /v1/health`，Docker 改动附构建说明）；
3. 填写 `.github/PULL_REQUEST_TEMPLATE.md`；不提交 `runtime/ data/ models/ dist/ *.zip` 与任何密钥；
4. CI 与 review 通过后由维护者合并。

## 相关文档

- [参与贡献指南](https://github.com/yijiu2025/retrosyn-infer/blob/main/CONTRIBUTING.md)
- [安全策略](/engineering/security) · [版本与发版](/engineering/release) · [镜像发布](/engineering/docker-publish)
- 相关仓库：根仓库 `yijiu2025/retrosyn`、云端后端 `yijiu2025/retrosyn-backend`、管理后台 `yijiu2025/CoreFlow`、前端 `yijiu2025/retrosyn-web`
