/* 账号与同步：统一 oauth21 登录、云端地址维护、积分与贡献快照 */
import { $, esc, num, fmtInt, fmtNum, fmtAgo, toast, icon, confirmDialog, copyText } from '../core/util.js';
import { api } from '../core/api.js';
import { state, refreshCloudStatus, updateCloudTopbar, renderIfChanged, loadPage } from '../core/state.js';
import { cloudLineHtml } from '../core/ui.js';

export async function load() {
  const c = await api('/admin/api/cloud/status');
  state.cloud = c;
  updateCloudTopbar();
  if (state.page !== 'account') return;
  state.data.account = c;
  renderIfChanged('account', c);
}

export async function syncCloud() {
  try {
    const c = await api('/admin/api/cloud/sync', { method: 'POST' });
    state.cloud = c; updateCloudTopbar();
    toast('云端数据已同步', 'ok');
    if (state.page === 'account' || state.page === 'overview') loadPage();
  } catch (e) { toast(e.message, 'error'); }
}
export async function refreshCloudEndpoint() {
  try {
    const out = await api('/admin/api/cloud/endpoint/refresh', { method: 'POST' });
    state.cloud = out.status; updateCloudTopbar();
    toast('已检查最新云端地址：' + state.cloud.server, 'ok');
    loadPage();
  } catch (e) { toast(e.message, 'error'); }
}
export async function useAutoCloudServer() {
  try {
    state.cloud = await api('/admin/api/cloud/server/auto', { method: 'POST' });
    updateCloudTopbar();
    toast('已恢复自动获取最新云端地址：' + state.cloud.server, 'ok');
    loadPage();
  } catch (e) { toast(e.message, 'error'); }
}
async function saveCloudServer(url) {
  try {
    state.cloud = await api('/admin/api/cloud/server', { method: 'POST', body: { url } });
    updateCloudTopbar();
    toast('服务器地址已保存', 'ok');
    loadPage();
  } catch (e) { toast(e.message, 'error'); }
}
async function toggleCloudAutoSync() {
  try {
    const c = await api('/admin/api/cloud/auto-sync', { method: 'POST', body: { enabled: !(state.cloud && state.cloud.auto_sync) } });
    state.cloud = c; updateCloudTopbar();
    toast(c.auto_sync ? '已开启自动同步' : '已关闭自动同步', 'ok');
    loadPage();
  } catch (e) { toast(e.message, 'error'); }
}
export function logoutCloud() {
  confirmDialog('退出云端账号', '退出后本机将切换为仅本地模式，云端同步停止，服务端节点共享与托管令牌同步撤销。本地推理与 API Key 不受影响。', '确认退出', true, async () => {
    const c = await api('/admin/api/cloud/logout', { method: 'POST' });
    state.cloud = c; updateCloudTopbar();
    toast('已退出云端账号', 'ok');
    await refreshCloudStatus();
    loadPage();
  });
}

function endpointEditorHtml(c, compact) {
  const ep = c.endpoint || {};
  const autoTag = ep.auto ? '<span class="pill green">自动获取最新地址</span>' : '<span class="pill orange">手动指定</span>';
  return '<div class="kv small"><span class="k">云端地址</span><span class="row">' + autoTag + '<code>' + esc(c.server || '') + '</code>' +
    '<span class="muted">' + esc(ep.source || '本地缓存') + ' · 每 5 分钟自动检查</span></span>' +
    '<span class="k">地址维护</span><span><div class="btn-row">' +
      '<button class="btn sm" data-ac="refresh-ep">' + icon('refresh') + '立即检查最新地址</button>' +
      (ep.auto ? '' : '<button class="btn sm" data-ac="auto-ep">恢复自动获取</button>') + '</div>' +
      (compact ? '' : '<div class="copy-box"><input id="acServer" type="text" value="' + esc(c.server || c.default_server || '') + '"><button class="btn sm" data-ac="save-server">手动指定</button></div>') +
    '</span></div>';
}

export async function registerLocalDevice() {
  try {
    const out = await api('/admin/api/cloud/device/register', { method: 'POST' });
    state.cloud = await api('/admin/api/cloud/status');
    updateCloudTopbar();
    toast(out.ok ? '本机设备已自动归属当前云端账号' : (out.message || '登记失败'), out.ok ? 'ok' : 'error');
    loadPage();
  } catch (e) { toast(e.message, 'error'); }
}

export async function refreshMyDevices() {
  try {
    const c = await api('/admin/api/cloud/device/my-devices', { method: 'POST' });
    state.cloud = c; updateCloudTopbar();
    toast('已刷新我的模型设备列表', 'ok');
    loadPage();
  } catch (e) { toast(e.message, 'error'); }
}

function deviceBindingHtml(c) {
  const owner = c.device_owner || {};
  const devices = c.my_devices || [];
  const statusTag = owner.registered
    ? '<span class="pill green">已归属当前账号 · ' + esc(owner.name || owner.public_id || '') + '</span>'
    : '<span class="pill orange">登录时自动登记</span>';
  return '<div class="card"><div class="card-head"><h3 class="card-title">我的模型设备 · 本机归属与直接使用</h3>' +
    '<button class="btn sm" data-ac="refresh-my-devices">刷新设备列表</button></div>' +
    '<div class="kv small">' +
    '<span class="k">设备码</span><span class="row"><code class="mono">' + esc(c.device_code || '—') + '</code><button class="btn sm" data-ac="copy-device-code">' + icon('copy') + '复制</button></span>' +
    '<span class="k">归属状态</span><span>' + statusTag + ' <span class="muted">同一账号可部署多台模型服务，登录即按设备码自动归属，无需绑定码或认领</span></span>' +
    '<span class="k">我的设备</span><span>' + (devices.length ? devices.map(d => '<span class="pill ' + (d.online ? 'green' : '') + '">' + esc(d.name || d.publicId) + ' · ' + esc(d.status || 'offline') + (d.directEnabled ? ' · 可直接使用' : '') + '</span>').join(' ') : '<span class="muted">暂无设备，可在云端前端「我的模型设备」签发节点令牌</span>') + '</span>' +
    '<span class="k">常用操作</span><span><div class="btn-row"><button class="btn sm primary" data-ac="register-device">重新登记本机设备</button><span class="muted small">在云端前端「我的模型设备」填写访问地址并开启「直接使用」</span></div></span>' +
    '</span></div></div>';
}

export function paint(c) {
  const box = $('#content');
  c = c || { logged_in: false };
  let html = '';
  if (!c.logged_in) {
    html = '<div class="card"><div class="card-head"><h3 class="card-title">登录云端账号</h3>' +
      '<button class="btn sm ghost" data-nav="provider">算力共享 ' + icon('arrow') + '</button></div>' +
      '<div class="btn-row"><button class="btn primary" data-global="cloud-login">打开统一登录界面</button></div><div class="sep"></div>' +
      endpointEditorHtml(c, false) + '</div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">仅本地模式</h3></div>' +
      '<div class="kv small"><span class="k">本地推理</span><span><span class="pill green">正常可用</span> 模型、Key、用量统计全部保留在本机</span>' +
      '<span class="k">云端记录</span><span><span class="pill orange">不会自动归属</span> 未登录云端账号时本机设备不归属任何用户；允许匿名存在上报与匿名提供算力，但不记录具体用户与积分</span>' +
      '<span class="k">本机设备码</span><span class="row"><code class="mono">' + esc(c.device_code || '—') + '</code><button class="btn sm" data-ac="copy-device-code">' + icon('copy') + '复制</button></span>' +
      '<span class="k">令牌存储</span><span>仅保存本机 SQLite，不写入浏览器</span></div></div>';
    box.innerHTML = html;
    box.querySelectorAll('[data-ac="copy-device-code"]').forEach(btn =>
      btn.addEventListener('click', () => copyText(c.device_code || '', '设备码已复制')));
    return;
  }

  const u = c.user || {}, cred = c.credits || {}, contrib = c.contribution || {};
  const name = u.name || u.username || u.uid || '云端用户';
  const recent = contrib.recent || [];
  const recentRows = recent.length ? recent.map(r =>
    '<tr><td class="small muted">' + esc(r.createdAt || r.created_at || '') + '</td><td>' + esc(r.status || '') + '</td><td>' + esc(r.model || r.kind || '') +
    '</td><td class="num">' + esc(r.credits || 0) + '</td><td>' + esc(r.error || r.note || '') + '</td></tr>'
  ).join('') : '<tr><td colspan="5"><div class="empty">暂无贡献记录</div></td></tr>';
  const providers = contrib.providers || [];

  box.innerHTML = cloudLineHtml(c, true) +
    '<div class="cloud-line"><div class="cloud-user"><div class="cloud-avatar">' + esc(String(name).slice(0, 1).toUpperCase()) + '</div><div>' +
      '<div class="cloud-name">' + esc(name) + ' <span class="pill green">' + (c.auto_sync ? '自动同步中' : '手动同步') + '</span></div>' +
      '<div class="cloud-sub">' + esc(u.email || u.uid || '') + ' · 服务器 ' + esc(c.server) + ' · 最近同步 ' + fmtAgo(c.synced_at) + '</div></div></div>' +
      '<div class="btn-row"><button class="btn primary sm" data-ac="sync">' + icon('refresh') + '立即同步</button>' +
      '<button class="btn sm" data-ac="auto-sync">' + (c.auto_sync ? '关闭自动同步' : '开启自动同步') + '</button>' +
      '<button class="btn danger sm" data-ac="logout">退出登录</button></div></div>' +
    (c.last_error ? '<div class="banner warn">' + esc(c.last_error) + '</div>' : '') +
    '<div class="stats-strip">' +
      '<div class="stat"><div class="stat-label">积分总余额</div><div class="stat-big">' + fmtNum(num(cred.earn_balance) + num(cred.purchased_balance)) + '<small>分</small></div><div class="stat-foot"><span>算力池 <b>' + fmtNum(cred.earn_balance) + '</b></span><span>购买池 <b>' + fmtNum(cred.purchased_balance) + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">累计贡献积分</div><div class="stat-big">' + fmtNum(contrib.credits) + '<small>分</small></div><div class="stat-foot"><span>已完成 <b>' + fmtInt(contrib.done_jobs) + '</b> 单</span><span>可疑 <b>' + fmtInt(contrib.suspicious_jobs) + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">在线共享节点</div><div class="stat-big">' + fmtInt(contrib.online_providers) + '<small>个</small></div><div class="stat-foot"><span>共享模型 <b>' + esc((contrib.shared_models || []).join(' / ') || '—') + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">本机节点绑定</div><div class="stat-big">' + (c.provider_bound ? '<span class="pill green">' + (c.provider_bound_mode === 'managed' ? '自动绑定' : '手动配置') + '</span>' : '<span class="pill orange">未绑定</span>') + '</div><div class="stat-foot"><span>节点 <b>' + esc(c.node_name || '—') + '</b></span></div></div></div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">云端地址与节点状态</h3>' +
      '<button class="btn sm" data-nav="provider">前往算力共享 ' + icon('arrow') + '</button></div>' +
      endpointEditorHtml(c, true) +
      '<div class="sep"></div><div class="kv small"><span class="k">节点 ID</span><span class="mono">' + esc(c.node_public_id || '尚未自动签发') + '</span>' +
      '<span class="k">绑定方式</span><span>' + (c.provider_bound_mode === 'managed' ? '由当前账号自动签发，贡献计入积分' : (c.provider_bound_mode === 'manual' ? '手动填写的 Provider Token' : '未绑定；开启共享算力时会自动签发')) + '</span>' +
      '<span class="k">云端节点</span><span>' + (providers.length ? providers.map(p => '<span class="pill ' + (p.status === 'online' ? 'green' : '') + '">' + esc(p.name || p.publicId) + ' · ' + esc(p.status || 'offline') + '</span>').join(' ') : '<span class="muted">暂无节点</span>') + '</span></div></div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">最近算力贡献</h3></div><div class="table-wrap"><table class="tbl"><thead><tr><th>时间</th><th>状态</th><th>模型 / 类型</th><th class="num">积分</th><th>备注</th></tr></thead><tbody>' + recentRows + '</tbody></table></div></div>' +
    deviceBindingHtml(c);

  box.querySelectorAll('[data-ac]').forEach(btn => btn.addEventListener('click', () => {
    const act = btn.getAttribute('data-ac');
    if (act === 'sync') return syncCloud();
    if (act === 'auto-sync') return toggleCloudAutoSync();
    if (act === 'logout') return logoutCloud();
    if (act === 'refresh-ep') return refreshCloudEndpoint();
    if (act === 'auto-ep') return useAutoCloudServer();
    if (act === 'save-server') return saveCloudServer($('#acServer').value.trim());
    if (act === 'copy-device-code') return copyText(c.device_code || '', '设备码已复制');
    if (act === 'register-device') return registerLocalDevice();
    if (act === 'refresh-my-devices') return refreshMyDevices();
  }));
}
