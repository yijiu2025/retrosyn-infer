# 安装器修复说明：下载提速 · GPU 优先 · 关页终止清理

> 版本：2026-12-27
> 涉及文件：`scripts/bootstrap.py`、`scripts/bootstrap.ps1`、`scripts/bootstrap-web.ps1`、`scripts/install-page.html`、`start.sh`、`README.md`、`scripts/build-portable.py`、`app/services/hardware.py`

本次修复针对节点安装器（`bootstrap.py` / `bootstrap.ps1`）的三个问题：

1. 便携 Python 下载慢（约 0.5 MB/s，安装卡在「下载便携 Python」）
2. 默认计算模式没有按本机配置选择（支持 GPU 时仍默认 CPU）
3. 点击安装页面右上角 × 不能终止安装进程，已下载内容删不掉

---

## 1. 便携 Python 下载提速：多源测速 + 多线程分片

### 原问题

- 安装器只从 GitHub 直连下载 python-build-standalone（实测直连失败或极慢），速度约 0.5 MB/s。
- 单个连接下载 35 MB 需要一两分钟，且失败后没有备用源。

### 修复

**下载源候选（Python 侧 `PY_MIRROR_TEMPLATES` / PowerShell 侧 `$dlSources` / `start.sh` 的 `SOURCES`）**

| 源 | 地址前缀 | 说明 |
| --- | --- | --- |
| `npmmirror` | `https://registry.npmmirror.com/-/binary/python-build-standalone/20241016/` | 优先；实测 2.4–3.9 MB/s，支持 Range（206） |
| `github` | `https://github.com/astral-sh/python-build-standalone/releases/download/20241016/` | 官方源，兜底 |
| `ghproxy` | `https://gh-proxy.com/https://github.com/...` | GitHub 代理，兜底 |

**Python 侧（`scripts/bootstrap.py`）**

- `py_url_candidates(asset)`：生成三源候选列表。
- `_rank_python_sources()`：并行探测各源可达性 + 1MB 实测速度，按速度降序排序，日志输出「Python 下载源测速：npmmirror=x.xxMB/s · github=不可用 …」。
- `download_python()`：按测速顺序逐源尝试；每个源调用 `_download_python_from()` 做多线程分片下载（`_download_part()`），失败自动回退单连接（`_download_single()`）；某源失败清理临时目录并切换下一源；用户取消时抛 `InstallCancelled` 立即中止。
- 下载过程中通过 `on_progress` 持续刷新进度页（已下载/总大小、速度、当前源名）。

**PowerShell 侧（`scripts/bootstrap.ps1`）**

- 内嵌 C# 下载器 `RSMultiDownloader` 新增 `RankSources()`：并行探测各源 512KB 速度并返回降序索引。
- `Get-DownloadSourceOrder()` 调用 `RankSources` 决定尝试顺序。
- `Invoke-DownloadArchive`：按测速顺序逐源尝试，日志带 `[源名]` 前缀；某源 25 秒无进展判失败并切换下一源；某源失败后清理 `dl-*`、`.part` 与压缩包；取消时调用 `CancelNow()`（停止分片线程并等待退出）后抛「用户已终止安装」；全部失败抛出「所有下载源均失败：…」。

**Linux 自举（`start.sh`）**

- 无系统 Python 时同样按 `npmmirror → github → ghproxy` 顺序尝试（`curl` 带 `--connect-timeout 10 --max-time 600`，失败自动切换下一源）。

---

## 2. 默认按本机配置选择：支持 GPU 时 GPU 首选

### 原问题

`mode=auto` 时无论本机是否有可用 GPU，都按 CPU 优先执行（`effective = cpu`），安装页默认项也是「CPU 优先」。

### 修复

判定口径（`detect_gpu()` / PowerShell 侧 `$canGpu`）：**存在 NVIDIA GPU 且驱动 CUDA ≥ 12.1** 视为可用（`can_gpu=true`）。

- `detect_gpu().recommended`：可用 GPU 时为 `"gpu"`，否则 `"cpu"`；`reason` 文案同步改为「检测到可用 NVIDIA GPU，默认首选 GPU 版（CUDA 12.1）；也可手动改选 CPU 版」。
- `build_plan()`：`auto → gpu if can_gpu else cpu`；`gpu → gpu if can_gpu else cpu`；`cpu → cpu`。
- `do_install()`：`mode == "auto"` 时 `effective = "gpu" if gpu.get("can_gpu") else "cpu"`。
- 安装页（`scripts/install-page.html`）：
  - 计算模式下拉改为：`auto` =「自动选择（有可用 GPU 时首选 GPU，否则 CPU）」、`gpu` =「GPU 优先（CUDA 12.1，约 2.3GB）」、`cpu` =「CPU 模式（装完即可运行）」。
  - 计划渲染时按 `gpu.can_gpu / gpu.recommended` 同步下拉默认值（用户手动改选或链接参数指定时不覆盖）。
  - 计划文案显示「当前方案 GPU/CPU」。
- PowerShell 侧（`bootstrap.ps1`）：`$recommended = if ($canGpu) { 'gpu' } else { 'cpu' }`，`STATE.mode` 默认写 `$recommended`；`$planMode` 按 `modeSel`（cpu / gpu / auto）计算并写入 `status.json` 的 `effective_mode` 与 `plan`；交接 `bootstrap.py` 前把 `modeSel` 写回 `confirmed`。
- 文档口径同步：`README.md`、`scripts/build-portable.py` 中「默认 CPU 优先 / 首次安装默认只装 CPU 版」改为「auto 按配置自动选择，支持 GPU 时默认 GPU 首选」；`app/services/hardware.py` 注释同步。

### 验证

| 场景 | 结果 |
| --- | --- |
| 本机 RTX 4070，`mode=auto` | `effective_mode=gpu`、`estimated_mb=2135`、torch 为「GPU 版 PyTorch 2.2.2+cu121（CUDA 12.1，GPU 首选）」 |
| 无可用 GPU，`mode=auto` | `effective_mode=cpu`、`estimated_mb=295` |
| `mode=cpu` | 强制 CPU |
| `mode=gpu` 且 GPU 不可用 | 回退 CPU |

---

## 3. 点击 × 关闭安装页：终止安装并清理残留

### 原问题

- 安装页（浏览器标签/窗口）关闭后，安装进程仍在后台运行，下载继续进行。
- 再次启动时残留文件（`runtime/` 半成品、`*.part`、`dl-*` 目录等）删不掉（Windows 文件句柄未释放 / 并发写入状态文件冲突）。

### 修复

**前端（`scripts/install-page.html`）**

- 安装进行中（`installing` / `extracting` / `verifying`）关闭页面时：
  - `beforeunload` 弹出确认提示「安装仍在进行中，关闭页面将终止安装并清理已下载的残留文件。确定关闭吗？」；
  - 确认关闭后 `pagehide` 用 `navigator.sendBeacon('/api/cancel', ...)` 通知后端。
- 安装未进行时关闭页面不做任何处理。

**Python 侧（`scripts/bootstrap.py`）**

- 页面心跳：`Handler` 记录 `page_alive` / `page_seen`，每次 `GET /` 或 `GET /api/status` 刷新时间戳。
- `serve()` 启动 `_watch_page_closed()` 线程：安装中且超过 `PAGE_ALIVE_TIMEOUT = 8.0` 秒无心跳（页面被关闭/进程被杀）→ 自动 `request_cancel("用户关闭安装页面")`。
- `request_cancel()` 幂等化：先 `CANCEL.set()`，再 `_finalize_cancel()`（结束子进程 → 等 0.4 秒释放句柄 → 重试删除 `runtime/` 与残留 → `clear_confirmed()`），最后状态置为 `cancelled`。
- 残留清理覆盖：`*.part`、`*.part.*`、`*.tar.gz`、`start.flag`、`cancel.flag`、`cleanup.flag`、`report-*.json`、`dl-*` 目录、`wheels-*` 目录、`runtime-extract-*` 目录；统一使用 `_unlink_retry()` / `_rmtree_retry()`（Windows 占用时重试 + 只读文件 chmod）。

**PowerShell 侧（`scripts/bootstrap.ps1` / `scripts/bootstrap-web.ps1`）**

- `bootstrap-web.ps1`：每次响应 `GET /`、`GET /api/status` 刷新 `data/bootstrap/web-alive.stamp` 时间戳；`/api/cancel` 写 `cancel.flag` 并删除 `start.flag`。
- `bootstrap.ps1`：新增 `Test-PageClosed`（`web-alive.stamp` 超过 10 秒未刷新视为关页），在主循环与下载/解压阶段检测，命中后抛「用户已终止安装」；异常分支清理 `cancel.flag`、`cleanup.flag`、`confirmed`、`web-alive.stamp` 与残留目录，状态置 `cancelled`，日志记「用户关闭安装页面」。
- 新增 `Remove-PathRetry`，`Clear-InstallResiduals` 改用重试删除。

**并发写入修复**

- `Write-TextNoBom`（`bootstrap.ps1`）：改为「写临时文件 + `File.Replace`/`File.Move` 原子替换」并重试，避免 `status.json` 被并发写坏或读取方遇到「being used by another process」。
- `bootstrap-web.ps1`：读取 `status.json` 改用 `Read-TextShared`（`FileShare ReadWrite, Delete` + 重试），消除 500 错误。

### 验证

| 验证项 | 结果 |
| --- | --- |
| 演练模式 `--rehearse --port 18081`：计划展示、确认、取消、清理 | 通过 |
| 心跳超时自动取消（测试服务，超时缩短为 3 秒） | 日志出现「检测到安装页面已关闭（3 秒无心跳），自动终止安装并清理残留」 |
| 残留清理（`dl-test/`、`wheels-test/`、`py-test.part`、`start.flag`、`cancel.flag`、`report-test.json`） | 全部删除成功 |
| 语法校验：`py_compile`（bootstrap.py / build-portable.py / hardware.py）、PowerShell `Parser::ParseFile`（bootstrap.ps1 / bootstrap-web.ps1）、`bash -n start.sh` | 全部通过 |

---

## 4. 从 GitHub 拉取并测试

```bash
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
```

### Windows

1. 双击 `start.bat` → 自动打开安装确认页 `http://127.0.0.1:8001/`。
2. 观察确认页：**计算模式**默认应为「自动选择（有可用 GPU 时首选 GPU，否则 CPU）」；有 NVIDIA GPU（驱动 CUDA ≥ 12.1）时计划里应显示「GPU 版 PyTorch 2.2.2+cu121（CUDA 12.1，GPU 首选）」，无可用 GPU 时显示 CPU 版。
3. 点击「确定安装」：
   - 下载便携 Python 时日志应出现 `[npmmirror]` 前缀，速度明显高于原来的约 0.5 MB/s；
   - 若某个源失败，日志应自动切换下一源（`github` / `ghproxy`）。
4. **关页终止验证**：安装进行中直接点浏览器右上角 × → 出现确认提示 → 确认关闭后，等待约 10 秒，`data/bootstrap/install.log` 应出现「用户关闭安装页面」，`data/bootstrap/` 下不应残留 `*.part`、`dl-*`、`wheels-*` 等目录，`runtime/` 应被清理。
5. 重新双击 `start.bat` 可重新安装。

### 不污染环境的演练（推荐先跑）

```bash
python scripts/bootstrap.py --rehearse --port 18081
# 或 Windows: scripts\test-install.bat
```

演练模式在 18081 端口走同一套确认页，可测试「确认 → 确定安装 → 终止 → 清理残留 → 重新确认」，不会下载 Python/依赖，也不改真实 `runtime/`。

### Linux / macOS

```bash
chmod +x start.sh scripts/*.sh
./start.sh
```

- 无系统 Python 时会按 `npmmirror → github → ghproxy` 顺序自举便携 Python 3.10。
- 无桌面环境（服务器 / SSH / 容器）只打印确认页地址，不拉起浏览器。

---

## 5. 变更文件清单

| 文件 | 变更 |
| --- | --- |
| `scripts/bootstrap.py` | 多源测速 + 分片下载便携 Python；`pick_torch_index` 增加阿里云并校验目标轮子存在；`detect_gpu`/`build_plan`/`do_install` 改为 GPU 首选；页面心跳 + 关页自动取消；清理重试 |
| `scripts/bootstrap.ps1` | C# 下载器 `RankSources`/`CancelNow`；多源顺序下载与切源；原子写 `status.json`；`Test-PageClosed` 关页检测；GPU 首选默认；残留清理重试 |
| `scripts/bootstrap-web.ps1` | 页面心跳 `web-alive.stamp`；`Read-TextShared` 共享读；原子写 |
| `scripts/install-page.html` | 计算模式选项与默认值同步；`beforeunload` 提示 + `pagehide` 发送 `/api/cancel`；计划文案 |
| `start.sh` | 无系统 Python 自举改为三源回退 |
| `README.md` | 计算模式、GPU 优先、下载源说明同步 |
| `scripts/build-portable.py` | 打包说明文案同步 |
| `app/services/hardware.py` | 注释文案同步 |
