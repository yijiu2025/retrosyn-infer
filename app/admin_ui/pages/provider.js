/* 算力共享：唯一主控开关、跟随云端地址、配置模型来源与真实今日口径 */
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

export function paint(data) {
  const box = $('#content');
  if (!$('#pvRoot')) { box.innerHTML = '<div id="pvRoot"></div>'; bindEvents(); }
  const root = $('#pvRoot');
  const st = PROVIDER_STATUS[data.status] || { label: data.status, cls: '' };
  const today = data.community_today || {};
  const recent = data.recent || [];
  const activeList = data.active || [];
  const follow = data.server_follows_cloud !== false;
  const enabled = !!data.enabled;

  const banner = data.last_error
    ? '<div class="banner warn">' + esc(data.message || data.last_error) + '</div>'
    : (data.status === 'unauthorized' ? '<div class="banner err">Provider Token 无效或无权限，请重新绑定或填写有效令牌。</div>' : '');

  const activeHtml = activeList.length ? activeList.map(j =>
    '<tr><td class="mono small">' + esc(j.provider_job_id) + '</td><td>' + esc(j.kind) + '</td><td>' + esc(j.model) + '</td>' +
    '<td>' + jobPill(j.status) + '</td><td>' + esc((j.progress || {}).phase || '') + ' ' + num((j.progress || {}).percent) + '%</td></tr>'
  ).join('') : '<tr><td colspan="5"><div class="empty">当前没有执行中的社区任务</div></td></tr>';

  const recentHtml = recent.length ? recent.slice().reverse().map(r =>
    '<div class="log-row"><span class="log-time">' + fmtAgo(r.ts) + '</span>' +
    '<span class="lvl ' + (r.type === 'error' ? 'error' : (r.type === 'warn' ? 'warn' : 'info')) + '">' + esc(r.type) + '</span>' +
    '<span class="grow">' + esc(r.message) + '</span></div>'
  ).join('') : '<div class="empty">暂无记录</div>';

  const configured = data.provider_models_config || [];
  const modelChecks = (data.model_keys || []).map(k =>
    '<label class="check-pill ' + (configured.includes(k) ? 'on' : '') + '" data-pmodel="' + esc(k) + '"><input type="checkbox" ' + (configured.includes(k) ? 'checked' : '') + '>' + esc(k) + '</label>'
  ).join('');

  const html = cloudLineHtml(state.cloud) + banner +
    '<div class="stats-strip">' +
      '<div class="stat"><div class="stat-label">连接状态</div><div class="stat-big"><span class="pill ' + st.cls + '">' + esc(st.label) + '</span></div><div class="stat-foot">' + esc(data.message || '') + '</div></div>' +
      '<div class="stat"><div class="stat-label">后台服务器</div><div class="stat-big">' + esc(data.server || '未配置') + '</div><div class="stat-foot"><span>节点 <b>' + esc(data.node_name || '—') + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">最近心跳 / 接单</div><div class="stat-big">' + (data.last_heartbeat_at ? fmtAgo(data.last_heartbeat_at) : '—') + '</div><div class="stat-foot"><span>接单 <b>' + (data.last_claim_at ? fmtAgo(data.last_claim_at) : '—') + '</b></span><span>可接单 <b>' + (data.accepting ? '是' : '否') + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">今日社区任务</div><div class="stat-big">' + num(today.claimed) + '<small>接单</small></div><div class="stat-foot"><span>完成 <b>' + num(today.done) + '</b></span><span>失败 <b>' + num(today.failed) + '</b></span></div></div></div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">共享算力配置</h3><div class="btn-row">' +
      '<button class="btn primary" id="pvSave">保存配置</button>' +
      '<button class="btn" id="pvRefresh">' + icon('refresh') + '刷新状态</button>' +
      (data.provider_token_set ? '<button class="btn danger" id="pvUnbind">解绑托管令牌</button>' : '') + '</div></div>' +
      '<div class="grid c2">' +
        '<div>' +
          '<div class="field"><label class="switch"><input type="checkbox" id="pvEnabled" ' + (enabled ? 'checked' : '') + '><span class="track"></span><span>启用共享算力</span></label></div>' +
          '<div class="field"><label class="switch"><input type="checkbox" id="pvFollow" ' + (follow ? 'checked' : '') + '><span class="track"></span><span>后台地址跟随云端地址</span></label></div>' +
          '<div class="field"><label>后台服务器地址</label><input type="text" id="pvServer" value="' + esc(data.server || '') + '" placeholder="http://主机:5005">' +
          '<div class="field-hint">可直接编辑；手动填写会自动取消「跟随云端地址」。</div></div>' +
          '<div class="field"><label>Provider Token</label><input type="password" id="pvToken" placeholder="' + (data.provider_token_set ? '已设置（' + esc(data.provider_token_masked || '') + '，留空不修改）' : '后台下发的节点令牌') + '" autocomplete="off"></div>' +
        '</div><div>' +
          '<div class="field"><label>节点名称</label><input type="text" id="pvNode" value="' + esc(data.node_name || '') + '"></div>' +
          '<div class="field"><label class="switch"><input type="checkbox" id="pvIdleOnly" ' + (data.idle_only ? 'checked' : '') + '><span class="track"></span><span>仅空闲时接单</span></label></div>' +
          '<div class="field"><label>注册上报的模型（不选 = 按硬件推荐自动注册）</label><div class="check-list" id="pvModels">' + modelChecks + '</div></div>' +
          '<div class="field"><label>社区任务并发上限</label><input type="number" id="pvMax" min="1" max="4" value="' + num(data.max_concurrency) + '"></div>' +
        '</div></div></div>' +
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

function bindFollowToggle(root) {
  // 事件委托绑定在常驻容器上，避免重绘后监听器挂到已销毁的输入框
  root.addEventListener('change', e => {
    if (e.target.id !== 'pvFollow' || !e.target.checked) return;
    const server = $('#pvServer', root);
    if (server && state.cloud && state.cloud.server) server.value = state.cloud.server;
  });
  // 手动输入后台地址时自动取消跟随，避免「地址跟随」与手填值冲突导致 server_mismatch
  root.addEventListener('input', e => {
    if (e.target.id !== 'pvServer') return;
    const box = $('#pvFollow', root);
    if (box && box.checked && e.target.value.trim() !== ((state.cloud && state.cloud.server) || '')) box.checked = false;
  });
}

function bindEvents() {
  const root = $('#pvRoot');
  if (!root || root.dataset.bound) return;
  root.dataset.bound = '1';
  bindFollowToggle(root);
  root.addEventListener('click', async e => {
    const pill = e.target.closest('[data-pmodel]');
    if (pill) {
      e.preventDefault();
      const cb = pill.querySelector('input');
      cb.checked = !cb.checked;
      pill.classList.toggle('on', cb.checked);
      return;
    }
    if (e.target.closest('#pvRefresh')) {
      try { await api('/admin/api/provider/reconnect', { method: 'POST' }); toast('已刷新共享状态', 'ok'); await loadPage(); }
      catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (e.target.closest('#pvUnbind')) {
      confirmDialog('解绑托管节点令牌', '将关闭共享算力、释放执行中的社区任务、关闭服务端节点共享并撤销托管令牌。', '确认解绑', true, async () => {
        await api('/admin/api/cloud/node/unbind', { method: 'POST' });
        toast('已解绑托管令牌并关闭共享', 'ok');
        await refreshCloudStatus();
        await loadPage();
      });
      return;
    }
    if (e.target.closest('#pvSave')) {
      const enabled = $('#pvEnabled').checked;
      const follow = $('#pvFollow').checked;
      const payload = {
        provider_enabled: enabled,
        provider_idle_only: $('#pvIdleOnly').checked,
        provider_models: $$('#pvModels .check-pill input:checked').map(i => i.closest('.check-pill').getAttribute('data-pmodel')),
        provider_max_concurrency: Math.max(1, Math.min(4, num($('#pvMax').value) || 1)),
        node_name: $('#pvNode').value.trim()
      };
      if (!follow) payload.provider_server = $('#pvServer').value.trim();
      const token = $('#pvToken').value.trim();
      if (token) payload.provider_token = token;
      const doSave = async () => {
        try {
          await api('/admin/api/cloud/server/follow', { method: 'POST', body: { enabled: follow } });
          await api('/admin/api/settings', { method: 'PUT', body: payload });
          toast(enabled ? '已保存并应用共享配置' : '已关闭共享算力，服务端节点共享与托管令牌已同步撤销', 'ok');
          await refreshCloudStatus();
          await loadPage();
        } catch (err) { toast(err.message, 'error'); }
      };
      if (enabled && !(state.cloud && state.cloud.logged_in) && !token) {
        confirmDialog('推荐先登录云端账号', '未登录云端账号时，社区任务贡献与积分无法记录到任何账号；可在「账号与同步」页登录。仍要仅本地启用吗？', '仍然仅本地启用', false, doSave);
        return;
      }
      await doSave();
    }
  });
}
