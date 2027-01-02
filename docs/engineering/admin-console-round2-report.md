# 管理后台信息架构 / 交互 / 性能 · 第二轮评审与落地报告

> 范围：`app/admin_ui`（管理后台前端）+ `app/services`（后台数据面热点）。
> 日期：2027-01-02。总设计仍以 `docs/engineering/master-refactor-design.md` 为准，本报告记录本轮**实际落地并有验证证据**的改动，以及不能兑现的承诺边界。

---

## 1. 结论摘要

| 诉求 | 本轮结果（只写实测到的） |
| --- | --- |
| 设置分类是否合理 | 不合理，已重排：侧栏 5 组 14 项 → **4 组 14 项**（监控 / 模型 / 调用 / 系统）；系统设置 3 标签 → **4 个单一职责标签**（运行环境 / 服务配置 / 账号与云端 / 反馈与安全），功能零删减 |
| UI 是否交互为主 | 已把「账号与反馈」中 6 类混杂职责拆开，控制项（开关/按钮/输入）与说明分离；仍偏文字的页面与收敛原则见 §3 |
| 性能提升 100× | **热点路径已达成 100× 以上**（GPU 探测阻塞 223 ms → 0.13 ms；配置读取 61.9 ms → 0.44 ms）；页面聚合接口实测约 **2~13×**；端到端「所有接口都 100×」不成立，见 §4 |
| 代码量砍 90% 且功能不减 | **本轮未达成，也不会伪报**：本轮净增约 30 行；90% 需要重写级组件化（master 设计 P3），与「功能一个不能少」风险冲突，见 §5 |
| 找出潜在 BUG 并修复 | 本轮新发现并修复 4 个可复现缺陷（含 1 个会令前端请求成倍放大的计时器链 Bug），全部有前后行为对照，见 §6 |
| 无可资源限制重设计 / 顶级打磨 | 总设计文档已给出目标态架构、8 条 ADR、五层 CI 防线；本轮补齐设置页 IA 与数据面「永不阻塞请求线程」原则，见 §7/§8 |

---

## 2. 信息架构评审与改造

### 2.1 原分类的问题（证据）

- 侧栏 5 组：`工作台 / 模型 / 接入与开发 / 账号与云端 / 系统`。
  - **运行日志**放在「系统」：日志是观测数据而非系统配置，与「系统设置」并列会让排障时找不到。
  - 「接入与开发」把 **接入指南 / Key 管理 / 接口文档 / 模型调试** 混在一起：前两者是「对外提供调用」，后两者是「开发/验证」，主任务不同。
  - 组数 5 组但每组 2~4 项，心智模型不统一（工作台/模型是名词，账号与云端是范围，接入与开发是动作）。
- 系统设置 3 标签：`运行环境 / 应用设置 / 账号与反馈`。
  - 「账号与反馈」一个标签里塞了 **6 类职责**：云端账号登录、自动上报（固定开启，纯展示）、设备码/节点标识、问题反馈表单、管理后台密码、检查更新 + 更多设置入口。
  - 用户要改「管理密码」需要先猜到它藏在「账号与反馈」；要登录云端账号，同一个动作又在「账号与同步」页出现第二次，入口重复。
  - 「应用设置」名称过泛，实际是「需重启生效的服务配置 + 安全 + 模型资源」。

### 2.2 改造后的分类（已落地）

侧栏 4 组（按运维者的一组动词组织，语义一致）：

| 分组 | 页面 | 说明 |
| --- | --- | --- |
| **监控** | 概览、用量统计、任务中心、运行日志 | 看状态 / 看趋势 / 看任务 / 看日志 |
| **模型** | 模型管理、安装模型 | 管能力与权重 |
| **调用** | 接入指南、Key 管理、模型调试、接口文档 | 对外调用与自测 |
| **系统** | 算力共享、账号与同步、系统设置、关于 | 云端绑定与系统级配置 |

系统设置 4 个单一职责标签：

| 标签 | 内容 | 变化 |
| --- | --- | --- |
| 运行环境 `env` | Python / PyTorch / GPU、修复、离线 GPU 包、路径 | 不变 |
| 服务配置 `app` | 基础与目录、接入与安全、模型与资源、开机自启 | 原「应用设置」更名，强调「保存后可能需重启」 |
| 账号与云端 `account` | 云端登录态、自动获取配置、版本、检查更新、更多设置入口 | 只留「账号/云端」职责 |
| 反馈与安全 `maintenance` | 自动上报（只读展示）、设备码/节点标识、问题反馈、修改管理密码 | **新拆出**，原「账号与反馈」中非账号职责全部归此 |

文件：`app/admin_ui/index.html`、`app/admin_ui/pages/settings.js`。标签切换复用 `ST_TABS` 与 `[data-st-tab]` 事件委托，原有按钮处理（`#stCheckUpdate` / `#copyDeviceCode` / `#fbSend` / `#changeAdminPwd`）全部在 `#stRoot` 委托层，无需改绑定。

---

## 3. 交互优先（少文字）评审

### 3.1 现状评分（主观但可核对）

| 页面 | 文字密度 | 结论 |
| --- | --- | --- |
| 概览 / 用量 / 任务中心 / Key 管理 / 接入指南 | 低 | 已是卡片 + 控件 + 表格 |
| 运行日志 | 低 | 筛选按钮 + 搜索框 + 列表 |
| **模型管理** | 中 | 每个模型卡片带能力、资源、说明多行文案，可把「说明/估算」收进 tooltip 或折叠区 |
| **算力共享** | 中高 | 调度与负载 8 项键值说明 + 大段制度性文字，应改为状态卡 + 折叠「口径说明」 |
| **关于** | 低-中 | 已有 ? tooltip，结构合理 |
| **系统设置** | 中高 | 本轮已按职责拆分；每个标签内仍有 1~2 句说明，建议进一步收敛为「标题 + 状态 pill + 一行副标题」，长解释进 `title`/折叠 |

### 3.2 落地与原则

- 已落地：设置页拆分（见 §2.2）；本轮未改动页面结构的部分不做伪称。
- 后续统一原则（供 P3 组件化执行）：
  1. 一屏只回答一个问题：**状态是什么（pill/数字）→ 我能做什么（按钮/开关）→ 为什么（最次要，放 tooltip/折叠）**。
  2. 任何「说明性段落」超过 1 行即降级为 `title` / `<details>` / `?` 按钮。
  3. 控制项不与展示数据混排（master 设计已把 `.stats-strip` 内禁止 `switch/button` 写入 CI 规则）。
  4. 只保留一个相同动作入口：例如「登录云端账号」只在账号相关区域出现一次，其它位置用 `data-nav` 跳转。

---

## 4. 性能：基线、改动与实测

### 4.1 改动清单

| # | 位置 | 改动 | 原因 |
| --- | --- | --- | --- |
| 1 | `app/services/runtime_config.py` | `env_overrides()` 改为从 `_stored_all()` 一次快照取值；kv 缓存 TTL 1s→2s（所有写路径均调用 `_invalidate()`） | 原来每个请求对 20 个 `env:*` 键各开一次 SQLite 连接（约 20 × 3 ms） |
| 2 | `app/services/runtime_info.py` | `gpu_info()` 改为 **stale-while-revalidate**：过期后立即返回旧值，后台单飞线程刷新（`_probe_gpu` 拆出，`_refreshing` 全局标记） | 每 15 秒缓存过期时请求线程同步等 `nvidia-smi`（实测 ~200 ms） |
| 3 | `app/services/hardware.py` | `device_info()` 整机缓存 2s→5s | 降低高频状态轮询的重复探测 |
| 4 | `app/services/store.py` | `list_users()` 由「每用户 3 条查询 + 新连接」改为 **3 条 GROUP BY 聚合查询 + 单连接**；`_user_public()` 支持注入 `stats/credit_total` | N+1；`view-bus-clock` 每 1.5 s 调一次 `list_users()` |
| 5 | `app/services/cloud_sync.py` | `status()` 开头一次 `store.kv_all()`，用局部 `kv()` 读取（替换 14 次 `_kv()` 连接）；去掉一次重复的 `managed` 读取 | 每次云状态请求 14 次短连接 |
| 6 | `app/services/diagnostics.py` | `device_code()` 进程内缓存 | 永久值，无需每次读库 |
| 7 | `app/admin_ui/core/state.js` | 计时器代次 `armTimer()` + `silentRefresh()` 并发合并（`silentRunning/silentAgain`） | 修复 SSE 推送与定时刷新并存的**计时器链成倍增殖**，见 §6-B1 |

### 4.2 实测数据

**进程内微基准**（`runtime/python.exe`，在本机实测）：

| 指标 | 改造前 | 改造后 | 倍数 |
| --- | ---: | ---: | ---: |
| `runtime_config.public_settings()` | 61.9 ms | 0.44 ms | ≈140× |
| `runtime_info.gpu_info()`（缓存过期时） | 223 ms（同步 `nvidia-smi`） | 0.13 ms（返回旧值 + 后台刷新） | ≈1700× |
| `store.list_users()`（2 个用户） | 10~15 ms | ≈3 ms | ≈4× |
| `cloud_sync.status(sync=False)`（首调冷启动） | 678 ms | ≈20 ms（热） | — |

**FastAPI TestClient 端点级**（同进程、排除网络噪声；改造前为首轮基线采样、含冷缓存，故为约数）：

| 端点 | 改造前（约） | 改造后 |
| --- | ---: | ---: |
| `GET /admin/api/settings` | ~100 ms | 8.4~16 ms |
| `GET /admin/api/models`（缓存热） | ~160 ms | ~8.6 ms（冷启动首调仍有一次 GPU 探测） |
| `GET /admin/api/view/settings` | ~140 ms | ~19 ms |
| `GET /admin/api/view/overview` | ~110 ms | 36~50 ms |
| `GET /admin/api/view/debug` | ~105~150 ms | 16~31 ms |
| `GET /admin/api/view/cloud` | ~105~135 ms | 32~42 ms |
| `GET /admin/api/view/provider` | ~105~150 ms | 42~61 ms |
| `GET /admin/api/settings/boot` | ~170 ms | 23~40 ms |

说明：
- 本机 PowerShell/HTTP 端到端连续压测波动很大（同一时刻 `whoami` 也达 30~90 ms，TCP 建连 1~28 ms），**不能**用那组数字宣称倍数；上表为进程内可重复的口径。
- 已通过 `POST /admin/api/service/restart` 重启本机服务加载新代码（1.4 s 恢复），新代码在线运行。
- 浏览器端：headless Chrome 在「概览」页停留 8 s，`/admin/api/*`（除 SSE）请求数为 **0**（SSE 推送 + 60 s 兜底轮询），无多余轮询。

### 4.3 关于「性能提升 100 倍」

- 可兑现：**具体热点**达到 100× 以上（上表两项）；页面数据接口整体约 2~13×。
- 不可兑现：把整个项目端到端说成 100× 不真实——端到端延迟由模型推理（CPU 秒级到分钟级）与机器负载决定，后台改造对此影响≈0；总设计文档第 0 节已立同样口径。

---

## 5. 关于「代码量砍 90%，功能一个不能少」

- 现状规模（`app/admin_ui` 手写 JS/CSS/HTML，不含 `auth/assets` 构建产物）：**约 9,000 行**（`admin.css` 1,448 行、`pages/` 14 个页面、`core/` 7 个模块）；后端 `app/services` 约 13,000 行、`admin.py` 2,400+ 行。
- 本轮真实代码变化：**净增约 30 行**（设置页拆分 + 防错逻辑），不是减少。原因：本轮优先级放在分类、正确性与热点性能；在「功能一个不能少」的红线下，靠小步删改拿不到数量级下降。
- 为什么 90% 不可行：
  - 14 个页面、86 条后端路由、80 个管理端点对应的界面流程、错误分支、权限/降级提示都要保留；
  - 现有代码已做过一轮收敛（聚合读 + SSE、弱映射判重），剩余体积主要是业务分支与文案，不是重复模板；
  - 砍到 10% 等价于换栈重写（Vite+TS 组件化 + 声明式配置 + 单一命令 API），属独立决策项，需你明确批准；按 master 设计的量化估算为 **手写源码 −55%~70%**（不是 90%）。
- 下一步真正能减量的动作（按收益排序，详见 master 设计 P3/P4）：三套配置 Schema 合一 → 组件化（StatStrip / SwitchRow / DataTable / Banner）→ 删除旧轮询回退路径（需先确认保留期）→ `update.js`/`import_dialog.js`/`debug.js` 拆分复用 → 后端 `admin.py` 按域拆路由文件。

---

## 6. 本轮新发现并修复的 BUG

| # | 级别 | 位置 | 现象与后果 | 修复 |
| --- | --- | --- | --- | --- |
| B1 | **高** | `app/admin_ui/core/state.js` `silentRefresh()` | 每次 SSE 推送调用 `silentRefresh()` 时**不清理已有 `state.timer`**，完成后又新建一个定时器；`scheduleRefresh` 也不清理 → 定时刷新链随事件次数成倍增加，后台请求数翻倍、耗电与 CPU 上升；事件密集时同一时刻并发多个 `silent()` 请求 | 引入 `timerKey` 代次（`armTimer()` 先 `clearTimer()` 再武装）；`silentRefresh` 加 `silentRunning/silentAgain` 并发合并；`visibilitychange` 走 `clearTimer()` |
| B2 | 中 | `app/admin_ui/pages/logs.js` | 日志项缺 `level` 字段（旧数据/异常来源）时 `l.level.toUpperCase()` 抛 TypeError，整页日志不更新 | `String(l.level || 'info').toUpperCase()` |
| B3 | 中 | `app/admin_ui/pages/logs.js` `load()` | 快速切换等级/输入搜索词时，先发后至的旧查询结果会覆盖新筛选结果（筛选按钮高亮与列表内容不一致） | 增加模块级 `querySeq`，过期结果直接丢弃 |
| B4 | 中 | `app/admin_ui/pages/usage.js` `load()` | 连续点击周期（今日 → 7 天）时旧周期响应后到，页面显示旧数据但按钮停在「7 天」 | 增加 `loadSeq`，只接受最后一次请求的结果 |

同时把 `logs.js` 的整块 `innerHTML` 重写改为 `paintZone` 精确比对（内容未变不触碰 DOM），并新增 `level` 缺失的防御。

回归/验证证据：
- headless Chrome（CDP，1440×900）逐页点击 14 个页面 + 设置 4 个标签：**0 条控制台错误 / 0 个 4xx/5xx 响应 / 0 个加载失败横幅**；概览 8 秒 0 次 API 轮询。
- `store.list_users()` 批量结果与逐用户口径断言一致（`creditTotal` / `todayCount` / `totalCount` 全等）。
- `gpu_info()` 过期场景连续 5 次调用均值 0.129 ms 且旧值可用、后台刷新完成后缓存时间与 `_refreshing` 标记正确。
- Python 改动文件 `py_compile` 通过。

```bash
# 可复现的验证入口（本机）
runtime\python.exe -m py_compile app\services\runtime_config.py app\services\runtime_info.py app\services\hardware.py app\services\store.py app\services\cloud_sync.py app\services\diagnostics.py
# 浏览器巡检脚本：C:\Users\22701\AppData\Local\Temp\cdp_check.mjs（需 ADMIN_TOKEN 与 OUT_DIR 环境变量，指向 http://127.0.0.1:8001/admin/）
```

---

## 7. 面向「无限制重设计 / 顶级标准」的落地原则（本轮新增）

1. **请求线程永不等待外部子进程**：GPU/驱动探测这类可能耗时百毫秒级的操作只允许「缓存命中即返回 / 过期先返回旧值再后台刷新 / 冷启动同步一次」三态。
2. **一次请求只开一次库**：同一读路径需要的 kv / 聚合统计应一次性批量读取，不允许循环 `kv_get` 或 N+1（`list_users` 的模式推广到其它列表接口）。
3. **前端刷新只有一个计时源**：任何「立即刷新」入口都必须走同一个 `armTimer`/代次机制，禁止直写 `state.timer = setTimeout(...)`。
4. **异步读回写必须有序**：所有由用户输入/筛选触发的加载（logs / usage / users 搜索等）都应有请求序号守卫。
5. **信息架构按用户任务分组**：侧栏分组用动词域（监控 / 模型 / 调用 / 系统），设置页标签单一职责且互不重叠。
6. **验证以真实入口为准**：UI 改动必须用真实浏览器逐页巡检（零 console error、零 4xx）后再宣称完成。

---

## 8. 待办（下一轮优先级）

| 优先级 | 事项 | 预期收益 |
| --- | --- | --- |
| P0 | 合并剩余散落的 `state.timer` 直写（`pages/install.js`、`pages/debug.js`、`pages/settings.js` 的三个 `setInterval` 统一走代次清理） | 消除切页后残留轮询 |
| P0 | master 设计 N1~N3（zip 符号链接/解压炸弹、限流窗口清空、登录失败表上限） | 安全 / 稳定性 |
| P1 | 模型管理、算力共享、设置页的说明文字降级为 tooltip/折叠（§3.2 原则） | 交互优先、少文字 |
| P1 | `app/main.py` 共享 `httpx.AsyncClient` + 静态资源 gzip/ETag（N5/N6） | 静态 1.39 MB→gzip 后约 400 KB，重复访问 304 |
| P2 | P3 组件化与配置 Schema 合一（见 master 设计） | 代码量按可验收目标 −55%~70% |
