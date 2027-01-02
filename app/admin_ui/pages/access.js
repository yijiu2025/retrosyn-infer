/* 接入指南：多地址选择 + 三步接入 + 多语言请求示例 + 接入自检 */
import { $, esc, icon, num } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged } from '../core/state.js';

let pickedBase = '';
let pickedLang = 'curl';
let pickedModel = '';
let exampleText = '';

const DEMO = { smiles: 'CC(=O)Oc1ccccc1C(=O)O', max_routes: 3, time_limit: 60 };
const LANGS = [['curl', 'cURL'], ['python', 'Python'], ['node', 'Node.js']];

/* 可用接入地址：本机 / 局域网 / 虚拟网卡 + 当前访问来源（去重） */
function baseChoices(a) {
  const origin = ((typeof location !== 'undefined' && location.origin) || '').replace(/\/+$/, '');
  const seen = {};
  const list = [];
  const push = (url, label, kind) => {
    const u = String(url || '').replace(/\/+$/, '');
    if (!u || seen[u]) return;
    seen[u] = 1;
    list.push({ url: u, label: label || '地址', kind: kind || '' });
  };
  (Array.isArray(a && a.access_urls) ? a.access_urls : []).forEach(x => push(x && x.url, x && x.label, x && x.kind));
  if (origin && !seen[origin]) list.unshift({ url: origin, label: '当前访问', kind: 'current' });
  return list;
}

function pickBase(a) {
  const choices = baseChoices(a);
  if (pickedBase && choices.some(c => c.url === pickedBase)) return pickedBase;
  const origin = ((typeof location !== 'undefined' && location.origin) || '').replace(/\/+$/, '');
  if (origin && choices.some(c => c.url === origin)) return origin;
  return choices.length ? choices[0].url : origin;
}

function shortUrl(url) { return String(url || '').replace(/^https?:\/\//, ''); }
function hostOf(url) {
  try { return new URL(url).hostname; } catch (e) { return shortUrl(url).replace(/:\d+$/, ''); }
}

function portOf(base) {
  try {
    const u = new URL(base);
    if (u.port) return u.port;
    return u.protocol === 'https:' ? '443' : '80';
  } catch (e) { /* 回退当前页面端口 */ }
  return (typeof location !== 'undefined' && location.port) || '8001';
}

function modelInfo(a) {
  const ready = (Array.isArray(a.models) ? a.models : []).filter(Boolean).map(String);
  const lazy = (Array.isArray(a.lazy_models) ? a.lazy_models : []).filter(Boolean).map(String);
  const def = String(a.default_model || a.assigned_model || '');
  const keys = [];
  const seen = {};
  const push = k => { k = String(k || ''); if (k && !seen[k]) { seen[k] = 1; keys.push(k); } };
  if (def) push(def);
  ready.forEach(push);
  lazy.forEach(push);
  return { ready, lazy, def, keys };
}

function activeModel(a) {
  const m = modelInfo(a);
  if (pickedModel && m.keys.includes(pickedModel)) return pickedModel;
  if (m.def && m.keys.includes(m.def)) return m.def;
  return m.keys[0] || '';
}

function requestBody(model) {
  const b = { action: 'infer', mode: 'search' };
  if (model) b.model = model;
  b.smiles = DEMO.smiles;
  b.max_routes = DEMO.max_routes;
  b.time_limit = DEMO.time_limit;
  return b;
}

function snippetFor(lang, endpoint, model) {
  const body = requestBody(model);
  if (lang === 'python') {
    const j = JSON.stringify(body, null, 2).replace(/\n/g, '\n    ');
    return 'import requests\n\n' +
      'resp = requests.post(\n' +
      '    "' + endpoint + '",\n' +
      '    headers={"Authorization": "Bearer <你的API Key>"},\n' +
      '    json=' + j + ',\n' +
      '    timeout=90,\n' +
      ')\n' +
      'print(resp.status_code, resp.text)';
  }
  if (lang === 'node') {
    const j = JSON.stringify(body, null, 2).replace(/\n/g, '\n  ');
    return 'const res = await fetch("' + endpoint + '", {\n' +
      '  method: "POST",\n' +
      '  headers: {\n' +
      '    "Content-Type": "application/json",\n' +
      '    "Authorization": "Bearer <你的API Key>",\n' +
      '  },\n' +
      '  body: JSON.stringify(' + j + '),\n' +
      '});\n' +
      'console.log(res.status, await res.text());';
  }
  const j = JSON.stringify(body, null, 2).replace(/\n/g, '\n    ');
  return 'curl -X POST ' + endpoint + ' \\\n' +
    '  -H "Content-Type: application/json" \\\n' +
    '  -H "Authorization: Bearer <你的API Key>" \\\n' +
    "  -d '" + j + "'";
}

function step1Html(a, choices, base) {
  const endpoint = base ? base + '/' : '';
  const chips = choices.map(c => {
    const on = c.url === base;
    return '<button type="button" class="ag-addr' + (on ? ' active' : '') + '" data-access-base="' + esc(c.url) + '" aria-pressed="' + (on ? 'true' : 'false') + '" title="' + esc(c.label + ' · ' + c.url) + '">' +
      '<span class="ag-addr-tag">' + esc(c.label) + '</span><span class="mono">' + esc(hostOf(c.url)) + '</span></button>';
  }).join('');
  const lanHint = !a.lan_enabled
    ? '<div class="ag-lan-hint"><span>仅本机可访问</span><span class="ag-lan-sep">·</span><button type="button" class="link-btn" data-nav="settings" data-settings-tab="app" data-settings-focus="HOST">开启局域网访问</button></div>'
    : '';
  return '<section class="ag-step">' +
    '<div class="ag-step-head"><span class="ag-step-num">1</span><h4 class="ag-step-title">统一接口地址</h4></div>' +
    '<div class="ag-step-body">' +
      '<div class="ag-addrs" role="group" aria-label="选择接入地址">' + chips + '</div>' +
      '<div class="ag-endpoint">' +
        '<code class="endpoint-chip" title="' + esc(endpoint || 'POST /') + '"><span class="endpoint-method">POST</span>' +
        (endpoint ? '<span class="endpoint-url-text">' + esc(endpoint) + '</span>' : '<span>/</span>') + '</code>' +
        '<button type="button" class="btn primary sm ag-copy" data-global="copy-endpoint" data-url="' + esc(endpoint) + '" title="复制接口地址">' + icon('copy') + '<span>复制</span></button>' +
      '</div>' + lanHint +
    '</div></section>';
}

function keyTotal(a) {
  const users = Array.isArray(a.users) ? a.users : [];
  return a.users_total === undefined ? users.length : num(a.users_total);
}

function step2Html(a) {
  const users = Array.isArray(a.users) ? a.users : [];
  const total = keyTotal(a);
  const rows = users.slice(0, 2).map(u =>
    '<div class="ag-key" title="' + esc((u.name || '') + ' · ' + (u.hint || '')) + '">' + icon('users') +
      '<span class="ag-key-name">' + esc(u.name || '未命名') + '</span><code>' + esc(u.hint || '—') + '</code></div>').join('');
  const extra = total > 2
    ? '<button type="button" class="link-btn ag-key-more" data-nav="users">还有 ' + (total - 2) + ' 个，查看全部</button>' : '';
  const list = total
    ? '<div class="ag-keys">' + rows + extra + '</div>'
    : '<div class="ag-empty"><span>尚未创建 API Key</span><button type="button" class="btn sm" data-nav="users">' + icon('plus') + '<span>新建 Key</span></button></div>';
  return '<section class="ag-step">' +
    '<div class="ag-step-head"><span class="ag-step-num">2</span><h4 class="ag-step-title">API Key</h4>' +
      '<button type="button" class="link-btn ag-step-link" data-nav="users">Key 管理 ' + icon('arrow') + '</button></div>' +
    '<div class="ag-step-body">' +
      '<div class="ag-step-row"><span class="pill ' + (a.auth_required ? 'green' : 'orange') + '">' + (a.auth_required ? '强制鉴权' : '仅本机免 Key') + '</span>' +
        '<span class="small muted">' + (total ? total + ' 个密钥' : 'Bearer 鉴权') + '</span></div>' +
      list +
    '</div></section>';
}

function step3Html(a) {
  const m = modelInfo(a);
  const active = activeModel(a);
  let body;
  if (!m.keys.length) {
    body = '<div class="ag-empty"><span>尚无已加载模型</span><button type="button" class="btn sm" data-nav="models">' + icon('models') + '<span>模型管理</span></button></div>';
  } else {
    const pills = m.keys.map(k => {
      const on = k === active;
      const isReady = m.ready.includes(k);
      const isLazy = m.lazy.includes(k);
      const dotCls = isReady ? 'green' : (isLazy ? 'blue' : 'orange');
      const stateTxt = isReady ? '已加载' : (isLazy ? '未加载，首次调用时自动加载' : '未加载');
      return '<button type="button" class="ag-model' + (on ? ' active' : '') + '" data-access-model="' + esc(k) + '" aria-pressed="' + (on ? 'true' : 'false') + '" title="' + esc(k + ' · ' + stateTxt + ' · 点击切换示例模型') + '">' +
        '<span class="dot ' + dotCls + '"></span><span>' + esc(k) + '</span>' +
        (k === m.def ? '<span class="ag-model-tag">默认</span>' : '') + '</button>';
    }).join('');
    const notes = [];
    notes.push(m.ready.length + ' 个已就绪');
    if (m.lazy.length) notes.push(m.lazy.length + ' 个可懒加载');
    const emptyHint = (!m.ready.length && !m.lazy.length) ? ' · 调用前请先在模型管理加载' : (m.lazy.length ? ' · 未就绪模型首次调用时自动加载' : '');
    body = '<div class="ag-models">' + pills + '</div>' +
      '<div class="ag-model-note small muted">' + notes.join(' · ') + emptyHint + '</div>';
  }
  return '<section class="ag-step">' +
    '<div class="ag-step-head"><span class="ag-step-num">3</span><h4 class="ag-step-title">选择模型</h4>' +
      '<button type="button" class="link-btn ag-step-link" data-nav="models">模型管理 ' + icon('arrow') + '</button></div>' +
    '<div class="ag-step-body">' + body + '</div></section>';
}

/* 响应示例节选：取自接口文档 search 模式的真实 example_response，避免前后端示例漂移 */
function compactResponse(docs) {
  const modes = (docs && docs.modes) || [];
  const mode = modes.filter(x => x && x.mode === 'search')[0] || modes[0] || {};
  const ex = mode.example_response || {};
  const r = ex.result || {};
  const route = Array.isArray(r.routes) && r.routes[0] ? r.routes[0] : null;
  const stats = r.stats && typeof r.stats === 'object' ? r.stats : {};
  const top = ['  "ok": ' + (ex.ok === false ? 'false' : 'true'), '  "mode": ' + JSON.stringify(ex.mode || 'search')];
  if (ex.elapsed_ms !== undefined && ex.elapsed_ms !== null) top.push('  "elapsed_ms": ' + Number(ex.elapsed_ms));
  const res = [];
  if (r.target) res.push('    "target": ' + JSON.stringify(r.target));
  if (route) {
    const parts = [];
    if (route.num_steps !== undefined) parts.push('"num_steps": ' + Number(route.num_steps));
    if (route.total_probability !== undefined) parts.push('"total_probability": ' + Number(route.total_probability));
    if (parts.length) res.push('    "routes": [{ ' + parts.join(', ') + ' }]');
  }
  if (Array.isArray(r.starting_materials) && r.starting_materials.length) {
    res.push('    "starting_materials": [' + r.starting_materials.slice(0, 4).map(s => JSON.stringify(String(s))).join(', ') + ']');
  }
  const sk = Object.keys(stats).slice(0, 1);
  if (sk.length) res.push('    "stats": { ' + sk.map(k => JSON.stringify(k) + ': ' + JSON.stringify(stats[k])).join(', ') + ' }');
  if (res.length) top.push('  "result": {\n' + res.join(',\n') + '\n  }');
  return '{\n' + top.join(',\n') + '\n}';
}

function sampleHtml(a, endpoint, model, lang) {
  const snippet = snippetFor(lang, endpoint, model);
  const bodyJson = JSON.stringify(requestBody(model), null, 2);
  const langs = LANGS.map(x =>
    '<button type="button" class="ag-lang' + (x[0] === lang ? ' active' : '') + '" aria-pressed="' + (x[0] === lang ? 'true' : 'false') + '" data-access-lang="' + x[0] + '">' + x[1] + '</button>').join('');
  const runtime = lang === 'node' ? 'Node.js 18+' : (lang === 'python' ? 'Python · requests' : 'cURL · macOS / Linux / Git Bash');
  const lazyHint = a.lazy_load ? '；未加载模型首次调用会自动加载' : '';
  const respBlock = exampleText
    ? '<div class="ag-pane-sub"><div class="ag-pane-label">响应示例<span>节选</span></div>' +
      '<pre class="ag-code ag-code-sm" tabindex="0">' + esc(exampleText) + '</pre></div>'
    : '';
  return '<div class="card ag-sample-card">' +
    '<div class="card-head ag-sample-head">' +
      '<div class="ag-sample-title"><h3 class="card-title">请求示例</h3><span class="pill blue">infer</span></div>' +
      '<div class="ag-sample-actions"><div class="ag-langs" role="group" aria-label="示例语言">' + langs + '</div>' +
        '<button type="button" class="btn primary sm" data-global="copy-code" data-copy-text="' + esc(snippet) + '" title="复制当前示例">' + icon('copy') + '<span>复制</span></button></div>' +
    '</div>' +
    '<div class="ag-panes">' +
      '<div class="ag-pane"><div class="ag-pane-label">请求代码<span>' + esc(runtime) + '</span></div>' +
        '<pre class="ag-code" tabindex="0">' + esc(snippet) + '</pre></div>' +
      '<div class="ag-pane ag-pane-stack">' +
        '<div class="ag-pane-sub"><div class="ag-pane-label">请求体<span>JSON Body</span></div>' +
          '<pre class="ag-code ag-code-sm" tabindex="0">' + esc(bodyJson) + '</pre></div>' +
        respBlock +
      '</div>' +
    '</div>' +
    '<div class="ag-code-hint">' + icon('info') + '<span>把 <code>&lt;你的API Key&gt;</code> 替换为第 2 步创建的密钥' + lazyHint + '。</span></div>' +
  '</div>';
}

function checkHtml(a, base, model) {
  const total = keyTotal(a);
  const m = modelInfo(a);
  const port = portOf(base);
  const listenHost = String(a.listen_host || '127.0.0.1');
  const listen = (listenHost.includes(':') && !listenHost.startsWith('[') ? '[' + listenHost + ']' : listenHost) + ':' + port;
  const checks = [];
  checks.push({ ok: true, iconName: 'check', label: '服务运行', value: '在线 · 监听 ' + listen, act: '' });
  checks.push({
    ok: true, iconName: 'check', label: '接入地址', value: shortUrl(base) || '—',
    act: '<button type="button" class="btn sm ghost ag-check-act" data-nav="settings" data-settings-tab="app" data-settings-focus="HOST">设置' + icon('arrow') + '</button>',
  });
  const authOk = !a.auth_required || total > 0;
  checks.push({
    ok: authOk, iconName: authOk ? 'check' : 'info', label: '鉴权方式',
    value: a.auth_required ? (total ? '强制鉴权 · ' + total + ' 个 Key' : '强制鉴权 · 尚未创建 Key') : '仅本机免 Key',
    act: '<button type="button" class="btn sm ghost ag-check-act" data-nav="users">Key 管理' + icon('arrow') + '</button>',
  });
  const def = m.def || model || '';
  const defReady = !!def && m.ready.includes(def);
  const defLazy = !!def && m.lazy.includes(def);
  const modelOk = !!def && (defReady || defLazy);
  const modelVal = def ? (def + (defReady ? ' · 已加载' : (defLazy ? ' · 调用时自动加载' : ' · 未加载'))) : '未设置默认模型';
  checks.push({
    ok: modelOk, iconName: modelOk ? 'check' : 'info', label: '默认模型', value: modelVal,
    act: '<button type="button" class="btn sm ghost ag-check-act" data-nav="models">模型管理' + icon('arrow') + '</button>',
  });
  const warns = checks.filter(c => !c.ok).length;
  const pill = warns ? '<span class="pill orange">待处理 ' + warns + ' 项</span>' : '<span class="pill green">已就绪</span>';
  return '<div class="card ag-check-card">' +
    '<div class="card-head ag-check-head"><h3 class="card-title">接入自检</h3>' + pill + '</div>' +
    '<div class="ag-checks">' + checks.map(c =>
      '<div class="ag-check' + (c.ok ? '' : ' warn') + '">' +
        '<span class="ag-check-ico">' + icon(c.iconName) + '</span>' +
        '<div class="ag-check-main"><div class="ag-check-label">' + esc(c.label) + '</div>' +
          '<div class="ag-check-value" title="' + esc(c.value) + '">' + esc(c.value) + '</div></div>' +
        (c.act || '') +
      '</div>').join('') +
    '</div></div>';
}

function focusInRoot(attr, val) {
  const root = $('#accessRoot');
  if (!root) return;
  const el = Array.prototype.slice.call(root.querySelectorAll('[' + attr + ']')).filter(n => n.getAttribute(attr) === val)[0];
  if (el) { try { el.focus({ preventScroll: true }); } catch (e) { el.focus(); } }
}

function onClick(e) {
  const baseBtn = e.target.closest('[data-access-base]');
  if (baseBtn) {
    const v = baseBtn.getAttribute('data-access-base') || '';
    pickedBase = v;
    paint(state.data.access || {});
    focusInRoot('data-access-base', v);
    return;
  }
  const langBtn = e.target.closest('[data-access-lang]');
  if (langBtn) {
    const v = langBtn.getAttribute('data-access-lang') || 'curl';
    pickedLang = v;
    paint(state.data.access || {});
    focusInRoot('data-access-lang', v);
    return;
  }
  const modelBtn = e.target.closest('[data-access-model]');
  if (modelBtn) {
    const v = modelBtn.getAttribute('data-access-model') || '';
    if (v) pickedModel = v;
    paint(state.data.access || {});
    focusInRoot('data-access-model', v);
  }
}

export async function load() {
  const [data, docs] = await Promise.all([
    api('/admin/api/access'),
    api('/admin/api/docs').catch(() => null),
  ]);
  if (state.page !== 'access') return;
  exampleText = compactResponse(docs);
  state.data.access = data;
  renderIfChanged('access', data);
}

export function paint(data) {
  const box = $('#content');
  if (!$('#accessRoot')) {
    box.innerHTML = '<div id="accessRoot" class="ag-page"></div>';
    $('#accessRoot').addEventListener('click', onClick);
  }
  const root = $('#accessRoot');
  if (!root) return;
  const a = data || {};
  const choices = baseChoices(a);
  const base = pickBase(a);
  const endpoint = base ? base + '/' : '';
  const model = activeModel(a);
  const lang = LANGS.some(x => x[0] === pickedLang) ? pickedLang : 'curl';
  const flow = '<div class="card ag-flow-card">' +
    '<div class="card-head ag-head"><div><h3 class="card-title">三步接入</h3>' +
      '<div class="card-sub">选地址 · 拿 Key · 选模型，复制示例即可发起请求</div></div>' +
      '<button type="button" class="btn sm ghost" data-nav="docs">' + icon('docs') + '<span>完整接口文档</span>' + icon('arrow') + '</button></div>' +
    '<div class="ag-steps">' + step1Html(a, choices, base) + step2Html(a) + step3Html(a) + '</div></div>';
  root.innerHTML = flow + '<div class="ag-bottom">' + sampleHtml(a, endpoint, model, lang) + checkHtml(a, base, model) + '</div>';
}
