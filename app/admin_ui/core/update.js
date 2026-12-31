/* 版本更新检查、一键更新、终止、回退与残留清理：与 App 共用 endpoint.json 的 release 段 */
import { $, esc, icon, openModal, closeModal, toast } from './util.js';
import { api } from './api.js';

const DISMISS_KEY = 'rs_admin_update_dismissed';
const NOTICE_STACK_BELOW = 880; // 与 core/state.js / admin.css 的提醒条单列阈值一致（主区宽度 < 880px 切单列）
let shownThisSession = false;
let updating = false;
let lastNoticeKey = '';
let lastNoticeInfo = null;
let noticeCollapsed = false; // 更新进行中用户手动收起横幅进度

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

function oneLine(text, max = 90) {
  const s = String(text || '').replace(/\s+/g, ' ').trim();
  return s.length > max ? s.slice(0, max - 1) + '…' : s;
}

/* ---------- 醒目更新提示（顶栏下方横幅 + 顶栏高亮按钮 + 侧栏版本角标） ---------- */
function syncUpdateNoticeLayout() {
  const el = $('#updateNotice');
  if (!el) return;
  const box = el.parentElement || $('.main');
  const w = box ? box.clientWidth : window.innerWidth;
  const stacked = w < NOTICE_STACK_BELOW;
  if (el.classList.contains('is-stacked') !== stacked) el.classList.toggle('is-stacked', stacked);
}
let updateNoticeLayoutBound = false;
function bindUpdateNoticeLayout() {
  if (updateNoticeLayoutBound) return;
  updateNoticeLayoutBound = true;
  window.addEventListener('resize', syncUpdateNoticeLayout);
  const el = $('#updateNotice');
  const box = el && el.parentElement;
  if (box && typeof ResizeObserver === 'function') {
    try { new ResizeObserver(syncUpdateNoticeLayout).observe(box); } catch (e) { /* 忽略：退回 resize 监听 */ }
  }
}

function hideUpdateNotice() {
  const el = $('#updateNotice');
  if (!el) return;
  el.classList.add('hidden');
  el.innerHTML = '';
  el.dataset.sig = '';
  lastNoticeKey = '';
  noticeCollapsed = false;
  syncBrandBadge(false);
}

function syncBrandBadge(on, version) {
  const badge = $('#brandNew');
  if (badge) badge.classList.toggle('hidden', !on);
  const ver = $('#brandVersion');
  if (ver) ver.classList.toggle('has-new', !!on);
  const btn = $('#btnUpdate');
  if (btn) {
    btn.classList.toggle('is-new', !!on);
    btn.classList.remove('is-busy');
    if (on) {
      btn.title = '发现新版本 v' + (version || '') + '，点击立即查看并更新';
      btn.innerHTML = icon('download') + '<span>新版 ' + esc(version || '') + '</span>';
    } else {
      btn.title = '检查版本更新';
      btn.innerHTML = icon('refresh') + '<span>检查更新</span>';
    }
  }
}

/* 渲染横幅：未在更新时显示「发现新版本 vX.Y.Z · 更新说明 · [立即更新][查看详情][忽略][关闭]」；
 * 更新中/结束状态把进度条直接画在横幅里（弹窗关掉也能看到进度与终止）。 */
function renderUpdateNotice(info) {
  const el = $('#updateNotice');
  if (!el || !info) return;
  if (updating || info._state) {
    renderNoticeProgress(info._state || { status: 'downloading', progress: 1, message: '已开始下载更新', can_cancel: true });
    el.classList.remove('hidden');
    return;
  }
  const key = [info.latest, info.force ? 'f' : '', localStorage.getItem(DISMISS_KEY) || ''].join('|');
  if (lastNoticeKey === key && el.dataset.sig === key && !el.classList.contains('hidden')) return;
  lastNoticeKey = key;
  el.dataset.sig = key;
  const dismissed = localStorage.getItem(DISMISS_KEY) === info.latest;
  const notes = oneLine(info.notes, 90);
  const force = !!info.force;
  if (dismissed && !force) {
    // 已「忽略此版本」：不再常驻横幅，只保留顶栏按钮与侧栏角标的低干扰入口
    el.classList.add('hidden');
    el.innerHTML = '';
    return;
  }
  const auto = info.can_auto_update && info.download_url;
  const primary = auto
    ? '<button class="btn sm primary up-cta" data-up="apply">' + icon('download') + '<span>' + (force ? '立即更新（必须）' : '立即更新') + '</span></button>'
    : (info.download_url
      ? '<a class="btn sm primary up-cta" href="' + esc(info.download_url) + '" target="_blank" rel="noopener">' + icon('download') + '<span>前往下载更新</span></a>'
      : '');
  el.innerHTML =
    '<div class="up-notice-ico">' + icon('download') + '</div>' +
    '<div class="up-notice-text">' +
      '<div class="up-notice-title">' +
        '<b>发现新版本 v' + esc(info.latest) + '</b>' +
        '<span class="up-tag">当前 v' + esc(info.current || '—') + '</span>' +
        (force ? '<span class="up-tag force">强制更新</span>' : '') +
        (info.published_at ? '<span class="up-tag subtle">' + esc(info.published_at) + '</span>' : '') +
      '</div>' +
      (notes ? '<div class="up-notice-desc">' + esc(notes) + '</div>' : '') +
    '</div>' +
    '<div class="up-notice-actions">' + primary +
      '<button class="btn sm" data-up="detail">查看详情</button>' +
      (force ? '' : '<button class="btn sm ghost" data-up="ignore" data-tip="同版本不再弹出提醒">忽略此版本</button>') +
    '</div>' +
    (force ? '' : '<button class="up-notice-close" data-up="close" title="关闭提醒" aria-label="关闭更新提醒">' + icon('close') + '</button>');
  el.classList.remove('hidden');
  syncUpdateNoticeLayout();
}

/* 更新进行中/结束时的横幅内容（进度条 + 终止/回退/完成按钮） */
function renderNoticeProgress(state) {
  const el = $('#updateNotice');
  if (!el) return;
  if (noticeCollapsed && updating) return;
  if (!state || state.status === 'idle' || el.classList.contains('hidden')) {
    if (el.classList.contains('hidden') && !updating && state && state.status && state.status !== 'idle' && lastNoticeInfo) {
      // 横幅已被忽略/收起时，不因旧状态重新弹出
      return;
    }
    // 弹窗内进度仍由 #upProgress 渲染；横幅在关闭后回到待更新提示
    const info = lastNoticeInfo;
    if (!updating && info) {
      el.dataset.sig = '';
      lastNoticeKey = '';
      renderUpdateNotice(info);
    }
    return;
  }
  const pct = Math.max(0, Math.min(100, Number(state.progress || 0)));
  const step = Math.min(100, Math.ceil(pct / 10) * 10);
  const label = { downloading: '下载更新包', applying: '备份并替换文件', applied: '更新完成', cancelled: '已终止更新', rolled_back: '已回退版本', failed: '更新失败' }[state.status] || state.status || '更新中';
  const kind = state.status === 'failed' ? ' failed' : (state.status === 'applied' ? ' done' : '');
  const actions = state.status === 'failed' || state.status === 'cancelled'
    ? '<button class="btn sm" data-up="detail">查看详情</button>' + (state.has_backup ? '<button class="btn sm" data-up="rollback">回退到上一版本</button>' : '')
    : (state.status === 'applied'
      ? '<button class="btn sm" data-up="reload">刷新页面</button>'
      : (state.can_cancel ? '<button class="btn sm danger" data-up="cancel">终止更新</button>' : ''));
  el.innerHTML =
    '<div class="up-notice-ico">' + icon(state.status === 'failed' ? 'info' : 'download') + '</div>' +
    '<div class="up-notice-text up-notice-prog' + kind + '">' +
      '<div class="up-notice-title"><b>' + esc(label) + ' · v' + esc(state.version || (lastNoticeInfo && lastNoticeInfo.latest) || '') + '</b>' +
        '<span class="up-tag subtle">' + pct + '%</span></div>' +
      '<div class="bar-track up-notice-bar"><div class="bar-fill p' + step + '"></div></div>' +
      '<div class="up-notice-desc">' + esc(state.message || label) + '</div>' +
    '</div>' +
    '<div class="up-notice-actions">' + actions + '</div>' +
    (state.status === 'applied' || state.status === 'failed' || state.status === 'cancelled' ? '' :
      '<button class="up-notice-close" data-up="close" title="收起进度（更新仍在后台继续）" aria-label="收起进度">' + icon('close') + '</button>');
  el.classList.remove('hidden');
  syncUpdateNoticeLayout();
}
async function noticeAction(act, el) {
  const info = lastNoticeInfo;
  if (act === 'apply') {
    // 横幅「立即更新」：打开更新弹窗的同时立即开始后台更新（弹窗展示更新说明与进度）
    if (!info) return;
    showUpdateModal(info);
    startApply();
    return;
  }
  if (act === 'detail') {
    if (info) showUpdateModal(info);
    return;
  }
  if (act === 'ignore') {
    if (!info) return;
    localStorage.setItem(DISMISS_KEY, info.latest);
    hideUpdateNotice();
    const btn = $('#btnUpdate');
    if (btn) btn.classList.add('hidden');
    toast('已忽略 v' + info.latest + '，仍可通过顶栏「检查更新」查看', 'ok');
    return;
  }
  if (act === 'close') {
    if (updating) {
      // 收起进度条展示（更新仍在后台进行），恢复为顶栏「正在更新…」按钮
      noticeCollapsed = true;
      const box = $('#updateNotice');
      if (box) { box.classList.add('hidden'); box.innerHTML = ''; box.dataset.sig = ''; }
      lastNoticeKey = '';
      const btn = $('#btnUpdate');
      if (btn) { btn.classList.remove('hidden'); btn.classList.add('is-busy'); btn.title = '正在后台更新，点击查看进度'; }
      return;
    }
    if (info) {
      // 关闭提醒：视为忽略该版本（与弹窗「忽略此版本」一致，同版本不再打扰）
      localStorage.setItem(DISMISS_KEY, info.latest);
      hideUpdateNotice();
      const btn = $('#btnUpdate');
      if (btn) btn.classList.remove('hidden');
      if (btn) btn.classList.remove('is-new');
      syncBrandBadge(false);
    }
    return;
  }
  if (act === 'cancel') {
    cancelApply();
    return;
  }
  if (act === 'rollback') {
    const btn = el && el.closest('[data-up]');
    if (btn) btn.disabled = true;
    try {
      const out = await api('/admin/api/update/rollback', { method: 'POST', body: {} });
      renderNoticeProgress({ status: out.ok ? 'rolled_back' : 'failed', message: out.ok ? '已回退到更新前版本，若未自动重启请重新运行 start.bat' : (out.reason || '回退失败') });
    } catch (e) {
      if (btn) btn.disabled = false;
    }
    return;
  }
  if (act === 'reload') {
    location.reload();
  }
}

/* 绑定横幅与顶栏按钮的点击（事件委托，挂一次） */
let noticeBound = false;
export function bindUpdateNotice() {
  if (noticeBound) return;
  noticeBound = true;
  document.addEventListener('click', e => {
    const t = e.target.closest('#updateNotice [data-up]');
    if (t && $('#updateNotice') && $('#updateNotice').contains(t)) {
      e.preventDefault();
      noticeAction(t.getAttribute('data-up'), t);
    }
  });
}

function renderProgress(state) {
  const box = $('#upProgress');
  if (box) {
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
      const st = { status: out.ok ? 'rolled_back' : 'failed', message: out.ok ? '已回退到更新前版本，若未自动重启请重新运行 start.bat' : (out.reason || '回退失败') };
      renderProgress(st);
      renderNoticeProgress(st);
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

async function pollUpdate(opts) {
  const modalOpen = !!(opts && opts.modalOpen);
  let ticks = 0;
  while (updating && ticks < 600) {
    ticks++;
    await new Promise(r => setTimeout(r, 1200));
    let st;
    try { st = await api('/admin/api/update/status'); } catch (e) { continue; }
    if (st && (!st.status || st.status === 'idle')) {
      if (ticks >= 3) { updating = false; break; }
      continue;
    }
    if (st && st.status !== 'idle') {
      if (modalOpen) renderProgress(st);
      if (!noticeCollapsed) {
        const box = $('#updateNotice');
        if (box) box.classList.remove('hidden');
        renderNoticeProgress(st);
      }
    }
    if (st.status === 'applied') {
      updating = false;
      if (modalOpen) {
        const foot = $('#upFoot');
        if (foot) foot.innerHTML = st.launcher_managed
          ? '<button class="btn primary" data-modal-close>正在重启…</button>'
          : '<button class="btn primary" data-modal-close>已完成</button>';
      }
      renderNoticeProgress(st);
      if (st.launcher_managed) setTimeout(() => location.reload(), 2500);
      return;
    }
    if (st.status === 'failed' || st.status === 'cancelled') {
      updating = false;
      if (modalOpen) {
        const foot = $('#upFoot');
        if (foot) foot.innerHTML = '<button class="btn" data-modal-close>关闭</button>' + extraFooter(st);
        bindFooterTools(st);
      }
      renderNoticeProgress(st);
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
    const modalOpen = !$('#modal').classList.contains('hidden');
    if (modalOpen) {
      renderProgress(st);
      const foot = $('#upFoot');
      if (foot) foot.innerHTML = '<button class="btn primary" data-modal-close>完成</button>' + extraFooter(st);
      bindFooterTools(st);
    }
    renderNoticeProgress(st);
  } catch (e) {
    console.warn('终止更新失败', e);
  }
}

async function startApply() {
  if (updating) return;
  updating = true;
  noticeCollapsed = false;
  const modalOpen = !$('#modal').classList.contains('hidden');
  const btn = $('#upApply');
  if (btn) btn.disabled = true;
  const foot = $('#upFoot');
  if (foot) foot.innerHTML = '<button class="btn" data-modal-close>后台进行中</button>';
  try {
    const out = await api('/admin/api/update/apply', { method: 'POST', body: {} });
    if (!out.ok) {
      updating = false;
      const st = { status: 'failed', message: out.reason || '无法启动更新', ...(out.state || {}) };
      renderProgress(st);
      renderNoticeProgress(st);
      if (foot) foot.innerHTML = '<button class="btn" data-modal-close>关闭</button>' + extraFooter(out.state || {});
      bindFooterTools(out.state || {});
      return;
    }
    const st = out.state || { status: 'downloading', progress: 1, message: '已开始下载更新', can_cancel: true };
    renderProgress(st);
    renderNoticeProgress(st);
    pollUpdate({ modalOpen });
  } catch (e) {
    updating = false;
    const st = { status: 'failed', message: e.message || '启动更新失败' };
    renderProgress(st);
    renderNoticeProgress(st);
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
    hideUpdateNotice();
    closeModal();
  });
  bindFooterTools(info);
}

export async function checkUpdate(force = false) {
  try {
    const info = await api('/admin/api/update/check' + (force ? '?force=1' : ''));
    return applyInfo(info, force);
  } catch (e) {
    console.warn('版本检查失败', e);
    return null;
  }
}

// 统一处理「是否有新版」：更新顶栏按钮、顶栏下方醒目横幅、侧栏角标、原生事件、首次弹窗
function applyInfo(info, force) {
  const btn = $('#btnUpdate');
  if (!info || !info.update_available) {
    if (btn) { btn.classList.add('hidden'); btn.classList.remove('is-new'); }
    hideUpdateNotice();
    syncBrandBadge(false);
    return info;
  }
  lastNoticeInfo = info;
  if (updating) return info; // 更新进行中：不打扰横幅/按钮的进度状态
  notifyNative(info);
  const dismissed = localStorage.getItem(DISMISS_KEY) === info.latest;
  const forceUp = !!info.force;
  if (btn) {
    if (!dismissed || forceUp) {
      btn.classList.remove('hidden');
      btn.classList.add('is-new');
    } else {
      btn.classList.add('hidden');
      btn.classList.remove('is-new');
    }
  }
  syncBrandBadge(!dismissed || forceUp, info.latest);
  bindUpdateNoticeLayout();
  // 醒目横幅：有新版且未被忽略（强制更新始终显示）
  if (!dismissed || forceUp) {
    renderUpdateNotice(info);
  } else {
    hideUpdateNotice();
  }
  if (!force && !dismissed && !shownThisSession) {
    shownThisSession = true;
    showUpdateModal(info);
  }
  return info;
}

let notifyTimer = null;
// 后台定时检查的轻量轮询：服务端发现新版本 → 免刷新自动显示横幅/弹窗（只提示，不自动安装）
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

// 供 app.js 在 boot 后初始化横幅按钮与样式（banner 内容由 renderUpdateNotice 生成）
export function initUpdateNotice() {
  bindUpdateNotice();
  bindUpdateNoticeLayout();
  syncUpdateNoticeLayout();
}

// 内部导出便于调试/测试
export const __updateInternals = { startApply, cancelApply, renderNoticeProgress, renderUpdateNotice, noticeAction };
