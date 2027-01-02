/* 任务中心：筛选、取消与字段化详情 */
import { $, esc, num, hashStr, fmtMs, fmtDuration, fmtTime, toast, confirmDialog, openModal } from '../core/util.js';
import { api } from '../core/api.js';
import { state, loadPage, renderIfChanged } from '../core/state.js';
import { JOB_STATUS, jobPill, sourcePill, sourceLabel, SOURCE_LABEL, SOURCE_HINT } from '../core/ui.js';

export async function load() {
  const q = state.jobsFilter;
  const data = await api('/admin/api/jobs?status=' + encodeURIComponent(q.status) + '&kind=' + encodeURIComponent(q.kind) + '&source=' + encodeURIComponent(q.source));
  if (state.page !== 'jobs') return;
  state.data.jobs = data;
  renderIfChanged('jobs', data);
}
export async function silent() {
  const q = state.jobsFilter;
  const data = await api('/admin/api/jobs?status=' + encodeURIComponent(q.status) + '&kind=' + encodeURIComponent(q.kind) + '&source=' + encodeURIComponent(q.source));
  return state.page === 'jobs' ? data : null;
}

function detailHtml(d) {
  const rows = [
    ['Job ID', d.job_id], ['状态', d.status], ['类型', d.kind], ['模型', d.model],
    ['来源', d.source ? sourceLabel(d.source) + (SOURCE_HINT[d.source] ? '（' + SOURCE_HINT[d.source] + '）' : '') : ''], ['创建时间', fmtTime(d.created_at)], ['开始时间', fmtTime(d.started_at)],
    ['结束时间', fmtTime(d.finished_at)], ['启动耗时', fmtDuration(d.load_seconds)],
    ['错误码', d.error_code], ['错误信息', d.error]
  ];
  return '<div class="kv">' + rows.map(([k, v]) => '<span class="k">' + esc(k) + '</span><span>' + esc(v === undefined || v === null || v === '' ? '—' : v) + '</span>').join('') + '</div>' +
    '<div class="sep"></div><div class="card-title">请求参数</div><pre class="docspre">' + esc(JSON.stringify(d.params || {}, null, 2)) + '</pre>' +
    (d.result ? '<div class="sep"></div><div class="card-title">结果</div><pre class="docspre">' + esc(JSON.stringify(d.result, null, 2)) + '</pre>' : '');
}

export function paint() {
  const data = state.data.jobs;
  if (!data) return;
  const box = $('#content');
  if (!$('#jbRoot')) {
    box.innerHTML = '<div id="jbRoot"></div>';
    state._jobsFiltersKey = null;
    bindEvents();
  }
  const root = $('#jbRoot');
  const jobs = data.jobs || [], q = data.queue || {}, f = state.jobsFilter;
  const qs = 'status=' + f.status + '&kind=' + f.kind + '&source=' + f.source;
  const rows = jobs.length ? jobs.map(j => {
    const progress = j.progress || {};
    let actions = '';
    if (j.status === 'queued' || j.status === 'running') actions += '<button class="btn sm danger" data-jact="cancel" data-id="' + esc(j.job_id) + '">取消</button> ';
    actions += '<button class="btn sm" data-jact="detail" data-id="' + esc(j.job_id) + '">详情</button>';
    return '<tr><td class="mono small cell-main">' + esc(j.job_id) + '</td><td data-label="类型">' + esc(j.kind) + '</td><td data-label="模型">' + esc(j.model) + '</td>' +
      '<td data-label="来源">' + sourcePill(j.source) + '</td><td data-label="状态">' + jobPill(j.status) + '</td>' +
      '<td class="small muted" data-label="进度">' + esc(progress.phase || '') + ' ' + (j.status === 'running' ? num(progress.elapsed_s).toFixed(0) + 's' : '') + '</td>' +
      '<td class="num small" data-label="调用耗时">' + (j.finished_at && j.started_at ? fmtMs((j.finished_at - j.started_at) * 1000) : '—') + '</td>' +
      '<td class="num small" data-label="启动耗时">' + (j.load_seconds ? fmtDuration(j.load_seconds) : '—') + '</td>' +
      '<td class="small muted" data-label="创建时间">' + fmtTime(j.created_at) + '</td><td class="nowrap cell-actions">' + actions + '</td></tr>';
  }).join('') : '<tr><td colspan="10"><div class="empty">暂无作业</div></td></tr>';

  const html = '<div class="card"><div class="card-head"><h3 class="card-title">任务队列</h3><div class="btn-row">' +
    '<span class="pill blue">执行中 ' + num(q.running) + '</span><span class="pill purple">排队 ' + num(q.queued) + '</span>' +
    '<select id="jbStatus" class="w-code"><option value="">全部状态</option>' + ['queued', 'running', 'done', 'failed', 'cancelled'].map(s =>
      '<option value="' + s + '" ' + (f.status === s ? 'selected' : '') + '>' + (JOB_STATUS[s] ? JOB_STATUS[s].label : s) + '</option>').join('') + '</select>' +
    '<select id="jbKind" class="w-kind"><option value="">全部类型</option>' + ['predict', 'search', 'feasibility', 'forward'].map(s =>
      '<option value="' + s + '" ' + (f.kind === s ? 'selected' : '') + '>' + s + '</option>').join('') + '</select>' +
    '<select id="jbSource" class="w-source" title="sync=同步调用 / api=异步作业 / community=社区任务 / admin=调试调用"><option value="">全部来源</option>' + ['sync', 'api', 'community', 'admin'].map(s =>
      '<option value="' + s + '" ' + (f.source === s ? 'selected' : '') + '>' + esc(SOURCE_LABEL[s] || s) + '</option>').join('') + '</select>' +
    '<button class="btn sm" id="jbApply">筛选</button></div></div>' +
    '<div class="table-wrap"><table class="tbl resp"><thead><tr><th>Job ID</th><th>类型</th><th>模型</th><th>来源</th><th>状态</th><th>进度</th><th class="num">调用耗时</th><th class="num">启动耗时</th><th>创建时间</th><th>操作</th></tr></thead><tbody>' + rows + '</tbody></table></div></div>';

  // 仅筛选条件变化才重建整卡；否则只局部更新 tbody 与计数，避免打断下拉/按钮
  if (state._jobsFiltersKey !== qs) {
    root.innerHTML = html;
    state._jobsFiltersKey = qs;
  } else {
    const tbody = root.querySelector('.table-wrap tbody');
    const rowsSig = hashStr(rows);
    if (tbody && tbody.dataset.sig !== rowsSig) { tbody.innerHTML = rows; tbody.dataset.sig = rowsSig; }
    const c1 = root.querySelector('.btn-row .pill.blue'), c2 = root.querySelector('.btn-row .pill.purple');
    if (c1) c1.textContent = '执行中 ' + num(q.running);
    if (c2) c2.textContent = '排队 ' + num(q.queued);
    ['jbStatus', 'jbKind', 'jbSource'].forEach(id => {
      const el = $('#' + id, root);
      const key = id === 'jbStatus' ? 'status' : (id === 'jbKind' ? 'kind' : 'source');
      if (el && el.value !== f[key]) el.value = f[key];
    });
  }
}

function bindEvents() {
  const root = $('#jbRoot');
  if (!root || root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', async e => {
    if (e.target.closest('#jbApply')) {
      const next = { status: $('#jbStatus').value, kind: $('#jbKind').value, source: $('#jbSource').value };
      const same = Object.keys(next).every(k => next[k] === state.jobsFilter[k]);
      state.jobsFilter = next;
      if (same) { state.sig.jobs = ''; await load(); }
      else { state._jobsFiltersKey = null; await load(); }
      return;
    }
    const btn = e.target.closest('[data-jact]');
    if (!btn) return;
    const act = btn.getAttribute('data-jact'), id = btn.getAttribute('data-id');
    btn.disabled = true;
    try {
      if (act === 'cancel') {
        confirmDialog('取消作业', '确定取消作业 ' + id + '？正在执行的作业将停止。', '确认取消', true, async () => {
          await api('/admin/api/jobs/' + encodeURIComponent(id) + '/cancel', { method: 'POST' });
          toast('已请求取消', 'ok');
          state._jobsFiltersKey = null;
          await load();
        });
        btn.disabled = false;
      } else if (act === 'detail') {
        const detail = await api('/admin/api/jobs/' + encodeURIComponent(id));
        openModal('作业详情 · ' + id.slice(0, 12), detailHtml(detail), '<button class="btn" data-modal-close>关闭</button>');
        btn.disabled = false;
      }
    } catch (err) { toast(err.message, 'error'); btn.disabled = false; }
  });
}
