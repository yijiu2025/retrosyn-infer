/* 账号与同步：整屏工作台 —— 身份与 KPI、积分/贡献明细、同步与更新、设备与节点；界面不展示任何服务器地址 */
import { $, esc, num, fmtInt, fmtNum, fmtAgo, fmtTime, toast, icon, confirmDialog, copyText, cleanMsg } from '../core/util.js';
import { api } from '../core/api.js';
import { state, refreshCloudStatus, updateCloudTopbar, renderIfChanged, loadPage } from '../core/state.js';
import { checkUpdate, showUpdateModal } from '../core/update.js';

let accountVersion = '';
let actionBusy = 0;
let agoTimer = null;

export async function load() {
  const [c, who] = await Promise.all([
    api('/admin/api/cloud/status'),
    api('/admin/api/whoami').catch(() => null)
  ]);
  state.cloud = c;
  updateCloudTopbar();
  if (who) accountVersion = who.version || '';
  if (state.page !== 'account') return;
  state.data.account = { ...c, version: accountVersion };
  renderIfChanged('account', state.data.account);
}

/* 静默刷新：只拉取云端快照，由 state.silentRefresh 做签名比对后按需重绘；
 * 有操作进行中时跳过，避免整页重绘打断按钮忙碌态 / 自动同步开关。 */
export async function silent() {
  if (actionBusy > 0) return state.data.account || null;
  const c = await api('/admin/api/cloud/status');
  if (state.page !== 'account') return null;
  state.cloud = c;
  updateCloudTopbar();
  return { ...c, version: accountVersion };
}

export function teardown() {
  stopAgoTimer();
  actionBusy = 0;
}

export async function syncCloud() {
  try {
    const c = await api('/admin/api/cloud/sync', { method: 'POST' });
    state.cloud = c; updateCloudTopbar();
    toast('云端数据已同步', 'ok');
    if (state.page === 'account' || state.page === 'overview') await loadPage();
  } catch (e) { toast(e.message, 'error'); }
}

async function toggleAutoSync(enabled) {
  const sw = $('#acAutoSync');
  if (sw) sw.disabled = true;
  actionBusy += 1;
  try {
    const c = await api('/admin/api/cloud/auto-sync', { method: 'POST', body: { enabled: !!enabled } });
    state.cloud = c; updateCloudTopbar();
    toast(c.auto_sync ? '已开启自动同步' : '已关闭自动同步', 'ok');
    await loadPage();
  } catch (e) {
    toast(e.message, 'error');
    if (sw && document.body.contains(sw)) sw.disabled = false;
    await loadPage();
  } finally {
    actionBusy = Math.max(0, actionBusy - 1);
  }
}

export function logoutCloud() {
  confirmDialog('退出云端账号', '退出后停止云端同步并撤销节点凭证；本地推理与 API Key 不受影响。', '确认退出', true, async () => {
    actionBusy += 1;
    try {
      const c = await api('/admin/api/cloud/logout', { method: 'POST' });
      state.cloud = c; updateCloudTopbar();
      toast('已退出云端账号', 'ok');
      await refreshCloudStatus();
      await loadPage();
    } finally {
      actionBusy = Math.max(0, actionBusy - 1);
    }
  });
}

export async function registerLocalDevice() {
  try {
    const out = await api('/admin/api/cloud/device/register', { method: 'POST' });
    state.cloud = await api('/admin/api/cloud/status');
    updateCloudTopbar();
    toast(out.ok ? '本机设备已自动归属当前云端账号' : (out.message || '登记失败'), out.ok ? 'ok' : 'error');
    await loadPage();
  } catch (e) { toast(e.message, 'error'); }
}

export async function refreshMyDevices() {
  try {
    const c = await api('/admin/api/cloud/device/my-devices', { method: 'POST' });
    state.cloud = c; updateCloudTopbar();
    toast('已刷新我的模型设备列表', 'ok');
    await loadPage();
  } catch (e) { toast(e.message, 'error'); }
}

/* ---------- 数据格式化 ---------- */
function pickNum(obj, keys, fallback = 0) {
  if (!obj) return fallback;
  for (let i = 0; i < keys.length; i++) {
    const v = obj[keys[i]];
    if (v !== null && v !== undefined && v !== '' && isFinite(Number(v))) return Number(v);
  }
  return fallback;
}
function fmtRate(v) {
  const n = num(v);
  return Number.isInteger(n) ? String(n) : String(+n.toFixed(4));
}
function fmtWhen(v) {
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v === 'number' || /^\d+(\.\d+)?$/.test(String(v))) return fmtTime(Number(v));
  const d = new Date(v);
  if (isNaN(d.getTime())) return String(v).slice(0, 16).replace('T', ' ');
  const p = x => (x < 10 ? '0' + x : '' + x);
  return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}
function roleLabel(u) {
  const roles = u && Array.isArray(u.roles) ? u.roles.map(String) : [];
  if (roles.includes('superadmin')) return '超级管理员';
  if (roles.includes('retrosyn_admin')) return '管理员';
  if (roles.includes('retrosyn_console_viewer')) return '控制台成员';
  return '云端用户';
}
function creditKind(kind, note) {
  const text = String(note || '');
  if (/赠送|礼包|奖励/.test(text)) return '赠送';
  if (/充值|续费|购买/.test(text)) return '充值';
  const map = { topup: '入账', consume: '消费', grant: '赠送', earn: '贡献', adjust: '调整', refund: '退回' };
  return map[String(kind || '').toLowerCase()] || '变动';
}

function avatarHtml(u, name, offline) {
  if (offline) return '<div class="ac-avatar ac-avatar-offline">' + icon('account') + '</div>';
  const pic = (u && (u.avatar || u.avatarUrl || u.avatar_url)) || '';
  if (pic) return '<div class="ac-avatar"><img src="' + esc(pic) + '" alt=""><span class="ac-online-dot"></span></div>';
  const ch = String(name || '?').trim().slice(0, 1).toUpperCase() || '?';
  return '<div class="ac-avatar">' + esc(ch) + '<span class="ac-online-dot"></span></div>';
}

/* ---------- 未登录：本地模式工作台 ---------- */
function loggedOutHtml(c) {
  const version = c.version || '';
  const code = c.device_code || '—';
  return '<div id="acRoot" class="ac-root is-offline">' +
    '<header class="card ac-hero ac-hero-offline">' +
      '<div class="ac-hero-id">' +
        avatarHtml(null, '', true) +
        '<div class="ac-hero-info">' +
          '<div class="ac-hero-name-row"><h2 class="ac-hero-name">未登录云端账号</h2><span class="pill orange">仅本地模式</span></div>' +
          '<div class="ac-hero-meta"><span>本地推理与 API Key 不受影响</span></div>' +
          '<div class="ac-hero-tags"><span class="pill green"><span class="dot green"></span>本地推理可用</span><span class="pill orange">云端记录不归属</span>' +
            (version ? '<span class="pill">v' + esc(version) + '</span>' : '') + '</div>' +
        '</div>' +
      '</div>' +
      '<div class="ac-hero-actions"><button class="btn primary" data-global="cloud-login">' + icon('cloud') + '<span>登录云端账号</span></button></div>' +
    '</header>' +
    '<div class="ac-main ac-main-offline">' +
      '<section class="card ac-card ac-features-card">' +
        '<div class="ac-card-head"><h3 class="ac-card-title">' + icon('star') + ' 登录后可用</h3><span class="pill">本地数据自动保留</span></div>' +
        '<div class="ac-features">' +
          '<div class="ac-feature"><span class="ac-feature-ico primary">' + icon('usage') + '</span><div class="ac-feature-body"><div class="ac-feature-title">积分与贡献</div><div class="ac-feature-desc">自动汇总积分余额、贡献记录与共享节点状态</div></div></div>' +
          '<div class="ac-feature"><span class="ac-feature-ico green">' + icon('provider') + '</span><div class="ac-feature-body"><div class="ac-feature-title">共享算力计积分</div><div class="ac-feature-desc">登录后节点自动归属账号，共享贡献计入积分</div></div></div>' +
          '<div class="ac-feature"><span class="ac-feature-ico blue">' + icon('users') + '</span><div class="ac-feature-body"><div class="ac-feature-title">多设备与节点管理</div><div class="ac-feature-desc">按设备码自动归属，节点凭证自动签发</div></div></div>' +
        '</div>' +
      '</section>' +
      '<section class="card ac-card ac-offline-device">' +
        '<div class="ac-card-head"><h3 class="ac-card-title">' + icon('account') + ' 本机设备</h3><span class="pill green">正常可用</span></div>' +
        '<div class="ac-dev-row"><span class="ac-k">设备码</span><code class="ac-code">' + esc(code) + '</code>' +
          '<button class="btn sm ghost" data-ac="copy-device-code" title="复制设备码">' + icon('copy') + '<span>复制</span></button></div>' +
        '<div class="ac-offline-stats">' +
          '<div class="ac-offline-stat"><span>本地推理</span><span class="pill green">正常可用</span></div>' +
          '<div class="ac-offline-stat"><span>云端积分与贡献</span><span class="pill orange">未归属</span></div>' +
          '<div class="ac-offline-stat"><span>共享节点凭证</span><span class="pill">登录后签发</span></div>' +
        '</div>' +
        '<div class="ac-offline-actions"><button class="btn" data-nav="provider">' + icon('provider') + '<span>前往算力共享</span>' + icon('arrow') + '</button></div>' +
        '<div class="ac-offline-note">免登录可匿名共享；登录后自动签发节点凭证并计入积分</div>' +
      '</section>' +
    '</div>' +
    '<section class="card ac-card ac-steps">' +
      '<div class="ac-card-head"><h3 class="ac-card-title">' + icon('arrow') + ' 三步开启云端同步</h3><span class="pill">约 1 分钟</span></div>' +
      '<div class="ac-steps-grid">' +
        '<div class="ac-step"><span class="ac-step-no">1</span><div class="ac-step-body"><div class="ac-step-title">登录云端账号</div><div class="ac-step-desc">建立云端身份，本机 Key 与模型保持不变</div></div></div>' +
        '<div class="ac-step"><span class="ac-step-no">2</span><div class="ac-step-body"><div class="ac-step-title">自动登记本机设备</div><div class="ac-step-desc">按设备码归属当前账号，节点凭证自动签发</div></div></div>' +
        '<div class="ac-step"><span class="ac-step-no">3</span><div class="ac-step-body"><div class="ac-step-title">开启共享与积分</div><div class="ac-step-desc">共享算力自动累计贡献积分，随时在账号页查看</div></div></div>' +
      '</div>' +
    '</section>' +
  '</div>';
}

/* ---------- 已登录：整屏账号中心 ---------- */
function loggedInHtml(c) {
  const u = c.user || {};
  const cred = c.credits || {};
  const contrib = c.contribution || {};
  const cfg = cred.configValues || {};
  const name = u.name || u.username || u.nickname || u.email || u.uid || '云端用户';
  const email = u.email || '';
  const uid = u.uid || '';
  const roles = roleLabel(u);
  const owner = c.device_owner || {};
  const devices = Array.isArray(c.my_devices) ? c.my_devices : [];
  const providers = Array.isArray(contrib.providers) ? contrib.providers : [];
  const creditRecent = Array.isArray(cred.recent) ? cred.recent : [];
  const contribRecent = Array.isArray(contrib.recent) ? contrib.recent : [];
  const sharedModels = Array.isArray(contrib.shared_models) ? contrib.shared_models.filter(Boolean) : [];
  const version = c.version || '';

  const earn = pickNum(cred, ['earnBalance', 'earn_balance'], 0);
  const purchased = pickNum(cred, ['purchasedBalance', 'purchased_balance'], 0);
  const total = cred.balance !== null && cred.balance !== undefined ? num(cred.balance) : (earn + purchased);
  const onlineProviders = providers.filter(p => p && (p.online || p.status === 'online')).length;
  const onlineCount = pickNum(contrib, ['online_providers'], onlineProviders);

  const baseCost = cred.baseCost || {};
  const predict = baseCost.predict !== undefined ? num(baseCost.predict) : pickNum(cfg, ['base_cost_predict'], 5);
  const search = baseCost.search !== undefined ? num(baseCost.search) : pickNum(cfg, ['base_cost_search'], 20);
  const earnPerSec = cred.earnPerSec !== undefined ? num(cred.earnPerSec) : pickNum(cfg, ['earn_per_sec'], 0.01);
  const dailyCap = cred.dailyEarnCap !== undefined ? num(cred.dailyEarnCap) : pickNum(cfg, ['daily_earn_cap'], 20);
  const maxPerJob = cred.maxEarnPerJob !== undefined ? num(cred.maxEarnPerJob) : pickNum(cfg, ['max_earn_per_job'], 1);

  const bound = !!(c.provider_bound || owner.registered);
  const ownerName = owner.name || owner.public_id || c.node_name || '';
  const ownerPill = bound
    ? '<span class="pill green"><span class="dot green"></span>已归属</span>'
    : (c.provider_anonymous ? '<span class="pill">匿名共享</span>' : '<span class="pill orange">未绑定</span>');
  const bindMode = c.provider_bound_mode === 'managed' ? '自动签发'
    : (c.provider_bound_mode === 'anonymous' ? '匿名共享' : (bound ? '已绑定' : '未绑定'));

  const poolMax = Math.max(earn + purchased, 1);
  const earnPct = Math.max(0, Math.min(100, Math.round(earn / poolMax * 100)));
  const boughtPct = Math.max(0, Math.min(100, Math.round(purchased / poolMax * 100)));

  const creditRows = creditRecent.slice(0, 8).map(r => {
    const note = cleanMsg(r.note || r.error || '') || '—';
    const delta = num(r.delta);
    const bal = r.balanceAfter !== null && r.balanceAfter !== undefined ? '余额 ' + fmtNum(r.balanceAfter) : '';
    const meta = [fmtWhen(r.createdAt || r.created_at), creditKind(r.kind, note)].filter(Boolean).join(' · ');
    return '<div class="ac-entry">' +
      '<div class="ac-entry-main"><div class="ac-entry-title" title="' + esc(note) + '">' + esc(note) + '</div>' +
      '<div class="ac-entry-sub">' + esc(meta) + '</div></div>' +
      '<div class="ac-entry-side"><b class="ac-delta ' + (delta >= 0 ? 'plus' : 'minus') + '">' + (delta > 0 ? '+' : '') + fmtNum(delta) + '</b>' +
        (bal ? '<span class="ac-balance">' + esc(bal) + '</span>' : '') + '</div>' +
    '</div>';
  }).join('');

  const contribRows = contribRecent.slice(0, 8).map(r => {
    const title = r.model || r.kind || '贡献记录';
    const note = cleanMsg(r.error || r.note || '');
    const meta = [fmtWhen(r.createdAt || r.created_at), r.status || '', note].filter(Boolean).join(' · ');
    const delta = num(r.credits);
    return '<div class="ac-entry">' +
      '<div class="ac-entry-main"><div class="ac-entry-title" title="' + esc(title) + '">' + esc(title) + '</div>' +
      '<div class="ac-entry-sub" title="' + esc(meta) + '">' + esc(meta) + '</div></div>' +
      '<div class="ac-entry-side"><b class="ac-delta ' + (delta >= 0 ? 'plus' : 'minus') + '">' + (delta > 0 ? '+' : '') + fmtInt(delta) + '</b><span class="ac-balance">分</span></div>' +
    '</div>';
  }).join('');

  const providerRows = providers.length ? providers.map(p => {
    const online = !!(p && (p.online || p.status === 'online'));
    const bits = [];
    bits.push(p && p.sharedEnabled === false ? '暂停接单' : '共享接单');
    const used = p ? num(p.dailyUsed) : 0;
    const limit = p ? num(p.dailyJobLimit) : 0;
    if (p && p.dailyJobLimit !== null && p.dailyJobLimit !== undefined) {
      bits.push('今日 ' + fmtInt(used) + ' / ' + fmtInt(limit));
    }
    const pct = limit > 0 ? Math.max(0, Math.min(100, Math.round(used / limit * 100))) : 0;
    const pname = (p && (p.name || p.publicId)) || '节点';
    return '<div class="ac-prov">' +
      '<div class="ac-prov-top"><span class="dot ' + (online ? 'green' : '') + '"></span>' +
        '<div class="ac-prov-name">' + esc(pname) + '</div>' +
        '<span class="pill ' + (online ? 'green' : '') + '">' + (online ? '在线' : '离线') + '</span></div>' +
      '<div class="ac-prov-meta">' + esc(bits.join(' · ')) + '</div>' +
      (limit > 0 ? '<div class="ac-prov-bar"><span style="width:' + pct + '%"></span></div>' : '') +
    '</div>';
  }).join('') : '<div class="ac-empty ac-empty-sm"><span class="ac-empty-ico">' + icon('provider') + '</span><span>暂无云端节点</span></div>';

  const sharedChips = sharedModels.length
    ? sharedModels.map(m => '<span class="pill">' + esc(m) + '</span>').join(' ')
    : '<span class="ac-muted">暂无</span>';

  const deviceChips = devices.length ? devices.map(d => {
    const online = !!(d && (d.online || d.status === 'online'));
    const nm = (d && (d.name || d.publicId)) || '设备';
    return '<span class="pill ' + (online ? 'green' : '') + '"><span class="dot ' + (online ? 'green' : '') + '"></span>' + esc(nm) +
      (d && d.directEnabled ? ' · 可直接使用' : '') + '</span>';
  }).join(' ') : '<span class="ac-muted">暂无已登记设备</span>';

  const autoPill = c.auto_sync
    ? '<span class="pill green"><span class="dot green"></span>自动同步中</span>'
    : '<span class="pill"><span class="dot"></span>手动同步</span>';

  return '<div id="acRoot" class="ac-root">' +
    '<header class="card ac-hero">' +
      '<div class="ac-hero-id">' +
        avatarHtml(u, name, false) +
        '<div class="ac-hero-info">' +
          '<div class="ac-hero-name-row"><h2 class="ac-hero-name">' + esc(name) + '</h2><span class="pill blue">' + esc(roles) + '</span>' +
            (version ? '<span class="pill ac-ver-pill">v' + esc(version) + '</span>' : '') + '</div>' +
          '<div class="ac-hero-meta">' +
            (email ? '<span class="ac-email" title="' + esc(email) + '">' + esc(email) + '</span>' : '<span class="ac-muted">未绑定邮箱</span>') +
            (uid ? '<span class="ac-meta-sep">·</span><button type="button" class="ac-meta-copy mono" data-ac="copy-uid" title="复制 UID"><span class="ac-uid-t">UID ' + esc(uid) + '</span>' + icon('copy') + '</button>' : '') +
          '</div>' +
          '<div class="ac-hero-tags">' + autoPill +
            '<span class="ac-sync-inline">最近同步 <b data-ac-ago="' + esc(String(c.synced_at || 0)) + '">' + esc(fmtAgo(c.synced_at)) + '</b></span>' +
          '</div>' +
        '</div>' +
      '</div>' +
      '<div class="ac-kpis">' +
        '<div class="ac-kpi"><span class="ac-kpi-k">可用积分</span><div class="ac-kpi-v"><b>' + fmtNum(total) + '</b><small>分</small></div><span class="ac-kpi-s">购买池 ' + fmtNum(purchased) + ' · 算力池 ' + fmtNum(earn) + '</span></div>' +
        '<div class="ac-kpi"><span class="ac-kpi-k">累计贡献</span><div class="ac-kpi-v"><b>' + fmtNum(contrib.credits) + '</b><small>分</small></div><span class="ac-kpi-s">完成 ' + fmtInt(contrib.done_jobs) + ' 单 · 可疑 ' + fmtInt(contrib.suspicious_jobs) + '</span></div>' +
        '<div class="ac-kpi"><span class="ac-kpi-k">在线节点</span><div class="ac-kpi-v"><b>' + fmtInt(onlineCount) + '</b><small>个</small></div><span class="ac-kpi-s">共享 ' + esc(sharedModels.length ? sharedModels.join(' / ') : '—') + '</span></div>' +
      '</div>' +
    '</header>' +
    (c.last_error ? '<div class="banner warn ac-banner">' + icon('info') + '<span>' + esc(cleanMsg(c.last_error)) + '</span></div>' : '') +
    '<div class="ac-main">' +
      '<section class="card ac-card ac-assets">' +
        '<div class="ac-card-head"><h3 class="ac-card-title">' + icon('usage') + ' 积分与贡献</h3>' +
          '<div class="ac-card-head-right"><span class="ac-hint-pill" title="预测与检索按次扣分；共享算力按贡献积分">预测 ' + fmtRate(predict) + ' 分/次 · 检索 ' + fmtRate(search) + ' 分/次</span></div></div>' +
        '<div class="ac-pools">' +
          '<div class="ac-pool">' +
            '<div class="ac-pool-head"><span>购买池</span><b>' + fmtNum(purchased) + ' <small>分</small></b></div>' +
            '<div class="ac-pool-bar"><span class="buy" style="width:' + boughtPct + '%"></span></div>' +
          '</div>' +
          '<div class="ac-pool">' +
            '<div class="ac-pool-head"><span>算力池</span><b>' + fmtNum(earn) + ' <small>分</small></b></div>' +
            '<div class="ac-pool-bar"><span class="earn" style="width:' + earnPct + '%"></span></div>' +
          '</div>' +
        '</div>' +
        '<div class="ac-rules">' +
          '<span class="ac-rule">贡献 <b>' + fmtRate(earnPerSec) + '</b> 分/秒</span>' +
          '<span class="ac-rule">单任务上限 <b>' + fmtRate(maxPerJob) + '</b> 分</span>' +
          '<span class="ac-rule">每日上限 <b>' + fmtRate(dailyCap) + '</b> 分</span>' +
        '</div>' +
        '<div class="ac-feeds">' +
          '<div class="ac-feed-sec">' +
            '<div class="ac-feed-head"><span class="ac-feed-title">' + icon('usage') + ' 积分明细</span><span class="ac-feed-count">' + fmtInt(creditRecent.length) + '</span></div>' +
            '<div class="ac-feed">' + (creditRows || '<div class="ac-empty"><span class="ac-empty-ico">' + icon('usage') + '</span><span>暂无积分明细</span></div>') + '</div>' +
          '</div>' +
          '<div class="ac-feed-sec">' +
            '<div class="ac-feed-head"><span class="ac-feed-title">' + icon('jobs') + ' 算力贡献</span><span class="ac-feed-count">' + fmtInt(contribRecent.length) + '</span></div>' +
            '<div class="ac-feed">' + (contribRows || '<div class="ac-empty"><span class="ac-empty-ico">' + icon('jobs') + '</span><span>暂无算力贡献记录</span></div>') + '</div>' +
          '</div>' +
        '</div>' +
      '</section>' +
      '<aside class="card ac-card ac-sync">' +
        '<div class="ac-card-head"><h3 class="ac-card-title">' + icon('refresh') + ' 同步与更新</h3>' + autoPill + '</div>' +
        '<div class="ac-sync-last">' +
          '<span class="ac-k">上次同步</span>' +
          '<div class="ac-sync-big"><b data-ac-ago="' + esc(String(c.synced_at || 0)) + '">' + esc(fmtAgo(c.synced_at)) + '</b><span class="ac-sync-exact" title="' + esc(fmtTime(c.synced_at)) + '">' + esc(fmtTime(c.synced_at)) + '</span></div>' +
        '</div>' +
        '<div class="ac-toggle-row">' +
          '<label class="ac-toggle-text" for="acAutoSync"><span class="ac-toggle-title">自动同步</span><span class="ac-toggle-sub">定时刷新积分、贡献与设备状态</span></label>' +
          '<label class="switch" title="自动同步"><input type="checkbox" id="acAutoSync"' + (c.auto_sync ? ' checked' : '') + '><span class="track"></span></label>' +
        '</div>' +
        '<div class="ac-sync-items">' +
          '<div class="ac-sync-item"><span class="ac-sync-item-k">积分与贡献</span><b class="ac-sync-item-v green">已同步</b></div>' +
          '<div class="ac-sync-item"><span class="ac-sync-item-k">设备与节点</span><b class="ac-sync-item-v green">已同步</b></div>' +
          '<div class="ac-sync-item"><span class="ac-sync-item-k">账号凭证</span><b class="ac-sync-item-v green">有效</b></div>' +
        '</div>' +
        '<div class="ac-sync-actions">' +
          '<button class="btn primary" data-ac="sync">' + icon('refresh') + '<span>立即同步</span></button>' +
          '<button class="btn" data-ac="check-update">' + icon('refresh') + '<span>检查更新</span></button>' +
        '</div>' +
        '<div class="ac-sync-foot">' +
          '<span class="ac-ver">本地版本' + (version ? ' <b>v' + esc(version) + '</b>' : '') + '</span>' +
          '<button class="btn sm ghost ac-logout" data-ac="logout">退出登录</button>' +
        '</div>' +
      '</aside>' +
    '</div>' +
    '<section class="card ac-card ac-devices">' +
      '<div class="ac-card-head"><h3 class="ac-card-title">' + icon('provider') + ' 设备与节点</h3>' +
        '<div class="ac-card-head-right">' + ownerPill + '</div></div>' +
      '<div class="ac-dev-grid">' +
        '<div class="ac-dev-block">' +
          '<div class="ac-dev-row"><span class="ac-k">设备码</span><code class="ac-code">' + esc(c.device_code || '—') + '</code>' +
            '<button class="btn sm ghost" data-ac="copy-device-code" title="复制设备码">' + icon('copy') + '<span>复制</span></button></div>' +
          '<div class="ac-dev-row"><span class="ac-k">节点 ID</span><code class="ac-code">' + esc(c.node_public_id || owner.public_id || '—') + '</code>' +
            '<button class="btn sm ghost" data-ac="copy-node-id" title="复制节点 ID"' + ((c.node_public_id || owner.public_id) ? '' : ' disabled') + '>' + icon('copy') + '<span>复制</span></button></div>' +
          '<div class="ac-dev-row"><span class="ac-k">节点名称</span><span class="ac-dev-val">' + esc(c.node_name || ownerName || '—') + '</span></div>' +
          '<div class="ac-dev-row"><span class="ac-k">绑定模式</span><span class="ac-dev-val"><span class="pill ' + (bound ? 'green' : '') + '">' + esc(bindMode) + '</span>' +
            (c.provider_enabled === false ? '<span class="pill orange">共享已暂停</span>' : '') + '</span></div>' +
          '<div class="ac-dev-actions">' +
            '<button class="btn sm" data-ac="register-device">' + icon('refresh') + '<span>重新登记</span></button>' +
            '<button class="btn sm" data-ac="refresh-my-devices">' + icon('refresh') + '<span>刷新设备列表</span></button>' +
          '</div>' +
        '</div>' +
        '<div class="ac-node-block">' +
          '<div class="ac-feed-head"><span class="ac-feed-title">' + icon('provider') + ' 云端节点</span>' +
            '<span class="ac-feed-count' + (onlineCount ? ' green' : '') + '">' + fmtInt(onlineCount) + ' 在线</span></div>' +
          '<div class="ac-prov-list">' + providerRows + '</div>' +
          '<div class="ac-node-foot">' +
            '<div class="ac-node-row"><span class="ac-k">共享模型</span><div class="ac-mydev-val">' + sharedChips + '</div></div>' +
            '<div class="ac-node-row"><span class="ac-k">我的设备</span><div class="ac-mydev-val">' + deviceChips + '</div></div>' +
          '</div>' +
        '</div>' +
      '</div>' +
    '</section>' +
  '</div>';
}

function tickAgo() {
  if (state.page !== 'account') { stopAgoTimer(); return; }
  document.querySelectorAll('#acRoot [data-ac-ago]').forEach(el => {
    const ts = Number(el.getAttribute('data-ac-ago'));
    if (isFinite(ts) && ts > 0) el.textContent = fmtAgo(ts);
  });
}
function startAgoTimer() {
  stopAgoTimer();
  tickAgo();
  agoTimer = setInterval(tickAgo, 1000);
}
function stopAgoTimer() {
  if (agoTimer) { clearInterval(agoTimer); agoTimer = null; }
}

function bindAction(btn, fn) {
  btn.addEventListener('click', async () => {
    if (btn.disabled) return;
    btn.disabled = true;
    btn.classList.add('is-busy');
    actionBusy += 1;
    try { await fn(btn); }
    finally {
      actionBusy = Math.max(0, actionBusy - 1);
      if (document.body.contains(btn)) { btn.disabled = false; btn.classList.remove('is-busy'); }
    }
  });
}

export function paint(c) {
  const box = $('#content');
  c = c || { logged_in: false };
  box.innerHTML = c.logged_in ? loggedInHtml(c) : loggedOutHtml(c);
  const root = $('#acRoot');
  if (!root) return;
  root.querySelectorAll('[data-ac]').forEach(btn => {
    const act = btn.getAttribute('data-ac');
    if (act === 'sync') return bindAction(btn, () => syncCloud());
    if (act === 'logout') { btn.addEventListener('click', () => logoutCloud()); return; }
    if (act === 'check-update') { btn.addEventListener('click', () => checkUpdateClick(btn)); return; }
    if (act === 'copy-device-code') return bindAction(btn, () => copyText(c.device_code || '', '设备码已复制'));
    if (act === 'copy-node-id') return bindAction(btn, () => copyText(c.node_public_id || (c.device_owner && c.device_owner.public_id) || '', '节点 ID 已复制'));
    if (act === 'copy-uid') return bindAction(btn, () => copyText((c.user && c.user.uid) || '', 'UID 已复制'));
    if (act === 'register-device') return bindAction(btn, () => registerLocalDevice());
    if (act === 'refresh-my-devices') return bindAction(btn, () => refreshMyDevices());
  });
  const sw = $('#acAutoSync');
  if (sw) sw.addEventListener('change', () => toggleAutoSync(sw.checked));
  startAgoTimer();
}

async function checkUpdateClick(btn) {
  if (!btn || btn.disabled) return;
  actionBusy += 1;
  try {
    const info = await checkUpdate(true);
    if (!info) { toast('检查更新失败，请稍后重试', 'error'); return; }
    if (info.update_available) showUpdateModal(info);
    else toast('当前已是最新版本' + (info.current ? ' v' + info.current : ''), 'ok');
  } finally {
    actionBusy = Math.max(0, actionBusy - 1);
    if (btn && document.body.contains(btn)) btn.disabled = false;
  }
}
