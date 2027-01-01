/* 算力共享：连接状态总览 + 清晰分组的配置表单（不展示任何服务器地址） */
import { $, $$, esc, num, hashStr, fmtAgo, toast, icon, confirmDialog } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, loadPage, refreshCloudStatus } from '../core/state.js';
import { PROVIDER_STATUS, jobPill, cloudLineHtml } from '../core/ui.js';

export async function load() {
  if (!state.cloud) await refreshCloudStatus();
  const data = await api('/admin/api/provider');
  if (state.page !== 'provider') return;
  state.data.provider = data;
  renderIfChanged('provider', data);
}
export const silent = load;

// 历史日志/状态里可能残留地址，渲染前统一兜底折叠（后端新数据已脱敏）
function cleanMsg(text) {
  return String(text == null ? '' : text)
    .replace(/https?:\/\/[^\s，。；;）)，、"']+/g, '后台服务')
    .replace(/\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b/g, '后台服务')
    .replace(/后台服务后台服务/g, '后台服务');
}

export function paint(data) {
  const box = $('#content');
  if (!$('#pvRoot')) { box.innerHTML = '<div id="pvRoot"></div>'; bindEvents(); }
  const root = $('#pvRoot');
  const st = PROVIDER_STATUS[data.status] || { label: data.status, cls: '' };
  const today = data.community_today || {};
  const recent = data.recent || [];
  const activeList = data.active || [];
  const enabled = !!data.enabled;

  const banner = data.last_error
    ? '<div class="banner warn">' + esc(cleanMsg(data.message || data.last_error)) + '</div>'
    : (data.status === 'unauthorized' ? '<div class="banner err">算力节点凭证已失效：会自动重新签发并重连（未登录为匿名凭证，登录后计入账号积分）；也可点击「重新绑定本机节点」立即修复。</div>' : '');

  const activeHtml = activeList.length ? activeList.map(j =>
    '<tr><td class="mono small">' + esc(j.provider_job_id) + '</td><td>' + esc(j.kind) + '</td><td>' + esc(j.model) + '</td>' +
    '<td>' + jobPill(j.status) + '</td><td>' + esc((j.progress || {}).phase || '') + ' ' + num((j.progress || {}).percent) + '%</td></tr>'
  ).join('') : '<tr><td colspan="5"><div class="empty">当前没有执行中的社区任务</div></td></tr>';

  const recentHtml = recent.length ? recent.slice().reverse().map(r =>
    '<div class="log-row"><span class="log-time">' + fmtAgo(r.ts) + '</span>' +
    '<span class="lvl ' + (r.type === 'error' ? 'error' : (r.type === 'warn' ? 'warn' : 'info')) + '">' + esc(r.type) + '</span>' +
    '<span class="grow">' + esc(cleanMsg(r.message)) + '</span></div>'
  ).join('') : '<div class="empty">暂无记录</div>';

  const cloud = state.cloud || {};
  const loggedIn = !!cloud.logged_in;
  const boundMode = cloud.provider_bound_mode || 'none';
  const hasNode = !!(data.provider_bound || data.token_set || loggedIn);
  // 节点凭证自动签发：未登录为匿名算力（不归属、不计积分），登录后自动换发账号节点凭证（计入积分）
  const nodeStateText = !loggedIn
    ? (boundMode === 'anonymous'
      ? '当前未登录：匿名提供算力（不归属账号、不计积分）；登录云端账号后会自动换发账号节点凭证，贡献与积分计入该账号'
      : '未登录也能开启共享算力：会自动签发匿名节点凭证（不归属账号、不计积分）；登录云端账号后自动换发账号节点凭证，贡献与积分计入该账号')
    : (boundMode === 'managed'
      ? '已由当前云端账号自动签发并绑定节点凭证，贡献与积分计入该账号'
      : (boundMode === 'legacy_manual'
        ? '检测到旧版手动令牌：重新登录云端账号后自动替换为账号签发的节点凭证'
        : '已登录，开启共享算力后将自动签发并绑定节点凭证，贡献与积分计入该账号'));
  const nodeStatePill = !loggedIn
    ? (boundMode === 'anonymous'
      ? '<span class="pill">匿名算力 · 不计积分</span>'
      : '<span class="pill">匿名算力 · 登录可计积分</span>')
    : (boundMode === 'managed'
      ? '<span class="pill green">已自动绑定</span>'
      : (boundMode === 'legacy_manual'
        ? '<span class="pill orange">待重新登录</span>'
        : '<span class="pill">开启后自动签发</span>'));

  const runningModels = data.running_models || [];
  const lazyModels = data.lazy_load_models || [];
  const lazyEnabled = data.lazy_load_enabled !== undefined ? !!data.lazy_load_enabled : !!(state.data.models || {}).lazy_load;
  const regModels = data.registered_models || data.models || [];
  const modelsLine = regModels.length
    ? '已注册 <b>' + esc(regModels.join(' / ')) + '</b>'
    : '尚未注册共享模型';
  const runningLine = runningModels.length ? '运行中 <b>' + esc(runningModels.join(' / ')) + '</b>' : '运行中 无';
  const lazyLine = lazyEnabled
    ? (lazyModels.length ? '可懒加载 <b>' + esc(lazyModels.join(' / ')) + '</b>' : '可懒加载 无')
    : '懒加载已关闭';
  // ---- 繁忙度 / 负载（本地任务、模型加载、社区缓冲都会计入；随心跳与领取实时上报云端） ----
  const busy = data.busy || {};
  const busyState = data.busy_state || (busy.busy ? 'busy' : (busy.accepting ? 'open' : 'closed'));
  const busyPill = busyState === 'open'
    ? '<span class="pill green">接单中 · 空闲</span>'
    : (busyState === 'busy'
      ? '<span class="pill orange">繁忙 · ' + esc(busy.reason || data.accepting_reason || '暂不接单') + '</span>'
      : '<span class="pill">不接单</span>');
  const busyReasonText = busyState === 'busy'
    ? (data.accepting_reason || busy.reason || '')
    : (busyState === 'open' ? '本地空闲，正在等待/领取社区任务' : '当前未在线或未启用共享算力');
  const util = Math.max(0, Math.min(100, num(busy.util_pct)));
  const busyCardHtml =
    '<div class="stat"><div class="stat-label">繁忙度</div><div class="stat-big">' + busyPill + '</div>' +
      '<div class="stat-foot"><span>在途 <b>' + num(busy.community_inflight) + ' / ' + num(busy.capacity || ((data.max_concurrency || 1) + (busy.max_queue || 0))) + '</b></span>' +
      '<span>本地在途 <b>' + (num(busy.local_pending) + num(busy.local_running)) + '</b></span>' +
      '<span>加载中 <b>' + num(busy.loading_models) + '</b></span></div>' +
      '<div class="pv-load-bar-wrap"><progress class="pv-load-bar' + (busy.busy ? ' busy' : '') + '" value="' + util + '" max="100"></progress></div>' +
      '<div class="stat-foot pv-load-reason">' + esc(busyReasonText) + '</div></div>';
  const queueByModel = busy.queue_by_model || {};
  const qKeys = Object.keys(queueByModel);
  const qRows = qKeys.length ? qKeys.map(m => {
    const q = queueByModel[m] || {};
    return '<tr><td class="mono small">' + esc(m) + '</td>' +
      '<td class="num">' + (num(q.local) ? '<span class="pill blue">' + num(q.local) + '</span>' : '<span class="muted">0</span>') + '</td>' +
      '<td class="num">' + (num(q.community) ? '<span class="pill purple">' + num(q.community) + '</span>' : '<span class="muted">0</span>') + '</td>' +
      '<td class="num">' + (num(q.community_running) ? '<span class="pill">' + num(q.community_running) + '</span>' : '<span class="muted">0</span>') + '</td></tr>';
  }).join('') : '<tr><td colspan="4"><div class="empty">当前没有排队或执行中的任务</div></td></tr>';
  const html = cloudLineHtml(state.cloud) + banner +
    '<div class="stats-strip pv-stats">' +
      '<div class="stat"><div class="stat-label">连接状态</div><div class="stat-big"><span class="pill ' + st.cls + '">' + esc(st.label) + '</span></div><div class="stat-foot">' + esc(cleanMsg(data.message || '')) + '</div></div>' +
      '<div class="stat"><div class="stat-label">本机节点</div><div class="stat-big">' + esc(data.node_name || '未命名') + '</div><div class="stat-foot"><span>' + modelsLine + '</span><span class="pill ' + (data.online ? 'green' : '') + '">' + (data.online ? '在线' : '离线') + '</span></div>' +
        '<div class="stat-foot pv-model-split"><span>' + runningLine + '</span><span>' + lazyLine + '</span></div></div>' +
      busyCardHtml +
      '<div class="stat"><div class="stat-label">最近心跳 / 接单</div><div class="stat-big">' + (data.last_heartbeat_at ? fmtAgo(data.last_heartbeat_at) : '—') + '</div><div class="stat-foot"><span>接单 <b>' + (data.last_claim_at ? fmtAgo(data.last_claim_at) : '—') + '</b></span><span>可接单 <b>' + (data.accepting ? '是' : '否') + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">今日社区任务</div><div class="stat-big">' + num(today.claimed) + '<small>接单</small></div><div class="stat-foot"><span>完成 <b>' + num(today.done) + '</b></span><span>失败 <b>' + num(today.failed) + '</b></span></div></div></div>' +
    '<div class="card"><div class="card-head"><div><h3 class="card-title">调度与负载</h3>' +
      '<div class="card-sub">执行推理（本地调用 / 模型加载 / 社区任务）时会实时上报繁忙度；云端据此把新任务优先派给更闲的节点</div></div>' +
      '<span class="card-sub">动态压力 <b>' + num(busy.effort).toFixed(1) + '</b></span></div>' +
      '<div class="pv-load-grid">' +
        '<div class="pv-load-item"><span class="pv-load-k">接单状态</span><span class="pv-load-v">' + busyPill + '</span></div>' +
        '<div class="pv-load-item"><span class="pv-load-k">当前判定</span><span class="pv-load-v">' + esc(busyReasonText) + '</span></div>' +
        '<div class="pv-load-item"><span class="pv-load-k">社区执行 / 排队</span><span class="pv-load-v"><b>' + num(busy.community_running) + '</b> 执行 · <b>' + num(busy.community_pending) + '</b> 排队</span></div>' +
        '<div class="pv-load-item"><span class="pv-load-k">本地排队 / 执行</span><span class="pv-load-v"><b>' + num(busy.local_pending) + '</b> 排队 · <b>' + num(busy.local_running) + '</b> 执行</span></div>' +
        '<div class="pv-load-item"><span class="pv-load-k">模型加载中</span><span class="pv-load-v"><b>' + num(busy.loading_models) + '</b> 个</span></div>' +
        '<div class="pv-load-item"><span class="pv-load-k">容量（并发 + 缓冲）</span><span class="pv-load-v"><b>' + num(busy.max_concurrency || data.max_concurrency || 1) + '</b> + <b>' + num(busy.max_queue) + '</b></span></div>' +
        '<div class="pv-load-item"><span class="pv-load-k">本地优先</span><span class="pv-load-v">' + (data.idle_only ? '开启（有本地任务即暂停接单）' : '关闭（本地与社区并行）') + '</span></div>' +
        '<div class="pv-load-item"><span class="pv-load-k">动态压力（effort）</span><span class="pv-load-v"><b>' + num(busy.effort).toFixed(1) + '</b> = 社区在途 + 0.5 × 本地在途</span></div>' +
      '</div>' +
      '<div class="table-wrap"><table class="tbl pv-queue-tbl"><thead><tr><th>模型</th><th class="num">本地排队</th><th class="num">社区排队</th><th class="num">社区执行中</th></tr></thead><tbody>' + qRows + '</tbody></table></div></div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">共享算力配置</h3><div class="btn-row">' +
      '<button class="btn primary" id="pvSave">保存配置</button>' +
      '<button class="btn" id="pvRefresh">' + icon('refresh') + '<span>刷新状态</span></button>' +
      (hasNode ? '<button class="btn danger" id="pvUnbind">解绑节点</button>' : '') + '</div></div>' +
      '<div class="pv-form">' +
        '<div class="pv-sec">' +
          '<div class="pv-sec-title">接入</div>' +
          '<div class="pv-switch-row"><span class="pv-switch-main"><b>启用共享算力</b><span class="pv-switch-sub">默认开启；未登录自动申请匿名节点凭证（不计积分），登录后自动换发账号凭证（计入积分），后台地址跟随云端账号</span></span>' +
            '<label class="switch"><input type="checkbox" id="pvEnabled"' + (enabled ? ' checked' : '') + '><span class="track"></span></label></div>' +
          '<div class="pv-field"><div class="pv-field-label"><span>节点凭证</span>' + nodeStatePill + '</div>' +
            '<div class="pv-field-sub">' + esc(nodeStateText) +
            (!loggedIn ? ' <button class="btn sm" data-global="cloud-login">登录云端账号</button>' : '') + '</div></div>' +
          '<div class="pv-field"><div class="pv-field-label"><span>绑定方式</span><span class="pill">自动</span></div>' +
            '<div class="pv-field-sub">节点凭证由流程自动签发，不展示、不可手动填写：未登录为匿名算力（不归属、不计积分），登录后自动换发账号节点凭证（贡献计入积分）；关闭共享或退出登录会自动撤销。共享算力使用节点令牌而非本地 API Key：节点主动轮询领取任务，结果完成后主动上报，不需要本地 API Key。</div></div>' +
        '</div>' +
        '<div class="pv-sec">' +
          '<div class="pv-sec-title">节点</div>' +
          '<div class="pv-field"><div class="pv-field-label"><span>节点名称</span><span class="pill">系统分配</span></div>' +
            '<div class="pv-field-value"><b>' + esc(data.node_name || '本机算力节点') + '</b></div>' +
            '<div class="pv-field-sub">由系统统一分配（主机名），不支持自定义。</div></div>' +
          '<div class="pv-switch-row"><span class="pv-switch-main"><b>仅空闲时接单</b><span class="pv-switch-sub">本机有推理任务时暂停领取社区任务</span></span>' +
            '<label class="switch"><input type="checkbox" id="pvIdleOnly"' + (data.idle_only ? ' checked' : '') + '><span class="track"></span></label></div>' +
          '<div class="field"><label for="pvMax">社区任务并发上限</label><input type="number" id="pvMax" min="1" max="2" value="' + num(Math.min(2, Math.max(1, num(data.max_concurrency) || 1))) + '">' +
            '<div class="field-hint">上限 2：一次最多同时执行 2 个社区任务，防止接太多占着不执行、耽误时间。</div></div>' +
          '<div class="field"><label for="pvQueue">社区任务排队缓冲</label><input type="number" id="pvQueue" min="0" max="8" value="' + num(Math.min(8, Math.max(0, num(busy.max_queue !== undefined ? busy.max_queue : 0)))) + '">' +
            '<div class="field-hint">已领取但尚未开始执行的社区任务缓冲数（0 ~ 8）。0 = 并发槽满即暂停接单，把任务留给其他设备；缓冲越大本机持有越多（在途压力会一并上报云端用于均衡派单）。</div></div>' +
        '</div>' +
        '<div class="pv-sec pv-sec-wide">' +
          '<div class="pv-sec-title">共享算力模型<span class="pv-sec-sub">由模型服务配置统一决定</span></div>' +
          '<div class="pv-field-sub">不再单独勾选「共享的模型」：节点自动上报当前<b>运行中</b>的模型，以及（懒加载开启时）<b>支持懒加载启动</b>的模型；后台优先只派运行中的模型，懒加载模型仅在无可用算力时兜底，极少数情况才派发。可调用范围与懒加载在「<button class="btn sm ghost" data-nav="models">模型管理 → 模型服务配置</button>」中设置，避免重复配置。</div>' +
        '</div>' +
      '</div></div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">执行中的社区任务</h3><span class="card-sub">' + activeList.length + ' 个</span></div>' +
      '<div class="table-wrap"><table class="tbl"><thead><tr><th>后台 Job ID</th><th>类型</th><th>模型</th><th>状态</th><th>进度</th></tr></thead><tbody>' + activeHtml + '</tbody></table></div></div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">共享连接记录</h3></div>' + recentHtml + '</div>';

  const sig = hashStr(html);
  if (root.dataset.sig === sig) return;
  const active = document.activeElement;
  const editing = active && active !== document.body && root.contains(active) && ['INPUT', 'SELECT', 'TEXTAREA'].includes(active.tagName);
  if (editing) { root.dataset.sig = sig; return; }
  root.innerHTML = html;
  root.dataset.sig = sig;
}

function bindEvents() {
  const root = $('#pvRoot');
  if (!root || root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', async e => {
    if (e.target.closest('#pvRefresh')) {
      try { await api('/admin/api/provider/reconnect', { method: 'POST' }); toast('已刷新共享状态', 'ok'); await loadPage(); }
      catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (e.target.closest('#pvUnbind')) {
      confirmDialog('解绑本机节点', '将关闭共享算力、释放执行中的社区任务、关闭服务端节点共享并撤销本机节点凭证；之后重新开启共享会自动重新签发（登录后计入账号积分）。', '确认解绑', true, async () => {
        await api('/admin/api/cloud/node/unbind', { method: 'POST' });
        toast('已解绑节点并关闭共享算力', 'ok');
        await refreshCloudStatus();
        await loadPage();
      });
      return;
    }
    if (e.target.closest('#pvSave')) {
      const enabled = $('#pvEnabled').checked;
      const payload = {
        provider_enabled: enabled,
        provider_idle_only: $('#pvIdleOnly').checked,
        provider_max_concurrency: Math.max(1, Math.min(2, num($('#pvMax').value) || 1)),
        provider_max_queue: Math.max(0, Math.min(8, num($('#pvQueue') ? $('#pvQueue').value : 0))),
      };
      const doSave = async () => {
        try {
          // 后台地址固定跟随云端账号，界面不提供手动地址
          await api('/admin/api/cloud/server/follow', { method: 'POST', body: { enabled: true } });
          await api('/admin/api/settings', { method: 'PUT', body: payload });
          toast(enabled ? '已保存并应用共享配置' : '已关闭共享算力，已同步关闭服务端的节点共享', 'ok');
          await refreshCloudStatus();
          await loadPage();
        } catch (err) { toast(err.message, 'error'); }
      };
      if (enabled && !loggedIn) toast('未登录也可共享算力：将自动签发匿名节点凭证（不归属账号、不计积分）；登录后自动换发账号凭证计入积分');
      await doSave();
    }
  });
}
