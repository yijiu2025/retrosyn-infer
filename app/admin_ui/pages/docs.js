/* 接口文档（v0.6.38）：全屏 API 工作台 —— 侧栏目录 + 交互式参数/示例/错误检索 */
import { $, esc, icon, copyText, fillBaseUrl, SNIPPET_TITLES } from '../core/util.js';
import { api } from '../core/api.js';
import { state, navigate, renderIfChanged, paintZone } from '../core/state.js';

const DOC_TABS = [
  { key: 'models', label: '模型清单', icon: 'models', desc: '能力与资源边界' },
  { key: 'params', label: '请求参数', icon: 'settings', desc: '按推理模式筛选' },
  { key: 'response', label: '返回格式', icon: 'docs', desc: '信封与 JSON 示例' },
  { key: 'endpoints', label: '统一入口', icon: 'provider', desc: 'action 路由一览' },
  { key: 'errors', label: '错误码', icon: 'info', desc: '状态码与处理建议' },
  { key: 'snippets', label: '代码示例', icon: 'copy', desc: 'curl / JS / Python' },
  { key: 'cli', label: 'CLI 引擎', icon: 'cpu', desc: '预设与上游参数' },
];
const DOC_MODES = [
  { key: 'predict', label: '单步预测' },
  { key: 'search', label: '多步搜索' },
  { key: 'feasibility', label: '可行性评分' },
  { key: 'forward', label: '正向预测' },
];
const SNIPPET_ORDER = ['curl_infer', 'curl_predict', 'curl_search', 'curl_search_cli', 'js_fetch', 'python'];
const SAMPLE_TABS = [
  ['response', '返回示例'], ['request', '请求示例'],
  ['async_submit', '异步提交'], ['job_snapshot', '任务快照'],
];
const PRESETS = [
  { key: 'fast', strategy: '上游 CLI 等价（默认）', desc: '<code>retro_star + constant</code>、<code>prevent_repeat_mol_in_trees=true</code>；秒级、零落盘', tag: '默认' },
  { key: 'balanced', strategy: '复杂度启发式', desc: '<code>retro_star + complexity</code>，预算有限时更容易走通单条分支' },
  { key: 'broad', strategy: '广度优先', desc: '<code>bfs</code>，覆盖更全但模型调用预算消耗更快' },
  { key: 'verified', strategy: '正向过滤', desc: '在 <code>fast</code> 基础上启用独立正向模型过滤，返回 <code>acceptance_rate</code>' },
  { key: 'mcts', strategy: '蒙特卡洛树', desc: '<code>MolSetMCTS + MolSetGraph</code>，P-UCB 逐条模拟展开，复用逆向模型作 policy' },
  { key: 'pdvn', strategy: '双价值树', desc: '<code>PDVN_MCTS + AndOrGraph</code>，可合成性/成本双价值 + <code>c_dead</code> 死胡同惩罚' },
];

const arr = v => (Array.isArray(v) ? v : []);
const str = (v, d = '—') => (v === undefined || v === null || v === '' ? d : String(v));
const fmtGb = v => { const n = Number(v); return !isFinite(n) ? '—' : (Math.round(n * 10) / 10).toString(); };

// 可选接入地址：后端返回的本机 / 局域网地址 + 当前浏览器访问来源，去重
function baseChoices(d) {
  const origin = ((typeof location !== 'undefined' && location.origin) || '').replace(/\/+$/, '');
  const list = arr(d && d.access_urls).map(x => ({
    url: String((x && x.url) || '').replace(/\/+$/, ''),
    label: (x && x.label) || '地址',
    kind: (x && x.kind) || '',
  })).filter(x => x.url);
  if (origin && !list.some(x => x.url === origin)) list.unshift({ url: origin, label: '当前访问', kind: 'current' });
  return list;
}
function currentBase(d) {
  const choices = baseChoices(d);
  const picked = String(state.docsBase || '').replace(/\/+$/, '');
  if (picked && choices.some(x => x.url === picked)) return picked;
  const origin = ((typeof location !== 'undefined' && location.origin) || '').replace(/\/+$/, '');
  if (origin && choices.some(x => x.url === origin)) return origin;
  return choices.length ? choices[0].url : origin;
}
function endpointUrlOf(d) {
  const base = String(currentBase(d) || '').replace(/\/+$/, '');
  return base ? base + '/' : '';
}
function displayCode(text) {
  const d = ((state.data.docs || {}).docs) || {};
  return fillBaseUrl(String(text == null ? '' : text), currentBase(d) || ((typeof location !== 'undefined' && location.origin) || ''));
}

export async function load() {
  const data = await api('/admin/api/docs');
  if (state.page !== 'docs') return;
  state.data.docs = { docs: data };
  renderIfChanged('docs', state.data.docs);
}

/* ---------- 代码块与 JSON 着色 ---------- */
function hlJson(raw) {
  const re = /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false)\b|\b(null)\b|-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b/g;
  let out = '', last = 0, m;
  while ((m = re.exec(String(raw))) !== null) {
    out += esc(raw.slice(last, m.index));
    if (m[1]) out += '<span class="doc-hl-' + (m[2] ? 'key' : 'str') + '">' + esc(m[1]) + '</span>' + esc(m[2] || '');
    else if (m[3]) out += '<span class="doc-hl-bool">' + esc(m[3]) + '</span>';
    else if (m[4]) out += '<span class="doc-hl-null">' + esc(m[4]) + '</span>';
    else out += '<span class="doc-hl-num">' + esc(m[0]) + '</span>';
    last = re.lastIndex;
  }
  return out + esc(raw.slice(last));
}
function pretty(v) {
  if (typeof v === 'string') { try { return JSON.stringify(JSON.parse(v), null, 2); } catch (e) { return v; } }
  try { return JSON.stringify(v == null ? {} : v, null, 2); } catch (e) { return String(v == null ? '' : v); }
}
function codeBlock(raw, opts) {
  opts = opts || {};
  const text = displayCode(raw);
  const btn = opts.copyKey
    ? '<button type="button" class="btn sm doc-code-copy" data-doc-copy="' + esc(opts.copyKey) + '" title="复制示例">' + icon('copy') + '<span>复制</span></button>'
    : (opts.copy !== false ? '<button type="button" class="btn sm doc-code-copy" data-doc-copy-text="' + esc(text) + '" title="复制内容">' + icon('copy') + '<span>复制</span></button>' : '');
  const head = opts.label || btn
    ? '<div class="doc-code-head"><span class="doc-code-label">' + esc(opts.label || '代码') + '</span>' + btn + '</div>'
    : '';
  return '<div class="doc-code-block">' + head + '<pre class="docspre doc-code-pre' + (opts.json ? ' doc-json' : '') + '">' +
    (opts.json ? hlJson(text) : esc(text)) + '</pre></div>';
}

/* ---------- 通用页面部件 ---------- */
function secHead(title, subHtml, actionsHtml) {
  return '<div class="doc-sec-head"><div class="doc-sec-title"><h3>' + esc(title) + '</h3>' +
    (subHtml ? '<p>' + subHtml + '</p>' : '') + '</div>' +
    (actionsHtml ? '<div class="doc-sec-actions">' + actionsHtml + '</div>' : '') + '</div>';
}
function docModeTabs(active, attr) {
  return '<div class="doc-modes" role="tablist" aria-label="推理模式">' + DOC_MODES.map(m => {
    const on = m.key === active;
    return '<button type="button" class="doc-mode-btn' + (on ? ' active' : '') + '" role="tab" aria-selected="' + (on ? 'true' : 'false') +
      '" data-' + attr + '="' + m.key + '">' + m.label + '</button>';
  }).join('') + '</div>';
}
function modeHint(mode) {
  const params = arr(mode.params), schema = Object.keys(mode.result_schema || {});
  return '<div class="doc-mode-hint"><div class="doc-mode-hint-main"><b>' + esc(str(mode.title)) + '</b>' +
    '<span>' + esc(str(mode.desc)) + '</span></div><div class="doc-mode-hint-tags">' +
    '<span class="pill blue">' + esc(str(mode.default_model)) + '</span>' +
    '<span class="pill">' + params.length + ' 个参数</span>' +
    '<span class="pill">' + schema.length + ' 个返回字段</span></div></div>';
}
function chip(cat, label, n, active) {
  return '<button type="button" class="doc-chip' + (active ? ' active' : '') + '" data-doc-cat="' + esc(cat) +
    '" aria-pressed="' + (active ? 'true' : 'false') + '">' + esc(label) +
    (n !== undefined ? '<span class="doc-chip-n">' + n + '</span>' : '') + '</button>';
}
function chipsHtml(list) {
  return '<div class="doc-chips" role="group" aria-label="分类筛选">' +
    list.map((c, i) => chip(c[0], c[1], c[2], i === 0)).join('') + '</div>';
}
function toolbarHtml(placeholder, chips, total, showSearch) {
  const search = showSearch
    ? '<label class="doc-search">' + icon('search') + '<input type="search" data-doc-filter placeholder="' + esc(placeholder || '筛选…') +
      '" autocomplete="off" spellcheck="false" aria-label="' + esc(placeholder || '筛选') + '"></label>'
    : '';
  return '<div class="doc-toolbar">' + search + chipsHtml(chips) +
    '<span class="doc-count" data-doc-count>' + total + ' / ' + total + '</span></div>';
}
function applyDocFilter(scope) {
  if (!scope) return;
  const input = scope.querySelector('[data-doc-filter]');
  const q = (input && input.value ? input.value : '').trim().toLowerCase();
  const activeChip = scope.querySelector('.doc-chips .doc-chip.active');
  const cat = activeChip ? activeChip.getAttribute('data-doc-cat') : 'all';
  const rows = Array.prototype.slice.call(scope.querySelectorAll('[data-filter-row]'));
  let shown = 0;
  rows.forEach(r => {
    const cats = (r.getAttribute('data-cat') || '').split(/\s+/);
    const okCat = cat === 'all' || cats.indexOf(cat) >= 0;
    const okQ = !q || (r.getAttribute('data-filter-text') || '').toLowerCase().indexOf(q) >= 0;
    const show = okCat && okQ;
    r.classList.toggle('hidden', !show);
    if (show) shown += 1;
  });
  const count = scope.querySelector('[data-doc-count]');
  if (count) count.textContent = shown + ' / ' + rows.length;
  const empty = scope.querySelector('[data-doc-empty]');
  if (empty) empty.classList.toggle('hidden', shown > 0);
}
function emptyHtml(text) {
  return '<div class="doc-empty hidden" data-doc-empty>' + esc(text) + '</div>';
}
function modeOf(modes) {
  return arr(modes).filter(m => m && m.mode === state.docsMode)[0] || arr(modes)[0] || {};
}

/* ---------- 顶部概览卡 ---------- */
function buildHead(d) {
  const auth = d.auth || {}, models = arr(d.models);
  const curBase = String(currentBase(d) || '').replace(/\/+$/, '');
  const choices = baseChoices(d);
  const activeChoice = choices.filter(c => c.url === curBase)[0] || choices[0] || { label: '地址', url: curBase };
  const endpointUrl = endpointUrlOf(d);
  const ready = models.filter(m => m.state === 'ready').length;
  const loading = models.filter(m => m.state === 'loading').length;
  const installed = models.filter(m => m.installed).length;
  const lazyModels = arr(d.lazy_models);
  const dev = d.device || {}, gpu = dev.gpu || {}, mem = dev.memory || {}, cpu = dev.cpu || {};
  const gpuName = gpu.name ? String(gpu.name).replace(/^NVIDIA\s+/i, '').replace(/^GeForce\s+/i, '') : '';
  const vramGb = dev.gpu_vram_total_gb != null ? dev.gpu_vram_total_gb : (gpu.memory_total_mb ? gpu.memory_total_mb / 1024 : null);
  const gpuValue = gpuName ? gpuName + (vramGb ? ' · ' + fmtGb(vramGb) + ' GB' : '') : 'CPU 推理';
  const memSub = mem.total_gb != null
    ? '内存 ' + fmtGb(mem.total_gb) + ' GB' + (mem.available_gb != null ? '（可用 ' + fmtGb(mem.available_gb) + ' GB）' : '')
    : (cpu.cores ? cpu.cores + ' 核 CPU' : '本机运行');
  const modelValue = ready > 0 ? ready + ' 个就绪' : (loading > 0 ? loading + ' 个加载中' : '暂无就绪模型');
  const modelSub = installed + ' / ' + models.length + ' 已安装 · 懒加载' + (d.lazy_load ? '开' : '关') +
    (d.lazy_load && lazyModels.length ? '（' + lazyModels.length + ' 个可自动加载）' : '');
  const defaultModelSub = '允许切换：' + (d.allow_model_switch ? '是' : '否') +
    (d.idle_unload_s ? ' · 空闲卸载 ' + d.idle_unload_s + 's' : '');
  const addrMenu = choices.map(c => {
    const on = c.url === curBase;
    return '<button type="button" role="option" aria-selected="' + (on ? 'true' : 'false') + '" class="doc-addr-opt' + (on ? ' active' : '') +
      '" data-doc-base="' + esc(c.url) + '"><span class="doc-addr-opt-main"><span class="doc-addr-tag">' + esc(c.label) +
      '</span><span class="mono">' + esc(c.url) + '</span></span>' + (on ? icon('check') : '') + '</button>';
  }).join('') +
    (!d.lan_enabled
      ? '<div class="doc-addr-hint">仅本机可访问' +
        (arr(d.lan_urls).length ? '，开启后局域网可用 <code>' + esc(arr(d.lan_urls)[0].url) + '</code>' +
          (arr(d.lan_urls).length > 1 ? ' 等 <b>' + arr(d.lan_urls).length + '</b> 个地址' : '') : '') +
        ' · <button type="button" class="link-btn" data-nav="settings" data-settings-tab="app" data-settings-focus="HOST">开启局域网访问</button></div>'
      : '<div class="doc-addr-hint">共 ' + choices.length + ' 个可用地址 · 切换后示例与复制同步</div>');
  const authLine = auth.required
    ? '<code>' + esc(auth.header || 'Authorization: Bearer <API Key>') + '</code>' +
      (auth.alt_header ? ' <span class="doc-or">或</span> <code>' + esc(auth.alt_header) + '</code>' : '')
    : '免鉴权';
  const avail = arr(d.available_models).join(' / ') || '无';
  const lazyList = arr(d.lazy_models).join(' / ');
  const rules = arr(auth.rules);
  return '<div class="card doc-hero">' +
    '<div class="doc-hero-row">' +
      '<div class="doc-hero-id"><span class="doc-hero-ico">' + icon('docs') + '</span><div class="doc-hero-title-wrap">' +
        '<div class="doc-hero-title"><h2>接口文档</h2>' +
          '<span class="pill blue">' + esc(str(d.protocol || 'RSIP v1')) + ' · v' + esc(str(d.version)) + '</span>' +
          '<span class="pill ' + (auth.required ? 'green' : 'orange') + '">' + (auth.required ? 'API Key 鉴权已开启' : '免鉴权') + '</span>' +
          '<span class="pill">' + (d.lazy_load ? '懒加载开' : '懒加载关') + '</span>' +
        '</div><div class="doc-hero-sub">实时读取服务端配置 · 统一入口按 <code>action</code> 路由</div>' +
      '</div></div>' +
      '<div class="doc-hero-actions">' +
        '<details class="doc-addr-switch">' +
          '<summary title="切换接入地址，示例与复制同步更新">' + icon('provider', 'doc-addr-lead') +
            '<span class="doc-addr-cur"><span class="doc-addr-tag">' + esc(activeChoice.label) + '</span><span class="mono">' + esc(curBase || '未配置') + '</span></span>' +
            icon('chevron', 'doc-addr-chev') +
          '</summary>' +
          '<div class="doc-addr-menu" role="listbox" aria-label="接入地址">' +
            '<div class="doc-addr-menu-title">选择接入地址</div>' + addrMenu +
          '</div>' +
        '</details>' +
        '<button type="button" class="btn sm ghost" data-nav="settings" data-settings-tab="app" data-settings-focus="HOST" title="前往 系统设置 → 监听地址 / 端口">' +
          icon('settings') + '<span>接口设置</span></button>' +
        '<button type="button" class="btn primary sm" data-doc-copy="curl_infer" title="复制统一入口 cURL 示例">' +
          icon('copy') + '<span>复制 cURL 示例</span></button>' +
      '</div>' +
    '</div>' +
    '<div class="doc-metrics">' +
      '<div class="doc-metric"><div class="doc-metric-label">当前入口</div>' +
        '<div class="doc-metric-value"><span class="doc-method">POST</span><span class="mono doc-url">' + esc(endpointUrl || '/') + '</span>' +
        '<button type="button" class="doc-metric-copy" data-doc-copy-text="' + esc(endpointUrl || '') + '" title="复制入口地址" aria-label="复制入口地址">' + icon('copy') + '</button></div>' +
        '<div class="doc-metric-sub">所有服务共用此地址</div></div>' +
      '<div class="doc-metric"><div class="doc-metric-label">默认模型</div>' +
        '<div class="doc-metric-value"><code class="api-code">' + esc(str(d.default_model)) + '</code></div>' +
        '<div class="doc-metric-sub" title="' + esc(defaultModelSub) + '">' + esc(defaultModelSub) + '</div></div>' +
      '<div class="doc-metric"><div class="doc-metric-label">模型可用性</div>' +
        '<div class="doc-metric-value">' + esc(modelValue) + '</div>' +
        '<div class="doc-metric-sub" title="' + esc(modelSub) + '">' + esc(modelSub) + '</div></div>' +
      '<div class="doc-metric" title="' + esc(str(d.device_summary)) + '"><div class="doc-metric-label">' + icon('gpu') + '运行设备</div>' +
        '<div class="doc-metric-value">' + esc(gpuValue) + '</div>' +
        '<div class="doc-metric-sub">' + esc(memSub + (cpu.cores ? ' · ' + cpu.cores + ' 核' : '')) + '</div></div>' +
    '</div>' +
    '<details class="doc-hero-more"><summary>' + icon('chevron', 'doc-more-chev') +
      '<span>鉴权、计费与运行环境</span><span class="doc-hero-more-hint">认证 Header · 设备摘要 · ' + rules.length + ' 条计费规则</span></summary>' +
      '<div class="doc-hero-more-body"><div class="doc-kv-grid">' +
        '<div class="doc-kv-item wide"><span class="k">鉴权方式</span><span class="v">' + authLine + '</span></div>' +
        '<div class="doc-kv-item"><span class="k">默认模型</span><span class="v"><code class="api-code">' + esc(str(d.default_model)) + '</code> · 允许切换：' + (d.allow_model_switch ? '是' : '否') + '</span></div>' +
        '<div class="doc-kv-item"><span class="k">模型可用性</span><span class="v">已就绪 <code>' + esc(avail) + '</code>' +
          (lazyList ? ' · 可懒加载 <code>' + esc(lazyList) + '</code>' : '') + '</span></div>' +
        (auth.provider_note ? '<div class="doc-kv-item"><span class="k">共享算力</span><span class="v">' + esc(auth.provider_note) + '</span></div>' : '') +
        '<div class="doc-kv-item wide"><span class="k">当前设备</span><span class="v">' + esc(str(d.device_summary)) + '</span></div>' +
      '</div>' +
      (rules.length ? '<ul class="doc-auth-rules">' + rules.map(r => '<li>' + esc(r) + '</li>').join('') + '</ul>' : '') +
      '</div></details>' +
  '</div>';
}

/* ---------- 侧栏目录 ---------- */
function buildNav(d) {
  const models = arr(d.models), modes = arr(d.modes);
  const totalParams = modes.reduce((n, m) => n + arr(m.params).length, 0);
  const counts = {
    models: models.length, params: totalParams, response: modes.length,
    endpoints: arr(d.actions).length, errors: arr(d.error_codes).length,
    snippets: Object.keys(d.snippets || {}).length, cli: arr(d.upstream_param_map).length,
  };
  const active = DOC_TABS.some(t => t.key === state.docsTab) ? state.docsTab : 'models';
  return '<div class="doc-side-title">文档目录</div><nav class="doc-nav" aria-label="接口文档目录">' +
    DOC_TABS.map(t => {
      const on = t.key === active;
      const n = counts[t.key];
      return '<button type="button" class="doc-nav-item' + (on ? ' active' : '') + '" data-doc-tab="' + t.key + '"' +
        ' aria-current="' + (on ? 'page' : 'false') + '">' + icon(t.icon) +
        '<span class="doc-nav-text"><span class="doc-nav-label">' + t.label + '</span><span class="doc-nav-desc">' + t.desc + '</span></span>' +
        (n !== undefined ? '<span class="doc-nav-badge">' + n + '</span>' : '') + '</button>';
    }).join('') +
    '</nav><div class="doc-side-foot"><div class="doc-side-foot-title">相关入口</div><div class="doc-side-links">' +
      '<button type="button" class="doc-side-link" data-doc-nav="users">' + icon('users') + '<span>Key 管理</span></button>' +
      '<button type="button" class="doc-side-link" data-doc-nav="usage">' + icon('usage') + '<span>用量管理</span></button>' +
      '<button type="button" class="doc-side-link" data-doc-nav="access">' + icon('access') + '<span>接入指南</span></button>' +
    '</div></div>';
}

/* ---------- 各内容页 ---------- */
function bodyModels(d, endpointUrl) {
  const models = arr(d.models);
  const retro = models.filter(m => m.tier !== 'forward').length;
  const forward = models.length - retro;
  const chips = [['all', '全部', models.length], ['retro', '逆向', retro], ['forward', '正向', forward]];
  const statePill = m => {
    if (m.state === 'ready') return '<span class="pill green">已就绪</span>';
    if (m.state === 'loading') return '<span class="pill blue">加载中</span>';
    return m.installed ? '<span class="pill">未加载</span>' : '<span class="pill orange">未安装</span>';
  };
  const cards = models.map(m => {
    const cat = m.tier === 'forward' ? 'forward' : 'retro';
    const modes = arr(m.modes);
    const txt = [m.label, m.key, m.desc, m.tier, modes.join(' '), m.dirname].join(' ');
    return '<article class="doc-model-card" data-filter-row data-cat="' + cat + '" data-filter-text="' + esc(txt.toLowerCase()) + '">' +
      '<div class="doc-model-head"><div class="doc-model-name">' + esc(str(m.label)) + '</div>' + statePill(m) + '</div>' +
      '<div class="doc-model-key"><code>' + esc(str(m.key)) + '</code>' +
        (m.is_default ? '<span class="pill blue">默认</span>' : '') + (m.recommended ? '<span class="pill green">硬件推荐</span>' : '') +
        '<span class="doc-model-kind">' + (m.tier === 'forward' ? '正向模型' : '逆向模型') + '</span></div>' +
      '<p class="doc-model-desc" title="' + esc(str(m.desc)) + '">' + esc(str(m.desc)) + '</p>' +
      '<div class="doc-model-metrics">' +
        '<div><span>峰值内存</span><b>' + esc(m.est_memory_gb) + ' GB</b></div>' +
        '<div><span>峰值显存</span><b>' + esc(m.est_vram_gb) + ' GB</b></div>' +
        '<div><span>首次加载</span><b>约 ' + esc(m.est_load_s) + ' s</b></div>' +
        '<div><span>能力档</span><b>' + esc(m.capability) + '</b></div>' +
      '</div>' +
      '<div class="doc-model-tags">' + modes.map(x => '<span class="doc-tag">' + esc(x) + '</span>').join('') +
        '<span class="doc-tag ' + (m.cli_supported ? 'ok' : 'off') + '">CLI ' + (m.cli_supported ? '支持' : '不支持') + '</span>' +
        (m.lazy_loadable ? '<span class="doc-tag ok">可懒加载</span>' : '') + '</div>' +
      (m.hardware_reason ? '<div class="doc-model-warn" title="' + esc(m.hardware_reason) + '">' + icon('info') + '<span>' + esc(m.hardware_reason) + '</span></div>' : '') +
      '<div class="doc-model-dir" title="模型目录">' + icon('folder') + '<code>' + esc(str(m.dirname)) + '</code></div>' +
    '</article>';
  }).join('');
  return secHead('模型清单与能力边界', esc(models.length + ' 个模型 · 当前就绪 ' + models.filter(m => m.state === 'ready').length + ' 个 · 默认 ' + str(d.default_model)),
      '<span class="pill blue">POST ' + esc(endpointUrl || '/') + '</span>') +
    '<div class="doc-filter-scope">' + toolbarHtml('', chips, models.length, false) +
    (models.length ? '<div class="doc-model-grid">' + cards + '</div>' : '<div class="doc-empty">暂无模型数据</div>') +
    emptyHtml('没有匹配的模型') + '</div>';
}

function bodyParams(d, endpointUrl) {
  const modes = arr(d.modes);
  const m = modeOf(modes);
  const activeKey = m.mode || state.docsMode;
  const params = arr(m.params);
  const required = params.filter(p => p.required).length;
  const chips = [['all', '全部', params.length], ['required', '必填', required], ['optional', '可选', params.length - required]];
  const rows = params.map(p => {
    const constraint = p.enum && p.enum.length ? '枚举：' + p.enum.join(' / ') : (p.type === 'bool' ? 'true / false' : (p.min !== undefined && p.min !== null ? p.min + ' ~ ' + p.max + (p.type === 'float' ? '（浮点）' : '') : (p.type === 'str_list' ? '字符串数组或点号分隔 SMILES' : (p.type === 'steps' ? '数组或单条对象' : '字符串'))));
    let defCell = '<span class="pill red">必填</span>';
    if (!p.required) {
      const dv = p.default;
      defCell = (dv === '' || dv === undefined || dv === null) ? '—' : (Array.isArray(dv) ? '[]' : '<code>' + esc(String(dv)) + '</code>');
    }
    const cat = p.required ? 'required' : 'optional';
    const txt = [p.name, p.type, p.desc, constraint].join(' ');
    return '<tr data-filter-row data-cat="' + cat + '" data-filter-text="' + esc(txt.toLowerCase()) + '">' +
      '<td class="doc-param-name"><code>' + esc(p.name) + '</code></td>' +
      '<td class="mono small" data-label="类型">' + esc(p.type) + '</td>' +
      '<td data-label="默认值">' + defCell + '</td>' +
      '<td class="doc-param-rule" data-label="取值约束">' + esc(constraint) + '</td>' +
      '<td data-label="说明">' + esc(str(p.desc)) + '</td></tr>';
  }).join('');
  return secHead('请求参数', 'POST ' + esc(endpointUrl || '/') + ' · <code>action=infer</code> · 当前模式「' + esc(str(m.title)) + '」',
      '<button type="button" class="btn sm" data-doc-copy-text="' + esc(JSON.stringify(m.example_request || {}, null, 2)) + '">' + icon('copy') + '<span>复制请求体</span></button>') +
    '<div class="doc-mode-bar">' + docModeTabs(activeKey, 'doc-mode') + modeHint(m) + '</div>' +
    '<div class="doc-filter-scope">' + toolbarHtml('搜索字段 / 类型 / 说明，例如 smiles、preset、time_limit', chips, params.length, true) +
    '<div class="doc-table-scroll"><table class="tbl doc-tbl"><thead><tr><th>字段</th><th>类型</th><th>默认值</th><th>取值约束</th><th>说明</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="5" class="doc-td-empty">该模式没有额外参数</td></tr>') + '</tbody></table></div>' +
    emptyHtml('没有匹配的参数，试试清空搜索或切换为「全部」') + '</div>' +
    '<div class="doc-foot-note">' + icon('info') + '<span>顶层字段：<code>action</code>（默认 infer）、<code>mode</code>、<code>model</code>、<code>client_request_id</code>（幂等去重）；异步用 <code>action=jobs</code>。</span></div>';
}

function bodyResponse(d) {
  const modes = arr(d.modes), env = d.envelope || {};
  const m = modeOf(modes);
  const activeKey = m.mode || state.docsMode;
  const sync = env.sync || {};
  const syncKeys = Object.keys(sync);
  const schema = m.result_schema || {};
  const schemaKeys = Object.keys(schema);
  const sampleKey = SAMPLE_TABS.some(t => t[0] === state.docsSample) ? state.docsSample : 'response';
  const sampleVal = sampleKey === 'request' ? m.example_request : (sampleKey === 'async_submit' ? env.async_submit : (sampleKey === 'job_snapshot' ? env.job_snapshot : m.example_response));
  const sampleLabel = (SAMPLE_TABS.filter(t => t[0] === sampleKey)[0] || SAMPLE_TABS[0])[1];
  const defs = (obj, keys) => keys.length
    ? '<div class="doc-def doc-def-scroll">' + keys.map(k => '<div class="doc-def-row"><code>' + esc(k) + '</code><span>' + esc(str(obj[k])) + '</span></div>').join('') + '</div>'
    : '<div class="doc-empty">暂无字段说明</div>';
  return secHead('返回格式', '统一响应信封 + 「' + esc(str(m.title)) + '」result 结构 · 可切换示例与复制',
      '<span class="pill blue">' + (syncKeys.length + schemaKeys.length) + ' 个字段</span>') +
    '<div class="doc-mode-bar">' + docModeTabs(activeKey, 'doc-mode') + modeHint(m) + '</div>' +
    '<div class="doc-resp-grid">' +
      '<div class="doc-resp-col">' +
        '<div class="doc-block-title">统一响应信封 <span class="pill">' + syncKeys.length + ' 字段</span></div>' + defs(sync, syncKeys) +
        '<div class="doc-block-title">result 字段 <span class="pill blue">' + schemaKeys.length + ' 字段</span></div>' + defs(schema, schemaKeys) +
      '</div>' +
      '<div class="doc-resp-col">' +
        '<div class="doc-sample-tabs" role="tablist" aria-label="示例类型">' + SAMPLE_TABS.map(t =>
          '<button type="button" class="doc-sample-tab' + (t[0] === sampleKey ? ' active' : '') + '" role="tab" aria-selected="' + (t[0] === sampleKey ? 'true' : 'false') +
          '" data-doc-sample="' + t[0] + '">' + t[1] + '</button>').join('') + '</div>' +
        codeBlock(pretty(sampleVal), { label: sampleLabel + ' · JSON', json: true }) +
      '</div>' +
    '</div>' +
    '<div class="doc-foot-note">' + icon('info') + '<span>异步：<code>action=jobs</code> 提交 → <code>action=job</code> 查询 → <code>action=job/events</code> SSE 推送 snapshot / progress / log / done，支持 <code>Last-Event-ID</code> 续传。</span></div>';
}

function actionKey(action) {
  const m = String(action || '').match(/^[A-Za-z0-9_\/]+/);
  return m ? m[0] : String(action || '');
}
function actionGroup(action) {
  const a = actionKey(action).toLowerCase();
  if (/^(infer|predict|search|feasibility|forward)$/.test(a)) return 'infer';
  if (a.indexOf('models') === 0) return 'model';
  if (a.indexOf('job') === 0) return 'job';
  if (a.indexOf('chem/') === 0) return 'chem';
  return 'status';
}
function bodyEndpoints(d, endpointUrl) {
  const actions = arr(d.actions);
  const groups = [['infer', '推理'], ['model', '模型'], ['job', '作业'], ['chem', '化学'], ['status', '状态']];
  const chips = [['all', '全部', actions.length]].concat(groups.map(g => [g[0], g[1], actions.filter(a => actionGroup(a.action) === g[0]).length]).filter(g => g[2] > 0));
  const rows = actions.map(ep => {
    const cat = actionGroup(ep.action);
    const authRequired = String(ep.auth || '').indexOf('是') === 0;
    const key = actionKey(ep.action);
    const payload = JSON.stringify({ action: key });
    return '<div class="doc-ep-row" data-filter-row data-cat="' + cat + '" data-filter-text="' + esc((ep.action + ' ' + ep.desc + ' ' + ep.auth).toLowerCase()) + '">' +
      '<div class="doc-ep-main"><div class="doc-ep-code"><code>' + esc(ep.action) + '</code>' +
        '<span class="pill ' + (authRequired ? 'green' : 'orange') + '">' + (authRequired ? '需 API Key' : '免鉴权') + '</span></div>' +
        '<div class="doc-ep-desc">' + esc(str(ep.desc)) + '</div></div>' +
      '<button type="button" class="btn sm doc-icon-btn" data-doc-copy-text="' + esc(payload) + '" title="复制 ' + esc(payload) + '" aria-label="复制 action 参数">' + icon('copy') + '</button>' +
    '</div>';
  }).join('');
  return secHead('唯一接口与服务参数', 'POST ' + esc(endpointUrl || '/') + ' · 用 <code>action</code> 选择服务，其余参数随服务变化',
      '<button type="button" class="btn sm" data-doc-copy-text="' + esc('{"action":"models/available"}') + '">' + icon('copy') + '<span>复制查询模型</span></button>') +
    '<div class="doc-filter-scope">' + toolbarHtml('搜索 action 或说明，例如 chem、job、health', chips, actions.length, true) +
    (actions.length ? '<div class="doc-ep-list">' + rows + '</div>' : '<div class="doc-empty">暂无端点数据</div>') +
    emptyHtml('没有匹配的 action') + '</div>';
}

function bodyErrors(d) {
  const errors = arr(d.error_codes);
  const catOf = er => { const m = String(er.code || '').match(/^\d{3}/); return m ? m[0][0] + 'xx' : 'other'; };
  const chips = [['all', '全部', errors.length], ['4xx', '4xx 请求', errors.filter(e => catOf(e) === '4xx').length], ['5xx', '5xx 服务端', errors.filter(e => catOf(e) === '5xx').length]]
    .filter(c => c[0] === 'all' || c[2] > 0);
  const rows = errors.map(er => {
    const cat = catOf(er);
    return '<div class="doc-err-row" data-filter-row data-cat="' + cat + '" data-filter-text="' + esc((er.code + ' ' + er.desc).toLowerCase()) + '">' +
      '<code class="doc-err-code' + (cat === '5xx' ? ' is-5xx' : '') + '">' + esc(er.code) + '</code>' +
      '<span class="doc-err-desc">' + esc(str(er.desc)) + '</span>' +
      '<button type="button" class="btn sm doc-icon-btn" data-doc-copy-text="' + esc(er.code) + '" title="复制错误码" aria-label="复制错误码">' + icon('copy') + '</button>' +
    '</div>';
  }).join('');
  return secHead('错误码', errors.length + ' 条 · 按 HTTP 状态快速筛选并复制错误码',
      '<span class="pill green">4xx</span><span class="pill red">5xx</span>') +
    '<div class="doc-filter-scope">' + toolbarHtml('搜索错误码或说明，例如 403、配额、内存', chips, errors.length, true) +
    (errors.length ? '<div class="doc-err-list">' + rows + '</div>' : '<div class="doc-empty">暂无错误码</div>') +
    emptyHtml('没有匹配的错误码') + '</div>';
}

function snippetMeta(key) {
  const full = SNIPPET_TITLES[key] || key;
  if (full.indexOf(' · ') >= 0) {
    const i = full.indexOf(' · ');
    return { lang: full.slice(0, i), title: full.slice(i + 3) };
  }
  if (key === 'js_fetch') return { lang: 'JavaScript', title: full };
  if (key === 'python') return { lang: 'Python', title: full };
  return { lang: key, title: full };
}
function bodySnippets(d) {
  const snippets = d.snippets || {};
  const keys = SNIPPET_ORDER.filter(k => snippets[k] != null).concat(Object.keys(snippets).filter(k => SNIPPET_ORDER.indexOf(k) < 0));
  const cur = keys.indexOf(state.docsSnippet) >= 0 ? state.docsSnippet : keys[0];
  const curBase = currentBase(d);
  if (!keys.length) return secHead('代码示例', '暂无示例数据') + '<div class="doc-empty">暂无代码示例</div>';
  const list = keys.map(k => {
    const meta = snippetMeta(k), on = k === cur;
    return '<button type="button" class="doc-snip-item' + (on ? ' active' : '') + '" data-doc-snippet="' + esc(k) + '" role="tab" aria-selected="' + (on ? 'true' : 'false') + '">' +
      '<span class="doc-snip-lang">' + esc(meta.lang) + '</span><span class="doc-snip-title">' + esc(meta.title) + '</span></button>';
  }).join('');
  const fullTitle = SNIPPET_TITLES[cur] || cur;
  return secHead('代码示例', keys.length + ' 个即拷即用示例 · 自动填入当前接入地址 <code>' + esc(curBase) + '</code>',
      '<span class="pill blue">当前：' + esc(fullTitle.split(' · ')[0]) + '</span>') +
    '<div class="doc-snip-grid">' +
      '<div class="doc-snip-list" role="tablist" aria-label="代码示例">' + list + '</div>' +
      '<div class="doc-snip-panel">' + codeBlock(snippets[cur] || '', { label: fullTitle, copyKey: cur }) + '</div>' +
    '</div>' +
    '<div class="doc-foot-note">' + icon('info') + '<span>点击左侧示例切换；复制时会自动把 <code>{base_url}</code> 替换为当前选中的接入地址。</span></div>';
}

function bodyCli(d) {
  const map = arr(d.upstream_param_map);
  const notes = arr(d.cli_notes);
  const snippets = d.snippets || {};
  const kindCat = k => {
    const s = String(k || '');
    if (s.indexOf('上游') === 0) return 'upstream';
    if (s === '服务层扩展' || s === '部分扩展') return 'service';
    if (s === '兼容别名') return 'alias';
    return 'other';
  };
  const cats = [['upstream', '上游映射 / 兼容'], ['service', '服务层扩展'], ['alias', '兼容别名'], ['other', '其他']];
  const chips = [['all', '全部', map.length]].concat(cats.map(c => [c[0], c[1], map.filter(m => kindCat(m.kind) === c[0]).length]).filter(c => c[2] > 0));
  const kindPill = kind => {
    const cls = kind === '上游映射' ? 'green' : (kind === '服务层扩展' ? 'purple' : (kind === '兼容别名' ? 'blue' : ''));
    return '<span class="pill ' + cls + '">' + esc(kind) + '</span>';
  };
  const presetCards = PRESETS.map(p =>
    '<div class="doc-preset">' +
      '<div class="doc-preset-head"><code>' + p.key + '</code>' + (p.tag ? '<span class="pill blue">' + p.tag + '</span>' : '') + '</div>' +
      '<div class="doc-preset-name">' + esc(p.strategy) + '</div>' +
      '<div class="doc-preset-desc">' + p.desc + '</div>' +
    '</div>').join('');
  const rows = map.map(m => {
    const cat = kindCat(m.kind);
    return '<tr data-filter-row data-cat="' + cat + '" data-filter-text="' + esc((m.param + ' ' + m.upstream + ' ' + m.kind + ' ' + m.note).toLowerCase()) + '">' +
      '<td><code>' + esc(m.param) + '</code></td>' +
      '<td class="mono small" data-label="上游对应字段">' + esc(str(m.upstream)) + '</td>' +
      '<td data-label="来源">' + kindPill(m.kind) + '</td>' +
      '<td data-label="说明">' + esc(str(m.note)) + '</td></tr>';
  }).join('');
  return secHead('多步搜索预设 · CLI 引擎', '6 个 preset 共用同一常驻 worker 与同一入口 · 不落盘、秒级返回',
      '<span class="pill">兼容别名 <code>cli → fast</code> · <code>resident → balanced</code></span>') +
    '<div class="doc-cli-grid">' +
      '<div class="doc-cli-left">' +
        '<div class="doc-preset-grid">' + presetCards + '</div>' +
        (snippets.curl_search_cli ? codeBlock(snippets.curl_search_cli, { label: 'fast 预设请求示例', copyKey: 'curl_search_cli' }) : '') +
        (notes.length ? '<details class="doc-notes"><summary>' + icon('info') + '<span>使用须知</span><span class="pill">' + notes.length + ' 条</span>' + icon('chevron', 'doc-notes-chev') + '</summary><ul>' +
          notes.map(n => '<li>' + esc(displayCode(n)) + '</li>').join('') + '</ul></details>' : '') +
      '</div>' +
      '<div class="doc-cli-right">' +
        '<div class="doc-block-title">参数来源对照 · 上游 vs 服务层 <span class="pill">' + map.length + ' 项</span></div>' +
        '<div class="doc-filter-scope">' + toolbarHtml('搜索本服务参数 / 上游字段 / 说明', chips, map.length, true) +
        '<div class="doc-table-scroll"><table class="tbl doc-tbl doc-tbl-map"><thead><tr><th>本服务参数</th><th>上游对应字段</th><th>来源</th><th>说明</th></tr></thead><tbody>' +
          rows + '</tbody></table></div>' + emptyHtml('没有匹配的参数映射') + '</div>' +
      '</div>' +
    '</div>';
}

function buildBody(d) {
  const endpointUrl = endpointUrlOf(d);
  const tab = DOC_TABS.some(t => t.key === state.docsTab) ? state.docsTab : 'models';
  if (tab === 'params') return bodyParams(d, endpointUrl);
  if (tab === 'response') return bodyResponse(d);
  if (tab === 'endpoints') return bodyEndpoints(d, endpointUrl);
  if (tab === 'errors') return bodyErrors(d);
  if (tab === 'snippets') return bodySnippets(d);
  if (tab === 'cli') return bodyCli(d);
  return bodyModels(d, endpointUrl);
}

/* ---------- 交互与渲染 ---------- */
function repaint() { paint(state.data.docs || { docs: {} }); }
function ensureWorkVisible() {
  const work = $('#docRoot .doc-work');
  if (!work) return;
  const top = work.getBoundingClientRect().top;
  if (top < 0) window.scrollTo(0, window.scrollY + top - 8);
}
function bindRoot(root) {
  root.addEventListener('click', e => {
    const t = e.target;
    if (!t || !t.closest) return;
    const openAddr = root.querySelector('details.doc-addr-switch[open]');
    if (openAddr && !openAddr.contains(t)) openAddr.removeAttribute('open');
    const tab = t.closest('[data-doc-tab]');
    if (tab) {
      state.docsTab = tab.getAttribute('data-doc-tab');
      repaint(); ensureWorkVisible(); return;
    }
    const mode = t.closest('[data-doc-mode]');
    if (mode) { state.docsMode = mode.getAttribute('data-doc-mode'); repaint(); return; }
    const sample = t.closest('[data-doc-sample]');
    if (sample) { state.docsSample = sample.getAttribute('data-doc-sample'); repaint(); return; }
    const snip = t.closest('[data-doc-snippet]');
    if (snip) { state.docsSnippet = snip.getAttribute('data-doc-snippet'); repaint(); return; }
    const baseBtn = t.closest('[data-doc-base]');
    if (baseBtn) {
      const url = baseBtn.getAttribute('data-doc-base') || '';
      if (url) { state.docsBase = url; repaint(); }
      return;
    }
    const chipBtn = t.closest('.doc-chips .doc-chip');
    if (chipBtn) {
      const scope = chipBtn.closest('.doc-filter-scope');
      if (scope) {
        Array.prototype.forEach.call(scope.querySelectorAll('.doc-chips .doc-chip'), c => {
          const on = c === chipBtn;
          c.classList.toggle('active', on);
          c.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
        applyDocFilter(scope);
      }
      return;
    }
    const copyTextBtn = t.closest('[data-doc-copy-text]');
    if (copyTextBtn) { copyText(copyTextBtn.getAttribute('data-doc-copy-text') || '', '已复制'); return; }
    const nav = t.closest('[data-doc-nav]');
    if (nav) { navigate(nav.getAttribute('data-doc-nav')); return; }
    const copy = t.closest('[data-doc-copy]');
    if (copy) {
      const curDocs = ((state.data.docs || {}).docs) || {};
      const snips = curDocs.snippets || {};
      copyText(fillBaseUrl(snips[copy.getAttribute('data-doc-copy')] || '', currentBase(curDocs) || location.origin), '示例已复制');
    }
  });
  root.addEventListener('input', e => {
    const t = e.target;
    if (t && t.matches && t.matches('[data-doc-filter]')) applyDocFilter(t.closest('.doc-filter-scope'));
  });
  root.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    const open = root.querySelector('details.doc-addr-switch[open]');
    if (open) open.removeAttribute('open');
  });
}

export function paint(data) {
  const box = $('#content');
  if (!$('#docRoot')) {
    box.innerHTML = '<div id="docRoot"><div id="docHead"></div><div class="doc-work">' +
      '<aside id="docNav" class="doc-side card" aria-label="文档目录与相关入口"></aside>' +
      '<section id="docBody" class="doc-main"></section></div></div>';
    bindRoot($('#docRoot'));
  }
  if (!state.docsTab || !DOC_TABS.some(t => t.key === state.docsTab)) state.docsTab = 'models';
  const d = (data && data.docs) || {};
  paintZone('#docHead', buildHead(d));
  paintZone('#docNav', buildNav(d));
  paintZone('#docBody', buildBody(d));
  const bodyEl = $('#docBody');
  if (bodyEl) bodyEl.className = 'doc-main doc-tab-' + state.docsTab;
}
