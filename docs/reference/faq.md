# FAQ 常见问题

## 安装与启动

**Q：克隆后 `runtime/`、`data/`、`models/` 都没有？**
正常。三者都在 `.gitignore` 里：`runtime/` 由首次安装在线生成，`data/`（SQLite、日志、规则缓存）首次启动自动创建，`models/` 需要你自己放入权重。

**Q：`start.bat` 双击后没有反应 / 窗口一闪而过？**
看 `data/bootstrap/install.log` 与 `data/bootstrap/bootstrap-py.log`（失败时 `start.bat` 会打印后者末尾 12 行）。排查：端口 8001 是否被占用（`netstat -ano | findstr :8001`）、杀毒软件是否拦截 PowerShell 脚本、路径是否含中文 / 空格（支持，但权限受限时建议换到 `D:/retrosyn`）。

**Q：安装确认页打不开 / 安装中途卡住？**
确认终端窗口还在（`bootstrap.ps1` 用 TcpListener 临时服务 8001）。被终止后重新双击 `start.bat` 会重新展示进度并自动续装；下载分片与 wheel 缓存在 `data/bootstrap/`。

**Q：如何验证安装流程而不污染真实环境？**

```bash
python scripts/bootstrap.py --rehearse --port 18081
```

在 18081 端口跑同一套安装确认页，可依次测试「确认 → 选目录 → 确定安装 → 终止 → 清理残留 → 重新确认」，不会下载 Python / 依赖，也不改真实 `runtime/` 与数据。

**Q：Linux 与 macOS 命令一样吗？Linux 服务器怎么访问后台？**
一样，都是 `./start.sh`。它自动选运行方式：macOS 桌面 → 菜单栏后台 + 图标；Linux 桌面 → 后台 + 托盘图标并自动开一次浏览器；Linux 服务器 / SSH → 后台且**不自动打开浏览器**，只打印地址；容器 → 前台运行、监听 `0.0.0.0`。远程访问默认只监听 `127.0.0.1`：推荐 `ssh -L 8001:127.0.0.1:8001 用户@服务器IP` 后本地打开 `http://127.0.0.1:8001/admin`；或 `./start.sh --host=0.0.0.0 --background`。停止后台服务 `kill $(cat data/launcher.pid)`。细节见 [Linux / macOS 安装](/guide/install-linux-macos)。

## 模型权重

**Q：模型管理里全显示「未安装」？**
权重没放对位置。核对 `<模型权重目录>/retrochimera_uspto50k/models.json` 是否存在（注意不要多套一层 `retrochimera_uspto50k/retrochimera_uspto50k/`，也不要把 zip 直接放进去）。也可以直接在管理后台 **「安装模型」** 页点「在线下载」（自动下载、校验并部署到权重目录）或「选择 zip 导入」；`python scripts/download_model.py --list` 可直接看安装状态。见 [放入模型权重](/guide/models)。

**Q：`download_model.py` 下载报 `HTTP 403` / `HTTP 202`？**
`HTTP 403`（`Server: awselb/2.0`）是 figshare 按来源 IP 的地区限制，直连被拒、走代理通常可下。脚本与后台「安装模型 → 在线下载」只使用你手动开启 / 指定的代理：`--proxy` / 环境变量 `RETROSIN_MODEL_PROXY`、`HTTP(S)_PROXY`、Windows 系统代理**开启时**的设置；**不会自动探测**本机代理软件端口。没有代理时会自动回退 ModelScope 国内备选；也可用浏览器打开 `https://ndownloader.figshare.com/files/<文件id>` 下载 zip，再 `python scripts/download_model.py --model <key> --from-zip <zip路径>` 或后台「选择 zip 导入」；或设置自建镜像 `RETROSIN_MODEL_MIRROR`。`HTTP 202` 是旧版走了网页入口的人机校验页，新版已默认改用 `ndownloader.figshare.com` 并自动切换三个官方源。

**Q：离线机器能用吗？**
先在**同架构**有网电脑上装完（生成 `runtime/` 与依赖），再连同 `models/`、`data/` 一起拷过去；数据都在 `data/infer.sqlite3`。Windows → Linux 需删掉 `start.bat` 用 `./start.sh`，且 `runtime/` 不通用，要在目标机重装。

**Q：机器学习 / 多模型怎么占内存？**
看 [模型清单与资源需求](/reference/models)：`uspto50k` 最轻（内存 2.6 GB、显存 1.8 GB）；`max_resident=3` 为常驻上限；`memory_guard=true` 时内存不足会直接 503 不启动进程。

## 推理接口

**Q：请求返回 `403 MODEL_NOT_READY`？**
请求了未启动的模型。先在「模型管理」点该卡片「加载」，再用 `action=models/available` 确认它出现在 `models` 列表里。默认不会自动加载（`lazy_load=false`）。

**Q：请求返回 `503 INSUFFICIENT_MEMORY` / `NO_GPU`？**
内存守卫拦下了。关掉其他占用内存的程序，或改用更小的模型（`uspto50k` 只要约 2.6 GB 内存），或在「模型管理」里调整内存守卫 / 规则子进程数。GPU 推理需先装 GPU 版（见 [GPU 加速与换装](/guide/gpu)）。

**Q：模型卡显示「环境缺失」/ 加载失败「运行环境不完整」/ 返回 `503 ENV_NOT_READY`？**
运行环境缺 PyTorch 或依赖不全（常见于首次安装选了「跳过完整安装」，或换机器后 `runtime/` 没装完）。点卡片「修复环境」→「系统设置 → 运行环境」→「补装运行环境 / 校验并修复环境」；进度见 `data/bootstrap/repair-status.json`（`percent / step / detail / error`）与 `data/bootstrap/install.log`。装完回「模型管理」点「重试加载」即可。

**Q：服务返回 404 / 打不开后台？**
确认服务在跑：`curl http://127.0.0.1:8001/v1/health` 或 `POST /` `{"action":"health"}`。后台地址是 `http://127.0.0.1:8001/admin`；网关日志 `data/gateway.log`，worker 日志 `data/logs/worker-*.log`。

**Q：如何开放给局域网 / 公网？**
「系统设置 → 应用设置」把监听地址改为 `0.0.0.0`（或指定内网 IP）；公网请放在 TLS 反向代理后并限制来源 IP，不要直接把 `:8001` 暴露公网。`/docs` 与 `/openapi.json` 默认关闭（可在设置里开「公开 OpenAPI 文档」，无需重启）。

## GPU

**Q：本机已装 CPU 版，换 GPU 版要重新下载多少？**
只额外下载约 2.15 GB（193 MB → 2347 MB），在「系统设置 → 运行环境」一键换装，不用重装整个环境。不能联网时用「导入 GPU 安装包（离线）」，提供 5 个 cp310 wheel 即可（见 [GPU 加速与换装](/guide/gpu#离线导入-gpu-安装包-不联网)）。

**Q：macOS 或没有 NVIDIA 显卡的 Linux 上选了 GPU 版会怎样？**
不会失败：安装器打印原因后自动回退 CPU 版并继续安装。后台切 GPU 按钮会置灰并提示；Apple 芯片 Mac 会用 macOS 版 PyTorch 自动尝试 MPS 加速，失败也回退 CPU。

## 管理后台与升级

**Q：管理密码忘了？**
本地执行 `python scripts/reset-admin-password.py --new-password 新密码`（或 `--reset` 清除后重设），无需旧密码、不重启网关、不影响 API Key 与用量数据。

**Q：如何升级？**
后台顶栏与「关于」页会提示新版本（读取公开 `https://yijiu2025.github.io/retrosyn-infer/endpoint.json` 的 `release` 段，多源兜底）；点「立即更新」会替换受管目录 `app/ core/ guide/ scripts/` 与 `start.bat / start.sh / requirements.txt / README.md / README.zh-CN.md` 并重启，更新前自动备份、校验 `sha256`、失败自动回滚。也可直接 `git pull`（`data/`、`models/`、`runtime/` 不受影响）。

**Q：启动后桌面总弹出黑色 cmd 窗口又立刻消失？**
旧版在后台常驻（`pythonw` 无控制台）时探测 GPU / 调 `nvidia-smi` 的子进程未传 `CREATE_NO_WINDOW`；新版已给全部子进程加上，并把 GPU 信息缓存延长到 15 秒。请更新到最新代码并重启服务。

## Docker

**Q：怎么用 Docker 部署？镜像在哪？**
镜像由 GitHub Actions 构建并**同时推送到 Docker Hub 与 GHCR**：`docker.io/qirly/retrosyn-infer` 与 `ghcr.io/yijiu2025/retrosyn-infer`（`latest` / 版本 tag / `sha-<提交>`，均公开匿名可拉）。如 `docker run -d -p 8001:8001 -v retrosyn-models:/app/models -v retrosyn-data:/app/data docker.io/qirly/retrosyn-infer:latest`，或仓库根目录 `docker compose up -d`。完整说明见 [Docker 部署](/guide/docker)。

更多问题请到 [GitHub Issues](https://github.com/yijiu2025/retrosyn-infer/issues) 或 [Discussions](https://github.com/yijiu2025/retrosyn-infer/discussions)；安全问题走 [SECURITY](https://github.com/yijiu2025/retrosyn-infer/blob/main/SECURITY.md)。
