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

---

### 20. 管理后台导航与账号区重设计 · 独立「安装模型」页（2026-12-29）

#### 20.1 用户需求（原文 + 四张截图）

> 「最右边显示头像和未登录等的状况，未登录提醒放在最上面并支持关闭，每次访问时重新打开，登录后则不再显示。侧栏重新分类排一下。安装模型的位置不好找，逻辑重新设计，方便用户找到。」

拆解为四项改造：

1. **顶栏最右侧**：原橙色胶囊「未登录 · 仅本地」改为「头像 + 未登录/已登录状态」卡片按钮（`.account-btn`），点击进入「账号与同步」；已登录显示头像/首字母 + 昵称 + 同步状态，未登录显示默认头像图标 + 「未登录」+ 橙点「仅本地模式」。
2. **未登录提醒置顶**：提醒条从概览/算力共享页内横幅移到页面最顶部（`.top-sticky` 内、顶栏上方 `#cloudNotice`），带「登录云端账号 / 账号与同步 / 关闭」按钮；关闭后当次访问不再出现（内存态 `state.cloudNoticeDismissed`，不写 localStorage，刷新重新出现）；登录后不再显示（`state.cloud.logged_in` 驱动）。原概览/算力共享的重复横幅已去重（`cloudLineHtml` 未登录返回空串）。
3. **侧栏重分类**：由 12 项混合排列改为 5 组：工作台（概览 / 用量统计 / 任务中心）、模型（模型管理 / **安装模型**）、接入与开发（接入指南 / Key 管理 / 接口文档）、账号与云端（账号与同步 / 算力共享）、系统（运行日志 / 系统设置）。
4. **「安装模型」独立成一级页面**：原先模型管理页顶部与「系统设置 → 模型权重」两处重复安装入口，且藏在设置页标签内不好找。现统一收敛到侧栏「模型 → 安装模型」独立页（`pages/install.js`）：
   - 模型权重目录卡片（查看/修改 `MODELS_DIR`、`选择目录` 弹原生框、保存后若需重启则显示「已保存，需重启服务生效」+「立即重启服务」）；
   - 模型列表：每个模型一行显示安装状态、加载状态、目录名、压缩包大小，行内按钮「在线下载 / 重新下载」「选择 zip 导入 / 重新 zip 导入」；已安装行带「去模型管理加载」；
   - 下载/导入进度与日志内联展示，支持取消（分片保留续传），任务结束自动刷新模型列表；
   - 侧栏导航角标 `#navInstallBadge` 显示未安装模型数量（0 隐藏，`@media(max-width:760px)` 隐藏）；
   - 页面自驱动轮询（`scheduleRefresh` 不包含 install），离开页面 `teardown()` 停轮询；
   - 系统设置移除「模型权重」标签（3 标签：运行环境 / 应用设置 / 账号与反馈），原标签内的下载/导入/目录全部逻辑删除；运行环境卡片底部新增「安装模型」引导行（`data-nav="install"`）；
   - 模型管理页顶部改为一条引导卡（`#mdInstallBar`）：显示未安装数量与模型 key，右侧「前往安装模型」按钮；模型卡片未安装提示文案改为引导到「安装模型」页；模型管理页不再包含任何下载/导入逻辑与轮询。

#### 20.2 实现要点

- **`index.html`**：SVG sprite 新增 `#i-download`；侧栏重排 5 组 + 新 `data-page="install"`；`.top-sticky` 包裹 `#cloudNotice` 与 `header.topbar`；顶栏最右 `button#topAccount.account-btn.offline`（头像 `#topAccountAvatar` + 名称 `#topAccountName` + 副标题 `#topAccountSub`）；静态资源版本号 `admin.css?v=0.5.0` / `core/app.js?v=0.5.0` 强制刷新缓存。
- **`core/state.js`**：`state.cloudNoticeDismissed`；`updateCloudTopbar()` 重写（已登录/未登录两态 + `icon('account')` 默认头像，末尾调 `updateCloudNotice()`）；导出 `updateCloudNotice()`（未登录且未关闭时渲染 `#cloudNotice`，否则 `hidden` + 清空）。
- **`core/app.js`**：`import * as install from '../pages/install.js'` 加入 `setPages`；`#topAccount` 点击 `navigate('account')`；全局 click 委托最前处理 `#cloudNoticeClose` → `state.cloudNoticeDismissed = true; updateCloudNotice()`。
- **`core/ui.js`**：`PAGE_TITLES` 增加 `install: '安装模型'`；`cloudLineHtml()` 未登录返回 `''`（去重横幅）；`modelCardHtml()` 未安装提示改指向「安装模型」页。
- **`admin.css`**：`.top-sticky { position: sticky; top: 0; z-index: 5 }`，`.topbar` 改 `position: relative`（保留 `loading::after` 定位基准）；新增 `.account-btn`（`.online`/`.offline`）、`.account-avatar`、`.account-meta/-name/-sub`、`.cloud-notice*`、`.nav-badge`、`#mdInstallBar*`、`.card-title .ico`、`.banner .ico` 及 `@media(max-width:760px)` 适配。
- **`pages/install.js`（新建，约 569 行）**：模块级 `ui` 状态；`modelsList/errText/paintBadge/dlRunning/impRunning/anyBusy/dirCardHtml/dlStatusHtml/impStatusHtml/meterRow/modelRowHtml/rowsHtml/paintContent/stopPoll/startPoll/refreshAll/loadModelStates/load/teardown`；`startDownload/startImport/pickZipFor/saveDir/pickDir/restartService`；`#instRoot` 事件委托（`[data-dl]`、`[data-imp]`、`#instRefresh`、`#inSaveDir`、`#inPickDir`、`#inRestart`、`#inDlCancel`、`#inImpCancel`、`#inDirInput` input）。zip 导入复用 `openModelImportDialog`（文件选择 → 校验弹窗 → 上传）。
- **`pages/models.js`（重写，565 → 约 200 行）**：删除 `imp`/`dl` 状态与全部下载/导入/轮询/弹窗逻辑及无用 import；`load()` 仅 `api('/admin/api/models')`；`paint()` 顶部 `#mdInstallBar` 引导卡 + 保留硬件面板、模型卡片、模型服务配置；`syncInstallBar()` 同步未安装数量说明与侧栏角标 `#navInstallBadge`。
- **`pages/settings.js`**：`ST_TABS` 改为 3 项；删除 `weightsTabHtml` 及整套 `md*` 下载/导入逻辑与事件；运行环境底部新增「安装模型」引导行；`releaseSkeleton` 选择器同步清理。
- **`core/import_dialog.js`**：仅更新头部注释为「安装模型页使用」。

#### 20.3 验证记录

| 项 | 结果 |
| --- | --- |
| `node --input-type=module --check`（`core/app.js`、`core/state.js`、`core/ui.js`、`pages/models.js`、`pages/install.js`、`pages/settings.js`、`core/import_dialog.js`） | 全部通过 |
| 轻量 DOM 桩模块导入（util/api/state/ui/import_dialog/models/install/settings/overview） | 9/9 `IMPORT OK`，无顶层异常 |
| 旧引用 grep（`系统设置 · 模型权重`、`设置 → 模型权重`、`data-st-tab="weights"`、`weightsTabHtml`、`mdImportBar`、`mdDlUi`、`data-md-dl`、`data-md-imp`、`#mdRows`） | 0 命中 |
| `http://127.0.0.1:8001/admin` 与 `/admin/assets/pages/install.js`、`/admin/assets/pages/models.js`、`/admin/assets/core/app.js?v=0.5.0`、`admin.css?v=0.5.0` | 均 HTTP 200 |
| 侧栏 5 组结构 / `#cloudNotice` 位于 `.top-sticky` 内 / `#topAccount` 结构 | `index.html` 核对通过 |

#### 20.4 变更文件

- `app/admin_ui/index.html`（sprite `i-download`、侧栏 5 组 + 安装模型、`.top-sticky` + `#cloudNotice`、顶栏账号按钮、资源版本 0.5.0）
- `app/admin_ui/admin.css`（`.top-sticky`、`.account-btn*`、`.cloud-notice*`、`.nav-badge`、`#mdInstallBar*`、`.card-title .ico`、`.banner .ico`）
- `app/admin_ui/core/state.js`（`cloudNoticeDismissed`、`updateCloudTopbar`、`updateCloudNotice`）
- `app/admin_ui/core/app.js`（注册 install 页、`#topAccount` 点击、`#cloudNoticeClose` 委托）
- `app/admin_ui/core/ui.js`（`PAGE_TITLES.install`、`cloudLineHtml` 未登录返回空、`modelCardHtml` 未安装提示）
- `app/admin_ui/pages/install.js`（新建：安装模型页）
- `app/admin_ui/pages/models.js`（重写：移除安装区块 → 顶部引导条 + 角标同步）
- `app/admin_ui/pages/settings.js`（移除「模型权重」标签及逻辑、运行环境加「前往安装模型」入口）
- `app/admin_ui/core/import_dialog.js`（注释）
- `README.md`（安装说明、5.2、菜单一览、FAQ、英文段同步为新入口）
- `docs/installer-fixes-2026-12-27.md`（本节）
- 前端生效提示：刷新管理后台页面（`Ctrl+F5`）即可；`/admin/assets/*` 为 `no-store` 不缓存；后端未改动、无需重启服务。

---

### 21. 未登录提醒改到顶栏（header）下方 + 单列响应式 + 侧栏宽度适配（2026-12-29，第 20 节后续修订）

#### 21.1 用户需求（原文）

> 「这个提示要放在 head 下面，适配一下不同屏幕宽度，尤其侧边栏。支持一下缩成一列 ->
> 未登录云端账号
> 当前为仅本地模式：本地推理、Key 与用量统计正常可用；算力贡献与积分不会记录到云端。」

即对第 20 节的两处修订/增强：
1. **位置**：提醒条从「顶栏上方」改为「顶栏（header.topbar）下方」，仍随顶栏一起 sticky 置顶（`.top-sticky` 内、`</header>` 之后）。
2. **响应式 / 单列**：按不同视口宽度、以及侧边栏展开（208px）/收起（56px）导致的主区宽度变化自适应；主区放不下时收成单列——第一行标题「未登录云端账号」，第二行说明文字（可折行），再接按钮一行、右上角关闭。

#### 21.2 实现要点

- **位置**：`index.html` 把 `<div id="cloudNotice" class="cloud-notice hidden" role="status"></div>` 移到 `</header>` 之后（仍在 `.top-sticky` 内），`.top-sticky { position: sticky; top: 0; z-index: 5; }` 维持顶栏与提醒一起吸顶；提醒条自身 `border-bottom` 仍作顶栏下方分隔线。
- **DOM 结构**（`core/state.js::updateCloudNotice` 重写）：`icon('cloud')` + `.cloud-notice-text`（`<b class="cloud-notice-title">未登录云端账号</b>` + `<span class="cloud-notice-desc">当前为仅本地模式：…</span>`）+ `.cloud-notice-actions`（`登录云端账号`（`data-global="cloud-login"`）/ `账号与同步`（`data-nav="account"`））+ `.cloud-notice-close#cloudNoticeClose`（`icon('close')`）。标题与说明拆成独立元素，才能在同一行时「标题 · 说明」并排、单列时「标题一行 / 说明一行」。
- **横排 ↔ 单列判定**：`const NOTICE_STACK_BELOW = 880;`，`syncCloudNoticeLayout()` 读取 `#cloudNotice.parentElement.clientWidth`（即 `.top-sticky`/`.main` 实际宽度），`< 880` 时给 `#cloudNotice` 加 `.is-stacked`；`window.addEventListener('resize', …)` + `ResizeObserver` 监听 `.top-sticky`（侧边栏宽度变化、滚动条出现、窗口缩放都会触发）；`updateCloudNotice()` 渲染末尾调用一次；模块加载时 `bindCloudNoticeLayout()` 绑定一次。
- **CSS（`admin.css`）**：
  - 横排（默认）：`.cloud-notice { display:flex; flex-wrap:wrap; align-items:center; gap:4px 12px; … }`、`.cloud-notice-text { flex:1 1 260px; display:flex; align-items:baseline; gap:6px; flex-wrap:wrap }`、`.cloud-notice-actions { margin-left:auto }`、`.cloud-notice-close` 26×26 透明按钮。
  - 单列（`.cloud-notice.is-stacked`）：`flex-direction:column; align-items:stretch; padding:10px 12px 10px 14px; position:relative`；图标绝对定位在左上（`top:10px; left:12px`），标题/说明文字块 `padding-left:24px`；`.cloud-notice-text { flex-direction:column; gap:2px }`；说明 `padding-right:28px` 避开关闭按钮；按钮组 `padding-left:24px; flex-wrap:nowrap`，两个按钮 `flex:1 1 0; min-height:28px; justify-content:center` 平分整行；关闭按钮 `position:absolute; top:7px; right:6px`。
  - 旧内核兜底：`@supports not (container-type: inline-size)` 内 `@media (max-width: 969px)` 重复一遍单列规则（`969px ≈ 208px 侧栏 + 761px 主区`）。`.top-sticky` 已不再声明 `container-type`，这段只在老旧引擎下作为 JS 未生效时的最终兜底，现代浏览器不会命中。
  - 窄屏（`@media (max-width:760px)`，侧栏自动折叠为 56px 图标栏）：`.main { overflow-x: clip; }` 防止页面横向滚动把提醒条/顶栏撑破；`#topQueue { display:none; }` 腾出顶栏空间，使 480/390px 宽度下顶栏仍保持单行（高 53px）；`.account-meta { display:none; } .account-btn { padding:3px; max-width:none; }` 只留头像按钮。
  - 提醒条按钮配色：`.cloud-notice .btn:not(.primary)` 暖色描边（`#fffdf9` 底 / `#ecd3a8` 边 / `#7a4b08` 字），hover 变亮。
- **静态资源版本**：`index.html` 中 `admin.css?v=0.5.1`、`core/app.js?v=0.5.1`（`/admin/assets/*` 本就 `no-store`，版本号用于保险）。
- **状态逻辑未变**：未登录且未关闭才显示；点击 `#cloudNoticeClose` 置 `state.cloudNoticeDismissed = true`（仅内存，不写 localStorage，刷新重开）；`state.cloud.logged_in` 为 true 时隐藏且清空内容；关/开/登录态切换都走 `updateCloudNotice()`。

#### 21.3 验证记录（Chrome 159 无头 + CDP，`127.0.0.1:8001`，未登录真实接口 + mock 已登录）

**A. 全宽系列（侧栏 208px；1440 → 390）与侧栏收起 56px 组合**，逐项断言：`belowTopbar`（提醒条顶 == 顶栏底）、`.is-stacked` 期望、按钮同一行、按钮/关闭在视口内、关闭在提醒条内、说明不溢出、页面无横向滚动：

| 宽度 | 侧栏 | 主区宽 | 提醒高 | 排布 | 位置 | 横向溢出 | 异常 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1440 / 1280 / 1180 | 208 | 1217 / 1057 / 957 | 43 | 横排（单行） | 顶栏底 54 = 提醒顶 54 | 无 | 无 |
| 1100 / 1000 / 960 / 900 / 820 | 208 | 877 / 777 / 737 / 677 / 597 | 95 | **单列**（标题 20 / 说明 19 / 按钮一行） | 顶栏底 54 = 提醒顶 54 | 无 | 无 |
| 760 / 700（侧栏自动折叠） | 56 | 689 / 629 | 95 | 单列（同宽时 689 > 侧栏展开 760 的主区，仍单列，因阈值按 880） | 顶栏底 53 = 提醒顶 53 | 无 | 无 |
| 600 / 480 | 56 | 529 / 409 | 114 | 单列（说明折 2 行，按钮平分一行） | 顶栏底 53 = 提醒顶 53 | 无 | 无 |
| 390 | 56 | 319 | 132 | 单列（说明折 3 行，按钮平分一行） | 顶栏底 53 = 提醒顶 53 | 无 | 无 |
| 1100 | 强制 56（收起） | 1029 | 43 | **横排**（主区 ≥ 880 即回到单行，无需刷新） | 顶栏底 54 = 提醒顶 54 | 无 | 无 |
| 900 / 760 / 600 / 480 | 强制 56（收起） | 829 / 689 / 529 / 409 | 95 / 95 / 114 / 114 | 单列 | 顶栏底 = 提醒顶 | 无 | 无 |

**B. 状态与动态响应**：
- 1280：初始显示（`hidden:false, stacked:false, title:"未登录云端账号"`）→ 点 `#cloudNoticeClose` 后 `hidden:true` 且清空 → 刷新页面重新显示（`hidden:false`）。
- 不刷新实时缩放：1280 → 950 时即时切到单列（`stacked:true`）→ 回到 1280 即时回到横排（`stacked:false`）；强制把 `.sidebar` 改 56px（视口不变）ResizeObserver 触发重算（1280 下主区仍 ≥ 880，保持横排）。
- 滚动 300px 后：`.topbar` 顶 0、底 54，提醒条顶 54（与顶栏一起 sticky 紧贴）。
- 已登录（mock `/admin/api/cloud/status` 返回 `logged_in:true, user.name:"张三"`）：提醒 `hidden:true` 且无标题节点；顶栏账号 `account-btn online`、名称「张三」、副标题「已登录 · 自动同步」。
- 600（单列）：显示 → 关闭隐藏 → 刷新重开，均正确。
- 单列下按钮可用：点 `账号与同步` 跳转到「账号与同步」页（顶栏标题变化）；点 `登录云端账号` 能打开登录弹窗；全程控制台 `consoleErrors: []`、无抛错。

#### 21.4 变更文件（本节）

- `app/admin_ui/index.html`（`#cloudNotice` 移到 `</header>` 之后；`admin.css`/`core/app.js` 版本 → `v=0.5.1`）
- `app/admin_ui/admin.css`（`@media(max-width:760px)` 增加 `.main{overflow-x:clip}` 与 `#topQueue{display:none}`；`.cloud-notice*` 重写为「标题/说明/按钮组/关闭」结构 + `.is-stacked` 单列 + `@supports` 旧内核兜底）
- `app/admin_ui/core/state.js`（`NOTICE_STACK_BELOW`、`updateCloudNotice` 新结构、`syncCloudNoticeLayout`、`bindCloudNoticeLayout`）
- `docs/installer-fixes-2026-12-27.md`（本节；第 20.1/20.2 中「提醒条在顶栏上方 / `.top-sticky` 包裹 `#cloudNotice` 与 `header.topbar`」的描述以本节为准：现为 `header.topbar` 在前、`#cloudNotice` 紧随其后）
- 生效方式：刷新管理后台页面即可（静态资源 `no-store`）；后端未改动、无需重启服务。

---

### 22. 模型压缩包校验弹窗：「安装路径」改为草稿+显式应用、取消/关闭自动还原、卡片式重排（2026-12-29，第 21 节后续）

#### 22.1 需求原文

> "@image#1:Clipboard_Screenshot.png 选择了目录还要点应用才行，不能直接应用，不然出问题了，取消不导入，关掉后还提示要重启。这里ui优化一下，这样放是不是不太美观。"

（截图：zip 导入「模型压缩包校验」弹窗的「安装路径」区——`st-kv` 左标签「安装路径」，右侧输入框 + 后缀 `\retrochimera_uspto50k`，下一行挤着「选择目录」「应用」「重启服务」与提示文字。）

#### 22.2 根因

- `core/import_dialog.js::pickDir()` 选到目录后直接 `await applyDir()` → `PUT /admin/api/settings/boot {MODELS_DIR}` 立即落库，并回调安装页 `onModelsDirChanged` 把 `ui.dirChanged = true` → 安装页显示「已保存，需重启服务生效 / 立即重启服务」。
- 弹窗关闭 hook（取消 / 右上角 X / 点遮罩）只清 `ui`、不去回滚已保存的目录，也不通知安装页撤销「需重启」，于是“取消不导入、关掉后还提示要重启”。
- 旧布局是 `st-kv` 两列网格里塞输入框 + 后缀 + 下一行按钮与提示，拥挤且层级不清。

#### 22.3 实现要点

- **草稿与已保存分离**：`import_dialog.js` 状态新增 `dirInput`（草稿）、`origDir`（打开弹窗时的目录，用于回滚）、`dirPicking`、`_draftTouched`。
  - `pickDir()`：只把选到的路径写入 `dirInput` 与输入框（`render()` 后聚焦），不再 `PUT`，toast「已选择目录，点击「应用」后才会保存」。
  - 输入框 `input` 事件：`onModalInput` 更新 `dirInput`，只局部刷新底部（`#impPathFoot`）与「应用」按钮可用态（`updatePathFoot`），不重绘输入框、不丢焦点/光标；Enter 等同点「应用」。
  - `applyDir()`：仅此处 `PUT /admin/api/settings/boot {MODELS_DIR}` 并标记 `changedDir = true`，回调页面 `onModelsDirChanged(dir, models, { changed: true })`；保存途中弹窗被关则自动 `restoreModelsDir(orig)` 还原。
- **取消 / 关闭自动还原**：`showDialog()` 的 `setModalCloseHook` 在关闭时（未在上传中、非「覆盖已安装模型」二次确认流程）若 `changedDir === true`，调用 `restoreModelsDir(origDir)`：`PUT {MODELS_DIR: 原值}` → 拉 `/admin/api/models/import/status` 取 models → 回调 `onModelsDirChanged(dir, models, { changed: false, rolledBack: true })` → toast「已取消导入，模型权重目录已还原为原值」（失败则提示去「系统设置」检查）。成功上传路径 `startUpload` 先 `ui = null` 再 `closeModal()`，不会回滚。
- **安装页配合**（`pages/install.js`）：`openModelImportDialog` 打开前记录 `dirChangedBefore`；`onModelsDirChanged(dir, models, meta)` 中 `meta.changed === false` 时 `ui.dirChanged = dirChangedBefore`（撤销本次弹窗带来的“需重启”提示），否则置 `true` 并同步 `modelsDir/dirDraft`。
- **UI 重排**：新增 `.imp-path` 卡片（浅底、圆角、边框），替换原 `st-kv` 那两行：
  - 头部：`icon('folder') + 安装路径`（加粗）+ 右侧 muted 说明「模型会解压到该目录下的模型子目录」；
  - 第二行 `.imp-path-line`：输入框（`flex:1` 可收缩、等宽字体）+「选择目录」（带文件夹图标）+「应用」（主色，未改动时禁用）；
  - 底部 `.imp-path-foot`：左侧「将安装到 `<目录>\<子模型目录>`」（未保存时按草稿实时预览；无标明时显示「模型权重目录：…」），右侧 `.imp-path-tail` 状态：
    - 草稿 ≠ 已保存：「已填写目录，未保存；点击「应用」后生效」（橙色）；
    - 已保存：橙色 pill「已保存，重启服务后生效」+「重启服务」主按钮；
    - 未改动：muted「修改目录后需点「应用」，重启服务后才生效」。
- **图标与版本**：`index.html` 新增 `<symbol id="i-folder">`；静态资源版本 `0.5.1 → 0.5.2`（`admin.css` / `core/app.js`）。

#### 22.4 验证记录（Chrome 无头 9334 + CDP，`127.0.0.1:8001`，真实后端 + 仅 mock `pick-folder`/`pick-file`/`import` 上传回执，`PUT settings/boot` 真实发出并计数）

| 场景 | 断言结果 |
| --- | --- |
| 打开弹窗（目录 `F:/retrochimera/models`，zip 为 uspto50k） | 卡片渲染、输入框为当前目录、「应用」禁用、底部「将安装到 F:/…/retrochimera_uspto50k / 修改目录后需点…」、上传可用 |
| 点「选择目录」返回 `D:/rs_tmp_pick/weights` | 输入框变为新路径；`PUT` 次数 **0**；「应用」可用；底部「已填写目录，未保存；点击「应用」后生效」；无「重启服务」按钮；toast「已选择目录，点击「应用」后才会保存」 |
| 未点应用直接「取消」 | `PUT` 0 次；安装页目录卡片仍是原目录、无 pill/无重启按钮 |
| 选目录 → 点「应用」 | `PUT` 1 次 `{MODELS_DIR:"D:/rs_tmp_pick/weights"}`；出现 pill「已保存，重启服务后生效」+「重启服务」；toast「模型权重目录已保存，重启服务后生效」；安装页 `#instDirCard .pill.orange` 与 `#inRestart` 出现 |
| 应用后点「取消」 | 自动 `PUT` 第 2 次 `{MODELS_DIR:"F:/retrochimera/models"}`；toast「已取消导入，模型权重目录已还原为原值」；安装页 pill / 重启按钮**消失**、目录恢复原值 |
| 应用后点右上角 X | 同上自动还原（`PUT` 还原生效，安装页 pill / 重启按钮消失、toast 还原提示） |
| 应用后直接点「上传」（模拟导入已开始） | 无回滚 `PUT`（保留新目录），弹窗关闭、toast「已开始导入模型 USPTO-50K」 |
| 480 宽视口 | `.imp-path` 宽 401 / 行宽 375，无横向溢出，输入框 230、按钮同行不折行 |
| 语法/控制台 | `node --input-type=module --check`：`import_dialog.js` / `install.js` 通过；页面 `exceptions: 0` |
| 收尾 | 真实后端 `rs:MODELS_DIR` 已还原为 `F:/retrochimera/models`（`/admin/api/models/import/status` 返回 `models_dir: F:/retrochimera/models`） |

截图：`rs_import_dialog_1440.png`（初始）、`rs_import_dialog_picked.png`（选目录后未保存）、`rs_import_dialog_applied.png`（应用后 pill+重启）、`rs_import_dialog_480.png`（窄屏单列不溢出）。

#### 22.5 变更文件（本节）

- `app/admin_ui/core/import_dialog.js`（`icon` 导入；`pathCardHtml/pathFootHtml/updatePathFoot/restoreModelsDir`；`pickDir` 不再自动 `applyDir`；`applyDir` 适配草稿与回调 meta；`#impDirInput` 的 `input` 监听；关闭 hook 回滚；`openModelImportDialog` 初始化 `origDir/dirInput`）
- `app/admin_ui/pages/install.js`（`onModelsDirChanged` 第三参 `meta`，撤销/恢复 `ui.dirChanged`）
- `app/admin_ui/admin.css`（`.imp-path*` 卡片样式，`#impDlg .imp-path-line input[type="text"]` 紧凑内边距）
- `app/admin_ui/index.html`（`#i-folder` 图标；`admin.css`/`core/app.js` 版本 → `v=0.5.2`）
- `docs/installer-fixes-2026-12-27.md`（本节）
- 生效方式：刷新管理后台页面即可（静态资源 `no-store`）；后端未改动、无需重启服务。

---

### 23. 修复侧边栏：窄屏（≤760px）导航整列消失（2026-12-29）

#### 23.1 现象（用户截图）

窗口宽度 ≤ 760px（如截图 511px 宽）时，左侧栏只剩一个白色空条 + 顶部的「RS」logo，所有导航项（概览 / 用量统计 / … / 系统设置）全部不可见，无法切页。

#### 23.2 根因

`app/admin_ui/admin.css` 的 `@media (max-width: 760px)` 折叠规则写成了：

```css
.brand-text, .nav-item:not(.ico), .nav-group, .sidebar-foot { display: none; }
```

选择器本意是“隐藏导航项的文字、只留图标”，但 `.ico` 是导航项**内部**的 `<svg class="ico">`，`.nav-item` 本身从不带 `.ico` 类，于是 `.nav-item:not(.ico)` 命中了**全部 12 个导航项本身**，`display: none` 一刀切掉；折叠后的 56px 侧栏只剩 `.brand-logo`。

（该规则自 `362045e` 起就在仓库里，与本次前几轮改动无关，只是宽屏时从不触发，一直没有暴露。）

#### 23.3 修复

- `index.html`：给 12 个 `.nav-item` 的文字部分包一层 `<span class="nav-label">`（图标保持独立 `.ico`）。
  - 安装模型的角标 `<span class="nav-badge" id="navInstallBadge">` 仍在文字后，随 `.nav-label` 一并隐藏（窄屏本来就隐藏角标）。
- `admin.css` `@media (max-width: 760px)`：
  ```css
  .brand-text, .nav-label, .nav-group, .sidebar-foot { display: none; }
  .brand { justify-content: center; padding: var(--sp-2) 0; }
  .nav-item { justify-content: center; padding: var(--sp-1) 0; gap: 0; }
  .nav-item.active::before { display: none; }
  ```
  即窄屏真正折叠为「图标栏」：品牌只留 RS、导航项只留 16px 图标并居中、出现选中态块背景；≥761px 不变（208px 侧栏，图标+文字+分组标题齐全）。
- 静态资源版本 `0.5.2 → 0.5.3`（`admin.css` / `core/app.js`），刷新页面即生效。

#### 23.4 验证（Chrome 无头 9336 + CDP，`127.0.0.1:8001`，真实页面）

| 视口宽 | 侧栏宽 | 导航项可见数 | 首项「概览」 | 品牌文字/分组/底部 | 侧栏或页面横向溢出 |
| --- | --- | --- | --- | --- | --- |
| 1440 | 208 | 12 / 12 | 191×36，图标 16，`nav-label` 显示，文字「概览」 | block / block / block | 无 |
| 1000 | 208 | 12 / 12 | 同上 | block / block / block | 无 |
| 760 | 56 | 12 / 12 | 39×32，图标 16，`nav-label` 隐藏（折叠为纯图标） | none / none / none | 无 |
| 600 | 56 | 12 / 12 | 同上 | none / none / none | 无 |
| 390 | 56 | 12 / 12 | 同上 | none / none / none | 无 |

- 600 宽下点击 `[data-page="settings"]`：页面切到「系统设置」、`.nav-item.active` 为 `settings`、侧栏宽 56、12 项可见；`exceptions: 0`。
- 截图 `rs_sidebar_w1440.png`（完整 208px 侧栏）与 `rs_sidebar_w390.png`（56px 图标栏 12 个图标依次可见、当前项高亮）正常。

#### 23.5 变更文件

- `app/admin_ui/index.html`（12 个 `.nav-item` 文字包 `.nav-label`；版本 → `v=0.5.3`）
- `app/admin_ui/admin.css`（`@media (max-width:760px)` 折叠规则改正；窄屏图标居中/去左侧竖条）
- `docs/installer-fixes-2026-12-27.md`（本节）
- 生效方式：刷新管理后台页面即可（静态资源 `no-store`）；后端未改动、无需重启服务。

---

### 24. 滚动条改为最细样式（2026-12-29）

#### 24.1 需求

> "滚动条显示最细的"

#### 24.2 实现

`app/admin_ui/admin.css` 在 `.hidden` 规则后新增全局滚动条样式（作用于页面主滚动条与 `.nav` / `.table-wrap` / `.modal-body` / `.docspre` 等内部滚动区，无需改 DOM）：

```css
@supports selector(::-webkit-scrollbar) {
  ::-webkit-scrollbar { width: 6px; height: 6px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: #cfd4dc; border-radius: 999px; }
  ::-webkit-scrollbar-thumb:hover { background: #aeb6c2; }
  ::-webkit-scrollbar-thumb:active { background: #98a1ae; }
  ::-webkit-scrollbar-corner { background: transparent; }
}
@supports not selector(::-webkit-scrollbar) {
  html, .nav, .table-wrap, .modal-body, .docspre {
    scrollbar-width: thin;
    scrollbar-color: #cfd4dc transparent;
  }
}
```

要点：
- **新旧内核互斥**：Chrome 121+ 起若同时存在 `scrollbar-width` 与 `::-webkit-scrollbar`，Chrome 会忽略后者只走标准属性（Windows 下 `thin` 实测约 10px 且带上下箭头，比自定义的更粗更丑）。因此用 `@supports selector(::-webkit-scrollbar)` 分支：Chromium / Edge / Safari 走 6px 自定义细滚动条（去除箭头），只有 Firefox（不支持该伪元素）才启用 `scrollbar-width: thin` 兜底。
- 滑块去掉 `border` + `background-clip` 技巧，直接 6px 宽 + 圆角 + 透明轨道，视觉上是一根 6px 的浅灰细条；悬停/按下有深浅反馈。

#### 24.3 验证（Chrome 159 无头 + CDP，`127.0.0.1:8001`，511×786 视口）

- `CSS.supports('scrollbar-width','thin') === true`（新内核分支能力存在，但样式表已互斥走伪元素）；`getComputedStyle(html).scrollbarWidth === 'auto'`、`scrollbarColor === 'auto'`（确认未被标准属性抢占）。
- 滚动条占位：`innerWidth 511 - clientWidth 505 = 6px`（改造前 Windows 默认约 17px，第一版 `scrollbar-width:thin` 实测 10px）。
- 截图放大核对：右侧为 6px 宽、无箭头、浅灰圆角细条；系统设置页（长内容）同样 6px；`exceptions: 0`。
- 版本 `0.5.4 → 0.5.5`（`admin.css` / `core/app.js`）。

#### 24.4 变更文件

- `app/admin_ui/admin.css`（全局滚动条 6px 细条 + Firefox 兜底）
- `app/admin_ui/index.html`（版本 → `v=0.5.5`）
- `docs/installer-fixes-2026-12-27.md`（本节）
- 生效方式：刷新管理后台页面即可（静态资源 `no-store`）；后端未改动、无需重启服务。

### §25 模型管理页：模型列表改单表横向排列 + 模型服务配置重排

#### 25.1 背景

用户反馈（截图 `clipboard-2026-12-29T14-32-11-095Z-7b05bc20.png`，1697×864）：
1. 模型以 3 列卡片网格排列，「模型在一个表中横向排列」更易对比；卡片信息堆叠、页面被拉长。
2. 「模型服务配置」用 `grid c2` / `grid c3` / `grid c3` 三组硬排，跨行不齐、开关与标签混排、间距异常。
3. 「本机可调用模型白名单」为空时只显示标题，看不出是什么、空值什么含义、怎么用。
4. 配置没有改动/保存反馈，不知道当前是否已保存、保存按钮何时可用。

#### 25.2 模型列表：单表横向排列（`core/ui.js` + `pages/models.js`）

- `core/ui.js`：`modelCardHtml` 替换为 `modelRowHtml` + `modelTableHtml`（`core/state.js` 的 `patchLiveProgress` 改为定位 `#mdTbl tr[data-live-key]` 行，就地刷新 `progress.md-prog` 与 `.live-phase`）。
- 表结构（`table.tbl.md-tbl`，固定 5 列）：
  - **模型**：名称 + 徽章（默认 / 预加载 / 硬件推荐 / 可调用 / 资源不足 / 独立进程）、`key` + 权重目录 `dirname`、描述（2 行截断，悬停看全文）。
  - **状态**：状态 pill（已就绪 / 加载中 / 未加载 / 加载失败 / 未安装）；加载中/失败附进度条。
  - **资源占用**：大小 / 预估内存 / 内部端口；未安装显示「权重未安装」。
  - **运行指标**：就绪显示启动耗时 / 调用耗时 / 已常驻 / PID / 执行中；加载中显示阶段 + 百分比 + ETA + 已用秒 + 估算依据；失败显示错误；未加载显示「已安装，未加载」。
  - **操作**：保留原 `data-act` 按钮（加载 / 取消加载 / 卸载 / 重试加载 / 重置状态 / 设为默认）与 `state.modelBusy` 禁用逻辑；未安装给「安装权重 →」（`data-nav="install"`）。
- 分组：已安装模型在上；未安装模型折叠到「未安装权重 N」分区行（附指引：前往「安装模型」在线下载或导入 zip），不再混在一起。
- 卡片标题右侧加状态摘要（`N 就绪 · N 加载中 · N 失败 · N 未安装`），标题下说明「按行横向对比各模型；加载 / 卸载 / 设为默认等操作在行内完成」。
- 响应式：>1100px 固定列宽表格（`min-width:860px`，窄于表格时 `.table-wrap` 横向滚动）；≤1100px 表格转卡片式（隐藏表头，每行 grid 两列，各单元格加「状态 / 资源占用 / 运行指标」小标题）；≤640px 单列。

#### 25.3 模型服务配置：分组清晰 + 可感知状态（`pages/models.js`）

- **修复数据源缺陷**：`/admin/api/models` 不返回 `model_keys`（只有 `/admin/api/settings` 有）。原实现用 `data.model_keys` 生成预加载 / 白名单 pill，结果**两个列表都为空**。现 `load()` 并行拉取 `/admin/api/models` 与 `/admin/api/settings`，取 `settings.model_keys` 缓存到 `_modelKeys`，`cfgKeys(data)` 按 `data.model_keys → _modelKeys → data.models` 顺序兜底。
- **三个分组**（卡片内 `.cfg-group`，组间分隔线，统一 `.cfg-grid` 等宽列、`align-items:start`，同一行字段顶对齐）：
  1. **启动与预加载**（2 列）：启动时预加载（容器内 pill：全部已安装 / 不预加载 / 4 个具体模型，互斥规则不变；label 冷灰提示互斥关系）；默认模型（下拉，未安装模型标「· 未安装」；说明「请求未带 model 参数时使用该模型；独立正向模型不可设为默认」）。
  2. **常驻与资源**（3 列）：最大常驻逆合成模型数（`1 – 5` 范围徽标 + 说明）、空闲卸载（`0 – 86400` 范围徽标 + 动态说明：0 时「模型常驻不自动卸载」/ >0 时「空闲超过 N 秒后自动卸载」）、严格内存守卫（switch 行 + 说明：开启按裸峰值+安全余量、关闭仍硬拦裸峰值）。
  3. **调用与白名单**（2 列）：响应策略（懒加载 + 允许按 model 参数选择两行 switch，统一 `.cfg-field-switch` 的 32px 行高与 34px 轨道，说明「两者都关闭时，所有请求只使用默认模型」）；本机可调用模型白名单（**空态摘要**「未设置 · 留空时后端默认允许全部模型」，已选时「已选 N 个 · 仅所选模型对本地调用方开放」；4 个 pill 带名称 + key；**已常驻未加入快捷按钮**（`#mdWlQuick`：已常驻且未在白名单的模型显示「+ key」一键加入，全部加入或未常驻时不显示）；说明「白名单与已常驻状态取交集…当前实际可调用：…」）。
- **底部保存条**（`.cfg-foot`）：左侧显示当前生效摘要（最大常驻 / 空闲卸载 / 懒加载 / 模型切换），有改动时切换为橙色「有未保存的修改，点击「保存配置」后生效」；右侧「保存配置」按钮**无改动时禁用**、有改动时启用并加聚焦光圈；`syncConfigDirty()` 在每次 input/change/切换/保存/还原/模型操作后重算（比较 `cfgState` 规范化值与 `readConfigDraft`）。
- **保存条吸底**：卡片在视口内时 `position: sticky; bottom: 0`（IntersectionObserver 切 `.md-cfg.in-view`）；整卡在视口外时不 sticky，避免被 clamp 到卡片顶部遮住标题（初版直接 sticky 导致 1440 截图标题被盖，已修复）。
- **还原**：`#mdReloadSettings` 放弃未保存修改并重绘配置（`renderConfig(force=true)` + 重绑 observer + 刷新 dirty）。
- **保存语义**：全部取消预加载勾选时提交 `['none']`（语义同「不预加载」），避免空数组回退到后端默认 `uspto50k`。

#### 25.4 样式（`admin.css`）

- 删除 `.model-card` 系列（模型管理页不再使用）；`.model-head/.model-name/.model-desc/.model-meta/.model-phase/.model-key` 保留给接口文档页。
- 新增：`.md-models/.md-summary/.md-sum/.md-sum-sep`、`table.md-tbl`（固定布局、列宽、行状态左侧色条 ready/loading/failed、`.md-name/.md-sub/.md-desc/.md-prog/.md-cell-line/.md-actions`、`.md-sec-row` 未安装分区行），以及 ≤1100px / ≤640px 两档响应式。
- 新增：`.md-cfg/.cfg-group/.cfg-group-head/.cfg-group-title/.cfg-group-sub/.cfg-grid(-2/-3)/.cfg-field/.cfg-label/.cfg-tip/.cfg-range/.cfg-hint/.cfg-empty/.cfg-foot/.cfg-foot-info/.md-saved-dot/.cfg-foot-dirty/.md-cfg.dirty` 与 `.wl-summary/.wl-quick`；≤1080px 三列→两列、≤760px 全部单列且保存条按钮通栏。
- `index.html`：新增 `#i-check` 图标；版本 `admin.css` / `core/app.js` 升到 `v=0.5.6`。

#### 25.5 验证（Chrome 无头 + CDP，`127.0.0.1:8001`，写操作 fetch 拦截记录 payload，真实配置未改动）

| 项 | 结果 |
| --- | --- |
| 1440 宽：4 行模型表、5 列表头、行高 100–118px | 表宽 1166，无溢出；配置卡 1200 宽；`pageOverflow=0` |
| 配置三组字段顶对齐 | 「启动与预加载」两字段 top=1373；「常驻与资源」三字段 top=1531；「调用与白名单」两字段 top=1695（同组同行严格对齐） |
| 配置加载后不误报改动 | `dirty=false`、`#mdSave.disabled=true`、底部显示「当前生效：最大常驻 3 · 空闲卸载 关闭 · 懒加载 关 · 模型切换 允许」 |
| 预加载 pill 互斥 | 点「全部已安装」→ `all:on` 且 pistachio 自动 off、dirty=true；点 pistachio → 恢复原状 dirty=false；点「不预加载」→ `none:on`、dirty=true |
| 空态/保存 payload | 全部取消勾选 + 最大常驻 4 + 空闲卸载 120 + 懒加载开 + 白名单 pistachio → PUT 体 `{"preload_models":["none"],"default_model":"pistachio","lazy_load":true,"max_resident":4,"idle_unload_s":120,"memory_guard":true,"local_models":["pistachio"],"allow_model_switch":true}`；空闲文案实时变「空闲超过 120 秒后自动卸载，释放内存/显存」 |
| 还原 | 改动后点「还原为当前配置」→ `max_resident` 回到 3、dirty=false、保存按钮禁用、toast「已还原为当前生效配置」 |
| 白名单空态 | 摘要「未设置 留空时后端默认允许全部模型」；勾选 pistachio → 「已选 1 个 仅所选模型对本地调用方开放」，dirty=true |
| 多状态渲染（mock） | ready：`卸载/设为默认` + 启动 5 分 12 秒/调用 43 ms/已常驻/PID/执行中 1；loading：进度条 value=63.2、`加载权重 · 63% · 预计还需 约 1 分 35 秒 · 已用 140s`、按钮「取消加载」；failed：红色进度条、`内存不足：需要 10.5 GB，可用 6.2 GB`、`重试加载/重置状态/设为默认`；未安装：进入「未安装权重 1」分区行、`安装权重 →`、资源列「权重未安装」；摘要 `1 就绪·1 加载中·1 失败·1 未安装` |
| 已常驻快捷加入白名单 | 就绪 uspto50k 时 `#mdWlQuick` 显示「+ uspto50k」；点击后摘要变「已选 1 个」、快捷区隐藏、dirty=true |
| busy 交互 | 点击 uspto_full「加载」挂起请求期间：按钮文案变「加载请求中…」且 `disabled`、同行的「设为默认」也 disabled；只发出 1 次 `POST /admin/api/models/uspto_full/load` |
| 宽度 1280 / 1100 / 1024 / 760 / 520 / 390 | `docOverflow=0`、无越界元素；≤1100 表格转卡片、≤640 单列；配置列数 2→2→2→1→1→1，保存条按钮 ≤760 通栏（宽 642 / 402 / 272）；所有 switch 轨道与文案同行 |
| 控制台 | `exceptions: 0`，无 console error |
| 真实后端配置 | 验证后用 `/admin/api/models` 确认仍为 `preload=["pistachio"], local=[], default="pistachio", max=3, idle=0, lazy=false, guard=true, switch=true`（未被测试改动） |

#### 25.6 变更文件

- `app/admin_ui/pages/models.js`（表格渲染、配置三组重排、改动检测、白名单摘要与快捷加入、`load()` 合并 `settings.model_keys`、IntersectionObserver 吸底）
- `app/admin_ui/core/ui.js`（`modelCardHtml` → `modelRowHtml` / `modelTableHtml`）
- `app/admin_ui/core/state.js`（`patchLiveProgress` 改为 `#mdTbl tr[data-live-key]` 就地刷新）
- `app/admin_ui/admin.css`（新增表格与配置面板样式、删除 `.model-card`、修复 sticky 遮挡）
- `app/admin_ui/index.html`（`#i-check` 图标、`v=0.5.6`）
- `docs/installer-fixes-2026-12-27.md`（本节）
- 生效方式：刷新管理后台页面即可（静态资源 `no-store`）；后端未改动、无需重启服务。

### §26 全站相邻区块零间距排查修复 + 模型服务配置卡按功能重构（2026-12-29）

#### 26.1 需求原文
- 图 1（用量统计页）：周期按钮行与统计条之间零间距贴死 →「相同问题都检查一下修复」。
- 图 2（模型管理页「模型服务配置」）：「启动与预加载」重新设计 UI；「默认模型」下拉删掉；「常驻与资源」重新设计 UI；「调用与白名单」重新排列分布 →「直接重构，按功能分析设计」。

#### 26.2 全站间距缺陷排查与修复（`admin.css` + `docs.js`）

根因：页面由多个块级片段（`.btn-row` / `.stats-strip` / `.grid` / `.copy-box` / `.docspre` / `.table-wrap`）直接拼装，前一块只有 padding 或 `margin-bottom`、后一块没有 `margin-top` 时贴死；`.group`（接入指南步骤卡）内部只有 padding，子元素之间没有任何垂直间距。

新增规则（集中一处，见 `admin.css`「相邻区块垂直节奏」注释）：
- `.btn-row + .stats-strip / + .card / + .grid / + .table-wrap { margin-top: var(--sp-2) }`（16px）—— 修复图 1 用量统计的周期按钮行贴统计条，同时覆盖 `.btn-row` 后接卡片/表格/网格的所有页面。
- `.btn-row + .copy-box { margin-top: var(--sp-1) }`（8px）—— 账号与同步页端点编辑。
- `.doc-tabs + .card { margin-top: var(--sp-2) }`。
- `#lgRows { margin-top: 10px }` —— 运行日志级别按钮行 → 日志列表。
- `.row-between + .docspre { margin-top: 8px }` —— 接入指南「最小请求示例」标题行 → 代码框。
- `.grid { margin-bottom: var(--sp-2) }` + `.grid > .card { margin-bottom: 0 }` —— **`grid` 子项的 `margin-bottom` 不参与行轨高度**，`.card` 自带的 `margin-bottom:16px` 在 `.grid.c2` 内既让网格底部贴住下一个块、又让上下两排网格高度不一致；改为由 `.grid` 自身统一控制。
- `.field > label + input, .field > label + .check-list { margin-top: 6px }`、`.field > input + .field-hint { margin-top: 6px }` —— 共享算力/设置页 `.field` 内标签与控件、输入与提示。
- `.access-steps .group` 改为 `display:flex; flex-direction:column; align-items:stretch; padding:12px` + `.access-steps .group > * + * { margin-top: 8px }`，内部 `.row/.btn-row/.copy-box(.copy-box input)` 宽度 100% —— 接入指南三张步骤卡内「标题 → 控件 / 按钮行 → Key 列表 / 行 → 说明」不再贴在一起。
- 次级统一：`.card-head > div:first-child > .card-sub { margin-top: 3px }`、`.md-cell-line + .md-cell-line { margin-top: 3px }`、`#mdInstallBar .card-sub { margin-top: 3px }`、`.doc-model > * + * { margin-top: 6px }`（`pages/docs.js` 模型清单 `group` → `group doc-model`）、`.stat-big` 下边距 2→4px、`.st-tile-val { margin-top: 5px }`、`.st-hero-title + .st-hero-sub { margin-top: 6px }`、`.st-hint { margin-top: 2px }`。

保留未动（判定为设计预期）：`tr` 之间、`.log-row`/`.st-item` 连排（有分隔线/背景色）、`.bar` 与刻度标签之间 4px。

#### 26.3 模型服务配置卡按功能重构（`pages/models.js` 整文件重写）

**信息架构**：卡头（标题 / 说明 / 「还原为当前配置」）→ 四个浅灰底功能区 `.cfg-func`（编号 + 标题 + 副标题说明 + 控件）→ 底部保存条 `.cfg-foot`（sticky）。

| 区 | 标题 | 设计 |
| --- | --- | --- |
| 1 | 启动时预加载 | 分段选择 `指定模型 / 全部已安装 / 不预加载`（`.cfg-seg`，选中态 `aria-pressed` + 主色高亮）；`指定模型` 展开 2 列模型行卡片 `.cfg-model`（`check-pill`：名称 + key；未安装权重置灰并标「未安装」标签，点击 toast「该模型尚未安装权重，无法预加载」）；一个都没选时提示「尚未选择模型：保存后将视为『不预加载』」；`全部已安装` 列出将被预加载的模型名；`不预加载` 说明不自动加载。切换模式保留已选具体模型；切回 pick 且无选择时自动回填当前默认模型（若已安装） |
| 2 | 常驻与资源 | 三张等宽白底 `.cfg-cell`（`.cfg-res-grid` 3 列，≤1080px 2 列，≤760px 1 列）：最大常驻逆合成模型数（1–5，label 两端对齐范围胶囊）、空闲卸载（秒，0–86400，`#mdIdleHint` 实时提示：0→关闭自动卸载/常驻直至手动卸载或超上限；>0→空闲超过 N 秒后自动卸载）、严格内存守卫（自定义开关 `.cfg-switch-row` + 右侧状态字「严格 / 宽松」实时切换） |
| 3 | 调用策略 | 两列 `.cfg-policy-grid`（≤900px 单列）：模型选择（允许调用方按 `model` 参数选择已加载模型 / 仅默认，状态字「允许 / 仅默认」；hint 中 `#mdDefaultName` 实时显示当前默认模型并说明「在下方模型列表行内『设为默认』」）、未加载模型（懒加载 / 直接报错，状态字「自动加载 / 直接报错」；hint 说明仅异步作业生效） |
| 4 | 本机可调用模型 | 白名单，按功能放到最后：摘要 `.wl-summary`（`已选 N 个 / 未设置 · 留空时后端默认允许全部模型`）+ 2 列模型行（勾选 + 右侧 `.wl-side` 状态位：已常驻绿标「已常驻」且未勾选时附「+ 加入」快捷按钮 / 加载失败红标 / 未安装灰标）+ 虚线顶栏 `#mdAvail`「实际可调用（登记 ∩ 已加载）：…」+ 规则提示（与已常驻状态取交集；仅在 3「调用策略」允许切换时支持按参数选模型） |

**删除「默认模型」下拉**：默认模型仍由模型列表行内「设为默认」维护；`cfgState / readConfigDraft / cfgIsDirty` 均不再包含 `default_model`，保存 payload 只提交 `preload_models, lazy_load, max_resident, idle_unload_s, memory_guard, local_models, allow_model_switch`。后端 `PUT /admin/api/settings` 是**部分更新**（只校验并写入传入 key），不传 `default_model` 时原值保持不变；同时消除了此前 `forward_pistachio`（独立正向进程）可选为默认的隐患。

**交互与状态**：
- `syncConfigDirty()`：只有存在改动才启用 `#mdSave`、卡片加 `.dirty`、保存条切到橙色「有未保存的修改…」；`#mdReloadSettings` 还原并 `force` 重绘。
- 保存成功后先用保存成功的值更新本地 `state.data.models.settings` 基线再 `loadPage()`（否则后端把 `['none']` 归一成 `[]` 后签名不变不重绘，draft 与 saved 恒不等，保存条收不起来）；并 `blur` 卡内焦点（点击保存后焦点停在 `#mdSave` 上，`renderConfig` 会因「焦点在卡内」跳过重绘，导致「当前生效」摘要不更新）。
- 保存条仅在卡片进入视口（`.md-cfg.in-view`，IntersectionObserver）时 `position: sticky; bottom: 0`；≤1080px 摘要与按钮换行、按钮通栏，避免吸底条过高遮挡内容。新增 `teardown()` 在切页时断开 observer。
- switch 状态字在 `change` 时同步；`#mdIdle` 在 `input` 时更新 hint 与 dirty。

**样式（`admin.css`）**：删除旧 `.cfg-group / .cfg-grid(-2/-3) / .cfg-field* / .cfg-tip`；新增 `.cfg-func(-head/-no/-title/-sub)`、`.cfg-preload-top`、`.cfg-seg(-btn)`、`.cfg-model-list`（2 列）/`.cfg-model`/`.wl-tag(.ready/.loading/.failed)`/`.wl-side`、`.cfg-avail`、`.cfg-res-grid`/`.cfg-policy-grid`/`.cfg-cell`/`.cfg-label`/`.cfg-range`/`.cfg-ctl`、`.cfg-switch-row`（隐藏原生 input + `.track` 34×20 轨道 + 状态字 `margin-left:auto`）、`.cfg-switch-state`；保留 `.cfg-foot*`、`.md-cfg.dirty`、`.cfg-hint/.cfg-empty`。`cfg-hint` 上方新增 `#mdPreloadHint` 随勾选状态显隐（`.hidden,[hidden]{display:none!important}`）。

#### 26.4 验证（Chrome 无头 + CDP / `127.0.0.1:8001` / 1440×900 与 1000×800；`PUT /admin/api/settings` 用 Fetch 拦截记录回执 + 让随后的 `GET /admin/api/models` 回显新 settings，**真实后端配置未改动**）

| 项 | 结果 |
| --- | --- |
| 全站零间距扫描（12 页 + docs 3 tab + settings 各 tab，测所有上下相邻元素 gap<6px） | 修复点全部达标：用量 `.btn-row→.stats-strip` **16px**、运行日志 `#lgLevels→#lgRows` **10px**、账号 `btn-row→copy-box` **8px**、接入指南 3 张 `.group` 内子项间距均 **8px**、接口文档模型清单各行 **6px**、`.grid.c2` 与后续 `.card` **16px**（原 0）；剩余 <6px 仅图表刻度 4px、card-title→card-sub 3px、st-tile 4/5px 与 log-row/st-item 分隔线（预期内） |
| 配置卡结构 | 四个功能区标题依次 `启动时预加载 / 常驻与资源 / 调用策略 / 本机可调用模型`；无 `#mdDefault`、配置卡内无任何 `<select>` |
| 初始态 | 分段 active=`pick`，勾选 `["pistachio"]`，`#mdSave.disabled=true` |
| 分段切换 | `all` → active=all、dirty、按钮启用、文案含「全部已安装」；`none` → 无 `#mdPreload`、文案含「不自动加载」；切回 `pick` → 自动回填 `pistachio`、dirty=false、按钮禁用 |
| 取消勾选与回勾 | 取消 pistachio → `#mdPreloadHint` 可见且含「尚未选择模型」、dirty；回勾 → 提示隐藏、dirty=false、按钮禁用 |
| 还原为当前配置 | 点击后回到 `["pistachio"]`、dirty=false、按钮禁用 |
| 空闲卸载 / 开关状态字 | `#mdIdle=120` → hint 含「120 秒」、dirty；`#mdGuard/#mdLazy/#mdAllowSwitch` 切换 → 状态字 `宽松 / 自动加载 / 仅默认` |
| 白名单 | 勾选 uspto50k → 摘要「已选 1 个」；取消 → 「未设置 · 留空时后端默认允许全部模型」 |
| 保存 payload | `{"preload_models":["pistachio"],"lazy_load":true,"max_resident":3,"idle_unload_s":120,"memory_guard":false,"local_models":["pistachio"],"allow_model_switch":false}`；keys 恰为 7 个，**不含 `default_model`** |
| 保存后状态 | 模拟后端回显 → `dirty=false`、`#mdSave.disabled=true`、「当前生效」摘要与保存值一致 |
| sticky 保存条 | 滚到卡中段：`in-view=true`、`position=sticky`、`footBottom=851 ≤ vh=900`、不越出卡片 |
| 宽度 1000（侧栏展开） | `scrollWidth=1000=innerWidth`、无越界元素、配置卡宽 760；`.cfg-res-grid` 2 列、`.cfg-policy-grid` 2 列、模型列表 2 列；吸底条摘要与按钮换行（按钮通栏）无遮挡 |
| 切页往返 | models → overview → models：配置卡与保存按钮正常、无异常；`teardown()` 断开 observer |
| 控制台 | `exceptions: 0`、无 console error |
| 真实后端配置 | 验证后仍为 `preload=["pistachio"], default="pistachio", max=3, idle=0, lazy=false, guard=true, switch=true, local=[]`（测试期间未写入） |

#### 26.5 变更文件
- `app/admin_ui/admin.css`（全站间距规则；配置卡样式整段重写；≤1080px 吸底条适配）
- `app/admin_ui/pages/models.js`（整文件重写：四区功能布局、分段预加载、删除默认模型字段、开关状态字、`#mdPreloadHint`、保存基线更新与焦点释放、`teardown()`）
- `app/admin_ui/pages/docs.js`（模型清单 `group` → `group doc-model`）
- `app/admin_ui/index.html`（`admin.css` 与 `core/app.js` 版本 `v=0.5.7`）
- `docs/installer-fixes-2026-12-27.md`（本节）
- 生效方式：刷新管理后台页面即可（静态资源 `no-store`）；后端未改动、无需重启服务。

### §27 第 4 区「本机可调用模型」摘要条重做 + 懒加载说明与真实行为对齐（v0.5.8）

**需求原文**：第八轮用户附图两张（红框分别框住第 4 区 `.wl-summary` 的空态「未设置 留空时后端默认允许全部模型」与已选态「已选 1 个 仅所选模型对本地调用方开放」），要求「这里 ui 优化」；并同时提出了一组关于懒加载 / 空闲卸载 / 共享算力上报 / 本地直连的设计问题（答复见对话，不涉代码改动）。

#### 27.1 问题
1. 旧摘要行只有「pill + 一句话」，与下面独立的 `.cfg-avail` 虚线块重复（摘要说“允许全部/仅所选”，底部又说“实际可调用（登记 ∩ 已加载）”），信息分两处、语义层级弱。
2. ③ 懒加载 hint 写「开启后作业请求未加载的模型会自动加载再执行；同步推理请求与关闭时均直接报错」，与后端真实行为不一致。

#### 27.2 改动
- `app/admin_ui/pages/models.js`
  - 新增 `wlSummaryMainHtml(n)` / `wlSummaryHtml(n, available)`：第 4 区顶部改为**生效状态条** `.wl-status`（左侧 3px 色条：橙色=不限制 / 主色=白名单模式；标题「不限制模型范围 / 白名单模式」+ 状态标签「未设置白名单 / 已选 N 个」；下行一句语义说明；右侧虚线分隔的「实际可调用」+ 绿色 chip 或「无」）。`#mdAvail` 并入状态条右侧成为 `#mdLocalSummary` 的子节点，`.cfg-avail` 独立块与 `.wl-quick` 废弃、样式删除。
  - `localModelsHtml(st, keys, models)` 去掉尾随 `.cfg-avail`；`availHtml(available)` 改为「标签 + `.wl-chip` 列表 / 无」。
  - `refreshWhitelistUi(data)` 内同步改成语义标题 + 标签 + 说明 + 右侧 `#mdAvail` 重建。
  - ③ 懒加载 switch 文案与 hint 改为真实行为：开关「懒加载：作业执行前模型未就绪时自动加载」；hint「仅作用于已入队的作业（执行前模型被卸载或进程失效时自动重新加载）。本地 API 请求在入队前就会校验模型是否已加载，未加载时直接返回 403 / 503，不会自动加载——请先加载模型或改用异步作业。」（title 同步改）。
- `app/admin_ui/admin.css`：删除 `.wl-summary` / `.wl-quick` / `.cfg-avail`；新增 `.wl-status`（含 `.empty` / `.set` 左边框色）、`.wl-status-main/-title/-tag/-desc/-eff`、`.wl-eff-label`、`.wl-chip`（绿色 chip）、`.wl-eff-none`；`max-width: 720px` 时右侧「实际可调用」换行到说明下方（上虚线、去左虚线）。
- `app/admin_ui/index.html`：`admin.css` / `app.js` 版本 `v=0.5.8`。
- 后端未改动、未重启；真实配置仍为 `lazy_load=false / idle_unload_s=0 / max_resident=3 / memory_guard=true / preload=["pistachio"] / local_models=[] / allow_model_switch=true / default_model="pistachio"`。

#### 27.3 验证（无头 Chrome + CDP，1440×900 与 1000×800、640 宽）
| 断言 | 结果 |
|---|---|
| 空态状态条 | `wl-status empty`，标题「不限制模型范围 · 未设置白名单」，说明含「所有已安装」，左侧橙色 `rgb(201,122,12)`、白底，合并「实际可调用 无」 |
| 已选态状态条 | `wl-status set`，标题「白名单模式 · 已选 1 个」，说明「仅勾选的 1 个模型对本地调用方开放…」，勾选后卡 `dirty=true`、保存按钮启用 |
| 取消勾选 | 回到 `empty` 文案 |
| 实际可调用 chip | 拦截 `/admin/api/models` 令 `available_models=["pistachio"]` 后，右侧显示绿色 `pistachio` chip（`sameRow=true`） |
| 1000 宽 | `scrollW=1000=innerW`、状态条不溢出、左右同排（main 547px / eff 93px） |
| 640 宽 | 无横向溢出，「实际可调用」换行到说明下方（`effBelow=true`） |
| 懒加载 hint | 含「入队前」「403」 |
| 控制台 | `consoleErrors=0`，12 项断言全过 |

#### 27.4 设计问题答复要点（代码事实）
- 懒加载：`JobManager.submit()` → `access.resolve_model()` 在入队前用 `local_models()`（登记 ∩ 已安装 ∩ `state=="ready"` ∩ `worker_health` 0.8s）硬拦截，未加载直接 403 `MODEL_NOT_READY` / 无就绪模型 503 `NO_READY_MODEL`，**不会自动加载**；`_execute()` 的 `lazy_load` 分支仅对「提交时 ready、执行前被卸载/淘汰/进程失效」的竞态与 community 任务可达。同步请求 `_run_sync` 最长等 420s（search `min(time_limit,600)+420`）后 504 `TIMEOUT` 并 cancel；上层 Node 直连 `device.service.runDirect` 默认 `timeoutMs=120000`（min 5000 / max 600000），即 120s 先断为「推理服务请求超时」。
- 空闲卸载：`_monitor_loop` 每 10 tick（≈10s）调 `_idle_sweep()`，`idle_s=int(runtime_config.get("idle_unload_s") or 0) <= 0` 直接返回；受害者 = `ready ∧ inflight==0 ∧ 非 default_model ∧ last_used_at 非空 ∧ now-last_used_at>idle_s`；`unload()` 里 `inflight>0` 抛 409 `MODEL_BUSY`。默认模型永不空闲卸载。仓内无任何 `_idle_sweep`/空闲卸载测试（grep 仅命中 `model_manager.py`），且当前真实配置 `idle_unload_s=0`，该路径从未启用过。卸载后再请求：不在 `local_models()` → 403，**不会自动回载**（`forward`/`use_forward_filter` 经 `ensure_forward_ready()` 每 5s 轮询至多 120s 自动加载除外）。
- 上报机制：`provider_agent.registered_models()` = 登记（空则硬件推荐）∩ 已安装 ∩ `can_run_idle` ∩ `state=="ready"`；`_heartbeat_loop` 未注册先 `POST /provider/register`（`registration_payload`），之后每 `_HEARTBEAT_INTERVAL_S=10s` `POST /provider/heartbeat`（同 payload + `accepting_jobs`/`idle_only`/`load`/`current_job`/`stats`）；`_claim_loop` `POST /provider/claim {models, max_wait_s:20}` 长轮询 20s（timeout 30s），拿到任务 `jobs.submit(source="community")`；`accepting_jobs()` 受 `max_concurrency`（1–4 默认 1）、`idle_only`（`local_busy()`：模型加载中 或 `jobs.has_local_work()`）约束；本地任务到达时 `JobManager.submit` 把运行中 community 作业标 `preempted=True` 并经 `preempt_hook → report` 线程 `POST /provider/jobs/{id}/release` 回队。上报/心跳/接单均为后台出站线程，**不增加本地请求延迟**；但每次本地 API 调用 `resolve_model → local_models()` 会对每个 ready 槽做 `worker_health(port, timeout=0.8)` HTTP 探活（最多 4 次），是本地请求的潜在额外毫秒级耗时。社区任务与本地任务共享同一 `jobq-<model>` 单消费者队列（`_ModelQueue`：`predict` 高优、本地优先于社区）。
- 本地直连建议（待确认后可实施，本轮未改后端）：A. 同步路径快失败（`resolve_model` 对 `lazy_load=true` 的异步作业放行，由 `_execute` 加载）；B. 未加载模型走 `POST /v1/jobs`（或统一入口 `POST /` `action=jobs`）+ `GET /v1/jobs/{id}` 轮询 / `GET /v1/jobs/{id}/events` SSE；C. 常驻默认模型（preload 含 default、`idle_unload_s=0`）或 `max_resident` 按显存规划；D. 上层直连 `timeoutMs` 与网关 `wait_s` 对齐（直连改为异步作业 + 轮询）；E. `local_models()` 健康探测加短 TTL 缓存。

---

### §28 第九轮：全站去服务器地址 · 接口文档重排 · 苹果式账号中心 · 算力共享重设计 · 账号与反馈拆分（v0.5.9 / 后端 0.3.7）

**需求原文**：「把精力放在 ui 设计和交互上，而不是文字上」；任务中心来源下拉三个值「都是啥意思」；接入指南 / 接口文档顶部地址条与请求参数模式按钮「ui 不协调」；「这个界面重新设计，参考苹果设置的账号中心，只设置检查更新按钮，地址不要显示出来，登录后要显示登录者的基本信息」；「这一段 ui 重新设计，后台地址不要显示」；「账号与反馈里面。报错应该主动上报，反馈是反馈应该分开，感觉和账号和功能这些相关。上报地址不应该显示出来，**任何地方都不应该显示服务器地址**。」

#### 28.1 后端（已重启，`/admin/api/service/restart` 5s 恢复）
- `app/services/diagnostics.py`：新增 `report_async / report_feedback / status`；`event_log` error/critical 与 Python `ERROR+` 日志自动上报；`job_manager._fail` 非预期错误码记 error；`main.py` 500 处理器去掉登录门控；同一错误指纹去重只报一次；`/admin/api/feedback` 返回 `{ok, enabled, presence_enabled, device_code, reason, pending, node_id, version}`，**不再返回任何 endpoint/URL**；`PUT /admin/api/feedback {enabled|presence_enabled}` 两个开关分开。
- `app/services/provider_agent.py`：`scrub_hosts()` 对全部外发文本与日志脱敏；`cloud_sync.public_host()` 只回主机名（`server`/`cloud_server` 均为 `103.236.82.211`，`recent` 中不再出现 `http://…:5005`）。
- `app/services/api_docs.py` / `admin.py`：`/admin/api/access` 的 `base_url/endpoint_url/v1_url` 返回 `{base_url}` 占位，`snippets.*` 与 `docs.cli_notes` 统一 `{base_url}`；`/admin/api/settings/boot` 的 `endpoint` 改为 `{host, source, updated_at, ok}`（仅主机名）。
- `app/services/boot_config.py`：`HOST` 字段描述改为「默认仅本机可访问；对外提供服务请置于 TLS 反向代理之后」（原描述含 `127.0.0.1`，已去除）。
- 兼容保留：`/cloud/endpoint/refresh` 等旧接口仍在，但前端已无入口。

#### 28.2 前端（`v=0.5.9`，静态资源 `no-store`，刷新即生效）
- **全站不显示地址**：`core/util.js` 新增 `fillBaseUrl()`（展示用占位符 `{base_url}`，复制时替换为 `location.origin`）；`core/app.js` 的 `copy-endpoint / copy-access-curl / copy-code / data-doc-copy` 全部走注入；`index.html` 移除 `#sideBase`（侧栏不再显示地址）。
- **任务中心来源**：`core/ui.js` 新增 `SOURCE_LABEL / SOURCE_HINT / sourceLabel / sourcePill`；`pages/jobs.js` 下拉改为 `全部来源 / 同步调用 / 异步作业 / 社区任务`，表格与详情同用中文 pill；`pages/usage.js` 最近请求与「按来源」同步中文化。
- **接入指南**（`core/ui.js` `accessGuideHtml`）：第 ① 步 `POST /` 胶囊 + 复制按钮；② API Key 改 `.access-keys` 纵向列表（名称 + 掩码），不再横向挤压；③ 可用模型改 `.access-models` 多 pill 换行；第 ④ 步最小示例保留 `{base_url}` 占位，复制时注入。
- **接口文档**（`pages/docs.js` 重写）：顶部地址条移除，改为 `#docHead .doc-entry`（标题 + 复制 cURL）；请求参数的模式按钮改为分段控件 `.doc-modes / .doc-mode-btn`（单步预测 / 多步搜索* / 可行性评分 / 正向预测），下方 `.doc-mode-hint` 单行说明当前模式；`displayCode()` 把代码块中的地址收起为 `/`；各 tab（模型清单 / 响应 / 端点 / 错误码 / 示例 / CLI）全部去地址；所有复制按钮为 `data-doc-copy`，复制时注入 `location.origin`。
- **账号与同步**（`pages/account.js` 重写，参考苹果设置账号中心）：
  - 未登录：居中头像 +「未登录云端账号」+ 两个状态 pill + 主按钮「登录云端账号」+ 版本号；下方 4 行列表（本地推理 / 云端记录 / 本机设备码 · 复制 / 共享算力）；**无检查更新按钮、无任何服务器地址**。
  - 已登录：头像（优先云端头像，否则首字母）+ 昵称 + `邮箱 · UID` + 自动同步/最近同步/版本 pill；**唯一主按钮「检查更新」**（`checkUpdate(true)`，无更新 toast「当前已是最新版本 v0.3.7」，有更新弹更新弹窗）；列表：自动同步开关 + 立即同步 / 积分总余额·累计贡献·在线共享节点·本机节点 / 设备码·归属状态·我的设备·设备管理 / 节点 ID·绑定方式·云端节点 / 最近算力贡献表 / 退出登录。
- **算力共享**（`pages/provider.js` 重写）：删除「后台服务器」stat、「后台地址跟随云端地址」开关、「后台服务器地址」输入框与 `bindFollowToggle()`；4 个 stat 改为 连接状态 / 本机节点（已注册 N / 在线·离线 pill）/ 最近心跳·接单 / 今日社区任务；配置卡 `.pv-form` 两列三块：接入（启用共享算力开关 + 托管令牌）、节点（节点名 / 仅空闲时接单 / 最大并发）、共享的模型（`.check-pill` 多选）；保存不再提交 `provider_server`，保存前固定 `POST /admin/api/cloud/server/follow {enabled:true}`；新增 `cleanMsg()` 把消息中的 URL / IP 折叠为「后台服务」。
- **系统设置 → 账号与反馈**（`pages/settings.js`）：拆为 5 张卡——账号与云端（自动获取 pill + 本机版本，无地址；登录/账号中心 + 检查更新按钮）、异常自动上报（`enabled` / `presence_enabled` 两个开关走 `PUT /admin/api/feedback` + 设备码复制 + 节点标识 + 待发送条数，无上报地址）、问题反馈（手动 `POST /admin/api/feedback/report`）、管理后台密码、更多设置；应用设置 tab 隐藏重复的 `AUTO_REPORT / ANON_PRESENCE` 开关；`#refreshEndpoint` 与 `endpointCard` 移除；`#copyDeviceCode` 统一走 `copyText()`（修复 Win 非安全上下文复制失败）。
- **运行日志**（`pages/logs.js`）：新增 `safeMsg()`，把历史事件里的 `http://…:5005` 等折叠为「后台服务」；`.log-row .grow` 允许断行，480 宽不再横向溢出。
- **样式**（`admin.css`，900+ 行）：新增 `.endpoint-chip`、`.access-keys / .access-key / .access-models`、`.doc-entry / .doc-modes / .doc-mode-btn / .doc-mode-hint`、`.ac-profile / .ac-avatar / .ac-name / .ac-mail / .ac-tags / .ac-actions / .ac-list / .ac-row / .ac-num / .ac-signout`、`.pv-form / .pv-sec / .pv-switch-row / .check-pill`、`.fb-toggles / .st-item*`；响应式 900px / 760px 两档；`.btn .ico` 13~15px、按钮文字统一包 `<span>` 保证图标与文字间距（含 settings / docs / account / provider / ui / app / models / users / logs / install）。
- 一并修复：图标包裹改造中 4 处字符串漏引号（`core/ui.js` ×2、`pages/docs.js`、`pages/settings.js`）导致模块解析失败、整页停在「加载中…」的问题。

#### 28.3 验证（后端重启后 + 无头 Chrome + CDP）
| 断言 | 结果 |
|---|---|
| 后端 `/admin/api/feedback` | 无 endpoint/URL；`enabled=true presence_enabled=true`，`device_code=RS-26C9-1818-7F78` |
| `/admin/api/provider` | `server=cloud_server=103.236.82.211`（主机名）；`recent` 最新「共享算力已连接（节点 qirly）」无 URL |
| `/admin/api/access` | `base_url=endpoint_url=v1_url={base_url}`；`curl_infer` 以 `curl -X POST {base_url}/ \` 开头 |
| `/admin/api/settings/boot` | `endpoint={host,source,updated_at,ok}`；HOST 描述不含 `127.0.0.1` |
| 页面文本脱敏（1440 / 1000 / 480，overview·usage·jobs·models·account·provider·docs 各 tab·settings 各 tab·logs·access） | 全部 `forbidden=[]`（无 `127.0.0.1 / 103.236 / http(s):// / :5005 / :8001`） |
| 复制注入 | `copy-endpoint` → `http://127.0.0.1:8001/` +「接口地址已复制」；`copy-access-curl`、`docs copy curl_infer` → `curl -X POST http://127.0.0.1:8001/ …` +「示例已复制」 |
| 检查更新 | settings 账号与反馈 `#stCheckUpdate` → toast「当前已是最新版本 v0.3.7」；mock 登录态账号中心主按钮为「检查更新」 |
| 自动上报开关 | 关闭 → `PUT /feedback enabled=false` 且 `/feedback` 返回 `false`；再开 → 恢复 `true` |
| 应用设置 tab | 不再出现 `AUTO_REPORT / ANON_PRESENCE` 字段 |
| 设备码复制 | toast「设备码已复制」 |
| 来源下拉 | `[]=全部来源, sync=同步调用, api=异步作业, community=社区任务` |
| 文档模式分段 | 4 个按钮（单步预测/多步搜索*/可行性评分/正向预测），切换后正文变化 `true` |
| 布局溢出（1440/1000/480 全页 + 登录态 mock 账号中心） | `doc=false`，`bad=[]`；`access@1000` 旧溢出（`.group 268>229`）已消除 |
| 控制台 / 运行时错误 | 0（第一轮、第二轮、mock 登录态三套脚本均 `[]`） |

验证脚本与临时截图位于 `scripts/tmp_cdp_verify.mjs`、`scripts/tmp_cdp_r9b.mjs`、`scripts/tmp_cdp_r9c.mjs` 与 `tmp/r9/`，验证后已清理。

---

### §29 第十轮：默认模型空闲卸载 · 懒加载/空闲卸载强绑定 · 共享算力节点令牌与主动轮询 · 结果用后丢弃与超时过期（v0.6.0 / 后端 0.3.8）

**需求原文**：「默认模型也要支持空闲卸载，如果开启的话，空闲卸载和懒加载应该绑定，空闲卸载必须开懒加载。然后共享算力是不是可以不使用key直接排队使用模型（或者使用自生产key），只有本地直连需要key，全部使用轮询机制吧，本地或者云端，暴漏的api是给本地使用的，共享算力是主动请求和主动上报结果，结果被使用后就应该丢弃，如果超过时间及时过期。上报已经在运行的模型和支持懒加载启动的模型。懒加载关闭又没模型就不能使用，直接报错。放通异步懒加载。」

#### 29.1 本地后端（`model-backend`，重启后生效；`VERSION="0.3.8"`）

- **默认模型参与空闲卸载**（`app/services/model_manager.py` `_idle_sweep`）：移除 `s.spec.key != self._default_model()` 排除；受害者条件 = `ready ∧ inflight==0 ∧ last_used_at 非空 ∧ now-last_used_at > idle_s`。另加防御：`lazy_load` 未开时直接 return（即使 `idle_unload_s>0` 也不卸载）。
  - 实测：`PUT /admin/api/settings {"idle_unload_s":12}`（自动带上 `lazy_load=true`）→ `POST /admin/api/models/pistachio/load` 就绪约 90s 后，约 16s 被自动卸载为 `unloaded`（默认模型 `pistachio` 同样参与）。
- **空闲卸载 ↔ 懒加载强绑定**（`app/services/runtime_config.py` `set()` + `app/api/routes/admin.py` `put_settings`）：
  - `idle_unload_s > 0` → 自动 `lazy_load=True`；`lazy_load=False` → `idle_unload_s` 归零；
  - 前端 `pages/models.js` 同步联动：关闭懒加载时 `#mdIdle` 归零并禁用 + hint 说明依赖关系；输入 `idle>0` 自动勾选 `#mdLazy`；`#mdIdleHint` 提示「空闲超过 N 秒后自动卸载（默认模型同样适用）」。
- **可用模型与懒加载语义**（`app/services/access.py`）：
  - 新增 `lazy_enabled() / lazy_models() / callable_models()`；`lazy_models()` = 懒加载开启 ∧ 已登记 ∩ 已安装 ∩ `can_run_idle` ∧ 当前未 ready ∧ **无 queued/running 作业**（避免同一模型重复排队/加载）；
  - `resolve_model()`：懒加载开启 → 请求已安装且可运行模型放通（执行前自动加载）；懒加载关闭 → 只允许 ready 模型，未启动模型 403 `MODEL_NOT_READY`；**没有任何可用模型时直接 503 `NO_READY_MODEL`**（文案区分「懒加载已关闭且当前没有已加载模型……请在管理后台加载模型或开启懒加载」/「懒加载已开启但没有已安装且可运行模型」）；`detail` 带 `available_models / lazy_models / lazy_load / assigned_model`；
  - `available_public()`（`GET /v1/models/available`）新增 `lazy_models / callable_models`，`details[].lazy_loadable=true/false`；`/admin/api/models` 新增 `lazy_models / lazy_load`；`/admin/api/docs` 新增 `lazy_load / idle_unload_s / available_models / lazy_models / callable_models`，`models[].lazy_loadable / can_run_idle`。
  - 实测：`lazy_load=false` 且全部 unloaded 时 `/v1/models/available` → `models:[], lazy_models:[], callable_models:[], details[].lazy_loadable=false`；同步 `action=infer` 与异步 `action=jobs` 均 `503 NO_READY_MODEL`；`PUT {"lazy_load":true}` 后 `lazy_models/callable_models=['uspto50k','pistachio','uspto_full','forward_pistachio']`。
- **放通异步懒加载**（`app/services/job_manager.py`）：
  - `submit()` 本地分支注释与行为：懒加载开启时 `resolve_model` 放通未启动但可运行模型，`_execute()` 里 `if not is_ready(model)` → `lazy_load` 为真则 `manager.load(model)` 等待就绪后执行；`feasibility`/`search(use_forward_filter)` 再 `ensure_forward_ready()`；
  - 占位顺序：先不加锁 acquire，作业进入 queued/running 后（对 `lazy_models()` 可见）加载完成再 `acquire`，`finally` 仅在 `acquired` 时 `release/touch`；避免加载期被空闲卸载或重复加载；
  - 新增 `_EXPECTED_FAIL_CODES`（`MODEL_NOT_READY / NO_READY_MODEL / FORWARD_NOT_READY / MODEL_BUSY / BAD_REQUEST / MISSING_* / UNKNOWN_MODEL …`）：属于用户/环境错误的失败只记 `warn`、不误报为服务故障；`_run_sync` 异常 detail 补 `lazy_models`。
  - 实测：`PUT {"lazy_load":true}` 后对 unloaded 的 `uspto50k` `POST /` `action=jobs` → `200 {ok:true, job_id, status:"queued"}`；作业触发「需加载模型（懒加载）」并拉起 worker 直至 ready（uspto50k 40.3s / pistachio 92.5s）；重复提交同模型（已有 queued/running 作业）按 `lazy_models()` 语义返回 403 并列出其余「可按需加载」模型。
- **共享算力节点上报运行中 / 可懒加载模型**（`app/services/provider_agent.py`）：
  - `registered_models()` = 登记（空则硬件推荐）∩ 已安装 ∩ `can_run_idle` ∩（`state=="ready"` 或 `lazy_load` 开启且 `state in (unloaded, failed, None)`）；
  - 新增 `running_models() / lazy_models()`（懒加载关闭时 `lazy_models=[]`）；`/admin/api/provider` 与 `registration_payload()/heartbeat_payload()` 新增 `running_models / lazy_load_models / lazy_load_enabled / registered_models / shared_models`；`models[]` 每项新增 `running / lazy_load` 布尔；
  - 令牌：`provider_token` 只能由云端登录流程自动签发（`nsk_` 账号托管 / 未登录 `nsk_anon_` 匿名算力），`put_settings` 忽略任何手动提交的 `provider_token`（记一条 warn 事件）；`public_settings()` 只返回 `provider_token_set` 布尔，不返回掩码；`/admin/api/provider` 返回 `provider_bound / provider_anonymous / provider_bound_mode`，不再返回 `provider_token_masked/server URL`；错误/连接记录经 `scrub_hosts()` 折叠为「后台服务」。
  - 实测：`/admin/api/provider` 加载后 `running_models=['pistachio']`、卸载后 `[]`；`lazy_load_models=['uspto_full','uspto50k']`（运行中模型不重复计入）；`lazy_load_enabled=true`；`online=true, provider_bound=true, provider_bound_mode="managed"`；当前登录态下真实节点仍连生产云（`103.236.82.211:5005` 仅在内部，不在 UI 展示）。
- **接口文档地址脱敏修复**（`app/services/api_docs.py` `get_docs`）：`build_docs("{base_url}", ...)` 不再传 `_base_url(request)`，`/admin/api/docs` 的 `base_url/endpoint_url/v1_url` 与全部 snippets 均为占位符；前端 `pages/docs.js` 展示为当前访问来源（`POST http://127.0.0.1:8001/` 胶囊）并在复制时注入，页面文本不含云端主机/端口。
- **前端其它**：`pages/provider.js` 新增 `.pv-model-split` 两行「运行中 / 可懒加载（或懒加载已关闭）」与「免本地 API Key / 用后丢弃 / 超时过期」说明；`pages/docs.js` 头部 pill 增加 `懒加载：开/关` 与 `空闲卸载 Ns`，`kv` 行新增「模型可用性 / 共享算力」；`core/ui.js` 模型表行显示「可懒加载」标记；`index.html` 资源版本 `v=0.6.0`；`app/config.py` `VERSION="0.3.8"`。

#### 29.2 云端后端（`backend`，真实 MySQL 验证；直接调用 service 层，未启动 3000/5005 HTTP 服务）

- **新增 `src/app/retrosyn/services/result.service.js`**（社区结果生命周期）：
  - `ttlMs()`：`RETROSIN_COMMUNITY_RESULT_TTL_S`（默认 3600s；`<=0` 不过期）；
  - `describe()/hasResult()/isSaved()/paramsOf()/finishedMs()/expireIfNeeded()/sweepExpiredResults()`；
  - 过期不新增 DB 列：用 `finishedAt + paramsJson.saveResult + resultJson 是否为空` 推断；`expireIfNeeded(row)` 仅对 `provider==='community'` 生效，过期时置 `resultJson=null`、写 `errorCode='RETROSIN_RESULT_EXPIRED'`、`rev+1` 并 save。
  - `sweepExpiredResults({batchSize})` 查 `provider:'community', status:'done', resultJson != null, finishedAt < cutoff`，**attributes 必须含 `provider/errorCode/errorText/paramsJson/rev`**（否则 `expireIfNeeded` 读不到 `provider` 提前返回）；单条失败不阻塞整批。
- **`src/app/retrosyn/services/job.service.js`**：
  - 新增 `parseMaybeJson / normalizeJsonFields / withResultState / cleanJob`：兼容 MySQL 把 Sequelize `JSON` 列建成 `longtext`（读回是字符串）—— `resultJson/paramsJson/progressJson` 输出前统一还原为对象；`cleanJob()` 列表/提交剔除 `resultJson` 并附 `resultState/resultExpired/resultExpiresAt/resultSaved`；
  - `get()`：社区作业先 `expireIfNeeded`；`deliverable = describe(row).state==='available' && row.resultJson != null`；**未显式保存**：本次响应返回 `resultJson`（`resultDiscarded=true`）并立刻落库清空 `resultJson=null`、`rev+1`，后续 `get` 返回 `resultState='none'`；**显式保存**（提交 `saveResult/save_result` 或 `POST /jobs/:id/save` `saveResult()`）：`resultDiscarded=false`、多次可读，但仍受 TTL 约束；
  - 非社区 `persist` 改用 `resultState.paramsOf(row).saveResult`（原 `row.paramsJson?.saveResult` 对字符串恒 false）；
  - `submit()` 社区分支 `row.paramsJson = { ...payload, saveResult }`（不再强制 `saveResult:true` —— 用完即弃是默认行为）；兼容 `save_result`；返回附 `withResultState`；
  - `saveResult()`：`parseMaybeJson(row.resultJson)` + `paramsOf(row)` 写入，返回归一化快照。
- **`src/app/retrosyn/services/provider.service.js`**：
  - 新增 `modelListsFromPayload(payload, fallback)`：汇总 `registered_models / shared_models / running_models / lazy_load_models / models`，并向后兼容旧节点（`models[].running/lazy_load`）；`shared_models` 并入运行中 + 可懒加载模型，`claim` 按 `shared_modelsOf(row)` 过滤 `params.model || params.params?.model`；
  - `register()`：**匿名节点**（`anonymous=true, owner_user_id=NULL`）可注册（旧版要求必须已有托管令牌），`deviceCode` 校验；`heartbeat()` 有模型字段时更新四类列表与 `lazy_load_enabled`；
  - `result()`：匿名/未绑定节点不计积分、不写 `creditLog`、不触发冷却；`writeLedger()` 匿名节点返回 `null`；
  - `claim()` 内顺带 `resultService.sweepExpiredResults({batchSize:50})`（领取路径惰性清理）；
  - `contribution()` 只统计 `anonymous:false` 的节点。
- **定时任务**：`src/app/retrosyn/scheduler/community-result-expire.js`（约定目录自动发现，导出 `{ run(_app, taskConfig) }`）；`src/framework/lifecycle/scheduler/index.js` `DEFAULT_CONFIG.tasks['retrosyn-community-result-expire'] = { enabled:true, intervalHours:1, batchSize:500 }`；实测 `run({}, {batchSize:10})` → `{scanned:0, cleared:0, ttlMs:3600000}`。
- **数据库迁移（out-of-band 已应用，未写 `sequelize_meta`）**：
  - `20261227000001-create-node-report`、`20261227000002-anonymous-node-presence`（`retrosyn_provider.anonymous` 列 + 放开 `owner_user_id NOT NULL` + 索引）、`20261227000003-device-code-and-dedupe`、`20261227000004-user-model-devices`；通过 `mod.up({ queryInterface, Sequelize })` 逐个执行均成功。迁移本身幂等，后续 `npm run migrate` 会再跑一遍并登记，无副作用。
- **云端前端**（`frontend`）：`src/api/retrosyn.ts` `JobRecord` 增加 `resultState/resultExpired/resultSaved/resultDiscarded/resultExpiresAt`；`RouteSearchPanel.vue` 与 `RouteDetailView.vue` 在 `status==='done' && resultExpired` 且无结果时提示「本次结果已超过保留时间并被清除，请重新搜索」；`vue-tsc -b` 通过。

#### 29.3 验证结果

| 断言 / 场景 | 结果 |
|---|---|
| `PUT settings {"idle_unload_s":30}` | 返回 `lazy_load=true, idle_unload_s=30`；`PUT {"lazy_load":false}` → `lazy_load=false, idle_unload_s=0`；`PUT {"idle_unload_s":12}` → 自动开懒加载 |
| 懒加载关 + 无 ready 模型 | `/v1/models/available` → `models=[] lazy_models=[] callable_models=[] details[].lazy_loadable=false`；同步/异步均 `503 NO_READY_MODEL`（文案含「懒加载已关闭且当前没有已加载」） |
| 懒加载开 | `/v1/models/available` → `lazy_models=callable_models=['uspto50k','pistachio','uspto_full','forward_pistachio']`；`action=jobs` 对 `uspto50k` → `200 queued`；作业命令「需加载模型（懒加载）」→ worker ready（uspto50k 40.3s / pistachio 92.5s） |
| pending 作业保护 | 同模型已有 queued/running 作业时不在 `lazy_models`，重复提交 403（列出其余可按需加载模型） |
| 默认模型空闲卸载 | `idle_unload_s=12` → `pistachio` ready 约 16s 后 `unloaded`（默认模型参与 ✓）；已恢复 `lazy_load=false / idle_unload_s=0` |
| `/admin/api/provider` | 加载后 `running_models=['pistachio']`、卸载后 `[]`；`lazy_load_models=['uspto_full','uspto50k']`、`lazy_load_enabled=true`；`provider_bound=true mode=managed`；无 URL/令牌掩码 |
| `/admin/api/docs` | `version=0.3.8`；`auth.note/auth.provider_note`、`available/lazy/callable_models`、`models[].lazy_loadable`；JSON 中 URL 数 0 |
| 云端 e2e（真实 MySQL，`scripts/_e2e/provider_result_e2e.mjs`） | **32/32 PASS**：register/heartbeat 保留并更新 `running_models/lazy_load_models/lazy_load_enabled`、`shared_models` 并入懒加载模型；claim 下发 `{smiles,model}`；result 落库；`list` 不含 `resultJson` 且 `resultState=available`；`get#1` 返回结果且 `resultDiscarded=true` 并清库、`get#2` `resultState=none`；`saveResult` 多次 `get` 仍可读（`resultSaved=true`）；过期 `get` `resultExpired=true`、清库、`errorCode=RETROSIN_RESULT_EXPIRED`；`sweep` `{scanned:2, cleared:2}` 对未读与已保存超期结果均清理；claim 可领 `uspto_full` 懒加载作业、不领不支持模型作业。测试后 `check_clean.mjs` 确认 `retrosyn_job/retrosyn_provider` 残留 0 条 |
| 云端调度任务 | `community-result-expire.js` 导出 `{run}`；`run({}, {batchSize:10})` → `{scanned:0, cleared:0, ttlMs:3600000}`；DEFAULT_CONFIG 已注册 |
| 云端前端类型检查 | `vue-tsc -b` exit 0 |
| 无头 Chrome + CDP（`data/_e2e/cdp_r10.mjs`，1440/1000/480） | **19/19 PASS**：未弹登录框；`#mdLazy/#mdIdle` 联动 4 项 + 提示含依赖关系；`#mdAvail` 列表含 `· 懒加载`；共享算力页 `.pv-model-split`「运行中 无 / 可懒加载 pistachio·uspto_full·uspto50k」+ 说明含 API Key/丢弃/过期；接口文档头部 pill `懒加载：开`、含「模型可用性 / 共享算力」、不含云端主机；模型清单 tab 显示懒加载标记；1440/1000/480 无横向溢出；运行时错误 0 |

**已知环境问题（非本轮改动引入）**：本地推理执行阶段 `loky.process_executor.TerminatedWorkerError`（栈顶 `core/retrochimera/inference/smiles_transformer.py:236 executor.map(canonicalize_smiles_clear_map, ...)`，`get_reusable_executor(max_workers=..., timeout=300)`；`data/logs/worker-uspto50k.log`、`worker-pistachio.log`），模型懒加载本身可拉到 ready，但子进程规范化阶段被终止；已就绪模型上直接同步 infer 同样 503 同错误。本轮未改动 `core/` 推理代码。

**取舍与说明**：
- 共享算力不用本地 API Key：节点凭云端签发/托管节点令牌（`nsk_…` 账号托管 / `nsk_anon_…` 匿名，拿到匿名令牌的节点不归属账号、不计积分），由节点主动轮询 `claim/heartbeat` 并主动上报 `progress/result/fail/release`；本地直连 `/v1` 仍按 `api_key_required` 强制 API Key。
- 「结果用后丢弃」默认开启（未勾选保存时首次读取即清库）；显式保存（`saveResult` / `POST /jobs/:id/save`）仍受 TTL 约束；TTL 默认 3600s，可用 `RETROSIN_COMMUNITY_RESULT_TTL_S` 调整（`<=0` 不过期）。
- 不新增 DB 列做过期标记，改用 `finishedAt + saveResult + resultJson` 推断；若后续需要精确过期时间或「已过期」独立状态，需补迁移。
- 云端 4 个迁移已实际应用到 MySQL 但未登记 `sequelize_meta`（幂等，可重跑）。
- 云端 HTTP 服务未启动（3000/5005），本轮云端验证直接走 service 层 + 真实 MySQL；本地 8001 运行中并已重启验证；本地配置恢复为会话初始 `lazy_load=false / idle_unload_s=0`。
- 验证脚本与临时数据 `data/_e2e/`、`scripts/_e2e/` 验证后已清理。

---

### §30 第十一轮：登录自动签发（404 静默降级）· 上报常开不可配 · 管理后台查看问题反馈 · 节点名系统分配 + 并发封顶 · 社区派单策略 · 设置去重与 ①②③④ 编号 · 内存与泄漏审查（v0.6.1 / 后端 0.3.9）

#### 30.1 需求（用户原文要点）

1. 账号页黄色报错条 `Route POST:/api/retrosyn/v1/my-devices/register not found` 处理掉；「节点 ID：尚未自动签发」→ 登录即自动签发好。
2. 「自动上报异常」「匿名存在上报」两开关默认开启、不给配置（不可关闭）。
3. 问题反馈要在管理后台（`C:/Users/22701/Desktop/nodeServers/scaffold` 的应用管理 → 具体应用 → 自己的设置页）可查看。
4. 节点名称撤销自定义（系统分配）；社区任务并发设上限，防止有人接特别多不执行耽误时间。
5. 只给派 `pistachio` 运行中模型；懒加载模型轻易不派任务（除非无算力可用）；正向模型要注册；社区任务领到其他模型先查内存够不够、起不来怎么办；跑完没有同模型后续任务要卸载防占用。
6. 「共享的模型」与「本机可调用模型」白名单设置重复 → 去重，不要这种重复配置。
7. 模型服务配置区 ①②③④ 编号圆圈 UI 重做。
8. 确保没有额外的内存占用和内存泄漏。

#### 30.2 本地后端（`E:/retrosyn/model-backend`，`VERSION="0.3.9"`，`index.html` 资源 `?v=0.6.1`）

- **404 静默降级 / 登录自动签发**（`app/services/cloud_sync.py`）：新增 `_is_missing_route(code, body)`（code==404 且 message 含 `not found`）；`ensure_node_token` / `register_local_device` / `sync_now` 的 `/my-devices*` 遇旧云端 404 不再写入 `cloud:last_error`（旧云端未部署 `/my-devices`、`/node/*`，必须静默兼容，不靠改云端消除当前 404）；`adopt_tokens`（登录）无论是否开启共享都登记设备并签发节点 ID；`_once()` 每 60s 调 `ensure_signed_in_node()`；`put_settings` 已登录时补签。账号页文案改为「登录后自动签发 / 签发中…」。
- **上报常开不可配**（`app/services/diagnostics.py`）：`enabled()/presence_enabled()` 恒 `True`，`set_enabled/set_presence_enabled` 为空操作，`status()` 增 `locked: True`；`report_feedback` 不受开关限制；设置页移除两开关，仅展示「已开启 / 系统固定不可关闭」。
- **node_name 只读 + 并发封顶**（`app/services/runtime_config.py`、`app/api/routes/admin.py`）：`node_name` 从 `EDITABLE` 移出、`get("node_name")` 恒返回 `system_node_name()`（主机名）；`put_settings` 先过滤 `node_name`（兼容旧前端提交，记 info 日志但不报未知项，也不接受自定义）；`provider_max_concurrency` 在 `_validate_setting` 之前先收敛 `max(1, min(PROVIDER_MAX_CONCURRENCY_CAP=2, n))`（提交 4 返回 ok 且生效值为 2，不再 400）；`_SCHEMA_META["node_name"]` 标 `readonly: True`、并发 desc 改为「1 ~ 2」。
- **派单策略与模型列表**（`app/services/provider_agent.py`）：新增 `_model_lists()`（2s TTL 缓存，`reload()` 清空；候选 = 后台 `provider_models`（空则 `hardware.recommendations().recommended_models`）+ 强制追加 `catalog.FORWARD_MODEL.key`，解决「正向模型为什么没有注册」）；`registered/running/lazy` 统一由此产出；`registration_payload()`/`snapshot()`/`_claim_loop` 复用；`claim` 请求带 `models / running_models / lazy_load_models / max_wait_s`。
- **失败码分类对齐云端重试语义**：`_RETRIable_CODES`（`WORKER_UNAVAILABLE/MODEL_LOAD_FAILED/MODEL_NOT_READY/MODEL_NOT_REGISTERED/MODEL_BUSY/MAX_RESIDENT/INSUFFICIENT_MEMORY/WORKER_BAD_RESPONSE/WORKER_OOM/DEVICE_ERROR/INFER_TIMEOUT`）与 `_DETERMINISTIC_CODES`（`BAD_REQUEST/INVALID_TASK/INVALID_SMILES/RESTRICTED/UNKNOWN_MODEL/MODEL_KIND_MISMATCH`）；`_handle_claim` 失败分支透传 `error_code/retriable`；`_failure_payload` 将本地码映射为云端 `RETROSIN_*` 码（`INSUFFICIENT_MEMORY→RETROSIN_INSUFFICIENT_MEMORY` 等）。
- **社区任务资源与卸载**（`app/services/job_manager.py`、`model_manager.py`、`hardware.py`）：`submit` 社区分支先校验模型可运行性；`_execute` 加载前 `hardware.assert_can_load`（不足抛 503 `INSUFFICIENT_MEMORY`）并按社区来源透传失败码；`finally` 调 `_maybe_unload_after_community`（跑完后无同模型后续任务则卸载防占用）；`load` 前 `_evict_if_needed` + `_guard_resources`（`memory_guard` 余量）。
- **内存 / 泄漏审查**：`JobManager.prune()` 对 `community` 已完成作业按「早于今日零点」或「超出 `COMMUNITY_KEEP_MAX=200`」回收，并把 `_ModelQueue.purge(job)` 移出 `self._lock`（避免与 `_cond` 锁顺序问题）；新增 `_comm_day/_comm_stats` 计数代替扫描对象，`community_stats_today()` 纳入 queued/running 的 pending；`diagnostics._recent` 节流表 256/512 上限淘汰；`diagnostics.flush_pending` 遇旧云端 404（`_post_to` 识别 `HTTPError` → `reason="unsupported"`）直接 `unlink()` 待发文件，避免无限重试占磁盘；`cloud_sync._once` 每 60s 调 `flush_pending(limit=3)`；`provider_agent._model_lists()` 2s 缓存避免心跳/claim/snapshot 反复跑 `hardware.recommendations()`。
- **设置去重与 ①②③④ UI**（`app/admin_ui/pages/models.js`、`admin.css`）：删除整块 `localModelsHtml` 与白名单 UI/事件（`data-localmodel`、`data-wl-add`、`cfgState.local_models`、`savedSummaryHtml` 白名单片段、`syncLazyIdleUi` 旧文案）；编号改 `.cfg-step-no`（22px 主色实心圆、白色 600 字重、tabular-nums、阴影），1/2/3/4 全部使用；`.cfg-func-head` gap 10px；新增 `.pv-field-value`；清理「白名单」残留文案。
- **版本**：`app/config.py VERSION="0.3.9"`；`app/admin_ui/index.html` CSS 与 `core/app.js` 查询串 `?v=0.6.0 → ?v=0.6.1`（无缓存刷新）。

#### 30.3 云端后端（`E:/retrosyn/backend`，**未部署，生产 5005 仍旧版本**）

- `src/app/retrosyn/services/provider.service.js`：新增 `MAX_CONCURRENCY_CAP = 2`；`claim` 节点并发判定 `active >= min(2, maxConcurrency)` → `NODE_BUSY`；候选查询按创建时间倒序取 60 条后 `reverse()`；排序改为「运行中模型任务优先（`running_models` 含 wanted 或未指定模型）」，懒加载任务仅兜底且需 `hasOnlineRunningModel(excludeProviderId, modelKey)` 为 false（新增导出函数，排除自己，遍历在线共享且心跳新鲜的节点 `modelsJson.running_models`）；`RETRIABLE_ERROR_CODES` 追加 `RETROSIN_INSUFFICIENT_MEMORY / RETROSIN_MODEL_LOAD_FAILED / MODEL_LOAD_FAILED / INSUFFICIENT_MEMORY / WORKER_OOM / WORKER_UNAVAILABLE`，`isRetriableFailure` 确定性列表移除 `MODEL_NOT_READY`。
- `src/api/retrosyn/v1/contribution.js`：`PATCH /provider-nodes/:id` 的 `maxConcurrency` 收敛 `Math.max(1, Math.min(2, n))`；`POST /provider-nodes` 的 `name` 加注释（兼容旧客户端默认名）。
- `src/app/retrosyn/services/device.service.js`：`updateDevice` 的 `maxConcurrency` 收敛到 `providerService.MAX_CONCURRENCY_CAP`。
- `src/api/retrosyn/v1/node-report.js`：新增 `EXTRA_KEYS = ['source','node_name','model','model_state','job_kind','page']` 与 `sanitizeExtras()`（白名单、单值 ≤200）；`safeDiagnostics` 落库 `extras`，`GET /node/reports` 返回 `extras`。
- **新增** `src/api/admin/v1/retrosyn-feedback.js`：`GET /api/admin/v1/retrosyn/feedback`（`kind` 可逗号多选 feedback/error/crash、`device_code` LIKE/精确、`keyword` message LIKE、`limit ≤100`、`offset`；返回 `item/total/limit/offset/counts{feedback,error,crash}/generated_at`）与 `GET /api/admin/v1/retrosyn/feedback/:id`；权限 `hasRetrosynAdminRead`（`getPermissions(userId,'retrosyn')` + `isWildcardMatch` 判 `retrosyn:admin:read`，deny 优先）；只读，不返回 `ip_hash`；错误用 `reply.result.badRequest/notFound`，`withFail` 包裹。

#### 30.4 通用管理后台（`C:/Users/22701/Desktop/nodeServers/scaffold`）

- `app-panels/retrosyn/api.ts`：新增 `RetrosynFeedbackItem/RetrosynFeedbackList` 类型与 `fetchRetrosynFeedback({kind, deviceCode, keyword, limit, offset})` → `GET ${BASE}/feedback`。
- `app-panels/retrosyn/Console.vue`：`SECTIONS` 新增 `{ key: 'feedback', label: '问题反馈' }`；新增 `loadFeedback()`（进入/切到该分区自动加载，30s 刷新已含）、筛选分段（问题反馈/异常/崩溃/全部 带计数）、设备码（支持前几位）与关键词搜索、表格（时间/类型/内容含 `extras.source`、`node_name`/设备码/版本+平台/展开）、展开行（堆栈 `<pre class="rs-pre">`、最近错误列表、附加信息 kv）；样式 `.rs-seg/.rs-feedback-filters/.rs-feedback-detail/.rs-detail-*/.rs-detail-kv/.rs-small`。

#### 30.5 验证结果

| 断言 / 场景 | 结果 |
|---|---|
| 本地重启后 `/v1/health` | `version 0.3.9`、`status ok` |
| `PUT /admin/api/settings {"node_name":"hack-name","provider_max_concurrency":4}` | `ok:true`，`changed:["provider_max_concurrency"]`，生效 `2`，`node_name` 仍 `qirly`（主机名） |
| `GET /admin/api/settings` | `settings.node_name="qirly"`、`provider_max_concurrency=2`、`provider_enabled=true`、`schema.node_name.readonly=true`、`hostname="QIRLY"` |
| `GET /admin/api/cloud/status` | `logged_in:true`、`node_public_id="prv_a5795da7a4114db2"`、`node_name="qirly"`、`provider_bound:true`、`last_error:""`、`my_devices:[]`（报错条消失、节点 ID 已签发） |
| `GET /admin/api/feedback` 与 `PUT {"enabled":false,"presence_enabled":false}` | 两次均 `enabled:true/presence_enabled:true/locked:true`；`pending:0`、`device_code:"RS-26C9-1818-7F78"`、`version:"0.3.9"` |
| `data/reports/` 待发队列 | 旧云端 404 触发 `unsupported` → `unlink()`，现已清空（此前 6 条 → 0 条） |
| 无头 Chrome + CDP（1440/1000，`?page=` 逐页） | **全部通过**：账号页无 `Route POST|not found|尚未自动签发` 文案、显示 `prv_…` 节点 ID、已登录；系统设置「账号与反馈」标签有「自动上报/已开启/系统固定不可关闭」文案、`checkbox` 数 `0`、无横向溢出（1440/1000 均 0px）；算力共享页 `#cfgNodeName` 不存在、显示「节点名称 系统分配 qirly 由系统统一分配（主机名），不支持自定义」+「社区任务并发上限 上限 2」；模型页无「白名单」字样、`.cfg-step-no` = `["1","2","3","4"]`、计算样式 `22×22 / border-radius 50% / 主色 rgb(79,110,247) / #fff`；运行时异常与 console error 数 `0` |
| 本地静态检查 | `python -m compileall -q app` 通过；`node --check` 覆盖 `models.js`、`core/app.js` 通过 |
| 云端静态检查 | `provider.service.js`、`contribution.js`、`device.service.js`、`node-report.js`、`retrosyn-feedback.js` `node --check` 全通过 |
| scaffold 静态检查 | `npx vue-tsc --noEmit` exit 0；`check:sfc / check:color / check:table / check:tokens / check:accent / check:styles` 全通过 |

#### 30.6 说明与遗留

- **旧云端兼容**：生产 `http://103.236.82.211:5005` 仍是旧版本（无 `/my-devices*`、`/node/*`），本轮本地对该类 404 全部静默降级（`_is_missing_route`、`flush_pending` 的 `unsupported` 丢弃），控制台不再出现黄色报错条；待 `E:/retrosyn/backend` 部署后 `my-devices` 登记、`node/report` 上报、`/admin/v1/retrosyn/feedback` 查看才完整生效。
- **云端未运行时验证**：本轮未启动 3000/5005 HTTP 服务，`claim` 新派单策略与 `/admin/v1/retrosyn/feedback` 以静态检查 + 代码走查为准；下一轮部署时需用真实 MySQL 回归一次 `claim` 优先级（运行中优先、懒加载需 `hasOnlineRunningModel=false`）与反馈列表。
- **未改动既有推理链路**：`core/` 下 `TerminatedWorkerError`（loky 子进程）问题属上一轮已知环境问题，本轮未触碰；模型懒加载/卸载逻辑保持上一轮语义。
- **验证脚本已清理**：`data/_e2e/cdp_r11.mjs`、`cdp_r11b.mjs` 用完即删。

### §31 新版本醒目提示 + 一键更新（顶栏横幅 / 顶栏高亮按钮 / 侧栏角标）· 更新进度同步到横幅（v0.6.4 / 后端 0.3.12）

#### 31.1 需求（用户原文要点）

> 有新版本的时候在哪里提示比较明显，点击可以进行更新，帮我开发

此前（v0.6.3）只有：顶栏一个小的 `#btnUpdate` 蓝色胶囊（文案「新版 0.3.11」，仅存在新版且未被忽略时显示）、同一会话首次进页面自动弹一次 `showUpdateModal`、每 60s 轮询 `/admin/api/update/notify`。用户希望**更醒目**，且**点击即可更新**。

#### 31.2 改动（`app/admin_ui/`，版本 `?v=0.6.3 → ?v=0.6.4`；随后端 `0.3.12` 发版生效）

- **`index.html`**
  - `.top-sticky` 内、`#cloudNotice` 之前新增 `<div id="updateNotice" class="update-notice hidden" role="status" aria-live="polite"></div>`（与未登录提醒同层：紧贴顶栏下方、随页面滚动吸顶）。
  - 顶栏 `#btnUpdate` 补上 `<span>` 包住文案（便于只更新文字不改图标）。
  - 侧栏版本行加 `<span id="brandNew" class="brand-new hidden" role="status" title="发现新版本，点击查看">有新版本</span>`；静态默认版本号 `0.3.9 → 0.3.12`（运行时仍由 `whoami.version` 覆盖）。
  - CSS/入口查询串 `?v=0.6.3 → ?v=0.6.4`。
- **`core/update.js`**（核心）
  - 新增横幅渲染 `renderUpdateNotice(info)`：图标 + 「发现新版本 vX.Y.Z」+「当前 v…」+（强制时）「强制更新」标签 + 发布时间 + 更新说明单行摘要（`oneLine` 截断 90 字）+ 右侧按钮 **立即更新**（`data-up="apply"`）/ **查看详情**（`detail`）/ **忽略此版本**（`ignore`，强制更新时隐藏）+ 右上角关闭（强制更新时隐藏）。
  - **点击「立即更新」**直接 `showUpdateModal(info)` + `startApply()`：弹窗展示更新说明并立即开始后台下载，无需再点一次。
  - 横幅内嵌进度 `renderNoticeProgress(state)`：更新中显示「下载更新包 / 备份并替换文件 · vX · %」+ `.bar-track/.bar-fill` 进度条 + **终止更新**（`data-up="cancel"`）；弹窗关掉（点 × 或「后台进行中」）后进度继续在横幅显示，可随时终止；失败/取消后显示「查看详情 / 回退到上一版本」；完成后显示「刷新页面」。
  - 更新进行中横幅右上角 × 为「收起进度」（`noticeCollapsed`，后台继续更新，顶栏按钮变 `is-busy`「正在后台更新」）；未在更新时点 × 视为忽略该版本（写入 `rs_admin_update_dismissed`，同版本不再打扰，顶栏按钮隐藏；与弹窗「忽略此版本」语义一致）。
  - 顶栏 `#btnUpdate` 有新版时加 `is-new` 类（高饱和红底 `#e8452c` 白字 + 光圈）、文案变「⬇ 新版 0.3.11」；侧栏版本号变橙并显示「有新版本」红点角标。点顶栏按钮仍走 `checkUpdate(true) → showUpdateModal`。
  - `applyInfo(info, force)` 统一驱动横幅/按钮/角标/首次弹窗：`update_available=false` 全部隐藏；忽略后横幅与角标隐藏、按钮隐藏；**强制更新（`force=true`）忽略本地忽略记录，始终显示横幅且无关闭/忽略**；更新进行中（`updating=true`）不再被 `applyInfo` 覆盖进度。
  - 事件委托 `bindUpdateNotice()` 挂在 `document` 上（`#updateNotice [data-up]`），`initUpdateNotice()` 在 `app.js boot()` 里调用。
  - `startApply()` 记录 `modalOpen`；`pollUpdate({ modalOpen })` 仅在弹窗开着时渲染 `#upProgress`，横幅始终同步进度；`cancelApply()` 同样两处同步。
  - 轮询 `pollUpdate` 对 `status==='idle'` 做保护（连续 3 次 idle 退出，避免误轮询）。
- **`core/app.js`**：`boot()` 里 `initUpdateNotice()`；侧栏 `#brandNew` 点击 → `checkUpdate(true) → showUpdateModal`。
- **`admin.css`**
  - `#btnUpdate.is-new`（红底 CTA + 3px 光圈，hover 加深）、`#btnUpdate.is-busy`（蓝底）。
  - `.update-notice` 系列样式（浅蓝渐变底 `#eef3ff→#e6edff`、`#c6d4fb` 边框、蓝色图标方块 `.up-notice-ico` 带 `updatePulse` 呼吸动画、`.up-tag` 标签、`.up-tag.force` 红底、`.up-notice-close`、失败态 `.up-notice-prog.failed` 进度条转红、完成态 `.done` 转绿）。
  - 响应式：`syncUpdateNoticeLayout()` 按 `.main` 实际宽度 `< 880px` 切 `.update-notice.is-stacked` 单列（与未登录提醒同一阈值、ResizeObserver + resize），并为不支持容器查询的旧内核加 `@supports not (container-type: inline-size) @media (max-width: 969px)` 兜底；`≤560px` 时按钮字号 11px、隐藏按钮图标、顶栏 `#btnUpdate` 文案省略号截断。
  - `@media (prefers-reduced-motion: reduce)` 关闭 `brand-new / up-notice-ico` 动画。
  - `.brand-new` 角标（10px 红底胶囊，「有新版本」）+ `#brandVersion.has-new` 橙色。

#### 31.3 验证（本地服务 **0.3.10**，endpoint.json 最新 **0.3.11**，真实 `update_available:true`；无头 Chrome CDP）

| 场景 | 结果 |
|---|---|
| 1440 桌面首屏 | 横幅可见：`发现新版本 v0.3.11 · 当前 v0.3.10 · 发布时间 · 更新说明` + `立即更新 / 查看详情 / 忽略此版本`；顶栏按钮 `is-new` 红底 `rgb(232,69,44)` 文案「新版 0.3.11」；侧栏「有新版本」角标可见；首次弹窗同时打开；`scrollWidth 1418 ≤ innerWidth 1424` |
| 1000 / 760 / 520 宽度 | 均切 `.is-stacked` 单列（主区 `786 / 698 / 458px`），无横向溢出（`scrollWidth ≤ innerWidth`），说明不溢出，按钮等宽一行（≤560px 收字号去图标） |
| 点「立即更新」（mock `/update/*`，不触碰真实更新） | 弹窗打开 + 立即 `POST /update/apply`；1.2s 后弹窗与横幅同时显示进度（`22%` 以下载文案），横幅进度条宽度随进度增长 |
| 点弹窗 × 关闭（后台进行中） | 弹窗隐藏，横幅继续显示「备份并替换文件 · v0.3.11 85%」+ 进度条 +「终止更新」，可继续点 |
| 更新完成 | 横幅变为「更新完成 · v0.3.11 100% · 刷新页面」 |
| 点「忽略此版本」 | 横幅/角标/顶栏按钮隐藏，`localStorage.rs_admin_update_dismissed='0.3.11'`，toast「已忽略 v0.3.11，仍可通过顶栏「检查更新」查看」；刷新后仍隐藏、不弹窗 |
| 强制更新（mock `force:true`，且已有 dismissed 记录） | 横幅仍显示、带「强制更新」红标与「立即更新（必须）」，无关闭/忽略按钮；弹窗无「忽略此版本」 |
| 从弹窗启动更新 → 关闭弹窗 → 横幅点「终止更新」 | `POST /update/cancel`，横幅变「已终止更新 · v0.3.11 0%」+「查看详情 / 回退到上一版本」 |
| 切换 概览/系统设置/账号/模型/安装/日志 | 横幅始终可见（sticky 于 `.top-sticky`），`stacked:false` 正确，console/runtime 异常 `0` |

验证截图与 CDP 脚本（`/tmp/cdp_*.py`、`C:/.../Temp/rs_cdp_profile_update*`、`.tmp/update_*.png`）用完即删。

#### 31.4 说明

- 发版：本次仅改 `model-backend/app/admin_ui/`（4 文件），`app/config.py VERSION` 未改（仍 `0.3.11`）；按发版确认制，**先与用户确认版本号**（如 `v0.3.12`）后再走 `docs/retrosyn/22-release-and-deploy.md` §1 流程（VERSION/README、`build-portable.py --zip`、GitHub Release、`update-endpoint.py --release-sha256`）。
- 不发版时本地已以 `?v=0.6.4` 生效（`/admin/assets` no-store）；已发布的 0.3.11 zip 内仍为旧 UI。

### §32 独立更新页（全屏覆盖层：版本对比 / 元信息 / 分类胶囊 / 可折叠更新说明 / 固定底栏）（管理后台 v0.6.5）

#### 32.1 需求（用户原文要点）

> @image#1 实现这样的更新页。

截图（Argus 0.10.1 风格）：顶部深色圆角图标 + 大标题 + 副标题；「当前版本 → 新版本」对比卡（新版本浅蓝底蓝边高亮）；元信息行（包大小 · 签名校验通过 · 来自 GitHub）；带圆点+计数的分类胶囊（新功能/修复/性能/破坏性变更/升级提示/设备适配）与「展开所有」；浅灰更新说明卡（vX + 「新版本」蓝标 + 日期 + 「N 项更改」；引导段落；分节胶囊 + 白底双列条目卡）；底部白色固定操作栏（左「↗ 在 GitHub 上查看」；右主按钮「立即更新」+ 次按钮「稍后」）。

#### 32.2 改动（`app/admin_ui/`，`?v=0.6.4 → ?v=0.6.5`；后端 `self_update.py` / `scripts/update-endpoint.py` 补 `size` 字段）

- **`index.html`**
  - SVG sprite 新增 `i-external`（外链）、`i-chevron`（折叠箭头）。
  - `<div id="toast">` 之前新增 `<div id="updatePage" class="update-page hidden" role="dialog" aria-modal="true" aria-labelledby="upTitle"></div>`；CSS/入口查询串 `?v=0.6.5`。
- **`core/update.js`（整体重写，保留既有横幅/顶栏/角标/进度/忽略/强制更新语义）**
  - **不再用 `openModal` 小弹窗**。新增 `renderPage()` 全量渲染 `#updatePage`：
    - `up-head`：`.up-logo`（RS 深色圆角方块）+ `.up-title`「RetroSyn 模型服务 {latest} 已就绪」（完成态「已更新」、回退态「已回退」）+ `.up-sub`「稳定版 · {yyyy-mm-dd HH:MM} 发布」（无更新时「已是最新版本」）。
    - `up-vers`：当前版本 / 箭头 / 新版本（`.up-ver-new` 浅蓝底蓝边；强制更新 `.force` 转红，label 带「· 强制更新」）；无更新时 `.one` 只显示当前版本。
    - `pageMetaHtml`：`.up-meta-row` 依次 包大小（`sizeText(info.size)`，兼容字节数或 `13.6 MB` 文本）· `✓ 签名校验通过`（`sha256` 存在时绿色 `.ok`）· `来自 GitHub`（`hostLabel(download_url)`，GitHub / RetroSyn / 其他域名）· 离线缓存（`offline`）；项间 `.up-meta-sep` 圆点。
    - `notesHtml` + `parseNotes(raw)`：**支持 3 种更新说明** —— ① JSON 结构化 `{summary, sections:[{type,title,items:[{title,text}|string]}]}`；② Markdown（`#` 标题分节、`-/*/+/1.` 条目、续行拼接、`**粗体**`）；③ 无结构纯文本（空行分段 / 「小节：条目1；条目2」可自动识别分节）。结构化：`.up-chips-row` 分类胶囊（颜色/底色 `TYPE_META`：feat 绿、fix 蓝、perf 橙、breaking 红、upgrade 紫、compat 灰）+「展开所有/收起」；`.up-notes` 默认折叠（点头部 `data-up="notes"` 展开），头部含 chevron、`v{latest}`、`新版本` 蓝标、日期、`N 项更改`；正文引导段落 `.up-notes-leading` + `.up-sec[data-sec]`（小节胶囊 + 计数 + 双列白卡 `.up-item`，`标题：正文` 自动拆 `.up-item-title/.up-item-text`）。点分类胶囊：展开并滚动到对应分节（`pendingScrollSec`）。纯文本：`.up-notes.open` 直接展开，`.up-plain.clamped` 4 行截断 + 「展开全文/收起」（内容未超出 4 行时按钮自动隐藏）。全部输出走 `esc()` + `inlineBold`，不接受任意 HTML。
    - `pageStatusNote`：完成 `已更新到 vX，重启服务后生效`（绿）/ 回退（绿）/ 失败·终止（红，`st.message`）/ 进行中 `.up-status-prog`（阶段文案 + `%` + `.bar-track.up-bar > .bar-fill.pNN` + 说明）/ 强制更新提示（橙）/ 无法自动更新（灰）。
    - `pageActions` 底栏：左 `在 GitHub 上查看`（`isGithubRelease(download_url)` 否则「打开下载地址」）；主按钮随阶段切换 `立即更新`（强制「立即更新（必须）」）/ `终止更新`（`can_cancel`）/ `立即刷新页面`（完成·回退）/ `重新更新`（失败且可更新）+ `回退到上一版本`（失败且有备份）+ `清理残留`（失败且有 `residual_files`）；次按钮 `稍后`（强制时 `关闭`）或 `后台进行`/`关闭`。
  - **语义（与 §31 对齐）**：`showUpdatePage(info)` 为新导出，`showUpdateModal` 保留为别名（`app.js/account.js/settings.js` 无需改动）；首次进页面自动打开更新页（每会话一次，忽略后不再弹）；**「稍后/关闭」只关本次更新页、不写 `rs_admin_update_dismissed`**（下次进入/刷新仍自动提示），只有横幅关闭/忽略才写该键；强制更新不渲染「稍后」、Escape 不关闭；横幅仍保留（立即更新/查看详情/忽略此版本/关闭、进度条同步）；`cancelApply`/失败/`rollback`/`cleanup` 均把状态回写 `pageState` 并同步重绘更新页与横幅。
  - 事件：`document` 委托 `#updatePage [data-up]` → `pageAction()`（`apply/cancel/rollback/cleanup/reload/later/close/notes/plain-toggle/filter`）；`keydown Escape` 非强制时关闭。
  - 横幅摘要改为 `notesSummary(info)`：结构化 JSON 说明时显示「新功能 7 项 · 修复 2 项 …」而不是 JSON 原始串。
  - 渲染后：`#updatePage` 去 `.hidden`、`body.up-locked`（`overflow:hidden`）；`window.scrollTo(0,0)` 后滚动定位到 `pendingScrollSec`。
  - `__updateInternals` 仍导出调试入口。
- **`admin.css`**：新增「独立更新页」区块（约 140 行）：`body.up-locked`；`.update-page{position:fixed;inset:0;z-index:70}`（高于顶栏 5 / modal 50，低于 toast 80 / gate 90）；`.up-page/.up-scroll/.up-inner`（`max-width:800px` 居中、`padding:26px 24px 28px`）；`.up-head/.up-logo(44px #1f2329)/.up-title(20px 600)/.up-sub`；`.up-vers`（`1fr auto 1fr`）、`.up-ver-box`（白底描边圆角 12）、`.up-ver-new`（`#e6edf5` 底 + `#9db5f6` 边 + 蓝字）、`.force` 红；`.up-meta*`；`.up-chips-row/.up-chip(.off/.up-chip-sm/.up-chip-dot/.up-chip-n)/.up-chips-all`；`.up-notes`（`#f7f7f8`、圆角 12）、`.up-notes-head`、`.up-notes-tag`（`var(--primary-2)`/`var(--primary)`）、`.up-notes-date/.up-notes-count`、`.up-notes-body`（默认 `display:none`，`.open` 显示）、`.up-notes-leading`；`.up-sec*`（分节分隔线、`.up-sec-items` 双列 `repeat(2,minmax(0,1fr))` 白卡 `.up-item`）；`.up-plain(.clamped)`、`.up-plain-more`；`.up-status`（ok/err/warn/muted）、`.up-status-prog/.up-bar-row/.up-bar-msg`、`.up-status-alone`、`.up-foot-note`；`.up-foot`（白底、`border-top`、`padding:12px max(24px, calc((100% - 800px)/2 + 24px))` 使内容与正文左右对齐、`env(safe-area-inset-bottom)` 适配）、`.up-gh-link`（无底色文字链接、图标左缘与正文对齐）、`.up-actions-main{margin-left:auto}`、`.up-actions-side`；响应式 `≤760px`（padding 收窄、`.up-sec-items` 单列、标题 18px、ver-box 缩小）、`≤560px`（版本/箭头更紧凑、说明头换行、底栏换行、`在 GitHub 上查看` 独占一行、主按钮均分整行）；`prefers-reduced-motion` 去过渡。
- **`core/app.js`**：`#btnUpdate` 点击逻辑不变（有新版 `showUpdateModal(info)` 等价打开更新页，无新版 toast）。
- **后端（Task #32）**：`app/services/self_update.py`
  - `release_info()` / `check_info()` 透传 `size`（`rel.get("size") or ""`）；`_check_state` 增 `size`。
  - `_state` 默认增 `launcher_managed: False`；`status()` 中 `st["launcher_managed"] = bool(st.get("launcher_managed")) or os.environ.get("RETROSIN_LAUNCHER") == "1"`（未设启动器标记时不再缺字段，前端进度态可稳定判断）。
  - `scripts/update-endpoint.py`：新增 `--release-size`（可选，写入 `release.size`，留空沿用旧值或空串）。

#### 32.3 验证（本地服务 0.3.12 已运行；CDP mock `/admin/api/update/*`；`http://127.0.0.1:8001/admin/`）

| 场景 | 结果 |
|---|---|
| 首次进入（结构化 JSON notes + size 14562304 + sha256 + GitHub 地址） | 自动打开 `#updatePage`：标题「RetroSyn 模型服务 0.3.12 已就绪」、副标题「稳定版 · 2026-12-31 13:44 发布」；版本对比两卡各 356×69px；元信息 `13.9 MB · 签名校验通过 · 来自 GitHub`；6 个分类胶囊（`新功能 7 / 修复 2 / 性能 1 / 破坏性变更 1 / 升级提示 1 / 设备适配 1`）+「展开所有」；折叠说明卡 `v0.3.12 新版本 2026-12-31 13 项更改`；底栏 `在 GitHub 上查看 / 立即更新 / 稍后`；1440 宽无横向溢出（`scrollWidth=1440`） |
| 展开说明 / 点分类胶囊 | 点头部 `open=true`（内容高 1389 > 视口 841，内部滚动）；点「性能」胶囊自动展开并滚动到 `data-sec="perf"` 分节（`scrollTop 548`） |
| 底栏对齐 | 链接图标左缘 345 ≈ 正文左 315 + 24 内边距；右按钮右缘 1096 = 正文右 1115 − 24（±1） |
| 纯文本 notes（现有 endpoint.json 形态） | 回退为「v0.3.12 更新说明」浅灰卡（无胶囊）；`.up-plain.clamped` 4 行截断（`h=91 < sh=228`）+「展开全文」→ 点后 `h=228` 按钮变「收起」；内容不足 4 行时按钮自动隐藏 |
| 1000 / 760 / 520 宽度（结构化展开 / 纯文本） | 全部无横向溢出（`scrollWidth == innerWidth`）；760 以下条目单列、520 以下底栏「在 GitHub 上查看」独占一行、主按钮整行均分 |
| 强制更新（`force:true`） | 新版本卡转红并标「新版本 · 强制更新」+ 橙色提示条；底栏 `在 GitHub 上查看 / 立即更新（必须） / 关闭`（无「稍后」） |
| 点「立即更新」→ downloading 22% → applying 85% → applied 100% | 进度卡「下载更新包 22% / 正在下载更新包 3.1 / 13.9 MB」+ 进度条 `p30`；底栏 `终止更新 / 后台进行`；完成后标题「… 已更新」+ 绿色「已更新到 v0.3.12，重启服务后生效。」+ 底栏 `立即刷新页面 / 关闭` |
| 失败态（`failed` + `has_backup` + `residual_files`） | 红色错误条「替换文件失败：文件被占用（app/core/x.py）」+ 底栏 `重新更新 / 回退到上一版本 / 清理残留 / 关闭`；点「清理残留」→ toast「已清理残留文件」、按钮消失、错误条变「已清理残留文件：tmp.zip」；点「回退到上一版本」→ 标题「… 已回退」+ 绿色回退提示 + `立即刷新页面 / 关闭` |
| 「稍后」 | 关闭更新页、解除 `body.up-locked`、**不写** `rs_admin_update_dismissed`、横幅仍在；刷新后仍自动打开更新页；Escape 可关闭（非强制） |
| 横幅联动 | 横幅「查看详情」→ 打开更新页；横幅「忽略此版本」→ `dismissed='0.3.12'`，刷新后不自动弹、横幅与顶栏按钮隐藏 |
| 无更新（`update_available:false`） | 不自动打开、`#btnUpdate` 隐藏；手动 `showUpdatePage(info)` → 标题「RetroSyn 模型服务 0.3.12」+「已是最新版本」+ 绿色「当前已是最新版本 v0.3.12，无需更新。」+ 底栏 `关闭`，不显示胶囊/元信息 |
| 控制台 / 运行时 | 无未捕获异常（`Runtime.exceptionThrown = 0`） |

CDP 脚本 `E:/retrosyn/.tmp/cdp_update.mjs`、截图 `upd_*.png`、临时 profile 与放大截图 `shot_big.png` 用完即删。

#### 32.4 说明

- 后端 `check_info()` 现返回 `size`（`release.size`，可选）；未提供时不显示包大小，其余元信息不受影响。
- `size` 可为字节数（`14562304` → `13.9 MB`）或文本（`"13.6 MB"`）；发布时建议：`update-endpoint.py ... --release-size "$(stat -c%s RetroSyn-Node-X.Y.Z.zip)"`。
- `?v=0.6.5` 已写入 `index.html`；本地 `0.3.12` 与 endpoint `0.3.12` 相等时默认 `update_available:false`，故本轮全部交互用 mock 验证，未触发真实下载/替换。
- 发版仍需先与用户确认版本号（如 `v0.3.13`）再走 `22-release-and-deploy.md` §1 流程。

### §33 模型调试页 + 真实推理链路修复（管理后台 v0.6.6 / 后端 0.3.13 未升版）

#### 33.1 需求（用户原文要点）

> 开发一个调试菜单，调用不同模型进行测试，查看模型后端运行状况。自我发挥开发一下

目标：
- 后台侧栏「接入与开发」组新增「模型调试」页，**不发脚本、不动外部接口**，在后台 UI 内直接选模型 + 选模式同步测试；
- 同页查看模型后端运行状况（模型池与 worker 健康、队列/硬件/Provider、运行环境与关键配置、最近错误日志、最近调试历史）；
- 暴露真实推理链路里的隐藏故障（本轮据此定位并修复了 loky 规范化子进程崩溃）。

#### 33.2 前端（`app/admin_ui/`，`?v=0.6.6`）

- **`pages/debug.js`（新增，约 640 行）**
  - 导出 `load()` → 调 `GET /admin/api/debug/status` 落 `state.data.debug`；`paint(data)` 渲染。
  - 同步测试表单：模型下拉（`runnable_models`，含未加载/已就绪/加载中标记）、模式（predict / search / feasibility / forward）、参数区随模式切换（predict：smiles + top_k；search：smiles + 预设 fast/balanced/deep + 预算；forward：reactants；feasibility：target_smiles + precursor_smiles）。
  - `POST /admin/api/debug/run` 使用 `AbortController` + 600s 超时；运行中按钮禁用并显示「测试中…」+ 提示（首次测试会同步加载模型、耗时可达 1 分半）；支持中途取消。
  - 结果卡：`ok:true` 显示耗时条（总耗时 / 调用 / 排队 / 模型启动）+ 各模式专属渲染（predict：目标 + 候选反应列表含概率；search：预设/算法/估值/路线数/搜索秒/模型调用次数/展开节点 + 路线卡含每步概率与总概率 + 起始原料；forward：期望产物命中概率 + 产物表带「命中」标记；feasibility：总分/步数/通过步数/问题）；`ok:false` 显示错误码 + 脱敏文案 + 状态码 + 可展开原始响应。
  - 运行状况区：统计条（服务/模型就绪/队列/硬件）、模型池与 Worker 健康表（含加载/卸载按钮、加载耗时、PID、worker 健康探测）、运行环境与关键配置（lazy_load / idle_unload_s / max_resident / memory_guard / allow_model_switch / api_key_required / default_model）、最近错误（`recent_errors` 最多 20 条）、最近调试历史（localStorage `rs_admin_debug_history`，最多 20 条，可查看弹窗 JSON 并回填表单）。
  - 所有错误文案经 `cleanMsg` 折叠地址为「后台服务」，不含服务器地址/内网 IP。
- **`admin.css`**：调试页样式（约 100 行）——统计条、表单栅格、模式参数区、结果卡、路线/产物/步骤表、健康点、历史行；`≤760px` 折叠为单列。
- **`core/api.js`**：`api()` 支持 `options.signal`（外部 AbortSignal 取消）。
- **`core/ui.js`**：`PAGE_TITLES.debug='模型调试'`；`SOURCE_LABEL.admin='调试调用'`（任务中心/用量页来源标签）。
- **`core/app.js`**：import `debug` 页并 `setPages({..., debug})`。
- **`core/state.js`**：`live` 含 `debug`（6s 轮询）；`silentRefresh` 仅在 `canPaint()` 时重绘，避免覆盖正在运行的测试表单。
- **`index.html`**：入口与资源 `?v=0.6.6`。
- **`pages/jobs.js`**：来源筛选补 `admin` 语义。

#### 33.3 后端（`app/api/routes/admin.py` 等）

- **`GET /admin/api/debug/status`**（`admin.py`，新增 `debug_status`）
  - 返回：`service{...,started_at,uptime_s,auth_required,admin_token_required}`；`models[]`（`status_list` 字段 + 每模型实时 `worker_healthy` 0.8s 探测）；`forward`（独立正向模型状态）；`model_counts`；`default_model`；`available_models`；`lazy_models`；`callable_models`；`assigned_model`；`allow_model_switch`；`runnable_models`；`queue{...}`；`hardware{...}`；`provider{...}`；`recent_errors`（最多 20 条）；`settings{lazy_load,idle_unload_s,max_resident,memory_guard,allow_model_switch,api_key_required,default_model}`。
- **`POST /admin/api/debug/run`**（`admin.py`，新增 `debug_run`）
  - 参数经 `normalize_params(mode, body)` 规范化；forward/feasibility 仅允许 `forward_pistachio`，否则 `MODEL_KIND_MISMATCH`；未知模型 `UNKNOWN_MODEL`；未安装 `MODEL_UNAVAILABLE`。
  - 模型未 ready 时在请求内**同步加载** `mgr.load(model_key, reason="debug")`（不受 `lazy_load` 开关影响，前端超时 600s）；forward/feasibility 再 `ensure_forward_ready(model_key, timeout=180)`。
  - 提交作业：`jobs.submit(mode, params, model=model_key, source="admin", user=_DEBUG_USER, client_request_id=..., wait=True)` + `jobs.wait(job, timeout)`（search：`min(time_limit,600)+120`，其它 120s）。
  - 成功：`{ok:true, mode, model, job_id, elapsed_ms, call_ms, queue_ms, load_seconds, result}`；predict 的 `result` 含 `target`（已补齐）；失败：`{ok:false, mode, model, job_id?, error_code, error, status, status_text?, elapsed_ms, call_ms?, queue_ms?, load_seconds?, result:null, logs?}`。
- **`app/services/job_manager.py`**：`submit` 模型解析新增 `elif source == "admin": model_key = preferred_model or model_manager.manager.default_model()`（位于 `community` 分支之前）。修复了「模型已加载但调试调用报 `NO_READY_MODEL`」的问题：原逻辑对非社区来源走 `access.resolve_model()`，懒加载关闭且无可用模型时抛 503。
- **loky 规范化子进程崩溃修复（本轮根因）**
  - 现象：真实推理各模式全部失败 `WORKER_ERROR · HTTP 503 · TerminatedWorkerError`，栈顶 `core/retrochimera/inference/smiles_transformer.py:235-238` 的 `get_reusable_executor(...).map(canonicalize_smiles_clear_map, lines)`。
  - 根因：网关常驻在 `pythonw.exe`（无控制台），`model_manager.py` 原用 `sys.executable` 拉起模型 worker → worker 即 `pythonw.exe`；worker 内 loky 在 Windows 上用 `CreateProcess` 启动 `pythonw.exe ... --multiprocessing-fork` 规范化子进程，**pythonw 下 loky 子进程一启动就被系统终止**（标准库 `multiprocessing.spawn` 在 win32 有 `WINENV/_base_executable` 处理，loky 没有）。与规范化进程数（日志实为 1~2）、内存（avail 7.1GB）无关；`python.exe` 下同一脚本通过、`pythonw.exe` 下失败；把 `loky.backend.spawn._python_exe` 指向 `python.exe` 立即通过。
  - 修复：
    - `app/services/proc.py` 新增 `child_python(exe=None)`（Windows 下若 `sys.executable` 为 `pythonw.exe` 且同目录存在 `python.exe` 则换用）与 `fix_loky_executable()`（将 `loky.backend.spawn._python_exe` 指向 `child_python()`，loky 未安装时静默忽略）。
    - `app/services/model_manager.py`：启动 forward/model worker 用 `worker_py = child_python()`。
    - `app/services/cli_search.py`：`cmd` 首项 `sys.executable` → `child_python()`。
    - `app/services/model_runtime.py`（`ModelHost.load`）与 `app/workers/forward_worker.py`（`ForwardHost.load`）在建模型前调用 `fix_loky_executable()` 作防御（兜底手工/旧快捷方式以 pythonw 启动 worker）。
  - 结果：worker 进程变为 `runtime\python.exe -m app.workers.model_worker ...`，loky 子进程与 resource_tracker 同为 `python.exe`，真实 predict 返回 `ok=true`（top-1 98.0%：乙酸酐+水杨酸 → 阿司匹林，target 正确，call_ms 18.5s）。

#### 33.4 验证（本地 0.3.13 运行中；CDP `node .tmp/cdp_debug.mjs real` + `mockfail`）

| 场景 | 结果 |
|---|---|
| 页面/布局 | pageTitle「模型调试」；stats 4 卡；form/result 卡存在；pool rows 4；info cards 2；表单 top/bottom 217/712；overflow 1440/1000/760/520 均 `scrollWidth == innerWidth`；`Runtime.exceptionThrown = 0`；全局地址泄漏正则 `address leak anywhere: false` |
| predict（pistachio，首次同步加载 1 分 49 秒） | 运行中「测试中…」；成功卡：总耗时 12.7s / 调用 12.6s / 排队 1ms / 模型启动 1 分 49 秒；目标 `CC(=O)Oc1ccccc1C(=O)O`；候选 5 条（98.0% 乙酸酐+水杨酸、1.5%、0.2%、0.2%、7.4e-4）；「原始 JSON 响应」可展开；history 1 条 |
| forward（自动切 `forward_pistachio`） | 未加载提示含「独立正向…发起测试时会先同步加载」；成功卡：总耗时 10.7s / 调用 4.8s / 模型启动 1.8 秒；候选产物 5 个；命中期望产物 34.8%（产物表带「命中」标记） |
| feasibility（`forward_pistachio`） | 成功：总耗时 885ms / 调用 858ms |
| search（预设 fast，pistachio） | 成功：预设 fast、算法 retro_star、估值 constant、路线 3 条、搜索 4.9s、正向过滤 关、AndOrGraph、模型调用 1 次、展开 100、树节点 254；路线 1 一步总概率 94.6%（乙酸酐+水杨酸）、路线 2 0.2%、路线 3 3.6e-4；起始原料 3 |
| 历史 | rows final 4；弹窗标题「调试记录 · 12-31 16:03:06」visible；回填后模式「多步搜索」 |
| mock 失败（`mockfail`） | 错误码/脱敏文案/状态码展示；无地址泄漏 |

验证后已卸载 `pistachio` / `forward_pistachio`，模型池恢复全部 `unloaded`，并清理残留 loky 子进程；`E:/retrosyn/.tmp/` 中 CDP 脚本、截图、探针临时文件已删除。

#### 33.5 说明

- `?v=0.6.6` 已写入 `index.html`；后端 `VERSION="0.3.13"` 未升版，本轮未发版（发版前需与用户确认版本号）。
- 调试调用在 `usage_events` 中以 `source=admin` 记录（来源标签「调试调用」），不占用外部 API Key 配额。
- 调试模式「同步加载不受 `lazy_load` 开关影响」是有意设计：后端 `debug_run` 直接 `mgr.load(reason="debug")`，且 `job_manager.submit` 的 `source=admin` 分支绕过 `access.resolve_model` 的已就绪门禁。
- 首次加载 `pistachio` 耗时约 109s（规则缓存命中后 ~90s），模型启动时间会在结果卡单独展示。
- 后端改动需重启本地服务生效（本轮已两次重启验证）；修复后 worker 统一以 `runtime\python.exe` 启动。

---

## 34. 本地队列全流程调试、执行中繁忙度上报与多设备均衡派单（2026-12-31）

### 34.1 背景与目标

上一轮已实现社区任务（云端派单 → 节点 claim → 入队执行 → result/fail/release 上报）。本轮面向三个问题：

1. **本地队列全流程是否真的有坑**：云端拉取任务进入队列后能否自动处理，抢占/卸载/上报各环节有无竞态。
2. **执行推理时是否上报繁忙**：让云端调度知道节点当前是忙还是闲（本地任务优先、模型加载中、社区缓冲已满）。
3. **多设备派单均衡**：不能只盯一个设备派任务，每个可用设备都要分到。

### 34.2 本地侧改动（model-backend）

#### （1）繁忙度快照 `provider_agent.busy_snapshot()`

聚合 `job_manager.queue_snapshot()`（本次扩展）与 `model_manager.loaded_count()`，输出并随注册 / 心跳 / claim 上报：

```json
{ "ts": 1798707137.45, "online": true, "busy": false, "reason": "", "accepting": true,
  "idle_only": true, "community_running": 0, "community_pending": 0, "community_inflight": 0,
  "local_pending": 0, "local_running": 0, "loading_models": 0,
  "max_concurrency": 2, "max_queue": 0, "capacity": 2, "util_pct": 0, "effort": 0.0,
  "queue_total": 0, "running_total": 0,
  "queue_by_model": { "pistachio": { "local": 0, "community": 0, "community_running": 0 } } }
```

- **busy 判定**（优先级从高到低）：`idle_only && loading_models>0` →「模型加载中」；`idle_only && 本地在途>0` →「本地任务优先」；`community_inflight >= capacity` →「社区缓冲已满」；否则不忙。
- `accepting = online && !busy`；`accepting_jobs()` 统一走 `busy_snapshot()["accepting"]`。
- `effort = community_inflight + 0.5 × (local_pending + local_running)`：给云端做节点间相对压力的排序依据（本地任务权重减半）。
- 上报位置：`registration_payload()` 增 `busy`；`_heartbeat_payload()` 增 `busy` 并扩 `load`（兼容旧 `running/queued`，加 `community_inflight/local_inflight/effort/util_pct`）；`claim` payload 增 `busy`。
- 新增 **即时上报唤醒** `request_publish()` + `_hb_sleep()`：本地任务入队/完成、社区任务领取/释放、模型加载/卸载时（`job_manager.change_hook`）立刻唤醒心跳线程补发一次（限流 1 秒一次），不用等 10 秒心跳间隔。

#### （2）队列按来源快照 `job_manager.queue_snapshot()` + `pending_by_source()`

- `queue_snapshot()` 新增：`local_pending / community_pending / local_running / community_running / queue_by_model{model:{local,community,community_running}}`，保留旧的 `queued/running/pending_by_model/running_by_model` 字段兼容。
- `_ModelQueue.pending_by_source()`：动态遍历 `_high+_low`（排除 `cancel_requested`）按 `job.source` 计数，避免计数器在取消/抢占时漂移。

#### （3）卸载竞态保护 `_maybe_unload_after_community()`

原逻辑「社区任务结束且共享在线即卸载」在本地任务刚入队或新社区任务刚领取的瞬间可能把模型卸掉。改为：

- 共享在线时先 `_notify_change()` 刷新上报，再用 `threading.Timer(grace, _finish_unload_if_idle)` 延迟卸载；`grace = env_float("RETROSIN_PROVIDER_UNLOAD_GRACE_S", 20.0)`。
- 到期复查：无 pending（本地+社区）、`slot.state=="ready" && slot.pid`、`inflight==0`、无 running 才 `unload`；`finally` 再 `_notify_change()`。
- 共享未在线或 grace=0 时立即卸载。

#### （4）新配置项 `provider_max_queue`

- 社区任务排队缓冲（已领取但尚未开始执行的社区任务数，0~8，默认 0）。0 = 执行槽满即暂停接单，把任务留给其他设备；缓冲越大本机持有越多（在途压力 `effort` 会一并上报云端用于均衡派单）。
- `runtime_config.SCHEMA` 加 `("RETROSIN_PROVIDER_MAX_QUEUE", 0, "int")`、`EDITABLE`、`PROVIDER_MAX_QUEUE_CAP = 8`、`set()` clamp；`admin.py` `_SCHEMA_META` 加条目、`put_settings` clamp；`provider_agent._cfg()` 读出。
- `busy_snapshot()` 中 `capacity = max_concurrency + max_queue`，社区在途达到 capacity 即判「社区缓冲已满」。

#### （5）后台接口与页面

- `admin.py`：`/overview`、`/debug/status` 的 `provider` 字典增 `busy / busy_state / accepting_reason`；`_SCHEMA_META` 增 `provider_max_queue`。
- `health.py`：`/v1/health`（鉴权后）`provider` 字典增 `busy / accepting_reason / effort / local_inflight / community_inflight`。
- `admin_ui/pages/provider.js`：顶部 stats 由 4 卡改 5 卡（新「繁忙度」卡：pill + 进度条 + 原因）；新增「调度与负载」卡（8 项指标 + 每模型排队/执行表）；节点配置加「社区任务排队缓冲」输入 `#pvQueue`，保存提交 `provider_max_queue`。
- `overview.js` / `debug.js`：共享算力卡片和调试页信息区显示繁忙度/接单 pill。
- `admin.css`：`.pv-stats` 5 列网格 + 1280/900/760 断点；`.pv-load-*`、`.pv-queue-tbl` 样式。
- `index.html`：`?v=0.6.7`（admin.css / core/app.js）。

### 34.3 云端改动（backend，`provider.service.js`）

- `summarizeBusy(payload)`：归一化 `payload.busy`（或旧 `payload.load`），clamp `max_concurrency` 1~2、`max_queue` 0~8、`capacity`；旧节点（无 busy 字段）返回 `null` 退化为旧行为。已导出。
- `nodeLoadView(row)`：从 `modelsJson.busy` 解析节点视图（busy/本地在途/容量/并发/缓冲/运行模型/lazy/shared）。
- `loadFleet(selfRow)`：查在线新鲜且可接单（`modelsJson.accepting_jobs!==false`、未冷却、日配额未满、shared 非空）的节点，并统计每节点在途任务数（`status in ['dispatching','running']`）。
- `fleetForModel(peers, selfId, modelKey, isLazy)`：候选节点组（self 总在；其他节点要求 `running.includes(modelKey)`，懒加载兜底走 lazy/shared；`active < capacity`）。
- `heartbeat` / `register`：`busyJson = summarizeBusy(payload)` 合并写入 `modelsJson.busy`（ts 用服务器接收时间）；返回增加 `busy:{busy,effort,capacity}`。
- `hasOnlineRunningModel(excludeId, modelKey)`：先筛出运行中该模型的节点，再查在途数，仅当存在 `active < capacity` 的节点才返回 true。
- `claim(token, payload)` 重写为**负载 + 公平份额调度**：
  1. 节点自报 `busy.busy` 为真 → `empty('NODE_BUSY', 2~4s)`；
  2. 本节点 `active >= capacity` → `NODE_BUSY`（替代旧 `maxConcurrency` 上限）；
  3. `loadFleet` 后对候选任务做公平份额过滤：`share = max(1, floor((modelActive+1)/peerCount))`；本节点同模型在途 `< share` 通过；否则若其他节点同模型在途都 `>= share`（都不闲）也通过，否则过滤；全被过滤 → `NODE_BUSY`；
  4. 原子占位 UPDATE 语义不变；`claim` 返回与 `creditLog` detail 增 `fleet:{selfActive,peers,totalActive,capacity}`。
- `admin-overview.service.js`：providers 映射增 `load`（`modelsJson.busy`）。

### 34.4 端到端验证

#### （1）本地队列全流程模拟（`.tmp/e2e_local_queue.py`，mock 云端 + mock 模型管理/worker + 真实 job_manager/provider_agent/runtime_config）

**26/26 通过**：

| 用例 | 结果 |
|---|---|
| 注册上报含 `busy` 快照 | PASS（`busy=False`、`capacity=1`、`effort=0`、`running_models=["pistachio"]`） |
| 心跳携带 `busy/load` 与 `accepting` | PASS |
| 空闲 `busy=False / effort=0 / 容量=1` | PASS |
| 云端 predict → claim → 入队(source=community) → 执行 → result 上报 | PASS（job source=community、status=done） |
| 社区任务后无后续任务：模型自动卸载（grace=0） | PASS |
| 卸载后 `running_models` 清空 | PASS |
| search 慢任务执行中：`community_running=1 / effort=1 / busy=True(缓冲满) / accepting=False` | PASS |
| 执行中心跳上报 `busy=True + effort>0 + accepting=False` | PASS |
| 任务结束恢复空闲可接单 | PASS |
| 本地任务入队 → `busy=True` 原因「本地任务优先」 | PASS |
| 本地任务抢占执行中的社区任务 → 上报 release（retriable=True，reason 含「本地」） | PASS（约 3s 内发出） |
| 被抢占的社区任务不上报 result；本地任务完成 | PASS |
| 执行失败（INFER_TIMEOUT 504）→ fail 上报 `RETROSIN_INFER_TIMEOUT` retriable=True | PASS |
| 入队前校验失败（缺 smiles）→ 直接 /fail retriable=False | PASS |
| 模型不在本节点（uspto50k）→ 云端过滤不派，任务留在待领队列 | PASS |
| 两节点（fast/slow）6 个 fair 任务：全部领取无重复 → 3/3 均衡 | PASS |
| 两节点并发 claim 同一任务：仅一个成功 | PASS |

**过程中发现/修复**（测试桩层面，非生产 bug）：
- `registration_payload()` 读 `dev["gpu"]`，mock `hardware.recommendations` 的 `device` 缺 `gpu` 键 → 桩补 `gpu: None`（真实 `device_info()` 有此键）。
- 云端 mock 的节点 id 由 token 末 4 位生成导致 `nsk_fast_node`/`nsk_slow_node` 撞号 → 改为按 token 稳定分配；`fleet` 改为 `CloudState` 共享字典。
- `claims` 元组长度 4/5 混用 → 统一 5 元组。
- **重要**：测试脚本原先直接 `runtime_config.set()` 写真实 SQLite，第一次用例异常退出未走 cleanup，导致本地 `cfg:provider_*` 被覆盖成 mock 值（`http://127.0.0.1:56563`、`nsk_test_fast1`、`max_concurrency=1`、`models=["pistachio"]`）。已**恢复真实配置**（`provider_server=http://103.236.82.211:5005`、`provider_token=cloud:node_token`、`max_concurrency=2`、`models=[]`），并把测试改为**只在内存覆盖 `runtime_config`（get/set/all_values 打桩），绝不写 SQLite**；复跑后确认 DB 无污染。

#### （2）重启与接口验证（真实本地网关，0.3.13）

- 通过 `/admin/api/service/restart` 重启 `pythonw` 网关（PID 12472 → 新 PID），新代码生效。
- `/admin/api/provider`：含 `busy`（完整快照）、`busy_state=open`、`accepting_reason=""`；`server=103.236.82.211`（仅主机名）、`token_set=true`、`online=true`、`accepting=true`。
- `/v1/health`（带管理员 token）：`provider={enabled,status,online,accepting,busy,accepting_reason,effort,local_inflight,community_inflight}`。
- `/admin/api/overview`、`/admin/api/debug/status`：`provider` 含 `busy/busy_state/accepting_reason`；`overview` 的 `provider` 不再含 `server` 地址字段。
- `index.html` 资产 `?v=0.6.7` 生效。

#### （3）无头 Chrome 页面验证（CDP 注入 sessionStorage `rs_admin_token` 后截图）

| 页面 | 结果 |
|---|---|
| `?page=provider`（1440 宽） | 5 卡：连接状态（在线）/ 本机节点 / **繁忙度（接单中·空闲 + 进度条）** / 最近心跳·接单 / 今日社区任务；「调度与负载」卡 8 项指标 + 每模型排队表（空态「当前没有排队或执行中的任务」）；节点配置区「社区任务排队缓冲」输入框 0~8；页面无地址泄漏 |
| `?page=provider`（700 窄屏） | 5 卡纵向堆叠、调度与负载 2 列，无横向溢出 |
| `?page=overview` | 「共享算力 在线」旁显示 `接单中` pill |
| `?page=debug` | 「运行环境与关键配置 - 共享算力」区显示 `繁忙度 空闲 · 接单中` |

### 34.5 说明与遗留

- 已于 2026-12-31 发版 **v0.3.14**：`model-backend` 提交 `d9b1653`（前端 `?v=0.6.8`、`VERSION="0.3.14"`，tag `v0.3.14` 已推）；便携包 `RetroSyn-Node-0.3.14.zip` 1032714 字节，sha256 `d1d695ac801ab8ddd714c7ff1509136af29e1ef88357d1a306e34488185d5ee5`；`endpoint.json` release 段已更新（`bce79ee`，GitHub Pages 与 raw 均已是 0.3.14）。
- 云端 `provider.service.js` / `admin-overview.service.js` 已提交 `2c6b0da` 并推送 main；首次 webhook 投递因 GitHub→服务器超时（500）丢失，重新投递后自动部署成功（`DEPLOY_OK 2c6b0da…`），生产 `/v1/health/ready` ok。
- 本机网关已重启到 0.3.14；`/admin/api/update/check?force=1` 返回 `latest=0.3.14` 且 `update_available=false`（notes/sha256/size/mirrors 齐全），provider `online`、`busy=false`、`busy_state=open`。
- 本地网关重启后模型池全部 `unloaded`（配置 `provider_models=[]`、`lazy_load=false`）；本次验证后未加载任何模型，未产生推理。
- 测试脚本与 CDP 截图工具均为临时产物，验证后已删除（`.tmp/e2e_local_queue.py`、`.tmp/cdp_*.mjs`、`.tmp/shots/`、`.tmp/chrome-prof/`、`.tmp/sched_test.mjs`）。
- 卸载宽限窗口 `RETROSIN_PROVIDER_UNLOAD_GRACE_S` 默认 20s：共享在线时社区任务结束后延迟卸载，期间来了新任务会取消卸载；若需立即释放可设 0（本轮模拟测试用 0 验证）。
