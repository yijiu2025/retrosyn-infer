# 管理后台第 6 轮：排版继续打磨 + 跨平台（Linux / macOS）核查报告

版本：前端静态资源 `?v=0.6.27`（`app/admin_ui/index.html`）
范围：概览页下半区（模型池 → 图表 → 服务信息 / 账号与云端）排版收口；Windows / Linux 实测 + macOS 静态审查。

## 一、本轮排版改动

| 位置 | 原问题 | 改动 |
|---|---|---|
| 模型池表格 | 6 列（模型 / 状态 / 进度 / 资源需求 / 最近耗时 / 最近使用），后两列经常同时是「—」，表头与内容疏密不均 | 合并为 5 列「模型 / 状态 / 进度 / 资源需求 / 最近调用」，最近调用显示为 `3.2 s · 5 分钟前`（两值用 ` · ` 连接，全无则 `—`）；≥1000px 时 `.tbl.ov-pool { table-layout: fixed }` + 列宽 25% / 14% / 21% / 20% / 20%，超长文本省略号；进度条 `width:100%; max-width:140px` |
| 服务信息卡 | `.ov-kv` 的 72px 标签列被后定义的 `.kv`（130px）覆盖，优先级 Bug，标签列过宽 | 改为 `.kv.ov-kv`，标签列固定 72px；≥1700px 时加 `cols2` 变成「标签/值 × 2 组」并排（访问地址｜版本 / 运行时长｜默认模型 / 接口鉴权），填满超宽卡片不留下半张空白 |
| 今日模型分布空态 | 空态只有一行文案，卡片下半部大面积空白 | 空态居中（`min-height:172px` + flex 纵向居中），并补一行「近 7 日共 N 次 · 日均 X 次」（数据来自 `usage_week_totals.total`） |
| 显存格无 GPU 兜底 | 写死「NVIDIA / CUDA」，在 macOS（Apple Silicon 无 NVIDIA GPU）和纯 CPU Linux 上措辞不准确 | 改为「未检测到可用 GPU · 将使用 CPU 推理」 |
| 全局字体栈 | 只列 Windows 字体，Linux / macOS 会退到默认衬线或无中文字体 | `body` 字体栈：`-apple-system, BlinkMacSystemFont, "Segoe UI Variable Text", "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", "WenQuanYi Micro Hei", "Helvetica Neue", Arial, sans-serif`；等宽栈补 `Menlo / Monaco / "DejaVu Sans Mono" / "Noto Sans Mono"` |
| 视口高度 | 仅 `100vh`，移动端浏览器地址栏伸缩时底部被裁 | `#app { min-height:100vh; min-height:100dvh }`、`.sidebar { height:100vh; height:100dvh }`（不支持 `dvh` 的旧内核自动回落到 `vh`） |

改动文件：`app/admin_ui/pages/overview.js`、`app/admin_ui/admin.css`、`app/admin_ui/index.html`（版本号 0.6.27）。

## 二、验证结果

### Windows（本机，Chrome headless + CDP，真实服务 127.0.0.1:8001）

- 7 个宽度（1920 / 1440 / 1280 / 1024 / 768 / 420 / 360）× 14 个页面：文档级横向溢出 0，控制台错误 0。
- `cdp_interact.mjs` 交互回归：通过（导航 `aria-current` 唯一、弹窗焦点陷阱与关闭后焦点归还、toast 错误态图标 `aria-hidden`、窄屏 420 四页无溢出），`ERRORS(0)`。
- `node --input-type=module --check pages/overview.js` 通过；`admin.css` 花括号 1330 对平衡。
- 截图：`%TEMP%\ui_ov_after3\{1920,1440,1280,1024,768,420,360}\overview.png`。

### Linux（云主机真机：Chromium headless + 本地静态 / mock API 服务，同一份 `admin_ui` 快照 + 实时抓取的 whoami / overview / cloud 数据）

为验证「不是只在 Windows 上能看」，把 `admin_ui` 与 4 份真实接口响应打包搬到 Linux 云主机，起 Node 静态 + mock 服务（`/admin/assets/*` 映射到 `admin_ui/*`，`/admin/api/view/overview`、`/admin/api/view/cloud`、`/admin/api/whoami` 返回真实快照），Chromium headless 通过 CDP 注入 `sessionStorage.rs_admin_token` 后访问 `/admin/`：

| 宽度 | 文档宽 / 视口 | 横向溢出 | 控制台错误 | 备注 |
|---|---|---|---|---|
| 1920 | 1920 / 1920 | 无 | 0 | 计算字体 `-apple-system, …, "Noto Sans CJK SC", …, sans-serif` 生效；中文正常（Noto Sans CJK）；服务信息 `cols2` 生效（`72px 291.5px 72px 291.5px`，3 行 82px）；模型池 5 列固定布局；账号卡三格积分完整显示 |
| 1440 | 1440 / 1440 | 无 | 0 | 资源四格并排、设备资源 / 图表 / 元信息逐层堆叠正常 |
| 1024 | 1024 / 1024 | 无 | 0 | 资源需求 `内存 3.4 G · 显存 2.3 G` 不拆行 |
| 768 | 768 / 768 | 无 | 0 | 侧栏折叠为 56px 图标栏；图表仍两列；元信息两卡纵向堆叠，高度自适应 |
| 420 | 420 / 420 | 无 | 0 | 统计 2 列 → 资源 1 列 → 模型池卡片化（每模型一块，含状态 / 进度 / 资源需求 / 最近调用） |

- 14 个导航页全量切换（1920 / 768 / 420）：文档级横向溢出 0（`overview, usage, jobs, logs, models, install, access, users, debug, docs, provider, account, settings, about`）。
- 额外布局审计（1920 / 1440 / 1024 / 768 / 420）：卡片内无元素贴边或被裁切、无 `scrollWidth > clientWidth` 的可见溢出元素。
- 截图：Linux 侧 `shots_linux/overview-{1920,1440,768,420}.png`（`overview-1920.png` 已随本轮交付）。

> 说明：Linux 验证中除 overview / cloud 外的其余页面只有 `{"ok":true}` 占位响应，因此其余 13 页只证明了「布局骨架在 Linux + Chromium 下不产生横向溢出、不报控制台错误」，未逐页核对真实业务数据渲染；业务数据渲染已在 Windows 真服务上完成全量验证。

### macOS：未实机验证（无可用 macOS 执行环境），仅做静态兼容审查

| 检查项 | 结论 |
|---|---|
| 字体 | 字体栈首位 `-apple-system` / `BlinkMacSystemFont` → macOS 使用 SF Pro + PingFang SC；等宽补了 `Menlo / Monaco`。不存在只列 Windows 字体导致回退到默认字体的情况 |
| 滚动条 | Chromium / Safari（支持 `::-webkit-scrollbar`）走 6px 细滚动条；Firefox 走 `@supports not selector(::-webkit-scrollbar)` 的 `scrollbar-width: thin`，两组互斥不冲突（Safari 15+ 支持 `@supports selector()`） |
| 毛玻璃 / 遮罩 | `backdrop-filter` 均带 `-webkit-backdrop-filter`；`mask-image` 带 `-webkit-mask-image`（第 1841 行） |
| 视口高度 | `100dvh` 带 `100vh` 回退；`env(safe-area-inset-bottom)` 已用于底部安全区 |
| 容器查询 / 现代 CSS | 未强依赖 `@container`（布局折叠由 JS 切 `.is-stacked` 类 + `@media` 视口兜底，且保留了 `@supports not (container-type: inline-size)` 兜底块）；未使用 `:has()`、`color-mix()`、`oklch()`、`@container` 强规则、`popover` 等 Safari 兼容门槛较高的特性 |
| JS API | 未见 `structuredClone` / `toSorted` / `toReversed` / `findLast` / `Object.groupBy` 等较新 API 的直接调用 |
| 平台相关功能 | 仅「原生文件 / 目录选择」依赖 Windows 对话框；`install.js`、`settings.js` 已用 `isWindowsClient()` 拦截，非 Windows 时给出 toast 提示（「当前系统不支持原生文件/目录选择，请…手动…/直接输入路径」），不会静默失败 |
| 已知风险（待实机确认） | ① Safari 的 `input[type=file]` 外观与 Chrome 略有差异，`.file-pick` 相关内边距可能需微调；② macOS 下滚动条默认悬浮，不自占宽度，内容宽度会比 Windows 略宽 6px（不影响布局，仅右缘对齐差几像素）；③ 未在 Safari 实测字体渲染与中英文混排基线 |

## 三、结论与未验证项

- 结论：本轮排版改动在 Windows 真实服务和 Linux 真机（Chromium）上均已实测通过，全宽铺满、无大面积空白、无横向溢出、无控制台错误。
- 未验证项：
  1. macOS 实机 / Safari 渲染（上述静态清单外，仍需在真机或 Safari 上跑一遍 1920 / 768 / 420 截图确认）。
  2. Firefox 未实测（只按 `@supports` 规则推断滚动条回退生效）。
  3. Linux 上除 overview / cloud 外的页面仅验证了布局骨架无溢出，未逐页接真实数据。
