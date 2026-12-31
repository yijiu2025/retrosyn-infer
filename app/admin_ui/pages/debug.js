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
  search: { smiles: 'CC(=O)Oc1ccccc1C(=O)O', preset: 'fast', time_limit: 30, max_routes: 3, max_depth: 3, max_calls: 60, use_forward_filter: false },
  feasibility: { steps: [{ step_index: 1, product: 'CC(=O)Oc1ccccc1C(=O)O', reactants: ['CC(=O)Cl', 'O=C(O)c1ccccc1O'] }], top_k: 5 },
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
  MODEL_LOAD_FAILED: '模型加载失败：请查看模型池中的错误信息、运行日志，或检查显存 / 内存是否充足。',
  FORWARD_LOAD_FAILED: '正向模型加载失败：请查看模型池中 forward_pistachio 的错误信息。',
  FORWARD_LOAD_TIMEOUT: '正向模型加载超时（>180 秒）：请稍后重试或查看模型池状态。',
  TIMEOUT: '等待超时并已取消作业：可适当降低 time_limit / max_calls 后重试。',
  JOB_FAILED: '作业执行失败：展开下方作业日志查看具体原因。',
  INTERNAL: '服务内部错误：请查看运行日志。',
  CANCELLED: '已停止等待本次响应。同步请求可能仍在后台执行，可在「任务中心」按来源「调试调用」查看或取消。',
  REQUEST_FAILED: '请求没有正常返回：请检查本机模型服务是否在线。'
};

state._dbgCtrl = state._dbgCtrl || null;
state._dbgBusy = state._dbgBusy || {};
state._dbgTicker = state._dbgTicker || null;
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
function modelOptions(data) {
  const list = modelList(data, state.debugMode);
  if (!list.length) return '<option value="">（暂无可选模型）</option>';
  return list.map(m => '<option value="' + esc(m.key) + '"' + (m.key === state.debugModel ? ' selected' : '') + '>' +
    esc(m.label) + '（' + esc(m.key) + '）' + (m.default ? ' · 默认' : '') + '</option>').join('');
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
      hint.innerHTML = '<span class="small muted">未选择模型</span>';
    } else {
      const parts = [statePill(m.state)];
      if (m.tier === 'forward') parts.push('<span class="pill purple">独立正向</span>');
      if (m.default) parts.push('<span class="pill blue">默认</span>');
      if (m.state === 'ready') {
        parts.push('<span class="small ' + (m.worker_healthy ? 'muted' : 'err-text') + '">Worker ' + (m.worker_healthy ? '健康' : '无响应') + ' · 启动耗时 ' + (m.load_seconds ? fmtDuration(m.load_seconds) : '—') + '</span>');
      } else if (m.state === 'loading') {
        parts.push('<span class="small muted">' + esc(loadingLabel(m)) + '</span>');
      } else if (m.state === 'failed') {
        parts.push('<span class="small err-text">' + esc(cleanMsg(m.error || '加载失败')) + '</span>');
      } else if (m.state === 'unloaded') {
        parts.push('<span class="small muted">发起测试时会先同步加载该模型（耗时取决于模型大小，请耐心等待）</span>');
      } else if (m.state === 'unavailable') {
        parts.push('<span class="small err-text">权重未安装，请先到「安装模型」页安装</span>');
      }
      hint.innerHTML = parts.join(' ');
    }
  }
  const running = !!state._dbgCtrl;
  const runBtn = $('#dbgRun');
  if (runBtn && !running) runBtn.disabled = !m || m.state === 'unavailable';
}

/* ---------- 表单 ---------- */
function formHtml(data) {
  return '<div class="card dbg-form-card">' +
    '<div class="card-head"><div><h3 class="card-title">发起调试请求</h3>' +
    '<div class="card-sub">直接调用所选模型并同步返回结果；不经 API Key / 配额，用量按来源「调试调用」记录</div></div>' +
    '<div class="btn-row"><button class="btn sm" id="dbgExample" title="填入当前模式的示例参数">填入示例</button>' +
    '<button class="btn sm ghost" id="dbgReset" title="恢复当前模式的默认参数">重置</button></div></div>' +
    '<div class="doc-tabs dbg-mode-tabs" role="tablist" aria-label="测试模式">' +
      MODE_TABS.map(t => '<button class="doc-tab' + (t[0] === state.debugMode ? ' active' : '') + '" role="tab" data-dbg-mode="' + t[0] + '" title="' + esc(t[2]) + '">' + esc(t[1]) + '</button>').join('') +
    '</div>' +
    '<div id="dbgForm">' +
      '<div class="field"><label for="dbgModel">测试模型</label>' +
        '<select id="dbgModel">' + modelOptions(data) + '</select>' +
        '<div class="field-hint dbg-model-hint" id="dbgModelHint"></div></div>' +
      '<div id="dbgModeFields">' + modeFieldsHtml(state.debugMode) + '</div>' +
      '<div class="dbg-actions row">' +
        '<button class="btn primary" id="dbgRun">' + icon('play') + '<span>开始测试</span></button>' +
        '<button class="btn danger hidden" id="dbgCancel">停止等待</button>' +
        '<span class="small muted" id="dbgRunHint"></span>' +
      '</div>' +
    '</div></div>';
}
function modeFieldsHtml(mode) {
  if (mode === 'predict') {
    return '<div class="field"><label for="dbgSmiles">目标产物 SMILES <span class="muted">（必填）</span></label>' +
      '<input type="text" id="dbgSmiles" class="mono" spellcheck="false" autocomplete="off" placeholder="例如 CC(=O)Oc1ccccc1C(=O)O（阿司匹林）">' +
      '<div class="field-hint">给定目标分子，逆合成模型返回候选前体及概率</div></div>' +
      '<div class="dbg-inline"><div class="field"><label for="dbgNumResults">候选数量 num_results</label>' +
      '<input type="number" id="dbgNumResults" min="1" max="20" step="1" value="5"></div></div>';
  }
  if (mode === 'search') {
    return '<div class="field"><label for="dbgSmiles">目标产物 SMILES <span class="muted">（必填）</span></label>' +
      '<input type="text" id="dbgSmiles" class="mono" spellcheck="false" autocomplete="off" placeholder="例如 CC(=O)Oc1ccccc1C(=O)O（阿司匹林）"></div>' +
      '<div class="dbg-inline">' +
        '<div class="field"><label for="dbgPreset">搜索预设 preset</label><select id="dbgPreset">' + PRESETS.map(p => '<option value="' + p[0] + '">' + esc(p[1]) + '</option>').join('') + '</select></div>' +
        '<div class="field"><label for="dbgTime">时间上限 time_limit（秒）</label><input type="number" id="dbgTime" min="10" max="600" step="5" value="30"></div>' +
        '<div class="field"><label for="dbgRoutes">最多路线 max_routes</label><input type="number" id="dbgRoutes" min="1" max="20" step="1" value="3"></div>' +
        '<div class="field"><label for="dbgDepth">最大深度 max_depth</label><input type="number" id="dbgDepth" min="1" max="8" step="1" value="3"></div>' +
        '<div class="field"><label for="dbgCalls">调用上限 max_calls</label><input type="number" id="dbgCalls" min="5" max="400" step="5" value="60"></div>' +
      '</div>' +
      '<label class="switch dbg-switch"><input type="checkbox" id="dbgFwdFilter"><span class="track"></span>' +
      '<span><b>正向模型过滤 use_forward_filter</b><br><span class="small muted">用 forward_pistachio 过滤候选反应并返回通过率；首次会自动加载正向模型</span></span></label>';
  }
  if (mode === 'feasibility') {
    return '<div class="field"><label for="dbgSteps">路线步骤 steps <span class="muted">（JSON 数组，可选）</span></label>' +
      '<textarea id="dbgSteps" spellcheck="false" placeholder="' + esc(STEPS_PLACEHOLDER) + '"></textarea>' +
      '<div class="field-hint">每步一个对象：product（产物）+ reactants（前体数组）；steps 为空时改用下方的单步快捷填写</div></div>' +
      '<div class="dbg-subhead">单步快捷填写（steps 为空时生效）</div>' +
      '<div class="field"><label for="dbgSmiles">产物 SMILES</label>' +
      '<input type="text" id="dbgSmiles" class="mono" spellcheck="false" autocomplete="off" placeholder="例如 CC(=O)Oc1ccccc1C(=O)O"></div>' +
      '<div class="field"><label for="dbgReactants">前体 SMILES <span class="muted">（多个用 . 或换行分隔）</span></label>' +
      '<input type="text" id="dbgReactants" class="mono" spellcheck="false" autocomplete="off" placeholder="例如 CC(=O)Cl.O=C(O)c1ccccc1O"></div>' +
      '<div class="dbg-inline"><div class="field"><label for="dbgTopK">每步候选数 top_k</label>' +
      '<input type="number" id="dbgTopK" min="1" max="50" step="1" value="5"></div></div>';
  }
  return '<div class="field"><label for="dbgReactants">反应物 SMILES <span class="muted">（必填，多个用 . 分隔，也支持逗号 / 分号 / 换行）</span></label>' +
    '<input type="text" id="dbgReactants" class="mono" spellcheck="false" autocomplete="off" placeholder="例如 CC(=O)Cl.O=C(O)c1ccccc1O"></div>' +
    '<div class="field"><label for="dbgProduct">期望产物 SMILES <span class="muted">（可选，用于命中校验）</span></label>' +
    '<input type="text" id="dbgProduct" class="mono" spellcheck="false" autocomplete="off" placeholder="例如 CC(=O)Oc1ccccc1C(=O)O"></div>' +
    '<div class="dbg-inline"><div class="field"><label for="dbgTopK">候选产物数 top_k</label>' +
    '<input type="number" id="dbgTopK" min="1" max="50" step="1" value="5"></div></div>';
}
function setVal(sel, v) {
  const el = $(sel);
  if (el && v !== undefined && v !== null) el.value = String(v);
}
function applyPayloadToForm(p) {
  const v = p || {};
  setVal('#dbgSmiles', v.smiles);
  setVal('#dbgNumResults', v.num_results);
  setVal('#dbgPreset', v.preset);
  setVal('#dbgTime', v.time_limit);
  setVal('#dbgRoutes', v.max_routes);
  setVal('#dbgDepth', v.max_depth);
  setVal('#dbgCalls', v.max_calls);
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
  $$('#dbgRoot [data-dbg-mode]').forEach(b => b.classList.toggle('active', b.getAttribute('data-dbg-mode') === state.debugMode));
}
function setMode(mode, force) {
  if (!MODES.includes(mode)) return;
  if (!force && state.debugMode === mode) return;
  state.debugMode = mode;
  rerenderFields();
  updateModeTabs();
  const st = state.data.debug || {};
  const list = modelList(st, mode);
  if (!list.some(m => m.key === state.debugModel)) state.debugModel = defaultModelFor(mode, st);
  refreshModelSelect(st, true);
  refreshModelHint(st);
}
function fillExample() {
  const mode = state.debugMode;
  const ex = EXAMPLES[mode];
  if (!ex) return;
  rerenderFields();
  applyPayloadToForm(ex);
  toast('已填入「' + (MODE_NAME[mode] || mode) + '」示例参数', 'ok');
}
function resetForm() {
  rerenderFields();
  toast('已重置为默认参数', 'ok');
}
function fillFormFromPayload(payload, mode) {
  const p = payload || {};
  const m = mode || p.mode || state.debugMode;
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
    if (readChecked('#dbgFwdFilter')) payload.use_forward_filter = true;
  } else if (mode === 'feasibility') {
    const stepsRaw = readStr('#dbgSteps');
    let steps = null;
    if (stepsRaw) {
      try { steps = JSON.parse(stepsRaw); }
      catch (e) { throw new Error('steps 不是合法 JSON：' + (e && e.message ? e.message : e)); }
      if (steps === null || typeof steps !== 'object') throw new Error('steps 必须是对象数组');
      if (Array.isArray(steps) && !steps.length) steps = null;
    }
    if (steps) {
      payload.steps = steps;
    } else {
      const smiles = readStr('#dbgSmiles');
      const reactants = parseSmilesList(readStr('#dbgReactants'));
      if (!smiles) throw new Error('请填写 steps JSON，或填写单步快捷方式的产物与前体 SMILES');
      if (!reactants.length) throw new Error('单步快捷方式需要同时填写前体 SMILES（多个用 . 分隔）');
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
    if (hint) hint.textContent = '正在等待模型返回结果 · 已等待 ' + sec.toFixed(0) + ' 秒（若模型未加载会先同步加载，可能需要数十秒）';
  };
  tick();
  state._dbgTicker = setInterval(tick, 500);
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
  state._dbgCtrl = null;
  state._dbgRunningMode = '';
  state._dbgRunningModel = '';
  state.debugLast = entry;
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
    body = '<div class="dbg-running"><span class="dbg-spin"></span><div class="grow"><b>正在执行「' + esc(MODE_NAME[rmode] || rmode) + '」测试 · 模型 <span class="mono">' + esc(rmodel) + '</span></b>' +
      '<div class="small muted">已等待 <span id="dbgRunElapsed">0.0s</span> · 同步请求最长等待约 10 分钟（search 为时间上限 + 120 秒）；可点击「停止等待」放弃本次等待</div></div></div>';
  } else if (!entry) {
    body = '<div class="empty">还没有测试结果。在左侧选择模式和模型，点击「开始测试」即可查看返回。</div>';
  } else {
    sub = (MODE_NAME[entry.mode] || entry.mode || '') + ' · ' + (entry.model || '—');
    body = metaHtml(entry) + (entry.ok ? resultBodyHtml(entry) : failureHtml(entry)) +
      '<details class="dbg-raw"><summary>原始 JSON 响应</summary><pre class="docspre">' + esc(safeJson(entry.raw || entry)) + '</pre></details>';
  }
  const copyBtn = (!running && entry && entry.raw)
    ? '<button class="btn sm" id="dbgCopyJson">' + icon('copy') + '<span>复制 JSON</span></button>' : '';
  return '<div class="card dbg-result-card"><div class="card-head"><div><h3 class="card-title">测试结果</h3>' +
    (sub ? '<div class="card-sub">' + esc(sub) + '</div>' : (!running ? '<div class="card-sub">同步返回 · 字段化展示，可展开原始 JSON</div>' : '')) +
    '</div>' + copyBtn + '</div>' + body + '</div>';
}
function renderResult() {
  const el = $('#dbgResult');
  if (!el) return;
  const html = resultCardHtml();
  const sig = hashStr(html);
  if (el.dataset.sig === sig && el.firstChild) return;
  el.innerHTML = html;
  el.dataset.sig = sig;
}
function metaHtml(entry) {
  const parts = [];
  if (entry.cancelled) parts.push('<span class="pill orange">已停止等待</span>');
  else if (entry.ok) parts.push('<span class="pill green"><span class="dot green"></span>成功</span>');
  else parts.push('<span class="pill red"><span class="dot red"></span>失败</span>');
  parts.push('<span class="pill blue">' + esc(MODE_NAME[entry.mode] || entry.mode || '—') + '</span>');
  parts.push('<span class="pill">模型 <b class="mono">' + esc(entry.model || '—') + '</b></span>');
  if (num(entry.elapsed_ms)) parts.push('<span class="pill">总耗时 ' + fmtMs(entry.elapsed_ms) + '</span>');
  if (num(entry.call_ms)) parts.push('<span class="pill">调用 ' + fmtMs(entry.call_ms) + '</span>');
  if (num(entry.queue_ms)) parts.push('<span class="pill">排队 ' + fmtMs(entry.queue_ms) + '</span>');
  if (num(entry.load_seconds)) parts.push('<span class="pill">模型启动 ' + fmtDuration(entry.load_seconds) + '</span>');
  if (entry.job_id) parts.push('<span class="small muted mono">job ' + esc(entry.job_id) + '</span>');
  parts.push('<span class="small muted">' + fmtTime(entry.ts) + '</span>');
  return '<div class="row dbg-result-meta">' + parts.join('') + '</div>';
}
function failureHtml(entry) {
  const code = esc(entry.error_code || 'ERROR');
  const http = entry.status ? ' · HTTP ' + esc(entry.status) : '';
  const st = entry.status_text ? ' · 作业状态 ' + esc(entry.status_text) : '';
  const hint = ERROR_HINTS[entry.error_code] || '';
  let html = '<div class="dbg-result-err">' + icon('info') + '<div class="grow"><b>' + code + http + st + '</b>' +
    '<div>' + esc(cleanMsg(entry.error || '未知错误')) + '</div>' +
    (hint ? '<div class="small" style="opacity:.85;margin-top:4px">' + esc(hint) + '</div>' : '') +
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
  html += '<div class="table-wrap"><table class="tbl tbl-compact"><thead><tr><th>#</th><th>候选前体</th><th>概率</th><th>反应式</th></tr></thead><tbody>' +
    list.map((it, i) => {
      const reactants = Array.isArray(it.reactants) ? it.reactants : [];
      const rs = reactants.length ? reactants.map(x => '<code class="dbg-mol-chip">' + esc(x) + '</code>').join('') : '<span class="small muted">—</span>';
      return '<tr><td class="small muted">' + (i + 1) + '</td><td><div class="dbg-pill-wrap">' + rs + '</div></td><td>' + probPill(it.probability) + '</td>' +
        '<td class="small mono dbg-mol">' + esc(it.reaction || (reactants.join('.') + '>>' + (it.product || target))) + '</td></tr>';
    }).join('') + '</tbody></table></div>';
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
  if (stats.rxn_model_calls_used !== undefined) pills.push('<span class="pill">模型调用 ' + num(stats.rxn_model_calls_used) + ' 次</span>');
  if (stats.expansions !== undefined) pills.push('<span class="pill">展开 ' + num(stats.expansions) + '</span>');
  if (stats.num_nodes_in_final_tree !== undefined) pills.push('<span class="pill">树节点 ' + num(stats.num_nodes_in_final_tree) + '</span>');
  if (num(r.filtered_out)) pills.push('<span class="pill orange">required_materials 过滤掉 ' + num(r.filtered_out) + ' 条</span>');
  let html = '<div class="dbg-statline row">' + pills.join('') + '</div>';
  if (r.target) {
    html += '<div class="small muted" style="margin-bottom:8px">目标：<span class="mono">' + esc(r.target) + '</span>' +
      (r.original_target && r.original_target !== r.target ? '（原始 ' + esc(r.original_target) + '）' : '') + '</div>';
  }
  if (!routes.length) {
    html += '<div class="empty">没有搜索到完整合成路线（可尝试增大时间上限 / 深度 / 调用上限，或换用已验证目标）</div>';
  } else {
    html += routes.map((rt, ri) => {
      const steps = Array.isArray(rt.steps) ? rt.steps : [];
      const head = '<div class="row-between dbg-route-head"><b>路线 ' + (ri + 1) + '</b><div class="row">' +
        '<span class="pill">' + num(rt.num_steps || steps.length) + ' 步</span>' +
        (rt.total_probability !== undefined && rt.total_probability !== null ? '<span class="pill blue">总概率 ' + probText(rt.total_probability) + '</span>' : '') +
        (rt.material_count !== undefined ? '<span class="pill">起始原料 ' + num(rt.material_count) + ' 种</span>' : '') +
        '</div></div>';
      const stepRows = steps.map((s, si) => {
        const rs = Array.isArray(s.reactants) ? s.reactants : [];
        return '<tr><td class="small muted">' + (si + 1) + '</td><td class="small mono dbg-mol">' + esc(s.product || '—') + '</td>' +
          '<td><div class="dbg-pill-wrap">' + (rs.length ? rs.map(x => '<code class="dbg-mol-chip">' + esc(x) + '</code>').join('') : '<span class="small muted">—</span>') + '</div></td>' +
          '<td>' + probPill(s.probability) + '</td></tr>';
      }).join('');
      return '<div class="dbg-route">' + head +
        '<div class="table-wrap"><table class="tbl tbl-compact"><thead><tr><th>步骤</th><th>产物</th><th>前体</th><th>概率</th></tr></thead><tbody>' + stepRows + '</tbody></table></div></div>';
    }).join('');
  }
  const sm = Array.isArray(r.starting_materials) ? r.starting_materials : [];
  if (sm.length) {
    html += '<div class="dbg-subhead">起始原料（' + sm.length + '）</div><div class="dbg-pill-wrap">' + sm.map(x => '<code class="dbg-mol-chip">' + esc(x) + '</code>').join('') + '</div>';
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
  const rows = steps.map(s => {
    let status;
    if (s.status === 'ok') status = '<span class="pill green">命中</span>';
    else if (s.status === 'not_reproduced') status = '<span class="pill red">未命中</span>';
    else if (s.status === 'invalid_smiles') status = '<span class="pill orange">SMILES 无效</span>';
    else status = '<span class="pill">' + esc(s.status || '—') + '</span>';
    const rs = Array.isArray(s.reactants) ? s.reactants : [];
    return '<tr><td class="small muted">' + num(s.step_index) + '</td><td class="small mono dbg-mol">' + esc(s.product || '—') + '</td>' +
      '<td><div class="dbg-pill-wrap">' + (rs.length ? rs.map(x => '<code class="dbg-mol-chip">' + esc(x) + '</code>').join('') : '<span class="small muted">—</span>') + '</div></td>' +
      '<td>' + status + '</td><td>' + probPill(s.score) + '</td></tr>';
  }).join('');
  html += '<div class="table-wrap"><table class="tbl tbl-compact"><thead><tr><th>步骤</th><th>产物</th><th>前体</th><th>状态</th><th>得分</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
  if (issues.length) html += '<div class="dbg-subhead">校验提示</div><ul class="small muted dbg-issues">' + issues.map(x => '<li>' + esc(cleanMsg(String(x))) + '</li>').join('') + '</ul>';
  const tops = steps.filter(s => s.details && Array.isArray(s.details.top_products) && s.details.top_products.length);
  if (tops.length) {
    html += '<details class="dbg-raw"><summary>查看各步 top 候选（' + tops.length + ' 步）</summary>' + tops.map(s => {
      const tp = s.details.top_products || [];
      return '<div class="dbg-top-step"><div class="small"><b>第 ' + num(s.step_index) + ' 步</b> <span class="muted">期望产物</span> <code class="dbg-mol-chip">' + esc(s.product || '—') + '</code></div>' +
        tp.map(p => '<div class="dbg-top-row">' + probPill(p.probability) +
          '<code class="dbg-mol-chip">' + esc(p.smiles || '—') + '</code>' +
          (p.smiles && s.matched_product && p.smiles === s.matched_product ? '<span class="pill green">命中</span>' : '') + '</div>').join('') +
        '</div>';
    }).join('') + '</details>';
  }
  return html;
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
  if (reactants.length) {
    html += '<div class="dbg-req-line"><span class="small muted">反应物</span><div class="dbg-pill-wrap">' +
      reactants.map(x => '<code class="dbg-mol-chip">' + esc(x) + '</code>').join('') + '</div></div>';
  }
  if (r.product) {
    html += '<div class="dbg-req-line"><span class="small muted">期望产物</span><code class="dbg-mol-chip">' + esc(r.product) + '</code>' +
      (r.matched ? '<span class="pill green">已命中</span>' : '<span class="pill red">未命中</span>') + '</div>';
  }
  if (!products.length) return html + '<div class="empty">模型没有返回候选产物</div>';
  html += '<div class="table-wrap"><table class="tbl tbl-compact"><thead><tr><th>#</th><th>产物 SMILES</th><th>概率</th><th>标记</th></tr></thead><tbody>' +
    products.map((p, i) => {
      const marks = [];
      if (r.matched && p.smiles === r.matched) marks.push('<span class="pill green">命中</span>');
      if (r.product && p.smiles === r.product && !(r.matched && p.smiles === r.matched)) marks.push('<span class="pill">期望产物</span>');
      return '<tr><td class="small muted">' + (i + 1) + '</td><td class="mono small dbg-mol">' + esc(p.smiles || '—') + '</td>' +
        '<td>' + probPill(p.probability) + '</td><td>' + (marks.length ? marks.join(' ') : '<span class="small muted">—</span>') + '</td></tr>';
    }).join('') + '</tbody></table></div>';
  const issues = Array.isArray(r.issues) ? r.issues : [];
  if (issues.length) html += '<div class="dbg-subhead">校验提示</div><ul class="small muted dbg-issues">' + issues.map(x => '<li>' + esc(cleanMsg(String(x))) + '</li>').join('') + '</ul>';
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
  const rows = models.length ? models.map(m => {
    const badges = [];
    if (m.default) badges.push('<span class="pill blue">默认</span>');
    if (m.preload) badges.push('<span class="pill purple">预加载</span>');
    if (m.tier === 'forward') badges.push('<span class="pill purple">独立正向</span>');
    const inflight = num(m.inflight), running = runningBy[m.key], pending = num(pendingBy[m.key]);
    let stateCell = statePill(m.state);
    if (inflight > 0 || running) stateCell += ' <span class="pill blue">执行中' + (inflight > 1 ? ' ×' + inflight : '') + '</span>';
    if (pending > 0) stateCell += ' <span class="pill purple">排队 ' + pending + '</span>';
    if (m.state === 'loading') {
      stateCell += '<div class="md-prog-wrap"><progress class="md-prog" value="' + Math.max(3, Math.min(100, num(m.progress))) + '" max="100"></progress></div>' +
        '<div class="small muted">' + esc(loadingLabel(m)) + '</div>';
    } else if (m.state === 'failed') {
      stateCell += '<div class="small err-text">' + esc(cleanMsg(m.error || '加载失败')) + '</div>';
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
    const usedCell = m.last_used_at ? fmtAgo(m.last_used_at) : '—';
    const busy = (state._dbgBusy || {})[m.key] || '';
    let acts = '';
    if (m.installed && (m.state === 'unloaded' || m.state === 'failed')) {
      acts += '<button class="btn sm primary" data-dbg-act="load" data-dbg-key="' + esc(m.key) + '"' + (busy ? ' disabled' : '') + '>' +
        (busy === 'load' ? '请求中…' : (m.state === 'failed' ? '重试加载' : '加载')) + '</button>';
    }
    if (m.state === 'ready' || m.state === 'loading') {
      acts += '<button class="btn sm danger" data-dbg-act="unload" data-dbg-key="' + esc(m.key) + '"' + (busy ? ' disabled' : '') + '>' +
        (busy === 'unload' ? '卸载中…' : (m.state === 'loading' ? '取消加载' : '卸载')) + '</button>';
    }
    if (!acts) acts = '<span class="small muted">—</span>';
    return '<tr><td><div class="dbg-mname"><b>' + esc(m.label) + '</b>' + badges.join('') + '</div>' +
      '<div class="small muted mono">' + esc(m.key) + '</div></td>' +
      '<td>' + stateCell + '</td><td>' + workerCell + '</td>' +
      '<td class="small nowrap">' + esc(loadCell) + '</td><td class="small nowrap">' + esc(callCell) + '</td>' +
      '<td class="small muted nowrap">' + esc(usedCell) + '</td>' +
      '<td class="nowrap"><div class="md-actions">' + acts + '</div></td></tr>';
  }).join('') : '<tr><td colspan="7"><div class="empty">暂无模型</div></td></tr>';
  return '<div class="card"><div class="card-head"><div><h3 class="card-title">模型池与 Worker 健康</h3>' +
    '<div class="card-sub">共 ' + models.length + ' 个模型 · 已就绪 ' + num(counts.loaded) + ' · 加载中 ' + num(counts.loading) + ' · 失败 ' + num(counts.failed) +
    ' · Worker 列为实时探测结果；加载 / 卸载与「模型管理」页等效</div></div>' +
    '<button class="btn sm ghost" data-nav="models">模型管理 ' + icon('arrow') + '</button></div>' +
    '<div class="table-wrap"><table class="tbl dbg-models"><thead><tr><th>模型</th><th>状态</th><th>Worker</th><th>启动耗时</th><th>上次耗时</th><th>最近使用</th><th>操作</th></tr></thead><tbody>' +
    rows + '</tbody></table></div></div>';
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
  const hwRows = [
    ['CPU', num(cpu.cores) + ' 核 · ' + esc(cpu.model || '未知') + (cpu.os ? ' · ' + esc(cpu.os) : '')],
    ['内存', num(mem.used_gb).toFixed(1) + ' / ' + num(mem.total_gb).toFixed(1) + ' GB（' + num(mem.percent).toFixed(0) + '%，可用 ' + num(mem.available_gb).toFixed(1) + ' GB）'],
    ['显卡', gpu
      ? esc(gpu.name) + ' · 显存 ' + Math.round(num(gpu.memory_used_mb) / 1024) + ' / ' + Math.round(num(gpu.memory_total_mb) / 1024) + ' GB · 利用率 ' + num(gpu.utilization) + '% · ' + num(gpu.temperature) + '°C'
      : '<span class="muted">未检测到 NVIDIA 显卡（仅 CPU 推理）</span>'],
    ['主机', '<span class="mono">' + esc(hw.hostname || '—') + '</span>']
  ];
  const provRows = [
    ['状态', '<span class="pill ' + ps.cls + '">' + esc(ps.label) + '</span> <span class="small muted">' + esc(cleanMsg(prov.message || '')) + '</span>'],
    ['节点', '<span class="mono">' + esc(prov.node_name || '—') + '</span> · ' + (prov.enabled ? '已启用' : '未启用') + ' · ' + (prov.accepting ? '接单中' : '不接单') + (prov.online ? ' · 在线' : ' · 离线')],
    ['繁忙度', (prov.busy && prov.busy.busy)
      ? '<span class="pill orange">繁忙' + (prov.accepting_reason || prov.busy.reason ? ' · ' + esc(prov.accepting_reason || prov.busy.reason) : '') + '</span>'
      : (prov.enabled ? '<span class="pill ' + (prov.accepting ? 'green' : '') + '">' + (prov.accepting ? '空闲 · 接单中' : '未接单') + '</span>' : '<span class="muted">未启用共享</span>'),
      (prov.busy ? (function () {
        var b = prov.busy || {};
        return '<div class="dbg-pill-wrap" style="margin-top:4px">' +
          '<span class="pill">社区 ' + num(b.community_inflight) + ' / ' + num(b.capacity || 0) + '</span>' +
          '<span class="pill">本地在途 ' + (num(b.local_pending) + num(b.local_running)) + '</span>' +
          '<span class="pill">加载中 ' + num(b.loading_models) + '</span>' +
          '<span class="pill">effort ' + num(b.effort).toFixed(1) + '</span></div>';
      })() : '')]
  ];
  const cfgRows = [
    ['默认模型', '<code>' + esc(cfg.default_model || '—') + '</code>'],
    ['懒加载', (cfg.lazy_load ? '<span class="pill green">开启</span>' : '<span class="pill">关闭</span>') + ' ' + (num(cfg.idle_unload_s) > 0 ? '· 空闲 ' + num(cfg.idle_unload_s) + ' 秒自动卸载' : '· 不自动卸载')],
    ['常驻上限', num(cfg.max_resident) + ' 个模型'],
    ['内存守门', cfg.memory_guard ? '开启（启动前校验空闲内存 / 显存）' : '关闭'],
    ['允许切换模型', cfg.allow_model_switch ? '是' : '否（仅默认模型）'],
    ['API Key 鉴权', cfg.api_key_required ? '开启' : '关闭（仅本机免 Key）'],
    ['可调用模型', listPills(s.callable_models, 'green')],
    ['硬件可运行', listPills(s.runnable_models, 'blue')]
  ];
  return '<div class="card"><div class="card-head"><div><h3 class="card-title">运行环境与关键配置</h3>' +
    '<div class="card-sub">硬件、共享算力与影响模型调用行为的关键配置</div></div>' +
    '<button class="btn sm ghost" data-nav="settings">系统设置 ' + icon('arrow') + '</button></div>' +
    '<div class="dbg-subhead">硬件资源</div>' + kvRows(hwRows) +
    '<div class="dbg-subhead">共享算力</div>' + kvRows(provRows) +
    '<div class="dbg-subhead">关键配置</div>' + kvRows(cfgRows) + '</div>';
}
function errorsHtml(d) {
  const errs = (d && d.recent_errors) || [];
  const rows = errs.length ? errs.map(e =>
    '<div class="log-row"><span class="log-time">' + fmtTime(e.ts) + '</span>' +
    '<span class="lvl ' + (e.level === 'warn' ? 'warn' : (e.level === 'error' ? 'error' : 'info')) + '">' + esc(String(e.level || 'error').toUpperCase()) + '</span>' +
    '<span class="log-src">' + esc(e.source || '—') + '</span>' +
    '<span class="grow">' + esc(cleanMsg(e.message || '')) + '</span></div>').join('')
    : '<div class="empty">暂无错误日志</div>';
  return '<div class="card"><div class="card-head"><div><h3 class="card-title">最近错误日志</h3>' +
    '<div class="card-sub">' + (errs.length ? '最近 ' + errs.length + ' 条 error 级日志（地址信息已折叠）' : '后端当前没有错误级日志') + '</div></div>' +
    '<button class="btn sm ghost" data-nav="logs">全部日志 ' + icon('arrow') + '</button></div>' +
    '<div class="dbg-errs dbg-errs-scroll">' + rows + '</div></div>';
}

/* ---------- 最近调试记录 ---------- */
function historyHtml() {
  const list = state.debugHistory || [];
  const rows = list.length ? list.map((h, i) => {
    const ok = !!h.ok;
    const res = h.cancelled ? '<span class="pill orange">已停止</span>' : (ok ? '<span class="pill green">成功</span>' : '<span class="pill red" title="' + esc(cleanMsg(h.error || '')) + '">失败</span>');
    const code = (!ok && !h.cancelled && h.error_code) ? ' <span class="small muted mono">' + esc(h.error_code) + '</span>' : '';
    const elapsed = h.cancelled ? '—' : fmtMs(h.elapsed_ms);
    const req = historySummary(h.payload);
    return '<tr><td class="small muted nowrap">' + fmtTime(h.ts) + '</td>' +
      '<td>' + esc(MODE_NAME[h.mode] || h.mode || '—') + '<div class="small muted mono">' + esc(h.mode || '') + '</div></td>' +
      '<td class="mono small">' + esc(h.model || '—') + '</td>' +
      '<td>' + res + code + '</td>' +
      '<td class="num small">' + esc(elapsed) + '</td>' +
      '<td class="small mono dbg-hist-req" title="' + esc(req) + '">' + esc(req) + '</td>' +
      '<td class="nowrap"><button class="btn sm" data-dbg-hist="view" data-idx="' + i + '">查看</button> ' +
      '<button class="btn sm ghost" data-dbg-hist="fill" data-idx="' + i + '">回填</button></td></tr>';
  }).join('') : '<tr><td colspan="7"><div class="empty">还没有调试记录；完成一次测试后会自动记录在这里（仅保存在本机浏览器）</div></td></tr>';
  return '<div class="card"><div class="card-head"><div><h3 class="card-title">最近调试记录</h3>' +
    '<div class="card-sub">保留最近 ' + HISTORY_MAX + ' 条，只保存在本机浏览器；「回填」会把当时的请求参数填回表单</div></div>' +
    '<div class="btn-row"><button class="btn sm danger" id="dbgClearHist"' + (list.length ? '' : ' disabled') + '>清空记录</button></div></div>' +
    '<div class="table-wrap"><table class="tbl"><thead><tr><th>时间</th><th>模式</th><th>模型</th><th>结果</th><th class="num">耗时</th><th>请求摘要</th><th>操作</th></tr></thead><tbody>' +
    rows + '</tbody></table></div></div>';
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
    (item.result ? '<div class="sep"></div><div class="card-title">测试结果</div><pre class="docspre" style="margin-top:6px">' + esc(safeJson(item.result)) + '</pre>' : '') +
    (item.result_omitted ? '<div class="small muted" style="margin-top:6px">结果体积较大，未写入本机历史（仅保留摘要）</div>' : '');
  openModal('调试记录 · ' + fmtTime(item.ts), body,
    '<button class="btn" id="dbgHistFill">回填到表单</button><button class="btn" data-modal-close>关闭</button>');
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
    if (e.target.closest('#dbgExample')) { if (!state._dbgCtrl) fillExample(); return; }
    if (e.target.closest('#dbgReset')) { if (!state._dbgCtrl) resetForm(); return; }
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
export const silent = load;
export function teardown() {
  if (state._dbgCtrl) { try { state._dbgCtrl.abort(); } catch (e) { /* 忽略 */ } }
  stopRunTicker();
}

function rootHtml() {
  return '<div id="dbgRoot">' +
    '<div id="dbgStatus"></div>' +
    '<div class="dbg-main"><div id="dbgFormWrap"></div><div id="dbgResult"></div></div>' +
    '<div id="dbgPools"></div>' +
    '<div id="dbgInfo" class="grid c2 dbg-info"></div>' +
    '<div id="dbgHistoryWrap"></div>' +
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
  paintZone('#dbgInfo', envHtml(st) + errorsHtml(st));
  renderResult();
  paintZone('#dbgHistoryWrap', historyHtml());
}
