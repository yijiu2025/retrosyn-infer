/* 模型调试：调用不同模型做测试 + 查看模型后端运行状况 */
import { $, $$, esc, num, hashStr, fmtMs, fmtTime, fmtAgo, fmtDuration, loadingLabel, icon, toast, copyText, openModal, closeModal, confirmDialog } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, paintZone } from '../core/state.js';
import { statePill, PROVIDER_STATUS } from '../core/ui.js';

const MODES = ['predict', 'search', 'feasibility', 'forward'];
const MODE_NAME = { predict: '单步预测', search: '多步搜索', feasibility: '可行性评分', forward: '正向预测' };
const MODE_TABS = [
  ['predict', '单步预测', '给定目标分子，预测一步反应的前体及概率'],
  ['search', '多步搜索', '从目标产物逆向搜索完整合成路线'],
  ['feasibility', '可行性评分', '用独立正向模型复算已有路线每一步的命中程度'],
  ['forward', '正向预测', '给定反应物预测产物，可传期望产物做命中校验']
];
const PRESETS = [
  ['fast', 'fast · 最快（上游 CLI 等价）'],
  ['balanced', 'balanced · 复杂度启发式'],
  ['broad', 'broad · 广度优先'],
  ['verified', 'verified · 正向过滤'],
  ['mcts', 'mcts · 蒙特卡洛树'],
  ['pdvn', 'pdvn · 双价值树']
];
// 各模式示例参数（阿司匹林：水杨酸 + 乙酰氯 → 阿司匹林）
const EXAMPLES = {
  predict: { smiles: 'CC(=O)Oc1ccccc1C(=O)O', num_results: 5 },
  search: { smiles: 'CC(=O)Oc1ccccc1C(=O)O', preset: 'fast', time_limit: 180, max_routes: 3, max_depth: 3, max_calls: 100, use_forward_filter: false },
  feasibility: { smiles: 'CC(=O)Oc1ccccc1C(=O)O', reactants: ['CC(=O)Cl', 'O=C(O)c1ccccc1O'], top_k: 5 },
  forward: { reactants: ['CC(=O)Cl', 'O=C(O)c1ccccc1O'], product: 'CC(=O)Oc1ccccc1C(=O)O', top_k: 5 }
};
const HISTORY_KEY = 'rs_debug_history';
const HISTORY_MAX = 10;
const STEPS_PLACEHOLDER = '[{"step_index": 1, "product": "CC(=O)Oc1ccccc1C(=O)O", "reactants": ["CC(=O)Cl", "O=C(O)c1ccccc1O"]}]';
const ERROR_HINTS = {
  MODEL_KIND_MISMATCH: 'forward / feasibility 只能用独立正向模型 forward_pistachio；predict / search 需使用逆合成模型。',
  MODEL_UNAVAILABLE: '模型权重未安装：请先到「安装模型」页下载或导入权重。',
  UNKNOWN_MODEL: '模型 key 不存在，请刷新页面后重新选择。',
  MISSING_SMILES: '请填写目标产物 SMILES。',
  MISSING_REACTANTS: '请填写反应物 / 前体 SMILES。',
  MISSING_STEPS: 'feasibility 需要 steps，或同时填写产物与前体 SMILES。',
  BAD_STEPS: 'steps 需要是对象数组，每步包含 product 与 reactants。',
  BAD_PARAM: '有参数取值不合法，请检查数字或 JSON 格式。',
  MODEL_LOAD_FAILED: '模型加载失败：查看模型池错误或运行日志，检查显存 / 内存。',
  FORWARD_LOAD_FAILED: '正向模型加载失败：查看模型池中 forward_pistachio 的错误。',
  FORWARD_LOAD_TIMEOUT: '正向模型加载超时（>180 秒），请稍后重试。',
  TIMEOUT: '等待超时并已取消作业：可减小 time_limit / max_calls 后重试。',
  JOB_FAILED: '作业执行失败：展开下方作业日志查看原因。',
  INTERNAL: '服务内部错误：请查看运行日志。',
  CANCELLED: '已停止等待；同步请求可能仍在后台执行，可在「任务中心」查看或取消。',
  REQUEST_FAILED: '请求没有正常返回：请检查本机模型服务是否在线。'
};

state._dbgCtrl = state._dbgCtrl || null;
state._dbgBusy = state._dbgBusy || {};
state._dbgTicker = state._dbgTicker || null;
if (state._dbgFeasInput !== 'json') state._dbgFeasInput = 'quick';
if (!state._dbgFeasDraft || typeof state._dbgFeasDraft !== 'object') state._dbgFeasDraft = {};
if (!state._dbgDrafts || typeof state._dbgDrafts !== 'object') state._dbgDrafts = {};
if (!Array.isArray(state.debugHistory)) state.debugHistory = [];
if (!state.debugHistory.length) state.debugHistory = loadHistory();

/* ---------- 通用小工具 ---------- */
function cleanMsg(text) {
  return String(text == null ? '' : text)
    .replace(/https?:\/\/[^\s，。；;）)，、"']+/g, '后台服务')
    .replace(/\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b/g, '后台服务')
    .replace(/\blocalhost(?::\d+)?\b/gi, '后台服务')
    .replace(/\[::1\](?::\d+)?/g, '后台服务')
    .replace(/(?:后台服务[\s/:：-]*){2,}/g, '后台服务')
    .replace(/\s{2,}/g, ' ')
    .trim();
}
function safeJson(v) {
  try { return cleanMsg(JSON.stringify(v === undefined ? null : v, null, 2)); }
  catch (e) { return cleanMsg(String(v)); }
}
function fmtUptime(sec) {
  const s = Math.max(0, Math.round(num(sec)));
  if (!s) return '—';
  if (s < 60) return s + ' 秒';
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60;
  if (d > 0) return d + ' 天 ' + h + ' 小时';
  if (h > 0) return h + ' 小时 ' + m + ' 分';
  return m + ' 分 ' + ss + ' 秒';
}
function probText(p) {
  if (p === null || p === undefined || p === '') return '—';
  const v = Number(p);
  if (!isFinite(v)) return '—';
  if (v >= 0.001) return (v * 100).toFixed(1) + '%';
  if (v <= 0) return '0%';
  return v.toExponential(1);
}
function probPill(p) {
  if (p === null || p === undefined || p === '') return '<span class="pill">—</span>';
  const v = Number(p);
  if (!isFinite(v)) return '<span class="pill">—</span>';
  const cls = v >= 0.5 ? 'green' : (v >= 0.1 ? 'blue' : '');
  return '<span class="pill ' + cls + '">' + probText(v) + '</span>';
}
function molChip(s) {
  const v = String(s == null ? '' : s).trim();
  if (!v) return '<span class="small muted">—</span>';
  return '<button type="button" class="dbg-mol-chip" data-dbg-copy="' + esc(v) + '" title="点击复制">' + esc(v) + '</button>';
}
function molChips(arr) {
  const list = Array.isArray(arr) ? arr.filter(Boolean) : [];
  if (!list.length) return '<span class="small muted">—</span>';
  return list.map(molChip).join('');
}

/* ---------- 结构式渲染（RDKit SVG，经管理接口批量取图并缓存） ---------- */
const MOL_SVG_CACHE = Object.create(null);
const MOL_SVG_PENDING = Object.create(null);

function molStructHtml(smiles) {
  const v = String(smiles == null ? '' : smiles).trim();
  if (!v) return '<div class="mol-struct mol-struct-err"><span>无结构</span></div>';
  return '<div class="mol-struct" data-mol-smiles="' + esc(v) + '" title="二维结构式（RDKit 渲染）">' +
    '<span class="mol-struct-ph"><span class="dbg-spin"></span>结构式渲染中…</span></div>';
}
function paintMolNode(el, smiles) {
  const rec = MOL_SVG_CACHE[smiles];
  if (!rec) return false;
  el.dataset.molDone = '1';
  const card = el.closest ? el.closest('.rx-card') : null;
  if (!rec.ok || !rec.svg) {
    el.classList.add('mol-struct-err');
    el.innerHTML = '<span class="mol-struct-err">' + esc(rec.error || '结构式暂不可用') + '</span>';
    return false;
  }
  el.innerHTML = rec.svg; // 后端 RDKit 生成的可信 SVG
  el.classList.add('is-ready');
  const svg = el.querySelector('svg');
  if (svg) {
    svg.removeAttribute('width');
    svg.removeAttribute('height');
    svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
  }
  const heavy = num(rec.heavy_atoms);
  if (card) {
    card.classList.remove('rx-sm', 'rx-md', 'rx-lg');
    card.classList.add(heavy >= 28 ? 'rx-lg' : (heavy >= 14 ? 'rx-md' : 'rx-sm'));
    const meta = card.querySelector('.rx-card-meta');
    if (meta && rec.formula) meta.textContent = rec.formula + ' · ' + heavy + ' 重原子';
  }
  return true;
}
function hydrateMolStructs(root) {
  const scope = root && root.querySelectorAll ? root : document;
  const nodes = Array.from(scope.querySelectorAll('.mol-struct[data-mol-smiles]')).filter(el => !el.dataset.molDone);
  if (!nodes.length) return;
  const need = [];
  nodes.forEach(el => {
    const s = el.getAttribute('data-mol-smiles') || '';
    if (!s) return;
    if (MOL_SVG_CACHE[s]) paintMolNode(el, s);
    else if (!MOL_SVG_PENDING[s] && need.indexOf(s) < 0) need.push(s);
  });
  if (!need.length) return;
  need.forEach(s => { MOL_SVG_PENDING[s] = 1; });
  api('/admin/api/chem/depict', { method: 'POST', body: { smiles: need, width: 360, height: 280 }, timeoutMs: 60000 })
    .then(out => {
      const images = (out && out.images) || {};
      need.forEach(s => {
        MOL_SVG_CACHE[s] = images[s] || { ok: false, error: '未返回结构式' };
        delete MOL_SVG_PENDING[s];
      });
      hydrateMolStructs(document);
    })
    .catch(err => {
      need.forEach(s => {
        MOL_SVG_CACHE[s] = { ok: false, error: (err && err.message) || '结构式请求失败' };
        delete MOL_SVG_PENDING[s];
      });
      hydrateMolStructs(document);
    });
}

function molCardHtml(smiles, role, badge, badgeCls, headRightHtml) {
  return '<div class="rx-card">' +
    '<div class="rx-card-head"><span class="rx-card-role">' + esc(role || '') + '</span>' +
      '<span class="rx-card-head-right">' + (headRightHtml || '') +
      (badge ? '<span class="rx-badge ' + (badgeCls || '') + '">' + esc(badge) + '</span>' : '') + '</span></div>' +
    molStructHtml(smiles) +
    '<div class="rx-card-foot"><span class="rx-smiles mono" data-dbg-copy="' + esc(smiles) + '" title="点击复制 SMILES">' + esc(smiles) + '</span>' +
      '<span class="rx-card-meta small muted"></span></div>' +
    '</div>';
}
/* 结构式路线：按产物→前体关系把步骤还原成一棵逆合成树（目标在顶，可购买原料在叶） */
function routeSchemeHtml(rt, targetSmiles, result) {
  const steps = Array.isArray(rt && rt.steps) ? rt.steps : [];
  if (!steps.length) return '';
  const sm = (result && Array.isArray(result.starting_materials)) ? result.starting_materials : [];
  const startSet = Object.create(null);
  sm.forEach(s => { const k = String(s || '').trim(); if (k) startSet[k] = 1; });

  const byProduct = Object.create(null);
  steps.forEach((st, i) => {
    const p = String((st && st.product) || '').trim();
    if (p && byProduct[p] === undefined) byProduct[p] = i;
  });
  const used = Object.create(null);
  function expand(smiles, depth, seen) {
    const key = String(smiles || '').trim();
    if (!key || depth > 6 || seen[key]) return null;
    const idx = byProduct[key];
    if (idx === undefined || used[idx]) return null;
    const st = steps[idx] || {};
    used[idx] = 1;
    const nextSeen = Object.assign(Object.create(null), seen);
    nextSeen[key] = 1;
    const rs = (Array.isArray(st.reactants) ? st.reactants : []).map(x => String(x || '').trim()).filter(Boolean);
    return { smiles: key, stepIdx: idx, step: st, children: rs.map(x => ({ smiles: x, sub: expand(x, depth + 1, nextSeen) })) };
  }
  const rootKey = String(targetSmiles || (steps[0] && steps[0].product) || '').trim();
  let tree = expand(rootKey, 0, Object.create(null));
  if (!tree) tree = expand(String((steps[0] && steps[0].product) || '').trim(), 0, Object.create(null));
  const rootSmiles = tree ? tree.smiles : rootKey;
  function expandHtml(node) {
    if (!node) return '';
    const st = node.step || {};
    const prob = (st.probability !== undefined && st.probability !== null) ? probPill(st.probability) : '';
    const children = (node.children || []).map(ch => {
      if (ch.sub) {
        return '<div class="rx-branch">' + molCardHtml(ch.smiles, '中间体', '继续拆解') + expandHtml(ch.sub) + '</div>';
      }
      const isStart = !Object.keys(startSet).length || !!startSet[ch.smiles];
      return '<div class="rx-branch">' + molCardHtml(ch.smiles, '起始原料', isStart ? '可购买' : '叶节点', isStart ? 'green' : '') + '</div>';
    }).join('<div class="rx-plus" aria-hidden="true">+</div>');
    return '<div class="rx-expand">' +
      '<div class="rx-arrow"><span class="rx-arrow-line"></span><span class="rx-arrow-label">第 ' + (node.stepIdx + 1) + ' 步 · 逆合成断键 ' + prob + '</span><span class="rx-arrow-line"></span></div>' +
      '<div class="rx-children">' + children + '</div>' +
      '</div>';
  }
  let html = '<div class="rx-scroll"><div class="rx-scheme">' +
    '<div class="rx-root">' + molCardHtml(rootSmiles, '目标分子', (rt && rt.num_steps ? rt.num_steps + ' 步' : ''), 'blue') + '</div>' +
    (tree ? expandHtml(tree) : '') + '</div></div>';
  const left = steps.length - Object.keys(used).length;
  if (left > 0) {
    html += '<div class="small muted rx-leftover">另有 ' + left + ' 步与本路线树无产物-前体衔接，见下方 SMILES 步骤明细。</div>';
  }
  return html;
}
function historyResultHtml(item) {
  const r = item && item.result;
  if (!r) return '';
  if (item.mode === 'predict') {
    const list = (Array.isArray(r.reactions) && r.reactions.length) ? r.reactions : (Array.isArray(r.results) ? r.results : []);
    if (list.length) {
      return '<div class="ps-hist">' + predictReactionsHtml(r) + '</div>' +
        '<details class="dbg-raw"><summary>查看原始 JSON 响应</summary><pre class="docspre" style="margin-top:6px">' + esc(safeJson(r)) + '</pre></details>';
    }
  }
  if (item.mode === 'forward') {
    const products = (Array.isArray(r.products) && r.products.length) ? r.products : (Array.isArray(r.top_products) ? r.top_products : []);
    if (products.length || r.product || (Array.isArray(r.reactants) && r.reactants.length)) {
      return '<div class="fw-hist">' + forwardReactionsHtml(r) + '</div>' +
        '<details class="dbg-raw"><summary>查看原始 JSON 响应</summary><pre class="docspre" style="margin-top:6px">' + esc(safeJson(r)) + '</pre></details>';
    }
  }
  if (item.mode === 'feasibility') {
    const steps = Array.isArray(r.steps) ? r.steps : [];
    if (steps.length) {
      return '<div class="fs-hist">' + feasibilityStepsHtml(r) + '</div>' +
        '<details class="dbg-raw"><summary>查看原始 JSON 响应</summary><pre class="docspre" style="margin-top:6px">' + esc(safeJson(r)) + '</pre></details>';
    }
  }
  const routes = (item.mode === 'search' && Array.isArray(r.routes)) ? r.routes : [];
  if (!routes.length) {
    return '<pre class="docspre" style="margin-top:6px">' + esc(safeJson(r)) + '</pre>';
  }
  const cards = routes.map((rt, ri) => {
    const steps = Array.isArray(rt.steps) ? rt.steps : [];
    const pills = ['<span class="pill blue">' + num(rt.num_steps || steps.length) + ' 步</span>'];
    if (rt.total_probability !== undefined && rt.total_probability !== null) pills.push('<span class="pill">总概率 ' + probText(rt.total_probability) + '</span>');
    if (rt.material_count !== undefined) pills.push('<span class="pill">起始原料 ' + num(rt.material_count) + ' 种</span>');
    return '<div class="rx-hist-route"><div class="rx-title-row"><span class="rx-title">路线 ' + (ri + 1) + '</span><span class="row rx-title-pills">' + pills.join('') + '</span></div>' +
      routeSchemeHtml(rt, r.target, r) + '</div>';
  }).join('');
  return '<div class="rx-hist-routes">' + cards + '</div>' +
    '<details class="dbg-raw"><summary>查看原始 JSON 响应</summary><pre class="docspre" style="margin-top:6px">' + esc(safeJson(r)) + '</pre></details>';
}
/* 单步预测：每个候选画成 前体结构 +（单步逆合成）→ 产物结构 */
function predictReactionsHtml(r) {
  const list = (Array.isArray(r.reactions) && r.reactions.length) ? r.reactions : (Array.isArray(r.results) ? r.results : []);
  const target = r.target || '';
  if (!list.length) return '';
  return '<div class="ps-list">' + list.map((it, i) => {
    const reactants = (Array.isArray(it.reactants) ? it.reactants : []).map(x => String(x || '').trim()).filter(Boolean);
    const product = String(it.product || target || '').trim();
    const rxnText = it.reaction || (reactants.join('.') + '>>' + product);
    const left = reactants.length
      ? reactants.map(s => molCardHtml(s, '前体', '', '')).join('<div class="ps-plus" aria-hidden="true">+</div>')
      : '<span class="small muted">—</span>';
    return '<div class="ps-item">' +
      '<div class="ps-item-head"><span class="ps-idx">候选 ' + (i + 1) + '</span>' + probPill(it.probability) + '</div>' +
      '<div class="ps-scroll"><div class="ps-rxn">' +
        '<div class="ps-side ps-reactants">' + left + '</div>' +
        '<div class="ps-arrow"><span class="ps-arrow-line"></span><span class="ps-arrow-txt">单步逆合成</span><span class="ps-arrow-line"></span></div>' +
        '<div class="ps-side ps-product">' + (product ? molCardHtml(product, '产物', '', '') : '') + '</div>' +
      '</div></div>' +
      '<div class="ps-rxn-line mono small muted" data-dbg-copy="' + esc(rxnText) + '" title="点击复制反应式">' + esc(rxnText) + '</div>' +
      '</div>';
  }).join('') + '</div>';
}

/* ---------- 调试历史（仅存本机 localStorage） ---------- */
function loadHistory() {
  try {
    const raw = localStorage.getItem(HISTORY_KEY);
    if (!raw) return [];
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? arr.filter(x => x && typeof x === 'object').slice(0, HISTORY_MAX) : [];
  } catch (e) { return []; }
}
function saveHistory() {
  try {
    let list = (state.debugHistory || []).slice(0, HISTORY_MAX);
    let text = JSON.stringify(list);
    while (list.length > 1 && text.length > 1536 * 1024) {
      list = list.slice(0, -1);
      text = JSON.stringify(list);
    }
    localStorage.setItem(HISTORY_KEY, text);
    state.debugHistory = list;
  } catch (e) {
    try {
      const slim = (state.debugHistory || []).map(x => Object.assign({}, x, { result: null, result_omitted: true }));
      localStorage.setItem(HISTORY_KEY, JSON.stringify(slim));
      state.debugHistory = slim;
    } catch (e2) { console.warn('保存调试历史失败', e2); }
  }
}
function pushHistory(entry) {
  let result = entry.result || null;
  let omitted = false;
  if (result) {
    try { if (JSON.stringify(result).length > 60000) { result = null; omitted = true; } }
    catch (e) { result = null; omitted = true; }
  }
  const item = {
    ts: entry.ts, mode: entry.mode, model: entry.model || '', ok: !!entry.ok, cancelled: !!entry.cancelled,
    elapsed_ms: num(entry.elapsed_ms), call_ms: num(entry.call_ms), queue_ms: num(entry.queue_ms), load_seconds: num(entry.load_seconds),
    error_code: entry.error_code || '', error: entry.error || '', status: entry.status || 0, status_text: entry.status_text || '',
    job_id: entry.job_id || '', payload: entry.payload || {}, result: result, result_omitted: omitted
  };
  state.debugHistory = [item].concat(state.debugHistory || []).slice(0, HISTORY_MAX);
  saveHistory();
}
function historySummary(p) {
  if (!p) return '—';
  if (p.reactants) return Array.isArray(p.reactants) ? p.reactants.join(' + ') : String(p.reactants);
  if (p.smiles) return String(p.smiles);
  if (p.steps) return 'steps × ' + (Array.isArray(p.steps) ? p.steps.length : 1);
  return '—';
}

/* ---------- 模型与模式 ---------- */
function modelList(data, mode) {
  const list = (data && data.models) || [];
  const wantForward = mode === 'forward' || mode === 'feasibility';
  return list.filter(m => (wantForward ? m.tier === 'forward' : m.tier !== 'forward'));
}
function defaultModelFor(mode, data) {
  const list = modelList(data, mode);
  const def = (data && data.default_model) || '';
  if (mode === 'forward' || mode === 'feasibility') {
    const f = list.filter(m => m.key === 'forward_pistachio')[0] || list[0];
    return f ? f.key : 'forward_pistachio';
  }
  if (list.some(m => m.key === def)) return def;
  const ready = list.filter(m => m.state === 'ready')[0];
  if (ready) return ready.key;
  return list.length ? list[0].key : def;
}
function modelLabel(m) {
  return String((m && (m.label || m.key)) || '').replace(/（独立正向模型）\s*$/, '').replace(/\s*\(独立正向模型\)\s*$/, '');
}
function modelOptions(data) {
  const list = modelList(data, state.debugMode);
  if (!list.length) return '<option value="">（暂无可选模型）</option>';
  return list.map(m => '<option value="' + esc(m.key) + '"' + (m.key === state.debugModel ? ' selected' : '') + '>' +
    esc(modelLabel(m)) + '（' + esc(m.key) + '）' + (m.default ? ' · 默认' : '') + '</option>').join('');
}
function refreshModelSelect(data, force) {
  const sel = $('#dbgModel');
  if (!sel) return;
  const list = modelList(data, state.debugMode);
  if (!list.some(m => m.key === state.debugModel)) state.debugModel = defaultModelFor(state.debugMode, data);
  const sig = state.debugMode + '|' + list.map(m => m.key + ':' + (m.default ? 1 : 0)).join(',') + '|' + state.debugModel;
  if (force || sel.dataset.sig !== sig) {
    sel.innerHTML = modelOptions(data);
    sel.dataset.sig = sig;
  }
  if (sel.value !== state.debugModel) sel.value = state.debugModel;
}
function refreshModelHint(data) {
  const hint = $('#dbgModelHint');
  const m = ((data && data.models) || []).filter(x => x.key === state.debugModel)[0];
  if (hint) {
    if (!m) {
      hint.innerHTML = '<span class="pill">未选择模型</span>';
    } else {
      const parts = [statePill(m.state)];
      if (m.tier === 'forward') parts.push('<span class="pill purple">独立正向</span>');
      if (m.default) parts.push('<span class="pill blue">默认</span>');
      if (m.state === 'ready') {
        parts.push(m.worker_healthy ? '<span class="pill green">Worker 健康</span>' : '<span class="pill red">Worker 无响应</span>');
        if (m.load_seconds) parts.push('<span class="small muted">启动 ' + esc(fmtDuration(m.load_seconds)) + '</span>');
      } else if (m.state === 'loading') {
        parts.push('<span class="small muted">' + esc(loadingLabel(m)) + '</span>');
      } else if (m.state === 'failed') {
        parts.push('<span class="small err-text">' + esc(cleanMsg(m.error || '加载失败')) + '</span>');
      } else if (m.state === 'unloaded') {
        parts.push('<span class="small muted">开始测试时自动加载</span>');
      } else if (m.state === 'unavailable') {
        parts.push('<span class="small err-text">权重未安装</span>');
      }
      hint.innerHTML = parts.join('');
    }
  }
  const running = !!state._dbgCtrl;
  const runBtn = $('#dbgRun');
  if (runBtn) runBtn.disabled = running || !m || m.state === 'unavailable';
}

/* ---------- 表单 ---------- */
function formHtml(data) {
  return '<div class="card dbg-form-card">' +
    '<div class="card-head dbg-form-head"><div><h3 class="card-title">发起调试请求</h3>' +
    '<div class="card-sub">直连所选模型 · 不计 Key 配额 · 用量记为「调试调用」</div></div>' +
    '<div class="btn-row">' +
      '<button type="button" class="btn sm" id="dbgExample" title="填入当前模式的示例参数">' + icon('star') + '<span>示例</span></button>' +
      '<button type="button" class="btn sm ghost" id="dbgReset" title="恢复当前模式的默认参数">重置</button>' +
    '</div></div>' +
    '<div class="doc-tabs dbg-mode-tabs" role="tablist" aria-label="测试模式">' +
      MODE_TABS.map((t, i) => '<button type="button" class="doc-tab' + (t[0] === state.debugMode ? ' active' : '') + '" role="tab" aria-selected="' + (t[0] === state.debugMode ? 'true' : 'false') + '" data-dbg-mode="' + t[0] + '" title="' + esc(t[2]) + '">' + esc(t[1]) + '</button>').join('') +
    '</div>' +
    '<div class="dbg-mode-desc" id="dbgModeDesc"></div>' +
    '<div id="dbgForm">' +
      '<div class="field dbg-model-field"><label for="dbgModel">测试模型</label>' +
        '<select id="dbgModel">' + modelOptions(data) + '</select>' +
        '<div class="field-hint dbg-model-hint" id="dbgModelHint"></div></div>' +
      '<div id="dbgModeFields">' + modeFieldsHtml(state.debugMode) + '</div>' +
      '<div class="dbg-actions row">' +
        '<button type="button" class="btn primary dbg-run-btn" id="dbgRun">' + icon('play') + '<span>开始测试</span></button>' +
        '<button type="button" class="btn danger hidden" id="dbgCancel">停止等待</button>' +
        '<span class="small muted" id="dbgRunHint"></span>' +
        '<span class="dbg-kbd-hint" aria-hidden="true"><kbd>Ctrl</kbd>+<kbd>Enter</kbd> 运行</span>' +
      '</div>' +
    '</div></div>';
}
function modeFieldsHtml(mode) {
  if (mode === 'predict') {
    return '<div class="field"><label for="dbgSmiles">目标产物 SMILES <span class="dbg-req">必填</span></label>' +
      '<input type="text" id="dbgSmiles" class="mono" spellcheck="false" autocomplete="off" placeholder="CC(=O)Oc1ccccc1C(=O)O（阿司匹林）"></div>' +
      '<div class="dbg-inline dbg-inline-sm"><div class="field"><label for="dbgNumResults">候选数量 <span class="dbg-param">num_results</span></label>' +
      '<input type="number" id="dbgNumResults" min="1" max="20" step="1" value="5"></div></div>';
  }
  if (mode === 'search') {
    return '<div class="field"><label for="dbgSmiles">目标产物 SMILES <span class="dbg-req">必填</span></label>' +
      '<input type="text" id="dbgSmiles" class="mono" spellcheck="false" autocomplete="off" placeholder="CC(=O)Oc1ccccc1C(=O)O（阿司匹林）"></div>' +
      '<div class="dbg-search-grid">' +
        '<div class="field dbg-preset-field"><label for="dbgPreset">搜索预设 <span class="dbg-param">preset</span></label><select id="dbgPreset">' + PRESETS.map(p => '<option value="' + p[0] + '">' + esc(p[1]) + '</option>').join('') + '</select></div>' +
        '<div class="field"><label for="dbgTime">时间上限 <span class="dbg-unit">秒</span></label><input type="number" id="dbgTime" min="10" max="600" step="5" value="180" title="time_limit"></div>' +
        '<div class="field"><label for="dbgRoutes">最多路线</label><input type="number" id="dbgRoutes" min="1" max="20" step="1" value="3" title="max_routes"></div>' +
        '<div class="field"><label for="dbgDepth">最大深度</label><input type="number" id="dbgDepth" min="1" max="8" step="1" value="3" title="max_depth"></div>' +
        '<div class="field"><label for="dbgCalls">调用上限</label><input type="number" id="dbgCalls" min="5" max="400" step="5" value="100" title="max_calls"></div>' +
        '<div class="field"><label for="dbgHeavy">原料重原子上限 <span class="dbg-param">max_heavy_atoms</span></label><input type="number" id="dbgHeavy" min="1" max="40" step="1" value="" placeholder="自动（10~40）" title="重原子数不超过该值的分子视为可购买原料；留空=按目标大小自动（≤20 重原子取 10，大分子取目标重原子数的 80% 且不超过 40）；手动填 1~40 则强制按填写值" /></div>' +
      '</div>' +
      '<label class="switch dbg-switch"><input type="checkbox" id="dbgFwdFilter"><span class="track"></span>' +
      '<span class="dbg-switch-text"><b>正向模型过滤 <span class="dbg-param">use_forward_filter</span></b>' +
      '<span class="small muted">用 forward_pistachio 过滤候选反应，首次会自动加载</span></span></label>';
  }
  if (mode === 'feasibility') {
    const isJson = state._dbgFeasInput === 'json';
    const tabs = '<div class="dbg-feas-tabs" role="group" aria-label="步骤输入方式">' +
      '<button type="button" class="dbg-feas-tab' + (!isJson ? ' active' : '') + '" data-dbg-feas="quick" aria-pressed="' + (!isJson ? 'true' : 'false') + '">单步快捷</button>' +
      '<button type="button" class="dbg-feas-tab' + (isJson ? ' active' : '') + '" data-dbg-feas="json" aria-pressed="' + (isJson ? 'true' : 'false') + '">JSON 步骤</button>' +
      '</div>';
    const fields = isJson
      ? '<div class="field"><label for="dbgSteps">路线步骤 JSON <span class="dbg-param">steps</span></label>' +
        '<textarea id="dbgSteps" spellcheck="false" placeholder="' + esc(STEPS_PLACEHOLDER) + '"></textarea>' +
        '<div class="field-hint">对象数组，每步包含 product 与 reactants</div></div>'
      : '<div class="field"><label for="dbgSmiles">产物 SMILES <span class="dbg-req">必填</span></label>' +
        '<input type="text" id="dbgSmiles" class="mono" spellcheck="false" autocomplete="off" placeholder="CC(=O)Oc1ccccc1C(=O)O"></div>' +
        '<div class="field"><label for="dbgReactants">前体 SMILES <span class="dbg-req">必填</span> <span class="dbg-param">多个用 . 分隔</span></label>' +
        '<input type="text" id="dbgReactants" class="mono" spellcheck="false" autocomplete="off" placeholder="CC(=O)Cl.O=C(O)c1ccccc1O"></div>';
    return tabs + fields +
      '<div class="dbg-inline dbg-inline-sm"><div class="field"><label for="dbgTopK">每步候选数 <span class="dbg-param">top_k</span></label>' +
      '<input type="number" id="dbgTopK" min="1" max="50" step="1" value="5"></div></div>';
  }
  return '<div class="field"><label for="dbgReactants">反应物 SMILES <span class="dbg-req">必填</span> <span class="dbg-param">. / 逗号 / 分号 / 换行分隔</span></label>' +
    '<input type="text" id="dbgReactants" class="mono" spellcheck="false" autocomplete="off" placeholder="CC(=O)Cl.O=C(O)c1ccccc1O"></div>' +
    '<div class="field"><label for="dbgProduct">期望产物 SMILES <span class="dbg-opt">可选 · 命中校验</span></label>' +
    '<input type="text" id="dbgProduct" class="mono" spellcheck="false" autocomplete="off" placeholder="CC(=O)Oc1ccccc1C(=O)O"></div>' +
    '<div class="dbg-inline dbg-inline-sm"><div class="field"><label for="dbgTopK">候选产物数 <span class="dbg-param">top_k</span></label>' +
    '<input type="number" id="dbgTopK" min="1" max="50" step="1" value="5"></div></div>';
}
function setVal(sel, v) {
  const el = $(sel);
  if (el && v !== undefined && v !== null) el.value = String(v);
}
function applyPayloadToForm(p) {
  const v = p || {};
  if (state.debugMode === 'feasibility') {
    state._dbgFeasInput = v.steps ? 'json' : 'quick';
    state._dbgFeasDraft = {};
  }
  rerenderFields();
  setVal('#dbgSmiles', v.smiles);
  setVal('#dbgNumResults', v.num_results);
  setVal('#dbgPreset', v.preset);
  setVal('#dbgTime', v.time_limit);
  setVal('#dbgRoutes', v.max_routes);
  setVal('#dbgDepth', v.max_depth);
  setVal('#dbgCalls', v.max_calls);
  setVal('#dbgHeavy', v.max_heavy_atoms);
  setVal('#dbgSteps', v.steps ? JSON.stringify(v.steps, null, 2) : undefined);
  setVal('#dbgReactants', Array.isArray(v.reactants) ? v.reactants.join('.') : v.reactants);
  setVal('#dbgProduct', v.product);
  setVal('#dbgTopK', v.top_k);
  if (v.use_forward_filter !== undefined) { const el = $('#dbgFwdFilter'); if (el) el.checked = !!v.use_forward_filter; }
}
function rerenderFields() {
  const fields = $('#dbgModeFields');
  if (fields) fields.innerHTML = modeFieldsHtml(state.debugMode);
}
function updateModeTabs() {
  $$('#dbgRoot [data-dbg-mode]').forEach(b => {
    const on = b.getAttribute('data-dbg-mode') === state.debugMode;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  const desc = $('#dbgModeDesc');
  if (desc) {
    const t = MODE_TABS.filter(x => x[0] === state.debugMode)[0];
    desc.textContent = t ? t[2] : '';
  }
}
function captureDraft() {
  const m = state.debugMode;
  const o = {};
  if (m === 'predict') {
    o.smiles = readStr('#dbgSmiles'); o.num_results = readStr('#dbgNumResults');
  } else if (m === 'search') {
    o.smiles = readStr('#dbgSmiles'); o.preset = readStr('#dbgPreset');
    o.time = readStr('#dbgTime'); o.routes = readStr('#dbgRoutes'); o.depth = readStr('#dbgDepth'); o.calls = readStr('#dbgCalls'); o.heavy = readStr('#dbgHeavy');
    o.fwd = readChecked('#dbgFwdFilter');
  } else if (m === 'feasibility') {
    const kind = state._dbgFeasInput === 'json' ? 'json' : 'quick';
    const draft = state._dbgFeasDraft || (state._dbgFeasDraft = {});
    if (kind === 'json') draft.steps = readStr('#dbgSteps');
    else { draft.smiles = readStr('#dbgSmiles'); draft.reactants = readStr('#dbgReactants'); }
    o.kind = kind; o.top_k = readStr('#dbgTopK');
    o.draft = { smiles: draft.smiles || '', reactants: draft.reactants || '', steps: draft.steps || '' };
  } else if (m === 'forward') {
    o.reactants = readStr('#dbgReactants'); o.product = readStr('#dbgProduct'); o.top_k = readStr('#dbgTopK');
  }
  state._dbgDrafts[m] = o;
}
function restoreDraft(mode) {
  const o = (state._dbgDrafts || {})[mode];
  if (!o) return;
  if (mode === 'predict') {
    setVal('#dbgSmiles', o.smiles); setVal('#dbgNumResults', o.num_results);
  } else if (mode === 'search') {
    setVal('#dbgSmiles', o.smiles); setVal('#dbgPreset', o.preset);
    setVal('#dbgTime', o.time); setVal('#dbgRoutes', o.routes); setVal('#dbgDepth', o.depth); setVal('#dbgCalls', o.calls); setVal('#dbgHeavy', o.heavy);
    const f = $('#dbgFwdFilter'); if (f) f.checked = !!o.fwd;
  } else if (mode === 'feasibility') {
    const d = o.draft || {};
    setVal('#dbgTopK', o.top_k);
    setVal('#dbgSmiles', d.smiles); setVal('#dbgReactants', d.reactants); setVal('#dbgSteps', d.steps);
    state._dbgFeasDraft = { smiles: d.smiles || '', reactants: d.reactants || '', steps: d.steps || '' };
  } else if (mode === 'forward') {
    setVal('#dbgReactants', o.reactants); setVal('#dbgProduct', o.product); setVal('#dbgTopK', o.top_k);
  }
}
function setMode(mode, force) {
  if (!MODES.includes(mode)) return;
  if (!force && state.debugMode === mode) return;
  if (!force) captureDraft();
  state.debugMode = mode;
  if (mode === 'feasibility' && !force) {
    const fd = (state._dbgDrafts || {})['feasibility'];
    if (fd) {
      state._dbgFeasInput = fd.kind === 'json' ? 'json' : 'quick';
      state._dbgFeasDraft = Object.assign({}, fd.draft || {});
    }
  }
  rerenderFields();
  updateModeTabs();
  if (!force) restoreDraft(mode);
  const st = state.data.debug || {};
  const list = modelList(st, mode);
  if (!list.some(m => m.key === state.debugModel)) state.debugModel = defaultModelFor(mode, st);
  refreshModelSelect(st, true);
  refreshModelHint(st);
}
function setFeasInput(kind) {
  if (kind !== 'quick' && kind !== 'json') return;
  if (state._dbgFeasInput === kind) return;
  const topk = readStr('#dbgTopK');
  const draft = state._dbgFeasDraft || (state._dbgFeasDraft = {});
  if (state._dbgFeasInput === 'json') draft.steps = readStr('#dbgSteps');
  else { draft.smiles = readStr('#dbgSmiles'); draft.reactants = readStr('#dbgReactants'); }
  state._dbgFeasInput = kind;
  rerenderFields();
  setVal('#dbgSmiles', draft.smiles);
  setVal('#dbgReactants', draft.reactants);
  setVal('#dbgSteps', draft.steps);
  if (topk !== '') setVal('#dbgTopK', topk);
}
function fillExample() {
  const mode = state.debugMode;
  const ex = EXAMPLES[mode];
  if (!ex) return;
  if (mode === 'feasibility') { state._dbgFeasInput = ex.steps ? 'json' : 'quick'; state._dbgFeasDraft = {}; }
  applyPayloadToForm(ex);
  toast('已填入「' + (MODE_NAME[mode] || mode) + '」示例参数', 'ok');
}
function resetForm() {
  if (state.debugMode === 'feasibility') { state._dbgFeasInput = 'quick'; state._dbgFeasDraft = {}; }
  if (state._dbgDrafts) delete state._dbgDrafts[state.debugMode];
  rerenderFields();
  toast('已重置为默认参数', 'ok');
}
function fillFormFromPayload(payload, mode) {
  const p = payload || {};
  const m = mode || p.mode || state.debugMode;
  if (state.debugMode !== m) captureDraft();
  setMode(m, true);
  const sel = $('#dbgModel');
  if (p.model && sel && Array.prototype.some.call(sel.options, o => o.value === p.model)) {
    sel.value = p.model;
    state.debugModel = p.model;
    refreshModelHint(state.data.debug || {});
  }
  applyPayloadToForm(p);
  toast('已回填到表单', 'ok');
}
function readStr(sel) {
  const el = $(sel);
  return el ? String(el.value == null ? '' : el.value).trim() : '';
}
function readNum(sel, isInt) {
  const raw = readStr(sel);
  if (raw === '') return undefined;
  const v = Number(raw);
  if (!isFinite(v)) return undefined;
  return isInt ? Math.round(v) : v;
}
function readChecked(sel) {
  const el = $(sel);
  return !!(el && el.checked);
}
function parseSmilesList(raw) {
  return String(raw || '').split(/[\s,;，；]+|\.+/).map(s => s.trim()).filter(Boolean);
}
function buildPayload() {
  const mode = state.debugMode;
  const modelEl = $('#dbgModel');
  const model = (modelEl && modelEl.value) || state.debugModel || '';
  const payload = { mode: mode };
  if (model) payload.model = model;
  if (mode === 'predict') {
    const smiles = readStr('#dbgSmiles');
    if (!smiles) throw new Error('请填写目标产物 SMILES');
    payload.smiles = smiles;
    const n = readNum('#dbgNumResults', true);
    if (n !== undefined) payload.num_results = n;
  } else if (mode === 'search') {
    const smiles = readStr('#dbgSmiles');
    if (!smiles) throw new Error('请填写目标产物 SMILES');
    payload.smiles = smiles;
    payload.preset = readStr('#dbgPreset') || 'fast';
    const tl = readNum('#dbgTime', false); if (tl !== undefined) payload.time_limit = tl;
    const mr = readNum('#dbgRoutes', true); if (mr !== undefined) payload.max_routes = mr;
    const md = readNum('#dbgDepth', true); if (md !== undefined) payload.max_depth = md;
    const mc = readNum('#dbgCalls', true); if (mc !== undefined) payload.max_calls = mc;
    const mh = readNum('#dbgHeavy', true); if (mh !== undefined) payload.max_heavy_atoms = mh;
    if (readChecked('#dbgFwdFilter')) payload.use_forward_filter = true;
  } else if (mode === 'feasibility') {
    if (state._dbgFeasInput === 'json') {
      const stepsRaw = readStr('#dbgSteps');
      if (!stepsRaw) throw new Error('请填写路线步骤 JSON（steps）');
      let steps;
      try { steps = JSON.parse(stepsRaw); }
      catch (e) { throw new Error('steps 不是合法 JSON：' + (e && e.message ? e.message : e)); }
      if (!Array.isArray(steps)) throw new Error('steps 必须是对象数组，例如 [{"product": "...", "reactants": ["..."]}]');
      if (!steps.length) throw new Error('steps 数组不能为空');
      payload.steps = steps;
    } else {
      const smiles = readStr('#dbgSmiles');
      const reactants = parseSmilesList(readStr('#dbgReactants'));
      if (!smiles) throw new Error('请填写产物 SMILES');
      if (!reactants.length) throw new Error('请填写前体 SMILES（多个用 . 分隔）');
      payload.smiles = smiles;
      payload.reactants = reactants;
    }
    const tk = readNum('#dbgTopK', true); if (tk !== undefined) payload.top_k = tk;
  } else if (mode === 'forward') {
    const reactants = parseSmilesList(readStr('#dbgReactants'));
    if (!reactants.length) throw new Error('请填写反应物 SMILES（多个用 . 分隔）');
    payload.reactants = reactants;
    const product = readStr('#dbgProduct');
    if (product) payload.product = product;
    const tk = readNum('#dbgTopK', true); if (tk !== undefined) payload.top_k = tk;
  } else {
    throw new Error('未知的调试模式：' + mode);
  }
  return payload;
}

/* ---------- 发起测试 ---------- */
function startRunTicker() {
  stopRunTicker();
  const tick = () => {
    if (!state._dbgCtrl) return;
    const sec = Math.max(0, (Date.now() - (state._dbgStartedAt || Date.now())) / 1000);
    const el = $('#dbgRunElapsed');
    if (el) el.textContent = sec.toFixed(1) + 's';
    const hint = $('#dbgRunHint');
    if (hint) hint.textContent = '执行中 · 已等待 ' + sec.toFixed(0) + ' 秒';
  };
  tick();
  state._dbgTicker = setInterval(tick, 200);
}
function stopRunTicker() {
  if (state._dbgTicker) { clearInterval(state._dbgTicker); state._dbgTicker = null; }
}
function setRunningUi(running) {
  const runBtn = $('#dbgRun'), cancelBtn = $('#dbgCancel');
  if (runBtn) {
    runBtn.disabled = running;
    runBtn.innerHTML = running ? '<span class="dbg-spin"></span><span>测试中…</span>' : icon('play') + '<span>开始测试</span>';
  }
  if (cancelBtn) cancelBtn.classList.toggle('hidden', !running);
  ['#dbgExample', '#dbgReset', '#dbgModel'].forEach(s => { const el = $(s); if (el) el.disabled = running; });
  $$('#dbgRoot [data-dbg-mode]').forEach(b => { b.disabled = running; });
  $$('#dbgForm input, #dbgForm select, #dbgForm textarea, #dbgModeFields button').forEach(el => {
    if (el.id === 'dbgCancel' || el.id === 'dbgRun') return;
    el.disabled = running;
  });
  const formCard = $('#dbgFormWrap .dbg-form-card');
  if (formCard) formCard.classList.toggle('is-running', running);
  if (!running) {
    const hint = $('#dbgRunHint');
    if (hint) hint.textContent = '';
    refreshModelHint(state.data.debug || {});
  }
  renderResult();
  paintZone('#dbgHistoryWrap', historyHtml());
}
function cancelRun() {
  const ctrl = state._dbgCtrl;
  if (!ctrl) return;
  try { ctrl.abort(); } catch (e) { /* 忽略 */ }
}
function entryFrom(payload, resp) {
  return {
    ts: Date.now() / 1000, mode: resp.mode || payload.mode, model: resp.model || payload.model || '',
    ok: !!resp.ok, job_id: resp.job_id || '',
    elapsed_ms: num(resp.elapsed_ms), call_ms: num(resp.call_ms), queue_ms: num(resp.queue_ms), load_seconds: num(resp.load_seconds),
    error_code: resp.error_code || '', error: resp.error || '', status: resp.status || 0, status_text: resp.status_text || '',
    result: resp.result || null, logs: Array.isArray(resp.logs) ? resp.logs : [],
    payload: payload, raw: resp, cancelled: false
  };
}
async function runDebug() {
  if (state._dbgCtrl) return;
  let payload;
  try { payload = buildPayload(); }
  catch (err) { toast(err.message || String(err), 'error'); return; }
  const ctrl = new AbortController();
  state._dbgCtrl = ctrl;
  state._dbgRunningMode = payload.mode;
  state._dbgRunningModel = payload.model || state.debugModel || '';
  state._dbgStartedAt = Date.now();
  setRunningUi(true);
  startRunTicker();
  let entry = null;
  try {
    const resp = await api('/admin/api/debug/run', { method: 'POST', body: payload, timeoutMs: 780000, signal: ctrl.signal });
    entry = entryFrom(payload, resp || {});
    pushHistory(entry);
  } catch (err) {
    const cancelled = !!ctrl.signal.aborted;
    entry = {
      ts: Date.now() / 1000, mode: payload.mode, model: payload.model || state.debugModel || '', ok: false, cancelled: cancelled,
      error_code: cancelled ? 'CANCELLED' : 'REQUEST_FAILED',
      error: cancelled ? '已停止等待本次响应' : ((err && err.message) || String(err)),
      status: 0, status_text: '', elapsed_ms: Date.now() - state._dbgStartedAt, call_ms: 0, queue_ms: 0, load_seconds: 0,
      job_id: '', result: null, logs: [], payload: payload
    };
    if (!cancelled) pushHistory(entry);
  }
  stopRunTicker();
  if (state._dbgCtrl === ctrl) {
    state._dbgCtrl = null;
    state._dbgRunningMode = '';
    state._dbgRunningModel = '';
  }
  // 结果统一落到 state.debugLast 与历史记录：即使用户已切到别的菜单，切回来也能直接看到结果
  if (!entry.cancelled) state.debugLast = entry;
  if (state.page !== 'debug') return;
  setRunningUi(false);
  if (entry.ok) toast('测试完成 · ' + fmtMs(entry.elapsed_ms), 'ok');
  else if (entry.cancelled) toast('已停止等待本次响应', '');
  else toast('测试失败' + (entry.error_code ? ' · ' + entry.error_code : ''), 'error');
  load().catch(() => {});
}

/* ---------- 测试结果渲染 ---------- */
function resultCardHtml() {
  const running = !!state._dbgCtrl;
  const entry = state.debugLast;
  let body = '';
  let sub = '';
  if (running) {
    const rmode = state._dbgRunningMode || state.debugMode;
    const rmodel = state._dbgRunningModel || state.debugModel || '—';
    sub = '执行中 · ' + (MODE_NAME[rmode] || rmode);
    body = '<div class="dbg-state dbg-state-run">' +
      '<div class="dbg-run-ring"><span class="dbg-spin dbg-spin-lg"></span></div>' +
      '<div class="dbg-state-title">正在运行「' + esc(MODE_NAME[rmode] || rmode) + '」</div>' +
      '<div class="dbg-state-sub">模型 <span class="mono">' + esc(rmodel) + '</span> · 已等待 <b id="dbgRunElapsed" class="dbg-elapsed">0.0s</b></div>' +
      '<div class="dbg-run-bar"><i></i></div>' +
      '<div class="dbg-state-note">同步请求 · 模型未加载时会先自动加载，最长约 10 分钟</div>' +
      '</div>';
  } else if (!entry) {
    sub = '等待运行';
    body = '<div class="dbg-state dbg-state-empty">' +
      '<div class="dbg-empty-ico">' + icon('play') + '</div>' +
      '<div class="dbg-state-title">准备就绪</div>' +
      '<div class="dbg-state-sub">在左侧选择模式与模型，点击「开始测试」查看结果</div>' +
      '<div class="dbg-empty-chips"><span class="dbg-feat">' + icon('check') + '字段化结果</span><span class="dbg-feat">' + icon('check') + '耗时拆解</span><span class="dbg-feat">' + icon('check') + '原始 JSON</span></div>' +
      '</div>';
  } else {
    sub = (MODE_NAME[entry.mode] || entry.mode || '') + ' · ' + (entry.model || '—');
    body = '<div class="dbg-result-body">' + metaHtml(entry) + (entry.ok ? resultBodyHtml(entry) : failureHtml(entry)) +
      '<details class="dbg-raw"><summary>原始 JSON 响应</summary><pre class="docspre">' + esc(safeJson(entry.raw || entry)) + '</pre></details></div>';
  }
  const copyBtn = (!running && entry && entry.raw)
    ? '<button type="button" class="btn sm" id="dbgCopyJson">' + icon('copy') + '<span>复制 JSON</span></button>' : '';
  return '<div class="card dbg-result-card"><div class="card-head dbg-result-head"><div><h3 class="card-title">测试结果</h3>' +
    '<div class="card-sub">' + esc(sub) + '</div></div>' + copyBtn + '</div>' +
    '<div class="dbg-result-body-wrap">' + body + '</div></div>';
}
function renderResult() {
  const el = $('#dbgResult');
  if (!el) return;
  const html = resultCardHtml();
  const sig = hashStr(html);
  if (el.dataset.sig === sig && el.firstChild) return;
  el.innerHTML = html;
  el.dataset.sig = sig;
  hydrateMolStructs(el);
}
function metaHtml(entry) {
  const tags = [];
  if (entry.cancelled) tags.push('<span class="pill orange">已停止等待</span>');
  else if (entry.ok) tags.push('<span class="pill green"><span class="dot green"></span>成功</span>');
  else tags.push('<span class="pill red"><span class="dot red"></span>失败</span>');
  tags.push('<span class="pill blue">' + esc(MODE_NAME[entry.mode] || entry.mode || '—') + '</span>');
  tags.push('<span class="pill dbg-model-tag"><span class="dbg-tag-k">模型</span> <b class="mono">' + esc(entry.model || '—') + '</b></span>');
  if (entry.job_id) tags.push('<span class="pill mono dbg-jobid" title="Job ID">' + esc(entry.job_id) + '</span>');
  tags.push('<span class="dbg-res-time">' + fmtTime(entry.ts) + '</span>');
  const metrics = [
    [entry.cancelled ? '等待时长' : '总耗时', fmtMs(entry.elapsed_ms)],
    ['模型调用', num(entry.call_ms) ? fmtMs(entry.call_ms) : '—'],
    ['排队', num(entry.queue_ms) ? fmtMs(entry.queue_ms) : '—'],
    ['模型启动', num(entry.load_seconds) ? fmtDuration(entry.load_seconds) : '—']
  ];
  return '<div class="dbg-res-overview">' +
    '<div class="dbg-res-tags">' + tags.join('') + '</div>' +
    '<div class="dbg-metrics">' + metrics.map(m => '<div class="dbg-metric"><span class="dbg-metric-k">' + esc(m[0]) + '</span><b class="dbg-metric-v">' + esc(m[1]) + '</b></div>').join('') + '</div>' +
    '</div>';
}
function failureHtml(entry) {
  const code = esc(entry.error_code || 'ERROR');
  const http = entry.status ? ' · HTTP ' + esc(entry.status) : '';
  const st = entry.status_text ? ' · 作业状态 ' + esc(entry.status_text) : '';
  const hint = ERROR_HINTS[entry.error_code] || '';
  let html = '<div class="dbg-result-err">' + icon('info') + '<div class="grow"><b>' + code + http + st + '</b>' +
    '<div>' + esc(cleanMsg(entry.error || '未知错误')) + '</div>' +
    (hint ? '<div class="small dbg-err-hint">' + esc(hint) + '</div>' : '') +
    '</div></div>';
  const logs = Array.isArray(entry.logs) ? entry.logs : [];
  if (logs.length) {
    html += '<div class="dbg-subhead">作业日志</div><div class="dbg-errs dbg-errs-scroll">' + logs.map(l =>
      '<div class="log-row"><span class="log-time">' + fmtTime(l.ts) + '</span>' +
      '<span class="lvl ' + (l.level === 'error' ? 'error' : (l.level === 'warn' ? 'warn' : 'info')) + '">' + esc(String(l.level || 'info').toUpperCase()) + '</span>' +
      '<span class="grow">' + esc(cleanMsg(l.message || '')) + '</span></div>').join('') + '</div>';
  }
  return html;
}
function resultBodyHtml(entry) {
  const r = entry.result || {};
  switch (entry.mode) {
    case 'predict': return predictResultHtml(r);
    case 'search': return searchResultHtml(r);
    case 'feasibility': return feasibilityResultHtml(r);
    case 'forward': return forwardResultHtml(r);
    default: return '<pre class="docspre">' + esc(safeJson(r)) + '</pre>';
  }
}
function predictResultHtml(r) {
  const list = (Array.isArray(r.reactions) && r.reactions.length) ? r.reactions : (Array.isArray(r.results) ? r.results : []);
  const target = r.target || '';
  let html = '<div class="dbg-statline row"><span class="pill blue">候选 ' + list.length + ' 条</span>' +
    (target ? '<span class="pill">目标 <span class="mono">' + esc(target) + '</span></span>' : '') + '</div>';
  if (!list.length) return html + '<div class="empty">模型没有返回候选反应（该目标可能不在模型覆盖范围内）</div>';
  html += '<div class="rx-title-row"><span class="rx-title">结构式反应</span><span class="small muted">前体结构 → 产物结构 · 点击 SMILES 可复制</span></div>';
  html += predictReactionsHtml(r);
  html += '<details class="dbg-raw"><summary>查看 SMILES 反应式明细</summary><div class="table-wrap" style="margin-top:6px"><table class="tbl tbl-compact resp"><thead><tr><th>#</th><th>候选前体</th><th>概率</th><th>反应式</th></tr></thead><tbody>' +
    list.map((it, i) => {
      const reactants = Array.isArray(it.reactants) ? it.reactants : [];
      return '<tr><td class="small muted" data-label="#">' + (i + 1) + '</td>' +
        '<td data-label="候选前体"><div class="dbg-pill-wrap">' + molChips(reactants) + '</div></td>' +
        '<td data-label="概率">' + probPill(it.probability) + '</td>' +
        '<td class="small mono dbg-mol" data-label="反应式">' + esc(it.reaction || (reactants.join('.') + '>>' + (it.product || target))) + '</td></tr>';
    }).join('') + '</tbody></table></div></details>';
  return html;
}
function searchResultHtml(r) {
  const routes = Array.isArray(r.routes) ? r.routes : [];
  const stats = r.stats || {};
  const pills = [];
  if (r.preset) pills.push('<span class="pill blue">预设 ' + esc(r.preset) + '</span>');
  if (r.algorithm) pills.push('<span class="pill">算法 ' + esc(r.algorithm) + '</span>');
  if (r.value_fn) pills.push('<span class="pill">估值 ' + esc(r.value_fn) + '</span>');
  pills.push('<span class="pill ' + (routes.length ? 'green' : 'orange') + '">路线 ' + routes.length + ' 条</span>');
  if (r.search_seconds !== undefined && r.search_seconds !== null) pills.push('<span class="pill">搜索 ' + Number(r.search_seconds).toFixed(1) + ' s</span>');
  if (r.forward_filter) pills.push('<span class="pill purple">正向过滤' + (r.acceptance_rate !== null && r.acceptance_rate !== undefined ? ' · 通过率 ' + (Number(r.acceptance_rate) * 100).toFixed(1) + '%' : '') + '</span>');
  else if (r.forward_filter === false) pills.push('<span class="pill">正向过滤 关</span>');
  if (r.graph_type) pills.push('<span class="pill">' + esc(r.graph_type) + '</span>');
  if (r.max_heavy_atoms !== undefined && r.max_heavy_atoms !== null) {
    pills.push('<span class="pill">原料阈值 ' + num(r.max_heavy_atoms) + (r.max_heavy_atoms_source === 'auto' ? '（自动）' : '') + '</span>');
  }
  if (stats.rxn_model_calls_used !== undefined) pills.push('<span class="pill">模型调用 ' + num(stats.rxn_model_calls_used) + ' 次</span>');
  if (stats.expansions !== undefined) pills.push('<span class="pill">展开 ' + num(stats.expansions) + '</span>');
  if (stats.num_nodes_in_final_tree !== undefined) pills.push('<span class="pill">树节点 ' + num(stats.num_nodes_in_final_tree) + '</span>');
  if (num(r.filtered_out)) pills.push('<span class="pill orange">required_materials 过滤掉 ' + num(r.filtered_out) + ' 条</span>');
  let html = '<div class="dbg-statline row">' + pills.join('') + '</div>';
  if (r.target) {
    html += '<div class="dbg-target-line">目标 <span class="mono">' + esc(r.target) + '</span>' +
      (r.original_target && r.original_target !== r.target ? ' <span class="small muted">原始 ' + esc(r.original_target) + '</span>' : '') + '</div>';
  }
  if (!routes.length) {
    const diag = r.no_result || null;
    if (diag && (diag.summary || (Array.isArray(diag.reasons) && diag.reasons.length))) {
      const rec = diag.recommended_params || {};
      const recKeys = Object.keys(rec);
      html += '<div class="dbg-diag">' +
        '<div class="dbg-diag-head">未生成路线 · 原因与建议</div>' +
        (Array.isArray(diag.reasons) && diag.reasons.length
          ? '<ul class="dbg-diag-list">' + diag.reasons.map(x => '<li>' + esc(cleanMsg(x.text || String(x))) + '</li>').join('') + '</ul>'
          : '<div class="dbg-diag-sum">' + esc(cleanMsg(diag.summary || '')) + '</div>') +
        (Array.isArray(diag.suggestions) && diag.suggestions.length
          ? '<div class="dbg-subhead">推荐做法</div><ul class="dbg-diag-list">' + diag.suggestions.map(x => '<li>' + esc(cleanMsg(String(x))) + '</li>').join('') + '</ul>'
          : '') +
        (recKeys.length
          ? '<div class="dbg-diag-actions"><button type="button" class="btn sm primary" id="dbgRetrySuggested">' + icon('play') + '<span>按推荐参数重试</span></button>' +
            '<span class="small muted">将把推荐参数 ' + esc(recKeys.map(k => k + '=' + rec[k]).join('、')) + ' 写入表单并立即重跑</span></div>'
          : '') +
        '</div>';
    } else {
      html += '<div class="empty">没有搜索到完整合成路线（可尝试增大时间上限 / 深度 / 调用上限，或换用已验证目标）</div>';
    }
  } else {
    html += routes.map((rt, ri) => {
      const steps = Array.isArray(rt.steps) ? rt.steps : [];
      const head = '<summary class="dbg-route-head"><span class="dbg-route-name">' + icon('chevron', 'dbg-route-chev') + '<b>路线 ' + (ri + 1) + '</b></span><span class="row dbg-route-pills">' +
        '<span class="pill">' + num(rt.num_steps || steps.length) + ' 步</span>' +
        (rt.total_probability !== undefined && rt.total_probability !== null ? '<span class="pill blue">总概率 ' + probText(rt.total_probability) + '</span>' : '') +
        (rt.material_count !== undefined ? '<span class="pill">起始原料 ' + num(rt.material_count) + ' 种</span>' : '') +
        '</span></summary>';
      const stepRows = steps.map((s, si) => {
        const rs = Array.isArray(s.reactants) ? s.reactants : [];
        return '<tr><td class="small muted" data-label="步骤">' + (si + 1) + '</td><td class="small mono dbg-mol" data-label="产物">' + esc(s.product || '—') + '</td>' +
          '<td data-label="前体"><div class="dbg-pill-wrap">' + molChips(rs) + '</div></td>' +
          '<td data-label="概率">' + probPill(s.probability) + '</td></tr>';
      }).join('');
      const scheme = routeSchemeHtml(rt, r.target, r);
      const rawTable = '<details class="dbg-raw rx-steps-raw"><summary>查看 SMILES 步骤明细</summary>' +
        '<div class="table-wrap" style="margin-top:6px"><table class="tbl tbl-compact resp dbg-route-tbl">' +
        '<colgroup><col class="dbg-col-step"><col class="dbg-col-prod"><col class="dbg-col-react"><col class="dbg-col-prob"></colgroup>' +
        '<thead><tr><th>步骤</th><th>产物</th><th>前体</th><th>概率</th></tr></thead><tbody>' + stepRows + '</tbody></table></div></details>';
      return '<details class="dbg-route"' + (ri === 0 ? ' open' : '') + '>' + head +
        '<div class="dbg-route-body">' +
        (scheme
          ? '<div class="rx-title-row"><span class="rx-title">结构式路线</span><span class="small muted">目标在顶 · 向下拆到可购买原料 · 点击结构下方 SMILES 可复制</span></div>' + scheme + rawTable
          : '<div class="table-wrap"><table class="tbl tbl-compact resp dbg-route-tbl">' +
            '<colgroup><col class="dbg-col-step"><col class="dbg-col-prod"><col class="dbg-col-react"><col class="dbg-col-prob"></colgroup>' +
            '<thead><tr><th>步骤</th><th>产物</th><th>前体</th><th>概率</th></tr></thead><tbody>' + stepRows + '</tbody></table></div>') +
        '</div></details>';
    }).join('');
  }
  const sm = Array.isArray(r.starting_materials) ? r.starting_materials : [];
  if (sm.length) {
    html += '<div class="dbg-subhead">起始原料（' + sm.length + '）</div><div class="dbg-pill-wrap">' + sm.map(molChip).join('') + '</div>';
  }
  return html;
}
function feasibilityResultHtml(r) {
  const steps = Array.isArray(r.steps) ? r.steps : [];
  const issues = Array.isArray(r.issues) ? r.issues : [];
  const passed = num(r.passed_steps), total = num(r.step_count) || steps.length;
  let html = '<div class="dbg-statline row">' +
    '<span class="pill ' + (total && passed >= total ? 'green' : 'orange') + '">命中 ' + passed + ' / ' + total + ' 步</span>' +
    (r.overall_score !== undefined && r.overall_score !== null ? '<span class="pill blue">综合得分 ' + (Number(r.overall_score) * 100).toFixed(1) + '%</span>' : '') +
    (r.top_k !== undefined ? '<span class="pill">top_k ' + num(r.top_k) + '</span>' : '') + '</div>';
  if (!steps.length) return html + '<div class="empty">没有返回步骤评分</div>';
  html += '<div class="rx-title-row"><span class="rx-title">结构式复算</span><span class="small muted">前体结构 → 期望产物结构 · 点击 SMILES 可复制</span></div>';
  html += feasibilityStepsHtml(r);
  if (issues.length) html += '<div class="dbg-subhead">校验提示</div><ul class="small muted dbg-issues">' + issues.map(x => '<li>' + esc(cleanMsg(String(x))) + '</li>').join('') + '</ul>';
  return html;
}
/* 可行性评分：每一步用 前体结构 → 期望产物结构 展示，并给出该步 top 候选结构 */
function feasibilityStepsHtml(r) {
  const steps = Array.isArray(r && r.steps) ? r.steps : [];
  if (!steps.length) return '';
  return '<div class="fs-list">' + steps.map(s => {
    let status;
    if (s.status === 'ok') status = '<span class="pill green">命中</span>';
    else if (s.status === 'not_reproduced') status = '<span class="pill red">未命中</span>';
    else if (s.status === 'invalid_smiles') status = '<span class="pill orange">SMILES 无效</span>';
    else status = '<span class="pill">' + esc(s.status || '—') + '</span>';
    const rs = (Array.isArray(s.reactants) ? s.reactants : []).map(x => String(x || '').trim()).filter(Boolean);
    const left = rs.length
      ? rs.map(x => molCardHtml(x, '前体', '', '')).join('<div class="ps-plus" aria-hidden="true">+</div>')
      : '<span class="small muted">—</span>';
    const prod = String(s.product || '').trim();
    const right = prod ? molCardHtml(prod, '产物', '', '') : '<span class="small muted">—</span>';
    const tp = (s.details && Array.isArray(s.details.top_products)) ? s.details.top_products : [];
    let topHtml = '';
    if (tp.length) {
      topHtml = '<details class="dbg-raw fs-top"><summary>查看该步 top 候选（' + tp.length + '）</summary><div class="fw-grid">' +
        tp.map((p, j) => {
          const smi = String(p.smiles || '').trim();
          let badge = '', bcls = '';
          if (s.matched_product && smi === s.matched_product) { badge = '命中'; bcls = 'green'; }
          else if (prod && smi === prod) { badge = '期望产物'; bcls = 'blue'; }
          return '<div class="fw-item">' + molCardHtml(smi, '候选 ' + (j + 1), badge, bcls, probPill(p.probability)) + '</div>';
        }).join('') + '</div></details>';
    }
    return '<div class="fs-step">' +
      '<div class="fs-step-head"><span class="ps-idx">第 ' + num(s.step_index) + ' 步</span>' +
        '<span class="row fs-step-right">' + status + probPill(s.score) + '</span></div>' +
      '<div class="ps-scroll"><div class="ps-rxn fw-rxn">' +
        '<div class="ps-side ps-reactants">' + left + '</div>' +
        '<div class="ps-arrow"><span class="ps-arrow-line"></span><span class="ps-arrow-txt">正向复算 →</span><span class="ps-arrow-line"></span></div>' +
        '<div class="ps-side ps-product">' + right + '</div>' +
      '</div></div>' + topHtml + '</div>';
  }).join('') + '</div>';
}
function forwardResultHtml(r) {
  const products = (Array.isArray(r.products) && r.products.length) ? r.products : (Array.isArray(r.top_products) ? r.top_products : []);
  const reactants = Array.isArray(r.reactants) ? r.reactants : [];
  const pills = ['<span class="pill blue">候选产物 ' + products.length + ' 个</span>'];
  if (r.top_k !== undefined) pills.push('<span class="pill">top_k ' + num(r.top_k) + '</span>');
  if (r.status === 'ok') pills.push('<span class="pill green">命中期望产物</span>');
  else if (r.status === 'not_reproduced') pills.push('<span class="pill red">未命中期望产物</span>');
  if (r.status && r.score !== null && r.score !== undefined) {
    const sc = num(r.score);
    pills.push('<span class="pill ' + (sc >= 0.5 ? 'green' : (sc > 0 ? 'blue' : '')) + '">命中概率 ' + probText(sc) + '</span>');
  }
  let html = '<div class="dbg-statline row">' + pills.join('') + '</div>';
  if (products.length || r.product || reactants.length) {
    html += '<div class="rx-title-row"><span class="rx-title">结构式反应</span><span class="small muted">反应物 → 候选产物 · 点击 SMILES 可复制</span></div>';
    html += forwardReactionsHtml(r);
  }
  if (!products.length) {
    html += '<div class="empty">模型没有返回候选产物</div>';
  } else {
    html += '<details class="dbg-raw"><summary>查看 SMILES 产物明细</summary><div class="table-wrap" style="margin-top:6px"><table class="tbl tbl-compact resp"><thead><tr><th>#</th><th>产物 SMILES</th><th>概率</th><th>标记</th></tr></thead><tbody>' +
      products.map((p, i) => {
        const marks = [];
        if (r.matched && p.smiles === r.matched) marks.push('<span class="pill green">命中</span>');
        if (r.product && p.smiles === r.product && !(r.matched && p.smiles === r.matched)) marks.push('<span class="pill">期望产物</span>');
        return '<tr><td class="small muted" data-label="#">' + (i + 1) + '</td><td data-label="产物 SMILES">' + molChip(p.smiles || '') + '</td>' +
          '<td data-label="概率">' + probPill(p.probability) + '</td><td data-label="标记">' + (marks.length ? marks.join(' ') : '<span class="small muted">—</span>') + '</td></tr>';
      }).join('') + '</tbody></table></div></details>';
  }
  const issues = Array.isArray(r.issues) ? r.issues : [];
  if (issues.length) html += '<div class="dbg-subhead">校验提示</div><ul class="small muted dbg-issues">' + issues.map(x => '<li>' + esc(cleanMsg(String(x))) + '</li>').join('') + '</ul>';
  return html;
}
/* 正向预测：反应物结构 → 期望产物结构，下面以结构卡片列出每个候选产物 */
function forwardReactionsHtml(r) {
  const products = (Array.isArray(r.products) && r.products.length) ? r.products : (Array.isArray(r.top_products) ? r.top_products : []);
  const reactants = (Array.isArray(r.reactants) ? r.reactants : []).map(x => String(x || '').trim()).filter(Boolean);
  let html = '';
  if (reactants.length || r.product) {
    const left = reactants.length
      ? reactants.map(s => molCardHtml(s, '反应物', '', '')).join('<div class="ps-plus" aria-hidden="true">+</div>')
      : '<span class="small muted">—</span>';
    const expBadge = r.matched ? '已命中' : (r.status === 'not_reproduced' ? '未命中' : '');
    const right = r.product
      ? molCardHtml(r.product, '期望产物', expBadge, r.matched ? 'green' : 'red')
      : '<div class="fw-no-target small muted">未提供期望产物，候选产物见下方</div>';
    html += '<div class="fw-overview"><div class="ps-scroll"><div class="ps-rxn fw-rxn">' +
      '<div class="ps-side ps-reactants">' + left + '</div>' +
      '<div class="ps-arrow"><span class="ps-arrow-line"></span><span class="ps-arrow-txt">正向预测 →</span><span class="ps-arrow-line"></span></div>' +
      '<div class="ps-side ps-product">' + right + '</div>' +
      '</div></div></div>';
  }
  if (products.length) {
    html += '<div class="fw-cand-head"><span class="rx-title">候选产物</span><span class="small muted">' + products.length + ' 个 · 概率从高到低</span></div>' +
      '<div class="fw-grid">' + products.map((p, i) => {
        const smi = String(p.smiles || '').trim();
        let badge = '', badgeCls = '';
        if (r.matched && smi === r.matched) { badge = '命中'; badgeCls = 'green'; }
        else if (r.product && smi === r.product) { badge = '期望产物'; badgeCls = 'blue'; }
        return '<div class="fw-item">' +
          molCardHtml(smi, '候选 ' + (i + 1), badge, badgeCls, probPill(p.probability)) +
          '</div>';
      }).join('') + '</div>';
  }
  return html;
}

/* ---------- 运行状况区 ---------- */
function statsHtml(d) {
  const s = d || {};
  const svc = s.service || {}, counts = s.model_counts || {}, models = s.models || [];
  const q = s.queue || {}, hw = s.hardware || {}, mem = hw.memory || {}, gpu = hw.gpu, cfg = s.settings || {};
  const unavailable = models.filter(m => !m.installed || m.state === 'unavailable').length;
  const callable = (s.callable_models || []).length;
  const gpuTxt = gpu ? ('显存空闲 ' + num(hw.gpu_vram_free_gb).toFixed(1) + ' / ' + num(hw.gpu_vram_total_gb).toFixed(1) + ' GB') : '未检测到 GPU';
  return '<div class="stats-strip">' +
    '<div class="stat"><div class="stat-label"><span class="dot green"></span>模型服务</div>' +
      '<div class="stat-big">' + esc(fmtUptime(svc.uptime_s)) + '</div>' +
      '<div class="stat-foot"><span>v' + esc(svc.version || '—') + '</span><span>RSIP v' + esc(svc.protocol_version === undefined ? '—' : svc.protocol_version) + '</span><span>' + (svc.auth_required ? 'API Key 鉴权开启' : 'API Key 鉴权关闭') + '</span></div></div>' +
    '<div class="stat"><div class="stat-label">模型池</div>' +
      '<div class="stat-big">' + num(counts.loaded) + '<small>/ ' + models.length + ' 就绪</small></div>' +
      '<div class="stat-foot"><span>加载中 <b>' + num(counts.loading) + '</b></span><span>失败 <b>' + num(counts.failed) + '</b></span><span>未安装 <b>' + unavailable + '</b></span><span>可调用 <b>' + callable + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">任务队列</div>' +
      '<div class="stat-big">' + num(q.running) + '<small>执行中 · ' + num(q.queued) + ' 排队</small></div>' +
      '<div class="stat-foot"><span>常驻上限 <b>' + num(cfg.max_resident) + '</b></span><span>硬件可运行 <b>' + ((s.runnable_models || []).length) + '</b></span><span>默认 <b class="mono">' + esc(s.default_model || '—') + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">宿主机资源</div>' +
      '<div class="stat-big">' + num(mem.percent).toFixed(0) + '<small>% 内存占用</small></div>' +
      '<div class="stat-foot"><span>内存可用 <b>' + num(mem.available_gb).toFixed(1) + ' / ' + num(mem.total_gb).toFixed(1) + ' GB</b></span><span>' + esc(gpuTxt) + '</span><span>CPU <b>' + num(hw.cpu && hw.cpu.cores) + ' 核</b></span></div></div>' +
    '</div>';
}
function modelPoolHtml(d) {
  const s = d || {};
  const models = s.models || [];
  const q = s.queue || {};
  const runningBy = q.running_by_model || {}, pendingBy = q.pending_by_model || {};
  const counts = s.model_counts || {};
  const cards = models.length ? models.map(m => {
    const badges = [];
    if (m.default) badges.push('<span class="pill blue">默认</span>');
    if (m.preload) badges.push('<span class="pill purple">预加载</span>');
    const tierBadge = m.tier === 'forward' ? '<span class="pill purple dbg-mc-tier">独立正向</span>' : '';
    const inflight = num(m.inflight), running = runningBy[m.key], pending = num(pendingBy[m.key]);
    let flags = '';
    if (inflight > 0 || running) flags += '<span class="pill blue">执行中' + (inflight > 1 ? ' ×' + inflight : '') + '</span>';
    if (pending > 0) flags += '<span class="pill purple">排队 ' + pending + '</span>';
    let prog = '';
    if (m.state === 'loading') {
      prog = '<div class="dbg-mc-prog"><progress class="md-prog" value="' + Math.max(3, Math.min(100, num(m.progress))) + '" max="100"></progress>' +
        '<div class="small muted">' + esc(loadingLabel(m)) + '</div></div>';
    } else if (m.state === 'failed') {
      prog = '<div class="small err-text dbg-mc-err">' + esc(cleanMsg(m.error || '加载失败')) + '</div>';
    }
    let workerCell;
    if (m.state === 'ready') workerCell = m.worker_healthy ? '<span class="pill green">健康</span>' : '<span class="pill red">无响应</span>';
    else if (m.state === 'loading') workerCell = '<span class="pill blue">启动中</span>';
    else if (m.state === 'failed') workerCell = '<span class="pill red">启动失败</span>';
    else if (m.state === 'unavailable') workerCell = '<span class="small muted">未安装</span>';
    else workerCell = '<span class="small muted">未启动</span>';
    const loadCell = m.state === 'ready' ? (m.load_seconds ? fmtDuration(m.load_seconds) : '—')
      : (m.state === 'loading' ? num(m.elapsed).toFixed(0) + 's…' : '—');
    const callCell = m.last_call_ms ? fmtMs(m.last_call_ms) : '—';
    const usedCell = m.last_used_at ? fmtAgo(m.last_used_at) : '';
    const busy = (state._dbgBusy || {})[m.key] || '';
    let acts = '';
    if (m.installed && (m.state === 'unloaded' || m.state === 'failed')) {
      acts += '<button type="button" class="btn sm primary" data-dbg-act="load" data-dbg-key="' + esc(m.key) + '"' + (busy ? ' disabled' : '') + '>' +
        (busy === 'load' ? '请求中…' : (m.state === 'failed' ? '重试加载' : '加载')) + '</button>';
    }
    if (m.state === 'ready' || m.state === 'loading') {
      acts += '<button type="button" class="btn sm danger" data-dbg-act="unload" data-dbg-key="' + esc(m.key) + '"' + (busy ? ' disabled' : '') + '>' +
        (busy === 'unload' ? '卸载中…' : (m.state === 'loading' ? '取消加载' : '卸载')) + '</button>';
    }
    if (!acts) acts = '<span class="small muted">—</span>';
    const cls = 'dbg-model-card' + (m.state === 'ready' ? ' is-ready' : (m.state === 'loading' ? ' is-loading' : (m.state === 'failed' ? ' is-failed' : '')));
    return '<div class="' + cls + '">' +
      '<div class="dbg-mc-head"><div class="dbg-mc-id">' +
        '<div class="dbg-mc-name"><b>' + esc(modelLabel(m)) + '</b>' + badges.join('') + '</div>' +
        '<div class="dbg-mc-key-row"><span class="dbg-mc-key mono" title="' + esc(m.key) + '">' + esc(m.key) + '</span>' + tierBadge + '</div></div>' +
        '<div class="dbg-mc-state">' + statePill(m.state) + '</div></div>' +
      (flags ? '<div class="dbg-mc-flag dbg-pill-wrap">' + flags + '</div>' : '') +
      prog +
      '<div class="dbg-mc-meta">' +
        '<div class="dbg-mc-kv"><span class="dbg-mc-k">Worker</span><span class="dbg-mc-v">' + workerCell + '</span></div>' +
        '<div class="dbg-mc-kv"><span class="dbg-mc-k">启动</span><span class="dbg-mc-v" title="' + esc(loadCell) + '">' + esc(loadCell) + '</span></div>' +
        '<div class="dbg-mc-kv"><span class="dbg-mc-k">上次</span><span class="dbg-mc-v" title="' + esc(callCell) + '">' + esc(callCell) + '</span></div>' +
      '</div>' +
      '<div class="dbg-mc-foot"><span class="dbg-mc-used">' + (usedCell ? '最近 ' + esc(usedCell) : '尚未使用') + '</span>' +
        '<div class="md-actions">' + acts + '</div></div></div>';
  }).join('') : '<div class="empty">暂无模型</div>';
  return '<div class="card dbg-pool-card"><div class="card-head"><div><h3 class="card-title">模型池</h3>' +
    '<div class="card-sub">共 ' + models.length + ' 个 · 已就绪 ' + num(counts.loaded) + ' · 加载中 ' + num(counts.loading) + ' · 失败 ' + num(counts.failed) + '</div></div>' +
    '<button type="button" class="btn sm ghost" data-nav="models">模型管理 ' + icon('arrow') + '</button></div>' +
    '<div class="dbg-pool-grid">' + cards + '</div></div>';
}
function kvRows(rows) {
  return '<div class="kv dbg-kv">' + rows.map(r => '<span class="k">' + esc(r[0]) + '</span><span>' + r[1] + '</span>').join('') + '</div>';
}
function listPills(arr, cls) {
  if (!arr || !arr.length) return '<span class="muted">无</span>';
  return '<div class="dbg-pill-wrap">' + arr.map(k => '<span class="pill ' + (cls || '') + '">' + esc(k) + '</span>').join('') + '</div>';
}
function envHtml(d) {
  const s = d || {};
  const hw = s.hardware || {}, cpu = hw.cpu || {}, mem = hw.memory || {}, gpu = hw.gpu, prov = s.provider || {}, cfg = s.settings || {};
  const ps = PROVIDER_STATUS[prov.status] || { label: prov.status || '未知', cls: '' };
  const memPct = Math.max(0, Math.min(100, num(mem.percent)));
  const gpuUsed = gpu ? num(gpu.memory_used_mb) / 1024 : 0;
  const gpuTotal = gpu ? num(gpu.memory_total_mb) / 1024 : 0;
  const gpuPct = gpuTotal > 0 ? Math.max(0, Math.min(100, gpuUsed / gpuTotal * 100)) : 0;
  const hwHtml = '<div class="dbg-hw-grid">' +
    '<div class="dbg-hw-cell"><div class="dbg-hw-k">' + icon('cpu') + 'CPU</div>' +
      '<div class="dbg-hw-v">' + num(cpu.cores) + '<small>核</small></div>' +
      '<div class="dbg-hw-sub" title="' + esc(cpu.model || '') + '">' + esc(cpu.model || '未知型号') + '</div></div>' +
    '<div class="dbg-hw-cell"><div class="dbg-hw-k">' + icon('mem') + '内存</div>' +
      '<div class="dbg-hw-v">' + memPct.toFixed(0) + '<small>% 已用</small></div>' +
      '<div class="meter"><i style="width:' + memPct + '%"></i></div>' +
      '<div class="dbg-hw-sub" title="已用 ' + num(mem.used_gb).toFixed(1) + ' GB · 可用 ' + num(mem.available_gb).toFixed(1) + ' GB">' + num(mem.used_gb).toFixed(1) + ' / ' + num(mem.total_gb).toFixed(1) + ' GB · 可用 ' + num(mem.available_gb).toFixed(1) + ' GB</div></div>' +
    '<div class="dbg-hw-cell"><div class="dbg-hw-k">' + icon('gpu') + '显卡</div>' +
      (gpu
        ? '<div class="dbg-hw-v">' + num(gpu.utilization) + '<small>% 利用率 · ' + num(gpu.temperature) + '°C</small></div>' +
          '<div class="meter green"><i style="width:' + gpuPct + '%"></i></div>' +
          '<div class="dbg-hw-sub" title="' + esc(gpu.name || '') + ' · 显存 ' + gpuUsed.toFixed(1) + ' / ' + gpuTotal.toFixed(1) + ' GB">' + esc(gpu.name || 'GPU') + ' · 显存 ' + gpuUsed.toFixed(1) + ' / ' + gpuTotal.toFixed(1) + ' GB</div>'
        : '<div class="dbg-hw-v small muted">未检测到 GPU</div><div class="dbg-hw-sub">仅 CPU 推理</div>') +
    '</div>' +
    '<div class="dbg-hw-cell"><div class="dbg-hw-k">' + icon('bug') + '主机</div>' +
      '<div class="dbg-hw-v dbg-hw-host" title="' + esc(hw.hostname || '') + '">' + esc(hw.hostname || '—') + '</div>' +
      '<div class="dbg-hw-sub" title="' + esc(cpu.os || '') + '">' + esc(cpu.os || '未知系统') + '</div></div>' +
    '</div>';
  const provHtml = '<div class="dbg-prov">' +
    '<div class="dbg-prov-top"><span class="pill ' + ps.cls + '">' + esc(ps.label) + '</span>' +
      '<span class="small muted dbg-prov-msg">' + esc(cleanMsg(prov.message || '') || '—') + '</span></div>' +
    '<div class="dbg-prov-meta"><span>节点 <b class="mono">' + esc(prov.node_name || '—') + '</b></span>' +
      '<span>' + (prov.enabled ? '已启用' : '未启用') + '</span>' +
      '<span>' + (prov.accepting ? '接单中' : '不接单') + '</span>' +
      '<span>' + (prov.online ? '在线' : '离线') + '</span></div>' +
    (prov.busy
      ? '<div class="dbg-pill-wrap dbg-prov-busy">' +
          '<span class="pill">社区 ' + num(prov.busy.community_inflight) + ' / ' + num(prov.busy.capacity || 0) + '</span>' +
          '<span class="pill">本地在途 ' + (num(prov.busy.local_pending) + num(prov.busy.local_running)) + '</span>' +
          '<span class="pill">加载中 ' + num(prov.busy.loading_models) + '</span>' +
          '<span class="pill">effort ' + num(prov.busy.effort).toFixed(1) + '</span>' +
        '</div>'
      : '') +
    '</div>';
  const cfgRows = [
    ['默认模型', '<code>' + esc(cfg.default_model || '—') + '</code>', 0],
    ['懒加载', (cfg.lazy_load ? '<span class="pill green">开启</span>' : '<span class="pill">关闭</span>') + (num(cfg.idle_unload_s) > 0 ? ' · 空闲 ' + num(cfg.idle_unload_s) + ' 秒自动卸载' : ' · 不自动卸载'), 0],
    ['常驻上限', num(cfg.max_resident) + ' 个模型', 0],
    ['内存守门', cfg.memory_guard ? '<span class="pill green">开启</span> 启动前校验空闲内存 / 显存' : '<span class="pill">关闭</span>', 0],
    ['允许切换模型', cfg.allow_model_switch ? '是' : '否（仅默认模型）', 0],
    ['API Key 鉴权', cfg.api_key_required ? '开启' : '关闭（仅本机免 Key）', 0],
    ['可调用模型', listPills(s.callable_models, 'green'), 1],
    ['硬件可运行', listPills(s.runnable_models, 'blue'), 1]
  ];
  const cfgHtml = '<div class="dbg-cfg-grid">' + cfgRows.map(r =>
    '<div class="dbg-cfg-row' + (r[2] ? ' is-wide' : '') + '"><span class="dbg-cfg-k">' + esc(r[0]) + '</span><div class="dbg-cfg-v">' + r[1] + '</div></div>').join('') + '</div>';
  return '<div class="card dbg-env-card"><div class="card-head"><div><h3 class="card-title">运行环境</h3>' +
    '<div class="card-sub">硬件 · 共享算力 · 关键配置</div></div>' +
    '<button type="button" class="btn sm ghost" data-nav="settings">系统设置 ' + icon('arrow') + '</button></div>' +
    '<div class="dbg-subhead">硬件资源</div>' + hwHtml +
    '<div class="dbg-subhead">共享算力</div>' + provHtml +
    '<div class="dbg-subhead">关键配置</div>' + cfgHtml + '</div>';
}
function errorsHtml(d) {
  const errs = (d && d.recent_errors) || [];
  const rows = errs.length ? errs.map(e =>
    '<div class="log-row"><span class="log-time">' + fmtTime(e.ts) + '</span>' +
    '<span class="lvl ' + (e.level === 'warn' ? 'warn' : (e.level === 'error' ? 'error' : 'info')) + '">' + esc(String(e.level || 'error').toUpperCase()) + '</span>' +
    '<span class="log-src">' + esc(e.source || '—') + '</span>' +
    '<span class="grow">' + esc(cleanMsg(e.message || '')) + '</span></div>').join('')
    : '<div class="empty"><span class="dbg-err-ok">' + icon('check') + '</span><span>运行正常，暂无错误日志</span></div>';
  return '<div class="card dbg-err-card"><div class="card-head"><div><h3 class="card-title">最近错误日志</h3>' +
    '<div class="card-sub">' + (errs.length ? '最近 ' + errs.length + ' 条 error 级日志（地址已折叠）' : '后端当前没有错误级日志') + '</div></div>' +
    '<button type="button" class="btn sm ghost" data-nav="logs">全部日志 ' + icon('arrow') + '</button></div>' +
    '<div class="dbg-errs dbg-errs-scroll">' + rows + '</div></div>';
}

/* ---------- 最近调试记录 ---------- */
function historyHtml() {
  const list = state.debugHistory || [];
  const items = list.length ? list.map((h, i) => {
    const ok = !!h.ok;
    const res = h.cancelled ? '<span class="pill orange">已停止</span>' : (ok ? '<span class="pill green">成功</span>' : '<span class="pill red">失败</span>');
    const code = (!ok && !h.cancelled && h.error_code) ? '<span class="dbg-hist-code mono" title="' + esc(h.error_code) + '">' + esc(h.error_code) + '</span>' : '';
    const elapsed = h.cancelled ? '—' : fmtMs(h.elapsed_ms);
    const req = historySummary(h.payload);
    return '<div class="dbg-hist-item">' +
      '<div class="dbg-hist-main">' +
        '<div class="dbg-hist-top">' + res + '<span class="dbg-hist-mode">' + esc(MODE_NAME[h.mode] || h.mode || '—') + '</span>' +
          '<span class="dbg-hist-model mono" title="' + esc(h.model || '') + '">' + esc(h.model || '—') + '</span>' + code +
          '<span class="dbg-hist-time">' + fmtTime(h.ts) + '</span></div>' +
        '<div class="dbg-hist-bottom"><span class="dbg-hist-req mono" title="' + esc(req) + '">' + esc(req) + '</span>' +
          '<span class="dbg-hist-ms">' + esc(elapsed) + '</span></div>' +
      '</div>' +
      '<div class="dbg-hist-acts">' +
        '<button type="button" class="btn sm" data-dbg-hist="view" data-idx="' + i + '">查看</button>' +
        '<button type="button" class="btn sm ghost" data-dbg-hist="fill" data-idx="' + i + '">回填</button>' +
      '</div></div>';
  }).join('') : '<div class="empty dbg-hist-empty">' + icon('bug') + '<div>还没有调试记录</div><span class="small muted">完成一次测试后自动保存在本机</span></div>';
  return '<div class="card dbg-hist-card"><div class="card-head"><div><h3 class="card-title">最近调试记录</h3>' +
    '<div class="card-sub">保留最近 ' + HISTORY_MAX + ' 条 · 仅存本机</div></div>' +
    '<button type="button" class="btn sm danger" id="dbgClearHist"' + (list.length ? '' : ' disabled') + '>清空</button></div>' +
    '<div class="dbg-hist-list">' + items + '</div></div>';
}
function openHistoryModal(idx) {
  const item = (state.debugHistory || [])[idx];
  if (!item) return;
  const statusTxt = item.cancelled ? '已停止等待' : (item.ok ? '成功' : '失败') + (item.error_code ? ' · ' + item.error_code : '');
  const rows = [
    ['时间', fmtTime(item.ts)],
    ['模式', (MODE_NAME[item.mode] || item.mode || '—') + '（' + (item.mode || '—') + '）'],
    ['模型', item.model || '—'],
    ['结果', statusTxt],
    ['总耗时', item.cancelled ? '—' : fmtMs(item.elapsed_ms)],
    ['调用耗时', fmtMs(item.call_ms)],
    ['排队耗时', fmtMs(item.queue_ms)],
    ['模型启动耗时', item.load_seconds ? fmtDuration(item.load_seconds) : '—'],
    ['Job ID', item.job_id || '—'],
    ['错误信息', item.error ? cleanMsg(item.error) : '—']
  ];
  const body = '<div class="kv">' + rows.map(r => '<span class="k">' + esc(r[0]) + '</span><span>' + esc(r[1] || '—') + '</span>').join('') + '</div>' +
    '<div class="sep"></div><div class="card-title">请求参数</div><pre class="docspre" style="margin-top:6px">' + esc(safeJson(item.payload || {})) + '</pre>' +
    (item.result ? '<div class="sep"></div><div class="card-title">测试结果</div>' + historyResultHtml(item) : '') +
    (item.result_omitted ? '<div class="small muted" style="margin-top:6px">结果体积较大，未写入本机历史（仅保留摘要）</div>' : '');
  openModal('调试记录 · ' + fmtTime(item.ts), body,
    '<button type="button" class="btn" id="dbgHistFill">回填到表单</button><button type="button" class="btn" data-modal-close>关闭</button>');
  hydrateMolStructs($('#modalBody'));
  const fillBtn = $('#dbgHistFill');
  if (fillBtn) fillBtn.addEventListener('click', () => {
    closeModal();
    if (state._dbgCtrl) { toast('测试执行中，暂不能回填', 'error'); return; }
    fillFormFromPayload(item.payload || {}, item.mode);
  });
}
function clearHistory() {
  if (!(state.debugHistory || []).length) return;
  confirmDialog('清空调试记录', '确定清空本机保存的所有调试记录？', '清空', true, async () => {
    state.debugHistory = [];
    try { localStorage.removeItem(HISTORY_KEY); } catch (e) { /* 忽略 */ }
    paintZone('#dbgHistoryWrap', historyHtml());
    toast('已清空调试记录', 'ok');
  });
}

/* ---------- 模型池操作（加载 / 卸载） ---------- */
async function modelAction(act, key) {
  if (!key || (act !== 'load' && act !== 'unload')) return;
  const busy = state._dbgBusy || (state._dbgBusy = {});
  if (busy[key]) return;
  busy[key] = act;
  paintZone('#dbgPools', modelPoolHtml(state.data.debug || {}));
  try {
    const out = await api('/admin/api/models/' + encodeURIComponent(key) + '/' + act, { method: 'POST', body: act === 'load' ? {} : undefined });
    const evicted = (out && out.evicted) || [];
    if (act === 'load') {
      const msg = (out && out.started === false)
        ? (key + ' 已在加载或已就绪')
        : ('已开始加载 ' + key + (evicted.length ? '；已自动卸载 ' + evicted.join('、') : ''));
      toast(msg, 'ok');
    } else {
      toast('已卸载 ' + key, 'ok');
    }
  } catch (err) {
    toast(cleanMsg((err && err.message) || String(err)), 'error');
  } finally {
    delete busy[key];
    if (state.page === 'debug') {
      paintZone('#dbgPools', modelPoolHtml(state.data.debug || {}));
      load().catch(() => {});
      if (act === 'load') setTimeout(() => { if (state.page === 'debug') load().catch(() => {}); }, 1500);
    }
  }
}

/* ---------- 事件绑定 ---------- */
function bindEvents() {
  const root = $('#dbgRoot');
  if (!root || root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', e => {
    const modeBtn = e.target.closest('[data-dbg-mode]');
    if (modeBtn) { if (!state._dbgCtrl) setMode(modeBtn.getAttribute('data-dbg-mode')); return; }
    const feasBtn = e.target.closest('[data-dbg-feas]');
    if (feasBtn) { if (!state._dbgCtrl) setFeasInput(feasBtn.getAttribute('data-dbg-feas')); return; }
    const copyEl = e.target.closest('[data-dbg-copy]');
    if (copyEl) { copyText(copyEl.getAttribute('data-dbg-copy') || '', 'SMILES 已复制'); return; }
    if (e.target.closest('#dbgExample')) { if (!state._dbgCtrl) fillExample(); return; }
    if (e.target.closest('#dbgReset')) { if (!state._dbgCtrl) resetForm(); return; }
    if (e.target.closest('#dbgRetrySuggested')) {
      if (state._dbgCtrl) return;
      const last = state.debugLast || {};
      const rec = (last.result && last.result.no_result && last.result.no_result.recommended_params) || {};
      if (!Object.keys(rec).length) return;
      applyPayloadToForm(Object.assign({}, last.payload || {}, rec));
      runDebug();
      return;
    }
    if (e.target.closest('#dbgRun')) { runDebug(); return; }
    if (e.target.closest('#dbgCancel')) { cancelRun(); return; }
    if (e.target.closest('#dbgClearHist')) { clearHistory(); return; }
    if (e.target.closest('#dbgCopyJson')) {
      const entry = state.debugLast;
      if (entry) copyText(safeJson(entry.raw || entry), 'JSON 已复制');
      return;
    }
    const act = e.target.closest('[data-dbg-act]');
    if (act) { modelAction(act.getAttribute('data-dbg-act'), act.getAttribute('data-dbg-key') || ''); return; }
    const hist = e.target.closest('[data-dbg-hist]');
    if (hist) {
      const idx = Number(hist.getAttribute('data-idx'));
      const item = (state.debugHistory || [])[idx];
      if (!item) return;
      if (hist.getAttribute('data-dbg-hist') === 'view') openHistoryModal(idx);
      else if (state._dbgCtrl) toast('测试执行中，暂不能回填', 'error');
      else fillFormFromPayload(item.payload || {}, item.mode);
    }
  });
  root.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      if (!state._dbgCtrl) { e.preventDefault(); runDebug(); }
      return;
    }
    if (e.key === 'Escape' && state._dbgCtrl) { e.preventDefault(); cancelRun(); }
  });
  root.addEventListener('change', e => {
    if (e.target && e.target.id === 'dbgModel') {
      state.debugModel = e.target.value;
      refreshModelHint(state.data.debug || {});
    }
  });
}

/* ---------- 页面入口 ---------- */
export async function load() {
  const data = await api('/admin/api/debug/status');
  if (state.page !== 'debug') return;
  state.data.debug = data;
  renderIfChanged('debug', data);
}
export async function silent() {
  const data = await api('/admin/api/debug/status');
  return state.page === 'debug' ? data : null;
}
export function teardown() {
  // 切换菜单只停掉本页的计时器，不取消进行中的请求：请求归属全局 state，
  // 切回本页时 paint() 会恢复「正在运行」界面，完成后结果也会落进当前结果 / 历史记录。
  stopRunTicker();
}

function rootHtml() {
  return '<div id="dbgRoot" class="dbg-page">' +
    '<div id="dbgStatus"></div>' +
    '<div class="dbg-main"><div id="dbgFormWrap"></div><div id="dbgResult"></div></div>' +
    '<div id="dbgPools"></div>' +
    '<div id="dbgInfo" class="dbg-info">' +
      '<div id="dbgEnv"></div>' +
      '<div class="dbg-side"><div id="dbgErrWrap"></div><div id="dbgHistoryWrap"></div></div>' +
    '</div>' +
    '</div>';
}

export function paint(data) {
  const box = $('#content');
  const st = (data && typeof data === 'object' && !Array.isArray(data)) ? data : (state.data.debug || {});
  if (!$('#dbgRoot')) {
    if (!MODES.includes(state.debugMode)) state.debugMode = 'predict';
    const initList = modelList(st, state.debugMode);
    if (!initList.some(m => m.key === state.debugModel)) state.debugModel = defaultModelFor(state.debugMode, st);
    box.innerHTML = rootHtml();
    bindEvents();
    const formWrap = $('#dbgFormWrap');
    if (formWrap) formWrap.innerHTML = formHtml(st);
  }
  updateModeTabs();
  refreshModelSelect(st);
  refreshModelHint(st);
  paintZone('#dbgStatus', statsHtml(st));
  paintZone('#dbgPools', modelPoolHtml(st));
  paintZone('#dbgEnv', envHtml(st));
  paintZone('#dbgErrWrap', errorsHtml(st));
  renderResult();
  paintZone('#dbgHistoryWrap', historyHtml());
  if (state._dbgCtrl) {
    // 从其它菜单切回时请求仍在进行：恢复「执行中」按钮状态并重新启动计时
    setRunningUi(true);
    startRunTicker();
  }
}
