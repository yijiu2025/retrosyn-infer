# 管理后台「数据实时刷新」核查与修复记录

版本：`?v=0.6.28`（`app/admin_ui/index.html`）
结论：实时刷新此前**有完整架构但实际未生效**（服务端广播线程空转 + 前端轮询链断掉）。现已修复 4 处 Bug，并补齐设备资源 / 今日用量 / 用量页的推送，已在本机 Chrome（真实服务 127.0.0.1:8001）端到端实测通过。

## 一、刷新机制（修复后）

| 通道 | 机制 | 节奏 |
|---|---|---|
| 写操作即时推送 | `_admin_write_bump` 中间件：管理后台任何成功的 POST/PUT/PATCH/DELETE（批量充值除外）→ `bus.bump("*")` | 即时 |
| 后台状态采样 | `views.start_view_clock`：每 1.5s 计算一次各页状态指纹，变化即 `bus.bump(页名)` | 1.5s 采样 |
| 设备资源（概览） | 指纹含内存百分比 / 已用 (0.1 GB)、显存已用 (0.1 GB) / 利用率 (5%) / 温度、模型盘可用 (0.1 GB)；底层 `device_info` 5s 缓存、GPU 15s 后台刷新 | 数值变化后 ~5s 内推送（GPU ≤15s） |
| 今日用量 / 用量页 | `store.usage_fingerprint_today()` 单条聚合 SQL（次数 / 总耗时 / 最近写入 ts），进入 `overview` 与 `usage` 指纹 | 新请求写入后 1.5s 采样内推送 |
| 模型加载 / 队列 / 日志 / 算力共享 / 调试 | 指纹含模型状态+进度、队列、事件 id、provider 快照、配置、用户 | 1.5s 采样 |
| 客户端订阅 | 7 个页面：overview / usage / models / provider / jobs / logs / debug；`fetch` 流式读 `/admin/api/events`（Header 带 Token，非 EventSource），按 `Last-Event-ID` 断线续传、指数退避重连、160ms 合帧；数据签名不变不重画，输入框聚焦或按下指针时延迟到安全时机再画 | 推送到达即刷 |
| 兜底轮询 | 订阅页 60s 安全轮询（防事件流长时间静默）；失败 3 次后指数退避（最高 15s） | 60s |
| 标签页不可见 | `visibilitychange` 隐藏时暂停渲染，切回立即补刷并重置退避 | 即时 |
| 非订阅页（设置 / 账号 / 关于 / 用户 / Key 管理 / 文档 / 安装） | 不后台轮询；收到事件只把签名置空，切回该页时重新拉取 | 切页时 |

## 二、找到并修复的 4 个 Bug

1. **服务端时钟线程空转**（`app/api/views.py start_view_clock._run`）
   `_run` 里对模块级 `_CLOCK_PREV` 赋值但没有 `global _CLOCK_PREV` → Python 把它当局部变量，`prev = _CLOCK_PREV` 抛 `UnboundLocalError`，又被 `except Exception: pass` 静默吞掉。结果：1.5s 采样线程每轮都异常退出，模型进度 / 队列 / 日志 / 硬件变化从不主动广播（只有写操作的 `*` 会推）。
   修复：`_run` 首行加 `global _CLOCK_PREV`。

2. **兜底轮询链一次就断**（`app/admin_ui/core/state.js silentRefresh`）
   原逻辑只在「数据签名变化」分支里 `armTimer` 重新武装计时器；静默刷新几乎总是返回相同数据 → 第一次刷新后不再排下一次，60s 兜底轮询彻底失效（实测空闲 72s 内 0 次请求）。
   修复：成功路径无论数据是否变化都重新武装下一次；页面切走或序号过期（stale）时交给新加载接管；失败退避逻辑保持不变。

3. **overview / provider / jobs / debug 的 silent 返回 undefined**（4 个页面 + `state.js`）
   这四个页面的 `silent = load`，而 `load()` 不返回数据 → `silentRefresh` 取到 `undefined` 提前 return，既不走「数据落库 → 签名比对 → canPaint 延迟绘制 / patchLiveProgress」的统一路径，也不再排下一次轮询。
   修复：4 个页面各自新增独立 `silent()`（只取数返回，页面已切走返回 null）；logs 的 `silent` 也从 `load` 拆出；`state.js` 对 `silent()` 返回空做容错，不视为失败继续排下一次。

4. **SSE 推送绕过输入保护**（同上）
   `silent = load` 内部直接 `renderIfChanged` 整页重绘，不检查 `canPaint()`：在调试页输入框打字 / 按下鼠标时若来一次推送，刚输入的内容可能被重绘打断。
   修复：silent 只取数，重绘统一经 `silentRefresh` 的 `canPaint()` 判定；输入框聚焦时保留数据，`patchLiveProgress` 先就地更新模型进度，等失焦 / 松开指针后由 `pendingPaint` 补画。

5. **新增：用量页纳入实时刷新**（`pages/usage.js` + `state.js`）
   新增 `silent()`（周期已切换则丢弃旧结果），`VIEW_PAGES` 加入 `usage`；服务端指纹新增今日用量聚合与硬件占用。

## 三、改动文件

- 后端：`app/api/views.py`（`global _CLOCK_PREV`；`overview` 指纹加硬件占用 + 今日用量，`usage` 指纹加今日用量）、`app/services/store.py`（新增 `usage_fingerprint_today()`）。
- 前端：`app/admin_ui/core/state.js`、`pages/overview.js`、`pages/provider.js`、`pages/jobs.js`、`pages/debug.js`、`pages/logs.js`、`pages/usage.js`、`index.html`（`?v=0.6.28`）。
- 已通过官方 `POST /admin/api/service/restart` 重启本地服务（托盘宿主自动拉起新子进程，会话密钥持久化，管理令牌仍有效）。

## 四、实测证据（Windows 本机，真实服务 8001，headless Chrome + CDP）

1. **内存占用实时推送**：打开概览页后启动一个分配 900 MB 的进程；页面上的「内存」在约 4 秒内由 `59% · 20.1 / 34.2 GB` 自动变为 `62% · 21.1 / 34.2 GB`（无刷新、无手动操作）；期间 `/admin/api/view/overview` 自动重拉；SSE 长连接保持；控制台错误 0。
2. **空闲 68s 观测（概览页）**：`/admin/api/events` 连接成功后，概览页在 0.7s / 3.7s / 14.6s / 20.8s / 25.5s / 38.1s / 55.3s / 66.2s 均自动触发 `/admin/api/view/overview`（推送 + 兜底链持续生效）。
3. **用量页**：68.0s 切到用量页加载 `/admin/api/view/usage?period=today`；128.1s（恰好 60.07s 后）自动触发下一次兜底刷新，证明计时器链已闭环；控制台错误 0。
4. **回归**：`cdp_interact.mjs` 全部断言通过（`matchesFocus:true`、`focusRestored:true`、420 窄屏四页无溢出、`ERRORS(0)`）；宽度巡检 `ERRORS(0)`。
5. **脚本语法**：修改的 7 个 ES Module `node --input-type=module --check` 全部通过；`views.py` / `store.py` AST 解析通过；独立进程验证 `_fingerprint()` 输出的硬件指纹随内存变化而改变（`(58,19.9,…) → (61,20.9,…)`）并产生 `bus.bump('overview')`。

## 五、未覆盖 / 边界说明

- 本轮逻辑改动只在 Windows 实机 + Chrome 上端到端验证；Linux / macOS 未重跑（改动是平台无关的标准 `fetch` 流读取与 Python 线程逻辑，上一轮 Linux 已通过页面渲染验证）。
- 设备资源的刷新粒度受后端缓存限制：普通内存 / 磁盘 5s 缓存、GPU（nvidia-smi）15s 后台刷新；页面上的数值按 0.1 GB / 1% / 5% 步进更新。
- `account / settings / about / users / access / docs / install` 等页面不做后台自动刷新，只在切回时重新拉取；云端账号状态仍只在启动、进入账号页或操作后拉取，没有独立轮询。
- 浏览器标签页隐藏时暂停推送渲染，切回前台立即补刷一次。
