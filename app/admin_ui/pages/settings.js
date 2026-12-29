/* 系统设置：运行环境 / 模型权重 / 应用设置 / 账号与反馈
 *
 * 加载策略：进入页面先画出标签页与骨架屏（或上次缓存），7 个接口并发拉取、
 * 谁先返回就先更新自己的区块，不再等最慢的一个接口一起渲染。
 */
import { $, esc, num, fmtBytes, toast, icon, openModal, closeModal, setModalCloseHook, hashStr, isWindowsClient } from '../core/util.js';
import { api, setToken } from '../core/api.js';
import { state, renderIfChanged } from '../core/state.js';

const ST_TABS = [
  ['env', '运行环境'],
  ['weights', '模型权重'],
  ['app', '应用设置'],
  ['account', '账号与反馈'],
];

const GROUPS = [
  ['basic', '基础与目录', '端口、模型目录等，修改后需重启'],
  ['security', '接入与安全', '限流、文档与上报开关，保存即生效'],
  ['models', '模型与资源', '子进程与缓存参数，默认即可'],
];

/* ---------- 模型权重：在线下载 / 选择 zip 导入 ---------- */
const MD_PHASE = {
  preparing: '准备中', probing: '探测下载源', downloading: '下载中', verifying: '校验 MD5',
  extracting: '解压中', done: '完成', error: '失败', cancelled: '已取消'
};
const mdDlUi = {
  timer: null, impTimer: null, models: [], modelsDir: '',
  impPath: '', impKey: '', impTarget: '', impBusy: false,
  impCheck: null, impChecking: false, impCheckedSig: '', impCheckErr: '',
  impMsg: '', impMsgClass: 'err-text',
  last: null, impLast: null
};

function mdModels() {
  const raw = mdDlUi.models || (mdDlUi.impLast && mdDlUi.impLast.models) || [];
  return Array.isArray(raw) ? raw : Object.values(raw || {});
}
function mdDlSnapshot() {
  return mdDlUi.last || ((state.data.settings || {}).modelDownload) || {};
}
function mdImpSnapshot() {
  return mdDlUi.impLast || ((state.data.settings || {}).modelImport) || {};
}

function mdRowsHtml() {
  const dl = mdDlSnapshot(), im = mdImpSnapshot();
  const dlBusy = !!dl.running, imBusy = !!im.running || !!mdDlUi.impBusy;
  const models = mdModels();
  if (!models.length) {
    return '<div class="st-skel"></div><div class="st-skel"></div><div class="st-skel"></div>';
  }
  return models.map(m => {
    const st = m.installed
      ? '<span class="pill green">已安装</span>'
      : '<span class="pill" style="background:var(--orange-bg);color:var(--orange)">未安装</span>';
    const size = m.zip_bytes ? '压缩包约 ' + fmtBytes(m.zip_bytes) : '';
    const installing = dl.running && dl.key === m.key;
    const importing = im.running && (im.key === m.key);
    const busyAll = dlBusy || imBusy;
    return '<div class="st-item">' +
      '<div class="st-item-main">' +
        '<div class="st-item-title">' + esc(m.label) + ' ' + st +
          (m.kind === 'forward' ? ' <span class="pill purple">独立正向</span>' : '') + '</div>' +
        '<div class="st-item-sub"><span class="mono">' + esc(m.key) + '</span> · ' + esc(m.dirname || '') +
          (size ? ' · ' + esc(size) : '') + '</div>' +
      '</div>' +
      '<div class="st-item-actions">' +
        '<button class="btn sm' + (m.installed ? '' : ' primary') + '" data-md-dl="' + esc(m.key) + '"' +
          ((busyAll || installing || importing) ? ' disabled' : '') + '>' +
          (installing ? '下载中…' : (m.installed ? '重新下载' : '在线下载')) + '</button>' +
        '<button class="btn sm" data-md-imp="' + esc(m.key) + '"' + (busyAll ? ' disabled' : '') + '>' +
          (importing ? '导入中…' : '选择 zip 安装') + '</button>' +
      '</div></div>';
  }).join('');
}

/* 导入任务状态 banner（精简：只在运行/完成/失败/取消时显示一行关键信息） */
function mdImportStatusHtml() {
  const im = mdImpSnapshot();
  if (im.running) {
    const pct = Math.max(1, Math.min(100, num(im.percent)));
    const logs = (im.logs || []).slice(-5);
    return '<div class="banner info" style="display:block;margin:12px 0 0">' +
      '<div class="row-between"><span>正在导入：<b>' + esc(im.label || im.key || '模型') + '</b></span><span class="pill blue">' + pct.toFixed(1) + '%</span></div>' +
      '<div style="margin:8px 0"><progress value="' + pct + '" max="100"></progress></div>' +
      '<div class="small">' + esc(im.detail || '处理中…') + '</div>' +
      (logs.length ? '<pre class="docspre" style="margin-top:8px;max-height:90px">' + esc(logs.join('\n')) + '</pre>' : '') +
      '<div class="btn-row" style="margin-top:8px"><button class="btn sm danger" id="mdImpCancel">取消导入</button></div></div>';
  }
  if (im.result === 'ok') {
    return '<div class="banner info" style="display:block;background:var(--green-bg);color:#0f6b48;margin:12px 0 0">' +
      '导入完成：<span class="mono">' + esc(im.target || im.dirname || '') + '</span></div>';
  }
  if (im.result === 'failed') {
    return '<div class="banner err" style="display:block;margin:12px 0 0">导入失败：' + esc(im.error || im.detail || '未知错误') + '</div>';
  }
  if (im.result === 'cancelled') {
    return '<div class="banner warn" style="display:block;margin:12px 0 0">已取消导入</div>';
  }
  return '';
}

function mdStatusHtml() {
  const dl = mdDlSnapshot();
  let html = '';
  if (dl.running) {
    const pct = Math.max(1, Math.min(100, num(dl.percent)));
    const logs = (dl.logs || []).slice(-6);
    html += '<div class="banner info" style="display:block;margin:12px 0 0">' +
      '<div class="row-between"><span>正在下载 <b>' + esc(dl.label || dl.key || '模型') + '</b> · ' +
      esc(MD_PHASE[dl.phase] || dl.phase || '处理中') + '</span><span class="pill blue">' + pct.toFixed(1) + '%</span></div>' +
      '<div style="margin:8px 0"><progress value="' + pct + '" max="100"></progress></div>' +
      '<div class="small">' + esc(dl.detail || '') + '</div>' +
      (logs.length ? '<pre class="docspre" style="margin-top:8px;max-height:110px">' + esc(logs.join('\n')) + '</pre>' : '') +
      '<div class="btn-row" style="margin-top:8px"><button class="btn sm danger" id="mdDlCancel">取消下载</button>' +
      '<span class="small muted">取消后已下载分片保留，下次自动续传。</span></div></div>';
  } else if (dl.result === 'ok' || dl.result === 'skipped') {
    html += '<div class="banner info" style="display:block;background:var(--green-bg);color:#0f6b48;margin:12px 0 0">' +
      (dl.result === 'skipped' ? '模型 ' + esc(dl.key || '') + ' 已安装，无需重复下载。'
        : '模型 ' + esc(dl.label || dl.key || '') + ' 下载并安装完成：' + esc(dl.detail || '') + '。可到「模型管理」加载。') + '</div>';
  } else if (dl.result === 'failed') {
    html += '<div class="banner err" style="display:block;margin:12px 0 0"><div style="white-space:pre-wrap;word-break:break-word">下载失败：' +
      esc(dl.error || dl.detail || '未知错误') + '</div></div>';
  } else if (dl.result === 'cancelled') {
    html += '<div class="banner warn" style="display:block;margin:12px 0 0">已取消下载，分片已保留，可随时重试续传。</div>';
  }
  html += mdImportStatusHtml();
  return html;
}

/* 导入面板：选完 zip 后显示文件路径 + 校验信息（逐项通过/未通过）+「上传」按钮；
   面板下方显示模型安装路径；不显示输入框/下拉/开关等多余控件 */
function mdImpFormHtml() {
  const im = mdImpSnapshot();
  const running = !!im.running;
  const key = mdDlUi.impKey || '';
  const target = mdDlUi.impTarget || (im && im.target) || ''
    || (key && key !== 'auto' && mdDlUi.modelsDir
      ? mdZipTargetPath(key)
      : '');
  const path = mdDlUi.impPath || '';
  const checking = !!mdDlUi.impBusy && !!path && !running;
  const hasFile = !!path && !running;
  const msg = mdDlUi.impMsg || mdDlUi.impCheckErr || '';
  if (!target && !msg && !running && !hasFile) return '';
  let html = '<div class="st-panel">';
  if (hasFile) {
    html += '<div class="st-panel-title">' + (checking ? '正在校验模型压缩包' : '模型压缩包校验') + '</div>';
    html += '<div class="st-kv" style="margin-top:8px"><span class="k">压缩包</span><span class="v mono">' + esc(path) + '</span></div>';
    html += mdImportCheckHtml(mdDlUi.impCheck, checking);
    html += '<div class="btn-row" style="margin-top:10px">' +
      '<button class="btn primary sm" id="mdZipGo"' + (mdDlUi.impBusy ? ' disabled' : '') + '>' +
      (mdDlUi.impBusy ? '校验中…' : '上传') + '</button></div>';
  } else if (running) {
    html += '<div class="st-panel-title">正在导入模型</div>';
  }
  if (msg) html += '<div class="small ' + esc(mdDlUi.impMsgClass || 'err-text') + '" style="margin-top:8px">' + esc(msg) + '</div>';
  if (target) html += '<div class="st-kv" style="margin-top:8px"><span class="k">安装路径</span><span class="v mono">' + esc(target) + '</span></div>';
  html += '</div>';
  return html;
}

function paintMdDlUi(force) {
  const rows = $('#mdRows');
  if (rows) {
    const html = mdRowsHtml();
    const sig = hashStr(html);
    if (force || rows.dataset.sig !== sig) { rows.innerHTML = html; rows.dataset.sig = sig; }
  }
  const st = $('#mdDlStatus');
  if (st) {
    const html = mdStatusHtml();
    const sig = hashStr(html);
    if (force || st.dataset.sig !== sig) { st.innerHTML = html; st.dataset.sig = sig; }
  }
  const form = $('#mdZipFormWrap');
  if (form) {
    const html = mdImpFormHtml();
    const sig = hashStr(html);
    if (force || form.dataset.sig !== sig) { form.innerHTML = html; form.dataset.sig = sig; }
  }
}

function stopMdDlPoll() {
  if (mdDlUi.timer) { clearTimeout(mdDlUi.timer); mdDlUi.timer = null; }
}
function stopMdImpPoll() {
  if (mdDlUi.impTimer) { clearTimeout(mdDlUi.impTimer); mdDlUi.impTimer = null; }
}

function startMdDlPoll() {
  stopMdDlPoll();
  let fails = 0;
  const tick = async () => {
    mdDlUi.timer = null;
    let st = null;
    try {
      st = await api('/admin/api/models/download/status');
      fails = 0;
    } catch (err) {
      fails += 1;
      if (fails > 30) return;
      mdDlUi.timer = setTimeout(tick, 1500);
      return;
    }
    if (!st) return;
    mdDlUi.last = st;
    if (st.models) mdDlUi.models = st.models;
    if (st.models_dir) mdDlUi.modelsDir = st.models_dir;
    if (state.page === 'settings') paintMdDlUi(false);
    if (st.running) { mdDlUi.timer = setTimeout(tick, 1000); return; }
    if (st.result === 'ok') {
      toast('模型 ' + (st.label || st.key || '') + ' 下载安装完成', 'ok');
      state.sig.settings = '';
      await load();
    } else if (st.result === 'failed') {
      toast('模型下载失败：' + (st.error || '未知错误'), 'error');
      state.sig.settings = '';
      await load();
    } else if (st.result === 'cancelled') {
      toast('已取消模型下载，分片已保留', 'warn');
      state.sig.settings = '';
      await load();
    } else if (st.result === 'skipped') {
      toast('模型已安装，无需重复下载', 'ok');
      state.sig.settings = '';
      await load();
    }
  };
  mdDlUi.timer = setTimeout(tick, 600);
}

function startMdImpPoll() {
  stopMdImpPoll();
  let fails = 0;
  const tick = async () => {
    mdDlUi.impTimer = null;
    let st = null;
    try {
      st = await api('/admin/api/models/import/status');
      fails = 0;
    } catch (err) {
      fails += 1;
      if (fails > 30) return;
      mdDlUi.impTimer = setTimeout(tick, 1500);
      return;
    }
    if (!st) return;
    mdDlUi.impLast = st;
    if (st.models) mdDlUi.models = st.models;
    if (st.models_dir) mdDlUi.modelsDir = st.models_dir;
    if (state.page === 'settings') paintMdDlUi(false);
    if (st.running) { mdDlUi.impTimer = setTimeout(tick, 1000); return; }
    mdDlUi.impBusy = false;
    if (st.result === 'ok') {
      mdDlUi.impMsg = '';
      mdDlUi.impPath = '';
      mdDlUi.impCheck = null;
      mdDlUi.impCheckedSig = '';
      mdDlUi.impCheckErr = '';
      toast('模型 ' + (st.label || st.key || '') + ' 导入完成', 'ok');
      state.sig.settings = '';
      await load();
    } else if (st.result === 'failed') {
      mdDlUi.impMsg = '导入失败：' + (st.error || '未知错误');
      mdDlUi.impMsgClass = 'err-text';
      toast('导入失败：' + (st.error || '未知错误'), 'error');
      state.sig.settings = '';
      await load();
    } else if (st.result === 'cancelled') {
      mdDlUi.impMsg = '已取消导入';
      mdDlUi.impMsgClass = 'muted';
      toast('已取消导入', 'warn');
      state.sig.settings = '';
      await load();
    }
  };
  mdDlUi.impTimer = setTimeout(tick, 600);
}

/* ---------- 渐进加载 ---------- */
let loadBatch = 0;

function ensureShell() {
  if ($('#stRoot')) return;
  const box = $('#content');
  if (!box) return;
  box.innerHTML = '<div id="stRoot"><div id="stTabs"></div><div id="stBody"></div></div>';
  // 每次 shell 重建都必须重新绑定：切到其它页面时 #content 被整块换掉，
  // #stRoot 已不在文档中；若再用模块级 rootBound 判重会跳过绑定，
  // 回来后所有按钮（选择文件 / 保存 / 标签切换…）都无响应。
  const root = $('#stRoot');
  root.addEventListener('change', e => {
    const el = e.target;
    if (el.matches('[data-boot][data-type="bool"]')) {
      const span = el.parentElement.querySelector('.switch-text');
      if (span) span.textContent = el.checked ? '开启' : '关闭';
    }
  });
  root.addEventListener('input', e => {
    if (e.target.id === 'gpuPkgPath') {
      gpuPkgUi.path = e.target.value;
      if (gpuPkgUi.check && gpuPkgUi.checkedPath && gpuPkgUi.checkedPath !== gpuPkgUi.path.trim()) {
        // 路径改动了：隐藏旧校验结果并恢复「开始离线导入」按钮（以输入框为准，不整块重绘）
        const box = $('#gpuPkgPanelCheck');
        const go = $('#gpuPkgGo');
        if (box) box.innerHTML = '';
        if (go) go.disabled = false;
      }
    }
  });
  root.addEventListener('click', onRootClick);
}

let winDetected = false;
function setWindowsFlag(data, environment) {
  if (winDetected) return;
  const fromApi = (data && data.platform && data.platform.os) || (environment && environment.platform && environment.platform.os) || '';
  const isWin = /win/i.test(navigator.platform || '') || /windows/i.test(navigator.userAgent || '') ||
    String(fromApi).toLowerCase().includes('win');
  if (isWin || fromApi) {
    winDetected = true;
    window.RS_WINDOWS = !!isWin;
  } else if (!winDetected) {
    // 其它平台也尽快落定标志，避免 window.RS_WINDOWS 一直是 undefined
    winDetected = true;
    window.RS_WINDOWS = false;
  }
}

function releaseSkeleton() {
  ['#mdRows', '#mdDlStatus', '#mdZipFormWrap', '#gpuPkgPanelWrap', '#gpuPkgStatus', '#envInstalling', '#torchCheckBox'].forEach(sel => {
    const el = $(sel);
    if (el) el.dataset.sig = '';
  });
}

function commit(cur) {
  if (state.page !== 'settings') return;
  state.data.settings = cur;
  renderIfChanged('settings', cur);
}

export async function load() {
  ensureShell();
  const batch = ++loadBatch;
  const cur = { ...(state.data.settings || {}) };
  cur._loading = true;
  if (state.page === 'settings') {
    // 立即画出标签页与骨架（或上次缓存），不等任何接口
    paint(cur);
    state.data.settings = cur;
  }
  const live = () => batch === loadBatch && state.page === 'settings';
  const done = (patch) => { Object.assign(cur, patch); if (live()) commit(cur); };

  const pBoot = api('/admin/api/settings/boot')
    .then(data => {
      setWindowsFlag(data, null);
      if (live()) cur._bootError = '';
      done({
        ...data,
        _loading: false,
      });
    })
    .catch(err => { if (live() && !cur.values) commit({ ...cur, _loading: false, _bootError: err.message || '加载失败' }); });
  const pFeedback = api('/admin/api/feedback')
    .then(fb => done({ feedback: fb }))
    .catch(() => {});

  const pEnv = api('/admin/api/environment', { timeoutMs: 15000 })
    .then(env => {
      setWindowsFlag(null, env);
      const curTv = String(((env || {}).torch || {}).variant || '');
      if (torchUi.check && torchUi.checkVariant && torchUi.checkVariant === curTv) {
        // 当前版本已经变成目标版本（切换完成/别处切换）：清掉旧检查结果
        torchUi.check = null;
        torchUi.checkVariant = '';
      }
      done({ environment: { ...(cur.environment || {}), ...env }, _envError: '' });
    })
    .catch(err => {
      if (live()) commit({ ...cur, _envError: err.message || '加载失败' });
    });

  const pEnvInstall = api('/admin/api/environment/install')
    .then(out => {
      if (out && out.running) {
        cur._envInstallRunning = true;
        pollEnvInstall();
      }
      done({ environment: { ...(cur.environment || {}), install: out || {} } });
    })
    .catch(() => {});

  const pGpuPkg = api('/admin/api/environment/gpu-package')
    .then(gp => {
      gpuPkgUi.last = gp;
      if (gp && gp.running) { gpuPkgUi.open = true; pollGpuPkgInstall(); } else stopGpuPkgPoll();
      done({ environment: { ...(cur.environment || {}), gpuPackage: gp || {} } });
    })
    .catch(() => {});

  const pMdlImp = api('/admin/api/models/import/status')
    .then(st => {
      mdDlUi.impLast = st;
      if (st && st.models) mdDlUi.models = st.models;
      if (st && st.models_dir) mdDlUi.modelsDir = st.models_dir;
      if (st && st.running) { mdDlUi.impBusy = false; startMdImpPoll(); }
      done({ modelImport: st });
    })
    .catch(() => {});

  const pMdlDl = api('/admin/api/models/download/status')
    .then(st => {
      mdDlUi.last = st;
      if (st && st.models) mdDlUi.models = st.models;
      if (st && st.models_dir) mdDlUi.modelsDir = st.models_dir;
      if (st && st.running) startMdDlPoll();
      done({ modelDownload: st });
    })
    .catch(() => {});

  await Promise.allSettled([pBoot, pFeedback, pEnv, pEnvInstall, pGpuPkg, pMdlImp, pMdlDl]);
  if (live()) {
    cur._loading = false;
    delete cur._envError;
    commit(cur);
  }
}

function openChangePwdModal() {
  openModal('修改管理后台密码',
    '<div class="field"><label for="cpOld">当前密码</label><input type="password" id="cpOld" autocomplete="current-password"></div>' +
    '<div class="field"><label for="cpNew">新密码（至少 6 位）</label><input type="password" id="cpNew" autocomplete="new-password"></div>' +
    '<div class="field"><label for="cpNew2">确认新密码</label><input type="password" id="cpNew2" autocomplete="new-password"></div>',
    '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="cpSave">保存并重新登录</button>');
  $('#cpSave').addEventListener('click', async () => {
    const oldPwd = $('#cpOld').value || '', newPwd = $('#cpNew').value || '';
    if (newPwd.length < 6) { toast('新密码至少 6 位', 'error'); return; }
    if (newPwd !== ($('#cpNew2').value || '')) { toast('两次输入的新密码不一致', 'error'); return; }
    try {
      const out = await api('/admin/api/auth/password', { method: 'POST', body: { old_password: oldPwd, new_password: newPwd } });
      setToken(out.token);
      closeModal();
      toast('密码已更新，旧会话已失效', 'ok');
    } catch (err) { toast(err.message, 'error'); }
  });
}

/* ---------- PyTorch 版本切换（CPU 版 ↔ GPU 版，切换前先检查设备与环境） ---------- */
const torchUi = { checking: false, check: null, checkVariant: '' };

function torchCheckHtml(chk, checking, variant) {
  if (checking) {
    return '<div class="torch-check"><div class="st-progress">' +
      '<span class="muted">正在检查设备支持与环境是否完善（显卡 / 驱动 CUDA / 依赖 / 磁盘 / 下载源）…</span></div></div>';
  }
  if (!chk) return '';
  const checks = Array.isArray(chk.checks) ? chk.checks : [];
  const problems = Array.isArray(chk.problems) ? chk.problems : [];
  const warnings = Array.isArray(chk.warnings) ? chk.warnings : [];
  if (!checks.length && !problems.length && !warnings.length) return '';
  let html = '<div class="torch-check"><div class="st-progress">';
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
  html += '</div></div>';
  return html;
}

async function runTorchCheck(variant) {
  torchUi.checking = true;
  torchUi.check = null;
  torchUi.checkVariant = variant;
  const box = $('#torchCheckBox');
  if (box) box.innerHTML = torchCheckHtml(null, true, variant);
  try {
    const out = await api('/admin/api/environment/torch/check', {
      method: 'POST', timeoutMs: 60000, body: { variant, probe_net: true }
    });
    torchUi.check = out;
    torchUi.checking = false;
    return out;
  } catch (err) {
    torchUi.check = { ok: false, checks: [], problems: [err.message], warnings: [] };
    torchUi.checking = false;
    return torchUi.check;
  }
}

async function switchTorchVariant(variant, btn) {
  const targetName = variant === 'gpu' ? 'GPU 版' : 'CPU 版';
  const cur = ((state.data.settings || {}).environment || {}).torch || {};
  const curName = cur.variant === 'gpu' ? 'GPU 版' : cur.variant === 'cpu' ? 'CPU 版' : '未安装';
  if (btn) btn.disabled = true;
  let chk = null;
  try {
    chk = await runTorchCheck(variant);
    const box = $('#torchCheckBox');
    if (box) box.innerHTML = torchCheckHtml(chk, false, variant);
    if (state.page === 'settings') paint(state.data.settings || {});
    if (!chk || !chk.ok) {
      const probs = (chk && chk.problems) || ['当前环境不满足切换条件'];
      openModal('无法切换到 ' + targetName,
        '<div class="small muted" style="margin-bottom:6px">切换前检查未通过，以下问题需要先解决：</div>' +
        '<div class="err-text">' + probs.map(p => '<div>• ' + esc(p) + '</div>').join('') + '</div>' +
        '<div class="small muted" style="margin-top:8px">修复后可再次点击版本切换器重试。</div>',
        '<button class="btn" data-modal-close>知道了</button>');
      toast('无法切换到 ' + targetName + '：' + (probs[0] || '检查未通过'), 'error');
      return;
    }
    if (chk.same || chk.ok_switch === false) {
      toast(chk.warnings && chk.warnings[0] ? chk.warnings[0] : ('当前已经是 ' + targetName + '，无需切换'), 'ok');
      return;
    }
    const warns = (chk.warnings || []).filter(w => !/无需切换/.test(w));
    const msg = '将把 PyTorch 从「' + curName + '」切换为「' + targetName + '」（' + ((chk.target && chk.target.desc) || '') +
      '）：先卸载现有 torch / torchvision / PyG 扩展，再下载安装目标版本，期间模型无法加载。' +
      (warns.length ? '\n\n注意：\n• ' + warns.join('\n• ') : '') + '\n\n可能需要几分钟，继续？';
    if (!confirm(msg)) return;
    const hint = $('#torchSwitching');
    if (hint) hint.classList.remove('hidden');
    const out = await api('/admin/api/environment/torch', { method: 'POST', body: { variant } });
    if (out && out.already) {
      toast(out.message || ('当前已经是 ' + targetName + '，无需切换'), 'ok');
      if (hint) hint.classList.add('hidden');
      return;
    }
    toast('已开始切换到 ' + targetName + '，完成后会刷新状态', 'ok');
    pollTorchSwitch();
  } catch (err) {
    toast(err.message, 'error');
    const hint = $('#torchSwitching');
    if (hint) hint.classList.add('hidden');
  } finally {
    // 重绘后按钮状态由服务端环境状态决定；这里把本次点击的按钮恢复可点（若仍未激活）
    const b = document.querySelector('.torch-seg-btn[data-torch-variant="' + variant + '"]');
    if (b && !b.classList.contains('active')) b.disabled = false;
  }
}

function pollTorchSwitch() {
  const hint = $('#torchSwitching');
  let tries = 0;
  const timer = setInterval(async () => {
    tries += 1;
    try {
      const out = await api('/admin/api/environment/torch');
      if (!out.running) {
        clearInterval(timer);
        if (hint) hint.classList.add('hidden');
        if (out.result === 'ok') {
          toast('PyTorch 变体已切换完成', 'ok');
          state.sig.settings = '';
          await load();
        } else {
          toast('切换失败：' + (out.error || '未知错误'), 'error');
          state.sig.settings = '';
          await load();
        }
        return;
      }
    } catch (err) { /* 忽略轮询错误 */ }
    if (tries > 600) { clearInterval(timer); if (hint) hint.classList.add('hidden'); }
  }, 3000);
}

function paintGpuPkgUi(force) {
  const gp = gpuPkgUi.last || ((state.data.settings || {}).environment || {}).gpuPackage || {};
  const running = !!gp.running;
  const btn = $('#gpuPkgBtn');
  if (btn) btn.textContent = gpuPkgUi.open ? '收起' : '导入离线 GPU 包…';
  const wrap = $('#gpuPkgPanelWrap');
  if (wrap) {
    const html = gpuPkgUi.open ? gpuPkgPanelHtml(running) : '';
    const sig = hashStr(html);
    const active = document.activeElement;
    const typing = active && active.id === 'gpuPkgPath' && wrap.contains(active);
    if (wrap.dataset.sig !== sig && !typing) { wrap.innerHTML = html; wrap.dataset.sig = sig; }
  }
  const st = $('#gpuPkgStatus');
  if (st) {
    const html = gpuPkgStatusHtml(gp);
    const sig = hashStr(html);
    if (force || st.dataset.sig !== sig) { st.innerHTML = html; st.dataset.sig = sig; }
  }
}

let envInstallTimer = null;
function stopEnvInstallPoll() {
  if (envInstallTimer) { clearInterval(envInstallTimer); envInstallTimer = null; }
}

function pollEnvInstall() {
  if (envInstallTimer) return;
  let tries = 0;
  const render = (step, percent, detail, err) => {
    const box = $('#envInstalling');
    if (!box) return;
    box.style.display = '';
    const pct = percent != null ? ' · ' + Number(percent || 0).toFixed(1) + '%' : '';
    box.textContent = (err ? '执行失败：' + err : (step || '正在处理运行环境') + pct + (detail ? ' · ' + detail : ''));
  };
  envInstallTimer = setInterval(async () => {
    tries += 1;
    try {
      const out = await api('/admin/api/environment/install');
      const pr = out.progress || {};
      if (out.running) {
        render(pr.step || '正在处理运行环境', pr.percent || 0, pr.detail || '');
        return;
      }
      stopEnvInstallPoll();
      if (out.result === 'ok') {
        const box = $('#envInstalling');
        if (box) box.style.display = 'none';
        toast('运行环境已更新，正在刷新状态…', 'ok');
        state.sig.settings = '';
        await load();
      } else {
        const msg = out.error || pr.error || pr.detail || '未知错误';
        render('执行失败', 0, '', msg);
        toast('执行失败：' + msg, 'error');
        state.sig.settings = '';
        await load();
      }
    } catch (err) {
      if (tries > 600) {
        stopEnvInstallPoll();
        const box = $('#envInstalling');
        if (box) box.style.display = 'none';
      }
    }
  }, 2000);
}

/* ---------- 离线导入 GPU 安装包 ---------- */
const GPU_PKG_HINT = '需包含适配便携 Python 3.10（cp310 · win_amd64）的离线 wheel：torch 2.2.2+cu121、torchvision 0.17.2+cu121，' +
  '以及 PyG 扩展 torch_scatter / torch_sparse / torch_cluster（+pt22cu121）。支持 .zip 或 wheel 所在目录，全程不联网。';

const gpuPkgUi = { timer: null, open: false, path: '', hint: '', hintClass: 'muted', check: null, checking: false, checkedPath: '' };

function gpuPkgCheckHtml(chk) {
  if (!chk) return '';
  const checks = Array.isArray(chk.checks) ? chk.checks : [];
  const problems = Array.isArray(chk.problems) ? chk.problems : [];
  const warnings = Array.isArray(chk.warnings) ? chk.warnings : [];
  if (!checks.length && !problems.length && !warnings.length) return '';
  let html = '<div class="st-progress" style="margin-top:8px">';
  html += checks.map(c =>
    '<div class="row" style="gap:6px;align-items:flex-start"><span class="pill ' + (c.ok ? 'green' : 'red') + '">' +
    (c.ok ? '通过' : '未通过') + '</span><span class="' + (c.ok ? '' : 'err-text') + '">' + esc(c.name || '') +
    (c.detail ? '：' + esc(c.detail) : '') + '</span></div>').join('');
  if (problems.length) {
    html += '<div class="err-text" style="margin-top:6px">' + problems.map(p => '<div>• ' + esc(p) + '</div>').join('') + '</div>';
  }
  if (warnings.length) {
    html += '<div class="muted" style="margin-top:6px">' + warnings.map(w => '<div>• ' + esc(w) + '</div>').join('') + '</div>';
  }
  html += '</div>';
  return html;
}

async function checkGpuPackagePath(path, deep) {
  const raw = String(path || '').trim();
  if (!raw) { gpuPkgUi.check = null; gpuPkgUi.checkedPath = ''; return null; }
  gpuPkgUi.checking = true;
  gpuPkgUi.hint = '正在校验 GPU 安装包…';
  gpuPkgUi.hintClass = 'muted';
  if (state.page === 'settings') paintGpuPkgUi(true);
  try {
    const out = await api('/admin/api/environment/gpu-package/check', {
      method: 'POST', timeoutMs: 240000, body: { path: raw, deep: deep !== false }
    });
    gpuPkgUi.check = out;
    gpuPkgUi.checkedPath = raw;
    gpuPkgUi.checking = false;
    gpuPkgUi.hint = out.ok ? '校验通过，可以开始离线导入' : '校验未通过，请根据下方提示修正后重试';
    gpuPkgUi.hintClass = out.ok ? 'ok-text' : 'err-text';
    return out;
  } catch (err) {
    gpuPkgUi.check = { ok: false, checks: [], problems: [err.message], warnings: [] };
    gpuPkgUi.checkedPath = raw;
    gpuPkgUi.checking = false;
    gpuPkgUi.hint = err.message;
    gpuPkgUi.hintClass = 'err-text';
    return gpuPkgUi.check;
  } finally {
    if (state.page === 'settings') paintGpuPkgUi(true);
  }
}

function stopGpuPkgPoll() {
  if (gpuPkgUi.timer) { clearInterval(gpuPkgUi.timer); gpuPkgUi.timer = null; }
}

function pollGpuPkgInstall() {
  if (gpuPkgUi.timer) return;
  let fails = 0;
  gpuPkgUi.timer = setInterval(async () => {
    try {
      const out = await api('/admin/api/environment/gpu-package');
      fails = 0;
      gpuPkgUi.last = out;
      if (state.page === 'settings') paintGpuPkgUi(false);
      if (out.running) return;
      stopGpuPkgPoll();
      if (out.result === 'ok') {
        toast('GPU 版导入完成，正在刷新环境信息…', 'ok');
        gpuPkgUi.hint = '导入完成，已刷新 PyTorch 信息';
        gpuPkgUi.hintClass = 'muted';
        state.sig.settings = '';
        await load();
      } else if (out.result === 'cancelled') {
        toast('已取消 GPU 包导入', 'warn');
        state.sig.settings = '';
        await load();
      } else if (out.result === 'failed') {
        const msg = out.error || (out.progress && out.progress.error) || '未知错误';
        gpuPkgUi.hint = '导入失败：' + msg;
        gpuPkgUi.hintClass = 'err-text';
        toast('GPU 包导入失败：' + msg, 'error');
        state.sig.settings = '';
        await load();
      }
    } catch (err) {
      fails += 1;
      if (fails > 30) stopGpuPkgPoll();
    }
  }, 2000);
}

function gpuPkgPanelHtml(running) {
  const chk = gpuPkgUi.check;
  const checking = !!gpuPkgUi.checking;
  const stale = !!(chk && gpuPkgUi.checkedPath && gpuPkgUi.path && chk && gpuPkgUi.checkedPath !== gpuPkgUi.path);
  const bad = !!(chk && chk.ok === false);
  const goDisabled = running || checking || bad;
  return '<div id="gpuPkgPanel" class="st-panel">' +
    '<div class="st-panel-title">导入离线 GPU 安装包</div>' +
    '<div class="st-panel-sub">' + esc(GPU_PKG_HINT) + '</div>' +
    '<div class="field"><label for="gpuPkgPath">安装包路径（.zip 或 wheel 目录）</label>' +
    '<div class="row"><div class="grow"><input type="text" id="gpuPkgPath" value="' + esc(gpuPkgUi.path) + '" placeholder="例如 D:/下载/gpu-package-cu121-cp310.zip" autocomplete="off" spellcheck="false"' + (running ? ' disabled' : '') + '></div>' +
    '<button class="btn sm" id="gpuPkgPick"' + (running ? ' disabled' : '') + '>选择文件…</button>' +
    '<button class="btn sm" id="gpuPkgCheck"' + (running || checking ? ' disabled' : '') + '>' + (checking ? '校验中…' : '校验') + '</button></div>' +
    (gpuPkgUi.hint ? '<div class="field-hint" id="gpuPkgHint"><span class="' + esc(gpuPkgUi.hintClass || 'muted') + '">' + esc(gpuPkgUi.hint) + '</span></div>' : '') +
    (stale ? '<div class="field-hint">路径已修改，点击「校验」重新检查。</div>' : '') +
    '<div id="gpuPkgPanelCheck">' + (chk && !stale ? gpuPkgCheckHtml(chk) : '') + '</div></div>' +
    '<div class="btn-row"><button class="btn sm primary" id="gpuPkgGo"' + (goDisabled ? ' disabled' : '') + '>开始离线导入</button>' +
    '<span class="small muted">导入会先卸载当前 PyTorch 再安装包内 GPU 版；期间先卸载正在运行的模型。</span></div></div>';
}

function gpuPkgStatusHtml(out) {
  if (!out) return '';
  const pr = out.progress || {};
  if (out.running) {
    const pct = Math.max(1, Math.min(100, num(pr.percent)));
    const logs = (pr.logs || []).slice(-5);
    return '<div class="banner info" style="display:block;margin:12px 0 0">' +
      '<div class="row-between"><span>正在导入 GPU 安装包：' + esc(pr.step || out.step || '处理中…') + '</span><span class="pill blue">' + pct.toFixed(1) + '%</span></div>' +
      '<div style="margin:8px 0"><progress value="' + pct + '" max="100"></progress></div>' +
      '<div class="small">' + esc(pr.detail || out.detail || '') + '</div>' +
      (logs.length ? '<pre class="docspre" style="margin-top:8px;max-height:110px">' + esc(logs.join('\n')) + '</pre>' : '') +
      '<div class="btn-row" style="margin-top:8px"><button class="btn sm danger" id="gpuPkgCancel">取消导入</button>' +
      '<span class="small muted">取消会中止当前步骤并清理临时目录。</span></div></div>';
  }
  if (out.result === 'ok') {
    return '<div class="banner info" style="display:block;background:var(--green-bg);color:#0f6b48;margin:12px 0 0">GPU 安装包导入完成：' +
      esc(pr.detail || out.detail || '') + '</div>';
  }
  if (out.result === 'cancelled') {
    return '<div class="banner warn" style="display:block;margin:12px 0 0">已取消 GPU 安装包导入。</div>';
  }
  if (out.result === 'failed') {
    return '<div class="banner err" style="display:block;margin:12px 0 0">GPU 安装包导入失败：' + esc(out.error || pr.error || pr.detail || '未知错误') + '</div>';
  }
  return '';
}

function fieldHtml(name, meta) {
  const id = 'boot_' + name;
  const val = meta.value;
  const tag = meta.restart ? '<span class="st-tag warn">重启生效</span>' : '<span class="st-tag">即时生效</span>';
  let input = '';
  if (meta.type === 'bool') {
    input = '<label class="switch"><input type="checkbox" id="' + id + '" data-boot="' + name + '" data-type="bool"' + (val ? ' checked' : '') + '><span class="track"></span><span class="switch-text">' + (val ? '开启' : '关闭') + '</span></label>';
  } else if (meta.type === 'secret') {
    input = '<div class="row"><div class="grow"><input type="text" id="' + id + '" data-boot="' + name + '" data-type="secret" autocomplete="off" placeholder="' +
      esc(meta.set ? meta.value : '未设置（留空表示不修改）') + '"></div>' +
      '<button class="btn sm" data-gen-secret="' + name + '">生成</button>' +
      '<button class="btn sm ghost" data-clear-secret="' + name + '">清空</button></div>';
  } else if (meta.type === 'int') {
    input = '<input type="number" id="' + id + '" data-boot="' + name + '" data-type="int" value="' + esc(val) + '">';
  } else if (meta.type === 'dir') {
    input = '<div class="row"><div class="grow"><input type="text" id="' + id + '" data-boot="' + name + '" data-type="dir" value="' + esc(val || '') + '" placeholder="留空使用默认目录，或点击右侧选择"></div>' +
      '<button class="btn sm" data-pick-dir="' + name + '">选择目录…</button></div>';
  } else {
    input = '<input type="text" id="' + id + '" data-boot="' + name + '" data-type="' + esc(meta.type) + '" value="' + esc(Array.isArray(val) ? val.join(', ') : (val || '')) + '">';
  }
  return '<div class="field" data-field="' + name + '">' +
    '<div class="st-field-head"><label for="' + id + '">' + esc(meta.label) + '</label>' + tag + '</div>' +
    input + '<div class="st-field-desc">' + esc(meta.desc) + '</div></div>';
}

function collectPayload(data) {
  const values = data.values || {};
  const payload = {};
  for (const [name, meta] of Object.entries(values)) {
    const el = $('#boot_' + name);
    if (!el) continue;
    if (meta.type === 'bool') {
      const next = !!el.checked;
      if (next !== !!meta.value) payload[name] = next;
    } else if (meta.type === 'secret') {
      const gen = el.getAttribute('data-generated') === '1';
      const cleared = el.getAttribute('data-cleared') === '1';
      const typed = el.value.trim();
      if (gen) payload[name] = '__generate__';
      else if (cleared) payload[name] = '';
      else if (typed) payload[name] = typed;
    } else {
      const next = el.value.trim();
      const cur = Array.isArray(meta.value) ? meta.value.join(', ') : String(meta.value == null ? '' : meta.value);
      if (next !== cur) payload[name] = next;
    }
  }
  return payload;
}

function showIssuedTokens(issued) {
  const rows = Object.entries(issued).map(([name, value]) =>
    '<div class="field"><label>' + esc((state.data.settings?.values?.[name] || {}).label || name) + '</label>' +
    '<div class="key-reveal"><div class="grow"><code>' + esc(value) + '</code></div>' +
    '<button class="btn primary sm" data-global="copy-revealed">' + icon('copy') + '复制</button></div>' +
    '<div class="small muted"><code>' + esc(name) + '</code> · 仅展示这一次，请立即保存到主后端对应配置</div></div>').join('');
  state._revealedKey = Object.values(issued)[0] || '';
  openModal('新令牌已生成（仅显示一次）', rows, '<button class="btn primary" data-modal-close>已保存</button>');
}

/* 模型 zip 导入：点「选择 zip 安装」直接弹原生文件选择框 → 先展示校验信息（与旧版一致）→
   点「上传」才开始导入（已安装时先弹二次确认覆盖窗）；面板下方显示模型安装路径 */
function mdZipTargetPath(key, dirname) {
  const m = mdModels().find(x => x.key === key) || {};
  const dn = dirname || m.dirname || key || '';
  if (!dn || dn === 'auto') return '';
  const base = String(mdDlUi.modelsDir || '').replace(/[\\/]+$/, '');
  return base ? base + '/' + dn : dn;
}

/* 校验结果对应的输入签名：路径/型号/是否已安装（由预检结果决定）变化即视为过期 */
function mdImpCheckSig() {
  const chk = mdDlUi.impCheck;
  return [mdDlUi.impPath || '', mdDlUi.impKey || 'auto', String(mdDlUi.impTarget || ''),
    (chk && chk.ok) ? '1' : '0', (chk && chk.installed) ? '1' : '0'].join('|');
}

/* 校验信息（逐项 通过/未通过 + 问题 + 提示），沿用旧版渲染样式 */
function mdImportCheckHtml(chk, checking) {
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

function mdConfirmForceImport(path, key, label, target) {
  return new Promise(resolve => {
    let decided = false;
    openModal('覆盖已安装模型',
      '<p>模型 <b>' + esc(label || key || '') + '</b> 已安装，是否覆盖重装？</p>' +
      '<div class="small muted" style="margin-top:6px">安装路径：<span class="mono">' + esc(target || '—') +
      '</span></div><div class="small muted" style="margin-top:4px">覆盖会替换现有模型目录；解压并校验通过后才替换，失败会保留原目录。</div>',
      '<button class="btn" data-modal-close id="mdImpForceNo">取消</button>' +
      '<button class="btn primary" data-modal-close id="mdImpForceYes">覆盖重装</button>');
    // 先绑定按钮再挂钩子：点「覆盖重装」会触发 data-modal-close → closeModal → hook，
    // finish(true) 必须在 closeModal 之前先把 decided 置位（见 app.js 冒泡顺序），否则 hook 会先 resolve(false)。
    const finish = v => { if (decided) return; decided = true; setModalCloseHook(null); resolve(v); };
    const yes = $('#mdImpForceYes');
    if (yes) yes.addEventListener('click', () => finish(true));
    setModalCloseHook(() => finish(false));
  });
}

async function mdPickZipFor(key) {
  if (mdDlUi.impBusy) return;
  if (!isWindowsClient()) { toast('当前系统不支持原生文件选择', 'warn'); return; }
  key = String(key || '').trim();
  if (!/^[A-Za-z0-9_-]{1,40}$/.test(key)) key = '';
  if (mdModels().some(m => m.key === key) && mdDlUi.modelsDir) mdDlUi.impTarget = mdZipTargetPath(key);
  mdDlUi.impBusy = true;
  mdDlUi.impPath = '';
  mdDlUi.impMsg = '';
  mdDlUi.impMsgClass = 'err-text';
  mdDlUi.impCheck = null;
  mdDlUi.impCheckedSig = '';
  mdDlUi.impCheckErr = '';
  if (state.page === 'settings') paintMdDlUi(true);
  try {
    const out = await api('/admin/api/pick-file', {
      method: 'POST', timeoutMs: 240000,
      body: { initial: '', title: '选择模型压缩包（.zip）', filter: '模型压缩包 (*.zip)|*.zip|所有文件 (*.*)|*.*' }
    });
    if (!out || !out.path) {
      if (out && out.ok === false && !out.cancelled) toast('文件选择不可用：' + (out.reason || '未知错误'), 'error');
      return;
    }
    const path = String(out.path);
    mdDlUi.impPath = path;
    mdDlUi.impKey = key || 'auto';
    mdDlUi.impBusy = false;
    mdDlUi.impMsg = '';
    if (state.page === 'settings') paintMdDlUi(true);
    // 只做预检并展示校验信息，不自动导入
    await mdRunCheck();
  } catch (err) {
    mdDlUi.impMsg = '文件选择失败：' + (err.message || err);
    mdDlUi.impMsgClass = 'err-text';
    toast(mdDlUi.impMsg, 'error');
  } finally {
    mdDlUi.impBusy = false;
    if (state.page === 'settings') paintMdDlUi(true);
  }
}

/* 选完文件后的只读预检（固定严格 MD5 + 内容结构 + 磁盘余量 + 是否已安装），只展示不导入 */
async function mdRunCheck() {
  const path = mdDlUi.impPath;
  if (!path) return null;
  mdDlUi.impCheck = null;
  mdDlUi.impCheckedSig = '';
  mdDlUi.impCheckErr = '';
  mdDlUi.impMsg = '';
  mdDlUi.impBusy = true;
  if (state.page === 'settings') paintMdDlUi(true);
  let chk = null;
  try {
    chk = await api('/admin/api/models/import/check', {
      method: 'POST', timeoutMs: 600000,
      body: { path, key: mdDlUi.impKey || 'auto', force: false }
    });
  } catch (err) {
    mdDlUi.impBusy = false;
    mdDlUi.impCheckErr = '校验失败：' + (err.message || err);
    toast(mdDlUi.impCheckErr, 'error');
    if (state.page === 'settings') paintMdDlUi(true);
    return null;
  }
  mdDlUi.impBusy = false;
  mdDlUi.impCheck = chk || { ok: false, checks: [], problems: [], warnings: [] };
  const detectedKey = chk && chk.key && chk.key !== 'auto' ? String(chk.key) : '';
  if (detectedKey) mdDlUi.impKey = detectedKey;
  mdDlUi.impTarget = (chk && chk.target) ? String(chk.target)
    : mdZipTargetPath(mdDlUi.impKey, chk && chk.dirname);
  mdDlUi.impCheckedSig = mdImpCheckSig();
  if (!chk || !chk.ok) {
    const probs = Array.isArray(chk && chk.problems) ? chk.problems : [];
    // 已安装（ALREADY_INSTALLED）属于正常状态：校验信息照常展示，点「上传」时再弹覆盖确认，不报错
    const already = !!(chk && (chk.code === 'ALREADY_INSTALLED' || chk.installed));
    if (probs.length && !already) toast('模型压缩包校验未通过：' + probs[0], 'error');
  }
  if (state.page === 'settings') paintMdDlUi(true);
  return chk;
}

/* 点「上传」：用最新预检结果决定直接导入（已安装需二次确认覆盖）；校验过期则先重新校验 */
async function mdUploadZip() {
  if (mdDlUi.impBusy) return;
  const path = mdDlUi.impPath;
  if (!path) return;
  mdDlUi.impBusy = true;
  if (state.page === 'settings') paintMdDlUi(true);
  try {
    const sig = mdImpCheckSig();
    if (!mdDlUi.impCheck || mdDlUi.impCheckedSig !== sig || mdDlUi.impCheckErr) {
      const again = await mdRunCheck();
      if (!again) return;
    }
    const chk = mdDlUi.impCheck;
    if (!chk) return;
    const key = (chk.key && chk.key !== 'auto') ? String(chk.key) : (mdDlUi.impKey || 'auto');
    if (chk.ok) {
      await mdStartImport(path, key, false);
      return;
    }
    if (chk.code === 'ALREADY_INSTALLED' || chk.installed) {
      const cKey = String(chk.key || key || '');
      if (!mdDlUi.impTarget) mdDlUi.impTarget = mdZipTargetPath(cKey, chk.dirname);
      mdDlUi.impBusy = false;
      if (state.page === 'settings') paintMdDlUi(true);
      const yes = await mdConfirmForceImport(path, cKey, String(chk.label || ''), mdDlUi.impTarget);
      if (!yes) {
        mdDlUi.impMsg = '已取消覆盖';
        mdDlUi.impMsgClass = 'muted';
        toast('已取消导入', 'warn');
        if (state.page === 'settings') paintMdDlUi(true);
        return;
      }
      await mdStartImport(path, cKey || 'auto', true);
      return;
    }
    const probs = Array.isArray(chk.problems) ? chk.problems : [];
    toast('模型压缩包校验未通过：' + (probs[0] || '请查看校验信息'), 'error');
  } finally {
    mdDlUi.impBusy = false;
    if (state.page === 'settings') paintMdDlUi(true);
  }
}

/* 启动后台导入（force=true 仅在覆盖确认窗确认后传入）；成功返回 true */
async function mdStartImport(path, key, force) {
  try {
    const out = await api('/admin/api/models/import', {
      method: 'POST', timeoutMs: 600000,
      body: { path, key: key || 'auto', force: !!force }
    });
    mdDlUi.impLast = out;
    mdDlUi.impTarget = out.target || mdDlUi.impTarget;
    mdDlUi.impMsg = '';
    mdDlUi.impMsgClass = 'err-text';
    mdDlUi.impPath = '';
    mdDlUi.impKey = '';
    mdDlUi.impCheck = null;
    mdDlUi.impCheckedSig = '';
    mdDlUi.impCheckErr = '';
    toast('已开始导入模型 ' + (out.label || out.key || ''), 'ok');
    if (state.page === 'settings') paintMdDlUi(true);
    startMdImpPoll();
    return true;
  } catch (err) {
    mdDlUi.impMsg = '导入失败：' + (err.message || err);
    mdDlUi.impMsgClass = 'err-text';
    toast(mdDlUi.impMsg, 'error');
    if (state.page === 'settings') paintMdDlUi(true);
    return false;
  }
}

async function onRootClick(e) {
  /* ---- 页内标签切换 ---- */
  const stTab = e.target.closest('[data-st-tab]');
  if (stTab) {
    const tab = stTab.getAttribute('data-st-tab');
    if (tab && ST_TABS.some(t => t[0] === tab) && tab !== state.settingsTab) {
      state.settingsTab = tab;
      paint(state.data.settings || {}, true);
    }
    return;
  }
  if (e.target.closest('#stReload')) {
    state.sig.settings = '';
    await load();
    return;
  }
  /* ---- 模型权重：在线下载 ---- */
  const dlBtn = e.target.closest('[data-md-dl]');
  if (dlBtn) {
    if (dlBtn.disabled) return;
    const key = dlBtn.getAttribute('data-md-dl');
    const m = mdModels().find(x => x.key === key) || {};
    if (m.installed && !confirm('模型 ' + (m.label || key) + ' 已安装。重新在线下载会覆盖现有目录（临时目录校验通过后才替换），继续？')) return;
    dlBtn.disabled = true;
    try {
      await api('/admin/api/models/download', { method: 'POST', body: { key, force: !!m.installed } });
      toast('已开始在线下载 ' + (m.label || key), 'ok');
      mdDlUi.last = { ...(mdDlUi.last || {}), running: true, key, label: m.label || key, phase: 'preparing',
        percent: 0, detail: '正在准备下载…', logs: [], result: '', error: '' };
      paintMdDlUi(true);
      startMdDlPoll();
    } catch (err) {
      toast(err.message, 'error');
      dlBtn.disabled = false;
    }
    return;
  }
  if (e.target.closest('#mdDlCancel')) {
    const btn = e.target.closest('#mdDlCancel');
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      await api('/admin/api/models/download/cancel', { method: 'POST', body: {} });
      toast('正在取消下载，已下载分片会保留', 'warn');
    } catch (err) { toast(err.message, 'error'); btn.disabled = false; }
    return;
  }
  /* ---- 模型权重：选择 zip 导入 ---- */
  const impBtn = e.target.closest('[data-md-imp]');
  if (impBtn) {
    if (impBtn.disabled) return;
    await mdPickZipFor(impBtn.getAttribute('data-md-imp'));
    return;
  }
  if (e.target.closest('#mdImpCancel')) {
    const btn = e.target.closest('#mdImpCancel');
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      await api('/admin/api/models/import/cancel', { method: 'POST', body: {} });
      toast('正在取消导入并清理临时文件…', 'warn');
    } catch (err) { toast(err.message, 'error'); btn.disabled = false; }
    return;
  }
  /* ---- 模型权重：点「上传」才开始导入 ---- */
  const zipGo = e.target.closest('#mdZipGo');
  if (zipGo) {
    if (zipGo.disabled) return;
    await mdUploadZip();
    return;
  }
  /* ---- GPU 安装包（离线） ---- */
  if (e.target.closest('#gpuPkgBtn')) {
    gpuPkgUi.open = !gpuPkgUi.open;
    paintGpuPkgUi(true);
    return;
  }
  const gpuPick = e.target.closest('#gpuPkgPick');
  if (gpuPick) {
    if (gpuPick.disabled) return;
    if (!isWindowsClient()) { toast('当前系统不支持原生选择，请直接输入路径', 'warn'); return; }
    const input = $('#gpuPkgPath');
    gpuPkgUi.path = (input ? input.value : (gpuPkgUi.path || '')).trim();
    gpuPick.disabled = true;
    try {
      const out = await api('/admin/api/pick-file', {
        method: 'POST', timeoutMs: 240000,
        body: { initial: gpuPkgUi.path, title: '选择 GPU 安装包（.zip）', filter: 'GPU 安装包 (*.zip)|*.zip|所有文件 (*.*)|*.*' }
      });
      if (out && out.path) {
        gpuPkgUi.path = out.path;
        gpuPkgUi.check = null;
        gpuPkgUi.checkedPath = '';
        gpuPkgUi.hint = '已选择：' + out.path + '，正在校验…';
        gpuPkgUi.hintClass = 'mono';
        toast('已选择：' + out.path, 'ok');
        paintGpuPkgUi(true);
        await checkGpuPackagePath(out.path, true);
      } else if (out && out.ok === false && !out.cancelled) {
        gpuPkgUi.hint = '原生选择不可用：' + (out.reason || '未知错误') + '，请直接输入路径';
        gpuPkgUi.hintClass = 'err-text';
      }
    } catch (err) {
      gpuPkgUi.hint = '选择失败：' + err.message;
      gpuPkgUi.hintClass = 'err-text';
      toast(err.message, 'error');
    } finally {
      gpuPick.disabled = false;
      paintGpuPkgUi(true);
    }
    return;
  }
  if (e.target.closest('#gpuPkgCheck')) {
    const btn = e.target.closest('#gpuPkgCheck');
    if (btn.disabled) return;
    const input = $('#gpuPkgPath');
    gpuPkgUi.path = (input ? input.value : (gpuPkgUi.path || '')).trim();
    if (!gpuPkgUi.path) { toast('请先选择或填写 GPU 安装包路径', 'error'); return; }
    btn.disabled = true;
    await checkGpuPackagePath(gpuPkgUi.path, true);
    return;
  }
  if (e.target.closest('#gpuPkgGo')) {
    const go = e.target.closest('#gpuPkgGo');
    if (go.disabled) return;
    const input = $('#gpuPkgPath');
    gpuPkgUi.path = (input ? input.value : (gpuPkgUi.path || '')).trim();
    if (!gpuPkgUi.path) { toast('请先选择或填写 GPU 安装包路径', 'error'); return; }
    // 切换前先校验：设备是否支持、安装包是否合法、环境是否就绪（失败明示原因并阻止）
    if (!gpuPkgUi.check || gpuPkgUi.checkedPath !== gpuPkgUi.path) {
      const chk = await checkGpuPackagePath(gpuPkgUi.path, true);
      if (!chk || !chk.ok) {
        const first = (chk && chk.problems && chk.problems[0]) || '校验未通过';
        toast('GPU 安装包校验未通过：' + first, 'error');
        return;
      }
    }
    if (!gpuPkgUi.check.ok) {
      const first = (gpuPkgUi.check.problems && gpuPkgUi.check.problems[0]) || '校验未通过';
      toast('GPU 安装包校验未通过：' + first, 'error');
      return;
    }
    if (!confirm('离线导入会先卸载当前 PyTorch 再安装包内 GPU 版（torch 2.2.2+cu121 等），期间模型无法加载。继续？')) return;
    go.disabled = true;
    try {
      await api('/admin/api/environment/gpu-package', { method: 'POST', body: { path: gpuPkgUi.path } });
      gpuPkgUi.hint = '已开始离线导入，进度会实时显示在下方…';
      gpuPkgUi.hintClass = 'muted';
      toast('已开始离线导入 GPU 安装包', 'ok');
      pollGpuPkgInstall();
      const gp0 = await api('/admin/api/environment/gpu-package').catch(() => null);
      if (gp0) gpuPkgUi.last = gp0;
      gpuPkgUi.open = true;
      paintGpuPkgUi(true);
      state.sig.settings = '';
      await load();
    } catch (err) {
      toast(err.message, 'error');
      gpuPkgUi.hint = err.message;
      gpuPkgUi.hintClass = 'err-text';
      go.disabled = false;
      paintGpuPkgUi(true);
    }
    return;
  }
  if (e.target.closest('#gpuPkgCancel')) {
    const btn = e.target.closest('#gpuPkgCancel');
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      const out = await api('/admin/api/environment/gpu-package/cancel', { method: 'POST', body: {} });
      toast(out.cancelled ? '正在取消 GPU 安装包导入…' : '当前没有正在运行的导入任务', 'warn');
    } catch (err) {
      toast(err.message, 'error');
      btn.disabled = false;
    }
    return;
  }
  /* ---- 应用设置表单 ---- */
  const gen = e.target.closest('[data-gen-secret]');
  if (gen) {
    const name = gen.getAttribute('data-gen-secret');
    const el = $('#boot_' + name);
    if (el) { el.value = '将自动生成新令牌'; el.setAttribute('data-generated', '1'); el.removeAttribute('data-cleared'); }
    return;
  }
  const clear = e.target.closest('[data-clear-secret]');
  if (clear) {
    const name = clear.getAttribute('data-clear-secret');
    const el = $('#boot_' + name);
    if (el) { el.value = ''; el.removeAttribute('data-generated'); el.setAttribute('data-cleared', '1'); }
    return;
  }
  const pickDir = e.target.closest('[data-pick-dir]');
  if (pickDir) {
    const name = pickDir.getAttribute('data-pick-dir');
    const el = $('#boot_' + name);
    if (!el || !isWindowsClient()) { toast('当前系统不支持原生目录选择，请直接输入路径', 'warn'); return; }
    pickDir.disabled = true;
    try {
      const out = await api('/admin/api/pick-folder', { method: 'POST', timeoutMs: 240000, body: { initial: el.value.trim(), title: '选择' + ((state.data.settings?.values?.[name] || {}).label || '目录') } });
      if (out.path) { el.value = out.path; toast('已选择：' + out.path, 'ok'); }
      else if (out.ok === false) { toast('原生目录选择不可用：' + (out.reason || '未知错误') + '，请直接输入路径', 'error'); }
    } catch (err) { toast(err.message, 'error'); }
    finally { pickDir.disabled = false; }
    return;
  }
  /* ---- 运行环境操作 ---- */
  if (e.target.closest('#envRepair')) {
    const btn = e.target.closest('#envRepair');
    if (btn.disabled) return;
    const env = (state.data.settings || {}).environment || {};
    const skipped = !!env.skipped_install;
    const tc0 = env.torch || {};
    const curTorch = tc0.variant === 'gpu' ? 'GPU 版 ' + (tc0.version || '')
      : tc0.variant === 'cpu' ? 'CPU 版 ' + (tc0.version || '') : '未安装';
    const msg = skipped
      ? '将补装完整运行环境（PyTorch 与模型依赖；GPU 可用时默认装 GPU 版，约 2.3GB，可能需几分钟）。期间请勿关闭服务，继续？'
      : '将重新校验运行环境并补装缺失 / 损坏的依赖（已就绪的组件会跳过；当前 PyTorch：' + curTorch + '）。可能需几分钟，继续？';
    if (!confirm(msg)) return;
    btn.disabled = true;
    const box = $('#envInstalling');
    if (box) { box.style.display = ''; box.textContent = '正在启动任务…'; }
    try {
      await api('/admin/api/environment/install', { method: 'POST', body: { target: 'full', mode: 'auto', mirror: 'auto' } });
      toast('已开始处理运行环境，完成后会提示', 'ok');
      pollEnvInstall();
    } catch (err) {
      toast(err.message, 'error');
      btn.disabled = false;
      if (box) box.style.display = 'none';
    }
    return;
  }
  if (e.target.closest('#torchSeg')) {
    const btn = e.target.closest('.torch-seg-btn');
    if (!btn || btn.disabled) return;
    if (btn.classList.contains('active')) return;  // 点当前版本：无需切换
    const variant = btn.getAttribute('data-torch-variant');
    if (variant !== 'cpu' && variant !== 'gpu') return;
    await switchTorchVariant(variant, btn);
    return;
  }
  /* ---- 保存 / 重启 / 刷新 ---- */
  if (e.target.closest('#saveBoot')) {
    const cur = state.data.settings || {};
    const payload = collectPayload(cur);
    if (!Object.keys(payload).length) { toast('没有需要保存的改动', 'ok'); return; }
    const btn = $('#saveBoot');
    btn.disabled = true;
    try {
      const out = await api('/admin/api/settings/boot', { method: 'PUT', body: payload });
      const issued = out.issued || {};
      const restart = out.restart_required || [];
      if (Object.keys(issued).length) showIssuedTokens(issued);
      toast('配置已保存' + (restart.length ? '（部分设置需重启生效）' : ''), 'ok');
      state.data.settings = { ...cur, values: out.values || cur.values };
      state.sig.settings = '';
      await load();
      const hint = $('#stRestart');
      if (restart.length && hint) hint.classList.remove('hidden');
    } catch (err) { toast(err.message, 'error'); }
    finally { btn.disabled = false; }
    return;
  }
  if (e.target.closest('#restartService')) {
    try {
      const out = await api('/admin/api/service/restart', { method: 'POST', body: {} });
      if (out.restarting) {
        toast('正在重启服务，约 2 秒后自动恢复…', 'ok');
        setTimeout(() => location.reload(), 2500);
      }
    } catch (err) { toast(err.message, 'error'); }
    return;
  }
  if (e.target.closest('#refreshEndpoint')) {
    const btn = e.target.closest('#refreshEndpoint');
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      await api('/admin/api/cloud/endpoint/refresh', { method: 'POST', body: {} });
      toast('已刷新云端服务地址', 'ok');
      state.sig.settings = '';
      await load();
    } catch (err) { toast(err.message, 'error'); }
    finally { btn.disabled = false; }
    return;
  }
  if (e.target.closest('#copyDeviceCode')) {
    const code = ((state.data.settings || {}).feedback || {}).device_code || '';
    if (!code) { toast('设备码尚未生成', 'error'); return; }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(code);
      } else {
        const ta = document.createElement('textarea');
        ta.value = code;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
      }
      toast('设备码已复制', 'ok');
    } catch (err) { toast('复制失败，请手动选择设备码', 'error'); }
    return;
  }
  if (e.target.closest('#fbSend')) {
    const msg = ($('#fbMessage') && $('#fbMessage').value || '').trim();
    if (!msg) { toast('请填写问题描述', 'error'); return; }
    const btn = $('#fbSend');
    btn.disabled = true;
    try {
      const out = await api('/admin/api/feedback/report', { method: 'POST', body: { message: msg } });
      const ta = $('#fbMessage');
      if (ta) ta.value = '';
      toast(out.sent ? '已提交，感谢反馈' : '网络暂不可用，已存入本地待发队列', out.sent ? 'ok' : 'warn');
      state.sig.settings = '';
      await load();
    } catch (err) { toast(err.message, 'error'); }
    finally { btn.disabled = false; }
    return;
  }
  if (e.target.closest('#changeAdminPwd')) openChangePwdModal();
}

/* ---------- 页面骨架：标签 ---------- */
function stTabsHtml() {
  const cur = state.settingsTab || 'env';
  return ST_TABS.map(t =>
    '<button class="st-tab' + (t[0] === cur ? ' active' : '') + '" data-st-tab="' + t[0] + '">' + t[1] + '</button>'
  ).join('');
}

function stSkeletonHtml(hint) {
  return '<div class="card st-card">' +
    '<div class="st-hero"><div class="st-hero-main"><div class="st-hero-title">' + esc(hint || '正在读取设置…') + '</div>' +
    '<div class="st-hero-sub">正在向本机模型服务获取数据，稍候自动显示。</div></div></div>' +
    '<div class="st-tiles"><div class="st-skel" style="height:74px"></div><div class="st-skel" style="height:74px"></div><div class="st-skel" style="height:74px"></div></div>' +
    '</div>';
}

function stLoadErrorHtml(err, extra) {
  return '<div class="card st-card"><div class="banner err" style="margin:0">加载失败：' + esc(err || '未知错误') + '</div>' +
    '<div class="st-actions"><button class="btn sm primary" id="stReload">重试</button>' +
    (extra ? '<span class="st-hint">' + esc(extra) + '</span>' : '') + '</div></div>';
}

/* ---------- 标签 1：运行环境 ---------- */
function envTabHtml(s) {
  if (s._bootError && !s.environment && !s.values) {
    return stLoadErrorHtml(s._bootError, '请确认本机模型服务仍在运行（127.0.0.1:8001）');
  }
  const env = s.environment;
  if (!env) {
    if (s._envError && !s._loading) {
      return '<div class="card st-card"><div class="st-hero"><div class="st-hero-main">' +
        '<div class="st-hero-title">运行环境 <span class="pill red">读取失败</span></div>' +
        '<div class="st-hero-sub">' + esc(s._envError) + '</div></div>' +
        '<div class="st-actions" style="margin-top:0"><button class="btn sm" id="stReload">重试</button></div></div></div>';
    }
    return stSkeletonHtml('正在检测运行环境…');
  }
  const gpu = env.gpu || {};
  const paths = env.paths || {};
  const ALIAS = { none: '纯 ASCII 路径', short: '8.3 短路径', junction: 'NTFS 目录联接', symlink: '符号链接', hardlink: '同卷硬链接镜像', fallback: 'UTF-8 模式直读' };
  const aliasText = k => ALIAS[k] || '—';
  const tc = env.torch || {};
  const torchVariant = tc.variant || 'none';
  const canGpu = !!env.can_install_gpu;
  // 当前未安装 PyTorch 时没有“当前”态：两个按钮都可点，先跑切换检查再决定能否安装
  const torchUnset = !(torchVariant === 'gpu' || torchVariant === 'cpu');
  const envInstall = env.install || {};
  const gpuPkg = env.gpuPackage || gpuPkgUi.last || {};
  const gpuPkgRunning = !!gpuPkg.running;
  const skipped = !!env.skipped_install;
  const missingMods = Array.isArray(env.missing) ? env.missing : [];
  const envBusy = !!envInstall.running || !!envInstall.gpu_package_running || !!env.install_running;
  const envOtherBusy = !!envInstall.running;
  const needsRepair = skipped || missingMods.length > 0;
  const installedAny = torchVariant !== 'none';

  const envInstallState = {
    running: envBusy,
    target: envInstall.target || '',
    percent: envInstall.percent || 0,
    step: envInstall.step || '',
    detail: envInstall.detail || '',
    error: envInstall.error || '',
    result: envInstall.result || '',
  };
  window.RS_ENV_INSTALL = envInstallState;

  const ready = !needsRepair;
  const heroPill = envBusy
    ? '<span class="pill blue">处理中</span>'
    : (needsRepair ? '<span class="pill orange">待补装</span>' : '<span class="pill green">已就绪</span>');
  const heroSub = skipped
    ? '当前为「跳过完整安装」模式：仅装了管理后台最小依赖，推理与模型功能需补装完整环境。'
    : (missingMods.length ? '缺少 ' + missingMods.length + ' 个依赖模块：' + missingMods.slice(0, 6).join('、') + (missingMods.length > 6 ? ' 等' : '')
      : 'Python、PyTorch 与模型依赖已就绪；需要时可校验修复，或切换 PyTorch 版本。');

  const pythonVal = env.python || (s.platform || {}).python || '—';
  const pythonSub = env.portable_runtime ? '便携 runtime/，不依赖系统 Python' : '使用系统 Python 环境';
  const torchVal = torchVariant === 'gpu' ? 'GPU 版'
    : torchVariant === 'cpu' ? 'CPU 版' : '未安装';
  let torchSub = '';
  if (tc.version) torchSub = 'torch ' + tc.version;
  if (torchVariant === 'gpu') {
    torchSub += tc.cuda_probing && !tc.cuda ? ' · 正在探测 CUDA…' : (tc.cuda ? ' · CUDA 可用' : ' · CUDA 不可用');
  } else if (torchVariant === 'cpu') {
    torchSub += ' · 无 GPU 加速';
  } else {
    torchSub = '可在下方补装或切换';
  }
  const gpuVal = gpu.name || '未检测到 NVIDIA GPU';
  const gpuSub = gpu.name
    ? '显存 ' + num((gpu.memory_total_mb || 0) / 1024) + ' GB · 驱动 ' + (gpu.driver || '—')
    : '将使用 CPU 推理';

  let banners = '';
  if (envBusy) {
    banners += '<div class="banner info" style="margin:14px 0 0">' + icon('info') +
      '<span>正在执行环境任务，完成后自动刷新；期间请勿关闭本机服务。</span></div>';
  }
  if (env.install_log) {
    banners += '';
  }

  const repairLabel = needsRepair ? (skipped ? '补装运行环境' : '补装缺失组件') : '校验并修复环境';
  const repairTitle = needsRepair
    ? '补装缺失的 PyTorch / 模型依赖'
    : '重新校验已装组件并补装损坏依赖，已就绪的会跳过';

  // PyTorch 版本切换器：CPU 版 ↔ GPU 版 双态分段控件（当前版本高亮，点另一态触发切换前检查）
  const curVariant = torchVariant === 'gpu' || torchVariant === 'cpu' ? torchVariant : '';
  const busyNow = envBusy || !!torchUi.checking;
  const gpuTitle = canGpu ? '切换到 GPU 版 PyTorch（CUDA 12.1，约 2.3 GB 下载）'
    : '本机未检测到可用 NVIDIA GPU（或驱动 CUDA 低于 12.1），无法切换到 GPU 版';
  const cpuTitle = curVariant === 'gpu' ? '切换到 CPU 版 PyTorch（卸载 GPU 版，释放约 2.3 GB）'
    : '使用 CPU 版 PyTorch（无 GPU 加速）';
  const segBtn = (v, label, title) => {
    const active = curVariant === v;
    // 未安装 PyTorch 时两态都能点（由切换检查判定能否安装）；已装某版本时另一态按设备能力决定是否可点
    const disabled = busyNow || (torchUnset ? false : (active ? false : (v === 'gpu' && !canGpu)));
    return '<button class="torch-seg-btn' + (active ? ' active' : '') + '" data-torch-variant="' + v + '"' +
      (disabled ? ' disabled' : '') + (active ? ' aria-pressed="true"' : ' aria-pressed="false"') +
      ' title="' + esc(active ? ('当前为 ' + label) : title) + '">' +
      '<span class="torch-seg-dot"></span>' + label +
      (active ? '<span class="torch-seg-tag">当前</span>' : '') + '</button>';
  };
  let torchBtn = '<div class="st-torch-switch" id="torchSeg" title="' +
    esc(envBusy ? '有环境任务正在进行' : '点击另一版本可切换 PyTorch（切换前会先检查设备与环境）') + '">' +
    '<span class="small muted">PyTorch 版本</span>' +
    '<div class="torch-seg" role="group" aria-label="PyTorch 版本切换">' +
      segBtn('cpu', 'CPU 版', cpuTitle) + segBtn('gpu', 'GPU 版', gpuTitle) +
    '</div></div>';
  // 目标版本已不再可选（如驱动被降级后 GPU 版不可用）：不再展示旧检查结果
  if (torchUi.checkVariant === 'gpu' && !canGpu && torchUi.checkVariant !== curVariant) {
    torchUi.check = null;
    torchUi.checking = false;
    torchUi.checkVariant = '';
  }
  const showCheck = !!(torchUi.check || torchUi.checking) && torchUi.checkVariant && torchUi.checkVariant !== curVariant;

  return '<div class="card st-card">' +
    '<div class="st-hero">' +
      '<div class="st-hero-main">' +
        '<div class="st-hero-title">运行环境 ' + heroPill + '</div>' +
        '<div class="st-hero-sub">' + esc(heroSub) + '</div>' +
      '</div>' +
      '<div class="st-actions" style="margin-top:0">' +
        '<button class="btn' + (needsRepair ? ' primary' : '') + '" id="envRepair"' + (envBusy ? ' disabled' : '') +
          ' title="' + esc(repairTitle) + '">' + repairLabel + '</button>' +
      '</div>' +
    '</div>' +
    '<div class="st-tiles">' +
      '<div class="st-tile"><div class="st-tile-label">Python</div><div class="st-tile-val mono">' + esc(pythonVal) + '</div>' +
        '<div class="st-tile-sub">' + esc(pythonSub) + '</div></div>' +
      '<div class="st-tile' + (torchVariant === 'none' ? ' warn' : '') + '"><div class="st-tile-label">PyTorch</div>' +
        '<div class="st-tile-val">' + esc(torchVal) + '</div><div class="st-tile-sub">' + esc(torchSub) + '</div></div>' +
      '<div class="st-tile' + (gpu.name ? '' : '') + '"><div class="st-tile-label">显卡</div>' +
        '<div class="st-tile-val">' + esc(gpuVal) + '</div><div class="st-tile-sub">' + esc(gpuSub) + '</div></div>' +
    '</div>' +
    banners +
    '<div class="st-actions">' +
      torchBtn +
      '<span id="torchSwitching" class="st-hint hidden">正在切换 PyTorch，可能需要几分钟…</span>' +
      '<button class="btn sm" id="gpuPkgBtn"' + (envOtherBusy ? ' disabled title="其它环境任务进行中"' : '') + '>' +
        (gpuPkgUi.open ? '收起' : '导入离线 GPU 包…') + '</button>' +
      '<span class="st-hint">不联网，导入本地 zip / wheel 目录</span>' +
    '</div>' +
    '<div id="envInstalling" class="st-progress"' + (envBusy ? '' : ' style="display:none"') + '>' +
      (envBusy ? esc((envInstallState.step || '正在处理运行环境') + ' · ' + (envInstallState.percent || 0).toFixed(1) + '%' +
        (envInstallState.detail ? ' · ' + envInstallState.detail : '')) : '') + '</div>' +
    '<div id="torchCheckBox">' + (showCheck ? torchCheckHtml(torchUi.check, !!torchUi.checking, torchUi.checkVariant) : '') + '</div>' +
    '<div id="gpuPkgPanelWrap">' + (gpuPkgUi.open ? gpuPkgPanelHtml(!!gpuPkgRunning) : '') + '</div>' +
    '<div id="gpuPkgStatus">' + gpuPkgStatusHtml(gpuPkgUi.last) + '</div>' +
    (env.install_log ? '<div class="st-note">安装日志：<span class="mono">' + esc(env.install_log) + '</span></div>' : '') +
    '<div class="st-link-row"><div><b>模型权重</b><div class="st-hint" style="margin-top:2px">在线下载或用 zip 导入模型权重，安装后在模型管理加载</div></div>' +
      '<button class="btn sm" data-st-tab="weights">管理模型权重 ' + icon('arrow') + '</button></div>' +
    '<div class="st-section-title">本机路径</div>' +
    '<div class="st-kv">' +
      '<span class="k">中文路径</span><span class="v">' + esc(aliasText(paths.root_alias)) + ' · UTF-8 模式 ' + (env.utf8_mode ? '已开启' : '子进程已开启') + '</span>' +
      '<span class="k">模型目录</span><span class="v mono">' + esc(paths.models || '—') + '</span>' +
      (paths.models_alias && paths.models_alias !== 'none'
        ? '<span class="k">子进程访问</span><span class="v mono">' + esc(paths.models_native || '') + '（' + esc(aliasText(paths.models_alias)) + '）</span>' : '') +
    '</div>' +
    '<div class="st-note">「' + repairLabel + '」只会补装缺失或损坏的组件，已就绪的会跳过；' +
      '若环境异常，重新双击 <code>start.bat</code> / <code>start.sh</code> 也会自动检查并修复。</div>' +
    '</div>';
}

/* ---------- 标签 2：模型权重 ---------- */
function weightsTabHtml() {
  return '<div class="card st-card">' +
    '<div class="st-hero">' +
      '<div class="st-hero-main"><div class="st-hero-title">模型权重</div>' +
        '<div class="st-hero-sub">权重体积较大（0.2～4.4 GB），不会随安装自动下载。逐模型在线下载或选择官方 zip 离线导入，装好后到「模型管理」加载。</div></div>' +
      '<button class="btn sm ghost" data-nav="models">前往模型管理 ' + icon('arrow') + '</button>' +
    '</div>' +
    '<div class="st-list" id="mdRows" style="margin-top:14px"></div>' +
    '<div id="mdDlStatus"></div>' +
    '<div id="mdZipFormWrap"></div>' +
    '</div>';
}

/* ---------- 标签 3：应用设置 ---------- */
function appTabHtml(s) {
  const values = s.values || {};
  if (s._bootError && !Object.keys(values).length) return stLoadErrorHtml(s._bootError);
  if (!Object.keys(values).length) return stSkeletonHtml('正在读取应用设置…');
  const restartBanner = '<div id="stRestart" class="banner warn hidden" style="align-items:center">' + icon('info') +
    '<span class="grow">部分设置需重启服务后生效。</span>' +
    (s.launcher_managed
      ? '<button class="btn sm primary" id="restartService">立即重启服务</button>'
      : '<span class="small">请关闭后重新双击 <code>start.bat</code> / <code>start.sh</code></span>') + '</div>';
  const groups = GROUPS.map(([group, title, sub]) => {
    const fields = Object.entries(values).filter(([, meta]) => meta.group === group)
      .map(([name, meta]) => fieldHtml(name, meta)).join('');
    if (!fields) return '';
    return '<div class="st-group">' +
      '<div class="st-group-head"><span class="st-group-title">' + esc(title) + '</span>' +
      '<span class="st-group-sub">' + esc(sub) + '</span></div>' +
      '<div class="boot-grid">' + fields + '</div></div>';
  }).join('');
  return '<div class="st-settings-wrap">' + restartBanner + groups +
    '<div class="st-savebar"><span class="st-hint">保存即写入本机 <code>data/infer.sqlite3</code>，无需编辑环境变量。</span>' +
    '<button class="btn primary" id="saveBoot">保存设置</button></div></div>';
}

/* ---------- 标签 4：账号与反馈 ---------- */
function accountTabHtml(s) {
  const ep = s.endpoint || {};
  const fb = s.feedback || {};
  const pf = s.platform || {};
  const devCode = fb.device_code || '—';
  if (!s.endpoint && !s.feedback && !s.version) return stSkeletonHtml('正在读取账号与反馈信息…');
  let srcText = ep.source || '—';
  if (String(srcText).startsWith('http')) {
    try { srcText = new URL(srcText).host; } catch (e) { /* 保留原值 */ }
  } else if (srcText === 'local_cache') {
    srcText = '本地缓存';
  }
  const endpointCard = '<div class="card st-card">' +
    '<div class="st-hero">' +
      '<div class="st-hero-main"><div class="st-hero-title">云端服务地址 ' +
        (ep.ok ? '<span class="pill green">自动获取</span>' : '<span class="pill orange">使用缓存</span>') + '</div>' +
        '<div class="st-hero-sub">来自固定 GitHub <code>endpoint.json</code>（GitHub Pages / raw / jsDelivr 多源回退）；服务器换地址后本机自动跟随。</div></div>' +
      '<div class="st-actions" style="margin-top:0"><button class="btn sm" id="refreshEndpoint">' + icon('refresh') + '立即刷新</button></div>' +
    '</div>' +
    '<div class="st-subcard"><div class="st-kv">' +
      '<span class="k">当前地址</span><span class="v row"><span class="mono">' + esc(ep.api_base || '—') + '</span></span>' +
      '<span class="k">配置来源</span><span class="v">' + esc(srcText) + '</span>' +
      '<span class="k">配置更新</span><span class="v">' + esc(ep.updated_at || '—') + '</span>' +
      '<span class="k">本机版本</span><span class="v">v' + esc(s.version || '—') + ' · ' + esc(pf.os || '—') + ' · Python ' + esc(pf.python || '—') + ' · ' + num(pf.cpu_count) + ' 核</span>' +
    '</div></div></div>';

  const adminCard = '<div class="card st-card">' +
    '<div class="st-hero"><div class="st-hero-main"><div class="st-hero-title">管理后台密码</div>' +
    '<div class="st-hero-sub">修改后旧会话立即失效，其它标签页需重新输入新密码。</div></div>' +
    '<div class="st-actions" style="margin-top:0"><button class="btn sm" id="changeAdminPwd">修改密码</button></div></div></div>';

  const feedbackCard = '<div class="card st-card">' +
    '<div class="st-hero"><div class="st-hero-main"><div class="st-hero-title">问题反馈 ' +
      (fb.enabled ? '<span class="pill green">已开启</span>' : '<span class="pill">已关闭</span>') + '</div>' +
    '<div class="st-hero-sub">提交时自动附带脱敏运行环境与最近错误日志，匿名即可，无需登录云端账号。</div></div></div>' +
    '<div class="st-msg"><div class="field"><label for="fbMessage">问题描述</label>' +
    '<textarea id="fbMessage" rows="3" placeholder="例如：加载模型时提示内存不足，或某次请求报错…"></textarea></div>' +
    '<div class="btn-row"><button class="btn primary sm" id="fbSend">提交反馈</button>' +
    '<span class="st-hint">同一设备同一错误只上报一次</span></div></div>' +
    '<div class="st-section-title">诊断信息</div>' +
    '<div class="st-kv">' +
      '<span class="k">设备码</span><span class="v row"><span class="mono">' + esc(devCode) + '</span>' +
        '<button class="btn sm" id="copyDeviceCode">' + icon('copy') + '复制</button></span>' +
      '<span class="k">节点标识</span><span class="v mono">' + esc(fb.node_id || '—') + '</span>' +
      '<span class="k">上报地址</span><span class="v mono">' + esc(fb.endpoint || '—') + '</span>' +
      '<span class="k">存在上报</span><span class="v">' + (fb.presence_enabled ? '已开启（仅节点计数）' : '已关闭') + '</span>' +
      '<span class="k">待发送</span><span class="v">' + num(fb.pending) + ' 条</span>' +
    '</div>' +
    '<div class="st-note">把设备码发给开发者即可检索该设备日志；上报开关可在「应用设置 → 接入与安全」调整。</div></div>';

  const runtimeCard = '<div class="card st-card">' +
    '<div class="st-hero"><div class="st-hero-main"><div class="st-hero-title">更多设置</div>' +
    '<div class="st-hero-sub">模型加载、共享算力与 API Key</div></div>' +
    '<div class="st-link-btns">' +
      '<button class="btn sm ghost" data-nav="models">模型管理 ' + icon('arrow') + '</button>' +
      '<button class="btn sm ghost" data-nav="provider">算力共享 ' + icon('arrow') + '</button>' +
      '<button class="btn sm ghost" data-nav="users">Key 管理 ' + icon('arrow') + '</button>' +
    '</div></div></div>';

  return endpointCard + adminCard + feedbackCard + runtimeCard;
}

/* ---------- 渲染入口 ---------- */
export function paint(data, force = false) {
  ensureShell();
  const s = data || {};
  if (!ST_TABS.some(t => t[0] === state.settingsTab)) state.settingsTab = 'env';
  const tabsEl = $('#stTabs');
  if (tabsEl) {
    const html = '<div class="st-tabs">' + stTabsHtml() + '</div>';
    const sig = hashStr(html);
    if (tabsEl.dataset.sig !== sig) { tabsEl.innerHTML = html; tabsEl.dataset.sig = sig; }
  }
  let bodyHtml = '';
  if (state.settingsTab === 'weights') bodyHtml = weightsTabHtml();
  else if (state.settingsTab === 'app') bodyHtml = appTabHtml(s);
  else if (state.settingsTab === 'account') bodyHtml = accountTabHtml(s);
  else bodyHtml = envTabHtml(s);
  const bodyEl = $('#stBody');
  if (bodyEl) {
    const active = document.activeElement;
    const editing = !force && active && active !== document.body && bodyEl.contains(active) &&
      ['INPUT', 'SELECT', 'TEXTAREA'].includes(active.tagName);
    // 按标签分别记录签名：切回某标签时正文可能没变，但 DOM 已被其它标签覆盖
    const sig = state.settingsTab + '|' + hashStr(bodyHtml);
    if (bodyEl.dataset.sig !== sig && !editing) {
      bodyEl.innerHTML = bodyHtml;
      bodyEl.dataset.sig = sig;
    }
  }
  // 这些区块由内部签名控制局部重绘，正文重绘后必须清掉旧签名
  releaseSkeleton();
  if (state.settingsTab === 'env') {
    paintGpuPkgUi(false);
    // 检查结果 / 正在检查状态独立于正文签名：点击切换器时正文签名不变，需在此同步检查结果区
    const box = $('#torchCheckBox');
    if (box) {
      const tv = (((s.environment || {}).torch) || {}).variant || '';
      const show = !!((torchUi.check || torchUi.checking) && torchUi.checkVariant && torchUi.checkVariant !== tv);
      const html = show ? torchCheckHtml(torchUi.check, !!torchUi.checking, torchUi.checkVariant) : '';
      const bsig = hashStr(html);
      if (box.dataset.sig !== bsig) { box.innerHTML = html; box.dataset.sig = bsig; }
    }
  }
  if ($('#mdRows')) paintMdDlUi(true);
  const envInstall = (s.environment || {}).install || {};
  if (envInstall.running) pollEnvInstall();
}
