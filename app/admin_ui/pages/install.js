/* 安装模型：模型权重下载 / zip 导入 / 权重目录配置 的统一入口
 *
 * 设计：模型管理页只负责“加载 / 卸载 / 默认模型 / 服务配置”；权重从哪来统一收敛到本页，
 * 侧栏一级入口（模型 → 安装模型），未安装数量在导航角标提示。
 * 数据来源：
 *   GET  /admin/api/models/download/status   （下载状态 + 模型清单 + 当前权重目录）
 *   GET  /admin/api/models/import/status     （zip 导入状态）
 *   GET  /admin/api/models                   （各模型加载状态，用于已安装模型展示“可加载/就绪”）
 *   PUT  /admin/api/settings/boot            （修改 MODELS_DIR，重启后生效）
 */
import { $, $$, esc, num, fmtBytes, hashStr, toast, icon, isWindowsClient, reloadWhenServiceBack } from '../core/util.js';
import { api } from '../core/api.js';
import { state } from '../core/state.js';
import { openModelImportDialog } from '../core/import_dialog.js';

const DL_PHASE = {
  preparing: '准备中', probing: '探测下载源', downloading: '下载中', verifying: '校验 MD5',
  extracting: '解压中', done: '完成', error: '失败', cancelled: '已取消'
};

const ui = {
  models: [],
  modelsDir: '',
  dirDraft: '',
  dirDirty: false,
  dirChanged: false,
  dl: null,
  imp: null,
  impBusy: false,
  impMsg: '',
  impMsgClass: 'err-text',
  modelState: {},
  timer: null,
  boundRoot: null
};

function modelsList() {
  return Array.isArray(ui.models) ? ui.models : Object.values(ui.models || {});
}

function errText(e) {
  return (e && (e.message || e.error)) || String(e || '未知错误');
}

/* 导航角标：未安装模型数（0 时隐藏） */
function paintBadge() {
  const badge = $('#navInstallBadge');
  if (!badge) return;
  const n = modelsList().filter(m => !m.installed).length;
  if (n > 0) {
    badge.textContent = String(n);
    badge.classList.add('on');
    badge.title = '还有 ' + n + ' 个模型权重未安装';
  } else {
    badge.textContent = '';
    badge.classList.remove('on');
    badge.title = '';
  }
}

function dlRunning() { return !!(ui.dl && ui.dl.running); }
function impRunning() { return !!(ui.imp && ui.imp.running); }
function anyBusy() { return dlRunning() || impRunning() || ui.impBusy; }

/* ---------- 渲染片段 ---------- */
function dirCardHtml() {
  const eff = ui.modelsDir || '';
  const draft = ui.dirDirty ? ui.dirDraft : eff;
  return '<div class="card"><div class="card-head">' +
      '<div><h3 class="card-title">模型权重目录</h3>' +
      '<div class="card-sub">下载与 zip 导入的模型都会解压到这里（每个模型一个子目录）；改目录后需重启服务生效。</div></div>' +
      '<div class="btn-row">' +
        '<button class="btn sm" id="inPickDir">选择目录</button>' +
        '<button class="btn sm" id="inSaveDir">保存目录</button>' +
      '</div>' +
    '</div>' +
    '<div class="row" style="gap:8px;flex-wrap:nowrap">' +
      '<input type="text" id="inDirInput" class="mono" spellcheck="false" placeholder="例如 F:\\models（留空使用应用目录下 models）" value="' + esc(draft) + '">' +
    '</div>' +
    '<div class="row" style="margin-top:8px;gap:8px;align-items:center;flex-wrap:wrap">' +
      '<span class="small muted grow">当前生效目录：<span class="mono">' + esc(eff || '—') + '</span></span>' +
      (ui.dirChanged ? '<span class="pill orange">已保存，需重启服务生效</span>' : '') +
      (ui.dirChanged ? '<button class="btn sm primary" id="inRestart">立即重启服务</button>' : '') +
    '</div>' +
  '</div>';
}

function dlStatusHtml() {
  const st = ui.dl || {};
  if (st.running) {
    const pct = Math.max(1, Math.min(100, num(st.percent)));
    const logs = (st.logs || []).slice(-6);
    return '<div class="banner info" style="display:block"><div class="row-between"><span>正在下载 <b>' +
      esc(st.label || st.key || '模型') + '</b> · ' + esc(DL_PHASE[st.phase] || st.phase || '处理中') +
      '</span><span class="pill blue">' + pct.toFixed(1) + '%</span></div>' +
      '<div style="margin:8px 0">' + meterRow(pct) + '</div>' +
      '<div class="small">' + esc(st.detail || '') + '</div>' +
      (logs.length ? '<pre class="docspre" style="margin-top:8px;max-height:110px">' + esc(logs.join('\n')) + '</pre>' : '') +
      '<div class="btn-row" style="margin-top:8px"><button class="btn sm danger" id="inDlCancel">取消下载</button>' +
      '<span class="small muted">取消后已下载分片保留，下次下载自动续传。</span></div></div>';
  }
  if (st.result === 'ok' || st.result === 'skipped') {
    return '<div class="banner info" style="display:block;background:var(--green-bg);color:#0f6b48">' +
      (st.result === 'skipped'
        ? '模型 ' + esc(st.key || '') + ' 已安装，无需重复下载。'
        : '模型 ' + esc(st.label || st.key || '') + ' 下载并安装完成：' + esc(st.detail || '') + '。可前往「模型管理」加载。') + '</div>';
  }
  if (st.result === 'failed') {
    return '<div class="banner err" style="display:block"><div style="white-space:pre-wrap;word-break:break-word">模型下载失败：' +
      esc(st.error || st.detail || '未知错误') + '</div></div>';
  }
  if (st.result === 'cancelled') {
    return '<div class="banner warn">已取消下载，分片已保留，可随时重试续传。</div>';
  }
  return '';
}

function impStatusHtml() {
  const st = ui.imp || {};
  if (st.running) {
    const pct = Math.max(1, Math.min(100, num(st.percent)));
    const extra = [];
    if (st.files_total) extra.push(num(st.files_done) + '/' + num(st.files_total) + ' 个文件');
    if (st.bytes_total) extra.push(fmtBytes(st.bytes_done) + ' / ' + fmtBytes(st.bytes_total));
    const logs = (st.logs || []).slice(-6);
    return '<div class="banner info" style="display:block"><div class="row-between"><span>正在导入 <b>' +
      esc(st.label || st.key || '模型') + '</b></span><span class="pill blue">' + pct.toFixed(1) + '%</span></div>' +
      '<div style="margin:8px 0">' + meterRow(pct) + '</div>' +
      '<div class="small">' + esc(st.detail || '处理中…') + (extra.length ? ' · ' + esc(extra.join(' · ')) : '') + '</div>' +
      (logs.length ? '<pre class="docspre" style="margin-top:8px;max-height:110px">' + esc(logs.join('\n')) + '</pre>' : '') +
      '<div class="btn-row" style="margin-top:8px"><button class="btn sm danger" id="inImpCancel">取消导入</button></div></div>';
  }
  if (st.result === 'ok') {
    return '<div class="banner info" style="display:block;background:var(--green-bg);color:#0f6b48">导入完成：<span class="mono">' +
      esc(st.target || st.dirname || '') + '</span>。可前往「模型管理」加载。</div>';
  }
  if (st.result === 'failed') {
    return '<div class="banner err" style="display:block">导入失败：' + esc(st.error || st.detail || '未知错误') + '</div>';
  }
  if (st.result === 'cancelled') {
    return '<div class="banner warn">已取消导入，临时文件已清理。</div>';
  }
  return '';
}

function meterRow(pct) {
  return '<div class="bar-track" style="margin:0"><div class="bar-fill p' + Math.round(Math.max(0, Math.min(100, pct)) / 10) * 10 + '" style="width:' + Math.max(0, Math.min(100, pct)) + '%"></div></div>';
}

function modelRowHtml(m) {
  const dl = ui.dl || {}, im = ui.imp || {};
  const installing = dlRunning() && dl.key === m.key;
  const importing = impRunning() && im.key === m.key;
  const busy = anyBusy();
  const ms = ui.modelState[m.key] || {};
  const loaded = ms.state === 'ready';
  const loading = ms.state === 'loading';
  const baseLabel = String(m.label || m.key).split('（')[0];
  const status = m.installed
    ? '<span class="pill green">已安装</span>'
    : '<span class="pill orange">未安装</span>';
  const loadState = !m.installed ? ''
    : (loaded ? '<span class="pill blue">已加载</span>' : (loading ? '<span class="pill purple">加载中</span>' : ''));
  const zipNote = m.zip_bytes ? '压缩包约 ' + fmtBytes(m.zip_bytes) : '';
  const actions =
    '<button class="btn sm' + (m.installed ? '' : ' primary') + '" data-dl="' + esc(m.key) + '"' +
      ((busy || installing || importing) ? ' disabled' : '') + '>' +
      (installing ? '下载中…' : (m.installed ? '重新下载' : '在线下载')) + '</button>' +
    '<button class="btn sm" data-imp="' + esc(m.key) + '"' + (busy ? ' disabled' : '') + '>' +
      (importing ? '导入中…' : (m.installed ? '重新 zip 导入' : '选择 zip 导入')) + '</button>' +
    (m.installed ? '<button class="btn sm ghost" data-nav="models">去模型管理加载 ' + icon('arrow') + '</button>' : '');
  return '<div class="st-item">' +
    '<div class="st-item-main">' +
      '<div class="st-item-title">' + esc(baseLabel) + ' ' + status + ' ' + loadState +
        (m.kind === 'forward' || m.tier === 'forward' ? ' <span class="pill purple">独立正向</span>' : '') + '</div>' +
      '<div class="st-item-sub"><span class="mono">' + esc(m.key) + '</span> · 目录 <span class="mono">' + esc(m.dirname || '') + '</span>' +
        (zipNote ? ' · ' + esc(zipNote) : '') + '</div>' +
    '</div>' +
    '<div class="st-item-actions">' + actions + '</div></div>';
}

function rowsHtml() {
  const list = modelsList();
  if (!list.length) {
    return '<div class="st-skel"></div><div class="st-skel"></div><div class="st-skel"></div>';
  }
  return list.map(modelRowHtml).join('');
}

function paintContent(force) {
  const box = $('#instRows');
  if (box) {
    const html = rowsHtml();
    const sig = hashStr(html);
    if (force || box.dataset.sig !== sig) { box.innerHTML = html; box.dataset.sig = sig; }
  }
  const st = $('#instStatus');
  if (st) {
    const html = dlStatusHtml() + impStatusHtml() +
      (ui.impMsg ? '<div class="small ' + esc(ui.impMsgClass || 'err-text') + '" style="margin-top:8px">' + esc(ui.impMsg) + '</div>' : '');
    const sig = hashStr(html);
    if (force || st.dataset.sig !== sig) { st.innerHTML = html; st.dataset.sig = sig; }
  }
  const dirCard = $('#instDirCard');
  if (dirCard) {
    const html = dirCardHtml();
    const sig = hashStr(html);
    if (force || dirCard.dataset.sig !== sig) { dirCard.innerHTML = html; dirCard.dataset.sig = sig; }
  }
  paintBadge();
}

/* ---------- 轮询（下载 / 导入运行中） ---------- */
function stopPoll() {
  if (ui.timer) { clearTimeout(ui.timer); ui.timer = null; }
}

function startPoll() {
  stopPoll();
  let fails = 0;
  const tick = async () => {
    ui.timer = null;
    if (state.page !== 'install') return;
    let dl = null, im = null;
    try {
      const results = await Promise.all([
        api('/admin/api/models/download/status').catch(() => null),
        api('/admin/api/models/import/status').catch(() => null)
      ]);
      dl = results[0]; im = results[1];
      if (!dl && !im) { fails += 1; } else { fails = 0; }
    } catch (e) { fails += 1; }
    if (fails > 20) return;
    if (dl) {
      ui.dl = dl;
      if (Array.isArray(dl.models) && dl.models.length) ui.models = dl.models;
      if (dl.models_dir) ui.modelsDir = dl.models_dir;
    }
    if (im) {
      ui.imp = im;
      if (Array.isArray(im.models) && im.models.length) ui.models = im.models;
      if (im.models_dir) ui.modelsDir = im.models_dir;
    }
    paintContent(false);
    // 任务刚结束：刷新一次模型状态（同步已安装列表），并提示
    if (dl && !dl.running && (dl.result === 'ok' || dl.result === 'skipped')) {
      toast(dl.result === 'skipped' ? '模型已安装，无需重复下载' : '模型 ' + (dl.label || dl.key || '') + ' 下载安装完成', 'ok');
      ui.dl = { ...dl, result: '' };
      await refreshAll();
      return;
    }
    if (dl && !dl.running && dl.result === 'failed') {
      toast('模型下载失败：' + (dl.error || '未知错误'), 'error');
      ui.dl = { ...dl, result: '' };
      await refreshAll();
      return;
    }
    if (im && !im.running && im.result === 'ok') {
      toast('模型 ' + (im.label || im.key || '') + ' 导入完成', 'ok');
      ui.imp = { ...im, result: '' };
      await refreshAll();
      return;
    }
    if (im && !im.running && im.result === 'failed') {
      toast('导入失败：' + (im.error || '未知错误'), 'error');
      ui.imp = { ...im, result: '' };
      await refreshAll();
      return;
    }
    if (dlRunning() || impRunning() || ui.impBusy) {
      ui.timer = setTimeout(tick, 1000);
    }
  };
  ui.timer = setTimeout(tick, 800);
}

/* 重新拉取全部状态并重绘（不重建页面骨架） */
async function refreshAll() {
  const [dl, im] = await Promise.all([
    api('/admin/api/models/download/status').catch(() => null),
    api('/admin/api/models/import/status').catch(() => null)
  ]);
  if (state.page !== 'install') return;
  if (dl) {
    ui.dl = dl;
    if (Array.isArray(dl.models) && dl.models.length) ui.models = dl.models;
    if (dl.models_dir) ui.modelsDir = dl.models_dir;
  }
  if (im) ui.imp = im;
  await loadModelStates();
  paintContent(true);
  if (dlRunning() || impRunning()) startPoll();
}

async function loadModelStates() {
  try {
    const data = await api('/admin/api/models');
    const map = {};
    (data.models || []).forEach(m => { map[m.key] = { state: m.state, installed: m.installed, default: m.default }; });
    ui.modelState = map;
  } catch (e) { /* 仅用于展示加载状态，失败不阻塞 */ }
}

/* ---------- 页面加载 ---------- */
export async function load() {
  const box = $('#content');
  if (!$('#instRoot')) {
    box.innerHTML = '<div id="instRoot">' +
      '<div class="card"><div class="card-head">' +
        '<div><h3 class="card-title">安装模型权重</h3>' +
        '<div class="card-sub">权重体积较大（0.2～4.4 GB），不会随安装包自动下载。可对每个模型直接在线下载，或用官方 zip 离线导入；装好后到「模型管理」加载即可调用。</div></div>' +
        '<div class="btn-row">' +
          '<button class="btn sm" id="instRefresh">' + icon('refresh') + '<span>刷新状态</span></button>' +
          '<button class="btn sm ghost" data-nav="models">模型管理 ' + icon('arrow') + '</button>' +
        '</div>' +
      '</div>' +
      '<div class="banner info" style="margin-bottom:0">' + icon('info') +
        '<span class="grow">推荐优先安装 <b>USPTO-50K</b>（约 284 MB，最快可用）；性能更强的 <b>Pistachio</b> 压缩包约 4.2 GB。下载支持断点续传，取消后分片保留；在线下载与 zip 导入互斥，一次只跑一个任务。</span>' +
      '</div></div>' +
      '<div id="instDirCard"></div>' +
      '<div id="instStatus" class="inst-status"></div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">可选模型</h3>' +
        '<span class="card-sub" id="instSummary"></span></div>' +
        '<div class="st-list" id="instRows"></div>' +
      '</div>' +
    '</div>';
    bindEvents();
  }
  const [dl, im] = await Promise.all([
    api('/admin/api/models/download/status').catch(() => null),
    api('/admin/api/models/import/status').catch(() => null)
  ]);
  if (state.page !== 'install') return;
  if (dl) {
    ui.dl = dl;
    if (Array.isArray(dl.models)) ui.models = dl.models;
    if (dl.models_dir) ui.modelsDir = dl.models_dir;
  }
  if (im) {
    ui.imp = im;
    if (!(ui.models || []).length && im.models) ui.models = im.models;
    if (!ui.modelsDir && im.models_dir) ui.modelsDir = im.models_dir;
  }
  const dirInput = $('#inDirInput');
  if (!dirInput || document.activeElement !== dirInput) {
    ui.dirDirty = false;
    ui.dirDraft = ui.modelsDir || '';
  }
  await loadModelStates();
  const sum = $('#instSummary');
  if (sum) {
    const list = modelsList();
    const installedCount = list.filter(m => m.installed).length;
    sum.textContent = list.length ? ('已安装 ' + installedCount + ' / ' + list.length + ' 个') : '';
  }
  paintContent(true);
  if (dlRunning() || impRunning()) startPoll();
}

/* ---------- 事件 ---------- */
async function startDownload(key) {
  const m = modelsList().find(x => x.key === key) || {};
  if (m.installed && !confirm('模型 ' + String(m.label || key).split('（')[0] + ' 已安装。重新在线下载会覆盖现有目录（校验通过后才替换），继续？')) return;
  try {
    const out = await api('/admin/api/models/download', { method: 'POST', body: { key, force: !!m.installed } });
    ui.dl = out;
    if (Array.isArray(out.models) && out.models.length) ui.models = out.models;
    toast('已开始在线下载 ' + String(m.label || key).split('（')[0], 'ok');
    paintContent(true);
    startPoll();
  } catch (err) {
    toast(errText(err), 'error');
  }
}

async function startImport(path, key, force) {
  try {
    const out = await api('/admin/api/models/import', {
      method: 'POST', timeoutMs: 600000,
      body: { path, key: key || 'auto', force: !!force }
    });
    ui.imp = out;
    ui.impMsg = '';
    toast('已开始导入模型 ' + (out.label || out.key || ''), 'ok');
    paintContent(true);
    startPoll();
    return true;
  } catch (err) {
    ui.impMsg = '导入失败：' + errText(err);
    ui.impMsgClass = 'err-text';
    toast(ui.impMsg, 'error');
    paintContent(true);
    return false;
  }
}

async function pickZipFor(key) {
  if (ui.impBusy || impRunning()) return;
  if (!isWindowsClient()) { toast('当前系统不支持原生文件选择，请把 zip 放到模型权重目录后手动解压', 'warn'); return; }
  key = String(key || '').trim();
  if (!/^[A-Za-z0-9_-]{1,40}$/.test(key)) key = '';
  ui.impBusy = true;
  ui.impMsg = '';
  ui.impMsgClass = 'err-text';
  paintContent(true);
  try {
    const out = await api('/admin/api/pick-file', {
      method: 'POST', timeoutMs: 240000,
      body: { initial: '', title: '选择模型压缩包（.zip）', filter: '模型压缩包 (*.zip)|*.zip|所有文件 (*.*)|*.*' }
    });
    if (!out || !out.path) {
      if (out && out.ok === false && !out.cancelled) toast('文件选择不可用：' + (out.reason || '未知错误'), 'error');
      return;
    }
    const dirChangedBefore = !!ui.dirChanged;
    openModelImportDialog({
      path: String(out.path),
      key: key || 'auto',
      modelsDir: ui.modelsDir,
      onUpload: (p, k, f) => startImport(p, k, f),
      onModelsDirChanged: (dir, models, meta) => {
        // 弹窗内点「应用」保存（meta.changed !== false），或取消/关闭时自动还原（meta.changed === false）
        if (dir) { ui.modelsDir = dir; ui.dirDirty = false; ui.dirDraft = dir; }
        if (Array.isArray(models) && models.length) ui.models = models;
        ui.dirChanged = (meta && meta.changed === false) ? dirChangedBefore : true;
        paintContent(true);
        if (state.page === 'install') load();
      }
    });
  } catch (err) {
    ui.impMsg = '文件选择失败：' + errText(err);
    ui.impMsgClass = 'err-text';
    toast(ui.impMsg, 'error');
  } finally {
    ui.impBusy = false;
    if (state.page === 'install') paintContent(true);
  }
}

async function saveDir() {
  const input = $('#inDirInput');
  const dir = (input ? input.value : ui.dirDraft || '').trim();
  if (dir === (ui.modelsDir || '').trim()) { toast('模型权重目录未变化', 'ok'); return; }
  const btn = $('#inSaveDir');
  if (btn) btn.disabled = true;
  try {
    const out = await api('/admin/api/settings/boot', { method: 'PUT', body: { MODELS_DIR: dir } });
    const vals = (out && out.values) || {};
    if (vals.MODELS_DIR && typeof vals.MODELS_DIR.value === 'string') {
      // 留空时后端回填默认目录（应用目录下 models），以保存结果为准
      ui.dirDraft = vals.MODELS_DIR.value;
    }
    ui.dirChanged = (out && out.restart_required || []).some(x => String(x).includes('MODELS_DIR'));
    ui.dirDirty = false;
    toast(ui.dirChanged ? '模型权重目录已保存，重启服务后生效' : '模型权重目录已保存', 'ok');
    paintContent(true);
    if (ui.dirChanged) {
      // 保存后立即刷新一次展示的生效目录（按新目录检查模型安装状态）
      const [dl, im] = await Promise.all([
        api('/admin/api/models/download/status').catch(() => null),
        api('/admin/api/models/import/status').catch(() => null)
      ]);
      if (state.page === 'install') {
        if (dl) { ui.dl = dl; if (Array.isArray(dl.models) && dl.models.length) ui.models = dl.models; if (dl.models_dir) ui.modelsDir = dl.models_dir; }
        if (im) ui.imp = im;
        await loadModelStates();
        paintContent(true);
      }
    }
  } catch (err) {
    toast('保存失败：' + errText(err), 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function pickDir() {
  if (!isWindowsClient()) { toast('当前系统不支持原生目录选择，请直接输入路径', 'warn'); return; }
  const input = $('#inDirInput');
  const initial = (input ? input.value : ui.modelsDir || '').trim();
  const btn = $('#inPickDir');
  if (btn) btn.disabled = true;
  try {
    const out = await api('/admin/api/pick-folder', { method: 'POST', timeoutMs: 240000, body: { initial, title: '选择模型权重目录' } });
    if (out && out.path) {
      ui.dirDraft = String(out.path);
      ui.dirDirty = true;
      const el = $('#inDirInput');
      if (el) { el.value = ui.dirDraft; el.focus(); }
      toast('已选择目录：' + ui.dirDraft + '，点击「保存目录」生效', 'ok');
    } else if (out && out.ok === false) {
      toast('目录选择不可用：' + (out.reason || '未知错误') + '，请直接输入路径', 'error');
    }
  } catch (err) {
    toast('目录选择失败：' + errText(err), 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function restartService() {
  if (!confirm('模型权重目录已修改，需要重启服务后生效。重启会短暂中断服务与正在运行的模型（约 2~3 秒后自动恢复），继续？')) return;
  try {
    const out = await api('/admin/api/service/restart', { method: 'POST', body: {} });
    if (out && out.restarting) {
      toast('正在重启服务，约 2 秒后自动恢复…', 'ok');
      reloadWhenServiceBack();
    }
  } catch (err) {
    toast(errText(err), 'error');
  }
}

function onRootClick(e) {
  const dlBtn = e.target.closest('[data-dl]');
  if (dlBtn) {
    if (dlBtn.disabled) return;
    startDownload(dlBtn.getAttribute('data-dl'));
    return;
  }
  const impBtn = e.target.closest('[data-imp]');
  if (impBtn) {
    if (impBtn.disabled) return;
    pickZipFor(impBtn.getAttribute('data-imp'));
    return;
  }
  if (e.target.closest('#instRefresh')) {
    state.data.install = null;
    refreshAll();
    return;
  }
  if (e.target.closest('#inSaveDir')) { saveDir(); return; }
  if (e.target.closest('#inPickDir')) { pickDir(); return; }
  if (e.target.closest('#inRestart')) { restartService(); return; }
  if (e.target.closest('#inDlCancel')) {
    const btn = e.target.closest('#inDlCancel');
    if (btn.disabled) return;
    btn.disabled = true;
    api('/admin/api/models/download/cancel', { method: 'POST', body: {} })
      .then(() => toast('正在取消下载，已下载分片会保留', 'warn'))
      .catch(err => { toast(errText(err), 'error'); btn.disabled = false; });
    return;
  }
  if (e.target.closest('#inImpCancel')) {
    const btn = e.target.closest('#inImpCancel');
    if (btn.disabled) return;
    btn.disabled = true;
    api('/admin/api/models/import/cancel', { method: 'POST', body: {} })
      .then(() => toast('正在取消导入并清理临时文件…', 'warn'))
      .catch(err => { toast(errText(err), 'error'); btn.disabled = false; });
  }
}

function bindEvents() {
  const root = $('#instRoot');
  if (!root) return;
  if (root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', onRootClick);
  root.addEventListener('input', e => {
    if (e.target.id === 'inDirInput') {
      ui.dirDraft = e.target.value;
      ui.dirDirty = true;
    }
  });
}

/* 离开页面：停止下载/导入状态轮询（回到本页 load() 会按 running 恢复） */
export function teardown() {
  stopPoll();
}
