/* 版本更新检查、醒目更新提示、独立更新页与一键更新/终止/回退/残留清理：与 App 共用 endpoint.json 的 release 段 */
import { $, esc, icon, fmtBytes, toast } from './util.js';
import { api, VIEW_BUNDLE_ENABLED } from './api.js';

const DISMISS_KEY = 'rs_admin_update_dismissed';
const NOTICE_STACK_BELOW = 880; // 与 core/state.js / admin.css 的提醒条单列阈值一致（主区宽度 < 880px 切单列）
let shownThisSession = false;
let updating = false;
let lastNoticeKey = '';
let lastNoticeInfo = null;
let noticeCollapsed = false; // 更新进行中用户手动收起横幅进度
let pageOpen = false; // 独立更新页是否打开
let pageInfo = null; // 更新页当前展示的版本信息
let pageState = null; // 最近一次更新状态（进度/失败/完成）
let notesExpanded = false; // 更新说明是否展开（默认折叠为摘要行）
let plainNotes = false; // 无结构更新说明是否展开全文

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

function parseDate(v) {
  if (!v) return null;
  let d = new Date(v);
  if (isNaN(d.getTime())) d = new Date(String(v).replace(' ', 'T'));
  return isNaN(d.getTime()) ? null : d;
}
function fmtDate(v) {
  const d = parseDate(v);
  if (!d) return v ? String(v) : '';
  const p = n => (n < 10 ? '0' + n : '' + n);
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
}
function fmtPublished(v) {
  const d = parseDate(v);
  if (!d) return v ? String(v) : '';
  const p = n => (n < 10 ? '0' + n : '' + n);
  return fmtDate(v) + (String(v).length > 10 ? ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) : '');
}
function hostLabel(url) {
  try {
    const h = new URL(url).hostname.toLowerCase().replace(/^www\./, '');
    if (/(^|\.)github\.com$|githubusercontent\.com$/.test(h)) return 'GitHub';
    if (/(^|\.)retrosyn\./.test(h)) return 'RetroSyn';
    return h;
  } catch (e) { return ''; }
}
// 大小兼容两种写法：数字（字节）或 "13.6 MB" / "13.6MB" 文本
function sizeText(size) {
  if (size === null || size === undefined || size === '' || size === 0) return '';
  const n = Number(size);
  if (isFinite(n) && n > 0) return fmtBytes(n);
  return String(size).replace(/^(\d+(?:\.\d+)?)\s*(B|KB|MB|GB|TB)$/i, (m, a, u) => a + ' ' + u.toUpperCase());
}

/* ---------- 更新说明结构解析 ----------
 * notes 优先按 JSON 解析：{ summary, sections: [{ type, title, items: [{ title, text }] }] }；
 * 也兼容 Markdown（### / ## 作分节、- / * / 1. 作条目、「小节：条目1；条目2」）；
 * 再无结构时按段落展示。全部走文本节点（esc），不接受任意 HTML。 */
const NOTE_TYPES = {
  feat: /新增|新功能|特性|feature|feat/i,
  fix: /修复|修正|缺陷|bug|fix/i,
  perf: /性能|优化|提速|perf/i,
  breaking: /破坏性|不兼容|重大变更|breaking/i,
  upgrade: /升级提示|升级说明|迁移|upgrade/i,
  compat: /适配|兼容|设备|compat/i,
};
const TYPE_META = {
  feat: { label: '新功能', color: 'var(--green)', bg: 'var(--green-bg)' },
  fix: { label: '修复', color: 'var(--blue)', bg: 'var(--blue-bg)' },
  perf: { label: '性能', color: 'var(--orange)', bg: 'var(--orange-bg)' },
  breaking: { label: '破坏性变更', color: 'var(--red)', bg: 'var(--red-bg)' },
  upgrade: { label: '升级提示', color: 'var(--purple)', bg: 'var(--purple-bg)' },
  compat: { label: '设备适配', color: 'var(--text-2)', bg: '#eef0f4' },
  other: { label: '其他', color: 'var(--text-2)', bg: '#eef0f4' },
};
function meta(key) {
  const m = TYPE_META[key] || TYPE_META.other;
  return { key: TYPE_META[key] ? key : 'other', label: m.label, color: m.color, bg: m.bg };
}
function typeOf(label) {
  const t = String(label || '');
  for (const k of Object.keys(NOTE_TYPES)) if (NOTE_TYPES[k].test(t)) return k;
  return 'other';
}
function inlineBold(s) {
  return esc(String(s || '')).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
}
// 「标题：正文」拆成 title + text（标题过长时不当标题，保留整句）
function splitItem(s) {
  const t = String(s || '').replace(/^\*\*|\*\*$/g, '').trim();
  const m = t.match(/^([^：:]{1,24})[：:]\s*(.+)$/);
  if (!m) return { title: '', text: t };
  const head = m[1].replace(/\*\*/g, '').trim();
  const rest = m[2].trim();
  if (head.length > 0 && head.length <= 20 && rest.length > 0) return { title: head, text: rest };
  return { title: '', text: t };
}

function parseNotes(raw) {
  const text = String(raw || '').trim();
  if (!text) return { summary: '', sections: [], plain: null, total: 0 };
  let obj = null;
  if (text.charAt(0) === '{') {
    try { obj = JSON.parse(text); } catch (e) { obj = null; }
  }
  if (obj && typeof obj === 'object') {
    const sections = [];
    for (const s of (Array.isArray(obj.sections) ? obj.sections : [])) {
      if (!s) continue;
      const items = (Array.isArray(s.items) ? s.items : []).map(it => {
        if (typeof it === 'string') return splitItem(it);
        return { title: (it && (it.title || '')) || '', text: (it && (it.text || '')) || '' };
      }).filter(it => it.title || it.text);
      if (items.length) sections.push({ type: String(s.type || typeOf(s.title || '')), title: String(s.title || ''), items });
    }
    const sum = Array.isArray(obj.summary) ? obj.summary.join('\n\n') : String(obj.summary || '');
    const paras = sum.split(/\n{2,}/).map(p => p.replace(/\s+/g, ' ').trim()).filter(Boolean);
    const total = sections.reduce((n, s) => n + s.items.length, 0);
    return {
      summary: paras.join('\n'),
      sections,
      plain: total ? null : (paras.join('\n\n') || text),
      total,
    };
  }

  // Markdown：按 # 标题分节
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
  if (lines.some(l => /^#{1,4}\s+/.test(l.trim()))) {
    const pre = [];
    const sections = [];
    let cur = null;
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;
      const hm = line.match(/^#{1,4}\s+(.*)$/);
      if (hm) {
        const title = hm[1].replace(/[#*`]/g, '').trim();
        cur = { type: typeOf(title), title, items: [] };
        sections.push(cur);
        continue;
      }
      const li = line.match(/^(?:[-*+•]|\d+[.)、])\s+(.*)$/);
      if (li && cur) cur.items.push(splitItem(li[1]));
      else if (cur && cur.items.length) {
        const last = cur.items[cur.items.length - 1];
        last.text = (last.text ? last.text + ' ' : '') + line;
      } else pre.push(line);
    }
    const kept = sections.filter(s => s.items.length);
    return {
      summary: pre.join('\n'),
      sections: kept,
      plain: kept.length ? null : pre.join('\n'),
      total: kept.reduce((n, s) => n + s.items.length, 0),
    };
  }

  // 无标题结构：拆「小节：条目1；条目2」段
  const blocks = text.split(/\n{2,}/).map(b => b.trim()).filter(Boolean);
  const sections = [];
  const plainParas = [];
  for (const b of blocks) {
    const bm = b.match(/^([^：:\n]{1,10})[：:]\s*([\s\S]+)$/);
    if (bm && typeOf(bm[1]) !== 'other') {
      const items = bm[2].split(/[；;]\s*/).map(s => s.trim()).filter(Boolean).map(splitItem);
      if (items.length) sections.push({ type: typeOf(bm[1]), title: bm[1].trim(), items });
    } else {
      plainParas.push(b.replace(/\s+/g, ' ').trim());
    }
  }
  const total = sections.reduce((n, s) => n + s.items.length, 0);
  return { summary: plainParas.join('\n\n'), sections, plain: total ? null : plainParas.join('\n\n'), total };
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

function notesSummary(info) {
  const raw = (info && info.notes) || '';
  if (!raw) return '';
  const p = parseNotes(raw);
  if (p.summary) return oneLine(p.summary.replace(/\n+/g, '；'), 90);
  if (p.sections && p.sections.length) {
    return oneLine(p.sections.map(s => (s.title || s.type) + ' ' + s.items.length + ' 项').join(' · '), 90);
  }
  return oneLine(raw, 90);
}

/* 渲染横幅：未在更新时显示「发现新版本 vX.Y.Z · 更新说明 · [立即更新][查看详情][忽略][关闭]」；
 * 更新中/结束状态把进度条直接画在横幅里（更新页关掉也能看到进度与终止）。 */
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
  const notes = notesSummary(info);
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
        (info.published_at ? '<span class="up-tag subtle">' + esc(fmtDate(info.published_at)) + '</span>' : '') +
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

function progressLabel(status) {
  return { downloading: '下载更新包', applying: '备份并替换文件', applied: '更新完成', cancelled: '已终止更新', rolled_back: '已回退版本', failed: '更新失败' }[status] || status || '更新中';
}

/* 更新进行中/结束时的横幅内容（进度条 + 终止/回退/完成按钮） */
function renderNoticeProgress(st) {
  const el = $('#updateNotice');
  if (!el) return;
  if (noticeCollapsed && updating) return;
  if (!st || st.status === 'idle' || el.classList.contains('hidden')) {
    if (el.classList.contains('hidden') && !updating && st && st.status && st.status !== 'idle' && lastNoticeInfo) {
      // 横幅已被忽略/收起时，不因旧状态重新弹出
      return;
    }
    const info = lastNoticeInfo;
    if (!updating && info) {
      el.dataset.sig = '';
      lastNoticeKey = '';
      renderUpdateNotice(info);
    }
    return;
  }
  const pct = Math.max(0, Math.min(100, Number(st.progress || 0)));
  const step = Math.min(100, Math.ceil(pct / 10) * 10);
  const label = progressLabel(st.status);
  const kind = st.status === 'failed' ? ' failed' : (st.status === 'applied' || st.status === 'rolled_back' ? ' done' : '');
  const actions = st.status === 'failed' || st.status === 'cancelled'
    ? '<button class="btn sm" data-up="detail">查看详情</button>' + (st.has_backup ? '<button class="btn sm" data-up="rollback">回退到上一版本</button>' : '')
    : (st.status === 'applied'
      ? '<button class="btn sm" data-up="reload">刷新页面</button>'
      : (st.can_cancel ? '<button class="btn sm danger" data-up="cancel">终止更新</button>' : ''));
  el.innerHTML =
    '<div class="up-notice-ico">' + icon(st.status === 'failed' ? 'info' : 'download') + '</div>' +
    '<div class="up-notice-text up-notice-prog' + kind + '">' +
      '<div class="up-notice-title"><b>' + esc(label) + ' · v' + esc(st.version || (lastNoticeInfo && lastNoticeInfo.latest) || '') + '</b>' +
        '<span class="up-tag subtle">' + pct + '%</span></div>' +
      '<div class="bar-track up-notice-bar"><div class="bar-fill p' + step + '"></div></div>' +
      '<div class="up-notice-desc">' + esc(st.message || label) + '</div>' +
    '</div>' +
    '<div class="up-notice-actions">' + actions + '</div>' +
    (st.status === 'applied' || st.status === 'failed' || st.status === 'cancelled' ? '' :
      '<button class="up-notice-close" data-up="close" title="收起进度（更新仍在后台继续）" aria-label="收起进度">' + icon('close') + '</button>');
  el.classList.remove('hidden');
  syncUpdateNoticeLayout();
}

async function noticeAction(act, el) {
  const info = lastNoticeInfo;
  if (act === 'apply') {
    // 横幅「立即更新」：打开更新页的同时立即开始后台更新（更新页展示说明与进度）
    if (!info) return;
    showUpdatePage(info);
    startApply();
    return;
  }
  if (act === 'detail') {
    if (info) showUpdatePage(info);
    return;
  }
  if (act === 'ignore') {
    if (!info) return;
    localStorage.setItem(DISMISS_KEY, info.latest);
    hideUpdateNotice();
    const btn = $('#btnUpdate');
    if (btn) btn.classList.add('hidden');
    if (pageOpen) renderPage();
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
      // 关闭提醒：视为忽略该版本（同版本不再打扰）
      localStorage.setItem(DISMISS_KEY, info.latest);
      hideUpdateNotice();
      const btn = $('#btnUpdate');
      if (btn) { btn.classList.remove('hidden'); btn.classList.remove('is-new'); }
      syncBrandBadge(false);
    }
    return;
  }
  if (act === 'cancel') { cancelApply(); return; }
  if (act === 'rollback') {
    const btn = el && el.closest('[data-up]');
    if (btn) btn.disabled = true;
    try {
      const out = await api('/admin/api/update/rollback', { method: 'POST', body: {} });
      const st = { status: out.ok ? 'rolled_back' : 'failed', message: out.ok ? '已回退到更新前版本，若未自动重启请重新运行 start.bat' : (out.reason || '回退失败') };
      pageState = st;
      renderNoticeProgress(st);
      if (pageOpen) renderPage();
    } catch (e) {
      if (btn) btn.disabled = false;
    }
    return;
  }
  if (act === 'reload') location.reload();
}

let noticeBound = false;
export function bindUpdateNotice() {
  if (noticeBound) return;
  noticeBound = true;
  document.addEventListener('click', e => {
    const t = e.target.closest('#updateNotice [data-up]');
    if (t && $('#updateNotice') && $('#updateNotice').contains(t)) {
      e.preventDefault();
      noticeAction(t.getAttribute('data-up'), t);
      return;
    }
    if (!pageOpen) return;
    const pt = e.target.closest('#updatePage [data-up]');
    if (pt) { e.preventDefault(); pageAction(pt.getAttribute('data-up'), pt); }
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && pageOpen && !isForced()) closeUpdatePage();
  });
}

/* ---------- 独立更新页（#updatePage 全屏覆盖层） ---------- */
function isForced() {
  return !!(pageInfo && pageInfo.force) || !!(pageState && pageState.force);
}

function itemHtml(it) {
  if (it.title) return '<div class="up-item-title">' + inlineBold(it.title) + '</div>' + (it.text ? '<div class="up-item-text">' + inlineBold(it.text) + '</div>' : '');
  return '<div class="up-item-text">' + inlineBold(it.text) + '</div>';
}
function sectionHtml(s) {
  const m = meta(s.type);
  return '<div class="up-sec" data-sec="' + esc(s.type) + '">' +
    '<div class="up-sec-head"><span class="up-chip up-chip-sm" style="color:' + m.color + ';background:' + m.bg + '">' +
      '<span class="up-chip-dot"></span>' + esc(s.title || m.label) + '</span>' +
      '<span class="up-sec-count">' + s.items.length + ' 项</span></div>' +
    '<div class="up-sec-items">' + s.items.map(it => '<div class="up-item">' + itemHtml(it) + '</div>').join('') + '</div>' +
  '</div>';
}

function notesHtml(info, parsed) {
  if (!parsed || (!parsed.summary && !parsed.sections.length && !parsed.plain)) return '';
  if (parsed.total === 0) {
    // 无结构：浅色说明卡，可展开查看全文
    const body = parsed.plain || parsed.summary || '';
    return '<div class="up-notes open">' +
      '<div class="up-notes-head up-notes-static">' +
        '<span class="up-notes-title">v' + esc(info.latest) + ' 更新说明</span>' +
        (info.published_at ? '<span class="up-notes-date">' + esc(fmtDate(info.published_at)) + '</span>' : '') +
      '</div>' +
      '<div class="up-notes-body">' +
        '<div class="up-plain' + (plainNotes ? '' : ' clamped') + '">' + esc(body) + '</div>' +
        '<div class="up-plain-more"><button class="link-btn" data-up="plain-toggle" type="button">' + (plainNotes ? '收起' : '展开全文') + '</button></div>' +
      '</div>' +
    '</div>';
  }
  const chipRow = parsed.sections.map(s => {
    const m = meta(s.type);
    return '<button class="up-chip' + (notesExpanded ? '' : ' off') + '" data-up="filter" data-type="' + esc(s.type) + '" type="button" style="color:' + m.color + ';background:' + m.bg + '">' +
      '<span class="up-chip-dot"></span>' + esc(s.title || m.label) + ' <span class="up-chip-n">' + s.items.length + '</span></button>';
  }).join('');
  return '<div class="up-chips-row">' + chipRow +
      '<button class="up-chips-all link-btn" data-up="notes" type="button">' + (notesExpanded ? '收起' : '展开所有') + '</button>' +
    '</div>' +
    '<div class="up-notes' + (notesExpanded ? ' open' : '') + '">' +
      '<button class="up-notes-head" data-up="notes" type="button" aria-expanded="' + (notesExpanded ? 'true' : 'false') + '">' +
        icon('chevron', 'up-chev') +
        '<span class="up-notes-title">v' + esc(info.latest) + '</span>' +
        '<span class="up-notes-tag">新版本</span>' +
        (info.published_at ? '<span class="up-notes-date">' + esc(fmtDate(info.published_at)) + '</span>' : '') +
        '<span class="up-notes-count">' + parsed.total + ' 项更改</span>' +
      '</button>' +
      '<div class="up-notes-body">' +
        (parsed.summary ? '<div class="up-notes-leading">' + parsed.summary.split('\n').filter(Boolean).map(p => '<p>' + esc(p) + '</p>').join('') + '</div>' : '') +
        parsed.sections.map(sectionHtml).join('') +
      '</div>' +
    '</div>';
}

function pageMetaHtml(info) {
  const parts = [];
  const size = sizeText(info.size);
  if (size) parts.push('<span class="up-meta">' + icon('download') + '<span>' + esc(size) + '</span></span>');
  if (info.sha256) parts.push('<span class="up-meta ok">' + icon('check') + '<span>签名校验通过</span></span>');
  const host = hostLabel(info.download_url);
  if (host) parts.push('<span class="up-meta">' + icon('cloud') + '<span>来自 ' + esc(host) + '</span></span>');
  if (info.offline) parts.push('<span class="up-meta muted">' + icon('info') + '<span>离线缓存</span></span>');
  return parts.length ? '<div class="up-meta-row">' + parts.join('<span class="up-meta-sep"></span>') + '</div>' : '';
}

function pageStatusNote(info, st, phase) {
  if (phase === 'done') {
    return '<div class="up-status ok">' + icon('check') + '<span>已更新到 v' + esc(info.latest) + '，重启服务后生效。</span></div>';
  }
  if (phase === 'rolled') {
    return '<div class="up-status ok">' + icon('check') + '<span>' + esc((st && st.message) || '已回退到更新前版本，重启服务后生效。') + '</span></div>';
  }
  if (phase === 'fail') {
    const stt = (st && st.status) || '';
    const msg = (st && st.message) || (stt === 'cancelled' ? '已终止更新，已恢复原版本' : '更新失败');
    return '<div class="up-status err">' + icon('info') + '<span>' + esc(msg) + '</span></div>';
  }
  if (phase === 'running') {
    const idp = (!st || !st.status) ? 'pending' : '';
    const pct = Math.max(0, Math.min(100, Number((st && st.progress) || 0)));
    const step = Math.min(100, Math.ceil(pct / 10) * 10);
    const label = idp ? '正在准备更新' : progressLabel(st.status);
    return '<div class="up-status-prog">' +
      '<div class="up-bar-row"><span>' + esc(label) + '</span><b>' + pct + '%</b></div>' +
      '<div class="bar-track up-bar"><div class="bar-fill p' + step + '"></div></div>' +
      '<div class="up-bar-msg">' + esc((st && st.message) || label) + '</div>' +
    '</div>';
  }
  if (info.force) {
    return '<div class="up-status warn">' + icon('info') + '<span>此版本为强制更新：请完成更新后再继续使用。</span></div>';
  }
  if (!(info.can_auto_update && info.download_url)) {
    return '<div class="up-status muted">' + icon('info') + '<span>当前环境无法自动更新，请前往下载页手动安装。</span></div>';
  }
  return '';
}

function isGithubRelease(u) { return /github\.com\/[^/]+\/[^/]+\/releases\/(tag|download)\//i.test(String(u || '')); }

function pageActions(info, st, phase) {
  const auto = info.can_auto_update && info.download_url;
  let left = '<span class="up-foot-spacer"></span>';
  if (info.download_url) {
    const isGh = isGithubRelease(info.download_url);
    left = '<a class="btn ghost up-gh-link" href="' + esc(info.download_url) + '" target="_blank" rel="noopener">' +
      icon('external') + '<span>' + (isGh ? '在 GitHub 上查看' : '打开下载地址') + '</span></a>';
  }
  const hasUpdate = !!(info.update_available || updating || (st && st.status && st.status !== 'idle'));
  let mid = '';
  let right = '';
  if (phase === 'running') {
    mid = (st && st.can_cancel)
      ? '<button class="btn danger" data-up="cancel" type="button">终止更新</button>'
      : '<span class="up-foot-hint">正在更新，请稍候…</span>';
    right = '<button class="btn" data-up="close" type="button">后台进行</button>';
  } else if (phase === 'done') {
    mid = '<button class="btn primary" data-up="reload" type="button">立即刷新页面</button>';
    right = '<button class="btn" data-up="close" type="button">关闭</button>';
  } else if (phase === 'rolled') {
    mid = '<button class="btn primary" data-up="reload" type="button">立即刷新页面</button>';
    right = '<button class="btn" data-up="close" type="button">关闭</button>';
  } else if (phase === 'fail' || phase === 'cancelled') {
    if (info.update_available && auto) mid = '<button class="btn primary" data-up="apply" type="button">重新更新</button>';
    if (st && st.has_backup && phase === 'fail') mid += '<button class="btn" data-up="rollback" type="button">回退到上一版本</button>';
    if (st && (st.residual_files || []).length) mid += '<button class="btn ghost" data-up="cleanup" type="button">清理残留</button>';
    right = '<button class="btn" data-up="close" type="button">关闭</button>';
  } else if (hasUpdate) {
    if (auto) mid = '<button class="btn primary up-cta" data-up="apply" type="button">' + (info.force ? '立即更新（必须）' : '立即更新') + '</button>';
    else if (info.download_url) mid = '<a class="btn primary up-cta" href="' + esc(info.download_url) + '" target="_blank" rel="noopener">前往下载更新</a>';
    right = info.force
      ? '<button class="btn" data-up="close" type="button">关闭</button>'
      : '<button class="btn" data-up="later" type="button">稍后</button>';
  } else {
    mid = '<button class="btn primary" data-up="close" type="button">关闭</button>';
  }
  return left + '<div class="up-actions-main">' + mid + '</div><div class="up-actions-side">' + right + '</div>';
}

function pagePhase() {
  if (updating) return 'running';
  const s = pageState && pageState.status;
  if (s === 'pending') return 'running';
  if (s === 'applied') return 'done';
  if (s === 'rolled_back') return 'rolled';
  if (s === 'failed' || s === 'cancelled') return 'fail';
  return 'idle';
}

function renderPage() {
  const el = $('#updatePage');
  if (!el || !pageOpen) return;
  const info = pageInfo || {};
  const st = pageState;
  const phase = pagePhase();
  const hasUpdate = !!(info.update_available || updating || (st && st.status && st.status !== 'idle'));
  const parsed = parseNotes(info.notes);
  const statusHtml = pageStatusNote(info, st, phase);
  const showStatus = phase !== 'idle' || !!(info.force && hasUpdate);
  const forced = isForced();
  const titleTail = phase === 'done' ? ' 已更新' : (phase === 'rolled' ? ' 已回退' : (hasUpdate ? ' 已就绪' : ''));
  const latestBox = '<div class="up-ver-box up-ver-new' + (forced ? ' force' : '') + '">' +
    '<div class="up-ver-label">新版本' + (forced ? ' · 强制更新' : '') + '</div>' +
    '<div class="up-ver-num">' + esc(info.latest || '—') + '</div>' +
  '</div>';
  el.innerHTML =
    '<div class="up-page" role="document">' +
      '<div class="up-scroll" id="upScroll" tabindex="-1">' +
        '<div class="up-inner">' +
          '<div class="up-head">' +
            '<div class="up-logo">RS</div>' +
            '<div class="up-head-text">' +
              '<h2 class="up-title" id="upTitle">RetroSyn 模型服务 ' + esc(info.latest || '') + titleTail + '</h2>' +
              '<div class="up-sub">' + (hasUpdate ? '稳定版' : '已是最新版本') +
                (info.published_at ? ' · ' + esc(fmtPublished(info.published_at)) + ' 发布' : '') + '</div>' +
            '</div>' +
          '</div>' +
          '<div class="up-vers' + (hasUpdate ? '' : ' one') + '">' +
            '<div class="up-ver-box"><div class="up-ver-label">当前版本</div><div class="up-ver-num">' + esc(info.current || '—') + '</div></div>' +
            (hasUpdate ? '<div class="up-arrow">' + icon('arrow') + '</div>' + latestBox : '') +
          '</div>' +
          (hasUpdate ? pageMetaHtml(info) : '') +
          (showStatus && statusHtml ? '<div class="up-status-wrap">' + statusHtml + '</div>' : '') +
          (hasUpdate ? notesHtml(info, parsed) : '') +
          (hasUpdate && info.mirrors && info.mirrors.length > 1
            ? '<div class="up-foot-note">' + icon('info') + '<span>更新包支持 ' + info.mirrors.length + ' 个下载源，逐个自动回退</span></div>'
            : '') +
          (!hasUpdate
            ? '<div class="up-status up-status-alone">' + icon('check') + '<span>当前已是最新版本 v' + esc(info.current || '') + '，无需更新。</span></div>'
            : '') +
        '</div>' +
      '</div>' +
      '<div class="up-foot">' + pageActions(info, st, hasUpdate ? phase : 'idle') + '</div>' +
    '</div>';
  el.classList.remove('hidden');
  document.body.classList.add('up-locked');
  // 纯文本说明未超出 4 行时，「展开全文」按钮没有意义，直接隐藏
  const clamped = el.querySelector('.up-plain.clamped');
  if (clamped) {
    const more = el.querySelector('.up-plain-more');
    if (more && clamped.scrollHeight <= clamped.clientHeight + 2) more.classList.add('hidden');
  }
  // 点分类胶囊滚动到对应分节（若内容尚未展开，先展开）
  if (pendingScrollSec) {
    const sec = el.querySelector('.up-sec[data-sec="' + cssSafe(pendingScrollSec) + '"]');
    pendingScrollSec = '';
    if (sec && sec.scrollIntoView) sec.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }
}
let pendingScrollSec = '';
function cssSafe(s) { return String(s).replace(/[^a-zA-Z0-9_-]/g, ''); }

function closeUpdatePage() {
  const el = $('#updatePage');
  pageOpen = false;
  if (el) { el.classList.add('hidden'); el.innerHTML = ''; }
  document.body.classList.remove('up-locked');
  if (!updating) { pendingScrollSec = ''; pageState = null; notesExpanded = false; plainNotes = false; }
}

async function pageAction(act, el) {
  const info = pageInfo || lastNoticeInfo;
  if (!info) return;
  if (act === 'apply') { startApply(); return; }
  if (act === 'cancel') { cancelApply(); return; }
  if (act === 'rollback') {
    if (el) el.disabled = true;
    try {
      const out = await api('/admin/api/update/rollback', { method: 'POST', body: {} });
      const st = { status: out.ok ? 'rolled_back' : 'failed', message: out.ok ? '已回退到更新前版本，若未自动重启请重新运行 start.bat' : (out.reason || '回退失败'), has_backup: false };
      pageState = st;
      if (pageOpen) renderPage();
      renderNoticeProgress(st);
    } catch (e) {
      if (el) el.disabled = false;
    }
    return;
  }
  if (act === 'cleanup') {
    if (el) el.disabled = true;
    try {
      const out = await api('/admin/api/update/cleanup', { method: 'POST', body: {} });
      pageState = { ...(pageState || {}), status: 'failed', message: '已清理残留文件：' + ((out.removed || []).join(', ') || '无'), residual_files: [], has_backup: (pageState && pageState.has_backup) || false };
      if (pageOpen) renderPage();
      toast('已清理残留文件', 'ok');
    } catch (e) { if (el) el.disabled = false; }
    return;
  }
  if (act === 'reload') { location.reload(); return; }
  if (act === 'later' || act === 'close') {
    if (info.force && updating) { toast('正在更新，请等待完成', 'warn'); return; }
    // 「稍后」只关闭本次更新页、下次进入/刷新仍会提示；只有横幅的关闭/忽略才写 DISMISS_KEY
    closeUpdatePage();
    return;
  }
  if (act === 'notes') {
    notesExpanded = !notesExpanded;
    renderPage();
    return;
  }
  if (act === 'plain-toggle') {
    plainNotes = !plainNotes;
    renderPage();
    return;
  }
  if (act === 'filter') {
    const type = el && el.getAttribute('data-type');
    if (!type) return;
    notesExpanded = true;
    pendingScrollSec = type;
    renderPage();
    return;
  }
}

function renderProgress(st) {
  pageState = st || null;
  if (pageOpen) renderPage();
}

async function pollUpdate(pageWasOpen) {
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
      pageState = st;
      if (pageWasOpen || pageOpen) renderPage();
      if (!noticeCollapsed) {
        const box = $('#updateNotice');
        if (box) box.classList.remove('hidden');
        renderNoticeProgress(st);
      }
    }
    if (st && st.status === 'applied') {
      updating = false;
      pageState = st;
      if (pageOpen) renderPage();
      renderNoticeProgress(st);
      if (st.launcher_managed) setTimeout(() => location.reload(), 2500);
      return;
    }
    if (st && (st.status === 'failed' || st.status === 'cancelled')) {
      updating = false;
      pageState = st;
      if (pageOpen) renderPage();
      renderNoticeProgress(st);
      return;
    }
  }
  updating = false;
  if (pageOpen) renderPage();
}

async function cancelApply() {
  try {
    await api('/admin/api/update/cancel', { method: 'POST', body: {} });
    updating = false;
    const st = await api('/admin/api/update/status');
    pageState = st || { status: 'cancelled', message: '已终止更新，已恢复原版本并清理临时文件' };
    if (pageOpen) renderPage();
    renderNoticeProgress(pageState);
  } catch (e) {
    console.warn('终止更新失败', e);
  }
}

async function startApply() {
  if (updating) return;
  updating = true;
  noticeCollapsed = false;
  const pageWasOpen = pageOpen;
  if (pageOpen) renderPage();
  try {
    const out = await api('/admin/api/update/apply', { method: 'POST', body: {} });
    if (!out.ok) {
      updating = false;
      const st = { status: 'failed', message: out.reason || '无法启动更新', ...(out.state || {}) };
      pageState = st;
      if (pageOpen) renderPage();
      renderNoticeProgress(st);
      return;
    }
    const st = out.state || { status: 'downloading', progress: 1, message: '已开始下载更新', can_cancel: true };
    pageState = st;
    if (!pageWasOpen && !pageOpen && pageInfo) pageOpen = true;
    if (pageOpen) renderPage();
    renderNoticeProgress(st);
    pollUpdate(pageWasOpen || pageOpen);
  } catch (e) {
    updating = false;
    const st = { status: 'failed', message: e.message || '启动更新失败' };
    pageState = st;
    if (pageOpen) renderPage();
    renderNoticeProgress(st);
  }
}

/* 打开更新页（替代原更新弹窗）：info 为 /update/check 的返回；没传则使用最近一次检查结果 */
export function showUpdatePage(info) {
  if (info) { pageInfo = info; lastNoticeInfo = info; }
  if (!pageInfo) {
    api('/admin/api/update/check').then(out => {
      if (!out) return;
      pageInfo = out; lastNoticeInfo = out;
      pageOpen = true; shownThisSession = true; renderPage();
    }).catch(e => toast(e.message || '检查更新失败', 'error'));
    return;
  }
  pageOpen = true;
  renderPage();
}
export function closeUpdatePagePublic() { closeUpdatePage(); }
// 兼容旧名（app.js / account.js / settings.js 仍 import showUpdateModal）
export const showUpdateModal = showUpdatePage;

export async function checkUpdate(force = false) {
  try {
    const info = await api('/admin/api/update/check' + (force ? '?force=1' : ''));
    return applyInfo(info, force);
  } catch (e) {
    console.warn('版本检查失败', e);
    return null;
  }
}

// 统一处理「是否有新版」：更新顶栏按钮、顶栏下方醒目横幅、侧栏角标、原生事件、首次自动打开更新页
function applyInfo(info, force) {
  const btn = $('#btnUpdate');
  if (!info || !info.update_available) {
    if (btn && !updating) { btn.classList.add('hidden'); btn.classList.remove('is-new'); }
    if (updating) { lastNoticeInfo = info || lastNoticeInfo; return info; }
    hideUpdateNotice();
    syncBrandBadge(false);
    if (pageOpen) { pageInfo = info || pageInfo; renderPage(); }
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
  if (pageOpen) { pageInfo = info; renderPage(); }
  if (!force && !dismissed && !shownThisSession) {
    shownThisSession = true;
    showUpdatePage(info);
  }
  return info;
}
let notifyTimer = null;
// 后台定时检查的轻量轮询：服务端发现新版本 → 免刷新自动显示横幅/更新页（只提示，不自动安装）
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
  notifyTimer = setInterval(tick, VIEW_BUNDLE_ENABLED ? 5 * 60 * 1000 : 60 * 1000);
  tick();
}

// 供 app.js 在 boot 后初始化横幅按钮与样式（banner 内容由 renderUpdateNotice 生成）
export function initUpdateNotice() {
  bindUpdateNotice();
  bindUpdateNoticeLayout();
  syncUpdateNoticeLayout();
}

// 内部导出便于调试/测试
export const __updateInternals = { startApply, cancelApply, renderNoticeProgress, renderUpdateNotice, noticeAction, pageAction, parseNotes };
