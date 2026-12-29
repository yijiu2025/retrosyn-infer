# 安装器修复说明：下载提速 · GPU 优先 · 关页终止清理 · 探测提速与 Linux 兼容

> 版本：2026-12-27
> 涉及文件：`scripts/bootstrap.py`、`scripts/bootstrap.ps1`、`scripts/bootstrap-web.ps1`、`scripts/install-page.html`、`start.sh`、`README.md`、`scripts/build-portable.py`、`app/services/hardware.py`

本次修复针对节点安装器（`bootstrap.py` / `bootstrap.ps1`）的几个问题：

1. 便携 Python 下载慢（约 0.5 MB/s，安装卡在「下载便携 Python」）
2. 默认计算模式没有按本机配置选择（支持 GPU 时仍默认 CPU）
3. 点击安装页面右上角 × 不能终止安装进程，已下载内容删不掉
4. 「安装依赖 · 正在测速并选择最快镜像」阶段长时间没有反应（PyTorch 索引探测串行 + 页面读取无总时限）
5. Linux 上运行安装器的兼容性细节（进程组终止、无桌面浏览器、路径/权限）

---

## 0. 安装过程「卡一会」的原因与修复（PyTorch 索引探测）

### 原问题

在「安装依赖」步骤，页面停在「正在测速并选择最快镜像」十几秒到几十秒，日志里只有下一行
「PyTorch 索引测速：…」才出现。原因在 `pick_torch_index()`：

- 旧实现**串行**遍历候选索引（SJTU、官方），每个候选先 `_index_has_target()` 读一次
  `<index>/torch/` 子页，再 `_probe_torch_speed()` 又读一次同一子页并下载 256KB 测速；
- `_http_get` 原来只用 socket 超时（单次读阻塞上限），并没有**总时限**：一个慢速滴流的
  响应可以一直拖下去；
- 官方索引子页 `download.pytorch.org/whl/cpu/torch/` 约 448KB、慢速下整页读取要 14s，
  常速下 2–4s；旧超时 6s/次、串行两个源，实测 `pick_torch_index` 整段 **gpu 17.2s / cpu 53.9s**
  （更早已优化过一次：gpu 13.4s / cpu 28.7s）。

此外 `speed_test_mirrors()`（5 个 PyPI 镜像并行）和 `_rank_python_sources()`（3 个 Python 下载源）
也有同样问题：没有总等待上限，一个慢源（pypi.org 常 30s+、github 直连半分钟）会把整步拖住。

### 修复

均在 `scripts/bootstrap.py`：

| 改动 | 说明 |
| --- | --- |
| `_http_get(..., deadline=)` | 新增**总时限**：从发起请求开始计时，到点即停并返回已读部分；用 `read1()` 避免 `read(n)` 等满 n 字节导致时限失效。`_speed_probe` 同步传入 deadline |
| `_probe_torch_index_one()` | 合并「校验 + 测速」：每个候选只读**一次** `<index>/torch/` 子页（上限 `INDEX_PAGE_PROBE_BYTES = 4MB`、总时限 8s），同时完成 `ok` 判定与测速下载；`ok` 改为三态 `True/False/None`——`None` 表示页面被时限截断没读完，**不能判成缺失** |
| `pick_torch_index()` | 各候选**并行**探测并带总时限（`SPEED_TEST_DEADLINE = 12s`）；一旦某候选「含目标 + 实测 ≥ `GOOD_PROBE_SPEED`（100KB/s）」立即采用并提前结束其余探测；`ok=True` 优先，`ok=None` 仅作兜底；日志把未测源标为「未测（已选定更快源）」 |
| `speed_test_mirrors()` | 汇总加总等待上限；单个镜像的重试 3→2 次、索引页读取带 3s 总时限；到点未返回的源按 0 分记录（不再卡住） |
| `_rank_python_sources()` | 可达性探测 8s→6s、测速 6s→3s，汇总总等待 8s；未测完的源按 0 分排后（下载阶段仍按序回退） |
| `install_deps()` / `_install_torch()` | 探测期间 `set_state(step="安装依赖", detail="正在测速并选择最快镜像" / "正在选择 PyTorch 轮子索引（CUDA 12.1 版）" / "正在测速镜像（mirror）")`，并记录「选用 PyPI 镜像 / 使用索引」，页面不再看起来静止 |

### 验证（本机实测，RTX 4070 / Windows）

| 项目 | 改动前 | 改动后 |
| --- | --- | --- |
| `pick_torch_index("gpu")` | 17.2s | **1.3–1.5s** |
| `pick_torch_index("cpu")` | 53.9s | **1.3–1.5s** |
| `speed_test_mirrors()`（5 镜像并行） | 33–57s | **8.2–9.0s** |
| `_rank_python_sources()`（3 源） | 9.7–12s | **5.4–8.1s** |
| 慢速滴流响应（本地 server 1KB/50ms） | 超过 30s | **2.0s 按总时限截断返回** |
| 选源结果 | gpu→SJTU cu121、cpu→SJTU cpu、PyPI→tsinghua | 同左（未因提速而选错） |
| SJTU 不可用（模拟仅官方源） | — | 3.2s 回退到官方索引 |
| 全部候选不可达（模拟） | — | 2.1s 返回首候选（不抛错） |

`_index_has_target()` 语义核对：SJTU cpu/cu121 → `True`（0.4–0.6s）；阿里云 `pytorch-wheels/cu121`
（目录页，无 `torch/` 子页，请求返回 404）→ `None`（读取失败不判为「确认缺失」）；官方 cpu 子页
在 8s 时限内可能读不完全页 → `None`（不再把「慢」误判成「缺失」）。
因此 `pick_torch_index()` 里「确认含目标」优先、「未知」仅兜底，选源仍稳定落到 SJTU
（1.3s 实测 0.3MB/s，官方 0.03–0.06MB/s）。

---

## 1. 便携 Python 下载提速：多源测速 + 多线程分片

### 原问题

- 安装器只从 GitHub 直连下载 python-build-standalone（实测直连失败或极慢），速度约 0.5 MB/s。
- 单个连接下载 35 MB 需要一两分钟，且失败后没有备用源。

### 修复、验证、从 GitHub 拉取并测试

见下文各节。Linux 兼容补充：

- **Linux 子进程终止**：`_kill_proc` 在 POSIX 下 `os.killpg(os.getpgid(pid), SIGTERM)`，但此前
  `Popen` 未建独立进程组，`killpg` 实际退化为 `proc.kill()`，pip 派生的构建/下载子进程可能残留。
  现统一通过 `_subproc_kwargs()` 给三处 pip 子进程（`_pip_install_stream` / `_pkg_report` / `_pip_run`）
  加 `start_new_session=True`，终止时 `killpg` 生效，关页清理更彻底。
- **Linux 无桌面**：`bootstrap.py` 仅在 `sys.platform == "win32"` 时自动打开浏览器；`start.sh` 的
  `open_url()` 在无 `DISPLAY/WAYLAND_DISPLAY/XDG_CURRENT_DESKTOP` 时只打印地址；
  `install-page.html` 在 Linux 下「选择目录」改为 `prompt()` 手输路径，且 `start.sh` 预先固定
  `models_dir`（`fixed_dir=1`）成只读展示。
- **Linux 可用性核对**：`PY_ASSETS` 含 `linux/x86_64`、`linux/aarch64` 的
  python-build-standalone 资产；`npmmirror` 对 Linux 资产返回 302 到 `cdn.npmmirror.com` 且可下载
  （本机实测 x86_64 资产 200，27.4MB）；SJTU/官方 PyTorch 索引含
  `torch-2.2.2+cu121-cp310-cp310-linux_x86_64.whl`、`torch-2.2.2+cpu-...-linux_x86_64.whl`；
  PyG 索引含 `torch_scatter-2.1.2+pt22cu121-cp310-cp310-linux_x86_64.whl` 与 `+pt22cpu` 版。
  `start.sh` 无系统 Python 时按 `npmmirror → github → ghproxy` 三源自举，解压后
  `runtime/bin/python` 被 `runtime_python()` 识别。**未在真实 Linux 机器上端到端跑过**（本次只在
  Windows 上做了代码/资产/网络可达性核对）。

---

## 2. 便携 Python 多源与 GPU 首选（前次修复，保留）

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
| `scripts/bootstrap.py` | 多源测速 + 分片下载便携 Python；`pick_torch_index` 去掉阿里云（非 PEP 503 索引）并校验 `<index>/torch/` 子页目标轮子；探测提速：`_http_get` 总时限、`_probe_torch_index_one` 合并校验+测速、并行 + 提前结束、三态 `ok`；PyPI 镜像/Python 源测速加总时限；`install_deps` 探测阶段 state 文案；Linux 子进程组 `start_new_session`；`daemon_threads`；`detect_gpu`/`build_plan`/`do_install` GPU 首选；页面心跳 + 关页自动取消；清理重试 |
| `scripts/bootstrap.ps1` | C# 下载器 `RankSources`/`CancelNow`；多源顺序下载与切源；原子写 `status.json`；`Test-PageClosed` 关页检测；GPU 首选默认；残留清理重试 |
| `scripts/bootstrap-web.ps1` | 页面心跳 `web-alive.stamp`；`Read-TextShared` 共享读；原子写 |
| `scripts/install-page.html` | 计算模式选项与默认值同步；`beforeunload` 提示 + `pagehide` 发送 `/api/cancel`；计划文案 |
| `start.sh` | 无系统 Python 自举改为三源回退 |
| `README.md` | 计算模式、GPU 优先、下载源说明同步 |
| `scripts/build-portable.py` | 打包说明文案同步 |
| `app/services/hardware.py` | 注释文案同步 |

---

## 6. 本轮修复（2026-12-28）：解析阶段无反馈 · 首次设置密码误走登录 · 跳过安装与设置页补装

### 6.1 截图 1：安装 PyTorch 时长时间卡住、前端不可见

**现象**：日志停在
`安装 GPU 版 PyTorch（多线程下载）：torch==2.2.2+cu121 torchvision==0.17.2+cu121 --index-url https://mirror.sjtu.edu.cn/pytorch-wheels/cu121 …`
之后终端与安装页长时间无任何输出。

**根因（已核实）**：

1. `_pkg_report` 先以 `--quiet` 静默执行 `pip install --dry-run --report` 解析依赖；各 PyTorch 镜像（SJTU / 官方 / 清华等）均无可用 PEP 658 `.metadata`（SJTU cu121 `.metadata` 返回 404、官方 403、清华无属性 404）。
2. 没有独立元数据时，pip 为读取 METADATA 必须**整包下载 2.45GB 的 torch 轮子**（本机 pip HTTP 缓存 body 实测 `2454824870` 字节即为此物）。
3. 多线程下载路径 `_pkg_download_one` 传入空回调、`pkg_thread_download` 无字节级进度；`--quiet` 又吞掉了 pip 自己的进度输出，前端因此「什么都看不见、也不知道在干嘛」。

**修复**：

- `_pkg_report` 去掉静默：解析 `Downloading / Using cached / Progress X of Y / Collecting / ERROR / WARNING` 实时写入 `set_state(detail=…)` 与日志（节流）。
- 新增 `_resolve_torch_fast`：直接抓 PEP 503 索引页锚点 `#sha256=`，按 `pkg-version` 前缀锁定 `torch`/`torchvision` 轮子 URL 与 sha256，普通依赖用 `_pkg_report_simple` 解析，**彻底绕过 2.45GB 整包下载**。实测日志：
  `已按索引页直接锁定 torch-2.2.2+cu121-cp310-cp310-win_amd64.whl、torchvision-0.17.2+cu121-cp310-cp310-win_amd64.whl 与 0 个普通依赖，跳过整包下载轮子元数据`。
- `pkg_thread_download` 增加字节级进度：`set_state(download={file,done,total,pct,done_total,total_seen,files})`，≥0.35s 节流刷新、≥8s 写日志；`_pkg_download_one` 下完做 sha256 校验。
- pip 兼容与健壮性：旧版 pip（如 `venv` 自带 23.0.1）`--progress-bar` 只接受 `on|off`，传 `raw` 会 `invalid choice: 'raw'` 退出码 2 → 新增 `_pip_supports_progress_bar(py)`，不支持时自动降级为无进度条安装；`_pip_install_stream` 结束段改为 `rc=poll()` → 超时 `wait(60)` → 仍无退出则 kill 并给出明确错误，失败日志带 `rc/cmd/cwd` 与输出末尾 4 行。

### 6.2 截图 2：首次设置管理密码报「管理密码不正确」

**根因**：首次设置门调用 `showGate('', true)` 只改了 DOM 显示，没有同步状态 `state.gateSetup`；点击「设置密码并进入」时 `gateSubmit` 仍走 `/admin/api/auth/login`，而新库无密码 → `auth.py` 抛出 `AppError("管理密码不正确", 401, "BAD_PASSWORD")`。

**修复**：`app/admin_ui/core/api.js` 增加模块级 `gateSetupMode` 与 `isGateSetup()`（`hideGate()` 时复位）；`app/admin_ui/core/app.js` 的 `gateSubmit` 按 `isGateSetup()` 分流到 `/admin/api/auth/setup`，否则走登录。

### 6.3 「跳过完整安装 → 先进入管理后台 → 设置页补装环境」

**安装页**：新增 `跳过完整安装，先进入管理后台` 按钮（待确认/出错时出现，正在安装或已完成时隐藏）与说明文案；后端新增 `POST /api/skip`（`bootstrap.py` 与 `bootstrap-web.ps1`/`bootstrap.ps1` 三处同步支持）。跳过路径 `_do_gateway_install`：

1. `_ensure_python_for_install()`：新机器下载便携 Python（约 35MB，已有则跳过）；
2. 选镜像（自动测速）；
3. 安装 `GATEWAY_REQUIREMENTS` 最小网关依赖（实测 23+ 包，约 60MB：fastapi/uvicorn/pydantic/httpx/psutil/numpy/rdkit 等）；
4. `check_gateway(py)` 校验；写 `data/bootstrap/skip.flag`（`{"at","reason":"user_skip"}`）、状态 `status="skipped", percent=100, skipped=True, admin_ready=True`；
5. `_watch_done` 对 `("done","skipped")` 均以退出码 42 交回启动脚本。

`start.bat` / `start.sh`：检测到 `skip.flag` 且 `fastapi,uvicorn,rdkit` 可导入即**直接进入管理后台**，不再因缺 `torch`/`pystray` 拦回安装页；若网关依赖本身也缺则清掉旧 `skip.flag` 重新进安装页避免死循环。完整安装/补装成功后 `clear_skip_flag()`。

**管理后台**：

- `app/api/routes/admin.py`：`/admin/api/environment` 增加 `missing / gateway_ok / skipped_install / install_running`；新增 `GET /admin/api/environment/install`（运行状态 + `repair-status.json` 的进度）与 `POST /admin/api/environment/install`（后台线程执行 `python scripts/bootstrap.py --repair --repair-target full|gateway --mode auto|gpu|cpu --mirror … --no-open`，与 `_TORCH_SWITCH`/重复任务互斥 409）。
- `app/admin_ui/pages/settings.js`：「设置 → 本机运行环境」卡片新增 `补装 / 修复运行环境（推荐）` 按钮、缺失模块列表、进度文字框 `#envInstalling`；点击后每 2s 轮询进度，完成 toast 并刷新环境信息；补装/切换 GPU 期间禁用相关按钮。
- `scripts/bootstrap.py --repair`：不启 HTTP 服务，进度持续写入 `data/bootstrap/repair-status.json`（临时文件 + `os.replace` 原子写）；`_watch_page_closed` 对 `mode=="gateway"` 跳过模式豁免；`install_deps` 在 PyTorch 变体切换（CPU↔GPU）时先卸载旧版 `torch-scatter/sparse/cluster` 再按新变体 `-f PYG_WHEEL[...]` 重装，修正了补装后 PyG 仍为 `+pt22cpu` 的问题（实测重装为 `+pt22cu121`，CUDA 算子 `scatter_sum` 正常）。

**使用与限制**：

- 全新机器点「跳过完整安装」仍需下载便携 Python（约 35MB）与最小网关依赖（约 60MB），约 1 分钟；已有 runtime 则只需装依赖。
- 跳过后管理后台可用，但**推理 / 模型功能不可用**；进入后在「设置 → 本机运行环境」点「补装 / 修复运行环境」一键补装即可（GPU 约 2.3GB，会自动重装匹配的 PyG 扩展）。
- 跳过模式不触发「关页终止」（避免交接窗口误杀），可随时点「终止」取消。

### 验证记录

| 验证项 | 结果 |
| --- | --- |
| 语法校验：`py_compile`（bootstrap.py / admin.py）、`node --check`（settings.js / app.js / api.js / install-page 内联脚本）、`bash -n start.sh`、PowerShell Parser（bootstrap.ps1 / bootstrap-web.ps1） | 全部通过 |
| 演练 `--rehearse --port 18093`：`/api/status`、页面含 `api/skip`、`POST /api/skip` | 通过，state 转为 installing/gateway，日志正确 |
| 空白 venv 端到端跳过安装（含旧版 pip 23.0.1 兼容） | 通过：23+ 网关包已装、torch/pystray 未装、`status=skipped`、写 `skip.flag`、`missing` 仅剩模型依赖 |
| `--repair --repair-target gateway` | RC=0，`repair-status.json` 内容正确 |
| `--repair --repair-target full`（GPU 2.45GB） | RC=0，状态 `done`「补装完成 / 全部依赖已就绪」；日志出现锁定轮子、多线程下载、sha256 校验；`check_deps` → `ok True missing [] cuda True torch 2.2.2+cu121`；PyG 重装为 `+pt22cu121` |
| 临时 uvicorn 网关（18095）：`/v1/health`、`/admin/api/auth/status` | 均 200；`setup_required:false, password_configured:true` |

### 本轮变更文件

| 文件 | 变更 |
| --- | --- |
| `scripts/bootstrap.py` | 解析可见化 + PEP 503 快速锁定 + 字节级进度 + sha256 校验；pip `--progress-bar` 兼容与 rc 健壮性；`/api/skip`、`--skip`、`--repair/--repair-target/--mode/--mirror`、`_do_gateway_install`、`skip.flag`、`repair-status.json`；PyG 变体切换重装 |
| `scripts/install-page.html` | 跳过按钮与提示文案、`skipped` 状态展示、`startAdminWait` 基础文案参数 |
| `scripts/bootstrap-web.ps1` | 新增 `/api/skip` 路由，`/api/start` 清 `skip.flag`，初始 state 增 `can_skip/skipped/skip_reason` |
| `scripts/bootstrap.ps1` | `skip.flag` 监听与 `--skip` 交接、状态与日志区分、catch 清理 `skip.flag` |
| `start.bat` / `start.sh` | `skip.flag` + 网关可导入时直通管理后台；重新进安装页时清 `skip.flag` |
| `app/api/routes/admin.py` | `/environment` 增 `missing/gateway_ok/skipped_install/install_running`；新增 `GET/POST /environment/install` |
| `app/admin_ui/pages/settings.js` | 补装按钮、缺失模块展示、进度轮询 `pollEnvInstall` |
| `app/admin_ui/core/api.js` / `app.js` | 首次设置门 `isGateSetup()` 分支修复，不再误走登录 |

---

## 7. 本轮修复（2026-12-28 15:25 日志）：PyTorch「多线程下载」后长时间无输出

### 7.1 现象与现场

用户 15:25 的安装日志停在：

```
15:25:14  安装 GPU 版 PyTorch 使用索引：https://mirror.sjtu.edu.cn/pytorch-wheels/cu121
15:25:14  安装 GPU 版 PyTorch（多线程下载）：torch==2.2.2+cu121 torchvision==0.17.2+cu121 --index-url https://mirror.sjtu.edu.cn/pytorch-wheels/cu121 --extra-index-url https://pypi.org/simple
15:29:53  安装 GPU 版 PyTorch：已按索引页直接锁定 torch-2.2.2+cu121-cp310-cp310-win_amd64.whl、torchvision-0.17.2+cu121-cp310-cp310-win_amd64.whl 与 10 个普通依赖，跳过整包下载轮子元数据
```

即从「多线程下载」到「已按索引页直接锁定」之间**静默 4 分 39 秒**，页面上 detail 一直是「正在解析 PyTorch 轮子清单…」不变，看起来像卡死。现场目录 `F:\aaa\retrosyn-infer`（同一提交 `0d55ee9`）的日志确认了上述时间线；终止时无残留目录（`report-simple-*.json` 在 finally 中清理）。

### 7.2 根因（三处叠加）

1. **`_pkg_report_simple` 用 `--quiet` 静默消费 pip 输出**：`_resolve_torch_fast` 解析 torch/torchvision 之外的 8 个普通依赖（filelock/sympy/networkx/jinja2/fsspec/numpy/pillow 等）时调用 `pip --dry-run --quiet --report`，循环里只有 `_check_cancel()`，**没有任何日志/进度/心跳**；慢镜像下这段可以持续数分钟，页面上完全不可见。
2. **盲信 `--extra-index-url`**：镜像测速 `pypi=0.28MB/s` 排第一后，`--extra-index-url` 被固定成 `https://pypi.org/simple`，`_resolve_torch_fast` 直接拿它去解析普通依赖。实测同一个空 venv（pip 23.0.1）解析这 8 个包：**pypi.org 耗时 237 秒**，而中科大镜像只要 **8.4 秒**、清华 13.3 秒（同一批包版本完全一致）。现场 4 分 39 秒即 pypi.org 慢解析所致。
3. **超时形同虚设 + 回退会整包下载**：`_pkg_report_simple` 的 `proc.wait(timeout=300)` 在 `for raw in proc.stdout` 之后才执行——pip 阻塞在连接超时/重试时管道无数据，`for` 永远卡住，300 秒超时根本走不到（用本地黑洞端口实测：超时设 9 秒仍跑满 100 秒）；且快速锁定失败时静默回退到 `_pkg_report`（带 torch 规格跑 `pip --dry-run`，在无 PEP 658 元数据的 PyTorch 索引上会整包下载 2.4GB 轮子），又回到上一轮修掉的「卡几分钟无反馈」。

### 7.3 修复（`scripts/bootstrap.py`）

- **`_run_with_watchdog(proc, prefix, timeout, on_line)`**：后台线程逐行读 stdout 放入队列，主线程按 deadline 轮询；到时限直接 `taskkill /T` 并返回 `-9`。超时不再依赖「管道有输出」才能触发。
- **`_pkg_report_simple`**：去掉 `--quiet`；新增 `log_label` 参数，实时解析 `Collecting / Downloading / Using cached / ERROR` 行写日志与 `set_state(detail=…)`（含已读取文件数、耗时）；每 5 秒无新输出刷新「已等待 N 秒（镜像可能较慢；超时 90 秒后自动换源）」；单镜像总时限 `PKG_REPORT_SIMPLE_TIMEOUT=90s`；超时/失败返回 `None` 交由下一个镜像。
- **`_pypi_index_candidates(preferred)`**：普通依赖解析按「测速最快的非官方镜像 → 传入的 preferred（官方 pypi 除外）→ 官方 pypi 兜底」排序；无测速缓存时先测一次。**官方 pypi.org 永远放最后**（实测慢 20~30 倍）。`_resolve_torch_fast` 依次尝试候选镜像，日志写明最终使用的镜像；`_install_torch`、`_ensure_cuda_torch`、`switch_torch` 的 `--extra-index-url` 也统一走 `pick_mirror_index()`（同上策略）。
- **`_resolve_torch_fast`**：两个目标轮子并行查找（`ThreadPoolExecutor(2)`，各 45s 上限），失败时记录具体原因（哪个包/哪个索引/异常）写入日志；不再要求 `extra_index` 非空；`_find_torch_wheel_url` 逻辑不变（SJTU `torch/` 子页 44KB、目标链接在 30KB 处，远小于 4MB 上限）。
- **`pkg_thread_download`**：进入解析前先 `log("…正在读取 PyTorch 索引页并锁定轮子（…）…")`；`_resolve_torch_fast` 返回 `None` 时**不再静默回退 `_pkg_report`**，而是明确写日志并 `return []`，由 `pip_install` 回退到「pip 直连安装」（`_pip_install_stream` 有 raw 进度条、`Downloading …` 与 8 秒一次进度日志，完全可见）。
- **`_pkg_report`**（PyG 扩展/网关依赖走这里）：同样改用 `_run_with_watchdog`（超时强杀 + 心跳 + 进度），`finally` 中只要子进程仍存活就 `_kill_proc`（此前仅在 `CANCEL` 时杀，异常/超时会留下后台 pip）。
- **旧 pip 兼容**：`_pkg_report_simple` 与 `_pkg_report` 的 `--progress-bar raw` 先经 `_pip_supports_progress_bar(py)` 判断，旧版 pip（23.x 只接受 on/off）自动省略该参数，不再退出码 2。
- 顺手：`TORCH_INDEX` 在文件中两处重复定义（内容相同）保持原样未动，避免无谓 diff。

### 7.4 验证记录（本机 RTX 4070 / Windows，2026-12-28 15:4x）

| 验证项 | 结果 |
| --- | --- |
| `py_compile scripts/bootstrap.py` | 通过 |
| 空 venv（pip 23.0.1）`_resolve_torch_fast`（SJTU cu121 + extra=pypi.org，无测速缓存） | **13.6 秒**返回 12 项（torch/torchvision + 10 个普通依赖，均带 sha256）；日志依次出现「正在解析普通依赖」「pip: Collecting …」「普通依赖解析使用 https://pypi.mirrors.ustc.edu.cn/simple」「已按索引页直接锁定 …」 |
| 同上，测速缓存里 ustc=0.7MB/s、pypi=0.3MB/s（复现 15:25 场景） | **6.9 秒**完成，选中 ustc（不再用 pypi.org） |
| 对照：同批 8 个依赖直接 `pip --dry-run` | pypi.org 237 秒 vs ustc 8.4 秒 vs 清华 13.3 秒（版本一致） |
| 黑洞端口（accept 不响应）`_pkg_report_simple`，时限设 9 秒 | 11.0 秒返回 `None`；detail 出现「已等待 8 秒…超时 9 秒后自动换源」；日志「解析普通依赖超时（>9 秒）」 |
| 黑洞端口 `_pkg_report`，时限 8 秒 | 9.6 秒抛「解析依赖清单超时（>8 秒）」；无残留 pip 进程 |
| `_pkg_report`（空 venv，ustc，`six`） | 3.1 秒返回 1 项，sha256 有值；`解析依赖：读取 six-1.17.0…` 日志正常 |
| 旧 pip 兼容：`--progress-bar raw` 自动省略（venv pip 23.0.1） | 通过（不再 rc=2） |
| `bootstrap.py --help` / `--check` | 通过（`ready: true`、`torch_version 2.2.2+cu121`、`cuda: true`） |
| 快速锁定失败路径 | 代码路径为日志 + `return []` → `pip_install` 走 `_pip_install_stream`（raw 进度可见）；未在真实 2.4GB 下载上重跑 |

### 7.5 变更文件

| 文件 | 变更 |
| --- | --- |
| `scripts/bootstrap.py` | 新增 `_run_with_watchdog`、`_pypi_index_candidates`；`_pkg_report_simple` 可见化 + 90s 超时；`_resolve_torch_fast` 并行查轮子 + 选快镜像解析普通依赖 + 失败原因日志；`pkg_thread_download` 不再静默回退整包 dry-run；`_pkg_report` 看门狗；`_install_torch`/`_ensure_cuda_torch`/`pick_mirror_index` 统一快镜像；旧 pip `--progress-bar` 兼容 |
| `docs/installer-fixes-2026-12-27.md` | 新增第 7 节（现象、三处根因、修复、验证记录） |

---

## 8. 本轮新增（2026-12-28）：模型压缩包导入安装 · 离线 GPU 安装包导入

原项目 `F:/retrochimera` 的调研结论：那边**没有**离线导入安装能力——GPU 包来自下载的 `gpu-pkgs.zip`（cp39、`pip install --target` 生成的已安装目录树，靠 `gpu_manager.py` + `sitecustomize.py` 插到 `sys.path` 最前覆盖 CPU torch），模型权重靠在线下载。本节点运行时是 **Python 3.10.15（cp310 / win-amd64）**，`gpu-pkgs.zip` 不能直接复用；因此本轮按本节点的结构重新实现两个离线导入能力，入口都在管理后台，全程不联网（导入过程本身不访问网络）。

### 8.1 模型压缩包导入（模型管理页）

**入口**：管理后台 → **模型管理** → 顶部「导入模型」按钮（`#mdImportBtn`）展开面板：

- 压缩包路径输入框（`#mdImportPath`）+ 「选择 zip 文件…」按钮（本机原生文件选择框，`POST /admin/api/pick-file`）；
- 模型型号下拉（`#mdImportKey`）：默认「自动识别（按文件名 / 压缩包结构）」，或手动指定 `uspto50k` / `pistachio` / `uspto_full` / `forward_pistachio`；
- 「覆盖已安装模型」开关（`#mdImportForce`）；
- 「开始导入」按钮（`#mdImportGo`）；运行中显示进度条（`meterBar`）、已解压文件/字节统计、最近 6 行日志和「取消导入」按钮（`#mdImportCancel`）。

**支持的包**：与 `scripts/download_model.py` 官方 zip 一致（最外层直接是 `models.json` + `template_localization/` + `smiles_transformer/`，正向模型是 `combined.ckpt` + `vocab.txt`）；**可以多套一层顶层目录**（自动剥掉，规则同 `download_model.extract_zip`）。**不校验官方 MD5**（允许自建镜像 / 重新打包），只校验结构合法与解压后权重是否齐全。

**自动识别规则**（`detect_key`）：

1. 文件名含模型 key 或目录名（如 `retrochimera_uspto50k.zip`、`pistachio.zip`）→ 对应模型；
2. 压缩包只有一层顶层目录且目录名等于某模型 key 或 `dirname` → 对应模型；
3. 看内容：含 `models.json` → 判定为逆向模型，但三个逆向包结构相同无法区分 → **需手动选型号**（返回 `422 UNKNOWN_MODEL`，提示可选型号）；含 `*.ckpt/*.pt/*.pth` 且没有 `models.json` 且只有一个正向模型 → 自动识别为 `forward_pistachio`。

**流程**（后台线程）：

1. `prepare()` 同步校验（路径、zip 合法性、路径穿越、自动识别、目标是否已装、force 语义、内容与型号是否匹配），任何错误直接返回、不落盘；
2. 流式解压（4MB 块，每块检查取消标记；0.25s 节流写进度 2→88%）到 `<dirname>.importing`（剥掉单层顶层目录）；
3. 90% `verifying`：`download_model.is_installed(tmp, kind)` 校验权重齐全；
4. 94% `replacing`：旧目录 rename 为 `<dirname>.old-import`，临时目录 rename 为正式目录；失败回滚；成功后删旧目录；
5. `catalog.invalidate_caches(key)` 清安装/大小缓存 → 100% `done`（`result=ok`）；前端在完成时 `state.sig.models=''` + `loadPage()`，模型卡片立即变为已安装并可加载。

**失败与取消**：取消或异常都会删临时目录；若已进入替换阶段（旧目录已移走），自动把旧目录恢复，异常提示追加「（已恢复原有模型目录）」。导入面板关闭/切页时由 `core/state.js` 的页面 `teardown()` 停止轮询，但后台解压线程继续；重新打开模型管理页会自动恢复进度显示。

**错误码**（`POST /admin/api/models/import` 的 `detail.code`）：

| code | HTTP | 触发场景 |
| --- | --- | --- |
| `NO_SOURCE` | 400 | 路径为空 |
| `SOURCE_NOT_FOUND` | 400 | 路径不存在 |
| `SOURCE_IS_DIR` | 400 | 给的是目录而不是 zip |
| `SOURCE_NOT_FILE` | 400 | 非普通文件 |
| `NOT_ZIP` | 400 | 扩展名不是 `.zip` |
| `EMPTY_ZIP` | 400 | 0 字节 / 空压缩包 / 无文件 |
| `BAD_ZIP` | 400 | 不是有效 zip（损坏 / 下载不完整） |
| `ZIP_UNREADABLE` | 400 | 无法读取 zip |
| `BAD_ZIP_PATH` | 400 | 含绝对路径或 `..` 路径穿越 |
| `UNKNOWN_MODEL` | 400 / 422 | 指定了未知 key（400）；自动识别不出需手动选型号（422） |
| `WRONG_CONTENT` | 422 | 压缩包内容与所选型号不匹配（逆向缺 `models.json`，正向缺权重文件） |
| `ALREADY_INSTALLED` | 409 | 目标已安装且未勾选覆盖 |
| `IMPORT_BUSY` | 409 | 已有导入任务在运行 |
| `TARGET_BUSY` | 409 | 目标目录被占用（替换阶段 rename 旧目录失败） |
| `REPLACE_FAILED` | 500 | 无法写入模型目录（替换阶段，已回滚） |

**接口**（`router prefix /admin/api`，均需 `admin_guard`）：

- `POST /admin/api/pick-file`：body `{initial?, title?, filter?}`，仅 loopback（`127.0.0.1 / ::1 / localhost / testclient`）否则 403 `LOCAL_ONLY`，调 `folder_picker.pick_file()` 返回 `{ok, path, reason, cancelled}`；非 Windows 返回 `{ok:false, reason:"unsupported"}`；
- `GET /admin/api/models/import/status`：`{ok, ...status(), models: models_meta()}`，`status` 含 `running/key/label/dirname/source/target/phase/percent/detail/error/result/force/files_done/files_total/bytes_done/bytes_total/zip_bytes/started_at/done_at/logs[-20:]/models_dir`；
- `POST /admin/api/models/import`：body `{path, key?, force?}`，成功返回 `{ok, started, ...status}`；失败转 `AppError(message, status, code)`；
- `POST /admin/api/models/import/cancel`：返回 `{ok, ...cancel()}`，请求「取消」后由解压循环检测并清理。

### 8.2 离线 GPU 安装包导入（运行环境页）

**入口**：管理后台 → **运行环境** → 「本机运行环境」卡片 → **「导入 GPU 安装包（离线）」**按钮展开面板：路径输入 + 「选择 zip / 目录…」+ 「开始离线导入」；运行中显示步骤、百分比、`<progress>`、detail、最近 5 行日志与「取消导入」；完成后自动刷新 PyTorch 信息。导入前会二次确认（会先卸载当前 PyTorch 再安装包内 GPU 版，期间模型无法加载）。

**要求的包**（仅支持本节点 **cp310 · win_amd64** 轮子）：

- 必需：`torch-2.2.2+cu121-cp310-cp310-win_amd64.whl`、`torchvision-0.17.2+cu121-cp310-cp310-win_amd64.whl`；
- PyG 扩展：`torch_scatter-2.1.2+pt22cu121-…`、`torch_sparse-0.6.18+pt22cu121-…`、`torch_cluster-1.6.3+pt22cu121-…`（三者若包内含部分则必须齐全，后缀须为 `+pt22<cu>`）；**若包内完全不含 PyG 三件套**，则要求当前环境已装匹配的 GPU 版 PyG（均为 `+pt22cu121`）；
- 形式：`.zip`（可含顶层目录，可嵌套 wheel 目录；扁平解到临时 `data/bootstrap/gpu-pkg-<pid>/wheels`）或 wheel 所在目录（直接复用）；
- **拒绝**：非 cp310 / 非 win_amd64 的 wheel（cp39、cp38、cp311、linux、win32 等）、`+cpu` 版 torch、版本不符（要求 torch 2.2.2 + cu121）、PyG 后缀不匹配、原项目那种 `gpu-pkgs.zip` 已解压目录树（识别到 `torch/__init__.py` 或 `/torch/lib/` 会给出「是 cp39 已安装目录树，与 Python 3.10 不兼容」的提示）。

**校验与安装**（`scripts/bootstrap.py --install-gpu-package <path>`）：

1. `_prepare_gpu_wheels`：收集/解压 wheel（4MB 块，可取消，进度 2→28%）；
2. `_wheel_parse` + `_wheel_tag_check`：解析 5/6 段 wheel 文件名，检查 `py/abi/plat` 是否适配当前 Python/平台；
3. `_installed_dist_versions`：子进程用 `importlib.metadata` 读当前环境已装的 torch/PyG 版本；
4. `_plan_gpu_install`：校验必备 wheel、版本与 CUDA 后缀、PyG 齐全性，输出 `uninstall` 列表（现有 torch/torchvision/torch_scatter/torch_sparse/torch_cluster）与 `specs`；
5. 卸载旧包（`pip uninstall -y …`，进度 34→40%）→ `pip install --no-index --only-binary=:all: --find-links <wheel_dir> <specs>`（完全离线，进度 40→92%）；
6. `torch_status(py)` 校验 `variant == "gpu"`；`check_deps(py)` 无缺失则 `clear_skip_flag()`；CUDA 不可用只警告不失败 → done；
7. 状态写入 `data/bootstrap/gpu-package-status.json`（`status/percent/step/detail/error/logs`），由网关 `GET /admin/api/environment/gpu-package` 读取。

**取消**：`POST /admin/api/environment/gpu-package/cancel` 写 `data/bootstrap/cancel.flag`；`bootstrap.py` 的 `CANCEL_FLAG_WATCH=True` 时通过 `_check_cancel()` 检测并删除该标记、抛 `InstallCancelled("用户已取消")`；网关后台线程读取状态文件判断 `status=="cancelled"` → `result="cancelled"` 并记 info 日志（不是 failed）。

**互斥**：`_env_task_busy() = /environment/install 安装任务 或 torch 变体切换 或 GPU 包导入`；任一在跑时三者都返回 `409 ENV_TASK_BUSY`。有模型已加载（`loaded_keys()` 非空）或 `status_list()` 中 `state=="loading"` 时返回 `409 MODELS_RUNNING`。`GET /admin/api/environment/install` 增加 `gpu_package_running` 字段，前端据此区分「补装」与「GPU 包导入」进度，避免误启动补装轮询。

**网关不再 `import torch`**：`GET /admin/api/environment` 改为 `importlib.metadata.version("torch")` + `_torch_cuda_cached()`（子进程探测 CUDA，300s 按 torch 版本缓存），避免网关进程持有 torch DLL 影响离线换装时卸载/重命名。

**接口**：

- `GET /admin/api/environment/gpu-package` → `{ok, ..._GPU_PKG, progress: {status, percent, step, detail, error, logs[-20:]}}`；
- `POST /admin/api/environment/gpu-package` → body `{path}`；路径为空/不存在/非文件 400（`NO_SOURCE/SOURCE_NOT_FOUND/SOURCE_NOT_FILE`）；环境任务忙 409 `ENV_TASK_BUSY`；模型运行中 409 `MODELS_RUNNING`；缺 `scripts/bootstrap.py` 500 `NO_BOOTSTRAP`；成功启动后台线程执行 `sys.executable scripts/bootstrap.py --install-gpu-package <path>`（3600s 超时）；
- `POST /admin/api/environment/gpu-package/cancel` → 写 `cancel.flag`，空闲时返回 `{ok, cancelled:false, running:false}`。

### 8.3 与原项目实现的差异

| 维度 | 原项目 `F:/retrochimera` | 本节点 |
| --- | --- | --- |
| GPU 包形态 | `gpu-pkgs.zip` = cp39 的 `pip install --target` 已安装目录树 | cp310 win_amd64 的离线 wheel（zip 或目录） |
| GPU 生效方式 | `gpu_manager.py` 解到 `data/gpu-pkgs`，`sitecustomize.py` 把该目录插到 `sys.path` 最前覆盖 CPU torch | 直接 `pip uninstall` + `pip install --no-index --find-links` 覆盖 runtime `site-packages`，无影子目录 |
| 模型导入 | 无（仅在线下载） | 复用 `scripts/download_model.py` 的 `MODELS/is_installed/configured_models_dir`，Web 上传（本机路径）导入 |
| Python 版本 | cp39 | cp310（`sysconfig.get_platform()` 为 `win-amd64`） |
| 取消机制 | — | `data/bootstrap/cancel.flag` + `CANCEL_FLAG_WATCH` |

### 8.4 安全与限制

- 两个入口都在 `/admin/api` 下，受 `admin_guard` 鉴权保护；
- `/pick-file` 与 `/pick-folder` 仅允许 loopback 来源（`LOCAL_ONLY`），非本机请求拒绝；
- 模型 zip 校验路径穿越（绝对路径、`..`）后才解压，解压只写 `<dirname>.importing`，不信任压缩包内路径；
- 仅接受**本机磁盘路径**（不经浏览器上传大文件），大包（4GB 级）由本机盘直接读取，避免 HTTP 上传超时；
- 模型导入不校验官方 MD5（自建镜像/重打包友好），GPU 包校验 wheel 标签与版本，防止装错架构/版本；
- 导入 GPU 包期间**不要加载/运行模型**（接口已对 `MODELS_RUNNING` 拦截），完成后刷新「运行环境」页确认 `torch 2.2.2+cu121` 与 CUDA 可用。

### 8.5 验证记录

| 验证项 | 结果 |
| --- | --- |
| `py_compile`：`model_import.py`、`folder_picker.py`、`catalog.py`、`admin.py`、`bootstrap.py` | 通过 |
| `node --input-type=module --check`：`models.js`、`settings.js`、`ui.js`、`state.js` | 通过 |
| 接口冒烟（`TestClient(create_app())`，隔离模型目录，44 项检查） | 全部通过：401 / 状态结构 / 4 模型元数据 / `NO_SOURCE/SOURCE_NOT_FOUND/SOURCE_IS_DIR/NOT_ZIP/BAD_ZIP/BAD_ZIP_PATH` / 自动识别 `uspto50k` 导入完成且无残留 / 409 `ALREADY_INSTALLED` / 422 `UNKNOWN_MODEL` / 手动 `key=pistachio` / 400 未知 key / `WRONG_CONTENT`×2 / 正向自动识别并剥顶层目录 / `force` 覆盖清理旧文件与 `.old-import` / `/admin/api/models` 立即 `installed` + `size_bytes` / 取消命中 `cancelled` 且清理临时目录 / `pick-file` 返回 `ok` / gpu-package 状态 / 空闲 cancel / `NO_SOURCE` / `SOURCE_NOT_FOUND` / 空目录异步 `failed` 且 error 可读 |
| GPU 包校验单元测试（28 项） | 全部通过：`_wheel_parse` 5 个 wheel + 非法名 `None`；`_wheel_tag_check` 接受 5 个 cp310/win-amd64、拒绝 cp39/cp311/linux/cp38-win32；5 wheel 计划 `cuda=cu121` + specs + uninstall；仅 torch+vision 且已装 GPU PyG → 2 specs；缺 PyG + CPU PyG 报错；PyG 后缀错报错；`+cpu` 报错；cp39 报错含提示；zip 带顶层目录收集 5 wheel；`gpu-pkgs.zip` 报错含提示；恶意路径 zip 报错 |
| `pip install --no-index --only-binary=:all: --find-links C:/nonexistent-dir --dry-run "torch==2.2.2+cu121" "torchvision==0.17.2+cu121"` | 成功：全部依赖已满足，不访问网络 |
| 冒烟测试残留清理 | 已删除 `data/bootstrap/bootstrap-py.error`、`data/bootstrap/gpu-package-status.json`（`data/` 不入库） |

### 8.6 变更文件

| 文件 | 变更 |
| --- | --- |
| `app/services/model_import.py` | 新建：模型导入服务（校验、自动识别、流式解压、原子替换/回滚、取消、状态） |
| `app/services/catalog.py` | 新增 `invalidate_caches(key)`；`is_installed` 30s 缓存、`dir_size_bytes` 缓存 |
| `app/services/folder_picker.py` | 新增 `pick_file()`（OpenFileDialog，`RS_PICK_FILTER`）；`_run_pick` 返回 `{ok,path,reason,cancelled}` |
| `app/api/routes/admin.py` | 新增 `/pick-file`、`/models/import`、`/models/import/status`、`/models/import/cancel`、`/environment/gpu-package`、`/environment/gpu-package/cancel`；`_GPU_PKG`/`_env_task_busy`/`_torch_cuda_cached`；`/environment` 不再 `import torch`；`/environment/install` 增加 `gpu_package_running`；`/pick-folder` loopback 名单加 `testclient` |
| `scripts/bootstrap.py` | 新增 `--install-gpu-package`：`_wheel_parse`、`_wheel_tag_check`、`_prepare_gpu_wheels`、`_installed_dist_versions`、`_plan_gpu_install`、`install_gpu_package`、`CANCEL_FLAG_WATCH`/`_check_cancel`；`cleanup_residuals` 清理 `gpu-pkg-*` |
| `app/admin_ui/pages/models.js` | 模型管理页导入模型 UI：面板、选文件、提交、1s 轮询、进度/日志/取消、完成刷新、`teardown()`、`load()` 恢复任务 |
| `app/admin_ui/pages/settings.js` | 运行环境页「导入 GPU 安装包（离线）」：折叠面板、选 zip/目录、确认、2s 轮询、进度/日志/取消、完成刷新、与其它环境任务互斥 |
| `app/admin_ui/core/ui.js` | 未安装提示增加「点本页上方『导入模型』直接导入模型 zip」 |
| `app/admin_ui/core/state.js` | `navigate()` 增加页面 `teardown()` 钩子 |
| `README.md` | 更新 5.2 管理后台导入、5.5 提示文案、第 8 节离线 GPU 包、第 10 节菜单、FAQ、English 简补 |

---

## 9. 本轮修复（2026-12-28 17:10 日志）：多线程下载阶段静默无进展 · 明确安装阶段不装模型权重

### 9.1 现象与现场

用户贴出的 17:10 日志停在：

```
pip: Collecting mpmath<1.4,>=1.1.0 (from sympy)
17:10:41  安装 GPU 版 PyTorch：普通依赖解析使用 https://pypi.mirrors.ustc.edu.cn/simple
17:10:41  安装 GPU 版 PyTorch：已按索引页直接锁定 torch-2.2.2+cu121-cp310-cp310-win_amd64.whl、torchvision-0.17.2+cu121-cp310-cp310-win_amd64.whl 与 10 个普通依赖，跳过整包下载轮子元数据
17:10:41  安装 GPU 版 PyTorch：共 12 个包，使用多线程下载（每包 8 线程，同时 4 个包）
```

现场 `F:/aaa/retrosyn-infer/data/bootstrap/install.log`（41 行）证实：从 `17:10:41` 到 `17:14:22`「安装 GPU 版 PyTorch（本地安装）：--no-index --find-links …wheels-5528 …」之间**整整 221 秒没有任何一行日志**，安装页 detail 停在「…共 12 个包，使用多线程下载…」，看起来完全卡死；`17:16:34` 用户终止安装。同时用户提出：**模型必须进后台手动安装，自动安装阶段不要装模型**。

### 9.2 根因

1. **探测/等首字节阶段零日志、零心跳**：`pkg_thread_download` 只在有字节到达时（`_bytes`，每 0.35s 刷状态、每 8s 写日志）才输出；而 `_pkg_download_one` 对每个包先 `_probe_download(url, timeout=20.0)`——HEAD 失败再 GET，各 20 秒、合计最多 40 秒；12 个包、4 并发，仅探测就最多 3 轮 ≈ 120 秒以上，期间**没有任何事件/日志**，`_download_part` 收到首字节前同样静默。这就是 221 秒「停一会看不到动静」的直接原因。
2. **总字节从未登记，进度信息失真**：`pkg_thread_download` 里定义了 `_on_file_total(name, total)` 却**从未调用（死代码）**；`_download_part` 的回调只传 `total=0.0`，多线程路径下 `total_bytes_seen` 恒为 0 → `total_est = max(0, done_bytes) = done_bytes` → `frac` 恒为 0.9、百分比直接跳到阶段上限、detail 永远是「已下载 X / 共约 X」，既看不到真实总量也看不出还剩多少。
3. **单包无开始/完成日志**：哪个包开始下载、大小多少、是否走分片/单连接、是否完成，全都没有日志；12 个包在 4 并发下轮转，没有这些信息很难判断「是在下大包还是卡住了」。
4. **文案歧义**：计划项写「安装 N 项**模型**与化学依赖」、日志标签「安装模型与化学依赖」，容易被理解为「会自动装模型权重」。经全仓库核查（`scripts/bootstrap.py`、`bootstrap.ps1`、`start.bat/sh`、`app/main.py`、`app/services/model_manager.py`、`model_runtime.py`、`model_import.py`、后台前端等）：**安装/启动/预加载阶段不存在任何下载或安装模型权重的代码**——`scripts/download_model.py` 只在用户手动执行或后台导入已有 zip 时被复用，`app/main.py` 首次启动只写 `default_model/preload_models` 键，`model_manager` 预加载前先 `is_installed()` 判断未安装就跳过。本轮仅澄清文案并固化这一约束。

### 9.3 修复（`scripts/bootstrap.py`、`scripts/install-page.html`）

- **独立心跳线程**：`pkg_thread_download` 新增 `_heartbeat` 线程（`PKG_HEARTBEAT_SECONDS = 5.0`），下载进行期间每 5 秒必刷一次 `set_state(detail=…, download=…)`，并在距上次日志 ≥4 秒时写一行进度日志（含已下载/总量、已完成包数、当前阶段、当前包）：探测阶段显示「正在探测下载源（已获取大小 X，判断是否支持分片）」+「若长时间停在此处，说明镜像响应慢，超时后会自动回退」；无字节到达时附「（已等待 N 秒）」；`finally` 中 `stop_evt.set()` + `join`，异常/取消不会遗留线程。
- **每包真实总字节登记**：`_pkg_download_one` 新增 `on_event(kind, info)` 事件回调；探测拿到总大小后立即 `probe` 事件 → 外层 `_on_file_total(name, total)` 登记进 `seen_names/total_bytes_seen`；同时单连接回退改用 `_download_single(..., on_bytes=...)` 的字节级回调（不再丢弃直连进度）→ `total_est = max(total_bytes_seen, done_bytes, known_bytes)`，`pct` 与 `detail` 显示真实「已下载 X / 共 Y」，页面 `#dlbox`（`done/total/pct/done_total/total_seen/files`）恢复真实进度。
- **逐包阶段日志**：`probe_start`/`probe`/`part_start`（「开始下载 pkg（3.0 MB，8 线程分片）」）/`merge`（「分片下载完成，正在合并」）/`fallback`（「分片失败，回退单连接重试：…」）/`single_start`/`skip`（「已在本地缓存，跳过下载」）/`done`（「已下载 pkg（3.0 MB）」），全部写入 `install.log` 与页面 `logs`。
- **收尾汇总**：全部完成后打印「全部 N 个包下载完成，共 X，耗时 T 秒」，再把 `download` 置空进入本地安装阶段。
- **单连接小包阈值**：`PKG_MIN_CHUNK` 512 KB → 1 MB，小包直接单连接，减少「先 HEAD/GET 探测再分片」的等待。
- **文案澄清 + 不自动装模型**：
  - 安装计划项改为「安装 N 项**运行时与化学依赖**（多线程下载；不含模型权重，模型需装好后进管理后台手动导入）」；
  - 日志标签「安装模型与化学依赖」→「安装运行时与化学依赖」，并在该阶段开始处打印「说明：本阶段只下载 Python 依赖包，不会自动安装模型权重；模型需在管理后台「模型管理 → 导入模型」手动安装」；
  - `bootstrap.py` 文件头注释明确写出「安装器绝不自动下载或安装模型权重……请勿在此流程中加入任何自动拉取模型权重的逻辑」；
  - README 第 3 节新增同义说明；**未新增任何自动下载模型权重的逻辑**。

### 9.4 验证记录（本机 Windows，2026-12-28 18:2x；本地回环 HTTP 模拟，不访问外网）

| 验证项 | 结果 |
| --- | --- |
| `runtime/python.exe -m py_compile scripts/bootstrap.py` | 通过 |
| 自测 1：6 个 3 MB 包，支持 Range 的分片慢速服务（64KB/0.35s） | 6 个文件全部下载成功、sha256 校验通过；日志依次出现「共 6 个包，使用多线程下载…」「开始并发下载，进度与心跳每约 5 秒刷新…」「开始下载 pkg0（3.0 MB，3 线程分片）」「…已下载 9.0 MB / 共 12.0 MB · 已完成 0/6 个包 · 正在下载（3.0 MB）（已等待 5 秒）」…「分片下载完成，正在合并」「已下载 pkgX」「全部 6 个包下载完成，共 18.0 MB，耗时 10 秒」；最终 `percent=62.5`、`download=None` |
| 自测 2：2 个 1.2 MB 包，不支持 Range + 首字节延迟 1.5s 的慢服务 | 自动走单连接；日志出现「开始单连接下载 slow1（1.2 MB）」，5s/10s 各一条「已下载 512 KB / 共 2.3 MB · 已完成 0/2 个包 · 正在单连接下载（1.2 MB）（已等待 5 秒）」「已下载 2.0 MB / 共 2.3 MB …（已等待 10 秒）」，下载完成、校验通过 |
| 自测 3：HEAD 探测延迟 1.2s 的分片服务 | 日志出现「p0：正在探测下载源」「p2：正在探测下载源（已获取大小 2.0 MB，判断是否支持分片）」，随后正常分片下载完成 |
| 自测 4：sha256 不一致的包 | 1 秒内抛「多线程下载依赖失败：bad：文件校验失败（sha256 不一致）」，无心跳线程残留（`Threading.enumerate()` 仅 MainThread + 本地测试服务线程） |
| 全仓库核查「是否会自动装模型权重」 | 无任何自动下载/安装模型权重的代码路径；仅 `scripts/download_model.py`（手动脚本）与 `app/services/model_import.py`（按本机 zip 路径导入已有包，不联网） |
| `node --input-type=module --check`（install-page.html 本次仅改一行中文文案，未改脚本语法） | 无需重跑；文案为纯文本替换 |

### 9.5 变更文件

| 文件 | 变更 |
| --- | --- |
| `scripts/bootstrap.py` | `_download_single` 增加 `on_bytes` 字节级回调与 `on_progress=None` 可选；`_pkg_download_one` 增加 `on_event` 阶段事件、探测后登记总大小、单连接回退保留进度；`pkg_thread_download` 新增 5s 心跳线程、每包真实总量统计（修复 `_on_file_total` 死代码）、逐包阶段日志与收尾耗时汇总、模型权重说明日志；`PKG_MIN_CHUNK` 512KB→1MB、`PKG_HEARTBEAT_SECONDS=5.0`；`install_deps` 标签改写；文件头注释固化「不自动装模型权重」 |
| `scripts/install-page.html` | 安装计划项文案改为「安装 N 项运行时与化学依赖（多线程下载；不含模型权重，模型需装好后进管理后台手动导入）」 |
| `README.md` | 第 3 节新增「安装阶段只装运行环境与 Python 依赖，不会自动下载/安装模型权重」说明 |
| `docs/installer-fixes-2026-12-27.md` | 新增第 9 节（现象、根因、修复、验证记录、变更文件） |

---

## 10. 本轮修复（2026-12-28 18:35 日志）：pip 安装时反复出现「... is installed in runtime\Scripts which is not on PATH」

### 10.1 现象

用户贴出安装日志：

```
18:35:57    WARNING: The script isympy.exe is installed in 'F:/aaa/retrosyn-infer/runtime/Scripts' which is not on PATH.
18:36:08    WARNING: The scripts f2py.exe and numpy-config.exe are installed in 'F:/aaa/retrosyn-infer/runtime/Scripts' which is not on PATH.
```

现场完整日志里这类 WARNING 共 21 条（`isympy`/`f2py`/`numpy-config`/`torchrun`/`uvicorn`/`tqdm`/`distro`/`normalizer`/`fabric`/`lightning`/`graphium` 等），看着像出错，实际**不影响安装**：18:43:08 已 `安装完成并校验通过：3.10.15 · torch=2.2.2+cu121 · CUDA=True`。

### 10.2 根因

便携 Python 解压在 `runtime/` 下，pip 把带 console_scripts 入口的包（sympy、numpy、torch、uvicorn 等）的 `*.exe` 启动器装到 `runtime\Scripts`，而该目录不在系统 `PATH` 里，pip 24.1 默认会对每个包打这条 WARNING。`bootstrap.py` 启动 pip 子进程时直接把 `os.environ` 复制过去，也没有传 `--no-warn-script-location`，于是警告刷屏。

### 10.3 修复（`scripts/bootstrap.py`）

- 新增 `_env_with_scripts(py)`：复制当前环境变量后，把目标 Python 的 `Scripts`（Windows）/ `bin`（POSIX）与解释器所在目录前插进 `PATH`（仅当目录存在且未出现过）；同时统一设置 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`。所有 pip 子进程（`_pip_install_stream`、`_pkg_report_simple`、`_pkg_report`、`_pip_run`）统一改用该函数取 env，从根上消除警告，也让安装后的 `uvicorn.exe`、`torchrun.exe` 等脚本可直接按名字调用。
- 所有 `pip install` 命令（`_pip_install_stream` 两条分支、`_pkg_report_simple`、`_pkg_report`）补上 `--no-warn-script-location`（pip 24.1.2 支持，旧版 pip 亦支持该参数），作为兜底静默；`--dry-run` 解析路径也一并加上，日志不再刷这类提示。
- 未改任何控制流与进度逻辑，第 9 节的心跳/逐包日志保持原样。

### 10.4 验证记录

| 验证项 | 结果 |
| --- | --- |
| `runtime/python.exe -m py_compile scripts/bootstrap.py` | 通过 |
| `_env_with_scripts(F:/aaa/retrosyn-infer/runtime/python.exe)` | PATH 前两项为 `...\runtime\Scripts`、`...\runtime`，`PYTHONUTF8=1` |
| 现场便携 Python 24.1.2 `pip install --dry-run --no-warn-script-location six` | 退出码 0，输出不含 `not on PATH` |
| 现场完整安装（同一提交 `606c660`，未含本次修复） | 18:43:08 安装完成并校验通过（torch=2.2.2+cu121、CUDA=True）；21 条 PATH 警告仅噪音，未影响安装 |
| 加 `--no-warn-script-location` 的 `pip install --target <tmp> sympy` | 退出码 0，无 PATH 警告 |

### 10.5 变更文件

| 文件 | 变更 |
| --- | --- |
| `scripts/bootstrap.py` | 新增 `_env_with_scripts(py)`；4 处 pip 子进程 env 改用该函数；`_pip_install_stream`/`_pkg_report_simple`/`_pkg_report` 的 `pip install` 补 `--no-warn-script-location` |
| `docs/installer-fixes-2026-12-27.md` | 新增第 10 节 |

---

## 11. 本轮修复（2026-12-28 18:42 现场）：环境页显示「PyTorch 未安装」· 安装页等待管理界面超时 · 模型权重归拢到设置页并支持在线下载

对应现场反馈：

1. 安装完成后安装页停在「管理界面尚未响应（已等待 60+ 秒）…请查看右下角托盘图标，或重新双击 start.bat」，其实网关已经在跑；
2. 管理后台「设置 → 本机运行环境」里明明已装好 GPU 版 torch，却显示 **PyTorch 未安装**，旁边还挂着「安装 GPU 版（CUDA 12.1，约 2.3GB）」按钮；
3. 不知道模型权重该在哪儿装、装完怎么加载；
4. 希望**既能在线下载模型，也能手动选择 zip 安装包**；
5. 希望「模型权重」和「运行环境」的设置**放在一起**。

### 11.1 BUG 1：环境页永远显示「PyTorch 未安装」

**根因**：`app/api/routes/admin.py` 的 `environment()` 里判断 torch 变体时写了 JS 风格的
`version.toLowerCase()`（本应是 Python 的 `version.lower()`）。只要本机装了 torch，这一行就抛
`AttributeError: 'str' object has no attribute 'toLowerCase'`，被外层 `except Exception: pass` 静默吞掉，
`torch_info` 保持初始值 `{"installed": False, "variant": "none", "version": "", "cuda": False}`。
表现就是：安装器校验 `torch=2.2.2+cu121 · CUDA=True` 明明通过，管理后台却一直显示「未安装」，
并一直显示「安装 GPU 版」按钮；`can_install_gpu` 为真时用户点它还会再下一遍 2.3GB。

**修复**：

- `app/api/routes/admin.py`：改为 `version.lower()` 并加注释说明踩坑；装了 torch 后按版本号里的
  `+cu` 判定 `variant="gpu"`（否则 `cpu`），GPU 版再走原有的子进程 `_torch_cuda_cached()` 探测 CUDA 可用性（不占网关进程 DLL）。
- 全仓 `grep toLowerCase` 仅剩 Web 前端 JS 中的合法用法，Python 侧无残留。

**前端按钮同步改语义**（`app/admin_ui/pages/settings.js`）：

- 已装 GPU 版 → PyTorch 行显示 `GPU 版（CUDA） · 2.2.2+cu121 · CUDA 可用/不可用`；按钮变为
  「卸载 GPU 版并回到 CPU 版」；不再出现「安装 GPU 版」。
- 已装 CPU 版 → 显示 `CPU 版 · <版本>`；旁边保留「安装 GPU 版（CUDA 12.1，约 2.3GB）」且**不再是主按钮**（仅未装任何 torch 时主按钮）。
- 补齐 / 修复按钮文案由「重新校验并补装运行环境」改为 **「修复 / 重新安装运行环境」**（仅在 `skipped_install` 或检测到缺失模块时才标为主按钮、并显示「补装 / 修复运行环境（推荐）」）；
  确认弹窗会写明当前 PyTorch 变体，并提示已就绪的组件会跳过、只换变体请用旁边按钮。

### 11.2 BUG 2：安装页「管理界面尚未响应」始终超时

**根因**：`scripts/install-page.html` 的 `tryOpenAdmin()` 用 `fetch('/admin/api/whoami')` 探测管理后台是否就绪，
但 `app/api/deps.py` 的 `admin_guard` 只豁免 `/admin/api/auth/status`、`/admin/api/auth/login`（以及未设密码时的 `/admin/api/auth/setup`），
`whoami` 需要管理会话令牌 → 未登录必然返回 401 → `r.ok` 恒为 false → 永远不跳转，安装页只能干等到超时。

**修复**：改为探测 **`/admin`** 静态首页，并要求响应 HTML 同时包含 `'RetroSyn'` 与 `'tokenGate'` 两个标识。
原因：安装器自己占用 8001 端口时对 `/admin` 返回 503 占位页（`bootstrap.py` 的 `Handler.do_GET`），
网关起来后 `/admin` 才会返回管理后台 `index.html`（200）。这样既能识别「网关尚未接管端口」，也不会误判安装器占位页。
超时提示文案同步更新：写明已等待秒数、可手动访问 `http://127.0.0.1:8001/admin`（首次需设置管理密码），
或查看右下角托盘图标（左键单击打开管理后台）/ 重新双击 `start.bat`。

### 11.3 新增：模型权重在线下载（后台服务 + API + 两处入口）

**服务层** `app/services/model_download.py`（新建）：

- 复用 `scripts/download_model.py` 的 `MODELS` 元数据、`install_model()`（figshare 官方源自动探测 → 6 线程分片断点续传 → MD5 校验 → 安全解压 → 原子替换，
  取消时保留分片可续传），状态机为进程内字典 + 单后台线程，与 `model_import` 互斥（`IMPORT_BUSY` / `DOWNLOAD_BUSY`）。
- 进度阶段统一为 `downloading / extracting / probing / verifying / done / error / cancelled`，带百分比、速度、详情与最近 30 条日志；
  下载 3→90%、校验 90.5%、解压 93→99%、完成 100%。

**API**（`app/api/routes/admin.py`，均在 `admin_guard` 之后）：

| 接口 | 作用 |
| --- | --- |
| `GET /admin/api/models/download/status` | 返回状态机（running/key/label/phase/percent/detail/bytes/speed/logs/result/error）、`models` 清单（含 `installed`、`dirname`、`zip_bytes`）与 `models_dir` |
| `POST /admin/api/models/download` `{key, force}` | 开始在线下载指定模型；`key` 不在清单 → 400 `UNKNOWN_MODEL`，已有任务 → 409 `DOWNLOAD_BUSY`，正在导入 zip → 409 `IMPORT_BUSY` |
| `POST /admin/api/models/download/cancel` | 取消下载（保留分片，下次自动续传） |

下载或导入完成后会调用 `catalog.invalidate_caches(key)`，模型卡片立即可加载。

**脚本层** `scripts/download_model.py`：

- 抽出可复用的 `install_model(key, models_dir, *, from_zip, url, threads, force, keep_zip, no_checksum, check, log, on_progress, cancel)`，返回 `{key, ok(ok|skipped|error), target, zip_path, error}`；
  命令行 `install_one()` 改为薄封装，行为不变；新增 `_Cancelled` 取消异常与 `on_progress(phase, done, total, extra)` 回调。

**前端入口**（两处，共用同一套 API）：

1. **设置 → 本机运行环境 → 「模型权重（在线下载 / 选择 zip 安装）」区块**（`app/admin_ui/pages/settings.js`）：
   列出 4 个模型（已安装/未安装标签、目录名、压缩包大小），每行有
   **「在线下载安装 / 重新下载」** 与 **「选择 zip 安装」** 两个按钮；进度条 + 日志 + 取消 + 结果提示都在区块内刷新；
   zip 表单可填路径或用「选择 zip 文件…」弹本机原生文件框，可选型号（自动识别 / 指定 key）与「覆盖已安装模型」。
   区块右上角有「到模型管理加载」直达按钮。
2. **模型管理页**（`app/admin_ui/pages/models.js`）：顶部按钮改为「在线下载」（展开下载面板，每模型一行可在线下载/重新下载/取消，带进度与日志）与「选择 zip 导入」；
   装好后在模型卡片点「加载」即可。

**归拢**：模型下载 / zip 导入与运行环境信息现在都在同一张卡片（「设置 → 本机运行环境」）里，不必再在两个页面间来回找。

### 11.4 关于 Linux 下的 `.exe`（用户提问）

pip 安装带 `console_scripts` 入口的包（sympy、numpy、torch、uvicorn、lightning 等）时，会在 `runtime/Scripts`（Windows）生成 `isympy.exe`、`f2py.exe`、`torchrun.exe`、`uvicorn.exe`、`lightning.exe`、`fabric.exe`…
这些只是**启动器包装**。在 Linux / macOS 下同名的无扩展名可执行脚本（首行 `#!/usr/bin/env python` 之类 shebang）会生成在 `runtime/bin/`，
功能等价；不存在「Windows 的 exe 到 Linux 不能用」的问题——代码走的是 `python -m`（网关用 `python -m app.launcher`），本来就不依赖这些 exe。
`scripts/bootstrap.py` 的 `_env_with_scripts()` 已按平台把 `runtime/Scripts` 或 `runtime/bin` 注入子进程 PATH 并加 `--no-warn-script-location`，两端都不再刷「not on PATH」警告。

### 11.5 验证记录

| 验证项 | 结果 |
| --- | --- |
| `runtime/python.exe -m py_compile app/api/routes/admin.py app/services/model_download.py scripts/download_model.py` | 通过 |
| `node --input-type=module --check`（`settings.js`、`models.js`） | 通过；`install-page.html` 内联脚本 `node --check` 通过 |
| 隔离回环测试（`RETROSIN_MODEL_MIRROR` 指向本地 HTTP 服务、临时模型目录，9MB/小 zip 两轮） | `start('uspto50k', force=True)` → 日志「[下载]→[来源]→校验 MD5 … 通过→[解压]→[完成]」→ `result=ok, phase=done, percent=100` → `installed=True`，解压文件齐全 |
| 取消 / 互斥测试 | 下载中再次 `start` → 409 `DOWNLOAD_BUSY`；`cancel()` → `result=cancelled, phase=cancelled`，分片 `*.zip.parts` 保留可续传 |
| 进度阶段测试 | 下载中 `phase=downloading, percent≈20.7, detail="已下载 1.8 MB / 共 8.6 MB · 3.2 MB/s"`（修复前曾把下载进度误标成解压） |
| FastAPI TestClient 冒烟（隔离 `config.data_dir/models_dir`、禁用联网与模型池启动） | 未登录 `/admin/api/environment` → 401 `ADMIN_UNAUTHORIZED`；登录后 `GET /admin/api/environment` → `torch={installed: True, variant: 'gpu', version: '2.2.2+cu121', cuda: True}`、`gpu=NVIDIA GeForce RTX 4070`、`can_install_gpu=True`；`GET /admin` → 200 且含 `RetroSyn` + `tokenGate`；`GET /admin/api/models/download/status` → 4 个模型全 `installed=False`、`models_dir` 为隔离目录；`POST /admin/api/models/download {"key":"nope"}` → 400 `UNKNOWN_MODEL`；`POST /admin/api/models/download {"key":"uspto50k"}` → 轮询至 `result=ok`、`installed=True`、`models.json` 落盘；`POST /admin/api/models/import` 不存在的 zip → 400 `SOURCE_NOT_FOUND` |
| 测试环境隔离说明 | 首次未隔离的回环测试曾把开发机 `F:/retrochimera/models/retrochimera_uspto50k` 覆盖为测试小 zip 内容；已删除被覆盖目录并用原始 `retrochimera_uspto50k.zip` 重新解压恢复（`template_localization/combined.ckpt` 215,037,640B 等完整），其余 3 个模型目录未受影响；之后所有测试均使用临时目录隔离 |

### 11.6 变更文件

| 文件 | 变更 |
| --- | --- |
| `app/api/routes/admin.py` | `environment()` 修 `version.toLowerCase()` → `lower()`；新增 `/admin/api/models/download/status`、`POST /admin/api/models/download`、`POST /admin/api/models/download/cancel` 三个路由并接入 `model_download` |
| `app/services/model_download.py` | **新建**：模型在线下载状态机（后台线程、进度/日志/取消、与 `model_import` 互斥、完成后刷新 catalog 缓存） |
| `scripts/download_model.py` | 抽出 `install_model()`（可复用、带 `on_progress`/`cancel`/`log` 回调与 `_Cancelled`）、`_download_range/_download_single` 支持取消、`extract_zip` 支持进度与取消并清理临时目录；`install_one()` 改为薄封装 |
| `scripts/install-page.html` | `tryOpenAdmin()` 改为探测 `/admin` 并校验 `RetroSyn`+`tokenGate`；超时文案更新 |
| `app/admin_ui/pages/settings.js` | 新增「模型权重（在线下载 / 选择 zip 安装）」区块及其状态机、轮询、事件；PyTorch 变体行与 CUDA pill；按钮文案改为「修复 / 重新安装运行环境」、已装 GPU 版时不显示「安装 GPU 版」 |
| `app/admin_ui/pages/models.js` | 模型管理页新增「在线下载」面板（每模型下载/重新下载/取消 + 进度日志），与 zip 导入并列入口 |
| `README.md` | 补充 Linux 下 `.exe` 与 `runtime/bin` 说明、模型在管理后台的在线下载 / zip 直接安装入口（设置 → 运行环境 → 模型权重） |

## 12. 本轮修复（2026-12-28 晚）：启动后「一直弹 cmd 黑窗又关闭」· 运行环境页/菜单重整理

用户反馈：启动服务后桌面**一直弹出黑色 cmd 窗口又立刻关闭**；并要求把「运行环境」菜单/页面优化、重新归拢。

### 12.1 根因：无控制台进程启动控制台程序未传 `CREATE_NO_WINDOW`

Windows 下 `start.bat` 用 `pythonw.exe -m app.launcher --tray-host` 启动宿主，宿主再拉起 `pythonw.exe -m app.launcher --tray`。
`pythonw.exe` 是 **GUI 子系统程序（没有控制台）**。这种进程通过 `subprocess` 启动「控制台子系统」子程序（`nvidia-smi.exe`、`powershell.exe`、`cmd.exe`、`taskkill.exe`、`pip` 等）时，
若未指定 `creationflags=CREATE_NO_WINDOW`，Windows 会为子进程**新建一个可见的 conhost 控制台窗口**，程序结束窗口随即关闭——
表现为屏幕上「不断弹出一个黑窗又马上消失」。

高频触发点（每 5 秒一次，正好对应「一直弹」）：

| 位置 | 子进程 | 触发频率 |
| --- | --- | --- |
| `app/services/runtime_info.py` `gpu_info()` | `nvidia-smi --query-gpu=...` | 原 5 秒缓存 + 概览页每 5 秒轮询 `/admin/api/overview` + 算力共享心跳 10 秒；**每 5 秒闪一次** |
| `app/api/routes/admin.py` `_nvidia_cuda_version()` | `nvidia-smi` | `/admin/api/environment`、切换/补装/导入 GPU 包的按钮可用性判断 |
| `app/tray.py` `_copy_text()` | `cmd /c clip` | 托盘右键「复制管理地址」 |
| `app/services/folder_picker.py` `_run_pick()` | `powershell -STA ...`（WinForms 对话框） | 设置页「选择目录 / 选择 zip 文件…」 |
| `app/services/cli_search.py` `run_cli_search()` | 上游 CLI 子进程 | `search_backend="cli"` |
| `scripts/bootstrap.py` | `nvidia-smi`、`py -c`、`pip`（多线程安装/卸载/报告）、`taskkill` | 安装、补装、切 torch、导入 GPU 包期间 |
| `app/api/routes/admin.py` 切换/补装/GPU 包三处 | `python scripts/bootstrap.py ...` | 环境任务期间 |
| `app/launcher.py` `_run_host()` | `pythonw -m app.launcher --tray` | 宿主每次拉起服务（兜底：即使宿主被 `python.exe` 启动也不闪窗） |

### 12.2 修复：统一 `no_window_kwargs()` + 降低 `nvidia-smi` 调用频率

1. **新建 `app/services/proc.py`**：
   ```python
   def no_window_kwargs() -> Dict[str, Any]:
       if os.name == "nt":
           return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
       return {}
   ```
   Windows 下所有子进程调用统一 `**no_window_kwargs()`（或 `creationflags`）；Linux/macOS 不受影响。
2. **`app/services/runtime_info.py`**：`gpu_info()` 的 `nvidia-smi` 调用加 `no_window_kwargs()`；缓存从 5 秒延长到 **15 秒**（`_GPU_CACHE_TTL_S`），且**无 GPU 时也缓存**（原逻辑 `data is not None` 时才缓存，没有 NVIDIA GPU 的机器反而每 5 秒反复 `shutil.which` + 探测）；新增 `invalidate_gpu_cache()`。
3. **`app/services/hardware.py`**：新增 `invalidate_cache()`（清设备/静态/GPU 缓存）。
4. **`app/api/routes/admin.py`**：
   - `_torch_cuda_cached()`（`python -c`）、`_nvidia_cuda_version()`（`nvidia-smi`）、三处 `subprocess.run(bootstrap.py ...)`（切 torch / 补装 / 导入 GPU 包）全部加 `**proc.no_window_kwargs()`；
   - 三个环境任务完成后调用 `hardware.invalidate_cache()`，使环境页切换后立即看到新 PyTorch 变体（不再等缓存过期）。
5. **`app/tray.py`**：`cmd /c clip` 加 `no_window_kwargs()`（托盘「复制管理地址」不再闪窗）。
6. **`app/services/folder_picker.py`**：`powershell -STA` 加 `no_window_kwargs()`；`CREATE_NO_WINDOW` 只隐藏 PowerShell 自己的控制台，WinForms `FolderBrowserDialog` / `OpenFileDialog` 仍正常弹出。
7. **`app/services/cli_search.py`**：`Popen` 在 Windows 下加 `creationflags=CREATE_NO_WINDOW`（非 Windows 仍 `start_new_session=True`）。
8. **`app/launcher.py`**：`_run_host()` 拉起 `--tray` 子进程加 `**no_window_kwargs()`。
9. **`scripts/bootstrap.py`**：新增 `_nowin()`；`_subproc_kwargs()` 在 Windows 下返回 `{"creationflags": CREATE_NO_WINDOW}`（覆盖 `_pip_install_stream`、`_pkg_report_simple`、`_pkg_report`、`_pip_run` 全部 `Popen`）；`_kill_proc`（`taskkill`）、`nvidia-smi`（2 处）、`py -c`（5 处）、`pip install --help`、`pip show torch` 全部加 `**_nowin()`。

**已审计**：`app/`、`scripts/` 下所有 `subprocess.run / Popen / call / check_output` 均已带 `creationflags`/`no_window_kwargs`/`_nowin`/`_subproc_kwargs`；`model_manager.py` 原本已正确（worker `CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`、`taskkill` 带 `CREATE_NO_WINDOW`）。

### 12.3 实测验证（Windows / `pythonw.exe` 无控制台宿主）

在 `runtime/pythonw.exe`（`GetConsoleWindow()==0`）下启动子进程并枚举**可见顶层窗口**对比：

| 方式 | 新增可见窗口 |
| --- | --- |
| `subprocess.Popen(["ping", "-n", "3", ...])` 不传 flags（修复前） | `["CASCADIA_HOSTING_WINDOW_CLASS", "C:\\WINDOWS\\SYSTEM32\\ping.exe", pid]` + `PseudoConsoleWindow` —— **黑窗弹出** |
| 同上 + `creationflags=CREATE_NO_WINDOW` / `**no_window_kwargs()`（修复后） | `[]` —— **无任何新窗口** |

其它验证：
- `runtime/python.exe -m py_compile`：`app/services/proc.py`、`runtime_info.py`、`hardware.py`、`folder_picker.py`、`cli_search.py`、`tray.py`、`launcher.py`、`app/api/routes/admin.py`、`scripts/bootstrap.py` 全部通过；
- `gpu_info()` 第二次调用缓存命中耗时 `0.0000s`（首调 `0.11s`），`invalidate_cache()` 后重新探测一致；
- `admin._nvidia_cuda_version()` 在当前 runtime 下正常返回（无窗口）；`/admin/api/overview` 返回 `NVIDIA GeForce RTX 4070`；
- 隔离 FastAPI TestClient 冒烟（临时 `data_dir/models_dir`、stub 联网与模型池）：`/admin/api/environment`、`/admin/api/settings/boot`、`/admin/api/models/download/status`、`/admin/api/models/import/status`、`/admin/api/feedback`、`/admin/api/overview` 全部 200；`/admin` 200 且含 `tokenGate`、`v=0.3.8`、「设置与运行环境」；静态 `settings.js` 含 `ST_TABS`/`data-st-tab`；`/admin/api/environment` 返回 `torch={installed: True, variant: 'gpu', version: '2.2.2+cu121', cuda: True}`、`can_install_gpu=True`。

### 12.4 运行环境菜单 / 页面重整理

**问题**：原「运行环境」页把 6 张大卡片（云端地址、本机运行环境+模型权重+GPU 包、应用设置、问题反馈、更多设置、管理密码）全部纵向平铺，页面极长、滚动查找困难；运行环境与模型权重、应用设置混在一起；且 `#stEnv` 与 `#stFeedback` 两处重复 `id="copyDeviceCode"`（`getElementById` 只能取到第一个）；切页/刷新时整块 `innerHTML` 重绘。

**调整**：
1. **导航与标题改名**：`index.html` 侧栏「系统维护 → 运行环境」改为 **「设置与运行环境」**；`core/ui.js` `PAGE_TITLES.settings = '设置与运行环境'`；静态资源版本号 `?v=0.3.7` → `?v=0.3.8`（避免旧 JS 缓存）。
2. **页内 4 个标签**（复用 `.doc-tabs / .doc-tab` 样式，`state.settingsTab` 默认 `'env'`，写入 `core/state.js`）：
   - **运行环境**（默认）：Python / PyTorch（含 GPU 版 · CUDA 可用性 pill）/ GPU / 缺失模块 + 按钮「修复 / 重新安装运行环境」（缺模块或跳过安装时显示「补装 / 修复运行环境（推荐）」）、「安装 GPU 版（CUDA 12.1，约 2.3GB）」或「卸载 GPU 版并回到 CPU 版」、**导入 GPU 安装包（离线）** 面板、路径/中文路径兼容/设备码，以及「去安装 / 下载模型权重」快捷按钮（切到「模型权重」标签）。
   - **模型权重**：`#mdRows`（4 个模型：已安装/未安装、在线下载安装/重新下载、选择 zip 安装）、下载/导入进度与日志、取消、zip 表单。
   - **应用设置**：`#stRestart`（重启提示 + 「立即重启服务」）、`GROUPS`（基础与目录 / 接入与安全 / 模型与资源）全部字段、保存设置。
   - **账号与反馈**：云端服务地址（「立即刷新」）、后台管理密码（「修改管理密码」）、问题反馈与上报（设备码/上报地址/待发送/节点标识、「上报问题」）、更多设置（模型配置 / 共享配置 / Key 管理中心）。
3. **修复点**：`#copyDeviceCode` 现仅在「运行环境」与「账号与反馈」各出现一次（不再同屏重复，点击处理改为从 `state.data.settings.feedback` 取设备码，不再依赖 `paint` 的闭包变量）；正文 `#stBody` 用 `tab + '|' + hash(html)` 作为签名，切换标签即使正文相同也会重绘；`pollEnvInstall()` 每次轮询重新取 `#envInstalling`（切标签重绘后仍能更新）；环境任务完成 / 失败后清 `state.sig.settings` 强制刷新；`gpuPkgBtn` 保留原「仅其它环境任务进行中才禁用」逻辑；删除不再使用的 `mdWeightsSectionHtml()`。
4. 文案精简：去掉冗长重复说明，保留关键提示；模型权重与运行环境明确分开，运行环境卡片底部提供一键跳转。

**变更文件**：`app/services/proc.py`（新建）· `app/services/runtime_info.py` · `app/services/hardware.py` · `app/api/routes/admin.py` · `app/tray.py` · `app/services/folder_picker.py` · `app/services/cli_search.py` · `app/launcher.py` · `scripts/bootstrap.py` · `app/admin_ui/pages/settings.js` · `app/admin_ui/core/state.js` · `app/admin_ui/core/ui.js` · `app/admin_ui/index.html` · `README.md` · 本文件 §12。

---

## 13. 设置页加载慢的根因与修复 · 改名「系统设置」· UI 打磨（2026-12-28）

**用户反馈**：「设置与运行环境这个菜单加载实际为什么这么长，半天刷新不出来，这个名字也有点长，里面的布局包括每一行文字，每一个按钮都要精心打磨 ui。」

### 13.1 慢加载到底是什么慢（实测拆解）

分「网络层」与「页面层」两类，叠在一起最坏能到 15~20s，而前端 `core/api.js` 默认 `timeoutMs=12000`，一旦超过就整页报「请求超时」或空白：

| 环节 | 实测耗时（修复前） | 说明 |
| --- | --- | --- |
| 前端 `settings.js load()` | 整页等**最慢**接口 | 原实现 `Promise.all([...7 个接口])` 全部返回后才 `renderIfChanged` 首帧 → 页面上什么都不显示直到最慢的接口回来 |
| `GET /admin/api/environment`（冷启动） | **2.33 ~ 2.47 s** | 同步 `subprocess.run([sys.executable, "-c", "import torch; torch.cuda.is_available()"])` 实测 **~2.1 s**，阻塞请求线程，且只有 300s 内存缓存；`_nvidia_cuda_version()` 每次调用都跑 `nvidia-smi` **~126 ms**；`gpu_info()` 又单独跑一次 `nvidia-smi` **~130 ms**；`runtime_info` / `hardware` 里的 `platform.system()` → `ver` **~83 ms**、`platform.node()` → `win32_ver()` → `_syscmd_ver` **~100 ms**（且未走 `no_window_kwargs()`，`pythonw` 下还会闪黑窗） |
| `GET /admin/api/settings/boot` | 离线最坏 **18 s**（不在 12s 超时内） | `endpoint_discovery.fetch()`：`with _lock:` 包住 3 个 URL **串行** `urlopen(timeout=6.0)`；期间还和启动线程 `_bootstrap` / `cloud_sync._endpoint_loop` **争同一把锁**，谁先拿到谁阻塞其它 |
| `GET /admin/api/feedback` | ~85 ms | 含设备码等 |
| `GET /admin/api/environment/install`、`/environment/gpu-package`、`/models/import/status`、`/models/download/status` | 9.5 ~ 10.7 ms | 本身很快，只被 `Promise.all` 拖住 |

→ 页面「半天刷新不出来」的**主因**：前端整页等最慢接口（`/environment` 冷 2.3s + `/settings/boot` 可能 6~18s）叠加 12s 超时；而 `/environment` 的 2.3s 里有 ~2.1s 是同步 import torch 探测 CUDA、~250ms 是重复 `nvidia-smi` 与平台信息子进程；`/settings/boot` 的云端地址发现既慢又会持锁阻塞其它请求。

### 13.2 后端修复：异步探测 + 异地缓存 + 永不阻塞

1. **`app/services/torch_probe.py`（新建）** —— CUDA 探测彻底异步化、可持久化：
   - `cuda_available(torch_version) -> (cuda, probing)`：**永不阻塞**。有新鲜缓存（内存 300s / 落盘 SQLite `kv` `cache:torch_cuda` 24h）直接返回 `(值, False)`；过期或无缓存时**立即返回旧值/`False` + `probing=True`**，后台线程用 `proc.no_window_kwargs()` 起子进程探测并写回内存 + `kv`；
   - `nvidia_cuda_version()`：`nvidia-smi` 正则取 `CUDA Version:`，内存 300s + 落盘 `cache:nvidia_cuda` 6h 缓存；
   - `torch_module_info()`：只做 `importlib.util.find_spec` + `importlib.metadata.version`，**不 import torch**；
   - `warm()`：`app/main.py::_bootstrap()` 末尾预热（仅 GPU 变体才起探测线程），首次打开设置页大概率已命中缓存；
   - `invalidate()`：换装 / 修复 / 导入 GPU 包完成后清内存与落盘缓存，下次重新探测；`admin.py` 三个 `_run()` 里在 `hardware.invalidate_cache()` 后调用。
2. **`app/api/routes/admin.py`**：
   - `environment()` 改用 `torch_probe.torch_module_info()` + `torch_probe.cuda_available()`，返回 `torch = {installed, variant, version, cuda, cuda_probing}`（前端对 `cuda_probing=True` 显示「正在探测 CUDA…」，后台探测完成后下一次轮询/刷新即变为确定值）；
   - 删除原 `_TORCH_CUDA_CACHE` / `_TORCH_CUDA_LOCK` 同步实现，只保留 `_torch_cuda_cached()` 兼容包装（转调 `torch_probe.cuda_available`）与 `_nvidia_cuda_version()`（转调 `torch_probe`）。
3. **`app/services/endpoint_discovery.py`（重写为 stale-while-revalidate 快照读）**：
   - 拆锁：`_lock` 只护状态读写、`_net_lock` 只护网络抓取 → 任何读路径都不会等网络；
   - 新增 `snapshot()`：**永不阻塞**，缓存新鲜直接返回；过期/无缓存则返回现有/本地缓存结果并**起后台线程刷新**（`_async_running` + `_net_lock.locked()` 防重复刷新）；
   - `HTTP_TIMEOUT_S = 3.5`（原 6.0）；3 个 URL 串行但最坏 10.5s 只发生在后台线程；全失败仍写 `_last_fetch_at` 做 5 分钟退避，避免离线时反复打网；
   - `fetch(force=True)` 仍同步（「立即刷新」按需强制刷新）；`admin.py` 的 `get_boot_settings()` 改用 `snapshot()`，`update_check` 非 force 时用 `snapshot()`。
4. **`app/services/runtime_info.py`（重写）与 `app/services/hardware.py`**：去掉标准库 `platform` 触发的隐藏子进程：
   - `_os_label()` 用 `sys.getwindowsversion()` 推算 `Windows 11`（build≥22000）/`Windows 10`；非 nt 回退 `platform.system()+release`；
   - `platform_info()` 缓存 600s；`hostname()` 用 `COMPUTERNAME` / `socket.gethostname()` + 缓存（不再走 `platform.node()`）；
   - `gpu_info()` 解析 `nvidia-smi` 后顺带写 `data["cuda"] = torch_probe.nvidia_cuda_version()`，`_can_install_gpu` 不再单独跑一次 `nvidia-smi`；
   - `hardware._cpu_model()` 在 Windows 上优先读注册表 `HKLM\HARDWARE\DESCRIPTION\System\CentralProcessor\0\ProcessorNameString` → `PROCESSOR_IDENTIFIER` → `platform.processor()`；`_static_cache` 60s → 600s。

### 13.3 前端：渐进式渲染（先出骨架，再分区落位）

`app/admin_ui/pages/settings.js` 整体重写（~800 行）：

- 进入页面**立即**绘制外壳（标签 + 上次缓存/骨架 `.st-skel`），7 个接口各自 `.then` 局部 `Object.assign(cur, patch)` 并 `commit`（`state.renderIfChanged` 做结构去重），不用等全部返回；`Promise.allSettled` 收尾清 `_loading`；
- 用 `loadBatch` 计数 + `state.page === 'settings'` 守卫，切走页面或重进时旧请求返回不会再覆盖新数据；
- 骨架清除：正文重绘后 `releaseSkeleton()` 统一清 `#mdRows/#mdDlStatus/#gpuPkgPanelWrap/#gpuPkgStatus/#envInstalling` 的 `dataset.sig`，再按需 `paintMdDlUi(true)` / `paintGpuPkgUi(false)` / 恢复轮询；
- 用户正在输入时（`activeElement` 是 input/textarea/select）不重绘正文，避免打断输入；标签切换强制重绘。

### 13.4 菜单改名与 UI 精修（每一行文字、每一个按钮）

1. **改名**：导航与页面标题「设置与运行环境」→ **「系统设置」**（`index.html` 侧栏、`core/ui.js` `PAGE_TITLES.settings`、`pages/models.js` 与 `core/ui.js` 内引用文案、`README.md` 全文）；`state.settingsTab` 默认 `'env'` 不变；静态资源 `?v=0.3.8` → **`?v=0.3.9`**（`index.html` 的 `admin.css`、`core/app.js`）强制浏览器换缓存。
2. **标签与信息架构**：页内 4 标签 **运行环境 / 模型权重 / 应用设置 / 账号与反馈**（下划线式 `.st-tabs/.st-tab.active`），每页头部不再堆长段落。
3. **运行环境标签**：
   - 顶部 `.st-hero`：状态 pill（已就绪 / 待补装 / 处理中）+ 主操作按钮（`校验并修复环境` 或 `补装缺失组件` / `补装运行环境`）；
   - 三张 `.st-tile` 平铺（Python / PyTorch / 显卡）：主值 + 副说明（CUDA 探测中显示「正在探测 CUDA…」）；不再一长串 key-value；
   - 换装按钮文案精简：`改回 CPU 版` / `安装 GPU 版（约 2.3GB）`（`toast` 与确认框同步改写）；`导入离线 GPU 包…`（展开后变 `收起`）；进度条集中在 `.st-progress`；
   - 「模型权重」快捷入口做成 `.st-link-row` 一行 + `管理模型权重 →` 按钮；本机路径用 `.st-kv`（96px 标签列）并对 `ALIAS` 文案做了中文映射（模型目录 + 子进程访问状态）。
4. **模型权重标签**：4 个模型改为 `.st-item` 行（左侧名称/目录/状态，右侧 `在线下载 / 重新下载 / 下载中…` 与 `选择 zip 安装 / 导入中…`），加载中显示 `.st-skel`×3；下载/导入共用同一个 zip 表单 `.st-panel`（`#mdZipPath/#mdZipPick/#mdZipKey/#mdZipForce/#mdZipGo/#mdZipClose`），取消按钮带 `#mdDlCancel`。
5. **应用设置标签**：字段分组为 3 张 `.st-group` 卡片（**基础与目录**「端口、模型目录等，修改后需重启」/ **接入与安全**「限流、文档与上报开关，保存即生效」/ **模型与资源**「子进程与缓存参数，默认即可」）；每个字段 `.st-field-head` = 标签 + `.st-tag`（`重启生效` warn / `即时生效`），开关旁 `.switch-text` 写明「开启 / 关闭」，密码框带「生成 / 清空」，目录带「选择目录…」，说明文字统一 `.st-field-desc`；底部 `.st-savebar` 粘性保存条（提示 + `保存设置`）。
6. **账号与反馈标签**：4 张卡片——云端服务地址（pill 自动获取/使用缓存 + `立即刷新` + kv：当前地址/配置来源/配置更新/本机版本）、管理后台密码（`修改密码`）、问题反馈（pill 已开启/已关闭 + `#fbMessage` + `提交反馈` + 诊断信息 kv：设备码 + `复制`/节点标识/上报地址/存在上报/待发送）、更多设置（ghost 按钮直达模型管理 / 算力共享 / Key 管理）。
7. **文案与样式**：`boot_config.py` 多处字段说明改写为短句（如 `MODELS_DIR`「留空使用单文件夹内 models/；支持中文路径」、`WORKER_PORT_BASE`「模型 worker 实际占用为『起点 +1 ~ +4』」、`KEY_RATE_PER_MIN`「单 Key 每分钟请求上限」、`AUTO_REPORT`「仅脱敏上报异常明细；关闭后停止一切异常明细上报」）；`admin.css` 新增 `.st-*` 样式约 90 行（卡片 / hero / tile / kv / panel / item / group / savebar / skeleton / tag 等），全部复用既有 CSS 变量（`--panel` / `--border` / `--text-2` / `--primary` / `--green` / `--orange` / `--red` 等），暗色主题自动适配。

### 13.5 实测对比（Windows / 便携 runtime，隔离 FastAPI TestClient，stub 联网与模型池）

| 接口 / 场景 | 修复前 | 修复后 |
| --- | --- | --- |
| `GET /admin/api/environment` 冷启动（首帧） | 2 330 ~ 2 470 ms（同步阻塞） | **336.6 ms**（`torch.cuda_probing=True`，不阻塞） |
| 同上，后台探测完成后 | — | **22 ~ 46 ms**（`cuda=True, cuda_probing=False`；直接调用复测 17.2 ms） |
| `GET /admin/api/settings/boot` | 正常 ~100 ms，离线最坏 18 s 并阻塞持锁 | 冷 104.3 ms / 热 100.3 ms；**模拟云端地址发现挂起 15 s 时仍 77.7 ms 返回**且后台刷新线程已启动 |
| `GET /admin/api/feedback` | ~85 ms | 85.1 ms |
| `/environment/install` / `/environment/gpu-package` / `/models/import/status` / `/models/download/status` | 9.5 ~ 10.7 ms | 9.5 ~ 10.7 ms（不变） |
| 前端首帧 | 等 7 接口全部返回（≥2.3s，可能 12s 超时） | 进入即出标签 + 骨架/缓存，各分区独立落位 |

其它验证：
- `platform_info()` → `{'os': 'Windows 11', 'python': '3.10.15', 'cpu_count': 16}`（不再起控制台版本探测子进程）；
- `./runtime/python.exe -m py_compile`：`app/services/torch_probe.py`、`endpoint_discovery.py`、`runtime_info.py`、`hardware.py`、`boot_config.py`、`app/api/routes/admin.py`、`app/main.py`、`app/admin_ui/pages/models.js` 全部通过；`node --input-type=module --check` 检查 `pages/settings.js`、`core/ui.js` 通过；
- `/admin` 页面 HTML 含 `系统设置</a>`、**不含**「设置与运行环境」、含 `v=0.3.9`；`admin.css` 含 `.st-card`；`settings.js` 含渐进渲染标记；
- 隔离冒烟脚本（7 接口 + 挂起场景 + 页面断言）`ALL OK`。

### 13.6 变更文件

- 后端：`app/services/torch_probe.py`（新建）· `app/services/endpoint_discovery.py` · `app/services/runtime_info.py` · `app/services/hardware.py` · `app/services/boot_config.py` · `app/api/routes/admin.py` · `app/main.py`
- 前端：`app/admin_ui/pages/settings.js`（重写）· `app/admin_ui/admin.css`（`.st-*`）· `app/admin_ui/index.html`（改名 + `?v=0.3.9`）· `app/admin_ui/core/ui.js`（标题与文案）· `app/admin_ui/pages/models.js`（文案）
- 文档：`README.md`（全文菜单名改「系统设置」+ 性能说明 + 后台菜单表）· 本文件 §13。

---

## 14. 「选择文件…」点了没反应：切页后设置页事件全部失效 · 原生对话框自动置前（2026-12-28）

**用户反馈**：系统设置 → 运行环境 → 展开「导入离线 GPU 安装包」→ 点「选择文件…」没有任何反应（截图里按钮高亮着，既没有弹窗也没有报错）。

### 14.1 根因一（主因）：切到别的菜单再回来，设置页 `#stRoot` 上的事件一个都没绑

`app/admin_ui/pages/settings.js` 的 `ensureShell()` 用了一个**模块级**的布尔量做「只绑一次」的判重：

```js
let rootBound = false;
function ensureShell() {
  if ($('#stRoot')) return;
  box.innerHTML = '<div id="stRoot">…</div>';
  if (rootBound) return;   // ← 问题在这
  rootBound = true;
  $('#stRoot').addEventListener('click', onRootClick);   // change / input 同理
}
```

而其它页面（`overview.js`、`models.js`、`jobs.js`、`provider.js` 等）每次 `paint()` 都会 `$('#content').innerHTML = …` **整块替换**内容，`state.js` 的 `navigate()/loadPage()` 也不会保留 DOM。于是：

1. 首次进「系统设置」：`#stRoot` 新建，`rootBound=false → true`，事件绑在**这一个** `#stRoot` DOM 节点上，一切正常；
2. 切到「概览 / 模型管理」：`#content` 被整块换掉，`#stRoot` 连同它身上的监听器一起被丢弃（模块里的 `rootBound` 仍是 `true`）；
3. 再切回「系统设置」：`#stRoot` 重建，但 `if (rootBound) return;` 直接跳过绑定 → **整页所有按钮/开关/输入框全部失效**（不光「选择文件…」，标签切换、保存设置、生成、改回 CPU 版、在线下载……全部无响应），只有纯链接跳转还能用。

其它页面没这个问题，是因为它们用 `root.dataset.bound` 标记在**节点自身**上，重建后标记自然为空 → 会重新绑定；只有设置页用了跨页面存活的模块变量。

**修复**：删除 `rootBound` 判重，改为每次 `ensureShell()` 重建 `#stRoot` 就重新绑定 `change / input / click`（注释说明原因）。

**复现与验证**（8123 隔离服务 + 无头 Chrome + 手写 CDP 客户端，脚本 `rs_cdp_test2.mjs`）：依次执行「进系统设置 → 切概览 → 切回系统设置 → 点 `#gpuPkgBtn`（导入离线 GPU 安装包）→ 查 `#gpuPkgPick` 是否出现 → 点它并监听 `Fetch` 网络请求」：

| 步骤 | 修复前 | 修复后 |
| --- | --- | --- |
| 点「导入离线 GPU 安装包…」后面板是否展开 | `panel: false`（按钮无反应） | `panel: true` |
| 面板内 `#gpuPkgPick`（选择文件…）是否存在 | 不存在（`pick missing`） | `pick: true, pickDisabled: false` |
| 点「选择文件…」是否发出请求 | 无任何请求 | `POST /admin/api/pick-file` |

另用脚本模拟 `ensureShell()` 的调用序列核对绑定次数：修复前 1 次（且是绑在已丢弃的旧节点上）→ 修复后 2 次（每次新建都绑）。

### 14.2 根因二：后台 `pythonw` 弹的原生文件对话框不抢前台，被浏览器盖住

即使事件绑定正常，现场还有第二层「看起来没反应」：网关是托盘常驻的 `pythonw.exe`（无控制台、非前台进程），`app/services/folder_picker.py` 用 PowerShell + WinForms 弹 `OpenFileDialog / FolderBrowserDialog` 时**没有 owner 窗体**，`ShowDialog()` 不会把窗口拉到最前。实测（关掉 Chrome 与其它窗口后复测）：对话框窗口确实创建了（`#32770`，标题与 `title` 一致），但 `GetForegroundWindow()` 仍是 `RetroSyn 模型服务 · 管理后台 - Google Chrome` —— 浏览器把弹窗整个盖住，用户以为按钮没反应；关掉浏览器再看任务栏才发现它一直挂在那。

**修复**（`app/services/folder_picker.py`）：

1. `_run_pick()` 由 `subprocess.run(..., timeout=)` 改为 `subprocess.Popen(...)`（`stdout/stderr=DEVNULL` + `no_window_kwargs()`，不再 `capture_output`），返回值语义不变（`{ok, path, reason, cancelled}`）；
2. 新增 `_raise_dialog_when_ready(title, proc, max_wait=15.0)`：后台守护线程 `pick-dialog-raise` 每 0.12s 用 ctypes `EnumWindows` 找窗口，条件 = `IsWindowVisible` + `GetWindowThreadProcessId == proc.pid` + `GetClassNameW == "#32770"` + 标题包含 `title`；命中后 `AttachThreadInput(cur, fg_tid)` + `AttachThreadInput(cur, dlg_tid)` → `ShowWindow(SW_SHOW)` → `SetForegroundWindow` → `BringWindowToTop` → `SetFocus` → 解除 attach；每个句柄只置前一次；所有异常静默，失败不影响正常选择；
3. `_PS` / `_PS_FILE` 两段 PowerShell 脚本里 `ShowDialog()` 改为 `ShowDialog($owner)`，`$owner` 是一个 `TopMost = $true`、`ShowInTaskbar = $false`、`Opacity = 0`、`StartPosition = 'CenterScreen'` 的不可见 `Form`，`finally` 中 `Close()/Dispose()`；
4. `pick_folder()` / `pick_file()` 把 `title` 透传给 `_run_pick(..., title=t)` 供窗口标题匹配。

**实测**（便携 `runtime/python.exe`，用后台 `pythonw` 方式调用，不复用 8123 旧进程内存）：

| 场景 | 结果 |
| --- | --- |
| `pick_file(title="端到端验证")` 端到端（`pythonw`） | 对话框窗口出现（`#32770`，标题 `端到端验证`），`GetForegroundWindow()` = `端到端验证` ✅（修复前为 Chrome 标题） |
| `_raise_dialog_when_ready("置前函数验证", p, 8)` 单测 | `foreground after helper: '置前函数验证'` ✅ |
| `pythonw` 下 `pick_file` 找不到窗口时等待 | 文档轮询（窗口轮询）首次命中窗口约 1.74s（含 PowerShell 启动）；超时/取消返回 `{'ok': False, 'path': '', 'reason': 'cancelled', 'cancelled': True}` 语义不变 |

> 注意：测试期间曾出现「点完立刻返回 `cancelled`」的假象，排查后确认是上一次测试遗留的模态对话框（`#32770`）仍占着焦点，新的 `ShowDialog` 被它挡住；结束残留进程/发 `WM_CLOSE` 后一切正常。测试脚本已全部清理。

### 14.3 验证与变更文件

- `./runtime/python.exe -m py_compile app/services/folder_picker.py` 通过；`node --input-type=module --check < app/admin_ui/pages/settings.js` 通过；
- CDP 复测（见 §14.1 表格）：切页回来后按钮恢复，`POST /admin/api/pick-file` 正常发出；
- 无头 Chrome / 测试服务 / 残留对话框进程均已清理；
- 变更文件：
  - `app/admin_ui/pages/settings.js`（删除 `rootBound` 判重，每次重建 `#stRoot` 都重新绑定事件）；
  - `app/services/folder_picker.py`（`Popen` + `_raise_dialog_when_ready` 置前 + PowerShell 脚本 TopMost owner 窗体 + `title` 透传）；
  - 本文件 §14。

### 14.4 现场更新提示

1. `git pull` 后**重启网关/托盘进程**（`folder_picker.py` 是后端模块，旧进程内存里还是旧代码；`settings.js` 是静态文件随取随新，`/admin` 的静态资源已带 `Cache-Control: no-store`，普通刷新即可）；
2. 浏览器 `Ctrl+F5` 强刷一次，再进「系统设置」→ 运行环境 → 导入离线 GPU 安装包 → 选择文件…，对话框会自动弹到最前；
3. 若某次仍看不到弹窗，先按 `Alt+Tab` 或看任务栏是否有「选择文件」对话框（说明置前被系统前台锁拒绝了，重新点一次即可）。

---

## 15. 离线 GPU 包与模型 zip 导入的预检 · PyTorch 改为 CPU/GPU 双态切换并切换前检查设备与环境（2026-12-28）

**用户反馈**：「导入离线 GPU 包或者其他有没有对包的验证」「补，模型导入也要检查，然后改回 CPU 版按钮应该做成 CPU 版本和 GPU 版的切换，切换前要先检查设备支不支持，环境完善没有。」

本轮把「离线导入」和「PyTorch 变体切换」这两个会改 `runtime/` 的破坏性操作，全部改成**先只读检查、不通过就明示原因并阻止**。

### 15.1 离线 GPU 包预检（`scripts/bootstrap.py`）

- 新增 `check_gpu_package(source, deep=True)`：返回 `{ok, source, kind, checks[], problems[], warnings[], wheels[], plan, total_mb, disk_free_gb, need_gb, sha256_manifest}`。
  - 支持 **zip** 与**目录**两种来源；`kind` 自动识别（wheel 集合 / 已安装目录树）。
  - 挤压/炸弹防护：全部 wheel 体积上限 6 GB、单个 4 GB、压缩比上限 20（仅对 >1 GB 的包生效）；路径穿越、绝对路径、软链接条目直接拒绝。
  - 解析 wheel 文件名（PEP 427，且兼容文件名被 URL 编码成 `2.2.2%2Bcu121` 的情况）：必须是 `cp310`，`torch` 必须 `2.2.2+cu121`、`torchvision` 必须 `0.17.2+cu121`，PyG 三件套（`torch-scatter/torch-sparse/torch-cluster`）必须是 `+pt22cu121` 标签。
  - 磁盘余量按 `wheel 总大小 × 2.2 + 300 MB` 估算，不足直接判失败。
  - 可选 `SHA256SUMS` / `SHA256SUMS.txt` 逐文件校验（存在才校验，不强制）；`deep=True` 时读取 zip 内每个 wheel 的 SHA256。
  - 本机无可用 NVIDIA GPU（或驱动 CUDA < 12.1）时只作 **warning**，不阻断（允许在无 GPU 机器上提前导入，之后换卡即可用）。
  - 解压后按实际文件再做一次 `deep=True` 复核，防止「预检后文件被替换 / 解压不完整」。
- CLI 新增 `--check-gpu-package <path> [--no-deep]`，可离线手工预检。
- 接口：`POST /admin/api/environment/gpu-package/check`（只读）；`POST /admin/api/environment/gpu-package` 在真正导入前先做一次服务端兜底 `deep=False` 预检，不通过直接返回错误码。

### 15.2 模型 zip 导入预检（`app/services/model_import.py`）

- 新增 `prepare(zip_path, key='', force=False, strict_md5=False)`（失败抛结构化 `ImportError_`，带 `code` 与 HTTP 状态码）与永不抛异常的 `check(...)`（返回 `{ok, code, status, problems, warnings, checks, ...plan, already_running}`）。
- 检查项：
  1. **来源**：空路径 `NO_SOURCE`、不存在 `SOURCE_NOT_FOUND`、是目录 `SOURCE_IS_DIR`、非 zip 文件 `NOT_ZIP` / 空包 `EMPTY_ZIP` / 损坏 `BAD_ZIP` / 读不了 `ZIP_UNREADABLE` / 非法路径 `BAD_ZIP_PATH`；
  2. **安全阈值**：解压后单文件 16 GB、整体 32 GB、压缩比 120（`ZIP_BOMB`）；路径穿越 / 绝对路径 / 软链接一律拒绝；
  3. **型号识别**：按归一化 key / dirname **长度降序**匹配（修复了 `forwardchimera_denovo_pistachio.zip` 先命中 `pistachio` 的老 bug），无法识别报 `UNKNOWN_MODEL`（422）；
  4. **内容结构**：`models.json` 必须是 `{子目录: [类名, 权重列表]}` 且类名在白名单里（反向 `SmilesTransformerModel / TemplateLocalizationModel / TemplateClassificationModel / RetroChimeraModel / BasicTemplateClassificationModel / RetroChimeraDeNovoModel / RetroChimeraEditModel`；正向 `SmilesTransformerForwardModel / ForwardChimeraDeNovoModel`）；每个子目录必须满足加载器要求（`AbstractSmilesTransformerModel`：唯一 `*.ckpt` + 唯一 `*.txt`；`Template*`：唯一权重 + `template_lib.json`；正向包根目录 `combined.ckpt` + `vocab.txt`）；`template_lib.json` 按 JSON Lines 校验（`smarts/rule_id/rule_hash/name/n_support`，预览上限 2 MB）；不匹配报 `WRONG_CONTENT`（422）；
  5. **磁盘余量**：解压后大小 + 512 MB 余量（`NO_SPACE`）；
  6. **可选 MD5**：`strict_md5=True` 时与 `scripts/download_model.py::MODELS` 里的官方 md5 比对，不符报 `MD5_MISMATCH`（422）；
  7. **已安装**：未勾选覆盖（`force=False`）且目标目录已存在报 `ALREADY_INSTALLED`（409）。
- 接口：`POST /admin/api/models/import/check`（只读，供前端预检；额外校验目标模型是否正在运行 → `already_running`）；`POST /admin/api/models/import` 透传 `strict_md5`，服务端在 `start()` 里同样走 `prepare()` 兜底。

### 15.3 PyTorch 切换器：单按钮 → CPU 版 / GPU 版 双态分段控件（`app/admin_ui/pages/settings.js` + `admin.css`）

- 原「改回 CPU 版 / 安装 GPU 版」单按钮改为分段控件：`PyTorch 版本  [● CPU 版] [ GPU 版 ]`，当前态高亮并带「当前」标签；点另一态触发切换流程。未安装 PyTorch 时两态均可点（由切换检查判定能否安装），已装某版本时另一态按设备能力置灰。
- 点击另一态后先调 `POST /admin/api/environment/torch/check`（`{variant, probe_net:true}`），在 `#torchCheckBox` 渲染逐项检查结果（通过 / 未通过 + 原因 + 提示）；**只要 `ok=false` 就弹窗列出全部问题并阻止切换**；`same`（已是目标版本）时只 toast「无需切换」；通过后 `confirm()` 展示 from→to、下载体积与警告，确认才调 `POST /admin/api/environment/torch`。
- 进度轮询复用既有 `GET /admin/api/environment/torch`（`pollTorchSwitch`），切换中/完成后禁用切换器并刷新环境状态。

### 15.4 切换前的只读检查（`app/api/routes/admin.py::_torch_switch_check`）

`GET /admin/api/environment/torch/check?variant=&probe_net=` 与 `POST /admin/api/environment/torch/check`（`{variant, probe_net?}`）共用；非法 `variant` 返回 400 `INVALID_VARIANT`。检查项按顺序：

| # | 检查项 | 说明 |
| --- | --- | --- |
| 1 | 当前版本 | `torch_probe.torch_module_info()`：GPU 版 / CPU 版 / 未安装 + 版本；`same=true` 时后续仍逐项检查但会提示「无需切换」 |
| 2 | 任务互斥 | 补装运行环境 / PyTorch 切换 / 离线 GPU 包 / 模型 zip 导入 / 模型在线下载 任一在跑即失败（409 `ENV_TASK_BUSY`） |
| 3 | 模型状态 | 有正在运行或加载中的模型即失败（409 `MODELS_RUNNING`，旧 torch 的 DLL 被模型进程持有） |
| 4 | 设备支持 | GPU 版必须有 NVIDIA GPU 且驱动 CUDA ≥ 12.1（读不到版本不阻断，明确低于才拒绝，400 `NO_GPU`）；CPU 版无设备要求，若当前是 GPU 版则提示「切回后推理变慢」 |
| 5 | 便携运行时 | `runtime/` 目录存在且 `runtime_python()` 可用（400 `ENV_INCOMPLETE`） |
| 6 | 环境依赖 | 网关进程与便携 runtime 双侧 `find_spec` 检查 16 个模块（`fastapi/uvicorn/pydantic/multipart/httpx/psutil/numpy/rdkit/rdchiral/syntheseus/torch_scatter/torch_sparse/torch_cluster/lightning/torch_geometric`），缺失即失败（400 `ENV_INCOMPLETE`）；子进程 30 秒超时，不 `import torch`，避免卡住 |
| 7 | 磁盘余量 | 目标盘（便携 runtime 所在卷）可用空间：GPU 版需 5.5 GB、CPU 版需 2.5 GB，不足失败（400 `NO_SPACE`） |
| 8 | 下载源 | 仅提示不阻断：并发探测镜像与官方 `TORCH_INDEX`、`PYG_WHEEL`（各 6 秒超时，结果缓存 60 秒），不可达只记 warning，并提示可改用离线 GPU 包 |

- 附加提示（warnings）：已是目标版本；未安装 PyTorch 时会先安装；GPU 版已装但 `torch.cuda.is_available()` 为 False 时提示检查驱动；`data/bootstrap/wheels` 已缓存 cu121 wheel 时提示可用离线包。
- `POST /admin/api/environment/torch` 先查 `_env_task_busy()`，再复用同一份检查（`probe_net=False`）；不通过时**按未通过的检查项名称**映射错误码（`磁盘余量→NO_SPACE`、`模型状态→MODELS_RUNNING`、`任务互斥→ENV_TASK_BUSY`、`设备支持→NO_GPU`、`环境依赖/便携运行时→ENV_INCOMPLETE`、其余 `TORCH_CHECK_FAILED`），响应 `detail` 带 `{problems, checks}`；`same` 直接返回 `{ok:true, started:false, already:true, message}` 不再起子进程。
- 切换线程结束（无论成败）都清 `_TORCH_NET_CACHE` 并失效 `hardware` / `torch_probe` 缓存。

### 15.5 附带修复：新版 nvidia-smi 的 `CUDA UMD Version:` 解析

NVIDIA-SMI 616.92 输出 `CUDA UMD Version: 13.4`（不再有 `CUDA Version:`），旧正则读不到驱动 CUDA 版本，导致设备检查显示「驱动 CUDA 未知」。`app/services/torch_probe.py::nvidia_cuda_version` 与 `scripts/bootstrap.py::detect_gpu` 均增加回退正则：

```python
r"CUDA(?:\s+(?:UMD|Driver))?\s+Version\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)"
```

实测本机（RTX 4070）返回 `'13.4'`。

### 15.6 前端：模型导入预检（两处入口）

- `pages/settings.js`（系统设置 → 模型权重）与 `pages/models.js`（模型管理 → 选择 zip 导入）均新增：路径输入旁的「开始导入」提交前自动预检；选中 zip 后**自动发起一次预检**；面板内展示逐项 `通过/未通过`、问题（红）与提示（灰）；不通过时 toast 第一条问题并阻止启动导入。
- 新增「严格校验官方 MD5」开关（默认关；自建 / 重打包不要勾）；路径、型号、覆盖、严格 MD5 任一变化都会清空旧预检结果（`resetImportCheckUi` / `impCheckSig`），避免拿旧结果提交。

### 15.7 验证记录（Windows / 便携 runtime / 隔离 FastAPI TestClient）

| 项 | 结果 |
| --- | --- |
| `./runtime/python.exe -m py_compile app/api/routes/admin.py app/services/model_import.py app/services/torch_probe.py scripts/bootstrap.py` | 通过 |
| `node --input-type=module --check < app/admin_ui/pages/settings.js` / `models.js` | 通过 |
| GPU 包预检单测（正常包 / 缺 torch / 错版本 / cp39 / 非 wheel / 路径穿越 / 炸弹 / 磁盘不足 / SHA256SUMS 匹配与不匹配 / 目录来源 / 无 GPU warning） | 13 组全 PASS |
| 模型 zip 导入单测（21+ 组：来源类 8 种、型号识别（含 `forwardchimera_denovo_pistachio.zip`）、`models.json` 白名单、缺权重 / 缺词表 / 缺 `template_lib.json`、`template_lib.json` 非法行、路径穿越、炸弹、磁盘不足、MD5 严格模式、已安装覆盖、真实 `F:/retrochimera/models/retrochimera_uspto50k.zip`） | 全 PASS（真实包：5 文件、解压约 407.2 MB、压缩比 1.5x、磁盘余量 34.2 GB / 需 0.9 GB） |
| `POST /admin/api/models/import/check` 路由（通过 / `UNKNOWN_MODEL` / 空路径 400 / 真实包 / `strict_md5` 不符 `MD5_MISMATCH` / 模型运行中阻止） | 全 PASS |
| `POST /admin/api/environment/torch/check`（`probe_net=false` 0.64 s；`probe_net=true` 7.23 s，3 个下载源全部可达） | 通过，返回 8 项全绿 + 预期 warning |
| 切换阻止分支（无 GPU→400 `NO_GPU`、模型运行中→409 `MODELS_RUNNING`、任务互斥→409 `ENV_TASK_BUSY`、磁盘不足→400 `NO_SPACE`、缺依赖→400 `ENV_INCOMPLETE`、已是当前版→`already:true` 不起线程） | 21 组断言全 PASS（期间发现并修复：磁盘不足提示含 GPU/CUDA 字样时错误码被误判为 `NO_GPU`，已改为按未通过检查项名称映射） |

### 15.8 变更文件

- `scripts/bootstrap.py`（GPU 包预检 + `detect_gpu` CUDA 版本回退正则 + CLI `--check-gpu-package`）
- `app/services/model_import.py`（`prepare/check` 全套校验、`detect_key` 长度排序、`strict_md5`）
- `app/services/torch_probe.py`（`nvidia_cuda_version` 兼容 `CUDA UMD Version:`）
- `app/api/routes/admin.py`（GPU 包/模型导入预检接口、`_torch_switch_check`、`GET+POST /environment/torch/check`、重写 `POST /environment/torch`）
- `app/admin_ui/admin.css`（PyTorch 分段切换器、检查结果列表样式）
- `app/admin_ui/pages/settings.js`（模型 zip 预检 + PyTorch 双态切换器 + 独立检查结果区重绘）
- `app/admin_ui/pages/models.js`（模型导入预检 + `strict_md5`）
- `app/admin_ui/index.html`（静态资源版本 `?v=0.4.0`）
- 本文件 §15。

### 15.9 现场更新提示

1. `git pull` 后**重启网关/托盘进程**（`bootstrap.py`、`model_import.py`、`admin.py`、`torch_probe.py` 都是后端模块，旧进程内存里还是旧代码）；
2. 浏览器 `Ctrl+F5` 强刷一次（静态资源版本已升到 `0.4.0`）；
3. 进「系统设置 → 运行环境」，点 PyTorch 版本切换器的另一态，会先显示设备/环境逐项检查结果，通过后再确认切换；模型 zip 导入（两处入口）选完文件会自动预检。

---

## 16. figshare 403（按来源 IP 的地域限制）与下载自动选代理（2026-12-28）

### 16.1 现象与根因（实测证据）

用户反馈「开了美国梯子才可以正常下载，不然就报错：下载源返回 HTTP 403（figshare 的 WAF 拦截了脚本直连）」，关梯子后要求修复并实测。逐项排查结论：

| 检查项 | 结果 |
| --- | --- |
| 直连 `ndownloader.figshare.com / api.figshare.com / figshare.com` 全部分解 IP | 一律 `HTTP 403`，响应头 `Server: awselb/2.0`、`Content-Length: 118`，body 为 `<html><head><title>403 Forbidden</title></head>…` |
| 换 UA（Chrome）、换 Range（`bytes=0-0`）、改 HEAD/GET、带 Referer | 仍 403 → **与 UA / Range 无关，不是 WAF 挑战**（原提示文案归因错误） |
| `curl --noproxy '*'`（Windows Schannel） | 同样 403；偶发 TLS handshake / read timeout |
| 本机 `verge-mihomo.exe`（Clash Verge / mihomo 内核） | **仍在监听 `127.0.0.1:7897`**；Windows 注册表 `ProxyEnable=0`（系统代理开关已关）、`ProxyServer=127.0.0.1:7897` |
| 走 `http://127.0.0.1:7897` 探测 | `Range: bytes=0-0` → `206`，`Content-Range: bytes 0-0/284852815` |
| 走会话内环境变量 `HTTP(S)_PROXY=http://127.0.0.1:64830`（沙箱代理） | 对 figshare 也是 403（但对 `api.github.com` 正常） |
| `figshare` 真实存储 | 302 跳转 Cloudflare R2 预签名 URL（`X-Amz-Expires=10`，10 秒过期；无签名直连 R2 → `400 InvalidArgument`） |
| 速度实测（经 7897） | 0.06 ~ 0.38 MB/s；4 路并行反而更慢；272 MB 单连接约 15~25 分钟 |
| 国内可达性（直连、无代理） | `hf-mirror.com` 200、`modelscope.cn` 200，但均无官方 zip 镜像（社区 safetensors 包与加载器不兼容）；GitHub Releases 无 assets |

**结论**：figshare 对部分来源 IP 直接 403（AWS ELB 边缘直接拒绝）；用户「开梯子」= 打开 Windows 系统代理，`urllib` 走 7897 就能下；「关梯子」= `ProxyEnable=0`，而 `scripts/download_model.py` 三处 `urllib.request.urlopen`（`_open_range` / `probe_total` / `_download_single`）**只读 `HTTP(S)_PROXY` 环境变量**，不会读 Windows 注册表代理设置、也不会自动发现本机正在跑的代理，于是必走直连 → 403。

### 16.2 修复：下载脚本统一网络出口（`scripts/download_model.py`）

新增「出口解析」层，所有探测与下载请求都改走选定出口的 opener：

- **出口候选顺序**（去重保序）：
  1. 显式 `--proxy <url>` / 环境变量 `RETROSIN_MODEL_PROXY`（多个用 `;` 分隔；`direct`/`none`/`off`/`-` 表示强制直连）——优先级最高；
  2. `HTTP_PROXY / HTTPS_PROXY` 环境变量（沿用旧行为）；
  3. Windows 注册表 `HKCU\...\Internet Settings\ProxyServer`（**`ProxyEnable=0` 时也作为候选**，解决「关系统代理但代理软件还在跑」的典型场景）；
  4. 本机常见代理端口（`7897, 7890, 7891, 10809, 1080, 2080, 8118`，端口在监听才探测；http 优先、socks5h 兜底）；
  5. 直连。
- **每个候选都实测**：用一次 `Range: bytes=0-0` 请求探测 figshare，拿到 `206/200` 才算可用；找到第一个可用即返回（`first_only=True`），失败结果不缓存错误结论。
- **`--no-proxy`** 等价于 `--proxy direct`；`RETROSIN_MODEL_PROXY=direct` 同理。
- **选源失败自动换出口**：当前出口三个官方源都失败时，重新探测一次本机可用出口并改用它重试（直连 403 → 自动改走 `http://127.0.0.1:7897`）。
- **`install_model(..., proxy="")`** 新参数透传给 `download()` / `_download_range` / `_download_single`（CLI 与后台共用）；`download()` 内下载线程也按选定出口执行；本地/内网/loopback 目标不走代理（与 `NO_PROXY` 语义一致，本地镜像不受影响）。
- **日志**：`[代理] 使用出口：http://127.0.0.1:7897`，`[下载] …`，`[来源] …`；`_pick_source` 的失败行只打印首行摘要，完整指引放在最终错误里。
- **下载总时限**：原来没有总时限（只有单次读超时），现在按「剩余量 ÷ 当前速度 × 1.6」动态计算（下限 12 分钟，上限 24 小时），慢速代理/网络卡死时会给出可读超时报错并保留分片，避免无限挂起。

### 16.3 失败提示改写（403 / 202 分开，给出可操作步骤）

- **403** 文案改为：「下载源返回 HTTP 403（figshare 按来源 IP 限制访问，不是压缩包问题；直连被拒、开代理通常可下）。已尝试全部官方地址。」
  后接：当前出口说明、实测到的本机可用代理（如 `http://127.0.0.1:7897`）及 `--proxy` / `RETROSIN_MODEL_PROXY` 用法、浏览器下载 + `--from-zip`、自建镜像 `RETROSIN_MODEL_MIRROR` / `--url` 四条路径。
- **202** 文案保留「风控/人机校验」表述，并同样附上出口建议。
- 无任何可用代理时明说「未探测到本机可用代理：请先启动代理软件（如 Clash / mihomo），或用 --proxy http://127.0.0.1:7897 指定」。
- `--urls` 末尾新增「网络出口（探测可用后按优先顺序使用）」一节。

### 16.4 管理后台（`app/services/model_download.py` + 两处前端）

- `_log_fn` 识别 `[代理]` 行写入 `detail`；从 `[代理] 使用出口：xxx` 解析出当前出口，下载进度里追加 `· 经 http://127.0.0.1:7897`。
- 取消竞态：`install_model` 返回后若 `_CANCEL.is_set()` 则按取消处理，不把结果误标成功。
- 失败 `error` 截断上限 500 → 900 字符（容纳多行提示）；`models.js` / `settings.js` 的失败 banner 改为 `white-space:pre-wrap;word-break:break-word`，多行提示可读。

### 16.5 验证记录（Windows / 便携 runtime；**清空 `HTTP(S)_PROXY/NO_PROXY` 模拟用户关梯子**，保留 mihomo 7897）

| 项 | 结果 |
| --- | --- |
| `./runtime/python.exe -m py_compile scripts/download_model.py app/services/model_download.py` | 通过 |
| `node --input-type=module --check` `settings.js` / `models.js` | 通过 |
| 关梯子：`resolve_proxies(first_only=True)` | `['http://127.0.0.1:7897']`（约 5.7 s；`ProxyEnable=0` 的注册表值也参与候选） |
| 关梯子：`probe_total(ndownloader…/59511926)` | `284852815, True`（206，约 3.1 s） |
| 关梯子：`_pick_source` 三个官方源 | 选中 `https://ndownloader.figshare.com/files/59511926`（3 源均通过） |
| 关梯子：`_download_range` 实际下载 128 KB | 131072 字节，开头 `PK\x03\x04`（真实 zip 字节；经 7897 约 20 KB/s 波动） |
| `--no-proxy` / `RETROSIN_MODEL_PROXY=direct` | 出口 `direct`；403 文案含「已探测到本机可用代理：http://127.0.0.1:7897」与 `--proxy` / `--from-zip` / `RETROSIN_MODEL_MIRROR` |
| 彻底无代理（屏蔽端口与注册表） | 出口 `direct`；403 文案含「未探测到本机可用代理…」 |
| 错误显式代理 `http://127.0.0.1:1` | 自动跳过并回退到 `http://127.0.0.1:7897` |
| `RETROSIN_MODEL_PROXY=http://127.0.0.1:7897` / `--proxy http://127.0.0.1:7897` | 直接选中该代理，不额外探测 |
| `install_model`（download 打桩）关梯子 | 日志 `[代理] 使用出口：http://127.0.0.1:7897` → `[来源] https://ndownloader.figshare.com/files/59511926` |
| 隔离 FastAPI TestClient `POST /admin/api/models/download`（关梯子、download 打桩） | 200 → 日志 `[代理]`/`[来源]`；`detail` 含 `经 http://127.0.0.1:7897`；取消后 `result=cancelled` |
| 实跑 CLI `--model uspto50k --no-proxy --models-dir <空目录>` | 退出码 1，403 多行提示（首行 + 代理建议 + 三条替代路径） |
| 下载总时限预算 `_overall_timeout` | 0 MB/s → 8.0 h；0.3 MB/s → 24.1 min；0.02 MB/s → 6.0 h |
| `--urls` 输出 | 4 个模型 × 3 源 + 网络出口两行 |

说明：实测经 7897 的速度为 0.06~0.38 MB/s，272 MB 约 15~25 分钟；若用户彻底退出 mihomo（本机无任何可用代理），只能走「自建镜像」或「浏览器/网盘下 zip + 选择 zip 安装」。

### 16.6 变更文件

- `scripts/download_model.py`（出口解析/探测/回退、`--proxy` / `--no-proxy` / `RETROSIN_MODEL_PROXY`、`install_model(proxy=)`、403/202 提示改写、`--urls` 出口段、下载总时限）
- `app/services/model_download.py`（`[代理]` 日志与出口进 detail、取消竞态、`error` 900 字符）
- `app/admin_ui/pages/models.js`、`app/admin_ui/pages/settings.js`（失败 banner 支持多行）
- `README.md`（5.2 / 5.3 / Q5 / 英文版代理说明）
- 本文件 §16。

### 16.7 现场更新提示

1. `git pull` 后**重启网关/托盘进程**（`model_download.py` 是网关进程内模块；`scripts/download_model.py` 是脚本，调用时即生效）；
2. 浏览器 `Ctrl+F5` 强刷一次，让两处失败 banner 的多行样式生效；
3. 关掉 Windows 系统代理（梯子）但 mihomo / Clash 仍在运行时，直接点「在线下载」即可：会打印 `[代理] 使用出口：http://127.0.0.1:7897`，进度里显示 `经 http://127.0.0.1:7897`；已下载分片 `data/bootstrap/models_dl/retrochimera_uspto50k.zip.parts/` 自动续传；
4. 如需指定其它代理：命令行 `--proxy http://127.0.0.1:7890` 或环境变量 `RETROSIN_MODEL_PROXY`（对网关进程设置后重启）；彻底不用代理：`--no-proxy`；
5. 如果完全退出代理软件，只能：浏览器打开 `https://ndownloader.figshare.com/files/59511926` 下 zip 后「选择 zip 安装」/ `--from-zip`，或自建镜像 `RETROSIN_MODEL_MIRROR`。

---

## 17. ModelScope 国内备选源：官方 figshare 不可用时自动切换（2026-12-29）

### 17.1 背景

上一节已把 figshare 403 改成「自动探测本机代理」。但用户机器直连 figshare 一律 403（按 IP 地区限制），没有代理就完全下不了。
调研后确认：官方渠道没有免代理直连的下载方式；作者 qirly2025 在 ModelScope 上传了 `uspto50k` 的官方 zip 复本（MIT，与官方 MD5 一致）。

### 17.2 实测（ModelScope 文件直链，清空全部代理环境变量后直连）

| 项 | 结果 |
| --- | --- |
| 模型页 / 文件列表 | `GET /api/v1/models/qirly2025/uspto50k` 200；`repo/files?Revision=master` 列出 `retrochimera_uspto50k.zip`（284,852,815 B, LFS） |
| 文件直链 | `https://www.modelscope.cn/models/qirly2025/uspto50k/resolve/master/retrochimera_uspto50k.zip` → 302 到 `cdn-lfs-cn-1.modelscope.cn`，`Range: bytes=0-1023` 返回 **206**（支持分片续传） |
| 单线程整包下载 | 284,852,815 B / 24.7 s ≈ **11.0 MB/s**；`MD5 = f85766b7b2b8693213b429bfb7b20dd6`（与官方一致）；zip 完整（`testzip()` 无坏块，7 个条目：models.json + 两个子模型 combined.ckpt/vocab.txt/template_lib.json） |
| 现有脚本 `--url` 多线程（6 线程） | 271.7 MB / 约 25 s（约 10.6 MB/s），MD5 通过，解压安装成功 |
| 后台 TestClient（直连 403，无代理） | 3 个 figshare 源全 403 → 自动 `[下载源] 官方源均不可用，改用国内备选（ModelScope）` → 45 s 完成（含探测 4s、下载 34s、校验解压 5s），`result=ok`；进度 detail 显示 `[来源]` 为 ModelScope URL |
| ModelScope 其他模型 | 该账号仅此 1 个仓库；搜索 `pistachio / uspto_full / forwardchimera` 未找到对应复本（搜模型需登录，数据集搜索无命中）；后经用户提供，`qirly2025/pistachio` 仓库已于 §17.6 补充配置 |

### 17.3 实现（`scripts/download_model.py`）

- `MODELS["uspto50k"]` 新增 `"modelscope": "https://www.modelscope.cn/models/qirly2025/uspto50k/resolve/master/retrochimera_uspto50k.zip"`
  （`pistachio` 同字段见 §17.6；其它模型留空即无备选，上传后填同一字段即可启用）。
- 新增 `fallback_urls(meta, override)`：返回 `meta["modelscope"]`（`;` 分隔可多个）；`--url` 显式指定源时不加备选。
- `candidate_urls()` 保持只返回官方 3 源 + 自建镜像（`RETROSIN_MODEL_MIRROR`），**探测顺序仍以官方为主**。
- `_pick_source(urls, fallback=...)`：先按序探测官方源；全部失败后才探测 `fallback`。命中备选时打印
  `[下载源] 官方源均不可用，改用国内备选（ModelScope）：<url>`，返回真实 URL（无任何标记）。
- 出口处理：官方源失败后 `install_model` 原逻辑会尝试换代理重试（此时 `_pick_source` 已包含备选，换出口重试仍官方优先）；
  走到备选时若当前是自动探测的代理且走代理不通，会自动改直连（`[下载源] 国内备选改为直连`）并把线程出口切到 `direct`，
  下载前 `chosen = current_proxy()` 同步日志与进度里的出口；显式 `--proxy` 时不自作主张改直连。`--no-proxy` 直接直连。
- 双失败报错保留官方 403 的可操作建议（`--proxy` / `--from-zip` / `RETROSIN_MODEL_MIRROR`），再追加 `国内备选（ModelScope）同样不可用：<原因>`。
- `--urls` 在每个模型下额外打印 `  <model url>  （国内备选，仅在官方源全部不可用时使用）`。
- 文档/文案：`README.md` 5.2（备注 + 表后说明）、5.3（自动选源条目）、英文版 mirror 段后；`scripts/build-portable.py` 打包说明；
  `app/admin_ui/pages/models.js` 下载面板说明改为「优先 figshare 官方源…不可用时自动改走国内备选（ModelScope，已为 uspto50k、pistachio 配置）」。

### 17.4 验证记录

| 场景 | 结果 |
| --- | --- |
| 离线单测（打桩 `probe_total`，6 项） | ① 官方可用→只用官方、不碰备选；② 官方全失败→选备选且 URL 无标记；③ 官方+备选均失败→保留 403 说明 + 备选原因；④ 无备选模型行为不变；⑤ `--url` 覆盖时不加备选；⑥ 自动出口为代理时备选可改直连并切换出口 —— ALL PASS |
| CLI `--model uspto50k --no-proxy`（清空代理，独立 `--models-dir`，删掉旧 zip 与 parts） | 3 条 figshare 403 → 自动切 ModelScope → MD5 通过 → 解压安装 rc=0 |
| 有环境代理（`RETROSIN_MODEL_PROXY` 未设，自动探测到 `http://127.0.0.1:7897`） | `resolve_proxies` → 7897；`_pick_source` 选 `ndownloader.figshare.com`（**官方优先未被备选抢走**） |
| 后台 `POST /admin/api/models/download`（TestClient，直连、隔离模型目录） | `result=ok`，日志含 `[来源] https://www.modelscope.cn/...`，解压后 `models.json + smiles_transformer + template_localization` 齐全 |
| `py_compile` / `node --input-type=module --check` | 通过 |

### 17.5 现场更新提示

1. `git pull` 后重启网关/托盘进程（后台使用 `scripts/download_model.py` 的 `install_model`）；
2. 关掉梯子、直连也可点「在线下载」：`uspto50k` 3 个 figshare 源 403 后自动改走 ModelScope（约 10 MB/s，30~50 秒完成），下载日志会看到
   `[下载源] 官方源均不可用，改用国内备选（ModelScope）：...`；
3. 当时其余模型（uspto_full / forward_pistachio）上传到 ModelScope 后，在 `scripts/download_model.py` 对应 `MODELS[key]` 增加
   `"modelscope": "https://www.modelscope.cn/models/<你的用户名>/<仓库>/resolve/master/<文件名>.zip"` 即可同样生效（MD5 保持不变）；现两者均已接入，见 §17.8 / §17.9。

### 17.6 追加：pistachio 也接入 ModelScope 国内备选（2026-12-29）

用户上传并提供了 `https://modelscope.cn/models/qirly2025/pistachio/files`，按同一套逻辑接入：

- `scripts/download_model.py` 的 `MODELS["pistachio"]` 新增
  `"modelscope": "https://www.modelscope.cn/models/qirly2025/pistachio/resolve/master/retrochimera_pistachio.zip"`。
- 实测（清空代理环境变量直连）：
  - `GET /api/v1/models/qirly2025/pistachio/repo/files?Revision=master` → 200，列出 `retrochimera_pistachio.zip`
    （LFS，`Size = 4,213,968,927`，与 `MODELS["pistachio"]["zip_bytes"]` 一致，`Sha256 = b0d30506d780693b293991cf2e5c5ac0be773748ccddbcd46684de5696d8a60f`）；
  - `GET /models/qirly2025/pistachio/resolve/master/retrochimera_pistachio.zip`（`Range: bytes=0-1023`）→ 302 到 `cdn-lfs-cn-1.modelscope.cn`，
    返回 **206**、`Content-Range: bytes 0-1023/4213968927`、`Content-Type: application/zip`、头 `PK\x03\x04`（0.3~0.7 s），支持分片续传；
  - 仓库 metadata 的 `License` 字段显示 `"Apache License 2.0"`（模型卡自带标注，与源码 MIT 表述不一致，仅记录不据此改动）。
- 因文件 4.21 GB，本次未做整包 MD5 实测（按 `zip_bytes` 与官方一致、由同一官方 zip 上传推断 MD5 仍为 `50406d29b96b165a68fef73fa31448e3`，安装时仍会强制校验）；
  直连速度实测：清空代理后单线程拉前 64 MB（`Range: bytes=0-67108863`）7.3 s ≈ **8.8 MB/s**，6 线程分片约 1~2 分钟量级（整包约 6~7 分钟 @ 10 MB/s 保守估算）。
- 自动选源逻辑不变：官方 figshare 优先；三个官方源全失败才改走 ModelScope，MD5 仍校验；`--url` 覆盖时不加备选。
- 文案同步：`README.md`（中文 5.2 备注、5.3 条目、英文段）、`scripts/build-portable.py` 打包说明、
  `app/admin_ui/pages/models.js` 下载面板说明，`MODELS` 表内 pistachio 的备选 URL 注释。

### 17.7 现场更新提示（pistachio）

1. `git pull` 后重启网关/托盘进程；
2. 直连无代理点 pistachio 的「在线下载安装」：3 个 figshare 源 403 后自动切 ModelScope
   （`[下载源] 官方源均不可用，改用国内备选（ModelScope）：https://www.modelscope.cn/models/qirly2025/pistachio/...`），
   6 线程分片下载 + MD5 校验 + 解压约 4.4 GB；
3. 中途取消不会丢进度：分片保留在 `data/bootstrap/models_dl/retrochimera_pistachio.zip.parts/`，再次点击自动续传。

### 17.8 追加：forward_pistachio 也接入 ModelScope 国内备选（2026-12-29）

用户上传并提供了 `https://modelscope.cn/models/qirly2025/denovo_pistachio/files`（模型 key 为 `forward_pistachio`，压缩包名 `forwardchimera_denovo_pistachio.zip`），按同一套逻辑接入：

- `scripts/download_model.py` 的 `MODELS["forward_pistachio"]` 新增
  `"modelscope": "https://www.modelscope.cn/models/qirly2025/denovo_pistachio/resolve/master/forwardchimera_denovo_pistachio.zip"`。
- 实测（清空代理环境变量直连）：
  - `GET /api/v1/models/qirly2025/denovo_pistachio/repo/files?Revision=master` → 200，列出 `forwardchimera_denovo_pistachio.zip`
    （LFS，`Size = 835,317,085`，与 `MODELS["forward_pistachio"]["zip_bytes"]` 一致，`Sha256 = f47e552396cba81a7d3d9c9c4606a62aa9ee332df83c41fc6788b67d2321a802`）；
  - `GET /models/qirly2025/denovo_pistachio/resolve/master/forwardchimera_denovo_pistachio.zip`（`Range: bytes=0-1023`）→ 302 到 `cdn-lfs-cn-1.modelscope.cn`，
    返回 **206**、`Content-Range: bytes 0-1023/835317085`、`Content-Type: application/zip`、头 `PK\x03\x04`（0.8 s）；
  - 直连速度：单线程拉前 64 MB（`Range: bytes=0-67108863`）6.1 s ≈ **10.5 MB/s**；
  - 仓库 metadata 的 `License` 字段同样显示 `"Apache License 2.0"`。
- 因文件 835 MB，本次同样未做整包 MD5 实测（按大小一致推断由同一官方 zip 上传，安装时仍强制校验官方 MD5 `0eba4b70c9594fde311cd80e80d7b0af`）。
- 文案同步：`README.md`（中文 5.2 备注、5.3 条目、英文段）、`scripts/build-portable.py` 打包说明、
  `app/admin_ui/pages/models.js` 下载面板说明（已为 uspto50k、pistachio、forward_pistachio 配置）、§17.5 第 3 条「其余模型」改为仅剩 `uspto_full`。

### 17.9 追加：uspto_full 也接入 ModelScope 国内备选（2026-12-29）

用户上传并提供了 `https://modelscope.cn/models/qirly2025/uspto_full/files`，按同一套逻辑接入，至此四个模型全部有国内备选：

- `scripts/download_model.py` 的 `MODELS["uspto_full"]` 新增
  `"modelscope": "https://www.modelscope.cn/models/qirly2025/uspto_full/resolve/master/retrochimera_uspto_full.zip"`。
- 实测（清空代理环境变量直连）：
  - `GET /api/v1/models/qirly2025/uspto_full/repo/files?Revision=master` → 200，列出 `retrochimera_uspto_full.zip`
    （LFS，`Size = 4,607,889,148`，与 `MODELS["uspto_full"]["zip_bytes"]` 一致，`Sha256 = 7a588d6554177e19b65a51e0bee593c64b9058f6709e75dca305cdd32496375c`）；
  - `GET /models/qirly2025/uspto_full/resolve/master/retrochimera_uspto_full.zip`（`Range: bytes=0-1023`）→ 返回 **206**、`Content-Range: bytes 0-1023/4607889148`、`Content-Type: application/zip`、头 `PK\x03\x04`（1.0 s）；
  - 直连速度：单线程拉前 64 MB（`Range: bytes=0-67108863`）6.1 s ≈ **10.5 MB/s**；
  - 仓库 metadata 的 `License` 字段同样显示 `"Apache License 2.0"`。
- 因文件 4.61 GB，本次同样未做整包 MD5 实测（按大小一致推断由同一官方 zip 上传，安装时仍强制校验官方 MD5 `47d9f2e3be297d32ce50eb3b7e61c868`）。
- 文案同步：`README.md`（中文 5.2 备注、5.3 条目、英文段，均改为四个模型齐备）、`scripts/build-portable.py` 打包说明、
  `app/admin_ui/pages/models.js` 下载面板说明（四个模型均已配置）、§17.5 第 3 条改为历史说明并指向 §17.8 / §17.9。

---

## 18. 代理策略收紧：只有用户手动开启代理时才使用（2026-12-29）

### 18.1 问题

用户反馈：系统代理/梯子并没有开，但点「在线下载安装」时仍出现
`[代理] 使用出口：http://127.0.0.1:7897` 并从 figshare 下载（截图显示 `经 http://127.0.0.1:7897`、`[来源] https://ndownloader.figshare.com/files/59511926`）。
**根因**：§16 的出口解析为实现「关系统代理也能下载」，主动探测了本机常见代理端口（`AUTO_PROXY_PORTS = 7897, 7890, …`），
并把 `ProxyEnable=0` 时注册表里残留的 `ProxyServer=127.0.0.1:7897` 也当作候选——只要代理软件（mihomo / Clash Verge 内核）在后台监听，就会被自动拿来用。
用户明确要求：**只有自己手动开了代理才能用，不能自己偷偷探测并使用代理**。

### 18.2 修改（`scripts/download_model.py`）

- **删除端口探测**：移除 `AUTO_PROXY_PORTS`、`_local_proxy_candidates()`、`_tcp_to_http_proxy()`；`resolve_proxies()` 不再扫描任何本机端口。
- **注册表仅认「已开启」的系统代理**：`_registry_proxy_values(include_disabled=False)`，只有 `ProxyEnable=1` 才返回 `ProxyServer`；
  `ProxyEnable=0` 时即使注册表留着 `127.0.0.1:7897` 也一律返回 `[]`。`resolve_proxies()` 调用 `_registry_proxy_values(include_disabled=False)`。
- **出口优先级**（仅「用户手动开启/指定」的代理）：`--proxy` / `RETROSIN_MODEL_PROXY` → `HTTP(S)_PROXY` 环境变量 → Windows 系统代理开启（`ProxyEnable=1`）时的 `ProxyServer` → **直连**。
- 没有可用代理时直连 figshare：403 后按原逻辑自动回退 ModelScope 国内直连备选（不需要代理）。
- 403 失败提示 `_proxy_advice_text()` 改为可操作指引：「本脚本不会自动探测本机代理软件，需手动开启代理：1) 打开代理软件的『系统代理』，或 2) 指定代理 `--proxy http://127.0.0.1:7897` / `RETROSIN_MODEL_PROXY=…`」。
- 文档串/帮助/`--urls` 末尾说明同步（「不会自动探测本机代理软件」）；`README.md` 5.2 / 5.3 / 安装页 bullet / Q5 / 英文段同步。

### 18.3 验证（Windows 便携 runtime，清空 `HTTP(S)_PROXY` 环境变量模拟用户当前状态）

| 项 | 结果 |
| --- | --- |
| 本机环境 | `ProxyEnable=0`、`ProxyServer=127.0.0.1:7897`（残留）、`_registry_proxy_values(False)` → `[]`、`_local_proxy_candidates` / `AUTO_PROXY_PORTS` 已不存在 |
| `resolve_proxies(first_only=True)`（无 env、系统代理关） | `['direct']`，探测调用只有 `direct`，**没有**任何 `proxy` 调用 |
| 模拟系统代理开启（`ProxyEnable=1` 场景） | `resolve_proxies` → `['http://127.0.0.1:7897']` |
| `RETROSIN_MODEL_PROXY=http://127.0.0.1:7890` | 选中 `http://127.0.0.1:7890` |
| `--proxy direct` / `--no-proxy` | `['direct']` |
| 无代理环境 `--urls` 末尾 | 「网络出口（…不会自动探测本机代理软件）：直连」 |
| `py_compile` / AST | 通过 |
| 原 §17 备选逻辑（官方优先、403 后回退 ModelScope） | 不变（离线单测全部通过） |

### 18.4 现场效果

- 代理软件在后台运行但**系统代理关闭**时点「在线下载安装」：日志 `[代理] 使用出口：直连` → figshare 403 → 自动切 ModelScope 下载（约 10 MB/s，不需代理）。
- **手动打开系统代理**（或设 `RETROSIN_MODEL_PROXY` / `--proxy`）后：才会出现 `[代理] 使用出口：http://127.0.0.1:7897`，走官方 figshare。

---

## 19. 模型 zip 导入交互改造：直接弹文件框、强制 MD5、覆盖二次确认、只显示安装路径（2026-12-29）

### 19.1 用户需求（两轮，原文）

> 选择 zip 时直接弹窗选文件就行，严格校验 md5，覆盖二次弹确认窗，不要显示过多信息，然后下面只显示模型安装路径

> 选择文件后展示文件信息验证（只前显示的那些验证信息）然后展示上传按钮，点击后再上传，

对应截图：系统设置 → 「模型权重」标签，每个模型行有「在线下载」「选择 zip 安装」按钮。改造前点「选择 zip 安装」会先展开一块表单（路径输入框、选择文件、型号下拉、覆盖开关、严格 MD5 开关、预检清单、长说明文字），信息过多。
第一轮改为「选完文件自动校验并自动开始导入」；第二轮明确为：选完文件后**只展示文件校验信息（即此前那套逐项验证清单）**，并出现「上传」按钮，**点击「上传」后才真正开始导入**。

### 19.2 改造内容

**最终交互（两处入口一致：设置页「模型权重」+ 模型管理页）**

1. 点「选择 zip 安装 / 选择 zip 导入」→ 直接弹本机原生文件选择框（`POST /admin/api/pick-file`），无任何中间表单/输入框。
2. 选完 `.zip` → 自动调用 `POST /admin/api/models/import/check` 做只读预检（固定严格 MD5、zip 结构、`models.json`/权重/词表/规则库、磁盘余量、是否已安装），把**校验信息清单**（每项「通过 / 未通过」+ 详情、问题、提示）展示在面板里；此时**不会导入**。
3. 面板出现「**上传**」按钮（校验中显示「校验中…」并禁用）；点击后才调 `POST /admin/api/models/import` 开始后台导入。
4. 若目标模型已安装（`code=ALREADY_INSTALLED` 或 `installed=true`）：点「上传」时先弹「覆盖已安装模型」二次确认窗（取消 / 关闭 / 点遮罩都中止；只有「覆盖重装」才带 `force:true` 重新提交）。
5. 校验失败时点「上传」只提示第一条问题（不发起导入）；若校验结果已过期（路径 / 型号 / 目标变化）会自动重新预检一次。
6. 面板不显示长说明、开关、输入框、下拉框，只显示：压缩包路径、校验信息清单、「上传」按钮，以及**模型安装路径**（`st-kv`）。

**后端（`app/services/model_import.py`、`app/api/routes/admin.py`）**

- **强制官方 MD5（固定开启）**：`prepare()` 开头 `strict_md5 = True`，`strict_md5` 参数仅为兼容旧调用保留（传 `False` 同样严格校验）；zip MD5 与 `scripts/download_model.py` 中登记的官方 MD5 不一致直接抛 `ImportError_("MD5_MISMATCH", 422)`。模型未登记 MD5 时 `md5.mode="unavailable"`，不判失败。
- **MD5 结果缓存**：`_official_md5()` + `_MD5_CACHE[(resolve路径, size, mtime_ns)]`。预检（`/import/check`）和真正导入（`/import` → `start` → `prepare`）对同一个 GB 级 zip 只计算一次 MD5。
- **结构信息随错误一起回传**：`ImportError_.extra` 携带 `{key, label, dirname, kind, target, source, installed, force}`（`WRONG_CONTENT` / `NO_SPACE` / `MD5_MISMATCH` / `ALREADY_INSTALLED`），预检失败时前端也能显示正确安装路径。
- **已安装也回传完整校验清单（第二轮补充）**：`prepare()` 把 `checks`（路径 / 压缩包结构 / 内容结构 / 磁盘余量 / 官方 MD5）的构造提到「已安装」判断之前；`installed and not force` 抛 `ALREADY_INSTALLED`(409) 时 `extra` 携带整份计划（含 `checks` / `warnings` / `md5` / `target`）。`check()` 失败分支合并 `extra` 时不再跳过 `checks` / `warnings`（仅保留 `ok` / `ok_import` / `problems` / `code` / `status` 由失败分支决定），于是「选文件后展示校验信息」在**已安装**场景同样能看到逐项验证结果，而不是只有一条「已安装」问题。
- **已安装必须显式 force**：`installed and not force` 抛 `ALREADY_INSTALLED`(409)；路由返回 `ok:false, code:"ALREADY_INSTALLED", installed:true, key/label/target, checks:[…]`。
- **路由固定严格校验**：`/admin/api/models/import/check` 与 `/admin/api/models/import` 固定 `strict_md5=True`，响应带 `"strict_md5": true`（兼容字段）；`/import` 在 `force=False` 且已安装时返回 409。
- **原生选择平台判断兜底（第二轮补充）**：新增 `core/util.js` 的 `isWindowsClient()`（`window.RS_WINDOWS` 未定义时按 `navigator.platform` / `userAgent` 判断，设置页 `setWindowsFlag()` 负责落定服务端平台），设置页 3 处与模型页 1 处原生选择入口改用它；修复「直接打开模型管理页 → 点『选择 zip 导入』」时因 `window.RS_WINDOWS` 仍为 `undefined` 而误报「当前系统不支持原生文件选择」的问题（该标志此前只在设置页加载时赋值）。

**前端设置页（`app/admin_ui/pages/settings.js`）**

- `mdPickZipFor()`：选完文件后只调 `mdRunCheck()` 展示校验信息与「上传」按钮，不再自动导入。
- `mdRunCheck()`：调用 `/admin/api/models/import/check`（`force:false`），写入 `mdDlUi.impCheck` / `impCheckedSig` / `impTarget` 并重绘面板。
- `mdUploadZip()`（`#mdZipGo` 点击）：校验过期则重跑预检；`chk.ok` → `mdStartImport(path, key, false)`；`ALREADY_INSTALLED`/`installed` → `mdConfirmForceImport()` 二次确认 → 取消则提示「已取消覆盖」并停止，确认则 `mdStartImport(..., true)`；其它失败只提示第一条问题。
- 恢复 `mdImportCheckHtml()`（逐项 `pill 通过/未通过` + 详情 + `problems` + `warnings`，样式 `torch-check-list` / `st-progress`）与 `mdImpCheckSig()`。
- `mdImpFormHtml()`：有选中文件时渲染「压缩包路径 + 校验清单 + 上传按钮」；`#mdZipGo` 事件在 `onRootClick` 中处理；`mdStartImport()` 成功后清空 `impPath/impKey/impCheck` 等。
- 已安装（`ALREADY_INSTALLED`）不再 toast「校验未通过」：`mdRunCheck()` 判断 `chk.code === 'ALREADY_INSTALLED' || chk.installed` 时只展示校验清单，点「上传」才弹覆盖确认窗（与「校验失败」区分开）。
- 删除旧表单、型号下拉、覆盖开关、严格 MD5 开关及对应 `change` 事件；`mdZipTargetPath()` 对 `key='auto'` 返回空串。

**前端模型管理页（`app/admin_ui/pages/models.js`）**

- 同套流程：`pickImportZip()` → 只调 `runImportCheck()` 展示校验清单 + 「上传」按钮（`#mdImportGo`）；`uploadImportZip()` 处理导入 / 覆盖二次确认（`confirmForceImport()`）/ 失败提示。
- 恢复 `impCheckHtml()`、`impCheckSig()`；`importPanelHtml()` 输出「压缩包路径 + 校验清单 + 上传按钮」，面板底部 `sep` + 消息 + 「安装路径」`st-kv`。
- `imp` 增加 `check / checkedSig / checkErr` 字段；`#mdImportBtn` 文案「选择 zip 导入 / 校验中… / 导入中…」；`#mdImportGo` 事件在 `bindEvents()` 中处理。
- 已安装（`ALREADY_INSTALLED`）同样只展示校验清单、不 toast「校验未通过」；点「上传」再弹覆盖确认窗。

**文档**

- `README.md` 5.2「选择 zip 安装」与英文段同步为：选完文件先展示校验信息（逐项通过/未通过），点「上传」才导入，已安装先二次确认，面板只显示检验信息与安装路径。

### 19.3 验证记录（Windows / 便携 runtime 3.10.15）

| 项 | 结果 |
| --- | --- |
| `node --input-type=module --check < app/admin_ui/pages/settings.js` / `models.js` | `SETTINGS_OK` / `MODELS_OK` |
| `./runtime/python.exe -m py_compile app/services/model_import.py app/api/routes/admin.py scripts/download_model.py` | `PY_OK` |
| 残留引用 grep（`_verify_official_md5` / `mdZipGo` / `mdZipPick` / `mdZipClose` / `mdZipKey` / `mdZipForce` / `mdZipStrict` / `mdZipPath` / `mdImportGo` / `mdImportPath` / `data-imp-pick` / `impCheckHtml` / `importFormHtml` / `resetImportCheckUi` / `submitImport` 等） | 0 命中 |
| `prepare(..., strict_md5=False)` 对篡改 zip | 仍抛 `MD5_MISMATCH`(422)；`extra` 含 `key/label/dirname/target/source/installed=False` |
| `check()` 失败响应 | `ok:false, code:MD5_MISMATCH, key:uspto50k, target:<模型目录>/retrochimera_uspto50k, installed:false` |
| MD5 缓存 | `check(auto)` + `prepare(key)` 两次调用 `md5_of` 计数 = 1 |
| 首次导入（未安装，`force=False`） | 启动并完成 `result=ok`，`<target>/models.json` 存在 |
| 已安装 + `force=False` | `prepare`/`start` 抛 `ALREADY_INSTALLED`(409)；`check` 返回 `ok:false, code:ALREADY_INSTALLED, installed:true, label, target` |
| `force=True` 覆盖 | `check(force=True)` 通过且 `installed:true`；导入完成并替换旧目录（旧残留文件消失） |
| 路由 `/admin/api/models/import/check`（TestClient，`strict_md5:false` 篡改包） | HTTP 200，`ok:false, code:MD5_MISMATCH, strict_md5:true, key:uspto50k, target` |
| 路由 `/admin/api/models/import/check` 已安装 | `ok:false, code:ALREADY_INSTALLED, installed:true, label, target, strict_md5:true` |
| 路由 `/admin/api/models/import` 未带 force / 带 force | 409 `ALREADY_INSTALLED` / 200 启动；`/import/status` 轮询到 `result:ok` |
| 真实官方 zip `F:/retrochimera/模型/retrochimera_uspto50k.zip`（284.9 MB，MD5 `f85766…20dd6`）只读预检 | 0.7 秒完成（284.9 MB 哈希，MD5 校验通过），`code=ALREADY_INSTALLED, installed:true, target=F:/retrochimera/模型/retrochimera_uspto50k` |
| 测试临时目录 `data/_imp_test_tmp` / `data/_imp_test_tmp2` | 测试结束已删除，真实 `F:/retrochimera/模型` 未改动 |
| `check()` 已安装场景返回完整清单 | `ok:false, code:ALREADY_INSTALLED, installed:true`，`checks` 5 项全 `True`（路径 / 压缩包结构 / 内容结构 / 磁盘余量 / 官方 MD5），`md5.mode=verified`；真实 zip 0.54 秒 |
| `TestClient` 路由 `/admin/api/models/import/check`（新代码，真实 zip） | HTTP 200；`checks` 5 项、`code=ALREADY_INSTALLED`、`installed=true`、`problems[0]` 为已安装提示 |
| 前端端到端（Playwright + headless Chrome，`127.0.0.1:8001` 真实页面/模型清单；`pick-file`、`import/check`、`import`、`import/status` 用与真实后端逐字段一致的响应桩） | 44/44 通过：选文件后未调 `/import`（A1/B1/C6/D1）；面板标题「模型压缩包校验」+ 路径 + 5 行逐项 `通过/未通过` + 已安装问题说明 + 安装路径 + 「上传」按钮（A2–A8、B2–B6）；已安装不报错 toast（A9、B7）；点「上传」弹「覆盖已安装模型」（A10、B8）；取消不导入且提示「已取消覆盖」（A12–A14、B9）；确认后以 `force:true` 调 `/import`（A15、B10）；轮询完成并清空校验面板（A16–A17、B11–B12）；校验未通过（MD5 不一致）显示红 pill + 问题、点上传只提示不退导入（C1–C8）；未安装且校验通过时点上传无确认窗、`force:false` 直接导入（D2–D3）；全部场景无控制台错误（A18/B13/C9/D4） |
| 真实联调（新代码临时实例 `127.0.0.1:8011`，`/import/check` 不打桩走真实后端 + 真实 zip，`pick-file` 返回真实 zip 路径，`/import` 被拦截计数） | 10/10 通过：真实面板显示「通过 ×5」（路径 / 压缩包结构 / 内容结构 / 磁盘余量 / 官方 MD5：与官方 MD5 一致）+ 已安装提示 + 「上传」按钮 + 安装路径；点「上传」弹覆盖确认窗显示真实目标路径 `F://retrochimera//模型//retrochimera_uspto50k`；点取消未调用 `/import`，真实模型目录未改动；面板 focus/可见性正常 |
| 旧代码验证脚本回归（`.tmp_import_test.py` 27 项、`.tmp_imp_route_more.py` 7 项） | 临时脚本复跑全 PASS（`FAILS: []`），随后删除临时文件 |

### 19.4 变更文件

- `app/services/model_import.py`（强制 MD5 + `_MD5_CACHE`/`_official_md5`、`ImportError_.extra`、`ALREADY_INSTALLED` 结构化字段、`check()` 合并 extra）
- `app/api/routes/admin.py`（check/start 固定 `strict_md5=True`、响应 `strict_md5:true`、docstring）
- `app/admin_ui/pages/settings.js`（选择 zip 直接弹文件框 + 展示校验信息 + 点「上传」才导入 + 覆盖二次确认 + 面板只显示校验信息与安装路径）
- `app/admin_ui/pages/models.js`（同套交互）
- `app/admin_ui/core/util.js`（新增 `isWindowsClient()`：原生选择平台判断兜底）
- `README.md`（5.2 与英文段文案为「选完文件先展示校验信息 → 点『上传』才导入」）
- `docs/installer-fixes-2026-12-27.md`（本节）
- 注：§8.1 / §15.6 记录的「路径输入框 / 型号下拉 / 严格 MD5 开关」为旧版形态，已被本节取代。
- 前端复现提示：两个页面的 JS 变化需**刷新管理后台页面**（或 `Ctrl+F5`）后生效；正在运行的网关进程无需重启，`/admin/assets/*` 为 `no-store` 不缓存。
