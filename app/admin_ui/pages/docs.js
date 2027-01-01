/* 接口文档：唯一详细参数 / 端点 / 错误码 / 示例来源 */
import { $, esc, icon, copyText, fillBaseUrl, SNIPPET_TITLES } from '../core/util.js';
import { api } from '../core/api.js';
import { state, navigate, renderIfChanged, paintZone } from '../core/state.js';

const DOC_TABS = [
  ['models', '模型清单'], ['params', '请求参数'], ['response', '返回格式'],
  ['endpoints', '统一入口'], ['errors', '错误码'], ['snippets', '代码示例'], ['cli', 'CLI 引擎']
];
// 模式分段控件：短标签 + 中文语义（mode 取值仍是 predict / search / feasibility / forward）
const DOC_MODES = [
  { key: 'predict', label: '单步预测', short: '单步' },
  { key: 'search', label: '多步搜索', short: '多步' },
  { key: 'feasibility', label: '可行性评分', short: '可行性' },
  { key: 'forward', label: '正向预测', short: '正向' },
];

// 本地接入地址：优先取后端返回的 endpoint_url；为占位符或缺失时回退到当前访问来源
function endpointUrlOf(d) {
  const raw = (d && (d.endpoint_url || d.base_url)) || '';
  const origin = (typeof location !== 'undefined' && location.origin) || '';
  const base = (raw && raw !== '{base_url}' ? raw : origin).replace(/\/+$/, '');
  return base ? base + '/' : '';
}

// 示例里的 {base_url} 展示时直接替换为当前本地接入地址（与复制内容一致）
function displayCode(text) {
  return fillBaseUrl(String(text == null ? '' : text), (typeof location !== 'undefined' && location.origin) || '');
}

export async function load() {
  const data = await api('/admin/api/docs');
  if (state.page !== 'docs') return;
  state.data.docs = { docs: data };
  renderIfChanged('docs', state.data.docs);
}

function docModeTabs(active, attr) {
  return '<div class="doc-modes" role="tablist" aria-label="推理模式">' + DOC_MODES.map(m => {
    const on = m.key === active;
    return '<button class="doc-mode-btn' + (on ? ' active' : '') + '" role="tab" aria-selected="' + (on ? 'true' : 'false') +
      '" data-' + attr + '="' + m.key + '">' + m.label + '</button>';
  }).join('') + '</div>';
}
function docPre(text, copyKey, showCopy) {
  const btn = copyKey ? '<button class="btn sm" data-doc-copy="' + esc(copyKey) + '">' + icon('copy') + '<span>复制</span></button>' : '';
  return (btn ? '<div class="row-between">' + btn + '</div>' : '') + '<pre class="docspre">' + esc(displayCode(text)) + '</pre>';
}
function docParamCell(p) {
  if (p.enum && p.enum.length) return '枚举：' + p.enum.join(' / ');
  if (p.type === 'bool') return 'true / false';
  if (p.min !== undefined && p.min !== null) return p.min + ' ~ ' + p.max + (p.type === 'float' ? '（浮点）' : '');
  if (p.type === 'str_list') return '字符串数组或点号分隔 SMILES';
  if (p.type === 'steps') return '数组或单条对象';
  return '字符串';
}
function docDefaultCell(p) {
  if (p.required) return '<span class="pill red">必填</span>';
  const d = p.default;
  if (d === '' || d === undefined || d === null) return '—';
  if (Array.isArray(d)) return '[]';
  return '<code>' + esc(String(d)) + '</code>';
}

export function paint(data) {
  const box = $('#content');
  if (!$('#docRoot')) {
    box.innerHTML = '<div id="docRoot"><div id="docHead"></div><div id="docNav"></div><div id="docBody"></div></div>';
    $('#docRoot').addEventListener('click', e => {
      const tab = e.target.closest('[data-doc-tab]');
      if (tab) { state.docsTab = tab.getAttribute('data-doc-tab'); paint(state.data.docs || { docs: {} }); return; }
      const mode = e.target.closest('[data-doc-mode]');
      if (mode) { state.docsMode = mode.getAttribute('data-doc-mode'); paint(state.data.docs || { docs: {} }); return; }
      const copyTextBtn = e.target.closest('[data-doc-copy-text]');
      if (copyTextBtn) { copyText(copyTextBtn.getAttribute('data-doc-copy-text') || '', '已复制'); return; }
      const nav = e.target.closest('[data-doc-nav]');
      if (nav) { navigate(nav.getAttribute('data-doc-nav')); return; }
      const copy = e.target.closest('[data-doc-copy]');
      if (copy) {
        const snips = ((state.data.docs || {}).docs || {}).snippets || {};
        // 展示保持占位符，复制时替换成当前来源地址
        copyText(fillBaseUrl(snips[copy.getAttribute('data-doc-copy')] || '', location.origin), '示例已复制');
      }
    });
  }
  const d = (data && data.docs) || {};
  const auth = d.auth || {}, models = d.models || [], modes = d.modes || [], snippets = d.snippets || {};
  const activeMode = modes.filter(m => m.mode === state.docsMode)[0] || modes[0] || {};
  const activeKey = activeMode.mode || state.docsMode;
  const endpointUrl = endpointUrlOf(d);

  paintZone('#docHead', '<div class="card"><div class="card-head"><h3 class="card-title">API 使用文档</h3><div class="btn-row">' +
    '<span class="pill blue">' + esc(d.protocol || 'RSIP v1') + ' · v' + esc(d.version || '') + '</span>' +
    '<span class="pill ' + (auth.required ? 'green' : 'orange') + '">' + (auth.required ? 'API Key 鉴权已开启' : '免鉴权') + '</span>' +
    '<span class="pill ' + (d.lazy_load ? 'blue' : '') + '">懒加载：' + (d.lazy_load ? '开' : '关') + '</span>' +
    (d.idle_unload_s ? '<span class="pill">空闲卸载 ' + d.idle_unload_s + 's</span>' : '') +
    '</div></div>' +
    '<div class="doc-entry"><code class="endpoint-chip" title="' + esc(endpointUrl || 'POST /') + '">' +
    '<span class="endpoint-method">POST</span>' +
    (endpointUrl ? '<span class="endpoint-url-text">' + esc(endpointUrl) + '</span>' : '<span>/</span>') + '</code>' +
    '<span class="small muted">统一入口，按 <code>action</code> 选择服务</span>' +
    '<button class="btn primary sm" data-doc-copy="curl_infer">' + icon('copy') + '<span>复制 cURL 示例</span></button></div><div class="sep"></div>' +
    '<div class="kv small"><span class="k">鉴权方式</span><span class="mono">' + (auth.required ? esc(auth.header || '需 API Key') + ' / ' + esc(auth.alt_header || '—') : '免鉴权') + '</span>' +
    '<span class="k">默认模型</span><span><code class="api-code">' + esc(d.default_model || '—') + '</code> · 允许切换：' + (d.allow_model_switch ? '是' : '否') + '</span>' +
    '<span class="k">模型可用性</span><span>已就绪 <code>' + ((d.available_models || []).join(' / ') || '无') + '</code>' +
      ((d.lazy_models || []).length ? ' · 可懒加载 <code>' + esc((d.lazy_models || []).join(' / ')) + '</code>' : '') + '</span>' +
    (d.auth && d.auth.provider_note ? '<span class="k">共享算力</span><span>' + esc(d.auth.provider_note) + '</span>' : '') +
    '<span class="k">当前设备</span><span>' + esc(d.device_summary || '—') + '</span>' +
    '<span class="k">相关入口</span><span><button class="link-btn" data-doc-nav="users">Key 管理</button> · <button class="link-btn" data-doc-nav="usage">用量管理</button> · <button class="link-btn" data-doc-nav="access">接入指南</button></span></div>' +
    (auth.rules && auth.rules.length ? '<details class="doc-auth-more"><summary>鉴权与计费说明</summary><ul>' +
      auth.rules.map(r => '<li>' + esc(r) + '</li>').join('') + '</ul></details>' : '') +
    '</div>');

  paintZone('#docNav', '<div class="doc-tabs">' + DOC_TABS.map(t =>
    '<button class="doc-tab ' + (state.docsTab === t[0] ? 'active' : '') + '" data-doc-tab="' + t[0] + '">' + t[1] + '</button>'
  ).join('') + '</div>');

  let body = '';
  if (state.docsTab === 'models') {
    body = '<div class="card"><div class="card-head"><h3 class="card-title">模型清单与能力边界</h3></div><div class="grid c2">' +
      models.map(m => '<div class="group doc-model"><div class="model-head"><div class="model-name">' + esc(m.label) +
        (m.is_default ? ' <span class="pill blue">默认</span>' : '') + (m.recommended ? ' <span class="pill green">硬件推荐</span>' : '') + '</div>' +
        '<span class="pill ' + (m.state === 'ready' ? 'green' : (m.state === 'loading' ? 'blue' : (m.installed ? '' : 'orange'))) + '">' +
        (m.state === 'ready' ? '已就绪' : (m.state === 'loading' ? '加载中' : (m.installed ? '未加载' : '未安装'))) + '</span></div>' +
        '<div class="model-meta"><span>key：<code>' + esc(m.key) + '</code></span><span>类型：' + (m.tier === 'forward' ? '正向模型' : '逆向模型') + '</span></div>' +
        '<div class="model-desc">' + esc(m.desc) + '</div>' +
        '<div class="model-meta"><span>峰值内存 <b>' + m.est_memory_gb + ' GB</b></span><span>峰值显存 <b>' + m.est_vram_gb + ' GB</b></span><span>首次加载 <b>约 ' + m.est_load_s + ' s</b></span><span>能力档 <b>' + m.capability + '</b></span></div>' +
        '<div class="model-meta"><span>支持模式：<b>' + m.modes.join(' / ') + '</b></span><span>CLI 搜索：<b>' + (m.cli_supported ? '支持' : '不支持') + '</b></span>' +
        (m.lazy_loadable ? '<span>懒加载：<b>可自动加载</b></span>' : '') + '</div>' +
        '<div class="small muted">目录：<code>' + esc(m.dirname) + '</code>' + (m.hardware_reason ? ' · ' + esc(m.hardware_reason) : '') + '</div></div>').join('') + '</div></div>';
  } else if (state.docsTab === 'params') {
    body = '<div class="card"><div class="card-head"><h3 class="card-title">统一推理请求参数</h3><span class="card-sub">' + esc(endpointUrl || 'POST /') + ' · action=infer</span></div>' +
      '<div class="doc-mode-bar">' + docModeTabs(activeKey, 'doc-mode') +
      '<div class="doc-mode-hint"><b>' + esc(activeMode.title || '') + '</b><span>' + esc(activeMode.desc || '') + '</span>' +
      '<span class="pill">适用模型 ' + esc(activeMode.default_model || '—') + '</span></div></div>' +
      '<div class="table-wrap"><table class="tbl"><thead><tr><th>字段</th><th>类型</th><th>默认值</th><th>取值约束</th><th>说明</th></tr></thead><tbody>' +
      (activeMode.params || []).map(p => '<tr><td class="mono"><b>' + esc(p.name) + '</b></td><td class="mono small">' + esc(p.type) + '</td><td>' + docDefaultCell(p) + '</td><td class="small">' + esc(docParamCell(p)) + '</td><td>' + esc(p.desc) + '</td></tr>').join('') +
      '</tbody></table></div><div class="sep"></div><div class="small muted">顶层字段：<code>action</code>（默认 infer）、<code>mode</code>、<code>model</code>、<code>client_request_id</code>（幂等去重）；异步用 <code>action=jobs</code>。</div></div>';
  } else if (state.docsTab === 'response') {
    const env = d.envelope || {};
    body = '<div class="card"><div class="card-head"><h3 class="card-title">统一响应信封</h3></div><div class="table-wrap"><table class="tbl"><thead><tr><th>字段</th><th>说明</th></tr></thead><tbody>' +
      Object.keys(env.sync || {}).map(k => '<tr><td class="mono"><b>' + esc(k) + '</b></td><td>' + esc(env.sync[k]) + '</td></tr>').join('') +
      '</tbody></table></div></div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">result 数据格式</h3></div>' + docModeTabs(activeKey, 'doc-mode') +
      '<div class="table-wrap"><table class="tbl"><thead><tr><th>字段</th><th>说明</th></tr></thead><tbody>' +
      Object.keys(activeMode.result_schema || {}).map(k => '<tr><td class="mono"><b>' + esc(k) + '</b></td><td>' + esc(activeMode.result_schema[k]) + '</td></tr>').join('') +
      '</tbody></table></div><div class="sep"></div><b>返回示例</b>' + docPre(JSON.stringify(activeMode.example_response || {}, null, 2)) +
      '<div class="sep"></div><b>请求示例</b>' + docPre(JSON.stringify(activeMode.example_request || {}, null, 2)) + '</div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">异步作业与 SSE</h3></div><div class="grid c2">' +
      '<div><b>action=jobs 返回</b>' + docPre(JSON.stringify(env.async_submit || {}, null, 2)) + '</div>' +
      '<div><b>action=job 快照</b>' + docPre(JSON.stringify(env.job_snapshot || {}, null, 2)) + '</div></div>' +
      '<div class="sep"></div><div class="small muted">SSE：<code>action=job/events</code> + <code>job_id</code> 推送 snapshot / progress / log / done|failed|cancelled，支持 <code>Last-Event-ID</code> 续传。</div></div>';
  } else if (state.docsTab === 'endpoints') {
    body = '<div class="card"><div class="card-head"><h3 class="card-title">唯一接口与服务参数</h3><span class="card-sub">' + esc(endpointUrl || 'POST /') + '（所有服务共用）</span></div>' +
      '<div class="small muted doc-inline-hint">用 <code>action</code> 参数选择服务，其余参数随服务变化。</div>' +
      '<div class="table-wrap"><table class="tbl"><thead><tr><th>action 参数</th><th>API Key</th><th>说明</th></tr></thead><tbody>' +
      (d.actions || []).map(ep => '<tr><td class="mono"><b>' + esc(ep.action) + '</b></td><td>' + esc(ep.auth) + '</td><td>' + esc(ep.desc) + '</td></tr>').join('') +
      '</tbody></table></div></div>';
  } else if (state.docsTab === 'errors') {
    body = '<div class="card"><div class="card-head"><h3 class="card-title">错误码</h3></div><div class="table-wrap"><table class="tbl"><thead><tr><th>HTTP / code</th><th>含义与处理建议</th></tr></thead><tbody>' +
      (d.error_codes || []).map(er => '<tr><td class="mono nowrap">' + esc(er.code) + '</td><td>' + esc(er.desc) + '</td></tr>').join('') + '</tbody></table></div></div>';
  } else if (state.docsTab === 'snippets') {
    body = '<div class="grid c2">' + Object.keys(snippets).map(k =>
      '<div class="card"><div class="card-head"><h3 class="card-title">' + (SNIPPET_TITLES[k] || k) + '</h3><button class="btn sm" data-doc-copy="' + k + '">' + icon('copy') + '<span>复制</span></button></div>' + docPre(snippets[k]) + '</div>'
    ).join('') + '</div>';
  } else if (state.docsTab === 'cli') {
    body = '<div class="card"><div class="card-head"><h3 class="card-title">多步搜索预设 · preset</h3></div><div class="table-wrap"><table class="tbl"><thead><tr><th>预设</th><th>策略</th><th>特点</th></tr></thead><tbody>' +
      '<tr><td class="mono"><code>fast</code></td><td>上游 CLI 等价（默认）</td><td><code>retro_star + constant</code>、<code>prevent_repeat_mol_in_trees=true</code>；秒级、零落盘</td></tr>' +
      '<tr><td class="mono"><code>balanced</code></td><td>复杂度启发式</td><td><code>retro_star + complexity</code>，预算有限时更容易走通单条分支</td></tr>' +
      '<tr><td class="mono"><code>broad</code></td><td>广度优先</td><td><code>bfs</code>，覆盖更全但模型调用预算消耗更快</td></tr>' +
      '<tr><td class="mono"><code>verified</code></td><td>正向过滤</td><td>在 <code>fast</code> 基础上启用独立正向模型过滤，返回 <code>acceptance_rate</code></td></tr>' +
      '<tr><td class="mono"><code>mcts</code></td><td>蒙特卡洛树</td><td><code>MolSetMCTS + MolSetGraph</code>，P-UCB 逐条模拟展开，复用逆向模型作 policy</td></tr>' +
      '<tr><td class="mono"><code>pdvn</code></td><td>双价值树</td><td><code>PDVN_MCTS + AndOrGraph</code>，可合成性/成本双价值 + <code>c_dead</code> 死胡同惩罚</td></tr>' +
      '<tr><td class="mono"><code>search_backend</code></td><td>兼容别名</td><td><code>cli → fast</code>、<code>resident → balanced</code></td></tr>' +
      '</tbody></table></div><div class="sep"></div><b>使用须知</b><ul class="small muted">' +
      (d.cli_notes || []).map(n => '<li>' + esc(displayCode(n)) + '</li>').join('') +
      '</ul><div class="sep"></div><b>fast 预设请求示例</b>' + docPre(snippets.curl_search_cli || '', 'curl_search_cli') + '</div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">参数来源对照 · 上游 vs 服务层</h3></div><div class="table-wrap"><table class="tbl"><thead><tr><th>本服务参数</th><th>上游对应字段</th><th>来源</th><th>说明</th></tr></thead><tbody>' +
      (d.upstream_param_map || []).map(m => '<tr><td class="mono"><b>' + esc(m.param) + '</b></td><td class="mono small">' + esc(m.upstream) + '</td><td><span class="pill ' + (m.kind === '上游映射' ? 'green' : (m.kind === '服务层扩展' ? 'purple' : 'blue')) + '">' + esc(m.kind) + '</span></td><td class="small">' + esc(m.note) + '</td></tr>').join('') +
      '</tbody></table></div></div>';
  }
  paintZone('#docBody', body);
}
