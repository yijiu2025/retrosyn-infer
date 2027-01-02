# RetroSyn 模型服务 · 极致工程化重构总设计（仅 model-backend）

> 范围：**仅 `E:/retrosyn/model-backend` 单项目**（网关 + 管理后台 + 便携安装器 + 文档站）。
> 云端主后端 `E:/retrosyn/backend`、根仓库脚本与文档不在本设计范围内。
> 基线版本：`VERSION = 0.3.16`，管理后台静态资源 `?v=0.6.13`，实测日期 2027-01-01。

---

## 0. 五个目标的量化口径（先立承诺边界）

| 目标 | 可兑现口径 | 不可兑现 / 需澄清的口径 |
| --- | --- | --- |
| ① 性能提升 100× | 针对**可测的分项路径**：分区 DOM 判重已实测 >10000×；静态传输 gzip 后 −71%；重复访问 ETag 304 后 0 字节；轮询合并后请求数 −80%~−92%；SQLite 热路径由「每次新连接」改为「常驻短连接 + 缓存」后单次 KV 读取可降一个数量级 | 端到端逆合成推理耗时由模型前向计算主导（CPU 秒级 ~ 分钟级），网关与后台优化对其影响 ≈ 0%；不承诺整体推理 100× |
| ② 代码量砍掉 90%，功能一个不少 | **部署产物**已可零功能损失清理（auth 静态残留 −22.5%，后续构建产物可做引用图裁剪）；**手写源码**通过三层 Schema 合一、聚合接口、公共组件与重复脚本合并，预计可减 **55~70%** | 手写源码再砍到 10% 等于换栈重写（Vite+TS 组件化 + 单一聚合 API + 声明式配置），风险与「功能一个不能少」直接冲突，属独立决策项，需要明确批准 |
| ③ 找出所有潜在 BUG，提前解决 | 已修 8 项 + 本文新增审计 14 项，按 P0/P1/P2 分级，逐条给出文件行号、复现路径、修复方案与回归用例；用五层 CI 防线防止再引入 | 「所有」指**可静态/运行时枚举的风险面**，不存在数学意义上的穷尽证明 |
| ④ 假设无资源限制重新设计 | 给出目标态分层架构、模块边界、8 条 ADR、协议与数据模型、迁移路径 | 不推倒现有稳定版本；每一阶段保留旧路径一键切回 |
| ⑤ 顶级工程师标准打磨 | 单一事实源、可量化验收、幂等/可回滚、组件 API 级约束、自动化门禁、故障演练 | 不接受「靠 CSS 约定」或「靠人工记得」的约束 |

---

## 1. 基线实测

### 1.1 代码规模（`app/` + `scripts/`，不含 runtime/models/data/node_modules）

| 目录 | 文件数 | 行数 | 体积 | 说明 |
| --- | ---: | ---: | ---: | --- |
| `app/services` | 36 | 13,123 | 544 KB | 业务核心，最大 4 个：`model_runtime.py` 1299、`provider_agent.py` 1067、`cloud_sync.py` 1059、`model_manager.py` 948、`job_manager.py` 905 |
| `app/api/routes` | 6 | 3,149 | 139 KB | `admin.py` 单文件 2,418 行（80 个路由），占全部 API 代码 77% |
| `app/admin_ui/pages` | 14 | 4,846 | 269 KB | `settings.js` 1171、`debug.js` 1026、`models.js` 686 |
| `app/admin_ui/core` | 7 | 2,491 | 112 KB | `update.js` 889、`import_dialog.js` 559、`state.js` 316 |
| `app/admin_ui`（根） | 1+1 | 1,654 | 112 KB | `admin.css` 1516 行单文件、`index.html` 138 行 |
| `app`（主模块） | 12 | 1,323 | 52 KB | `launcher.py` 418、`main.py` 322 |
| `app/workers` / `schemas` / `api` | 10 | 1,306 | 52 KB | 3 个 worker 子进程 |
| `app/admin_ui/auth` | 66 | 95 | 874 KB | 内嵌 oauth-web 生产产物 |
| `scripts` | 11 | 7,806 | 368 KB | `bootstrap.py` 4520、`download_model.py` 1094、`bootstrap.ps1` 777 |
| **合计** | **~160** | **~35,800** | **~2.5 MB** | 手写源码约 2.6 万行；`docs/` 4.29 MB（其中 `.vitepress/dist` 3.66 MB 已 gitignore） |

### 1.2 静态传输与缓存

| 项 | 实测 |
| --- | --- |
| `/admin/assets` 非 auth 文件 | 93 个，1,389.9 KB 原始，gzip 后 398.6 KB（−71.3%） |
| 单项压缩示例 | `admin.css` 104,863→21,338 B；`pages/models.js` 34,446→9,935 B |
| 缓存策略 | `_NoStoreStaticFiles` 对所有静态资源强设 `Cache-Control: no-store`，**即使带 `?v=` 也每次全量重下**；且未启用 gzip |
| `runtimes` 与 `models` | `runtime/` 5,021 MB、`models/` 407 MB（用户数据目录，非代码，不参与瘦身） |

### 1.3 运行时与轮询

- API 路由共 **86 条**（`admin.py` 80 + 其它 6 路由文件）。
- 后台常驻线程/定时器实测 ≥ **20 组**：`gateway-bootstrap`、`model-monitor`、`model-worker` 每模型 1 个、`jobq-<model>` 每模型 1 个、`job-prune`、`provider-hb/claim/report` 3 个、`gateway-cloud-sync`、`gateway-endpoint-discovery`、`gateway-retention`、`self-update-checker`、`torch-cuda-probe`、`endpoint-refresh`、`host-watch`、`tray`、`diagnostics` 等。
- 前端轮询：`state.js` 对 `overview/models/provider/jobs/logs/debug` 5~8 s 一次；加载中 1.2 s；`core/update.js` 60 s 一次 `/update/notify`；`pages/settings.js` 3 个独立 `setInterval`；`pages/debug.js` 500 ms ticker；`pages/install.js` 1 s tick。标签页活跃时典型 **12~50 req/min**。
- SQLite：`store.py` 每次 `kv_get`/`kv_set` 都 `_connect()` 新开连接再 `close()`，`WAL + synchronous=NORMAL + 全局写锁`；`config._web_table()` 与 `runtime_config._stored_all()` 有进程内缓存（1 s / 启动后缓存），但 `boot_config`、`auth`、`event_log`、`diagnostics` 仍高频短连接。

### 1.4 认证与代理

- 管理密码 PBKDF2-HMAC-SHA256（120,000 次迭代），会话令牌 HMAC-SHA256、7 天有效，改密轮换密钥；登录失败 60 s 内 8 次限流（`auth._FAILS` 内存字典）。
- `/api/{rest:path}` 同源代理转发到 `cloud_sync.server()`，每条请求新建 `httpx.AsyncClient(timeout=25.0)`，无连接池复用。

---

## 2. 目标态架构（只含模型后台）

```
┌───────────────────────────────────────────────────────────────────────┐
│ 呈现层  admin_ui/                                                      │
│  ├─ P3：Vite + TypeScript 组件化（可选，需明确批准）                     │
│  └─ P2（默认）：原生 ES Module 保留，但收敛为                             │
│      core/view-bundle.js（聚合读）+ core/commands.js（统一写）           │
│      + components/（StatStrip / SwitchRow / DataTable / Banner）        │
└───────────────────────────┬───────────────────────────────────────────┘
                            │ GET /admin/api/view/:page  (1 req/page)
                            │ POST /admin/api/command    (单一写入口)
                            │ GET /admin/api/events      (SSE 增量，游标续传)
┌───────────────────────────▼───────────────────────────────────────────┐
│ BFF / 视图装配层  app/api/views/                                         │
│  ├─ 按页组合既有 service 只读函数，不复制业务规则                         │
│  ├─ 输出稳定 ViewModel + revision 游标 + ETag                           │
│  └─ 管理鉴权（admin_guard）与脱敏（零服务器地址 / 零凭证外泄）             │
├───────────────────────────────────────────────────────────────────────┤
│ 命令层  app/api/commands.py                                              │
│  └─ 写操作幂等键 + 统一校验 + 事件日志 + 变更广播（触发 SSE push）          │
└───────────────────────────┬───────────────────────────────────────────┘
                            │
┌───────────────────────────▼───────────────────────────────────────────┐
│ 单一事实源服务层  app/services/                                          │
│  ├─ 配置三合一：boot_config + runtime_config + config.env_* →            │
│  │   app/services/settings.py（一份 Schema、一份校验、一份默认值）         │
│  ├─ 模型生命周期：model_manager + model_runtime + job_manager            │
│  ├─ 节点/云：provider_agent + cloud_sync + endpoint_discovery            │
│  ├─ 存储：store.py（SQLite WAL，连接池/常驻读连接，事务化流水守恒）         │
│  └─ 安全：auth + rate_limit + self_update（zip 全量预检 + 原子替换）       │
└───────────────────────────┬───────────────────────────────────────────┘
                            │ JSON-RPC over stdio / HTTP loopback
┌───────────────────────────▼───────────────────────────────────────────┐
│ 计算面  app/workers/*（独立常驻子进程，故障隔离，网关秒起不 import torch） │
└───────────────────────────────────────────────────────────────────────┘
```

**保持不可动摇的三条约束**：
1. 网关启动不 import torch，模型计算全部在 worker 子进程；
2. 便携安装器 `scripts/bootstrap.py` 必须保持**纯标准库**（运行时 Python 尚未安装，不能 import `app.*`）；
3. 管理界面不展示服务器地址 / 内网 IP / 下载地址 / 镜像地址；云端凭据只能通过主动登录获取，不手工填写。

---

## 3. 代码量 −90% 的逐目录拆解与功能映射

### 3.1 分层目标

| 层级 | 当前 | 目标 | 手段 | 口径 |
| --- | ---: | ---: | --- | --- |
| 部署静态产物 | 874 KB（auth） | ≤ 660 KB | 引用图清理 58 个不可达文件 | 已实测 −22.5% |
| `admin.py` 单文件 | 2,418 行 | ≤ 600 行 | 视图聚合 + 按域拆分 `routes/{auth,models,system,cloud,update}.py` | −75% |
| 配置三套 Schema | 209+217+配置函数 | ≤ 250 行 | 合并 `boot_config`/`runtime_config`/`config.env_*` | −60% |
| `admin_ui` 页面重复 | 4,846 行 | ≤ 2,200 行 | StatStrip / SwitchRow / DataTable / 确认框统一组件 | −55% |
| `scripts/` | 7,806 行 | ≤ 4,000 行 | 公共下载/镜像/校验抽 `scripts/_common.py`；`bootstrap.ps1` 与 `bootstrap-web.ps1` 合并 | −49% |
| **手写源码合计** | ~26,000 行 | ~9,000~12,000 行 | 去重 + 组件化 + 聚合协议 | **−55%~−65%** |

> **诚实结论**：零功能损失下，手写源码砍到 10%（~2,600 行）不可行。当前 80 个路由、14 个页面、36 个服务承载了鉴权、Key 计费、模型池、懒加载、共享算力、离线导入、GPU 换装、自更新回滚、崩溃上报等完整闭环；压到 10% 只能靠「换栈 + 删功能/降级」。本设计把「−90%」落在**部署产物与重复冗余**上，源码目标定为 −55~70%，并保留 P3 换栈选项供独立决策。

### 3.2 功能一个不能少：验收映射表

每个阶段必须跑通这张功能矩阵（共 18 项，P0~P6 每阶段结束全量回归）：

| # | 功能域 | 验收点 |
| --- | --- | --- |
| 1 | 统一推理 | `POST /` 的 `action=infer/jobs/chem`、幂等 `client_request_id`、流式 SSE |
| 2 | 模型池 | 预加载 / 懒加载 / 空闲卸载 / 默认模型 / 手动加载卸载 / 外部进程接管 |
| 3 | 硬件适配 | 首次硬件推荐、内存守卫、CPU/GPU 变体切换、离线 GPU 包导入、环境修复 |
| 4 | 作业队列 | 每模型独立队列、优先级、取消、超时、历史裁剪 |
| 5 | API Key | 创建/停用/轮换、每日配额、频率与并发限制、Key 积分与流水守恒 |
| 6 | 用量统计 | 今日/周期统计、按 Key/模型/来源维度、异常脱敏上报 |
| 7 | 共享算力 | 匿名/账号凭证自动签发、心跳/领取/上报、繁忙度、仅空闲接单、并发与缓冲、解绑 |
| 8 | 云端登录 | 内嵌 oauth-web 登录页、同源 `/api` 代理、设备码归属、自动换发凭证 |
| 9 | 模型安装 | 在线分片下载断点续传、官方 zip 离线导入、取消与残留清理、目录切换重启 |
| 10 | 模型调试 | 多模型调用测试、debug/status、作业日志展开 |
| 11 | 日志与反馈 | 日志搜索/暂停、事件上报、问题反馈 |
| 12 | 自更新 | 检查/下载/校验/备份/替换/重启/取消/回退/残留清理/自动下载开关 |
| 13 | 管理安全 | 首次设密码、改密、7 天会话、登录限流、`admin_guard` |
| 14 | 关于页 | 版本与环境、更新入口、自动下载开关、公网外链、Star 横幅记忆 |
| 15 | 开机自启与托盘 | Windows/Linux/macOS 自启注册与目录挪动自愈、托盘菜单 |
| 16 | 便携安装器 | 首次安装确认页、镜像测速、分片下载、退出码 42 衔接、演练模式 |
| 17 | Docker / 多平台 | `Dockerfile`、`start.sh`、Linux/macOS 路径与权限 |
| 18 | 文档站 | VitePress 指南/参考/工程文档与 GitHub Pages 发布 |

---

## 4. 潜在 BUG 全量审计

### 4.1 已修复（提交 `588affb` 及之前）

| # | 文件 | 问题 | 修复 |
| --- | --- | --- | --- |
| F1 | `core/util.js` | `confirmDialog` 无法感知取消，开关点击取消后 UI 与实际配置脱节 | 返回 `Promise<boolean>`，取消/失败自动回滚 |
| F2 | `core/state.js` | 加载失败横幅直接插 `e.message`，存在 HTML 注入 | `esc()` |
| F3 | `core/state.js` / `pages/about.js` | 异步检查返回时可能把「关于」页画到当前页 | `state.page` 守卫 |
| F4 | `core/state.js` | `paintZone` 32 位 FNV 哈希判重有碰撞风险且逐字符计算 | WeakMap 精确比对（46 KB HTML 232 µs→0.014 µs） |
| F5 | `self_update.py` | `_apply_zip` 未拦截 Windows 盘符路径 `C:/...` 且边校验边解压 | 先全量校验路径再落盘 |
| F6 | `store.py` / `admin.py` / `users.js` | 积分扣减超余额时只 clamp 余额不 clamp 流水 `delta` | 按实际扣减写流水并返回 `delta` |
| F7 | `pages/users.js` | 统计卡内嵌策略开关，信息展示与控制混排 | 控制项抽为独立「策略设置」条 |
| F8 | `app/main.py` | 路径穿越测试副产物曾覆盖 `app/main.py` | 从 HEAD 恢复并补「全量校验后再落盘」 |

### 4.2 本轮新发现（按优先级，含准确位置）

| # | 级别 | 位置 | 问题与复现 | 修复方案 |
| --- | --- | --- | --- | --- |
| N1 | **P0** | `app/services/self_update.py:_apply_zip` | 未拒绝 zip 符号链接条目（`external_attr >> 16` 的 `S_IFLNK`）；未限制单文件/总解压体积，8 GB 压缩包可构成解压炸弹 | 校验 `stat.S_ISLNK(mode)` 直接拒绝；累计 `file_size` 上限（如 2 GB）与压缩比上限；写入时 `shutil.copyfileobj(src, dst, 1024*1024)` 带计数中断 |
| N2 | **P0** | `app/services/rate_limit.py:acquire` | 每 300 s 直接 `_hits.clear()` 全量清空，活跃 Key 的 60 s 窗口被一并抹掉，可每 5 min 绕过限流 | 改为按条目过期时间逐 key 清理（`now - q[-1] > 120` 才删），保留活跃窗口 |
| N3 | **P0** | `app/services/auth.py:_FAILS` | 失败记录按客户端键累积且无容量上限，随机伪造客户端可致内存增长 | 定期 prune + 上限（如 4096 键）LRU/淘汰 |
| N4 | **P0** | `app/admin_ui/pages/settings.js:276,335,431` | `pollTorchSwitch` 等 3 处 `setInterval` 无 `teardown`、无最大重试次数，切换页面后仍持续轮询，完成回调可能操作已卸载 DOM | 为 `settings.js` 导出 `teardown()` 统一清理 3 个定时器；所有轮询增加 `state.page` 守卫与最大失败/超时次数 |
| N5 | **P1** | `app/main.py:cloud_api_proxy` | 每条 `/api/*` 请求新建 `httpx.AsyncClient`，无 TCP/TLS 连接池，登录页并发时握手开销高 | 模块级共享 `AsyncClient`（lifespan 关闭）；保留超时与错误映射 |
| N6 | **P1** | `app/main.py:_NoStoreStaticFiles` | 所有管理后台静态资源 `no-store` + 无 gzip，1.39 MB 每次全量重下 | 加 `GZipMiddleware(minimum_size=512)`；静态资源改 `public, max-age=0, must-revalidate`（依赖 ETag 304）；仅 `index.html` 保持 `no-store` |
| N7 | **P1** | `app/services/store.py:_connect` | 每次读写新建 SQLite 连接；高频事件上报与轮询下文件描述符与锁开销累积 | 引入线程局部读连接 + 写连接复用，保留 `_WRITE_LOCK` 与 WAL；启动时 `busy_timeout` 与 `wal_checkpoint` |
| N8 | **P1** | `app/api/routes/admin.py` `/settings` PUT | 多个配置键的读-改-写非原子，两个页面同时保存可能互相覆盖 | 单事务批量写；只更新请求体中出现的键（当前已按单键提交，但需契约约束） |
| N9 | **P1** | `app/services/provider_agent.py:210-243` | `reconfigure` 每次递增 generation 并启动 3 个线程，无已经被启动的重复判断兜底时可能并发起多组 | 以 `_generation` 为唯一令牌，启动线程前断言当前无同 generation 活跃线程；用 `threading.Event` 替代 0.25 s 轮询 sleep |
| N10 | **P1** | `app/admin_ui/core/state.js:silentRefresh` | 异常分支仅 `console.warn`，连续失败仍按固定间隔无限轮询，离线时后台持续发请求 | 连续失败 3 次退避到 15 s，服务恢复后重置；`document.hidden` 时暂停并监听 `visibilitychange` 立即补刷 |
| N11 | **P1** | `app/admin_ui/core/update.js:877` | `notifyTimer` 60 s 固定轮询 `/update/notify`，与服务Badge/侧栏横幅的 `checkUpdate` 重复检查 | 合并到统一事件流；无更新时降频到 5 min |
| N12 | **P2** | `scripts/bootstrap.py` / `download_model.py` | 多线程分片下载、镜像探测、断点续传、进度状态文件逻辑大量重复 | 抽 `scripts/_common.py`；**保持纯标准库**，不引入 `app.*` 依赖 |
| N13 | **P2** | `app/services/api_docs.py` / `admin_ui/pages/docs.js` | 鉴权规则在后端 `AUTH_NOTE`/`AUTH_RULES` 与前端折叠区双份维护，易漂移 | 前端只消费结构化 `auth.rules`，删除硬编码副本 |
| N14 | **P2** | `app/admin_ui/auth/assets/` | 66 个文件中 58 个不可达（190 KB，22.5%） | 引用图 dry-run 后清理，构建脚本增加产物清理步骤 |

### 4.3 五层质量防线（CI）

1. **静态层**：`ruff`（E/F/B/S/SIM）+ `node --check` + `ast.parse`；自定义 `scripts/check_admin_ui.py` 断言「`.stats-strip` 内不得含 `switch`/`button`」、所有 `?v=` 一致、无未转义 `data-*`、无裸 `setInterval` 无 teardown。
2. **契约层**：`pytest` 校验 `/admin/api/*` 响应 schema、每个 ViewModel 字段类型、管理接口 401 行为、关于页不出现 IP/下载地址。
3. **属性层**：`hypothesis` 测试 zip 路径/符号链接/解压上限、积分流水守恒（`sum(delta) == credits`）、限流窗口不越界、配置读写往返一致。
4. **E2E 层**：Playwright/agent-browser 覆盖 18 项功能矩阵 + 桌面 1600px / 窄屏 420px 布局 + 控制台零错误 + 零 404。
5. **混沌层**：worker 被 kill 后自动重启、云端断连重连、下载中断与恢复、更新失败回滚、SQLite WAL 损坏恢复。

---

## 5. 关键设计决策（ADR）

| ADR | 决策 | 理由 | 兼容层 |
| --- | --- | --- | --- |
| ADR-01 | BFF 按页聚合读 `/admin/api/view/:page`，但保留全部旧 REST 路由至少一个版本 | 轮询请求数 −80%~−92%，且外部脚本/旧缓存页面不失效 | `views` 只组合既有 service 函数，禁止复制业务规则 |
| ADR-02 | 写操作统一走 `/admin/api/command` 并带事件广播；旧 PUT/POST 保留并委托同一命令函数 | 保证单一事实源、幂等与 SSE 推送一致 | 命令层复用现有校验函数 |
| ADR-03 | 组件化优先采用「原生 ES Module + 自定义元素/模板函数」；Vite+TS 作为 P3 独立选项 | 保持网关零构建依赖、单文件夹部署；TS 构建会带来 Node 工具链与产物管理成本 | 两条路径共享同一 ViewModel 协议 |
| ADR-04 | 配置三套 Schema 合一为 `settings.py`，`boot_config` 保留只读/重启生效语义 | 消除设置页与后端字段漂移 | `cfg:*` 与 `rs:*` 键迁移一次性脚本 |
| ADR-05 | SQLite 保持单文件 WAL，不上 PostgreSQL/MySQL | 单文件夹零运维是产品核心卖点 | 常驻读连接 + 写锁 + 事务化流水 |
| ADR-06 | 静态缓存用 ETag 304 而非 `immutable` 长缓存 | `core/app.js?v=` 只有入口带版本号，相对 ES Module import 不带 `?v=`，长缓存会导致改代码后缓存不失效 | 仅 `index.html` 保持 `no-store` |
| ADR-07 | `scripts/bootstrap.py` 保持纯标准库独立实现 | 首次安装时 `runtime/python.exe` 尚不存在，不能 import `app.*` | 仅抽标准库公共模块，功能不耦合 |
| ADR-08 | 自更新采用「先全量预检 → 临时目录解压 → 原子替换 → 失败回滚」 | 杜绝半安装状态与路径逃逸 | 保留 `data/updates/state.json` 与回滚备份格式 |

---

## 6. 分阶段落地计划（P0 ~ P6）

> 每阶段结束必须跑通 §3.2 的 18 项功能矩阵，并交付「验收指标 + 回滚方式 + 门禁」。

### P0 · 无损清理与压缩基线（零功能风险）

- **目标**：立即可兑现传输与产物收益，补齐可观测基线。
- **改动**：`app/main.py`（gzip + ETag 缓存策略 + 共享 AsyncClient）、`app/admin_ui/auth/assets/`（引用图清理 58 个不可达文件）、`scripts/check_admin_ui.py`（资产与文案门禁）、`scripts/build-portable.py`（构建后清理不可达产物）。
- **验收**：管理后台静态传输 1,390 KB → ≤ 400 KB（gzip −71%）；重复访问静态资源 304 占比 100%；auth 产物 −22.5%；18 项功能全通过。
- **回滚**：`git revert` 单提交；`no-store` 可一行恢复。
- **门禁**：`curl --compressed -I` 校验 Content-Encoding 与 Cache-Control；引用图 dry-run 报告。

### P1 · 缺陷清零（P0/P1 BUG + CI 防线）

- **目标**：关闭 N1~N11，建立五层 CI 的前三层。
- **改动**：`self_update.py`、`rate_limit.py`、`auth.py`、`store.py`、`provider_agent.py`、`pages/settings.js`、`core/state.js`、`core/update.js`、`admin.py`。
- **验收**：恶意 zip（盘符/相对穿越/符号链接/解压炸弹）100% 拒绝且 `app/main.py` 字节不变；限流 5 min 边界不失效；`settings.js` 切页后 0 残留定时器；积分流水与余额恒等；`ruff` + `check_admin_ui.py` 零告警。
- **回滚**：按文件粒度 revert；SQLite 变更带自动备份。

### P2 · 聚合读 + 增量事件（已落地）

- **目标**：轮询请求数 −80%~−92%，首屏 6+ 请求 → 1~2 请求。
- **改动**：
  - 新增 `app/api/views.py`：`ViewBus`（revision 单调 + 128 条事件历史 + `Last-Event-ID` 补齐）、`build_view()` 只组合既有 `admin.py` 路由函数、`GET /admin/api/view/:page`、`GET /admin/api/events`（SSE，带 `Content-Encoding: identity` 绕开 gzip 缓冲）与 1.5 s 低频状态指纹采样线程；`main.py` 管理写操作成功后立即 `bus.bump("*")`。
  - 新增 `app/admin_ui/core/view-bundle.js`：fetch 流式 SSE 客户端（凭据仅走 `X-Admin-Token` Header，不进 URL query），160 ms 合并事件、断线指数退避重连并携带 `Last-Event-ID`。
  - `core/api.js` 增加 `VIEW_BUNDLE_ENABLED` **一行回滚开关**，把 12 个只读 GET 透明映射到 `/admin/api/view/:page` 并解包 `data`，页面 `load()`/`silent()` 零改动；`core/state.js` 订阅事件流，仅刷新受影响页面，兜底轮询降为 60 s；`core/update.js` 更新通知轮询 60 s → 5 min；`?v=0.6.17`。
- **验收（实测）**：
  - 12 个视图与旧 REST 路由字段逐项一致（剔除实时时间戳/内存采样），未知视图返回 404；未认证访问 view / events 均 401。
  - 浏览器空闲 20 s：**0 次**视图轮询、**0 次**新增 SSE 连接（单条长连接），对比基线 60~250 req/5 min 降幅 >95%。
  - 管理写操作后 2.5 s 内 SSE 触发 1 次增量视图刷新；13 个页面巡检 0 报错、0 个 ≥400 响应、0 条控制台错误。
  - 空闲 10 s revision 增量 0（已修复 `provider_agent.snapshot()` 刷新 `busy.ts` 造成的采样自触发）。
  - 聚合视图 TTFB 中位数 245 ms（overview），低于旧 `/admin/api/overview` 的 349 ms；150 ms 目标仍受硬件探测/SQLite 热路径限制，留待 P4。
  - 批量充值例外：走 `silent_view_broadcast()` 静默窗口（不 `bus.bump` 且采样吸收指纹），只由发起方 `loadPage()` 刷新，其他窗口不被动推送。
- **回滚**：`core/api.js` 的 `VIEW_BUNDLE_ENABLED` 改为 `false`，即回到原定时轮询路径，后端新路由可保留。

### P3 · 组件化与源码瘦身（−55~70%）

- **目标**：`admin.py` 拆域 + 4 个公共组件；`admin_ui` 去重。
- **改动**：`components/{stat-strip,switch-row,data-table,banner}.js`、`core/commands.js`；`pages/*.js` 全部改用组件；`admin.py` 按域拆分；`settings.py` 三合一 Schema；`scripts/_common.py`。
- **验收**：`.stats-strip` 内 0 个开关/按钮由组件 API + CI 双重锁死；`admin_ui` 行数 ≤ 3,500；`admin.py` 单文件 ≤ 600 行；风格一致性截图回归通过。
- **Vite+TS 分支**：仅在用户明确批准换栈后启动，输出独立构建目录与双路径灰度。

### P4 · 渲染与数据面优化

- **目标**：高频日志/作业表格虚拟化；SQLite 热路径优化。
- **改动**：`components/virtual-table.js`、`store.py` 读连接复用与分页索引、`job_manager.py` 队列事件驱动替代 sleep 轮询。
- **验收**：10,000 行日志滚动帧率 ≥ 55 fps；`/admin/api/logs` P95 ≤ 50 ms；SQLite 热路径单次 KV 读取 ≤ 0.1 ms。

### P5 · 可靠性与故障演练

- **目标**：混沌测试与自恢复闭环。
- **改动**：worker 崩溃/重启策略、云端断连退避、下载断点恢复、更新原子替换、CI 混沌套件。
- **验收**：§4.3 五层 CI 全绿；8 类故障注入自动恢复且数据无损坏。

### P6 · 灰度发版与固化

- **目标**：按 `docs/engineering/release.md` 发版，先本地 / 小范围灰度再全量。
- **验收**：版本号、tag、zip、endpoint、Docker 镜像一致；旧版本可回退；文档站同步更新。

---

## 7. 关键代码示例

### 7.1 压缩与 ETag 缓存中间件（P0）

```python
from starlette.middleware.gzip import GZipMiddleware

app.add_middleware(GZipMiddleware, minimum_size=512)

class _RevalidatingStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "public, max-age=0, must-revalidate"
        return resp
# index.html 仍是 no-store；相对 ES Module import 不带 ?v=，故不使用 immutable
```

### 7.2 聚合视图接口骨架（P2）

```python
@router.get("/view/{page}")
def view(page: str) -> dict:
    """按页聚合只读数据；禁止在此复制任何业务规则，只组合既有 service。"""
    builders = {
        "overview": _overview_view,
        "models": _models_view,
        "provider": _provider_view,
    }
    if page not in builders:
        raise AppError("未知视图", 404, "VIEW_NOT_FOUND")
    return {"ok": True, "page": page, "revision": next_revision(), "data": builders[page]()}
```

### 7.3 统计区组件 API 级约束（P3）

```js
// StatStrip 只接受 label / value / foot，不接受 actions / controls
export function StatStrip(items) {
  return '<div class="stats-strip">' + items.map(it =>
    '<div class="stat"><div class="stat-label">' + esc(it.label) + '</div>' +
    '<div class="stat-big">' + it.value + '</div>' +
    '<div class="stat-foot">' + (it.foot || '') + '</div></div>'
  ).join('') + '</div>';
}
// 策略开关统一由 PolicyBar 渲染，结构上不可能嵌进统计卡
```

### 7.4 zip 预检加固（P1）

```python
import stat
MAX_UNCOMPRESSED = 2 * 1024 ** 3

def _validate_zip_entry(info: zipfile.ZipInfo) -> None:
    name = info.filename.replace("\\", "/")
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        raise ValueError("更新包包含符号链接")
    if (name.startswith("/") or (len(name) >= 2 and name[1] == ":")
            or Path(name).is_absolute() or ".." in Path(name).parts):
        raise ValueError("更新包包含非法路径")
    if info.file_size > MAX_UNCOMPRESSED:
        raise ValueError("更新包单文件过大")
```

---

## 8. 风险与不做什么

- **不做**：把推理引擎从 Python worker 迁移到 Rust/C++（收益不可测、与「功能一个不少」脱钩）；上外部数据库/Redis（破坏单文件夹部署）；在没有明确批准前切 Vite+TS 重写。
- **必须防**：`core/app.js?v=` 是唯一带版本号的资源入口，任何 `immutable` 长缓存都会让未带 `?v=` 的子模块缓存失效困难；`scripts/bootstrap.py` 不能引入 `app.*`；清理 `auth/assets` 必须先做引用图 dry-run（含 `sw.js` 与懒加载路径）并保留 git 历史；SSE 在 WebView2 需支持 `Last-Event-ID` 续传。

---

## 9. 关联文档

- 发版流程：[release.md](./release.md)
- 安全策略：[security.md](./security.md)
- 目录结构与开发：[development.md](./development.md)
- 项目集群总设计（含云端后端）：`E:/retrosyn/docs/retrosyn/24-master-refactor-design.md`（**本文仅覆盖 model-backend**）
