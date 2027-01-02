/* 系统设置：运行环境 / 应用设置 / 账号与反馈（模型权重安装已独立为「安装模型」页）
 *
 * 加载策略：进入页面先画出标签页与骨架屏（或上次缓存），多个接口并发拉取、
 * 谁先返回就先更新自己的区块，不再等最慢的一个接口一起渲染。
 */
import { $, esc, num, toast, icon, openModal, closeModal, hashStr, isWindowsClient, copyText } from '../core/util.js';
import { api, setToken } from '../core/api.js';
import { state, renderIfChanged, updateCloudTopbar } from '../core/state.js';
import { checkUpdate, showUpdateModal } from '../core/update.js';

const ST_TABS = [
  { id: 'env', label: '运行环境', icon: 'cpu' },
  { id: 'app', label: '服务配置', icon: 'settings' },
  { id: 'account', label: '账号与云端', icon: 'cloud' },
  { id: 'maintenance', label: '反馈与安全', icon: 'shield' },
];

const GROUPS = [
  { id: 'basic', title: '基础与目录', icon: 'folder', sub: '端口、目录与自启动' },
  { id: 'security', title: '接入与安全', icon: 'shield', sub: '限流与访问保护' },
  { id: 'models', title: '模型与资源', icon: 'cpu', sub: '子进程、缓存与保留策略' },
];

/* 字段精简提示（完整说明保留在 title 悬浮提示中）：避免表单堆叠大段文字 */
const FIELD_HINTS = {
  PORT: '1–65535',
  MODELS_DIR: '权重目录',
  WORKER_PORT_BASE: '起点+1~+4',
  RULE_WORKERS: '每进程 4–8GB',
  KEY_RATE_PER_MIN: '1–60000',
  KEY_MAX_CONCURRENT: '1–64',
  FORWARD_CANON_WORKERS: 'Windows 建议 2',
  CLI_RESULTS_TTL_S: '60–604800 秒',
  USAGE_TTL_DAYS: '天',
  USAGE_MAX_ROWS: '行',
  FORWARD_FILTER_BATCH: '1–16',
  JOB_TTL_S: '秒',
};

/* ---------- 渐进加载 ---------- */
let loadBatch = 0;
/* 服务配置未保存草稿：切换标签/局部重绘后恢复输入，避免静默丢失编辑 */
let appDraft = {};

function captureAppDraft(el) {
  if (!el || !el.matches || !el.matches('#stBody [data-boot]')) return;
  const key = el.getAttribute('data-boot');
  if (!key) return;
  appDraft[key] = {
    value: el.type === 'checkbox' ? '' : el.value,
    checked: !!el.checked,
    gen: el.getAttribute('data-generated') || '',
    cleared: el.getAttribute('data-cleared') || '',
  };
}

function applyAppDraft() {
  if (!Object.keys(appDraft).length) return;
  document.querySelectorAll('#stBody [data-boot]').forEach(el => {
    const d = appDraft[el.getAttribute('data-boot')];
    if (!d) return;
    if (el.type === 'checkbox') {
      el.checked = !!d.checked;
      const sp = el.parentElement && el.parentElement.querySelector('.switch-text');
      if (sp) sp.textContent = el.checked ? '开启' : '关闭';
    } else {
      el.value = d.value != null ? d.value : '';
    }
    if (d.gen) el.setAttribute('data-generated', '1'); else el.removeAttribute('data-generated');
    if (d.cleared) el.setAttribute('data-cleared', '1'); else el.removeAttribute('data-cleared');
  });
}

function ensureShell() {
  if ($('#stRoot')) return;
  appDraft = {};
  const box = $('#content');
  if (!box) return;
  box.innerHTML = '<div id="stRoot" class="st-root"><div id="stHero" class="st-herobar"></div><div id="stTabs" class="st-tabsbar"></div><div id="stBody" class="st-body"></div></div>';
  // 每次 shell 重建都必须重新绑定：切到其它页面时 #content 被整块换掉，
  // #stRoot 已不在文档中；若再用模块级 rootBound 判重会跳过绑定，
  // 回来后所有按钮（选择文件 / 保存 / 标签切换…）都无响应。
  const root = $('#stRoot');
  root.addEventListener('change', async e => {
    const el = e.target;
    if (el.matches('[data-boot][data-type="bool"]')) {
      const span = el.parentElement.querySelector('.switch-text');
      if (span) span.textContent = el.checked ? '开启' : '关闭';
    }
    if (el.matches('[data-boot]')) { captureAppDraft(el); updateDirtyUi(); }
  });
  root.addEventListener('input', e => {
    if (e.target.id === 'boot_HOST') syncHostUi(e.target.value);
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
    if (e.target.matches('[data-boot]')) { captureAppDraft(e.target); updateDirtyUi(); }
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
  ['#gpuPkgPanelWrap', '#gpuPkgStatus', '#envInstalling', '#torchCheckBox'].forEach(sel => {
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

  // 账号页签与顶部状态条会用到云端登录态；独立刷新，不阻塞其它区块
  api('/admin/api/cloud/status')
    .then(c => { state.cloud = c; if (live()) paint(cur, false); })
    .catch(() => {});

  await Promise.allSettled([pBoot, pFeedback, pEnv, pEnvInstall, pGpuPkg]);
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

let torchPollTimer = null;
function stopTorchPoll() {
  if (torchPollTimer) { clearInterval(torchPollTimer); torchPollTimer = null; }
}

function pollTorchSwitch() {
  stopTorchPoll();
  let tries = 0;
  torchPollTimer = setInterval(async () => {
    tries += 1;
    if (state.page !== 'settings') { stopTorchPoll(); return; }
    try {
      const out = await api('/admin/api/environment/torch');
      if (state.page !== 'settings') { stopTorchPoll(); return; }
      if (!out.running) {
        stopTorchPoll();
        const hint = $('#torchSwitching');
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
    if (tries > 600) {
      stopTorchPoll();
      const hint = $('#torchSwitching');
      if (hint) hint.classList.add('hidden');
    }
  }, 3000);
}

// 离开设置页时清理全部轮询定时器，避免后台持续请求与回调操作已卸载 DOM
export function teardown() {
  stopTorchPoll();
  stopEnvInstallPoll();
  stopGpuPkgPoll();
}

function paintGpuPkgUi(force) {
  const gp = gpuPkgUi.last || ((state.data.settings || {}).environment || {}).gpuPackage || {};
  const running = !!gp.running;
  const btn = $('#gpuPkgBtn');
  const btnLabel = $('#gpuPkgBtnLabel');
  if (btn) {
    btn.classList.toggle('is-open', !!gpuPkgUi.open);
    btn.setAttribute('aria-expanded', gpuPkgUi.open ? 'true' : 'false');
  }
  if (btnLabel) btnLabel.textContent = gpuPkgUi.open ? '收起离线导入' : '导入离线 GPU 包';
  else if (btn) btn.textContent = gpuPkgUi.open ? '收起' : '导入离线 GPU 包…';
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
    if (state.page !== 'settings') { stopEnvInstallPoll(); return; }
    try {
      const out = await api('/admin/api/environment/install');
      if (state.page !== 'settings') { stopEnvInstallPoll(); return; }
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
    if (state.page !== 'settings') { stopGpuPkgPoll(); return; }
    try {
      const out = await api('/admin/api/environment/gpu-package');
      if (state.page !== 'settings') { stopGpuPkgPoll(); return; }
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

function hostMode(val) {
  const v = String(val == null ? '' : val).trim().toLowerCase();
  const lan = v === '0.0.0.0' || v === '::' || v === '*' || v === '[::]';
  const local = !v || v === '127.0.0.1' || v === 'localhost' || v.startsWith('127.');
  return lan ? 'lan' : (local ? 'local' : 'custom');
}

function hostHintHtml(val) {
  const net = ((state.data.settings || {}).network) || {};
  const mode = hostMode(val);
  const urls = Array.isArray(net.urls) ? net.urls : [];
  const lanUrls = Array.isArray(net.lan_urls) ? net.lan_urls : [];
  const port = net.port || 8001;
  const localOne = urls.filter(u => u.kind === 'local')[0] || { url: 'http://127.0.0.1:' + port, label: '本机' };
  const chip = (u, muted) => '<button type="button" class="host-url' + (muted ? ' muted' : '') + '" data-st-copy="' + esc(u.url) + '" title="' + (muted ? '保存并重启后可访问 · 点击复制' : '点击复制地址') + '"><span class="host-url-tag">' + esc(u.label || '地址') + '</span><code>' + esc(u.url) + '</code></button>';
  let head = '';
  let list = '';
  if (mode === 'lan') {
    head = '局域网可访问：同一网络内的设备可通过以下任一地址访问';
    list = chip(localOne, false) + lanUrls.map(u => chip(u, false)).join('');
  } else if (mode === 'local') {
    head = '仅本机可访问（同一局域网的其他设备无法访问）';
    list = chip(localOne, false);
    if (lanUrls.length) {
      list += '<span class="host-url-sep">开启后局域网可用</span>' + lanUrls.map(u => chip(u, true)).join('');
    }
  } else {
    head = '仅监听指定地址：' + String(val || '').trim();
    list = '';
  }
  const running = String(net.running_host || '');
  const saved = String((((state.data.settings || {}).values || {}).HOST || {}).value || '');
  const pendingNote = running && saved && running !== saved
    ? '<div class="host-net-pending">服务当前仍监听 <code>' + esc(running) + '</code>，保存后需重启生效。</div>' : '';
  return '<div class="host-net-state">' + esc(head) + '</div>' +
    (list ? '<div class="host-net-list">' + list + '</div>' : '') +
    (mode === 'lan' && !lanUrls.length ? '<div class="host-net-pending">未检测到可用局域网 IP：请确认已连接 Wi-Fi 或有线网络。</div>' : '') +
    pendingNote;
}

function syncHostUi(val) {
  const mode = hostMode(val);
  document.querySelectorAll('#stBody [data-host-preset]').forEach(btn => {
    const on = hostMode(btn.getAttribute('data-host-preset')) === mode;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  const box = $('#hostNetHint');
  if (box) box.innerHTML = hostHintHtml(val);
  const inp = $('#boot_HOST');
  if (inp && inp.value !== val) inp.value = val;
}

function autoStatePillHtml() {
  const as = (state.data.settings || {}).autostart || {};
  if (!as.supported) return '<span class="pill">自启不支持</span>';
  if (as.registered) return '<span class="pill green">自启已注册</span>';
  if (as.enabled) return '<span class="pill orange">自启未注册</span>';
  return '<span class="pill">自启已关闭</span>';
}

function fieldHtml(name, meta, s) {
  const id = 'boot_' + name;
  const val = meta.value;
  const hint = FIELD_HINTS[name] || '';
  const tip = meta.desc || meta.label || '';
  const tag = meta.restart
    ? '<span class="st-tag warn" title="保存后需重启服务生效">重启</span>'
    : '<span class="st-tag" title="保存后立即生效">即时</span>';
  const cls = 'st-field' + (name === 'HOST' ? ' is-host' : '') + (meta.type === 'bool' ? ' is-bool' : '');

  if (name === 'HOST') {
    const mode = hostMode(val);
    const input = '<input type="text" id="' + id + '" data-boot="' + name + '" data-type="str" value="' + esc(val || '') + '" placeholder="127.0.0.1 或 0.0.0.0" autocomplete="off" spellcheck="false">';
    return '<div class="' + cls + '" data-field="' + name + '" title="' + esc(tip) + '">' +
      '<div class="st-field-top"><label for="' + id + '">' + esc(meta.label) + '</label><span class="st-field-meta">' + tag + '</span></div>' +
      '<div class="host-head"><div class="host-input-line">' + input + '</div>' +
      '<div class="host-presets">' +
        '<button type="button" class="host-preset' + (mode === 'local' ? ' active' : '') + '" data-host-preset="127.0.0.1" aria-pressed="' + (mode === 'local' ? 'true' : 'false') + '" title="仅本机可访问"><span class="host-preset-name">仅本机</span><code>127.0.0.1</code></button>' +
        '<button type="button" class="host-preset' + (mode === 'lan' ? ' active' : '') + '" data-host-preset="0.0.0.0" aria-pressed="' + (mode === 'lan' ? 'true' : 'false') + '" title="局域网内其他设备可通过本机 IP 访问"><span class="host-preset-name">局域网可访问</span><code>0.0.0.0</code></button>' +
      '</div></div>' +
      '<div class="host-net" id="hostNetHint">' + hostHintHtml(val) + '</div></div>';
  }

  let control = '';
  if (meta.type === 'bool') {
    control = '<label class="switch"><input type="checkbox" id="' + id + '" data-boot="' + name + '" data-type="bool"' + (val ? ' checked' : '') + '><span class="track"></span><span class="switch-text">' + (val ? '开启' : '关闭') + '</span></label>';
  } else if (meta.type === 'secret') {
    control = '<div class="st-ctl-row"><div class="grow"><input type="text" id="' + id + '" data-boot="' + name + '" data-type="secret" autocomplete="off" placeholder="' +
      esc(meta.set ? meta.value : '未设置（留空表示不修改）') + '"></div>' +
      '<button type="button" class="btn sm" data-gen-secret="' + name + '" title="自动生成新令牌">生成</button>' +
      '<button type="button" class="btn sm ghost" data-clear-secret="' + name + '" title="清空已有令牌">清空</button></div>';
  } else if (meta.type === 'int') {
    control = '<div class="st-input-wrap"><input type="number" inputmode="numeric" id="' + id + '" data-boot="' + name + '" data-type="int" value="' + esc(val) + '">' +
      (hint ? '<span class="st-input-hint">' + esc(hint) + '</span>' : '') + '</div>';
  } else if (meta.type === 'dir') {
    control = '<div class="st-ctl-row"><div class="grow"><input type="text" id="' + id + '" data-boot="' + name + '" data-type="dir" value="' + esc(val || '') + '" placeholder="留空使用默认目录，或点击右侧选择"></div>' +
      '<button type="button" class="btn sm" data-pick-dir="' + name + '">选择目录…</button></div>';
  } else {
    control = '<input type="text" id="' + id + '" data-boot="' + name + '" data-type="' + esc(meta.type) + '" value="' + esc(Array.isArray(val) ? val.join(', ') : (val || '')) + '">';
  }
  const metaHtml = '<span class="st-field-meta">' + tag + (name === 'AUTOSTART' ? autoStatePillHtml() : '') + '</span>';
  return '<div class="' + cls + '" data-field="' + name + '" title="' + esc(tip) + '">' +
    '<div class="st-field-top"><label for="' + id + '">' + esc(meta.label) + '</label>' + metaHtml + '</div>' +
    '<div class="st-field-control">' + control + '</div></div>';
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

/* 表单实时脏状态：未保存项计数、需要重启项提示、字段高亮与撤销按钮可用性 */
function updateDirtyUi() {
  const cur = state.data.settings || {};
  if (!cur.values || state.settingsTab !== 'app') return;
  const payload = collectPayload(cur);
  const keys = Object.keys(payload);
  const n = keys.length;
  const restart = keys.filter(k => (cur.values[k] || {}).restart).length;
  document.querySelectorAll('#stBody [data-field]').forEach(el => {
    const f = el.getAttribute('data-field');
    el.classList.toggle('is-dirty', Object.prototype.hasOwnProperty.call(payload, f));
  });
  const hint = $('#stDirtyHint');
  if (hint) {
    if (n) {
      hint.className = 'st-dirty-hint is-dirty';
      hint.innerHTML = '<span class="st-dirty-dot"></span>有 <b>' + n + '</b> 项未保存' + (restart ? '，其中 <b>' + restart + '</b> 项需重启后生效' : '');
    } else {
      hint.className = 'st-dirty-hint';
      hint.innerHTML = '保存即写入本机 <code>' + esc(cur.db_name || 'data/infer.sqlite3') + '</code>，无需编辑环境变量';
    }
  }
  const reset = $('#stResetBoot');
  if (reset) reset.disabled = !n;
}

function showIssuedTokens(issued) {
  const rows = Object.entries(issued).map(([name, value]) =>
    '<div class="field"><label>' + esc((state.data.settings?.values?.[name] || {}).label || name) + '</label>' +
    '<div class="key-reveal"><div class="grow"><code>' + esc(value) + '</code></div>' +
    '<button class="btn primary sm" data-global="copy-revealed">' + icon('copy') + '<span>复制</span></button></div>' +
    '<div class="small muted"><code>' + esc(name) + '</code> · 仅展示这一次，请立即保存到主后端对应配置</div></div>').join('');
  state._revealedKey = Object.values(issued)[0] || '';
  openModal('新令牌已生成（仅显示一次）', rows, '<button class="btn primary" data-modal-close>已保存</button>');
}

async function onRootClick(e) {
  /* ---- 页内标签切换 ---- */
  const stTab = e.target.closest('[data-st-tab]');
  if (stTab) {
    const tab = stTab.getAttribute('data-st-tab');
    if (tab && ST_TABS.some(t => t.id === tab) && tab !== state.settingsTab) {
      state.settingsTab = tab;
      state.settingsFocus = '';
      paint(state.data.settings || {}, true);
    }
    return;
  }
  const copyEl = e.target.closest('[data-st-copy]');
  if (copyEl) {
    const v = copyEl.getAttribute('data-st-copy') || '';
    if (v) copyText(v, '已复制');
    return;
  }
  const hostPreset = e.target.closest('[data-host-preset]');
  if (hostPreset) {
    syncHostUi(hostPreset.getAttribute('data-host-preset') || '127.0.0.1');
    captureAppDraft($('#boot_HOST'));
    updateDirtyUi();
    return;
  }
  if (e.target.closest('#stReload')) {
    state.sig.settings = '';
    await load();
    return;
  }
  if (e.target.closest('#stResetBoot')) {
    if (e.target.closest('#stResetBoot').disabled) return;
    appDraft = {};
    state.sig.settings = '';
    paint(state.data.settings || {}, true);
    updateDirtyUi();
    toast('已撤销未保存的修改', 'ok');
    return;
  }
  if (e.target.closest('#stCloudSync')) {
    const btn = e.target.closest('#stCloudSync');
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      const c = await api('/admin/api/cloud/sync', { method: 'POST' });
      state.cloud = c;
      updateCloudTopbar();
      toast('云端数据已同步', 'ok');
      if (state.page === 'settings') paint(state.data.settings || {}, true);
    } catch (err) {
      toast(err.message, 'error');
      const b = $('#stCloudSync');
      if (b) b.disabled = false;
    }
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
    if (el) { el.value = '将自动生成新令牌'; el.setAttribute('data-generated', '1'); el.removeAttribute('data-cleared'); captureAppDraft(el); }
    updateDirtyUi();
    return;
  }
  const clear = e.target.closest('[data-clear-secret]');
  if (clear) {
    const name = clear.getAttribute('data-clear-secret');
    const el = $('#boot_' + name);
    if (el) { el.value = ''; el.removeAttribute('data-generated'); el.setAttribute('data-cleared', '1'); captureAppDraft(el); }
    updateDirtyUi();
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
      if (out.path) { el.value = out.path; captureAppDraft(el); updateDirtyUi(); toast('已选择：' + out.path, 'ok'); }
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
      const asOut = out.autostart;
      if (asOut && asOut.ok === false && asOut.error) {
        toast('配置已保存，但开机自启注册失败：' + asOut.error, 'error');
      } else {
        toast('配置已保存' + (restart.length ? '（部分设置需重启生效）' : ''), 'ok');
      }
      appDraft = {};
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
  if (e.target.closest('#stCheckUpdate')) {
    const btn = e.target.closest('#stCheckUpdate');
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      const info = await checkUpdate(true);
      if (!info) { toast('检查更新失败，请稍后重试', 'error'); return; }
      if (info.update_available) showUpdateModal(info);
      else toast('当前已是最新版本' + (info.current ? ' v' + info.current : ''), 'ok');
    } finally { btn.disabled = false; }
    return;
  }
  if (e.target.closest('#copyDeviceCode')) {
    const code = ((state.data.settings || {}).feedback || {}).device_code || '';
    if (!code) { toast('设备码尚未生成', 'error'); return; }
    copyText(code, '设备码已复制');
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


/* ---------- 页面骨架：顶栏 + 标签 + 内容 ---------- */

function heroEnvState(s) {
  const env = s.environment || null;
  const missing = env && Array.isArray(env.missing) ? env.missing : [];
  const ready = !!env && !env.skipped_install && !missing.length && !env.install_running;
  const torch = (env && env.torch) || {};
  return { env, missing, ready, torch };
}

function heroHtml(s) {
  const cur = s || {};
  const { env, missing, ready, torch } = heroEnvState(cur);
  const pf = cur.platform || {};
  const net = cur.network || {};
  const vals = cur.values || {};
  const cloud = state.cloud || {};
  const as = cur.autostart || {};
  const bootErr = !!(cur._bootError && !cur.values && !cur.environment);

  const topPill = bootErr ? '<span class="pill red">读取异常</span>'
    : !env ? '<span class="pill">检测中</span>'
      : ready ? '<span class="pill green">运行正常</span>'
        : '<span class="pill orange">待补装</span>';
  const metaParts = [];
  if (pf.os) metaParts.push(pf.os);
  if (cur.version) metaParts.push('v' + cur.version);
  if (cur.hostname) metaParts.push('主机 ' + cur.hostname);
  const metaText = metaParts.length ? metaParts.join(' · ') : '正在读取本机系统信息…';

  const hostVal = (vals.HOST && vals.HOST.value) || net.listen_host || '';
  const portVal = net.port || (vals.PORT && vals.PORT.value) || 8001;
  const hMode = hostMode(hostVal);
  const lanUrls = Array.isArray(net.lan_urls) ? net.lan_urls : [];
  const runningHost = String(net.running_host || '');
  const savedHost = String(hostVal || '');
  const pendingRestart = !!(runningHost && savedHost && runningHost !== savedHost);
  const hostSub = pendingRestart ? '保存后重启生效'
    : hMode === 'lan' ? (lanUrls.length ? '局域网可访问 · ' + lanUrls.length + ' 个地址' : '未检测到局域网 IP')
      : hMode === 'local' ? '仅本机可访问' : '仅监听指定地址';

  const torchVariant = torch.variant || 'none';
  const envVal = !env ? '读取中' : (ready ? '已就绪' : (env.install_running ? '处理中' : '待补装'));
  const envSub = !env ? '检测 Python / PyTorch / GPU'
    : ready ? (torchVariant === 'gpu' ? (torch.cuda ? 'GPU 版 · CUDA 可用' : 'GPU 版 · CUDA 不可用') : (torchVariant === 'cpu' ? 'CPU 版 · 无 GPU 加速' : 'PyTorch 未安装'))
      : (missing.length ? '缺少 ' + missing.length + ' 个依赖' : (env.skipped_install ? '跳过完整安装' : '正在处理环境'));
  const envTone = !env ? '' : (ready ? 'is-ok' : 'is-warn');

  let autoVal = '读取中', autoSub = '登录时自动启动', autoTone = '';
  if (cur.autostart) {
    if (!as.supported) { autoVal = '不支持'; autoSub = '当前环境不支持开机自启'; autoTone = ''; }
    else if (as.registered) { autoVal = '已注册'; autoSub = '登录时自动启动'; autoTone = 'is-ok'; }
    else if (as.enabled) { autoVal = '未注册'; autoSub = '保存后重新注册自启'; autoTone = 'is-warn'; }
    else { autoVal = '已关闭'; autoSub = '可在服务配置中开启'; autoTone = ''; }
  }

  let cloudVal = '仅本地模式', cloudSub = '登录后同步积分与贡献', cloudTone = '';
  if (cloud.logged_in) {
    cloudVal = '已登录';
    const uname = (cloud.user && cloud.user.username) || '云端账号';
    cloudSub = uname + (cloud.auto_sync === false ? ' · 手动同步' : ' · 自动同步');
    cloudTone = 'is-ok';
  }

  const vitals = [
    { tab: 'app', k: '监听地址', v: hostVal ? hostVal + ':' + portVal : '—', s: hostSub, tone: hMode === 'lan' ? 'is-ok' : '', mono: true, title: '查看服务配置' },
    { tab: 'env', k: '运行环境', v: envVal, s: envSub, tone: envTone, title: '查看运行环境' },
    { tab: 'app', k: '开机自启', v: autoVal, s: autoSub, tone: autoTone, title: '查看开机自启设置' },
    { tab: 'account', k: '云端同步', v: cloudVal, s: cloudSub, tone: cloudTone, title: '查看账号与云端' },
  ].map(x => '<button type="button" class="st-vital' + (x.tone ? ' ' + x.tone : '') + '" data-st-tab="' + x.tab + '" title="' + esc(x.title) + '">' +
    '<span class="st-vital-k">' + esc(x.k) + '</span>' +
    '<span class="st-vital-v' + (x.mono ? ' mono' : '') + '">' + esc(x.v) + '</span>' +
    '<span class="st-vital-s">' + esc(x.s) + '</span></button>').join('');

  return '<div class="card st-top-card' + (bootErr ? ' is-error' : '') + '">' +
    '<div class="st-top-id">' +
      '<span class="st-top-logo">' + icon('settings') + '</span>' +
      '<div class="st-top-text">' +
        '<div class="st-top-title"><span>系统设置</span>' + topPill + '</div>' +
        '<div class="st-top-meta">' + esc(metaText) + '</div>' +
      '</div>' +
    '</div>' +
    '<div class="st-vitals" role="group" aria-label="系统状态概览">' + vitals + '</div>' +
    '<div class="st-top-actions">' +
      '<button type="button" class="btn sm" id="stCheckUpdate" title="检查本机模型服务版本更新">' + icon('refresh') + '<span>检查更新</span></button>' +
    '</div></div>';
}

function tabSubHtml(id, s) {
  const cloud = state.cloud || {};
  if (id === 'env') {
    const { env, missing, ready, torch } = heroEnvState(s);
    if (!env) return 'Python · PyTorch · GPU';
    if (!ready) return missing.length ? '缺少 ' + missing.length + ' 个依赖' : '待补装环境';
    return torch.variant === 'gpu' ? '已就绪 · GPU 可用' : '已就绪 · CPU 模式';
  }
  if (id === 'app') {
    const n = Object.keys(s.values || {}).length;
    return n ? '端口、限流与资源 · ' + n + ' 项' : '端口 · 限流 · 资源';
  }
  if (id === 'account') {
    if (cloud.logged_in) return '已登录 · ' + ((cloud.user && cloud.user.username) || '云端账号');
    return '仅本地模式 · 可登录同步';
  }
  const fb = s.feedback || {};
  return fb.locked ? '上报固定开启 · 密码保护' : '异常上报 · 问题反馈 · 密码';
}

function stTabsHtml(s) {
  const cur = state.settingsTab || 'env';
  return ST_TABS.map(t => {
    const active = t.id === cur;
    return '<button type="button" role="tab" aria-selected="' + (active ? 'true' : 'false') + '" class="st-tab' + (active ? ' active' : '') + '" data-st-tab="' + t.id + '">' +
      '<span class="st-tab-ico">' + icon(t.icon) + '</span>' +
      '<span class="st-tab-text"><span class="st-tab-name">' + esc(t.label) + '</span><span class="st-tab-sub">' + esc(tabSubHtml(t.id, s || {})) + '</span></span>' +
      '</button>';
  }).join('');
}

function stSkeletonHtml(hint) {
  return '<div class="st-skel-pane">' +
    '<div class="st-skel-row"><div class="st-skel st-skel-line" style="width:150px;height:15px"></div><div class="st-skel st-skel-line" style="width:84px;height:22px"></div></div>' +
    '<div class="st-skel-cards"><div class="st-skel st-skel-card"></div><div class="st-skel st-skel-card"></div><div class="st-skel st-skel-card"></div></div>' +
    '<div class="st-skel-hint">' + esc(hint || '正在读取设置…') + '</div></div>';
}

function stLoadErrorHtml(err, extra) {
  return '<div class="st-pane st-pane-error"><div class="card st-error-card">' +
    '<span class="st-error-ico">' + icon('info') + '</span>' +
    '<div class="st-error-main"><div class="st-error-title">加载失败</div><div class="st-error-sub">' + esc(err || '未知错误') + '</div>' +
    (extra ? '<div class="st-error-extra">' + esc(extra) + '</div>' : '') + '</div>' +
    '<button type="button" class="btn sm primary" id="stReload">' + icon('refresh') + '<span>重试</span></button></div></div>';
}

function stPathRow(label, value, extra) {
  if (!value) return '';
  return '<div class="st-path-row">' +
    '<span class="st-path-k">' + esc(label) + '</span>' +
    '<code class="st-path-v" title="' + esc(value) + '">' + esc(value) + '</code>' +
    '<button type="button" class="btn sm ghost st-copy-btn" data-st-copy="' + esc(value) + '" title="复制' + esc(label) + '" aria-label="复制' + esc(label) + '">' + icon('copy') + '</button>' +
    (extra ? '<span class="st-path-extra">' + extra + '</span>' : '') + '</div>';
}

/* ---------- 标签 1：运行环境 ---------- */
function envTabHtml(s) {
  if (s._bootError && !s.environment && !s.values) {
    return stLoadErrorHtml(s._bootError, '请确认本机模型服务仍在运行');
  }
  const env = s.environment;
  if (!env) {
    if (s._envError && !s._loading) {
      return stLoadErrorHtml(s._envError, '运行环境检测失败，可稍后重试');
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
  const torchUnset = !(torchVariant === 'gpu' || torchVariant === 'cpu');
  const envInstall = env.install || {};
  const gpuPkg = env.gpuPackage || gpuPkgUi.last || {};
  const gpuPkgRunning = !!gpuPkg.running;
  const skipped = !!env.skipped_install;
  const missingMods = Array.isArray(env.missing) ? env.missing : [];
  const envBusy = !!envInstall.running || !!envInstall.gpu_package_running || !!env.install_running;
  const envOtherBusy = !!envInstall.running;
  const needsRepair = skipped || missingMods.length > 0;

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

  const pf = s.platform || {};
  const pythonVal = env.python || pf.python || '—';
  const pythonSub = env.portable_runtime ? '便携 runtime/ · 不依赖系统 Python' : '使用系统 Python 环境';
  const torchVal = torchVariant === 'gpu' ? 'GPU 版' : torchVariant === 'cpu' ? 'CPU 版' : '未安装';
  let torchSub = '';
  if (tc.version) torchSub = 'torch ' + tc.version;
  if (torchVariant === 'gpu') {
    torchSub += tc.cuda_probing && !tc.cuda ? ' · 正在探测 CUDA…' : (tc.cuda ? ' · CUDA 可用' : ' · CUDA 不可用');
  } else if (torchVariant === 'cpu') {
    torchSub += ' · 无 GPU 加速';
  } else {
    torchSub = '可在右侧补装或切换';
  }

  const memTotal = num(gpu.memory_total_mb);
  const memFree = num(gpu.memory_free_mb);
  const memUsed = gpu.memory_used_mb != null ? num(gpu.memory_used_mb) : Math.max(0, memTotal - memFree);
  const memPct = memTotal > 0 ? Math.max(0, Math.min(100, memUsed / memTotal * 100)) : 0;
  const gb = mb => (num(mb) / 1024).toFixed(1);
  let gpuHtml = '';
  if (gpu.name) {
    const util = Math.max(0, Math.min(100, num(gpu.utilization)));
    gpuHtml = '<div class="st-hw-gpu">' +
      '<div class="st-hw-gpu-top">' +
        '<span class="st-hw-ico gpu">' + icon('gpu') + '</span>' +
        '<div class="st-hw-main"><div class="st-hw-name" title="' + esc(gpu.name) + '">' + esc(gpu.name) + '</div>' +
          '<div class="st-hw-sub">显卡 · CUDA ' + esc(gpu.cuda || '—') + (gpu.driver ? ' · 驱动 ' + esc(gpu.driver) : '') + '</div></div>' +
        '<span class="pill green">GPU 可用</span>' +
      '</div>' +
      '<div class="st-hw-gpu-metrics">' +
        '<div class="st-hw-metric"><span class="k">显存占用</span><div class="st-hw-metric-v"><b>' + gb(memUsed) + ' / ' + gb(memTotal) + ' GB</b><span class="s">可用 ' + gb(Math.max(0, memTotal - memUsed)) + ' GB</span></div>' +
          '<div class="st-mini-bar"><span style="width:' + memPct.toFixed(1) + '%"></span></div></div>' +
        '<div class="st-hw-metric"><span class="k">GPU 利用率</span><div class="st-hw-metric-v"><b>' + util + '%</b><span class="s">当前</span></div>' +
          '<div class="st-mini-bar blue"><span style="width:' + util.toFixed(1) + '%"></span></div></div>' +
        '<div class="st-hw-metric"><span class="k">温度</span><div class="st-hw-metric-v"><b>' + num(gpu.temperature) + '°C</b><span class="s">运行正常</span></div>' +
          '<div class="st-mini-bar warm"><span style="width:' + Math.max(0, Math.min(100, num(gpu.temperature))) + '%"></span></div></div>' +
      '</div></div>';
  } else {
    gpuHtml = '<div class="st-hw-gpu is-none">' +
      '<div class="st-hw-gpu-top"><span class="st-hw-ico gpu">' + icon('gpu') + '</span>' +
        '<div class="st-hw-main"><div class="st-hw-name">未检测到 NVIDIA GPU</div><div class="st-hw-sub">将使用 CPU 推理</div></div>' +
        '<span class="pill">CPU 模式</span></div></div>';
  }

  const miniTiles = '<div class="st-hw-mini-grid">' +
    '<div class="st-hw-mini"><div class="st-hw-mini-head"><span class="st-hw-ico soft">' + icon('cpu') + '</span><span>PyTorch</span></div>' +
      '<b>' + esc(torchVal) + '</b><span class="st-hw-mini-sub" title="' + esc(torchSub) + '">' + esc(torchSub) + '</span></div>' +
    '<div class="st-hw-mini"><div class="st-hw-mini-head"><span class="st-hw-ico soft">' + icon('settings') + '</span><span>Python</span></div>' +
      '<b class="mono">' + esc(pythonVal) + '</b><span class="st-hw-mini-sub" title="' + esc(pythonSub) + '">' + esc(pythonSub) + '</span></div>' +
    '<div class="st-hw-mini"><div class="st-hw-mini-head"><span class="st-hw-ico soft">' + icon('cpu') + '</span><span>处理器</span></div>' +
      '<b>' + (pf.cpu_count ? num(pf.cpu_count) + ' 核' : '—') + '</b><span class="st-hw-mini-sub" title="' + esc(pf.os || '') + '">' + esc(pf.os || '系统信息') + ' · UTF-8 ' + (env.utf8_mode ? '已开启' : '子进程模式') + '</span></div>' +
    '</div>';

  const banners = envBusy ? '<div class="banner info st-inline-banner">' + icon('info') +
    '<span>正在执行环境任务，完成后自动刷新；期间请勿关闭本机服务。</span></div>' : '';

  const repairLabel = needsRepair ? (skipped ? '补装运行环境' : '补装缺失组件') : '校验并修复环境';
  const repairTitle = needsRepair
    ? '补装缺失的 PyTorch / 模型依赖'
    : '重新校验已装组件并补装损坏依赖，已就绪的会跳过';

  const curVariant = torchVariant === 'gpu' || torchVariant === 'cpu' ? torchVariant : '';
  const busyNow = envBusy || !!torchUi.checking;
  const gpuTitle = canGpu ? '切换到 GPU 版 PyTorch（CUDA 12.1，约 2.3 GB 下载）'
    : '本机未检测到可用 NVIDIA GPU（或驱动 CUDA 低于 12.1），无法切换到 GPU 版';
  const cpuTitle = curVariant === 'gpu' ? '切换到 CPU 版 PyTorch（卸载 GPU 版，释放约 2.3 GB）'
    : '使用 CPU 版 PyTorch（无 GPU 加速）';
  const segBtn = (v, label, title) => {
    const active = curVariant === v;
    const disabled = busyNow || (torchUnset ? false : (active ? false : (v === 'gpu' && !canGpu)));
    return '<button type="button" class="torch-seg-btn' + (active ? ' active' : '') + '" data-torch-variant="' + v + '"' +
      (disabled ? ' disabled' : '') + (active ? ' aria-pressed="true"' : ' aria-pressed="false"') +
      ' title="' + esc(active ? ('当前为 ' + label) : title) + '">' +
      '<span class="torch-seg-dot"></span>' + label +
      (active ? '<span class="torch-seg-tag">当前</span>' : '') + '</button>';
  };
  if (torchUi.checkVariant === 'gpu' && !canGpu && torchUi.checkVariant !== curVariant) {
    torchUi.check = null;
    torchUi.checking = false;
    torchUi.checkVariant = '';
  }
  const showCheck = !!(torchUi.check || torchUi.checking) && torchUi.checkVariant && torchUi.checkVariant !== curVariant;
  const torchBtn = '<div class="st-torch-switch" id="torchSeg" title="' +
    esc(envBusy ? '有环境任务正在进行' : '点击另一版本可切换 PyTorch（切换前会先检查设备与环境）') + '">' +
    '<div class="torch-seg" role="group" aria-label="PyTorch 版本切换">' +
      segBtn('cpu', 'CPU 版', cpuTitle) + segBtn('gpu', 'GPU 版', gpuTitle) +
    '</div></div>';

  const aliasLine = (paths.models_alias && paths.models_alias !== 'none')
    ? '子进程访问：' + esc(paths.models_native || '') + '（' + esc(aliasText(paths.models_alias)) + '）' : '';
  const envChecks = [
    { k: '网关连通', v: env.gateway_ok ? '正常' : '异常', ok: !!env.gateway_ok },
    { k: '运行模式', v: skipped ? '跳过完整安装' : '完整安装', ok: !skipped },
    { k: '缺失依赖', v: missingMods.length ? missingMods.length + ' 个' : '0 个', ok: !missingMods.length },
    { k: 'UTF-8 模式', v: env.utf8_mode ? '已开启' : '子进程模式', ok: true },
  ].map(x => '<div class="st-check-item"><span class="st-check-k">' + esc(x.k) + '</span>' +
    '<span class="st-check-v' + (x.ok ? ' ok' : ' warn') + '">' + esc(x.v) + '</span></div>').join('');

  return '<div class="st-pane st-pane-env">' +
    '<div class="st-col st-col-main">' +
      '<div class="st-card st-env-card">' +
        '<div class="st-card-head">' +
          '<div class="st-card-title">' + icon('cpu') + '<span>运行环境</span>' + heroPill + '</div>' +
          '<button type="button" class="btn sm' + (needsRepair ? ' primary' : '') + '" id="envRepair"' + (envBusy ? ' disabled' : '') + ' title="' + esc(repairTitle) + '">' + icon('refresh') + '<span>' + esc(repairLabel) + '</span></button>' +
        '</div>' +
        '<div class="st-card-sub">' + esc(heroSub) + '</div>' +
        banners +
        gpuHtml + miniTiles +
      '</div>' +
      '<div class="st-card st-env-paths">' +
        '<div class="st-card-head">' +
          '<div class="st-card-title">' + icon('folder') + '<span>本机路径</span></div>' +
          '<button type="button" class="btn sm primary" data-nav="install" title="前往安装模型页">' + icon('download') + '<span>安装模型</span>' + icon('arrow') + '</button>' +
        '</div>' +
        '<div class="st-path-list">' +
          stPathRow('模型目录', paths.models || '—') +
          stPathRow('数据目录', paths.data || '') +
          stPathRow('安装日志', env.install_log || '') +
        '</div>' +
        '<div class="st-path-foot">' +
          '<span>中文路径：' + esc(aliasText(paths.root_alias)) + ' · UTF-8 ' + (env.utf8_mode ? '已开启' : '子进程已开启') + '</span>' +
          (aliasLine ? '<span>' + aliasLine + '</span>' : '') +
        '</div>' +
      '</div>' +
    '</div>' +
    '<div class="st-col st-col-side">' +
      '<div class="st-card st-tools">' +
        '<div class="st-card-head">' +
          '<div class="st-card-title">' + icon('settings') + '<span>版本切换与离线包</span></div>' +
        '</div>' +
        '<div class="st-tool-block">' +
          '<div class="st-tool-top">' +
            '<div class="st-tool-text"><div class="st-tool-name">PyTorch 版本</div><div class="st-tool-desc">CPU ↔ GPU，切换前自动检查设备、CUDA、依赖与磁盘；期间模型无法加载</div></div>' +
            torchBtn +
          '</div>' +
          '<div id="torchSwitching" class="st-inline-note hidden">正在切换 PyTorch，可能需要几分钟…</div>' +
          '<div id="torchCheckBox">' + (showCheck ? torchCheckHtml(torchUi.check, !!torchUi.checking, torchUi.checkVariant) : '') + '</div>' +
        '</div>' +
        '<div class="st-tool-block">' +
          '<div class="st-tool-top">' +
            '<div class="st-tool-text"><div class="st-tool-name">离线 GPU 安装包</div><div class="st-tool-desc">不联网，导入本地 zip 或 wheel 目录；用于离线切换 GPU 版</div></div>' +
            '<button type="button" class="btn sm" id="gpuPkgBtn"' + (envOtherBusy ? ' disabled title="其它环境任务进行中"' : '') + ' aria-expanded="' + (gpuPkgUi.open ? 'true' : 'false') + '">' + icon('download') + '<span id="gpuPkgBtnLabel">' + (gpuPkgUi.open ? '收起离线导入' : '导入离线 GPU 包') + '</span></button>' +
          '</div>' +
          '<div id="gpuPkgPanelWrap">' + (gpuPkgUi.open ? gpuPkgPanelHtml(!!gpuPkgRunning) : '') + '</div>' +
          '<div id="gpuPkgStatus">' + gpuPkgStatusHtml(gpuPkgUi.last) + '</div>' +
        '</div>' +
        '<div id="envInstalling" class="st-progress"' + (envBusy ? '' : ' style="display:none"') + '>' +
          (envBusy ? esc((envInstallState.step || '正在处理运行环境') + ' · ' + (envInstallState.percent || 0).toFixed(1) + '%' +
            (envInstallState.detail ? ' · ' + envInstallState.detail : '')) : '') + '</div>' +
        '<div class="st-runtime-strip">' +
          '<div class="st-runtime-item"><span class="k">便携运行时</span><b>' + (env.portable_runtime ? '已启用' : '系统 Python') + '</b></div>' +
          '<div class="st-runtime-item"><span class="k">UTF-8 模式</span><b>' + (env.utf8_mode ? '已开启' : '子进程模式') + '</b></div>' +
          '<div class="st-runtime-item' + (missingMods.length ? ' is-warn' : '') + '"><span class="k">缺失依赖</span><b>' + (missingMods.length ? missingMods.length + ' 个' : '0 个') + '</b></div>' +
        '</div>' +
      '</div>' +
      '<div class="st-card st-env-checks">' +
        '<div class="st-card-head">' +
          '<div class="st-card-title">' + icon('check') + '<span>环境检查</span></div>' +
          '<span class="st-card-meta">' + esc(s.hostname || '') + '</span>' +
        '</div>' +
        '<div class="st-check-grid">' + envChecks + '</div>' +
        '<div class="st-env-actions">' +
          '<button type="button" class="btn sm" data-nav="install">' + icon('download') + '<span>安装模型</span></button>' +
          '<button type="button" class="btn sm ghost" data-nav="logs">' + icon('logs') + '<span>运行日志</span></button>' +
        '</div>' +
        '<div class="st-card-note">修复只补装缺失或损坏的组件，已就绪的会跳过；也可重新运行 <code>start.bat</code> / <code>start.sh</code> 自检。</div>' +
      '</div>' +
    '</div>' +
  '</div>';
}

/* ---------- 标签 2：服务配置 ---------- */
function autoStripHtml(as) {
  if (!as || !Object.keys(as).length) return '';
  const supported = !!as.supported;
  const statePill = !supported ? '<span class="pill">当前环境不支持</span>'
    : as.registered ? '<span class="pill green">已注册</span>'
      : as.enabled ? '<span class="pill orange">未注册</span>' : '<span class="pill">已关闭</span>';
  const detail = as.detail || (supported ? '登录时自动启动服务' : '当前环境不支持开机自启');
  const path = as.path || '';
  return '<div class="st-auto-strip" title="' + esc([detail, path].filter(Boolean).join(' · ')) + '">' +
    '<span class="st-auto-ico">' + icon('refresh') + '</span>' +
    '<div class="st-auto-main"><div class="st-auto-title"><span>开机自启状态</span>' + statePill + '</div>' +
      '<div class="st-auto-sub">' + esc(detail) + '</div></div>' +
    (path ? '<button type="button" class="btn sm ghost st-copy-btn" data-st-copy="' + esc(path) + '" title="复制注册位置" aria-label="复制开机自启注册位置">' + icon('copy') + '</button>' : '') +
    '</div>';
}

function appTabHtml(s) {
  const values = s.values || {};
  if (s._bootError && !Object.keys(values).length) return stLoadErrorHtml(s._bootError);
  if (!Object.keys(values).length) return stSkeletonHtml('正在读取应用设置…');
  const restartBanner = '<div id="stRestart" class="banner warn hidden st-restart-banner">' + icon('info') +
    '<span class="grow">部分设置需重启服务后生效。</span>' +
    (s.launcher_managed
      ? '<button type="button" class="btn sm primary" id="restartService">立即重启服务</button>'
      : '<span class="small">请关闭后重新双击 <code>start.bat</code> / <code>start.sh</code></span>') + '</div>';
  const groups = GROUPS.map(g => {
    const entries = Object.entries(values).filter(([name, meta]) => meta.group === g.id);
    if (!entries.length) return '';
    const fields = entries.map(([name, meta]) => fieldHtml(name, meta, s)).join('');
    return '<section class="st-group">' +
      '<div class="st-group-head">' +
        '<div class="st-group-title">' + icon(g.icon) + '<span>' + esc(g.title) + '</span><span class="st-group-count">' + entries.length + '</span></div>' +
        '<span class="st-group-sub">' + esc(g.sub) + '</span>' +
      '</div>' +
      '<div class="st-grid">' + fields + (g.id === 'basic' ? autoStripHtml(s.autostart || {}) : '') + '</div>' +
      '</section>';
  }).join('');
  return '<div class="st-pane st-pane-app">' +
    '<div class="st-app-scroll">' + restartBanner + groups + '</div>' +
    '<div class="st-savebar">' +
      '<div class="st-dirty-hint" id="stDirtyHint">保存即写入本机 <code>' + esc(s.db_name || 'data/infer.sqlite3') + '</code>，无需编辑环境变量</div>' +
      '<div class="st-save-actions">' +
        '<button type="button" class="btn" id="stResetBoot" disabled title="放弃未保存的修改并恢复当前配置">撤销更改</button>' +
        '<button type="button" class="btn primary" id="saveBoot">保存设置</button>' +
      '</div>' +
    '</div></div>';
}

/* ---------- 标签 3：账号与云端 ---------- */
function fmtBrief(v) {
  if (v === null || v === undefined || v === '') return '—';
  const n = Number(v);
  if (!isFinite(n)) return String(v);
  return String(Math.round(n * 100) / 100);
}

function accountTabHtml(s) {
  const ep = s.endpoint || {};
  const fb = s.feedback || {};
  const pf = s.platform || {};
  if (!s.endpoint && !s.feedback && !s.version) return stSkeletonHtml('正在读取账号与云端信息…');
  const cloud = state.cloud || {};
  const autoSource = ep.source === 'auto' || ep.source === undefined;
  const logged = !!cloud.logged_in;
  const user = cloud.user || {};
  const credits = cloud.credits || {};
  const contrib = cloud.contribution || {};
  const providers = Array.isArray(contrib.providers) ? contrib.providers : [];
  const onlineCount = contrib.online_providers != null ? contrib.online_providers : providers.filter(p => p.status === 'online').length;
  const sharedModels = Array.isArray(contrib.shared_models) ? contrib.shared_models : [];
  const as = s.autostart || {};

  const kpiRow = '<div class="st-kpi-row">' +
    '<div class="st-kpi"><span class="k">可用积分</span><b>' + esc(fmtBrief(credits.balance)) + '</b><span class="s">购买 ' + esc(fmtBrief(credits.purchasedBalance)) + ' · 算力 ' + esc(fmtBrief(credits.earnBalance)) + '</span></div>' +
    '<div class="st-kpi"><span class="k">累计贡献</span><b>' + esc(fmtBrief(contrib.credits)) + '</b><span class="s">已完成 ' + esc(fmtBrief(contrib.done_jobs)) + ' 个任务</span></div>' +
    '<div class="st-kpi"><span class="k">在线节点</span><b>' + esc(String(onlineCount || 0)) + '</b><span class="s">' + (sharedModels.length ? '共享 ' + esc(sharedModels.slice(0, 3).join('、')) : '暂未共享模型') + '</span></div>' +
    '</div>';

  const cloudBody = logged
    ? '<div class="st-account-id">' +
        '<span class="st-account-avatar">' + esc((user.username || 'U').slice(0, 1).toUpperCase()) + '</span>' +
        '<div class="st-account-main"><div class="st-account-name"><span>' + esc(user.username || '云端账号') + '</span>' + (cloud.auto_sync === false ? '<span class="pill">手动同步</span>' : '<span class="pill green">自动同步</span>') + '</div>' +
          '<div class="st-account-email" title="' + esc(user.email || '') + '">' + esc(user.email || '未绑定邮箱') + '</div></div>' +
      '</div>' + kpiRow +
      '<div class="st-account-actions">' +
        '<button type="button" class="btn sm" id="stCloudSync">' + icon('refresh') + '<span>立即同步</span></button>' +
        '<button type="button" class="btn sm primary" data-nav="account">' + icon('account') + '<span>进入账号中心</span>' + icon('arrow') + '</button>' +
      '</div>'
    : '<div class="st-offline-box">' +
        '<span class="st-offline-ico">' + icon('cloud') + '</span>' +
        '<div class="st-offline-title">仅本地模式</div>' +
        '<div class="st-offline-sub">本地推理与接口不受影响；登录云端账号后可自动同步贡献与积分。</div>' +
        '<button type="button" class="btn primary sm" data-global="cloud-login">' + icon('cloud') + '<span>登录云端账号</span></button>' +
      '</div>';

  const cloudCard = '<div class="st-card st-cloud-card">' +
    '<div class="st-card-head">' +
      '<div class="st-card-title">' + icon('account') + '<span>云端账号</span>' + (logged ? '<span class="pill green">已登录</span>' : '<span class="pill orange">仅本地模式</span>') + '</div>' +
      (logged ? '<button type="button" class="btn sm ghost" data-nav="account">账号中心' + icon('arrow') + '</button>' : '') +
    '</div>' +
    cloudBody +
    '</div>';

  const node = providers[0] || null;
  const nodeUsed = node ? num(node.dailyUsed) : 0;
  const nodeLimit = node && node.dailyJobLimit ? num(node.dailyJobLimit) : 0;
  const nodePct = nodeLimit > 0 ? Math.max(0, Math.min(100, nodeUsed / nodeLimit * 100)) : 0;
  const nodeBlock = node
    ? '<div class="st-node-card">' +
        '<div class="st-node-top"><span class="st-node-name">' + esc(node.name || '算力节点') + '</span>' +
          '<span class="pill ' + (node.status === 'online' ? 'green' : '') + '">' + esc(node.status === 'online' ? '在线' : (node.status || '—')) + '</span>' +
          '<button type="button" class="btn sm ghost st-node-manage" data-nav="provider">管理共享' + icon('arrow') + '</button></div>' +
        '<div class="st-node-quota-big"><b>' + nodeUsed + '</b><span>/ ' + (nodeLimit || '—') + ' 今日接单</span></div>' +
        '<div class="st-node-bar"><span style="width:' + nodePct.toFixed(1) + '%"></span></div>' +
        '<div class="st-node-foot"><span>' + (sharedModels.length ? '共享模型：' + esc(sharedModels.join('、')) : '暂未共享模型') + '</span>' +
          '<span>配额使用 ' + nodePct.toFixed(0) + '%</span></div>' +
      '</div>'
    : '<div class="st-node-card is-empty"><span class="st-node-empty-txt">当前账号还没有在线的算力节点</span>' +
        '<button type="button" class="btn sm ghost" data-nav="provider">前往算力共享' + icon('arrow') + '</button></div>';

  const cfgCard = '<div class="st-card st-cloud-cfg">' +
    '<div class="st-card-head">' +
      '<div class="st-card-title">' + icon('cloud') + '<span>云端配置与节点</span></div>' +
      '<span class="pill ' + (autoSource ? 'green' : 'orange') + '">' + (autoSource ? '自动获取' : '本地缓存') + '</span>' +
    '</div>' +
    '<div class="st-cfg-body">' +
      nodeBlock +
      '<div class="st-kv-grid">' +
        '<div class="st-kv-item"><span class="k">配置来源</span><b>' + (autoSource ? '自动获取' : '本地缓存') + '</b></div>' +
        '<div class="st-kv-item"><span class="k">最近更新</span><b class="mono" title="' + esc(ep.updated_at || '') + '">' + esc((ep.updated_at || '—').replace('T', ' ').slice(0, 19)) + '</b></div>' +
        '<div class="st-kv-item"><span class="k">共享模型</span><b>' + (sharedModels.length ? esc(sharedModels.join('、')) : '—') + '</b></div>' +
        '<div class="st-kv-item"><span class="k">节点状态</span><b>' + (node ? esc(node.status === 'online' ? '在线 · 接单可用' : (node.status || '—')) : '—') + '</b></div>' +
      '</div>' +
      (ep.ok === false ? '<div class="st-card-note warn">云端配置暂时不可用，当前使用本地缓存。</div>' : '') +
    '</div>' +
    '</div>';

  const infoRows = [
    ['版本', 'v' + (s.version || '—')],
    ['操作系统', pf.os || '—'],
    ['Python', pf.python || '—'],
    ['处理器', pf.cpu_count ? num(pf.cpu_count) + ' 核' : '—'],
    ['主机名', s.hostname || '—'],
    ['数据库', s.db_name || '—'],
    ['启动方式', s.launcher_managed ? '面板托管' : '手动启动'],
    ['开机自启', as.supported ? (as.registered ? '已注册' : (as.enabled ? '未注册' : '已关闭')) : '不支持'],
  ].map(([k, v]) => '<div class="st-info-item"><span class="k">' + esc(k) + '</span><b title="' + esc(v) + '">' + esc(v) + '</b></div>').join('');
  const infoCard = '<div class="st-card st-sys-info">' +
    '<div class="st-card-head">' +
      '<div class="st-card-title">' + icon('info') + '<span>本机信息</span></div>' +
      '<span class="pill">v' + esc(s.version || '—') + '</span>' +
    '</div>' +
    '<div class="st-info-grid">' + infoRows + '</div>' +
    '</div>';

  const links = [
    ['models', 'models', '模型管理', '加载、常驻与卸载'],
    ['provider', 'provider', '算力共享', '共享接单与并发'],
    ['users', 'users', 'Key 管理', 'API Key 与积分'],
    ['access', 'access', '接入指南', '接口地址与调用示例'],
    ['docs', 'docs', '接口文档', 'OpenAPI 与参数说明'],
    ['logs', 'logs', '运行日志', '排查请求与环境问题'],
  ];
  const linksCard = '<div class="st-card st-quick-card">' +
    '<div class="st-card-head">' +
      '<div class="st-card-title">' + icon('arrow') + '<span>快捷入口</span></div>' +
      '<span class="st-card-meta">常用设置与文档</span>' +
    '</div>' +
    '<div class="st-quick-grid">' + links.map(([page, ico, title, sub]) =>
      '<button type="button" class="st-quick" data-nav="' + page + '">' +
        '<span class="st-quick-ico">' + icon(ico) + '</span>' +
        '<span class="st-quick-text"><b>' + esc(title) + '</b><span>' + esc(sub) + '</span></span>' +
        icon('chevron', 'st-quick-chev') +
      '</button>').join('') + '</div>' +
    '</div>';

  return '<div class="st-pane st-pane-account">' +
    cloudCard + infoCard + cfgCard + linksCard +
  '</div>';
}

/* ---------- 标签 4：反馈与安全 ---------- */
function maintenanceTabHtml(s) {
  const fb = s.feedback || {};
  if (!s.feedback) return stSkeletonHtml('正在读取反馈与安全信息…');
  const devCode = fb.device_code || '—';
  const nodeId = fb.node_id || '';
  const errOn = fb.enabled !== false;
  const presOn = fb.presence_enabled !== false;
  const pending = num(fb.pending);
  const reportCard = '<div class="st-card st-report-card">' +
    '<div class="st-card-head">' +
      '<div class="st-card-title">' + icon('bug') + '<span>自动上报</span>' + (fb.locked === false ? (errOn || presOn ? '<span class="pill green">已开启</span>' : '<span class="pill">已关闭</span>') : '<span class="pill green">默认开启</span>') + '</div>' +
      '<span class="st-card-meta">系统固定开启</span>' +
    '</div>' +
    '<div class="st-lock-list">' +
      '<div class="st-lock-item"><span class="st-lock-ico">' + icon('bug') + '</span>' +
        '<div class="st-lock-main"><div class="st-lock-title">自动上报异常</div><div class="st-lock-sub">报错自动脱敏上报，同一错误只报一次</div></div>' +
        '<span class="pill ' + (errOn ? 'green' : '') + '">' + (errOn ? '已开启' : '已关闭') + '</span></div>' +
      '<div class="st-lock-item"><span class="st-lock-ico">' + icon('cloud') + '</span>' +
        '<div class="st-lock-main"><div class="st-lock-title">匿名存在上报</div><div class="st-lock-sub">仅上报节点在线状态，不含用户数据</div></div>' +
        '<span class="pill ' + (presOn ? 'green' : '') + '">' + (presOn ? '已开启' : '已关闭') + '</span></div>' +
    '</div>' +
    '<div class="st-dev-block">' +
      '<div class="st-dev-row"><span class="st-dev-k">设备码</span><code class="st-dev-code" title="' + esc(devCode) + '">' + esc(devCode) + '</code>' +
        '<button type="button" class="btn sm" id="copyDeviceCode">' + icon('copy') + '<span>复制</span></button></div>' +
      '<div class="st-dev-row"><span class="st-dev-k">节点标识</span><code class="st-dev-code" title="' + esc(nodeId) + '">' + esc(nodeId || '—') + '</code>' +
        (nodeId ? '<button type="button" class="btn sm ghost st-copy-btn" data-st-copy="' + esc(nodeId) + '" title="复制节点标识" aria-label="复制节点标识">' + icon('copy') + '</button>' : '') + '</div>' +
      '<div class="st-dev-row"><span class="st-dev-k">待发送</span><span class="st-pending' + (pending > 0 ? ' is-warn' : '') + '">' + pending + ' 条</span></div>' +
    '</div>' +
    '</div>';

  const pwdCard = '<div class="st-card st-pwd-card">' +
    '<div class="st-card-head">' +
      '<div class="st-card-title">' + icon('lock') + '<span>管理后台密码</span></div>' +
      '<button type="button" class="btn sm" id="changeAdminPwd">' + icon('lock') + '<span>修改密码</span></button>' +
    '</div>' +
    '<div class="st-pwd-body">' +
      '<span class="st-pwd-ico">' + icon('lock') + '</span>' +
      '<div class="st-pwd-text"><div class="st-pwd-title">保护本机管理后台</div>' +
      '<div class="st-pwd-sub">修改后旧会话立即失效，其它标签页需重新输入新密码。</div></div>' +
    '</div>' +
    '</div>';

  const rt = s.runtime || {};
  const vals = s.values || {};
  const hasCfg = Object.keys(vals).length > 0;
  const valOf = (k, fb) => (vals[k] && vals[k].value !== undefined) ? vals[k].value : fb;
  const apiKeyOn = rt.api_key_required !== false;
  const docsPublic = !!valOf('PUBLIC_DOCS', false);
  const healthPublic = !!valOf('PUBLIC_HEALTH_DETAIL', false);
  const rateMin = hasCfg ? valOf('KEY_RATE_PER_MIN', 600) : '—';
  const maxConc = hasCfg ? valOf('KEY_MAX_CONCURRENT', 4) : '—';
  const accessItems = [
    { k: '强制 API Key', v: rt.api_key_required === undefined && !hasCfg ? '—' : (apiKeyOn ? '已开启' : '已关闭'), ok: rt.api_key_required === undefined && !hasCfg ? null : apiKeyOn },
    { k: '公开 OpenAPI 文档', v: !hasCfg ? '—' : (docsPublic ? '已公开' : '已关闭'), ok: !hasCfg ? null : !docsPublic },
    { k: '公开健康详情', v: !hasCfg ? '—' : (healthPublic ? '已公开' : '已关闭'), ok: !hasCfg ? null : !healthPublic },
    { k: 'Key 限速 / 并发', v: hasCfg ? rateMin + '/分 · ' + maxConc + ' 并发' : '—', ok: null },
  ].map(x => '<div class="st-check-item"><span class="st-check-k">' + esc(x.k) + '</span>' +
    '<span class="st-check-v' + (x.ok === true ? ' ok' : (x.ok === false ? ' warn' : '')) + '">' + esc(x.v) + '</span></div>').join('');
  const accessCard = '<div class="st-card st-access-card">' +
    '<div class="st-card-head">' +
      '<div class="st-card-title">' + icon('shield') + '<span>访问保护</span></div>' +
      '<button type="button" class="btn sm ghost" data-st-tab="app">服务配置' + icon('arrow') + '</button>' +
    '</div>' +
    '<div class="st-check-grid st-access-grid">' + accessItems + '</div>' +
    '</div>';

  const feedbackCard = '<div class="st-card st-feedback-card">' +
    '<div class="st-card-head">' +
      '<div class="st-card-title">' + icon('info') + '<span>问题反馈</span></div>' +
      '<span class="st-card-meta">附带脱敏环境信息</span>' +
    '</div>' +
    '<div class="st-fb-body">' +
      '<label class="st-fb-label" for="fbMessage">问题描述</label>' +
      '<textarea id="fbMessage" rows="4" placeholder="描述遇到的问题或建议…"></textarea>' +
      '<div class="st-fb-foot">' +
        '<span class="st-fb-hint">提交时会附带脱敏后的运行环境与最近错误日志</span>' +
        '<button type="button" class="btn primary sm" id="fbSend">' + icon('arrow') + '<span>提交反馈</span></button>' +
      '</div>' +
    '</div>' +
    '</div>';

  return '<div class="st-pane st-pane-maint">' +
    '<div class="st-col">' + reportCard + accessCard + pwdCard + '</div>' +
    '<div class="st-col">' + feedbackCard + '</div>' +
    '</div>';
}

/* ---------- 渲染入口 ---------- */
export function paint(data, force = false) {
  ensureShell();
  const s = data || {};
  if (!ST_TABS.some(t => t.id === state.settingsTab)) state.settingsTab = 'env';
  const heroEl = $('#stHero');
  if (heroEl) {
    const html = heroHtml(s);
    const sig = hashStr(html);
    if (heroEl.dataset.sig !== sig) { heroEl.innerHTML = html; heroEl.dataset.sig = sig; }
  }
  const tabsEl = $('#stTabs');
  if (tabsEl) {
    const html = '<div class="st-tabs" role="tablist" aria-label="系统设置分类">' + stTabsHtml(s) + '</div>';
    const sig = hashStr(html);
    if (tabsEl.dataset.sig !== sig) { tabsEl.innerHTML = html; tabsEl.dataset.sig = sig; }
  }
  let bodyHtml = '';
  if (state.settingsTab === 'app') bodyHtml = appTabHtml(s);
  else if (state.settingsTab === 'account') bodyHtml = accountTabHtml(s);
  else if (state.settingsTab === 'maintenance') bodyHtml = maintenanceTabHtml(s);
  else bodyHtml = envTabHtml(s);
  const bodyEl = $('#stBody');
  if (bodyEl) {
    bodyEl.className = 'st-body st-body-' + state.settingsTab;
    const active = document.activeElement;
    const editing = !force && active && active !== document.body && bodyEl.contains(active) &&
      ['INPUT', 'SELECT', 'TEXTAREA'].includes(active.tagName);
    // 按标签分别记录签名：切回某标签时正文可能没变，但 DOM 已被其它标签覆盖
    const sig = state.settingsTab + '|' + hashStr(bodyHtml);
    if ((bodyEl.dataset.sig !== sig || force) && !editing) {
      bodyEl.innerHTML = bodyHtml;
      bodyEl.dataset.sig = sig;
      if (state.settingsTab === 'app') applyAppDraft();
    }
  }
  // 这些区块由内部签名控制局部重绘，正文重绘后必须清掉旧签名
  releaseSkeleton();
  // 跨页定位：接口文档/概览的「接口设置」跳转过来后滚动到 HOST 字段并高亮
  if (state.settingsTab === 'app' && state.settingsFocus) {
    const key = String(state.settingsFocus).replace(/[^A-Za-z0-9_]/g, '');
    const target = key ? document.querySelector('#stBody [data-field="' + key + '"]') : null;
    if (target) {
      state.settingsFocus = '';
      document.querySelectorAll('#stBody .is-focus').forEach(el => el.classList.remove('is-focus'));
      target.classList.add('is-focus');
      if (typeof target.scrollIntoView === 'function') target.scrollIntoView({ block: 'center', behavior: 'smooth' });
      const inp = target.querySelector('input[data-boot]');
      if (inp && typeof inp.focus === 'function') { try { inp.focus({ preventScroll: true }); } catch (e) { /* 忽略 */ } }
      setTimeout(() => target.classList.remove('is-focus'), 2800);
    }
  }
  if (state.settingsTab === 'app') updateDirtyUi();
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
  const envInstall = (s.environment || {}).install || {};
  if (envInstall.running) pollEnvInstall();
}
