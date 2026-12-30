/* Key 管理：创建、轮换、启停、配额与删除（统一弹窗） */
import { $, $$, esc, num, fmtInt, fmtAgo, toast, icon, openModal, closeModal, confirmDialog, promptDialog } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, loadPage } from '../core/state.js';
import { meterBar } from '../core/ui.js';

export async function load() {
  const data = await api('/admin/api/users');
  if (state.page !== 'users') return;
  state.data.users = data;
  renderIfChanged('users', data);
}

export function paint(data) {
  const box = $('#content'), users = data.users || [], stats = data.stats || {};
  const rows = users.length ? users.map(u => {
    const quota = num(u.quotaDaily);
    const pct = quota > 0 ? Math.min(100, num(u.todayCount) / quota * 100) : (u.todayCount > 0 ? 100 : 0);
    return '<tr><td><b>' + esc(u.name) + '</b><div class="small muted mono">' + esc(u.keyHint) + '</div></td>' +
      '<td>' + (u.disabled ? '<span class="pill red">已停用</span>' : '<span class="pill green">可用</span>') + '</td>' +
      '<td class="num">' + (quota > 0 ? quota : '不限') + '</td>' +
      '<td class="w-meter"><div class="small">' + num(u.todayCount) + (quota > 0 ? ' / ' + quota : '') + ' 次</div>' + meterBar(pct, u.disabled ? 'orange' : 'green') + '</td>' +
      '<td class="num">' + fmtInt(u.totalCount) + '</td><td class="num">' + fmtInt(u.todayDone) + '</td>' +
      '<td class="small muted">' + (u.lastUsedAt ? fmtAgo(u.lastUsedAt) : '—') + '</td>' +
      '<td class="nowrap"><button class="btn sm" data-uact="rotate" data-id="' + u.id + '">轮换</button> ' +
      '<button class="btn sm" data-uact="toggle" data-id="' + u.id + '" data-disabled="' + (u.disabled ? '1' : '0') + '">' + (u.disabled ? '启用' : '停用') + '</button> ' +
      '<button class="btn sm" data-uact="quota" data-id="' + u.id + '" data-quota="' + quota + '">配额</button> ' +
      '<button class="btn sm danger" data-uact="delete" data-id="' + u.id + '" data-name="' + esc(u.name) + '">删除</button></td></tr>';
  }).join('') : '<tr><td colspan="8"><div class="empty">还没有 API Key，点击「新建 API Key」创建</div></td></tr>';

  const reveal = state._revealedKey ? '<div class="key-reveal"><div class="grow"><div class="small muted">新密钥（仅展示一次，请立即复制保存）</div><code>' + esc(state._revealedKey) + '</code></div>' +
    '<button class="btn primary sm" data-global="copy-revealed">' + icon('copy') + '<span>复制</span></button><button class="btn sm ghost" id="keyRevealedClose">收起</button></div>' : '';
  const keyRequired = data.api_key_required !== false;

  box.innerHTML = '<div class="stats-strip">' +
    '<div class="stat"><div class="stat-label">API Key 总数</div><div class="stat-big">' + num(stats.total) + '<small>个</small></div><div class="stat-foot"><span>可用 <b>' + num(stats.active) + '</b></span><span>停用 <b>' + num(stats.disabled) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">今日调用次数</div><div class="stat-big">' + fmtInt(stats.today_requests) + '<small>次</small></div><div class="stat-foot"><span>成功 <b>' + fmtInt(stats.today_done) + '</b></span><span>累计 <b>' + fmtInt(stats.total_requests) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">访问鉴权</div><div class="stat-big">' + (keyRequired ? '<span class="pill green">强制 API Key</span>' : '<span class="pill orange">本机免 Key</span>') + '</div>' +
      '<div class="stat-foot"><button class="btn sm" id="toggleKeyRequired">' + (keyRequired ? '临时关闭' : '开启强制 Key') + '</button></div></div>' +
    '<div class="stat"><div class="stat-label">调用方式</div><div class="stat-big">Bearer</div><div class="stat-foot"><span>请求头携带 <code>Authorization</code></span></div></div></div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">Key 管理中心</h3><div class="btn-row">' +
      '<button class="btn ghost sm" data-nav="usage">查看用量明细 ' + icon('arrow') + '</button>' +
      '<button class="btn primary" id="uNew">' + icon('plus') + '<span>新建 API Key</span></button></div></div>' + reveal +
      '<div class="table-wrap"><table class="tbl"><thead><tr><th>名称 / 密钥</th><th>状态</th><th class="num">每日配额</th><th>今日用量</th><th class="num">累计请求</th><th class="num">今日成功</th><th>最近使用</th><th>操作</th></tr></thead><tbody>' + rows + '</tbody></table></div></div>';

  $('#keyRevealedClose')?.addEventListener('click', () => { state._revealedKey = ''; paint(data); });
  $('#uNew').addEventListener('click', () => openNewUserModal());
  $('#toggleKeyRequired').addEventListener('click', () => {
    const msg = keyRequired
      ? '关闭后本机回环可匿名调用统一接口，且调用不计入任何 Key。确定临时关闭？'
      : '开启后所有统一接口请求（含本机）必须带有效 API Key，确定继续？';
    confirmDialog(keyRequired ? '临时关闭强制 API Key' : '开启强制 API Key', msg, '确定', keyRequired, async () => {
      await api('/admin/api/settings', { method: 'PUT', body: { api_key_required: !keyRequired } });
      toast(keyRequired ? '已关闭强制 API Key' : '已开启强制 API Key', 'ok');
      await loadPage();
    });
  });
  $$('[data-uact]', box).forEach(btn => btn.addEventListener('click', () => {
    const act = btn.getAttribute('data-uact'), id = btn.getAttribute('data-id');
    if (act === 'rotate') {
      confirmDialog('轮换 API Key', '轮换后旧密钥立即失效，确定继续？', '确认轮换', false, async () => {
        const out = await api('/admin/api/users/' + id + '/rotate', { method: 'POST' });
        state._revealedKey = out.key;
        toast('已轮换，旧密钥已失效', 'ok');
        await loadPage();
      });
    } else if (act === 'toggle') {
      const disabled = btn.getAttribute('data-disabled') === '1';
      api('/admin/api/users/' + id, { method: 'PATCH', body: { disabled: !disabled } })
        .then(() => { toast(disabled ? '已启用' : '已停用', 'ok'); loadPage(); })
        .catch(err => toast(err.message, 'error'));
    } else if (act === 'quota') {
      promptDialog('设置每日配额', '每日请求配额（0 = 不限）', btn.getAttribute('data-quota') || '0', async raw => {
        await api('/admin/api/users/' + id, { method: 'PATCH', body: { quota_daily: Math.floor(num(raw)) } });
        toast('配额已更新', 'ok');
        await loadPage();
      }, raw => (!/^\d+$/.test(raw) || num(raw) > 1000000) ? '请输入 0 ~ 1000000 的整数' : '');
    } else if (act === 'delete') {
      confirmDialog('删除 API Key', '删除「' + btn.getAttribute('data-name') + '」的 API Key？使用该 Key 的调用将立即失败。', '确认删除', true, async () => {
        await api('/admin/api/users/' + id, { method: 'DELETE' });
        toast('已删除', 'ok');
        await loadPage();
      });
    }
  }));
}

function openNewUserModal() {
  openModal('新建 API Key',
    '<div class="field"><label for="nuName">名称（用于识别调用来源）</label><input type="text" id="nuName" maxlength="60"></div>' +
    '<div class="field"><label for="nuQuota">每日请求配额（0 = 不限）</label><input type="number" id="nuQuota" min="0" max="1000000" value="0"></div>',
    '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="nuCreate">创建</button>');
  $('#nuCreate').addEventListener('click', async () => {
    const name = ($('#nuName').value || '').trim();
    const quota = Math.floor(num($('#nuQuota').value));
    if (!name) { toast('请输入名称', 'error'); return; }
    if (quota < 0 || quota > 1000000) { toast('配额需在 0 ~ 1000000 之间', 'error'); return; }
    try {
      const out = await api('/admin/api/users', { method: 'POST', body: { name, quota_daily: quota } });
      state._revealedKey = out.key;
      closeModal();
      toast('已创建 API Key，请立即复制保存', 'ok');
      await loadPage();
    } catch (err) { toast(err.message, 'error'); }
  });
}
