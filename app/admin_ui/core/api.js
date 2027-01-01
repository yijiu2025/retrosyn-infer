/* 管理 API 封装：会话级令牌、超时保护、统一错误与鉴权门 */
import { $ } from './util.js';

const TOKEN_KEY = 'rs_admin_token';
const TIMEOUT_MS = 12000;
/* 一行回滚开关：true=聚合读 + SSE 增量事件；false=回到逐接口定时轮询 */
export const VIEW_BUNDLE_ENABLED = true;

/* 只读 GET 路由 → 聚合视图页；视图层只组合既有路由，响应字段逐项一致 */
const VIEW_ROUTES = [
  ['/admin/api/overview', 'overview'],
  ['/admin/api/models', 'models'],
  ['/admin/api/provider', 'provider'],
  ['/admin/api/debug/status', 'debug'],
  ['/admin/api/settings', 'settings'],
  ['/admin/api/cloud/status', 'cloud'],
  ['/admin/api/usage', 'usage'],
  ['/admin/api/users', 'users'],
  ['/admin/api/about', 'about'],
  ['/admin/api/update/notify', 'update-notify'],
  ['/admin/api/jobs', 'jobs'],
  ['/admin/api/logs', 'logs'],
];
function viewTarget(path) {
  if (!VIEW_BUNDLE_ENABLED) return null;
  const q = path.indexOf('?');
  const base = q < 0 ? path : path.slice(0, q);
  const query = q < 0 ? '' : path.slice(q);
  for (const [prefix, page] of VIEW_ROUTES) {
    if (base === prefix) return '/admin/api/view/' + page + query;
  }
  return null;
}

export function getToken() { return sessionStorage.getItem(TOKEN_KEY) || ''; }
export function setToken(token) {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}
// 当前登录门是否处于「首次设置管理密码」模式。
// 必须由 showGate() 自己维护：以前依赖 state.gateSetup，但没有任何地方给它赋值，
// 导致首次设置密码时 gateSubmit 走的是 /auth/login，报「管理密码不正确」。
// 这里独立保存而不反向 import state.js，避免 api.js ↔ state.js 循环依赖。
let gateSetupMode = false;
export function isGateSetup() { return gateSetupMode; }
export function showGate(message = '', setup = false) {
  gateSetupMode = !!setup;
  $('#gateTitle').textContent = setup ? '首次设置管理密码' : '管理后台登录';
  $('#gateDesc').textContent = setup
    ? '设置管理密码（至少 6 位），同时自动生成一把默认 API Key 供前端接入。'
    : '请输入管理密码后进入管理后台。';
  $('#gateBtn').textContent = setup ? '设置密码并进入' : '登录';
  $('#gateConfirmRow').classList.toggle('hidden', !setup);
  $('#gateError').textContent = message || '';
  $('#tokenGate').classList.remove('hidden');
  setTimeout(() => { const i = $('#gateInput'); if (i) i.focus(); }, 50);
}
export function hideGate() {
  gateSetupMode = false;
  $('#tokenGate').classList.add('hidden');
}

export async function api(path, options = {}) {
  if (!String(path).startsWith('/admin/api/')) throw new Error('非法请求路径');
  const mapped = (!options.method || options.method === 'GET') ? viewTarget(path) : null;
  if (mapped) path = mapped;
  const headers = { Accept: 'application/json' };
  if (getToken()) headers['X-Admin-Token'] = getToken();
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  const ctrl = new AbortController();
  const timeoutMs = options.timeoutMs || TIMEOUT_MS;
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  // 可选取消信号（调试页「停止本次请求」用）：外部 abort 时中止本次 fetch
  if (options.signal) {
    if (options.signal.aborted) ctrl.abort();
    else options.signal.addEventListener('abort', () => ctrl.abort(), { once: true });
  }
  let res;
  try {
    res = await fetch(path, {
      method: options.method || 'GET',
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: ctrl.signal
    });
  } catch (e) {
    const cancelled = e && e.name === 'AbortError' && options.signal && options.signal.aborted;
    const msg = cancelled ? '已取消请求' : (e && e.name === 'AbortError' ? '请求超时，请检查本机模型服务' : ('无法连接模型服务（' + (e && e.message || e) + '）'));
    throw new Error(msg);
  } finally {
    clearTimeout(timer);
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; }
  catch (e) { console.warn('响应非 JSON', path, e); data = { error: text }; }
  if (!res.ok) {
    const msg = (data && (data.error || data.message)) || ('请求失败 HTTP ' + res.status);
    // 云端登录/登出流程的 401 是「云端账号凭据失效」，不能弹本地管理密码门：
    // 它们与 /admin/api/auth/* 本地管理令牌无关，弹门会让用户误以为管理密码错了。
    const isCloudAuthFlow =
      path.includes('/admin/api/cloud/adopt-token') || path.includes('/admin/api/cloud/logout');
    if (res.status === 401 &&
        !path.includes('/admin/api/auth/') &&
        !path.includes('/admin/api/whoami') &&
        !isCloudAuthFlow) showGate(msg);
    const err = new Error(msg);
    err.status = res.status;
    throw err;
  }
  if (mapped && data && data.ok && Object.prototype.hasOwnProperty.call(data, 'data')) return data.data;
  return data;
}
