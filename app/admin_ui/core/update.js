/* 版本更新检查、一键更新、终止、回退与残留清理：与 App 共用 endpoint.json 的 release 段 */
import { $, esc, icon, openModal, closeModal } from './util.js';
import { api } from './api.js';

const DISMISS_KEY = 'rs_admin_update_dismissed';
let shownThisSession = false;
let updating = false;

export function notifyNative(info) {
  try {
    const payload = JSON.stringify({ type: 'APP_UPDATE_AVAILABLE', source: 'retrosyn-admin', data: info });
    if (window.ReactNativeWebView && window.ReactNativeWebView.postMessage) window.ReactNativeWebView.postMessage(payload);
    else if (window.RetroSynApp && window.RetroSynApp.postMessage) window.RetroSynApp.postMessage(payload);
    else if (window.AndroidBridge && window.AndroidBridge.onUpdateAvailable) window.AndroidBridge.onUpdateAvailable(payload);
    else if (window.parent && window.parent !== window) window.parent.postMessage({ type: 'APP_UPDATE_AVAILABLE', source: 'retrosyn-admin', data: info }, '*');
  } catch (e) {
    console.warn('更新事件通知失败', e);
  }
}

function renderProgress(state) {
  const box = $('#upProgress');
  if (!box) return;
  const pct = Math.max(0, Math.min(100, Number(state.progress || 0)));
  const step = Math.min(100, Math.ceil(pct / 10) * 10);
  const label = { downloading: '下载更新包', applying: '备份并替换文件', applied: '更新完成', cancelled: '已终止更新', rolled_back: '已回退版本' }[state.status] || state.status;
  box.innerHTML = '<div class="banner ' + (state.status === 'failed' ? 'err' : 'info') + '">' +
    icon('info') + '<span>' + esc(state.message || label) + '</span></div>' +
    '<div class="bar-track"><div class="bar-fill p' + step + '"></div></div>' +
    '<div class="small muted">' + esc(label) + ' · ' + pct + '%</div>' +
    (updating && state.can_cancel ? '<div style="margin-top:10px"><button class="btn danger" id="upCancel">终止更新并清理残留</button></div>' : '');
  const cancel = $('#upCancel');
  if (cancel) cancel.addEventListener('click', cancelApply);
}

function extraFooter(state) {
  const rollback = state.has_backup
    ? '<button class="btn" id="upRollback">回退到上一版本</button>'
    : '';
  const cleanup = (state.residual_files || []).length
    ? '<button class="btn" id="upCleanup">清理残留</button>'
    : '';
  return rollback + cleanup;
}

function bindFooterTools(state) {
  const rb = $('#upRollback');
  if (rb) rb.addEventListener('click', async () => {
    rb.disabled = true;
    try {
      const out = await api('/admin/api/update/rollback', { method: 'POST', body: {} });
      renderProgress({ status: out.ok ? 'rolled_back' : 'failed', message: out.ok ? '已回退到更新前版本，若未自动重启请重新运行 start.bat' : (out.reason || '回退失败') });
      const foot = $('#upFoot');
      if (foot) foot.innerHTML = '<button class="btn primary" data-modal-close>完成</button>';
    } catch (e) {
      rb.disabled = false;
    }
  });
  const cl = $('#upCleanup');
  if (cl) cl.addEventListener('click', async () => {
    cl.disabled = true;
    try {
      const out = await api('/admin/api/update/cleanup', { method: 'POST', body: {} });
      renderProgress({ status: 'info', message: '已清理残留文件：' + ((out.removed || []).join(', ') || '无') });
      cl.style.display = 'none';
    } catch (e) {
      cl.disabled = false;
    }
  });
}

async function pollUpdate() {
  let ticks = 0;
  while (updating && ticks < 600) {
    ticks++;
    await new Promise(r => setTimeout(r, 1200));
    let st;
    try { st = await api('/admin/api/update/status'); } catch (e) { continue; }
    renderProgress(st);
    if (st.status === 'applied') {
      updating = false;
      const foot = $('#upFoot');
      if (foot) foot.innerHTML = st.launcher_managed
        ? '<button class="btn primary" data-modal-close>正在重启…</button>'
        : '<button class="btn primary" data-modal-close>已完成</button>';
      if (st.launcher_managed) setTimeout(() => location.reload(), 2500);
      return;
    }
    if (st.status === 'failed' || st.status === 'cancelled') {
      updating = false;
      const foot = $('#upFoot');
      if (foot) foot.innerHTML = '<button class="btn" data-modal-close>关闭</button>' + extraFooter(st);
      bindFooterTools(st);
      return;
    }
  }
  updating = false;
}

async function cancelApply() {
  try {
    await api('/admin/api/update/cancel', { method: 'POST', body: {} });
    updating = false;
    const st = await api('/admin/api/update/status');
    renderProgress(st);
    const foot = $('#upFoot');
    if (foot) foot.innerHTML = '<button class="btn primary" data-modal-close>完成</button>' + extraFooter(st);
    bindFooterTools(st);
  } catch (e) {
    console.warn('终止更新失败', e);
  }
}

async function startApply() {
  if (updating) return;
  updating = true;
  const btn = $('#upApply');
  if (btn) btn.disabled = true;
  const foot = $('#upFoot');
  if (foot) foot.innerHTML = '<button class="btn" data-modal-close>后台进行中</button>';
  try {
    const out = await api('/admin/api/update/apply', { method: 'POST', body: {} });
    if (!out.ok) {
      updating = false;
      renderProgress({ status: 'failed', message: out.reason || '无法启动更新' });
      if (foot) foot.innerHTML = '<button class="btn" data-modal-close>关闭</button>' + extraFooter(out.state || {});
      bindFooterTools(out.state || {});
      return;
    }
    renderProgress(out.state || { status: 'downloading', progress: 1, message: '已开始下载更新', can_cancel: true });
    pollUpdate();
  } catch (e) {
    updating = false;
    renderProgress({ status: 'failed', message: e.message || '启动更新失败' });
    if (foot) foot.innerHTML = '<button class="btn" data-modal-close>关闭</button>';
  }
}

export function showUpdateModal(info) {
  const notes = info.notes ? '<div class="card"><div class="card-title">更新说明</div><pre class="docspre">' + esc(info.notes) + '</pre></div>' : '';
  const auto = info.can_auto_update && info.download_url;
  const primary = auto
    ? '<button class="btn primary" id="upApply">立即更新</button>'
    : (info.download_url
      ? '<a class="btn primary" href="' + esc(info.download_url) + '" target="_blank" rel="noopener">前往下载更新</a>'
      : '<button class="btn primary" data-modal-close>知道了</button>');
  const foot = (info.force ? '' : '<button class="btn" id="upDismiss">忽略此版本</button>') +
    '<button class="btn" data-modal-close>稍后</button>' + extraFooter(info);
  openModal('发现新版本 · v' + esc(info.latest),
    '<div class="banner info">' + icon('info') + '<span>当前版本 v' + esc(info.current) +
    (info.force ? '，此版本为强制更新' : '') + (info.published_at ? ' · 发布于 ' + esc(info.published_at) : '') + '</span></div>' +
    notes +
    (Array.isArray(info.mirrors) && info.mirrors.length > 1
      ? '<div class="small muted">更新包下载支持国内加速源（' + info.mirrors.length + ' 个候选地址，逐个自动回退）</div>'
      : '') +
    '<div id="upProgress"></div>',
    '<span id="upFoot">' + primary + foot + '</span>');
  const apply = $('#upApply');
  if (apply) apply.addEventListener('click', startApply);
  const dismiss = $('#upDismiss');
  if (dismiss) dismiss.addEventListener('click', () => {
    localStorage.setItem(DISMISS_KEY, info.latest);
    const btn = $('#btnUpdate');
    if (btn) btn.classList.add('hidden');
    closeModal();
  });
  bindFooterTools(info);
}

export async function checkUpdate(force = false) {
  const btn = $('#btnUpdate');
  try {
    const info = await api('/admin/api/update/check' + (force ? '?force=1' : ''));
    return applyInfo(info, force);
  } catch (e) {
    console.warn('版本检查失败', e);
    return null;
  }
}

// 统一处理「是否有新版」：更新顶栏按钮、原生事件、首次弹窗
function applyInfo(info, force) {
  const btn = $('#btnUpdate');
  if (!info || !info.update_available) {
    if (btn) btn.classList.add('hidden');
    return info;
  }
  notifyNative(info);
  const dismissed = localStorage.getItem(DISMISS_KEY) === info.latest;
  if (btn && !dismissed) {
    btn.classList.remove('hidden');
    btn.textContent = '新版 ' + info.latest + (info.force ? ' · 必更' : '');
  }
  if (!force && !dismissed && !shownThisSession) {
    shownThisSession = true;
    showUpdateModal(info);
  }
  return info;
}

let notifyTimer = null;
// 后台定时检查的轻量轮询：服务端发现新版本 → 免刷新自动弹出更新提示（只提示，不自动安装）
export function startUpdateNotify() {
  if (notifyTimer) return;
  const tick = async () => {
    try {
      const st = await api('/admin/api/update/notify');
      if (st && st.update_available) {
        const info = await api('/admin/api/update/check');
        if (info && info.update_available) applyInfo(info, false);
      }
    } catch (e) { /* 静默：轮询失败不影响使用 */ }
  };
  notifyTimer = setInterval(tick, 60 * 1000);
  tick();
}
