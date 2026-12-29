/* 模型管理：硬件面板、模型卡操作、模型服务配置（唯一模型操作入口） */
import { $, $$, esc, num, fmtBytes, hashStr, toast, openModal, closeModal, setModalCloseHook, isWindowsClient } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, loadPage, paintZone } from '../core/state.js';
import { hardwarePanelHtml, modelCardHtml, meterBar } from '../core/ui.js';

const FALLBACK_MODELS = [
  { key: 'uspto50k', label: 'USPTO-50K', dirname: 'retrochimera_uspto50k', kind: 'reverse' },
  { key: 'pistachio', label: 'Pistachio', dirname: 'retrochimera_pistachio', kind: 'reverse' },
  { key: 'uspto_full', label: 'USPTO-FULL', dirname: 'retrochimera_uspto_full', kind: 'reverse' },
  { key: 'forward_pistachio', label: 'ForwardChimera', dirname: 'forwardchimera_denovo_pistachio', kind: 'forward' }
];

/* 模型导入状态（进程内，切换页面后保留；轮询由 /admin/api/models/import/status 驱动） */
const imp = {
  timer: null,
  models: [],
  status: null,
  source: '',
  target: '',
  busy: false,
  check: null,
  checkedSig: '',
  checkErr: '',
  msg: '',
  msgClass: 'err-text',
  modelsDir: ''
};

/* 模型在线下载状态（与「设置 → 模型权重」共用同一后端接口 /admin/api/models/download/status） */
const dl = {
  timer: null,
  open: false,
  models: [],
  modelsDir: '',
  status: null
};

export async function load() {
  const [data, st, ds] = await Promise.all([
    api('/admin/api/models'),
    api('/admin/api/models/import/status').catch(() => null),
    api('/admin/api/models/download/status').catch(() => null)
  ]);
  if (state.page !== 'models') return;
  const mdlImp = st, mdlDl = ds;
  if (mdlImp) {
    imp.status = mdlImp;
    if (mdlImp.models) imp.models = mdlImp.models;
    if (mdlImp.models_dir) imp.modelsDir = mdlImp.models_dir;
    if (mdlImp.running) startImportPoll();
  }
  if (mdlDl) {
    dl.status = mdlDl;
    if (mdlDl.models) dl.models = mdlDl.models;
    if (mdlDl.models_dir) dl.modelsDir = mdlDl.models_dir;
    if (mdlDl.running) dl.open = true;
  }
  if (mdlDl && mdlDl.running) startDlPoll(); else stopDlPoll();
  if (mdlImp && mdlImp.running) startImportPoll(); else stopImportPoll();
  state.data.models = data;
  renderIfChanged('models', data);
  syncImportUi(false);
}

/* 页面静默刷新：保留模型卡片的加载进度/状态变化（loadPage 失败提示等由 paint 处理） */
export async function silent() {
  const data = await api('/admin/api/models');
  return data;
}

/* 离开模型管理页时停止轮询（回到本页 load() 会按 running 恢复） */
export function teardown() {
  stopImportPoll();
  stopDlPoll();
}

/* ---------- 在线下载模型（与设置页「模型权重」共用 /admin/api/models/download*） ---------- */
const MD_DL_PHASE = {
  preparing: '准备中', probing: '探测下载源', downloading: '下载中', verifying: '校验 MD5',
  extracting: '解压中', done: '完成', error: '失败', cancelled: '已取消'
};

function dlModels() {
  const raw = dl.models || [];
  return Array.isArray(raw) ? raw : Object.values(raw || {});
}

function dlPanelHtml() {
  const st = dl.status || {};
  const busy = !!st.running;
  const models = dlModels();
  const rows = models.map(m => {
    const installing = busy && st.key === m.key;
    const state = m.installed ? '<span class="pill green">已安装</span>' : '<span class="pill orange">未安装</span>';
    return '<div class="row-between" style="padding:8px 0;border-top:1px dashed var(--line)">' +
      '<div><div><b>' + esc(String(m.label || m.key).split('（')[0]) + '</b> ' + state +
      (m.kind === 'forward' ? ' <span class="pill purple">独立正向</span>' : '') + '</div>' +
      '<div class="small muted"><span class="mono">' + esc(m.key) + '</span>' +
      (m.zip_bytes ? ' · 压缩包约 ' + fmtBytes(m.zip_bytes) : '') + '</div></div>' +
      '<div class="btn-row" style="margin:0"><button class="btn sm' + (m.installed ? '' : ' primary') + '" data-dl-key="' + esc(m.key) + '"' +
      (busy ? ' disabled' : '') + '>' + (installing ? '下载中…' : (m.installed ? '重新下载' : '在线下载安装')) + '</button></div></div>';
  }).join('') || '<div class="small muted">正在读取模型清单…</div>';
  return '<div class="small muted" style="margin-bottom:6px">优先从 figshare 官方源（或环境变量 <span class="mono">RETROSIN_MODEL_MIRROR</span> 指定镜像）多线程下载，' +
    '官方源不可用时自动改走国内备选（ModelScope，四个模型均已配置）；' +
    '校验 MD5 后解压到模型权重目录；取消后分片保留，下次自动续传。</div><div>' + rows + '</div>';
}

function dlStatusHtml() {
  const st = dl.status || {};
  if (st.running) {
    const pct = Math.max(1, Math.min(100, num(st.percent)));
    const logs = (st.logs || []).slice(-6);
    return '<div class="banner info" style="display:block"><div class="row-between"><span>正在下载 <b>' + esc(st.label || st.key || '模型') +
      '</b> · ' + esc(MD_DL_PHASE[st.phase] || st.phase || '处理中') + '</span><span class="pill blue">' + pct.toFixed(1) + '%</span></div>' +
      '<div style="margin:8px 0">' + meterBar(pct) + '</div>' +
      '<div class="small">' + esc(st.detail || '') + '</div>' +
      (logs.length ? '<pre class="docspre" style="margin-top:8px;max-height:110px">' + esc(logs.join('\n')) + '</pre>' : '') +
      '<div class="btn-row" style="margin-top:8px"><button class="btn sm danger" id="mdDlCancel2">取消下载</button>' +
      '<span class="small muted">取消后已下载分片保留，下次下载自动续传。</span></div></div>';
  }
  if (st.result === 'ok' || st.result === 'skipped') {
    return '<div class="banner info" style="display:block;background:var(--green-bg);color:#0f6b48">' +
      (st.result === 'skipped' ? '模型 ' + esc(st.key || '') + ' 已安装，无需重复下载。'
        : '模型 ' + esc(st.label || st.key || '') + ' 在线下载并安装完成：' + esc(st.detail || '') + '。模型卡片已刷新，可直接点击「加载」。') + '</div>';
  }
  if (st.result === 'failed') {
    return '<div class="banner err" style="display:block"><div style="white-space:pre-wrap;word-break:break-word">模型下载失败：' +
      esc(st.error || st.detail || '未知错误') + '</div></div>';
  }
  if (st.result === 'cancelled') {
    return '<div class="banner warn">已取消下载，分片已保留，可随时重试续传。</div>';
  }
  return '';
}

function paintDlUi(force) {
  const panel = $('#mdDownloadPanel');
  if (panel) {
    panel.classList.toggle('hidden', !dl.open);
    if (dl.open) {
      const html = dlPanelHtml();
      const sig = hashStr(html);
      if (force || panel.dataset.sig !== sig) { panel.innerHTML = html; panel.dataset.sig = sig; }
    }
  }
  const stBox = $('#mdDlStatus');
  if (stBox) {
    const html = dlStatusHtml();
    const sig = hashStr(html);
    if (force || stBox.dataset.sig !== sig) { stBox.innerHTML = html; stBox.dataset.sig = sig; }
  }
  const btn = $('#mdDlBtn');
  if (btn) {
    const label = dl.open ? '收起下载' : (dl.status && dl.status.running ? '下载中…' : '在线下载');
    if (btn.textContent !== label) btn.textContent = label;
  }
}

function stopDlPoll() {
  if (dl.timer) { clearTimeout(dl.timer); dl.timer = null; }
}

function startDlPoll() {
  stopDlPoll();
  let fails = 0;
  const tick = async () => {
    dl.timer = null;
    let st = null;
    try {
      st = await api('/admin/api/models/download/status');
      fails = 0;
    } catch (err) {
      fails += 1;
      if (fails > 20) return;
      dl.timer = setTimeout(tick, 1500);
      return;
    }
    if (!st) return;
    dl.status = st;
    if (st.models) dl.models = st.models;
    if (st.models_dir) dl.modelsDir = st.models_dir;
    if (state.page === 'models') paintDlUi(false);
    if (st.running) { dl.timer = setTimeout(tick, 1000); return; }
    if (st.result === 'ok' || st.result === 'skipped') {
      if (state.page === 'models') {
        toast(st.result === 'skipped' ? '模型已安装，无需重复下载' : '模型 ' + (st.label || st.key || '') + ' 下载安装完成', 'ok');
        state.sig.models = '';
        await loadPage();
      }
    } else if (st.result === 'failed') {
      if (state.page === 'models') toast('模型下载失败：' + (st.error || '未知错误'), 'error');
    } else if (st.result === 'cancelled') {
      if (state.page === 'models') toast('已取消模型下载，分片已保留', 'warn');
    }
  };
  dl.timer = setTimeout(tick, 700);
}

function renderCards(data) {
  const cards = $('#mdCards');
  if (!cards) return;
  const recByKey = {};
  (data.recommendations || []).forEach(r => { recByKey[r.key] = r; });
  const html = (data.models || []).map(m => modelCardHtml(m, {
    rec: recByKey[m.key], primary: data.recommended_primary,
    available: (data.available_models || []).includes(m.key),
    busy: state.modelBusy[m.key]
  })).join('');
  const sig = hashStr(html);
  if (cards.dataset.sig !== sig) { cards.innerHTML = html; cards.dataset.sig = sig; }
}

function renderConfig(data, force = false) {
  const cfg = $('#mdConfig');
  if (!cfg) return;
  const s = data.settings || {};
  const keys = data.model_keys || [];
  const preload = s.preload_models || [];
  const preloadOn = k => (k === 'all' ? preload.includes('all') : (k === 'none' ? !preload.length : preload.includes(k)));
  const preloadItems = ['all', 'none'].concat(keys.filter(k => k !== 'all' && k !== 'none'));
  const preloadHtml = preloadItems.map(k => '<label class="check-pill ' + (preloadOn(k) ? 'on' : '') + '" data-preload="' + esc(k) + '"><input type="checkbox" ' + (preloadOn(k) ? 'checked' : '') + '>' + esc(k === 'all' ? '全部已安装' : (k === 'none' ? '不预加载' : k)) + '</label>').join('');
  const localKeys = s.local_models || [];
  const localHtml = keys.map(k => '<label class="check-pill ' + (localKeys.includes(k) ? 'on' : '') + '" data-localmodel="' + esc(k) + '"><input type="checkbox" ' + (localKeys.includes(k) ? 'checked' : '') + '>' + esc(k) + '</label>').join('');

  const html = '<div class="card"><div class="card-head"><h3 class="card-title">模型服务配置</h3><button class="btn" id="mdReloadSettings">还原为当前配置</button></div>' +
    '<div class="grid c2">' +
      '<div class="field"><label>启动时预加载</label><div class="check-list" id="mdPreload">' + preloadHtml + '</div></div>' +
      '<div class="field"><label>默认模型</label><select id="mdDefault">' + (data.models || []).map(m =>
        '<option value="' + esc(m.key) + '" ' + (m.default ? 'selected' : '') + '>' + esc(m.label) + '（' + esc(m.key) + '）' + (m.installed ? '' : ' · 未安装') + '</option>').join('') + '</select></div>' +
    '</div><div class="grid c3">' +
      '<div class="field"><label>最大常驻模型数</label><input type="number" id="mdMaxResident" min="1" max="5" value="' + num(s.max_resident) + '"></div>' +
      '<div class="field"><label>空闲卸载（秒，0=不卸载）</label><input type="number" id="mdIdle" min="0" max="86400" value="' + num(s.idle_unload_s) + '"></div>' +
      '<div class="field"><label>懒加载</label><label class="switch"><input type="checkbox" id="mdLazy" ' + (s.lazy_load ? 'checked' : '') + '><span class="track"></span><span>请求未启动模型时自动加载</span></label></div>' +
    '</div><div class="grid c3">' +
      '<div class="field"><label>严格内存守卫</label><label class="switch"><input type="checkbox" id="mdGuard" ' + (s.memory_guard ? 'checked' : '') + '><span class="track"></span><span>加载前预判内存与显存</span></label></div>' +
      '<div class="field"><label>允许调用方选择模型</label><label class="switch"><input type="checkbox" id="mdAllowSwitch" ' + (s.allow_model_switch ? 'checked' : '') + '><span class="track"></span><span>按 model 参数选择</span></label></div>' +
      '<div class="field"><label>本机可调用模型白名单</label><div class="check-list" id="mdLocalModels">' + localHtml + '</div></div>' +
    '</div><div class="btn-row"><button class="btn primary" id="mdSave">保存配置</button></div></div>';
  const sig = hashStr(html);
  if (!force && cfg.dataset.sig === sig) return;
  const active = document.activeElement;
  if (!force && active && active !== document.body && cfg.contains(active)) return;
  cfg.innerHTML = html;
  cfg.dataset.sig = sig;
}

/* ---------- 模型压缩包导入（离线 zip） ---------- */
function importModelList() {
  const raw = imp.models;
  if (Array.isArray(raw) && raw.length) return raw;
  if (raw && typeof raw === 'object') {
    const arr = Object.values(raw);
    if (arr.length) return arr;
  }
  return FALLBACK_MODELS;
}

function impTargetPath(key, dirname) {
  const m = importModelList().find(x => x.key === key) || {};
  const dn = dirname || m.dirname || key || '';
  if (!dn || dn === 'auto') return '';
  const base = String(imp.modelsDir || '').replace(/[\\/]+$/, '');
  return base ? base + '/' + dn : dn;
}

/* 校验信息（逐项 通过/未通过 + 问题 + 提示），沿用旧版渲染样式 */
function impCheckHtml(chk, checking) {
  if (checking) {
    return '<div class="st-progress" style="margin-top:8px"><span class="muted">正在校验压缩包（结构、models.json、权重文件、磁盘余量）…</span></div>';
  }
  if (!chk) return '';
  const checks = Array.isArray(chk.checks) ? chk.checks : [];
  const problems = Array.isArray(chk.problems) ? chk.problems : [];
  const warnings = Array.isArray(chk.warnings) ? chk.warnings : [];
  if (!checks.length && !problems.length && !warnings.length) return '';
  let html = '<div class="st-progress" style="margin-top:8px">';
  html += '<div class="torch-check-list">' + checks.map(c =>
    '<div class="torch-check-row"><span class="pill ' + (c.ok ? 'green' : 'red') + '">' +
    (c.ok ? '通过' : '未通过') + '</span><span class="' + (c.ok ? '' : 'err-text') + '">' + esc(c.name || '') +
    (c.detail ? '：' + esc(c.detail) : '') + '</span></div>').join('') + '</div>';
  if (problems.length) {
    html += '<div class="err-text torch-check-msg">' + problems.map(p => '<div>• ' + esc(p) + '</div>').join('') + '</div>';
  }
  if (warnings.length) {
    html += '<div class="muted torch-check-msg">' + warnings.map(w => '<div>• ' + esc(w) + '</div>').join('') + '</div>';
  }
  html += '</div>';
  return html;
}

function impCheckSig() {
  const chk = imp.check;
  return [imp.source || '', String(imp.status && imp.status.key || ''), String(imp.target || ''),
    (chk && chk.ok) ? '1' : '0', (chk && chk.installed) ? '1' : '0'].join('|');
}

function importPanelHtml(running) {
  const checking = !!imp.busy && !!imp.source && !running;
  const hasFile = !!imp.source && !running;
  const msg = imp.msg || imp.checkErr || '';
  const target = imp.target || (running && imp.status && imp.status.target) || '';
  if (!target && !msg && !running && !hasFile) return '';
  let html = '';
  if (hasFile) {
    html += '<div class="st-panel"><div class="st-panel-title">' + (checking ? '正在校验模型压缩包' : '模型压缩包校验') + '</div>' +
      '<div class="st-kv" style="margin-top:8px"><span class="k">压缩包</span><span class="v mono">' + esc(imp.source) + '</span></div>' +
      impCheckHtml(imp.check, checking) +
      '<div class="btn-row" style="margin-top:10px"><button class="btn primary sm" id="mdImportGo"' + (imp.busy ? ' disabled' : '') + '>' +
      (imp.busy ? '校验中…' : '上传') + '</button></div></div>';
  } else if (running) {
    html += '<div class="st-panel"><div class="st-panel-title">正在导入模型</div></div>';
  }
  if (msg || target) {
    html += '<div class="sep" style="margin-top:0"></div>';
    if (msg) html += '<div class="small ' + esc(imp.msgClass || 'err-text') + '" style="margin-bottom:8px">' + esc(msg) + '</div>';
    if (target) html += '<div class="st-kv"><span class="k">安装路径</span><span class="v mono">' + esc(target) + '</span></div>';
  }
  return html;
}

function syncImportUi(force) {
  if (!$('#mdImportBar')) return;
  const st = imp.status || {};
  const running = !!st.running;
  const btn = $('#mdImportBtn');
  if (btn) {
    const label = running ? '导入中…' : (imp.busy ? '校验中…' : '选择 zip 导入');
    if (btn.textContent !== label) btn.textContent = label;
    btn.disabled = running || imp.busy;
  }
  const panel = $('#mdImportPanel');
  if (panel) {
    const html = importPanelHtml(running);
    panel.classList.toggle('hidden', !html);
    const sig = hashStr(html);
    if (force || panel.dataset.sig !== sig) {
      panel.innerHTML = html;
      panel.dataset.sig = sig;
    }
  }  const stBox = $('#mdImportStatus');
  if (stBox) {
    let sh = '';
    if (running) {
      const pct = Math.max(1, Math.min(100, num(st.percent)));
      const extra = [];
      if (st.files_total) extra.push(num(st.files_done) + '/' + num(st.files_total) + ' 个文件');
      if (st.bytes_total) extra.push(fmtBytes(st.bytes_done) + ' / ' + fmtBytes(st.bytes_total));
      const logs = (st.logs || []).slice(-6);
      sh = '<div class="banner info" style="display:block"><div class="row-between"><span>正在导入 <b>' + esc(st.label || st.key || '模型') +
        '</b></span><span class="pill blue">' + pct.toFixed(1) + '%</span></div>' +
        '<div style="margin:8px 0">' + meterBar(pct) + '</div>' +
        '<div class="small">' + esc(st.detail || '处理中…') + (extra.length ? ' · ' + esc(extra.join(' · ')) : '') + '</div>' +
        (logs.length ? '<pre class="docspre" style="margin-top:8px;max-height:120px">' + esc(logs.join('\n')) + '</pre>' : '') +
        '<div class="btn-row" style="margin-top:8px"><button class="btn sm danger" id="mdImportCancel">取消导入</button></div></div>';
    }
    const sh2 = hashStr(sh);
    if (stBox.dataset.sig !== sh2) { stBox.innerHTML = sh; stBox.dataset.sig = sh2; }
  }
  const resBox = $('#mdImportResult');
  if (resBox) {
    let rh = '';
    if (!running && st.result === 'ok') {
      rh = '<div class="banner info" style="background:var(--green-bg);color:#0f6b48">导入完成：<span class="mono">' +
        esc(st.target || '') + '</span></div>';
    } else if (!running && st.result === 'failed') {
      rh = '<div class="banner err">导入失败：' + esc(st.error || st.detail || '未知错误') + '</div>';
    } else if (!running && st.result === 'cancelled') {
      rh = '<div class="banner warn">已取消导入</div>';
    }
    const rh2 = hashStr(rh);
    if (resBox.dataset.sig !== rh2) { resBox.innerHTML = rh; resBox.dataset.sig = rh2; }
  }
}

function stopImportPoll() {
  if (imp.timer) { clearTimeout(imp.timer); imp.timer = null; }
}

function startImportPoll() {
  stopImportPoll();
  let fails = 0;
  const tick = async () => {
    imp.timer = null;
    let st = null;
    try {
      st = await api('/admin/api/models/import/status');
      fails = 0;
    } catch (err) {
      fails += 1;
      if (fails > 20) return;
      imp.timer = setTimeout(tick, 1500);
      return;
    }
    if (!st) return;
    imp.status = st;
    if (st.models) imp.models = st.models;
    if (st.models_dir) imp.modelsDir = st.models_dir;
    if (state.page === 'models') syncImportUi(false);
    if (st.running) {
      imp.timer = setTimeout(tick, 1000);
      return;
    }
    imp.busy = false;
    const result = st.result || '';
    if (result === 'ok') {
      imp.msg = '';
      imp.source = '';
      imp.check = null;
      imp.checkedSig = '';
      imp.checkErr = '';
      state.sig.models = '';
      // 重新拉取模型列表，模型卡片变为「未加载/已安装」可加载状态
      if (state.page === 'models') {
        toast('模型 ' + (st.label || st.key || '') + ' 导入完成', 'ok');
        await loadPage();
      }
    } else if (result === 'failed') {
      imp.msg = '导入失败：' + (st.error || '未知错误');
      imp.msgClass = 'err-text';
      if (state.page === 'models') toast('导入失败：' + (st.error || '未知错误'), 'error');
    } else if (result === 'cancelled') {
      imp.msg = '已取消导入';
      imp.msgClass = 'muted';
      if (state.page === 'models') toast('已取消导入', 'warn');
    }
  };
  imp.timer = setTimeout(tick, 800);
}

function confirmForceImport(label, target) {
  return new Promise(resolve => {
    let decided = false;
    openModal('覆盖已安装模型',
      '<p>模型 <b>' + esc(label || '') + '</b> 已安装，是否覆盖重装？</p>' +
      '<div class="small muted" style="margin-top:6px">安装路径：<span class="mono">' + esc(target || '—') +
      '</span></div><div class="small muted" style="margin-top:4px">覆盖会替换现有模型目录；解压并校验通过后才替换，失败会保留原目录。</div>',
      '<button class="btn" data-modal-close id="mdImpForceNo">取消</button>' +
      '<button class="btn primary" data-modal-close id="mdImpForceYes">覆盖重装</button>');
    // 先绑定按钮再挂钩子：点「覆盖重装」会触发 data-modal-close → closeModal → hook，
    // finish(true) 必须在 closeModal 之前先把 decided 置位，否则 hook 会先 resolve(false)。
    const finish = v => { if (decided) return; decided = true; setModalCloseHook(null); resolve(v); };
    const yes = $('#mdImpForceYes');
    if (yes) yes.addEventListener('click', () => finish(true));
    setModalCloseHook(() => finish(false));
  });
}

async function startImport(path, key, force) {
  try {
    const out = await api('/admin/api/models/import', {
      method: 'POST', timeoutMs: 600000,
      body: { path, key: key || 'auto', force: !!force }
    });
    imp.status = out;
    imp.target = out.target || imp.target;
    imp.msg = '';
    imp.msgClass = 'err-text';
    imp.source = '';
    imp.check = null;
    imp.checkedSig = '';
    imp.checkErr = '';
    toast('已开始导入模型 ' + (out.label || out.key || ''), 'ok');
    if (state.page === 'models') syncImportUi(true);
    startImportPoll();
    return true;
  } catch (err) {
    imp.msg = '导入失败：' + (err.message || err);
    imp.msgClass = 'err-text';
    toast(imp.msg, 'error');
    if (state.page === 'models') syncImportUi(true);
    return false;
  }
}

/* 点「选择 zip 导入」直接弹原生文件框 → 只做预检并展示校验信息 → 点「上传」才开始导入（已安装先二次确认） */
async function pickImportZip() {
  if (imp.busy || (imp.status && imp.status.running)) return;
  if (!isWindowsClient()) { toast('当前系统不支持原生文件选择', 'warn'); return; }
  imp.busy = true;
  imp.source = '';
  imp.target = '';
  imp.msg = '';
  imp.msgClass = 'err-text';
  imp.check = null;
  imp.checkedSig = '';
  imp.checkErr = '';
  if (state.page === 'models') syncImportUi(true);
  try {
    const out = await api('/admin/api/pick-file', {
      method: 'POST', timeoutMs: 240000,
      body: { initial: '', title: '选择模型压缩包（.zip）', filter: '模型压缩包 (*.zip)|*.zip|所有文件 (*.*)|*.*' }
    });
    if (!out || !out.path) {
      if (out && out.ok === false && !out.cancelled) toast('文件选择不可用：' + (out.reason || '未知错误'), 'error');
      return;
    }
    imp.source = String(out.path);
    imp.busy = false;
    imp.msg = '';
    if (state.page === 'models') syncImportUi(true);
    await runImportCheck();
  } catch (err) {
    imp.msg = '文件选择失败：' + (err.message || err);
    imp.msgClass = 'err-text';
    toast(imp.msg, 'error');
  } finally {
    imp.busy = false;
    if (state.page === 'models') syncImportUi(true);
  }
}

async function runImportCheck() {
  const path = imp.source;
  if (!path) return null;
  imp.check = null;
  imp.checkedSig = '';
  imp.checkErr = '';
  imp.msg = '';
  imp.busy = true;
  if (state.page === 'models') syncImportUi(true);
  let chk = null;
  try {
    chk = await api('/admin/api/models/import/check', {
      method: 'POST', timeoutMs: 600000,
      body: { path, key: 'auto', force: false }
    });
  } catch (err) {
    imp.busy = false;
    imp.checkErr = '校验失败：' + (err.message || err);
    toast(imp.checkErr, 'error');
    if (state.page === 'models') syncImportUi(true);
    return null;
  }
  imp.busy = false;
  imp.check = chk || { ok: false, checks: [], problems: [], warnings: [] };
  const key = (chk && chk.key && chk.key !== 'auto') ? String(chk.key) : 'auto';
  imp.target = (chk && chk.target) ? String(chk.target)
    : (key !== 'auto' ? impTargetPath(key, chk && chk.dirname) : '');
  imp.checkedSig = impCheckSig();
  if (!chk || !chk.ok) {
    const probs = Array.isArray(chk && chk.problems) ? chk.problems : [];
    // 已安装（ALREADY_INSTALLED）属于正常状态：校验信息照常展示，点「上传」时再弹覆盖确认，不报错
    const already = !!(chk && (chk.code === 'ALREADY_INSTALLED' || chk.installed));
    if (probs.length && !already) toast('模型压缩包校验未通过：' + probs[0], 'error');
  }
  if (state.page === 'models') syncImportUi(true);
  return chk;
}

/* 点「上传」：用预检结果决定直接导入；已安装 → 弹二次确认覆盖；校验过期则先重新校验 */
async function uploadImportZip() {
  if (imp.busy || (imp.status && imp.status.running)) return;
  const path = imp.source;
  if (!path) return;
  imp.busy = true;
  if (state.page === 'models') syncImportUi(true);
  try {
    const sig = impCheckSig();
    if (!imp.check || imp.checkedSig !== sig || imp.checkErr) {
      const again = await runImportCheck();
      if (!again) return;
    }
    const chk = imp.check;
    if (!chk) return;
    const key = (chk.key && chk.key !== 'auto') ? String(chk.key) : ((imp.status && imp.status.key) || 'auto');
    if (chk.ok) {
      await startImport(path, key, false);
      return;
    }
    if (chk.code === 'ALREADY_INSTALLED' || chk.installed) {
      if (!imp.target) imp.target = impTargetPath(key, chk.dirname);
      imp.busy = false;
      if (state.page === 'models') syncImportUi(true);
      const ok = await confirmForceImport(String(chk.label || key || ''), imp.target);
      if (!ok) {
        imp.msg = '已取消覆盖';
        imp.msgClass = 'muted';
        toast('已取消导入', 'warn');
        if (state.page === 'models') syncImportUi(true);
        return;
      }
      await startImport(path, key, true);
      return;
    }
    const probs = Array.isArray(chk.problems) ? chk.problems : [];
    toast('模型压缩包校验未通过：' + (probs[0] || '请查看校验信息'), 'error');
  } finally {
    imp.busy = false;
    if (state.page === 'models') syncImportUi(true);
  }
}

export function paint(data) {
  if (!$('#mdRoot')) {
    $('#content').innerHTML = '<div id="mdRoot"><div id="mdHardware"></div>' +
      '<div class="card" id="mdImportBar"><div class="row-between">' +
      '<div><div class="card-title">安装模型权重（在线下载 / 选择 zip 导入）</div>' +
      '<div class="card-sub">权重体积大、不随安装器自动下载：可直接在线下载官方模型，也可把浏览器/网盘下好的 zip 导入到模型权重目录；同样支持在「系统设置 → 模型权重」操作</div></div>' +
      '<div class="btn-row"><button class="btn sm" id="mdDlBtn">在线下载</button><button class="btn sm" id="mdImportBtn">选择 zip 导入</button></div></div>' +
      '<div id="mdDownloadPanel" class="hidden" style="margin-top:12px"></div>' +
      '<div id="mdDlStatus" style="margin-top:12px"></div>' +
      '<div id="mdImportPanel" class="hidden" style="margin-top:12px"></div>' +
      '<div id="mdImportStatus" style="margin-top:12px"></div>' +
      '<div id="mdImportResult"></div></div>' +
      '<div class="grid c3" id="mdCards"></div><div id="mdConfig"></div></div>';
    bindEvents();
  }
  paintZone('#mdHardware', hardwarePanelHtml(data));
  renderCards(data);
  renderConfig(data, false);
  syncImportUi(false);
  paintDlUi(false);
}

function bindEvents() {
  const root = $('#mdRoot');
  if (!root || root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', async e => {
    if (e.target.closest('#mdDlBtn')) {
      dl.open = !dl.open;
      paintDlUi(true);
      if (dl.open && !(dl.status && dl.status.running)) {
        // 展开时拉一次最新清单（含各模型安装状态）
        api('/admin/api/models/download/status').then(st => { dl.status = st; if (st.models) dl.models = st.models; paintDlUi(true); }).catch(() => {});
      }
      return;
    }
    const dlKeyBtn = e.target.closest('[data-dl-key]');
    if (dlKeyBtn) {
      if (dlKeyBtn.disabled) return;
      const key = dlKeyBtn.getAttribute('data-dl-key');
      const m = dlModels().find(x => x.key === key) || {};
      if (m.installed && !confirm('模型 ' + (String(m.label || key).split('（')[0]) + ' 已安装。重新在线下载会覆盖现有目录（下载并校验通过后才替换），继续？')) return;
      dlKeyBtn.disabled = true;
      try {
        const out = await api('/admin/api/models/download', { method: 'POST', body: { key, force: !!m.installed } });
        dl.status = out;
        dl.open = true;
        toast('已开始在线下载 ' + String(m.label || key).split('（')[0], 'ok');
        paintDlUi(true);
        startDlPoll();
      } catch (err) {
        toast(err.message, 'error');
        dlKeyBtn.disabled = false;
      }
      return;
    }
    if (e.target.closest('#mdDlCancel2')) {
      const btn = e.target.closest('#mdDlCancel2');
      if (btn.disabled) return;
      btn.disabled = true;
      try {
        await api('/admin/api/models/download/cancel', { method: 'POST', body: {} });
        toast('正在取消下载，已下载的分片会保留', 'warn');
      } catch (err) { toast(err.message, 'error'); btn.disabled = false; }
      return;
    }
    if (e.target.closest('#mdImportBtn')) {
      await pickImportZip();
      return;
    }
    if (e.target.closest('#mdImportGo')) {
      const btn = e.target.closest('#mdImportGo');
      if (btn.disabled) return;
      await uploadImportZip();
      return;
    }
    if (e.target.closest('#mdImportCancel')) {
      const btn = e.target.closest('#mdImportCancel');
      if (btn.disabled) return;
      btn.disabled = true;
      try {
        await api('/admin/api/models/import/cancel', { method: 'POST', body: {} });
        toast('正在取消导入并清理临时文件…', 'warn');
      } catch (err) {
        toast(err.message, 'error');
        btn.disabled = false;
      }
      return;
    }
    const pill = e.target.closest('[data-preload], [data-localmodel]');
    if (pill) {
      e.preventDefault();
      const attr = pill.hasAttribute('data-preload') ? 'data-preload' : 'data-localmodel';
      const val = pill.getAttribute(attr);
      // all / none 与具体模型互斥：选中互斥项时清空其余，选中具体项时清掉 all / none
      if (attr === 'data-preload') {
        $$('#mdPreload .check-pill').forEach(p => {
          const k = p.getAttribute('data-preload');
          const on = (k === val) ? !pill.querySelector('input').checked : false;
          p.querySelector('input').checked = on;
          p.classList.toggle('on', on);
        });
      } else {
        const cb = pill.querySelector('input');
        cb.checked = !cb.checked;
        pill.classList.toggle('on', cb.checked);
        ['all', 'none'].forEach(k => {
          const p = $('#mdPreload .check-pill[data-preload="' + k + '"]');
          if (p) { p.querySelector('input').checked = false; p.classList.remove('on'); }
        });
      }
      return;
    }
    if (e.target.closest('#mdReloadSettings')) {
      state.sig.models = '';
      renderConfig(state.data.models || {}, true);
      toast('已还原为当前生效配置', 'ok');
      return;
    }
    if (e.target.closest('#mdSave')) {
      const preload = $$('#mdPreload .check-pill input:checked').map(i => i.closest('.check-pill').getAttribute('data-preload'));
      const localModels = $$('#mdLocalModels .check-pill input:checked').map(i => i.closest('.check-pill').getAttribute('data-localmodel'));
      const payload = {
        preload_models: preload,
        default_model: $('#mdDefault').value,
        lazy_load: $('#mdLazy').checked,
        max_resident: Math.max(1, Math.min(5, num($('#mdMaxResident').value) || 3)),
        idle_unload_s: Math.max(0, num($('#mdIdle').value)),
        memory_guard: $('#mdGuard').checked,
        local_models: localModels,
        allow_model_switch: !!($('#mdAllowSwitch') && $('#mdAllowSwitch').checked)
      };
      try {
        await api('/admin/api/settings', { method: 'PUT', body: payload });
        toast('配置已保存', 'ok');
        state.sig.models = '';
        await loadPage();
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const act = btn.getAttribute('data-act'), key = btn.getAttribute('data-key');
    if (state.modelBusy[key]) return;
    state.modelBusy[key] = act;
    renderCards(state.data.models || { models: [] });
    try {
      const url = '/admin/api/models/' + encodeURIComponent(key);
      let msg = '';
      if (act === 'load') {
        const out = await api(url + '/load', { method: 'POST', body: {} });
        const evicted = (out && out.evicted) || [];
        msg = '已开始加载 ' + key + (evicted.length ? '；已自动卸载 ' + evicted.join('、') : '');
      } else if (act === 'unload') {
        await api(url + '/unload', { method: 'POST' }); msg = '已卸载 ' + key;
      } else if (act === 'default') {
        await api(url + '/default', { method: 'POST' }); msg = '默认模型已设为 ' + key;
      } else if (act === 'reset') {
        await api(url + '/reset', { method: 'POST' }); msg = '已重置 ' + key;
      }
      toast(msg, 'ok');
      await loadPage();
    } catch (err) { toast(err.message, 'error'); }
    finally {
      delete state.modelBusy[key];
      if (state.page === 'models' && state.data.models) renderCards(state.data.models);
    }
  });
}
