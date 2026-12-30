/* 账号与同步：苹果设置式账号中心 —— 资料卡 + 分组列表；界面不展示任何服务器地址 */
import { $, esc, num, fmtInt, fmtNum, fmtAgo, toast, icon, confirmDialog, copyText } from '../core/util.js';
import { api } from '../core/api.js';
import { state, refreshCloudStatus, updateCloudTopbar, renderIfChanged, loadPage } from '../core/state.js';
import { checkUpdate, showUpdateModal } from '../core/update.js';

export async function load() {
  const [c, who] = await Promise.all([
    api('/admin/api/cloud/status'),
    api('/admin/api/whoami').catch(() => null)
  ]);
  state.cloud = c;
  updateCloudTopbar();
  if (state.page !== 'account') return;
  state.data.account = { ...c, version: (who && who.version) || '' };
  renderIfChanged('account', state.data.account);
}

export async function syncCloud() {
  try {
    const c = await api('/admin/api/cloud/sync', { method: 'POST' });
    state.cloud = c; updateCloudTopbar();
    toast('云端数据已同步', 'ok');
    if (state.page === 'account' || state.page === 'overview') loadPage();
  } catch (e) { toast(e.message, 'error'); }
}

async function toggleAutoSync(enabled) {
  try {
    const c = await api('/admin/api/cloud/auto-sync', { method: 'POST', body: { enabled: !!enabled } });
    state.cloud = c; updateCloudTopbar();
    toast(c.auto_sync ? '已开启自动同步' : '已关闭自动同步', 'ok');
    loadPage();
  } catch (e) { toast(e.message, 'error'); loadPage(); }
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

function avatarHtml(u, name) {
  const pic = (u && (u.avatar || u.avatarUrl || u.avatar_url)) || '';
  if (pic) return '<div class="ac-avatar"><img src="' + esc(pic) + '" alt=""></div>';
  return '<div class="ac-avatar">' + esc(String(name || '?').slice(0, 1).toUpperCase()) + '</div>';
}

function rowHtml(main, right) {
  return '<div class="ac-row"><div class="ac-row-main">' + main + '</div>' +
    (right ? '<div class="ac-row-val">' + right + '</div>' : '') + '</div>';
}
function labelHtml(title, sub) {
  return '<div class="ac-row-label">' + title + '</div>' + (sub ? '<div class="ac-row-sub">' + sub + '</div>' : '');
}

function checkUpdateClick(btn) {
  return (async () => {
    if (!btn || btn.disabled) return;
    btn.disabled = true;
    try {
      const info = await checkUpdate(true);
      if (!info) { toast('检查更新失败，请稍后重试', 'error'); return; }
      if (info.update_available) showUpdateModal(info);
      else toast('当前已是最新版本' + (info.current ? ' v' + info.current : ''), 'ok');
    } finally {
      btn.disabled = false;
    }
  })();
}

function loggedOutHtml(c) {
  const version = c.version || '';
  return '<div class="card ac-profile">' +
      '<div class="ac-avatar ac-avatar-offline">' + icon('account') + '</div>' +
      '<div class="ac-name">未登录云端账号</div>' +
      '<div class="ac-mail">当前为仅本地模式</div>' +
      '<div class="ac-tags"><span class="pill green">本地推理可用</span><span class="pill orange">云端记录不归属</span></div>' +
      '<div class="ac-actions"><button class="btn primary" data-global="cloud-login">' + icon('cloud') + '<span>登录云端账号</span></button></div>' +
      (version ? '<div class="ac-ver">v' + esc(version) + '</div>' : '') +
    '</div>' +
    '<div class="ac-list">' +
      rowHtml(labelHtml('本地推理', '模型、API Key 与用量统计全部保留在本机'), '<span class="pill green">正常可用</span>') +
      rowHtml(labelHtml('云端记录', '算力贡献与积分不会记入任何账号'), '<span class="pill orange">不会归属</span>') +
      rowHtml(labelHtml('本机设备码', '把设备码发给开发者即可检索该设备日志'),
        '<code class="mono">' + esc(c.device_code || '—') + '</code><button class="btn sm" data-ac="copy-device-code">' + icon('copy') + '<span>复制</span></button>') +
      rowHtml(labelHtml('共享算力', '免登录也可共享（匿名，不计积分）；登录后自动换发账号凭证，贡献计入积分'),
        '<button class="btn sm ghost" data-nav="provider">算力共享 ' + icon('arrow') + '</button>') +
    '</div>';
}

function loggedInHtml(c) {
  const u = c.user || {}, cred = c.credits || {}, contrib = c.contribution || {};
  const name = u.name || u.username || u.nickname || u.email || u.uid || '云端用户';
  const email = u.email || '';
  const uid = u.uid ? 'UID ' + u.uid : '';
  const metaBits = [email, uid].filter(Boolean);
  const owner = c.device_owner || {};
  const devices = c.my_devices || [];
  const recent = contrib.recent || [];
  const providers = contrib.providers || [];
  const version = c.version || '';

  const recentRows = recent.length ? recent.map(r =>
    '<tr><td class="small muted">' + esc(r.createdAt || r.created_at || '') + '</td><td>' + esc(r.status || '') + '</td><td>' + esc(r.model || r.kind || '') +
    '</td><td class="num">' + esc(r.credits || 0) + '</td><td>' + esc(r.error || r.note || '') + '</td></tr>'
  ).join('') : '<tr><td colspan="5"><div class="empty">暂无贡献记录</div></td></tr>';

  const ownerTag = owner.registered
    ? '<span class="pill green">已归属 · ' + esc(owner.name || owner.public_id || '') + '</span>'
    : '<span class="pill orange">登录时自动登记</span>';

  return '<div class="card ac-profile">' +
      avatarHtml(u, name) +
      '<div class="ac-name">' + esc(name) + '</div>' +
      '<div class="ac-mail">' + (metaBits.length ? esc(metaBits.join(' · ')) : '未绑定邮箱') + '</div>' +
      '<div class="ac-tags">' +
        '<span class="pill green">' + (c.auto_sync ? '自动同步中' : '手动同步') + '</span>' +
        '<span class="pill blue">最近同步 ' + fmtAgo(c.synced_at) + '</span>' +
        (version ? '<span class="pill">v' + esc(version) + '</span>' : '') +
      '</div>' +
      '<div class="ac-actions"><button class="btn primary" data-ac="check-update">' + icon('refresh') + '<span>检查更新</span></button></div>' +
    '</div>' +
    (c.last_error ? '<div class="banner warn">' + esc(c.last_error) + '</div>' : '') +
    '<div class="ac-list">' +
      rowHtml(labelHtml('自动同步', '定时从云端刷新积分、贡献与设备状态'),
        '<label class="switch" title="自动同步"><input type="checkbox" id="acAutoSync"' + (c.auto_sync ? ' checked' : '') + '><span class="track"></span></label>') +
      rowHtml(labelHtml('立即同步', '上次同步：' + fmtAgo(c.synced_at)),
        '<button class="btn sm" data-ac="sync">' + icon('refresh') + '<span>同步</span></button>') +
    '</div>' +
    '<div class="ac-list">' +
      rowHtml(labelHtml('积分总余额', '算力池 ' + fmtNum(cred.earn_balance) + ' · 购买池 ' + fmtNum(cred.purchased_balance)), '<b class="ac-num">' + fmtNum(num(cred.earn_balance) + num(cred.purchased_balance)) + ' 分</b>') +
      rowHtml(labelHtml('累计贡献积分', '已完成 ' + fmtInt(contrib.done_jobs) + ' 单 · 可疑 ' + fmtInt(contrib.suspicious_jobs)), '<b class="ac-num">' + fmtNum(contrib.credits) + ' 分</b>') +
      rowHtml(labelHtml('在线共享节点', '共享模型 ' + esc((contrib.shared_models || []).join(' / ') || '—')), '<b class="ac-num">' + fmtInt(contrib.online_providers) + ' 个</b>') +
      rowHtml(labelHtml('本机节点', '节点名称 ' + esc(c.node_name || '—')),
        c.provider_bound ? '<span class="pill green">自动绑定</span>' : (c.provider_anonymous ? '<span class="pill">匿名共享</span>' : '<span class="pill orange">未绑定</span>')) +
    '</div>' +
    '<div class="ac-list">' +
      rowHtml(labelHtml('设备码', '同一账号可部署多台模型服务，登录即按设备码自动归属'),
        '<code class="mono">' + esc(c.device_code || '—') + '</code><button class="btn sm" data-ac="copy-device-code">' + icon('copy') + '<span>复制</span></button>') +
      rowHtml(labelHtml('归属状态', ''), ownerTag) +
      rowHtml(labelHtml('我的设备', devices.length
        ? devices.map(d => '<span class="pill ' + (d.online ? 'green' : '') + '">' + esc(d.name || d.publicId) + ' · ' + esc(d.status || 'offline') + (d.directEnabled ? ' · 可直接使用' : '') + '</span>').join(' ')
        : '暂无设备，可在云端前端「我的模型设备」签发节点令牌')) +
      rowHtml(labelHtml('设备管理', '本机归属与直接使用'),
        '<button class="btn sm" data-ac="register-device">重新登记</button><button class="btn sm" data-ac="refresh-my-devices">刷新设备列表</button>') +
    '</div>' +
    '<div class="ac-list">' +
      rowHtml(labelHtml('节点 ID', '登录后由系统自动签发并绑定'), '<span class="mono small">' + esc(c.node_public_id || (c.logged_in ? '签发中…' : '登录后自动签发')) + '</span>') +
      rowHtml(labelHtml('绑定方式', ''), '<span class="small">' + (c.provider_bound_mode === 'managed' ? '由登录流程自动签发并绑定，贡献计入积分' : (c.provider_bound_mode === 'anonymous' ? '匿名共享中：登录后自动换发账号凭证，贡献计入积分' : '登录后自动签发，贡献计入积分')) + '</span>') +
      rowHtml(labelHtml('云端节点', ''), providers.length
        ? providers.map(p => '<span class="pill ' + (p.status === 'online' ? 'green' : '') + '">' + esc(p.name || p.publicId) + ' · ' + esc(p.status || 'offline') + '</span>').join(' ')
        : '<span class="small muted">暂无节点</span>') +
    '</div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">最近算力贡献</h3></div><div class="table-wrap"><table class="tbl"><thead><tr><th>时间</th><th>状态</th><th>模型 / 类型</th><th class="num">积分</th><th>备注</th></tr></thead><tbody>' + recentRows + '</tbody></table></div></div>' +
    '<div class="ac-signout"><button class="btn ghost ac-signout-btn" data-ac="logout">退出登录</button></div>';
}

export function paint(c) {
  const box = $('#content');
  c = c || { logged_in: false };
  box.innerHTML = c.logged_in ? loggedInHtml(c) : loggedOutHtml(c);

  box.querySelectorAll('[data-ac]').forEach(btn => btn.addEventListener('click', () => {
    const act = btn.getAttribute('data-ac');
    if (act === 'sync') return syncCloud();
    if (act === 'logout') return logoutCloud();
    if (act === 'copy-device-code') return copyText(c.device_code || '', '设备码已复制');
    if (act === 'register-device') return registerLocalDevice();
    if (act === 'refresh-my-devices') return refreshMyDevices();
    if (act === 'check-update') return checkUpdateClick(btn);
  }));
  const sw = $('#acAutoSync');
  if (sw) sw.addEventListener('change', () => toggleAutoSync(sw.checked));
}
