/* Key 管理：创建、轮换、启停、配额、Key 积分（充值/扣减/流水）与删除（统一弹窗） */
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
  const creditOn = data.key_credit_enabled === true;
  const creditCost = num(data.key_credit_cost);
  const rows = users.length ? users.map(u => {
    const quota = num(u.quotaDaily);
    const pct = quota > 0 ? Math.min(100, num(u.todayCount) / quota * 100) : (u.todayCount > 0 ? 100 : 0);
    const credits = num(u.credits);
    const limited = u.creditLimited === true;
    const creditCell = '<td class="num">' + (limited ? '<b>' + fmtInt(credits) + '</b>' +
      (creditOn && credits <= 0 ? ' <span class="pill red">已耗尽</span>' : '') +
      '<div class="small muted">' + fmtInt(u.creditTotal || 0) + ' 累计充值</div>' : '<span class="small muted">不限额</span>') + '</td>';
    return '<tr><td><b>' + esc(u.name) + '</b><div class="small muted mono">' + esc(u.keyHint) + '</div></td>' +
      '<td>' + (u.disabled ? '<span class="pill red">已停用</span>' : '<span class="pill green">可用</span>') + '</td>' +
      '<td class="num">' + (quota > 0 ? quota : '不限') + '</td>' +
      '<td><label class="switch" title="开启后按积分余额计费，可充值；关闭为不限额账户">' +
      '<input type="checkbox" data-uact="credit-limit" data-id="' + u.id + '"' + (limited ? ' checked' : '') + ' aria-label="积分限制"><span class="track"></span></label></td>' +
      creditCell +
      '<td class="w-meter"><div class="small">' + num(u.todayCount) + (quota > 0 ? ' / ' + quota : '') + ' 次</div>' + meterBar(pct, u.disabled ? 'orange' : 'green') + '</td>' +
      '<td class="num">' + fmtInt(u.totalCount) + '</td><td class="num">' + fmtInt(u.todayDone) + '</td>' +
      '<td class="small muted">' + (u.lastUsedAt ? fmtAgo(u.lastUsedAt) : '—') + '</td>' +
      '<td class="nowrap"><button class="btn sm" data-uact="rotate" data-id="' + u.id + '">轮换</button> ' +
      '<button class="btn sm" data-uact="toggle" data-id="' + u.id + '" data-disabled="' + (u.disabled ? '1' : '0') + '">' + (u.disabled ? '启用' : '停用') + '</button> ' +
      '<button class="btn sm" data-uact="quota" data-id="' + u.id + '" data-quota="' + quota + '">配额</button> ' +
      '<button class="btn sm" data-uact="credits" data-id="' + u.id + '" data-name="' + esc(u.name) + '" data-credits="' + credits + '"' + (limited ? '' : ' disabled title="请先开启积分限制"') + '>积分</button> ' +
      '<button class="btn sm" data-uact="ledger" data-id="' + u.id + '" data-name="' + esc(u.name) + '">流水</button> ' +
      '<button class="btn sm danger" data-uact="delete" data-id="' + u.id + '" data-name="' + esc(u.name) + '">删除</button></td></tr>';
  }).join('') : '<tr><td colspan="10"><div class="empty">还没有 API Key，点击「新建 API Key」创建</div></td></tr>';

  const reveal = state._revealedKey ? '<div class="key-reveal"><div class="grow"><div class="small muted">新密钥（仅展示一次，请立即复制保存）</div><code>' + esc(state._revealedKey) + '</code></div>' +
    '<button class="btn primary sm" data-global="copy-revealed">' + icon('copy') + '<span>复制</span></button><button class="btn sm ghost" id="keyRevealedClose">收起</button></div>' : '';
  const keyRequired = data.api_key_required !== false;

  // 统计条只做信息展示；控制项统一收进下方「策略设置」，避免卡片高度与交互不一致
  box.innerHTML = '<div class="stats-strip">' +
    '<div class="stat"><div class="stat-label">API Key 总数</div><div class="stat-big">' + num(stats.total) + '<small>个</small></div><div class="stat-foot"><span>可用 <b>' + num(stats.active) + '</b></span><span>停用 <b>' + num(stats.disabled) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">今日调用次数</div><div class="stat-big">' + fmtInt(stats.today_requests) + '<small>次</small></div><div class="stat-foot"><span>成功 <b>' + fmtInt(stats.today_done) + '</b></span><span>累计 <b>' + fmtInt(stats.total_requests) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">Key 积分</div><div class="stat-big">' + (creditOn ? '<span class="pill green">已启用</span>' : '<span class="pill orange">未开启</span>') + '</div>' +
      '<div class="stat-foot"><span>限额 Key <b>' + num(stats.credit_limited) + '</b></span><span>余额 <b>' + fmtInt(stats.total_credits) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">访问鉴权</div><div class="stat-big">' + (keyRequired ? '<span class="pill green">强制 API Key</span>' : '<span class="pill orange">本机免 Key</span>') + '</div>' +
      '<div class="stat-foot"><span>本机调用 <b>' + (keyRequired ? '须鉴权' : '免鉴权') + '</b></span></div></div></div>' +
    '<div class="kp-bar">' +
      '<div class="kp-row"><div class="kp-main"><div class="kp-title">强制 API Key</div>' +
        '<div class="kp-sub">' + (keyRequired ? '所有统一接口请求（含本机）须带有效 Key' : '本机回环可匿名调用，不计入任何 Key') + '</div></div>' +
        '<div class="kp-ctrl"><label class="switch" title="强制 API Key">' +
          '<input type="checkbox" id="kpKeyRequired"' + (keyRequired ? ' checked' : '') + ' aria-label="强制 API Key"><span class="track"></span></label></div></div>' +
      '<div class="kp-row"><div class="kp-main"><div class="kp-title">Key 积分</div>' +
        '<div class="kp-sub">' + (creditOn ? '仅已开启「积分限制」的 Key 按余额计费（每次扣 ' + creditCost + ' 分）' : '仅本地 Key 生效，与云端积分不互通') + '</div></div>' +
        '<div class="kp-ctrl">' + (creditOn ? '<button class="btn sm ghost" id="setKeyCreditCost">修改扣分</button>' : '') +
          '<label class="switch" title="Key 积分">' +
          '<input type="checkbox" id="kpKeyCredit"' + (creditOn ? ' checked' : '') + ' aria-label="Key 积分"><span class="track"></span></label></div></div>' +
    '</div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">Key 管理中心</h3><div class="btn-row">' +
      '<button class="btn ghost sm" data-nav="usage">查看用量明细 ' + icon('arrow') + '</button>' +
      '<button class="btn sm" id="uBatchTopup"' + (num(stats.credit_limited) ? '' : ' disabled title="请先给 Key 开启积分限制"') + '>一键充值</button>' +
      '<button class="btn primary" id="uNew">' + icon('plus') + '<span>新建 API Key</span></button></div></div>' + reveal +
      '<div class="table-wrap"><table class="tbl"><thead><tr><th>名称 / 密钥</th><th>状态</th><th class="num">每日配额</th><th>积分限制</th><th class="num">Key 积分</th><th>今日用量</th><th class="num">累计请求</th><th class="num">今日成功</th><th>最近使用</th><th>操作</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
      '<div class="card-foot small muted">不开「积分限制」即为不限额账户，不受积分余额约束、也不能充值。</div></div>';

  $('#keyRevealedClose')?.addEventListener('click', () => { state._revealedKey = ''; paint(data); });
  $('#uNew').addEventListener('click', () => openNewUserModal());
  $('#uBatchTopup')?.addEventListener('click', () => openBatchTopupModal(data));
  $('#kpKeyRequired').addEventListener('change', async e => {
    const input = e.target, next = input.checked;
    const ok = await confirmDialog(next ? '开启强制 API Key' : '临时关闭强制 API Key',
      next ? '开启后所有统一接口请求（含本机）必须带有效 API Key。确定继续？'
           : '关闭后本机回环可匿名调用统一接口，且调用不计入任何 Key。确定临时关闭？',
      '确定', !next, async () => {
        try {
          await api('/admin/api/settings', { method: 'PUT', body: { api_key_required: next } });
          toast(next ? '已开启强制 API Key' : '已关闭强制 API Key', 'ok');
          await loadPage();
        } catch (err) { input.checked = !next; throw err; }
      });
    if (!ok) input.checked = !next;
  });
  $('#kpKeyCredit').addEventListener('change', async e => {
    const input = e.target, next = input.checked;
    const ok = await confirmDialog(next ? '开启 Key 积分' : '关闭 Key 积分',
      next ? '开启后仅已开启「积分限制」的 Key 按余额计费（每次扣 ' + creditCost + ' 分）。确定开启？'
           : '关闭后所有 Key 不再扣积分，已充值积分保留。确定关闭？',
      '确定', false, async () => {
        try {
          await api('/admin/api/settings', { method: 'PUT', body: { key_credit_enabled: next } });
          toast(next ? '已开启 Key 积分' : '已关闭 Key 积分', 'ok');
          await loadPage();
        } catch (err) { input.checked = !next; throw err; }
      });
    if (!ok) input.checked = !next;
  });
  $('#setKeyCreditCost')?.addEventListener('click', () => {
    promptDialog('Key 单次调用扣分', '每次成功调用扣除的积分（整数，0 = 不扣分但余额为 0 仍拒绝调用）', String(creditCost), async raw => {
      await api('/admin/api/settings', { method: 'PUT', body: { key_credit_cost: Math.floor(num(raw)) } });
      toast('已更新 Key 扣分', 'ok');
      await loadPage();
    }, raw => (!/^\d+$/.test(raw) || num(raw) > 100000) ? '请输入 0 ~ 100000 的整数' : '');
  });
  $$('[data-uact="credit-limit"]', box).forEach(input => input.addEventListener('change', async e => {
    const el = e.target, next = el.checked, id = el.getAttribute('data-id');
    const ok = await confirmDialog(next ? '开启积分限制' : '关闭积分限制',
      next ? '开启后该 Key 按积分余额计费，可充值；余额为 0 时拒绝调用。确定开启？'
           : '关闭后该 Key 变为不限额账户，不再扣积分（已充值积分保留）。确定关闭？',
      '确定', !next, async () => {
        try {
          await api('/admin/api/users/' + id, { method: 'PATCH', body: { credit_limited: next } });
          toast(next ? '已开启积分限制' : '已关闭积分限制，恢复不限额', 'ok');
          await loadPage();
        } catch (err) { el.checked = !next; throw err; }
      });
    if (!ok) el.checked = !next;
  }));
  $$('[data-uact]', box).forEach(btn => btn.addEventListener('click', () => {
    const act = btn.getAttribute('data-uact'), id = btn.getAttribute('data-id');
    if (act === 'credit-limit') return;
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
    } else if (act === 'credits') {
      openCreditModal(id, btn.getAttribute('data-name') || '', num(btn.getAttribute('data-credits')));
    } else if (act === 'ledger') {
      openLedgerModal(id, btn.getAttribute('data-name') || '');
    } else if (act === 'delete') {
      confirmDialog('删除 API Key', '删除「' + btn.getAttribute('data-name') + '」的 API Key？使用该 Key 的调用将立即失败。', '确认删除', true, async () => {
        await api('/admin/api/users/' + id, { method: 'DELETE' });
        toast('已删除', 'ok');
        await loadPage();
      });
    }
  }));
}

/** 充值 / 扣减弹窗：正数为充值，负数为扣减 */
function openCreditModal(id, name, balance) {
  openModal('Key 积分充值 · ' + name,
    '<div class="field"><label for="crAmount">积分数量（正数 = 充值，负数 = 扣减）</label><input type="number" id="crAmount" step="1" min="-100000000" max="100000000" value="100" placeholder="例如 1000"></div>' +
    '<div class="field"><label for="crNote">备注（可选，写入积分流水）</label><input type="text" id="crNote" maxlength="200" placeholder="例如 月卡充值 / 活动赠送"></div>' +
    '<p class="small muted">当前余额：<b>' + fmtInt(balance) + '</b> 积分（仅本地有效）</p>',
    '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="crSubmit">确认</button>');
  $('#crSubmit').addEventListener('click', async () => {
    const raw = $('#crAmount').value.trim();
    const amount = Number(raw);
    if (!raw || !Number.isInteger(amount) || amount === 0) { toast('请输入非 0 整数（正数充值，负数扣减）', 'error'); return; }
    const note = ($('#crNote').value || '').trim();
    try {
      const out = await api('/admin/api/users/' + id + '/credits', { method: 'POST', body: { amount, note } });
      closeModal();
      const delta = out.delta === undefined ? amount : out.delta;
      if (delta === 0) { toast('余额已为 0，无需扣减', 'warn'); await loadPage(); return; }
      toast((delta > 0 ? '已充值 ' : '已扣减 ') + fmtInt(Math.abs(delta)) + ' 积分，余额 ' + fmtInt(out.credits), 'ok');
      await loadPage();
    } catch (err) { toast(err.message, 'error'); }
  });
}

/** 一键充值：只给已开启「积分限制」的 Key 各充值固定积分 */
function openBatchTopupModal(data) {
  const users = data.users || [];
  const targets = users.filter(u => u.creditLimited === true);
  const skipped = users.length - targets.length;
  openModal('一键充值 · ' + targets.length + ' 个限额 Key',
    '<div class="field"><label for="btAmount">每个 Key 充值积分</label><input type="number" id="btAmount" step="1" min="1" max="100000000" value="1000"></div>' +
    '<div class="field"><label for="btNote">备注（可选，写入积分流水）</label><input type="text" id="btNote" maxlength="200" placeholder="例如 月度充值"></div>' +
    '<p class="small muted">仅充至 <b>' + targets.length + '</b> 个已开启「积分限制」的 Key；自动跳过 <b>' + skipped + '</b> 个不限额账户。</p>',
    '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="btSubmit">确认充值</button>');
  $('#btSubmit').addEventListener('click', async () => {
    const amount = Number($('#btAmount').value.trim());
    if (!Number.isInteger(amount) || amount < 1 || amount > 100000000) { toast('请输入 1 ~ 100000000 的整数', 'error'); return; }
    try {
      const out = await api('/admin/api/users/batch-credits', { method: 'POST', body: { amount, note: ($('#btNote').value || '').trim() } });
      closeModal();
      toast('已给 ' + out.count + ' 个限额 Key 各充值 ' + fmtInt(out.amount) + ' 分，跳过 ' + out.skipped.length + ' 个不限额账户', 'ok');
      // 批量充值走被动更新：不通过 SSE 广播给其他窗口，只由发起方自己刷新
      await loadPage();
    } catch (err) { toast(err.message, 'error'); }
  });
}

/** 积分流水弹窗 */
function openLedgerModal(id, name) {
  openModal('积分流水 · ' + name, '<div class="small muted">加载中…</div>', '<button class="btn" data-modal-close>关闭</button>');
  api('/admin/api/users/' + id + '/credits?limit=100').then(out => {
    const kinds = { topup: '充值', consume: '调用扣分', refund: '失败退费', adjust: '调整' };
    const rows = (out.ledger || []).map(item =>
      '<tr><td class="small">' + (item.ts ? new Date(item.ts * 1000).toLocaleString('zh-CN', { hour12: false }) : '—') + '</td>' +
      '<td>' + esc(kinds[item.kind] || item.kind) + '</td>' +
      '<td class="num">' + (item.delta > 0 ? '+' : '') + fmtInt(item.delta) + '</td>' +
      '<td class="num">' + fmtInt(item.balanceAfter) + '</td>' +
      '<td class="small muted">' + esc(item.note || item.operator || '') + '</td></tr>'
    ).join('');
    $('#modalBody').innerHTML = '<p class="small muted">当前余额：<b>' + fmtInt(out.user.credits) + '</b>，最近 ' + (out.ledger || []).length + ' 条流水</p>' +
      '<div class="table-wrap"><table class="tbl"><thead><tr><th>时间</th><th>类型</th><th class="num">变动</th><th class="num">余额</th><th>备注</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="5"><div class="empty">暂无积分流水</div></td></tr>') + '</tbody></table></div>';
  }).catch(err => {
    const body = $('#modalBody');
    if (body) body.innerHTML = '<div class="small muted">加载失败：' + esc(err.message) + '</div>';
  });
}

function openNewUserModal() {
  openModal('新建 API Key',
    '<div class="field"><label for="nuName">名称（用于识别调用来源）</label><input type="text" id="nuName" maxlength="60"></div>' +
    '<div class="field"><label for="nuQuota">每日请求配额（0 = 不限）</label><input type="number" id="nuQuota" min="0" max="1000000" value="0"></div>' +
    '<div class="field"><label class="small"><input type="checkbox" id="nuCreditLimited"> 启用积分限制（按积分余额计费，可充值；不开即不限额）</label></div>' +
    '<div class="field" id="nuCreditsField" style="display:none"><label for="nuCredits">初始积分</label><input type="number" id="nuCredits" min="0" max="100000000" value="0"></div>',
    '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="nuCreate">创建</button>');
  $('#nuCreditLimited').addEventListener('change', e => { $('#nuCreditsField').style.display = e.target.checked ? '' : 'none'; });
  $('#nuCreate').addEventListener('click', async () => {
    const name = ($('#nuName').value || '').trim();
    const quota = Math.floor(num($('#nuQuota').value));
    const creditLimited = $('#nuCreditLimited').checked;
    const credits = creditLimited ? Math.floor(num($('#nuCredits').value)) : 0;
    if (!name) { toast('请输入名称', 'error'); return; }
    if (quota < 0 || quota > 1000000) { toast('配额需在 0 ~ 1000000 之间', 'error'); return; }
    if (credits < 0 || credits > 100000000) { toast('初始积分需在 0 ~ 100000000 之间', 'error'); return; }
    try {
      const out = await api('/admin/api/users', { method: 'POST', body: { name, quota_daily: quota, credit_limited: creditLimited, credits } });
      state._revealedKey = out.key;
      closeModal();
      toast('已创建 API Key，请立即复制保存', 'ok');
      await loadPage();
    } catch (err) { toast(err.message, 'error'); }
  });
}
