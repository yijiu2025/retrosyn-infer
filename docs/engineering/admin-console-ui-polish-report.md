# 管理后台 UI 精修报告（第 3 轮 · 组件与代码级打磨）

> 范围：`app/admin_ui`（原生 ES Module，零构建）。本轮只做 UI 样式体系与交互/可访问性打磨，不改任何业务逻辑、接口与页面结构。
> 改动文件：`admin.css`、`core/util.js`、`core/state.js`、`core/app.js`、`index.html`（资源版本 `?v=0.6.22` → `?v=0.6.23`，确保浏览器不吃旧缓存）。

## 一、改了什么

### 1. 设计令牌（`admin.css` `:root`）

原有色板与圆角保持兼容，在此基础上补齐一套完整的语义令牌，后续任何组件都只引用令牌、不写魔法值：

| 类别 | 新增/调整 |
|---|---|
| 主色 | `--primary #4f6ef7`、新增 `--primary-hover #3f5be6`、`--ring rgba(79,110,247,.24)` 焦点光环 |
| 中性色 | `--bg #f3f4f7`、`--border #e4e7ec`、新增 `--border-strong #d3d8e0`、`--panel-3`、`--text #171a21`、`--text-2 #525a66`、`--muted #878e9a` |
| 圆角/字号 | `--radius 8px`、新增 `--radius-sm 6px` / `--radius-lg 12px`、`--fs-xs` |
| 阴影 | 新增 `--shadow-xs / sm / md`（配合原有 `--shadow-float`），卡片层级从"一刀切"改为三级递进 |
| 动效 | 新增 `--ease cubic-bezier(.2,.7,.3,1)`、`--dur .16s`；全局 `@media (prefers-reduced-motion: reduce)` 关闭过渡与动画 |

### 2. 全局与骨架

- 字体栈改为 `ui-sans-serif, -apple-system, "Segoe UI Variable Text", …`，数字统一 `font-variant-numeric: tabular-nums`；`html { color-scheme: light }`；`::selection` 主题色；`* { -webkit-tap-highlight-color: transparent }`；`button { font-family: inherit }`。
- 统一 `:focus-visible` 描边（键盘可见、鼠标不打扰）；`a.btn:hover` 去除下划线。
- 侧栏 212px，品牌 Logo 渐变 + 阴影，导航项选中指示条改为左侧 3px 绝对定位条（不再靠 padding 位移抖动），徽标 11px 等宽数字。
- 顶栏半透明 + `backdrop-filter` 毛玻璃，加载进度条改为渐变滑动；`.content` 留白重排（20/24/32px）。
- 骨架屏从纯色脉冲改为 shimmer 渐变扫光；760px 断点内边距收紧；420px 下侧栏自动收为纯图标栏。

### 3. 组件级精修

- **按钮 `.btn`**：min-height 32（`.sm` 27）、圆角 7、字重 500，补齐 hover / active / disabled / focus-visible 全状态。
- **卡片 / 统计条**：`.card / .stat / .group` padding 18、圆角 10、`--shadow-xs`；`.stat-big` 600 + 负字距；`.stats-strip` 圆角 10 + 阴影。
- **表格 `table.tbl`**：单元格 10×12、行 hover 过渡、表头 11px。
- **表单**：输入框统一 min-height 34，focus 时 `box-shadow: 0 0 0 3px var(--ring)` 光环；补齐 disabled / placeholder / hover 状态。
- **开关**：`.switch` 与 `.cfg-switch-row .track` 统一为 36×20、滑块选中左移 18px、支持 `:focus-visible`（并删除文件后部一份重复的旧开关规则）。
- **弹窗**：淡入 + `modalIn` 缩放动效；`body.modal-open` 锁背景滚动；头/体/脚重排；关闭按钮 28px 热区。
- **Toast**：改为 flex 布局 + 18px 语义图标 + `toastIn` 入场动画，新增 `.toast.warn` 配色，连续触发时重放动画。
- **其他**：`.pill`、`.check-pill`、`.banner`（同色系描边）、`.log-row` hover、`.lvl`、`.doc-tabs`、`.st-tabs/.st-tab`（选中渐变底）、`.st-skel` shimmer、柱状图渐变 + hover、`.meter/progress` 渐变填充、`.gate` 径向渐变背景与 16px 圆角登录卡、`.empty` 居中、文件末尾追加"第十轮 · 组件级细节一致性"区块统一 `#topModel/#topQueue`、`.account-btn`、`.ac-* / .ab-*`、`.cloud-line`、`.md-tbl`、`.st-tag` 等 20 余处零散圆角/阴影/过渡。

### 4. 交互与可访问性（JS / HTML）

| 改动 | 文件 | 说明 |
|---|---|---|
| 导航改为真实链接 | `index.html`、`core/app.js`、`core/state.js` | 14 个 `.nav-item` 由 `<a data-page>` 改为 `<a href="#page" data-page>`，链接可被键盘 Tab/Enter、可复制、可被辅助技术识别；点击仍由 `navigate()` 接管并 `preventDefault()`，不污染地址栏 hash |
| 当前页标注 | `core/state.js` | `navigate()` 同步 `aria-current="page"`，读屏可播报当前所在页面；`<nav aria-label="主导航">` |
| 跳转主内容链接 | `index.html` + CSS | 新增 `.skip-link`（聚焦时滑入可见），键盘用户可一键跳过侧栏；`#content` 加 `tabindex="-1"` |
| 弹窗键盘可达 | `core/util.js` | `openModal` 记录触发元素、自动聚焦主按钮（调用方已聚焦输入框时不抢占）；弹窗内实现 Tab/Shift+Tab 焦点陷阱；`Esc` 关闭；关闭后焦点归还触发元素；打开期间锁背景滚动 |
| 输入框默认体验 | `core/util.js` | `promptDialog` 打开后自动聚焦并全选默认文本，直接输入即可覆盖 |
| Toast 语义 | `core/util.js`、`index.html` | 按 `ok/error/warn/info` 选择图标并转义文本；`#toast` 加 `role="status" aria-live="polite"`，错误停留 4.2s、普通 2.4s |
| 图标与角色标注 | `core/util.js`、`index.html` | `icon()` 输出 `aria-hidden="true" focusable="false"`；静态 17 个内联图标同步补齐；`#modal` 用 `aria-labelledby` 指向标题、`#tokenGate` 补 `role="dialog" aria-modal="true"`、关闭按钮补 `aria-label`、登录错误区 `role="alert"`、顶部/登录/弹窗按钮补 `type="button"` |
| 缓存版本 | `index.html` | `?v=0.6.22` → `?v=0.6.23`（CSS 与入口 JS 同步） |

## 二、验证结果（真实执行，Chrome headless + CDP 驱动线上服务 `127.0.0.1:8001`）

### 1. 14 个页面全量巡检（1440×900，登录态）

| 指标 | 结果 |
|---|---|
| 页面加载 / 渲染 | 14/14 正常（标题、正文长度与改前一致，无内容丢失） |
| 控制台错误 / 未捕获异常 | **0** |
| `/admin/api/` 4xx/5xx 响应 | **0** |
| 页面级错误横幅 `.banner.err` | **0** |
| 横向溢出 `hOverflow` | 14 页全部 `false` |
| 设置页 4 个标签（运行环境 / 服务配置 / 账号与云端 / 反馈与安全） | 均可正常切换并截图 |

### 2. 交互与可访问性回归（脚本逐条断言）

| 检查项 | 结果 |
|---|---|
| 14 个导航项均为 `<a href="#…">`，仅当前 1 项带 `active` + `aria-current="page"`，其余 0 项残留 | ✅ |
| 点击「Key 管理」后 `aria-current` 正确迁移，`location.hash` 未被污染 | ✅ |
| Skip-link 聚焦后 `transform: none`、`top: 10px`，可见可点 | ✅ |
| 点击「新建 API Key」弹窗打开 → 初始焦点进入弹窗（主按钮「创建」）、`body.modal-open` 生效 | ✅ |
| 弹窗内 Shift+Tab / Tab 焦点不外逃（焦点陷阱生效） | ✅ |
| `Esc` 关闭弹窗 → 遮罩隐藏、滚动锁解除、焦点回到触发按钮 | ✅ |
| 空提交触发校验 Toast：`class="toast error"`、内含 `aria-hidden` SVG、文本「请输入名称」、`role=status aria-live=polite` | ✅ |
| 页面全部 20 个 `svg.ico` 均带 `aria-hidden="true"` | ✅ 20/20 |
| 420×860 窄屏：概览 / 系统设置 / 模型管理 / 运行日志 均无横向溢出（`scrollWidth == clientWidth == 420`） | ✅ |
| 交互回归过程中控制台错误 | **0** |

### 3. 截图对照

- 改前基线：`C:\Users\22701\AppData\Local\Temp\ui_before\`（17 张：14 页 + 设置 3 标签）
- 改后截图：`C:\Users\22701\AppData\Local\Temp\ui_after\`（17 页截图 + `modal-open.png` + `narrow-420-logs.png`）
- 巡检脚本：`C:\Users\22701\AppData\Local\Temp\cdp_shots.mjs`、`cdp_interact.mjs`（均为临时脚本，不进入仓库）

## 三、改动边界与说明

- **未改动**：任何 `pages/*.js` 的业务逻辑、`core/api.js`、后端接口与数据结构；页面文案与信息架构延续上一轮（侧栏 4 组 + 设置 4 标签）。
- **无需重启服务**：`admin.css` / `core/*.js` / `index.html` 由服务端按实时文件提供，改后刷新即生效（已通过重新加载验证）；资源版本号已 bump，老用户不会命中旧缓存。
- **已知样式约束**：`.btn` 等按组件类名统一覆盖，个别页面内联 `style` 仍优先生效（未逐个页面重写内联样式，保持最小改动）。
- **复验方法**：启动服务后打开 `http://127.0.0.1:8001/admin/`；或复跑上述两个脚本（需设置 `ADMIN_TOKEN`、`OUT_DIR`）。
