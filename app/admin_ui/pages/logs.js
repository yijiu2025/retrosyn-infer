/* 运行日志：等级筛选、关键字检索、暂停自动刷新与清空 */
import { $, $$, esc, fmtTime, icon, toast, confirmDialog } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, loadPage, clearTimer, paintZone } from '../core/state.js';

const LEVELS = [['', '全部'], ['info', 'INFO'], ['warn', 'WARN'], ['error', 'ERROR']];

// 界面不展示服务器地址：历史日志里可能残留地址，展示前统一折叠
function safeMsg(text) {
  return String(text == null ? '' : text)
    .replace(/https?:\/\/[^\s，。；;）)，、"']+/g, '后台服务')
    .replace(/\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b/g, '后台服务')
    .replace(/后台服务后台服务/g, '后台服务');
}

// 筛选/搜索触发的加载会递增该序号；迟到的旧查询结果直接丢弃，避免筛选条件与内容错位
let querySeq = 0;

export async function load() {
  const my = ++querySeq;
  const data = await api('/admin/api/logs?limit=200&level=' + encodeURIComponent(state.logsLevel) + '&q=' + encodeURIComponent(state.logsQuery));
  if (state.page !== 'logs' || my !== querySeq) return;
  state.data.logs = data;
  renderIfChanged('logs', data);
  return data;
}
export async function silent() {
  const data = await api('/admin/api/logs?limit=200&level=' + encodeURIComponent(state.logsLevel) + '&q=' + encodeURIComponent(state.logsQuery));
  return state.page === 'logs' ? data : null;
}

export function paint(data) {
  const box = $('#content'), logs = data.logs || [];
  if (!$('#lgRoot')) {
    box.innerHTML = '<div id="lgRoot"><div class="card"><div class="card-head"><h3 class="card-title">系统日志</h3>' +
      '<div class="btn-row"><button class="btn sm" id="lgPause">' + icon('pause') + '<span>暂停刷新</span></button>' +
      '<button class="btn sm danger" id="lgClear">清空日志</button></div></div>' +
      '<div class="btn-row" id="lgLevels">' + LEVELS.map(l =>
        '<button class="btn sm ' + (state.logsLevel === l[0] ? 'primary' : '') + '" data-lvl="' + l[0] + '">' + l[1] + '</button>').join('') +
      '<input id="lgSearch" type="text" placeholder="搜索日志内容" value="' + esc(state.logsQuery) + '">' +
      '<span class="small muted" id="lgCount"></span></div><div id="lgRows"></div></div></div>';
    bindEvents();
  }
  const rows = logs.length ? logs.map(l =>
    '<div class="log-row"><span class="log-time">' + fmtTime(l.ts) + '</span>' +
    '<span class="lvl ' + (l.level === 'error' ? 'error' : (l.level === 'warn' ? 'warn' : 'info')) + '">' + esc(String(l.level || 'info').toUpperCase()) + '</span>' +
    '<span class="log-src">' + esc(l.source) + '</span><span class="grow">' + esc(safeMsg(l.message)) + '</span></div>'
  ).join('') : '<div class="empty">暂无匹配日志</div>';
  // 内容未变时不触碰 DOM（SSE 每次事件都会触发刷新）
  paintZone('#lgRows', rows);
  paintZone('#lgCount', '当前显示 ' + logs.length + ' 条（最多保留最近 2000 条）');
  paintZone('#lgPause', icon(state.logsPaused ? 'play' : 'pause') + (state.logsPaused ? '继续刷新' : '暂停刷新'));
  $$('#lgLevels [data-lvl]').forEach(btn => btn.classList.toggle('primary', btn.getAttribute('data-lvl') === state.logsLevel));
}

function bindEvents() {
  $$('#lgLevels [data-lvl]').forEach(btn => btn.addEventListener('click', () => {
    state.logsLevel = btn.getAttribute('data-lvl');
    state.sig.logs = '';
    load();
  }));
  let searchTimer = null;
  $('#lgSearch').addEventListener('input', e => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { state.logsQuery = e.target.value.trim(); state.sig.logs = ''; load(); }, 300);
  });
  $('#lgPause').addEventListener('click', () => {
    state.logsPaused = !state.logsPaused;
    state.sig.logs = '';
    paint(state.data.logs || { logs: [] });
    if (state.logsPaused) clearTimer();
    else loadPage();
  });
  $('#lgClear').addEventListener('click', () => {
    confirmDialog('清空日志', '确定清空所有系统日志？', '确认清空', true, async () => {
      await api('/admin/api/logs', { method: 'DELETE' });
      toast('已清空', 'ok');
      await loadPage();
    });
  });
}
