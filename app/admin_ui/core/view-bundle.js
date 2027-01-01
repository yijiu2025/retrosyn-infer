/* P2 增量事件流：管理凭据只走 Header，使用 fetch 流式读取而非 EventSource。
 * 收到 change 事件后仅刷新当前页面对应视图；断线按 Last-Event-ID 补齐。
 * 一行回滚：把 api.js 的 VIEW_BUNDLE_ENABLED 改为 false 即回到旧定时轮询。 */
import { getToken, showGate, VIEW_BUNDLE_ENABLED } from './api.js';

let ctrl = null;
let retryTimer = null;
let lastId = 0;
let retries = 0;
let onChange = null;
let stopped = false;
let pendingEvt = null;
let flushTimer = null;

export function viewRevision() { return lastId; }

function flush() {
  flushTimer = null;
  const evt = pendingEvt;
  pendingEvt = null;
  if (evt && onChange) {
    try { onChange(evt); } catch (e) { console.warn('事件处理失败', e); }
  }
}

function queueChange(evt) {
  if (pendingEvt) {
    const pages = new Set([...pendingEvt.pages, ...evt.pages]);
    pendingEvt = { revision: evt.revision, pages: [...pages] };
  } else pendingEvt = evt;
  if (!flushTimer) flushTimer = setTimeout(flush, 160);
}

function reconnect() {
  if (stopped || !VIEW_BUNDLE_ENABLED || retryTimer) return;
  const delay = Math.min(15000, 1000 * Math.pow(2, Math.min(4, retries)));
  retries += 1;
  retryTimer = setTimeout(() => { retryTimer = null; pump(); }, delay);
}

async function pump() {
  if (stopped || !VIEW_BUNDLE_ENABLED) return;
  if (ctrl) { try { ctrl.abort(); } catch (e) {} }
  ctrl = new AbortController();
  const headers = { Accept: 'text/event-stream', 'X-Admin-Token': getToken() };
  if (lastId > 0) headers['Last-Event-ID'] = String(lastId);
  let res;
  try {
    res = await fetch('/admin/api/events', { headers, signal: ctrl.signal, cache: 'no-store' });
  } catch (e) {
    if (!stopped) reconnect();
    return;
  }
  if (res.status === 401) {
    showGate('登录状态已失效，请重新登录');
    stopped = true;
    return;
  }
  if (!res.ok || !res.body) {
    reconnect();
    return;
  }
  retries = 0;
  const reader = res.body.getReader();
  const dec = new TextDecoder('utf-8');
  let buf = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const frame = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        let dataLine = '';
        let isChange = false;
        for (const line of frame.split('\n')) {
          if (line.startsWith('data:')) dataLine += line.slice(5).trim();
          else if (line === 'event: change') isChange = true;
        }
        if (!isChange || !dataLine) continue;
        try {
          const evt = JSON.parse(dataLine);
          const rev = Number(evt.revision) || lastId;
          const pages = Array.isArray(evt.pages) ? evt.pages : ['*'];
          if (rev <= lastId && !pages.includes('*')) continue;
          lastId = Math.max(lastId, rev);
          queueChange({ revision: lastId, pages });
        } catch (e) { console.warn('事件解析失败', e); }
      }
    }
  } catch (e) {
    if (!stopped && e && e.name !== 'AbortError') { /* 连接中断，走重连 */ }
  } finally {
    try { reader.releaseLock(); } catch (e) {}
    if (!stopped) reconnect();
  }
}

export function startViewBundle(cb) {
  if (!VIEW_BUNDLE_ENABLED) return;
  onChange = cb || onChange;
  if (stopped || ctrl) return;
  stopped = false;
  pump();
}

export function stopViewBundle() {
  stopped = true;
  if (ctrl) { try { ctrl.abort(); } catch (e) {} ctrl = null; }
  if (retryTimer) { clearTimeout(retryTimer); retryTimer = null; }
  if (flushTimer) { clearTimeout(flushTimer); flushTimer = null; }
}
