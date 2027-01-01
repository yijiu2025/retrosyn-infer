/* 通用工具、格式化、图标与统一弹窗（无构建 ES Module） */
export const $ = (sel, root) => (root || document).querySelector(sel);
export const $$ = (sel, root) => Array.prototype.slice.call((root || document).querySelectorAll(sel));

// 原生文件/目录选择依赖 Windows 原生对话框；仅设置页的 setWindowsFlag() 会在加载设置后、
// 按服务端 platform 再校准一次。直接进入其它页面时 window.RS_WINDOWS 可能仍是 undefined，
// 再由页面各自用 navigator.platform / userAgent 兜底判断。
export function isWindowsClient() {
  if (typeof window !== 'undefined' && typeof window.RS_WINDOWS === 'boolean') return window.RS_WINDOWS;
  try {
    const plat = String((typeof navigator !== 'undefined' && navigator.platform) || '');
    const ua = String((typeof navigator !== 'undefined' && navigator.userAgent) || '');
    return /win/i.test(plat) || /windows/i.test(ua);
  } catch (e) {
    return false;
  }
}

// 重启服务后轮询 /admin/api/auth/status（登录页即可访问），服务恢复后自动刷新页面
export function reloadWhenServiceBack() {
  let tries = 0;
  const probe = async () => {
    tries += 1;
    try {
      const r = await fetch('/admin/api/auth/status', { cache: 'no-store' });
      if (r.ok) { location.reload(); return; }
    } catch (e) { /* 服务重启中，继续等待 */ }
    if (tries < 40) setTimeout(probe, 700);
    else toast('服务重启较慢，请手动刷新页面', 'warn');
  };
  setTimeout(probe, 1500);
}

export function esc(s) {
  if (s === null || s === undefined) return '';
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}
export function icon(name, cls) {
  return '<svg class="ico' + (cls ? ' ' + cls : '') + '"><use href="#i-' + esc(name) + '"></use></svg>';
}
export function num(v) { const n = Number(v); return isFinite(n) ? n : 0; }
export function fmtInt(n) { return num(n).toLocaleString('zh-CN'); }
export function fmtNum(n) { n = num(n); return n >= 100 ? n.toFixed(0) : (Math.round(n * 10) / 10).toString(); }
export function fmtMs(ms) {
  ms = num(ms);
  if (ms <= 0) return '—';
  if (ms < 1000) return Math.round(ms) + ' ms';
  if (ms < 60000) return (ms / 1000).toFixed(1) + ' s';
  return (ms / 60000).toFixed(1) + ' min';
}
export function fmtBytes(b) {
  b = num(b);
  if (b <= 0) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (b >= 1024 && i < units.length - 1) { b /= 1024; i++; }
  return (b >= 100 ? b.toFixed(0) : b.toFixed(1)) + ' ' + units[i];
}
export function fmtPct(v, digits = 1) { return (num(v) * 100).toFixed(digits) + '%'; }
export function fmtTime(ts) {
  if (!ts) return '—';
  const d = new Date(ts * 1000), p = x => (x < 10 ? '0' + x : '' + x);
  return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
}
export function fmtAgo(ts) {
  if (!ts) return '—';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return Math.max(1, Math.floor(s)) + ' 秒前';
  if (s < 3600) return Math.floor(s / 60) + ' 分钟前';
  if (s < 86400) return Math.floor(s / 3600) + ' 小时前';
  return Math.floor(s / 86400) + ' 天前';
}
export function fmtDuration(sec) {
  sec = num(sec);
  if (!sec) return '—';
  if (sec < 60) return sec.toFixed(1) + ' 秒';
  return Math.floor(sec / 60) + ' 分 ' + Math.round(sec % 60) + ' 秒';
}
export function fmtEta(sec) {
  const s = Math.max(0, Math.round(num(sec)));
  if (!s) return '即将完成';
  if (s < 60) return '约 ' + s + ' 秒';
  return '约 ' + Math.floor(s / 60) + ' 分 ' + (s % 60) + ' 秒';
}
export function loadingLabel(m) {
  return (m.phase || '加载中') + ' · ' + num(m.progress).toFixed(0) + '%' +
    (m.eta_seconds ? ' · 预计还需 ' + fmtEta(m.eta_seconds) : '') +
    (m.elapsed ? ' · 已用 ' + num(m.elapsed).toFixed(0) + 's' : '');
}
export function hashStr(s) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = (h * 16777619) >>> 0; }
  return String(h >>> 0);
}

let modalCloseHook = null;
export function setModalCloseHook(fn) { modalCloseHook = fn; }
export function toast(msg, kind = '') {
  const el = $('#toast');
  el.textContent = msg;
  el.className = 'toast ' + kind;
  el.classList.remove('hidden');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add('hidden'), kind === 'error' ? 4200 : 2400);
}
export function openModal(title, bodyHtml, footHtml) {
  modalCloseHook = null;
  $('#modalTitle').textContent = title;
  $('#modalBody').innerHTML = bodyHtml;
  $('#modalFoot').innerHTML = footHtml || '<button class="btn" data-modal-close>关闭</button>';
  $('#modal').classList.remove('hidden');
}
export function closeModal() {
  $('#modal').classList.add('hidden');
  if (modalCloseHook) { modalCloseHook(); modalCloseHook = null; }
}
export function copyText(text, okMsg = '已复制') {
  const done = () => toast(okMsg, 'ok');
  const fallback = () => {
    const ta = document.createElement('textarea');
    ta.value = text; ta.setAttribute('readonly', '');
    ta.className = 'hidden';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); } catch (e) { console.warn('复制失败', e); }
    ta.remove();
  };
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(done, () => { fallback(); done(); });
  } else { fallback(); done(); }
}
/** 确认弹窗：返回 Promise<boolean>，便于开关在取消 / 关闭时回滚 UI 状态 */
export function confirmDialog(title, message, okLabel, danger, onOk) {
  return new Promise(resolve => {
    let settled = false;
    const finish = ok => {
      if (settled) return;
      settled = true;
      modalCloseHook = null;
      resolve(ok);
    };
    openModal(title,
      '<p class="row">' + icon('info') + '<span class="grow">' + esc(message) + '</span></p>',
      '<button class="btn" data-modal-close>取消</button>' +
      '<button class="btn ' + (danger ? 'danger' : 'primary') + '" id="dlgConfirm">' + esc(okLabel || '确定') + '</button>');
    setModalCloseHook(() => finish(false));
    $('#dlgConfirm').addEventListener('click', async () => {
      const btn = $('#dlgConfirm');
      btn.disabled = true;
      try {
        if (onOk) await onOk();
        finish(true);
        closeModal();
      } catch (e) {
        toast(e.message, 'error');
        btn.disabled = false;
      }
    });
  });
}
export function promptDialog(title, label, initial, onOk, validate) {
  openModal(title,
    '<div class="field"><label for="dlgInput">' + esc(label) + '</label><input type="text" id="dlgInput" value="' + esc(initial) + '"></div>',
    '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="dlgConfirm">保存</button>');
  $('#dlgInput').focus();
  const submit = async () => {
    const raw = $('#dlgInput').value.trim();
    const err = validate && validate(raw);
    if (err) { toast(err, 'error'); return; }
    $('#dlgConfirm').disabled = true;
    try { await onOk(raw); closeModal(); }
    catch (e) { toast(e.message, 'error'); $('#dlgConfirm').disabled = false; }
  };
  $('#dlgConfirm').addEventListener('click', submit);
  $('#dlgInput').addEventListener('keydown', e => { if (e.key === 'Enter') submit(); });
}
export const SNIPPET_TITLES = {
  curl_infer: 'curl · 统一入口（action=infer）',
  curl_predict: 'curl · 单步预测（action=predict）',
  curl_search: 'curl · 多步搜索（默认预设）',
  curl_search_cli: 'curl · 多步搜索（fast 预设 · 上游等价）',
  js_fetch: 'JavaScript fetch',
  python: 'Python requests'
};

/* 接口示例占位符：后端返回的示例里不写死服务器地址，统一用 {base_url}；
 * 界面展示继续保持占位符，只有用户点「复制」时才替换成当前来源地址（location.origin）。 */
export function fillBaseUrl(text, base) {
  const origin = base || (typeof location !== 'undefined' ? location.origin : '');
  return String(text == null ? '' : text).replace(/\{base_url\}/g, origin || '');
}
