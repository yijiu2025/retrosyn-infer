/* 模型压缩包校验弹窗：选完 zip 后弹出，展示逐项校验信息与安装路径。
 *
 * 交互：
 * - 逐项校验清单（通过 / 未通过 + 详情）、问题与提示；
 * - 安装路径为「草稿 + 显式应用」：输入框或「选择目录」只改草稿，点「应用」才保存模型权重目录；
 *   保存后提示需重启服务并提供「重启服务」按钮；取消/关闭弹窗未上传时，自动把目录还原为打开弹窗时的值；
 * - 点「上传」才开始真正导入；目标已安装时先弹「覆盖已安装模型」二次确认窗；
 * - 校验未通过时点「上传」只提示第一条问题，不发起导入。
 *
 * 「安装模型」页使用；导入启动后的进度 / 结果仍由该页面自行轮询展示。
 */
import { $, esc, toast, icon, openModal, closeModal, setModalCloseHook, reloadWhenServiceBack } from './util.js';
import { api } from './api.js';

let ui = null;

function trimSlash(p) {
  return String(p || '').trim().replace(/[\\/]+$/, '');
}

function joinTarget(base, dirname) {
  const b = trimSlash(base);
  const d = String(dirname || '').replace(/^[\\/]+/, '');
  if (!d) return b;
  if (!b) return d;
  return b + (b.includes('\\') ? '\\' : '/') + d;
}

/* 由完整安装路径反推「模型权重目录」（去掉末尾的 dirname） */
function deriveBase(target, dirname) {
  const t = trimSlash(target);
  const d = String(dirname || '');
  if (!t) return '';
  if (!d) return t;
  const lower = t.toLowerCase();
  const suffix = d.toLowerCase();
  if (lower.endsWith(suffix)) {
    const rest = t.slice(0, t.length - d.length);
    const trimmed = rest.replace(/[\\/]+$/, '');
    if (rest.length && rest !== t) return trimmed;
  }
  return t;
}

function checksHtml(chk, checking) {
  if (checking) {
    return '<div class="st-progress" style="margin-top:8px"><span class="muted">正在校验压缩包（结构、models.json、权重文件、磁盘余量、官方 MD5）…</span></div>';
  }
  if (!chk) return '';
  const checks = Array.isArray(chk.checks) ? chk.checks : [];
  const problems = Array.isArray(chk.problems) ? chk.problems : [];
  const warnings = Array.isArray(chk.warnings) ? chk.warnings : [];
  if (!checks.length && !problems.length && !warnings.length) return '';
  let html = '<div class="st-progress" style="margin-top:8px">';
  html += '<div class="torch-check-list">' + checks.map(c =>
    '<div class="torch-check-row"><span class="pill ' + (c.ok ? 'green' : 'red') + '">' +
    (c.ok ? '通过' : '未通过') + '</span><span class="' + (c.ok ? '' : 'err-text') + '">' + esc(c.name || '') +
    (c.detail ? '：' + esc(c.detail) : '') + '</span></div>').join('') + '</div>';
  if (problems.length) {
    html += '<div class="err-text torch-check-msg">' + problems.map(p => '<div>• ' + esc(p) + '</div>').join('') + '</div>';
  }
  if (warnings.length) {
    html += '<div class="muted torch-check-msg">' + warnings.map(w => '<div>• ' + esc(w) + '</div>').join('') + '</div>';
  }
  html += '</div>';
  return html;
}

/* 「安装路径」卡片：输入框 + 选择目录 + 应用（选目录/输入只改草稿，点应用才保存） */
function pathCardHtml(st) {
  const dirDisabled = st.dirBusy || st.uploading;
  const base = trimSlash(st.dirInput);
  const applyDisabled = dirDisabled || !base || base === trimSlash(st.modelsDir);
  return '<div class="imp-path">' +
    '<div class="imp-path-head"><span class="imp-path-label">' + icon('folder') + '安装路径</span>' +
      '<span class="small muted">模型会解压到该目录下的模型子目录</span></div>' +
    '<div class="imp-path-line">' +
      '<input type="text" id="impDirInput" class="mono" spellcheck="false" placeholder="模型权重目录，例如 F:\\models" value="' + esc(st.dirInput) + '"' +
      (dirDisabled ? ' disabled' : '') + ' title="可直接修改模型权重目录，或点「选择目录」选择文件夹">' +
      '<button class="btn sm" id="impDirPickBtn"' + (dirDisabled ? ' disabled' : '') + '>' + icon('folder') + (st.dirPicking ? '选择中…' : '选择目录') + '</button>' +
      '<button class="btn sm primary" id="impDirApplyBtn"' + (applyDisabled ? ' disabled' : '') + '>' + (st.dirBusy && !st.dirPicking ? '应用中…' : '应用') + '</button>' +
    '</div>' +
    '<div class="imp-path-foot" id="impPathFoot">' + pathFootHtml(st) + '</div>' +
  '</div>';
}

/* 「安装路径」底部：最终安装位置 + 状态提示 / 重启服务按钮（随输入即时更新，不重绘输入框） */
function pathFootHtml(st) {
  const base = trimSlash(st.dirInput);
  const pending = base !== trimSlash(st.modelsDir);
  let full;
  if (!base) {
    full = '<span class="muted">请填写模型权重目录</span>';
  } else if (st.dirname) {
    const sep = (base || String(st.modelsDir || '')).includes('\\') ? '\\' : '/';
    full = '将安装到 <span class="mono">' + esc(base + sep + st.dirname) + '</span>';
  } else {
    full = '模型权重目录：<span class="mono">' + esc(base) + '</span>';
  }
  let tail = '';
  if (pending) {
    tail += '<span class="small imp-pending">已填写目录，未保存；点击「应用」后生效</span>';
  }
  if (st.changedDir) {
    tail += '<span class="pill orange">已保存，重启服务后生效</span>' +
      '<button class="btn sm primary" id="impRestartBtn"' + (st.restarting ? ' disabled' : '') + '>' + (st.restarting ? '正在重启…' : '重启服务') + '</button>';
  } else if (!pending) {
    tail = '<span class="small muted">修改目录后需点「应用」，重启服务后才生效</span>';
  }
  return '<span class="imp-path-full" title="最终安装目录：模型权重目录 + 模型子目录">' + full + '</span>' +
    '<span class="imp-path-tail">' + tail + '</span>';
}

function dlgBodyHtml() {
  const st = ui;
  if (!st) return '';
  const chk = st.chk;
  let h = '<div id="impDlg">';
  h += '<div class="st-kv"><span class="k">压缩包</span><span class="v mono">' + esc(st.source) + '</span></div>';
  h += '<div>' + checksHtml(chk, st.checking) + '</div>';
  if (st.msg) h += '<div class="small ' + esc(st.msgClass || 'err-text') + '" style="margin-top:8px">' + esc(st.msg) + '</div>';
  h += '<div class="sep" style="margin:12px 0"></div>';
  h += pathCardHtml(st);
  h += '</div>';
  return h;
}

function dlgFootHtml() {
  const st = ui;
  if (!st) return '';
  const dis = !st.chk || st.checking || st.uploading;
  const upLabel = st.uploading ? '正在导入…' : (st.checking ? '校验中…' : '上传');
  return '<button class="btn" data-modal-close id="impCancelBtn"' + (st.uploading ? ' disabled' : '') + '>取消</button>' +
    '<button class="btn primary" id="impUploadBtn"' + (dis ? ' disabled' : '') + '>' + upLabel + '</button>';
}

function clearWide() {
  const card = $('#modal .modal-card');
  if (card) card.classList.remove('wide');
}

function render() {
  const st = ui;
  if (!st || st._confirmOpen) return;
  const body = $('#modalBody'), foot = $('#modalFoot');
  if (!body || !foot) return;
  if (!body.querySelector('#impDlg')) return;  // 当前弹窗内容不是本弹窗（例如被二次确认窗覆盖）
  body.innerHTML = dlgBodyHtml();
  foot.innerHTML = dlgFootHtml();
}

/* 把已保存的模型权重目录还原回 origDir（取消 / 关闭弹窗未上传时调用） */
async function restoreModelsDir(origDir, cur) {
  const target = trimSlash(origDir || '');
  try {
    await api('/admin/api/settings/boot', { method: 'PUT', body: { MODELS_DIR: target } });
  } catch (e) {
    if (cur && cur.onModelsDirChanged) {
      try { cur.onModelsDirChanged(cur.modelsDir, null, { changed: true }); } catch (e2) { /* 忽略 */ }
    }
    return false;
  }
  let dir = target;
  let models = null;
  try {
    const s = await api('/admin/api/models/import/status');
    if (s && s.models_dir) dir = trimSlash(s.models_dir);
    if (s && s.models) models = s.models;
  } catch (e) { /* 状态拉取失败时以还原目标为准 */ }
  if (cur) {
    cur.modelsDir = dir;
    cur.dirInput = dir;
    cur.changedDir = false;
    if (cur.onModelsDirChanged) {
      try { cur.onModelsDirChanged(dir, models, { changed: false, rolledBack: true }); } catch (e) { /* 忽略 */ }
    }
  }
  return true;
}

function showDialog() {
  const st = ui;
  if (!st) return;
  st._confirmOpen = false;
  setModalCloseHook(() => {
    const cur = ui;
    ui = null;
    clearWide();
    if (!cur || cur.uploading || cur._confirmOpen) return;
    if (cur.changedDir) {
      const orig = cur.origDir;
      restoreModelsDir(orig, cur).then(ok => {
        toast(ok ? '已取消导入，模型权重目录已还原为原值' : '模型权重目录还原失败，请到「系统设置」检查', ok ? 'ok' : 'error');
      });
    }
  });
  openModal('模型压缩包校验', dlgBodyHtml(), dlgFootHtml());
  const card = $('#modal .modal-card');
  if (card) card.classList.add('wide');
}

function confirmForce(label, target) {
  return new Promise(resolve => {
    let decided = false;
    setModalCloseHook(null);
    clearWide();
    openModal('覆盖已安装模型',
      '<p>模型 <b>' + esc(label || '') + '</b> 已安装，是否覆盖重装？</p>' +
      '<div class="small muted" style="margin-top:6px">安装路径：<span class="mono">' + esc(target || '—') +
      '</span></div><div class="small muted" style="margin-top:4px">覆盖会替换现有模型目录；解压并校验通过后才替换，失败会保留原目录。</div>',
      '<button class="btn" data-modal-close id="mdImpForceNo">取消</button>' +
      '<button class="btn primary" data-modal-close id="mdImpForceYes">覆盖重装</button>');
    const finish = v => { if (decided) return; decided = true; setModalCloseHook(null); resolve(v); };
    const yes = $('#mdImpForceYes');
    if (yes) yes.addEventListener('click', () => finish(true));
    setModalCloseHook(() => finish(false));
  });
}

async function runCheck(cur) {
  if (!cur || cur !== ui) return;
  cur.checking = true;
  cur.msg = '';
  cur.msgClass = 'err-text';
  render();
  let chk = null;
  try {
    chk = await api('/admin/api/models/import/check', {
      method: 'POST', timeoutMs: 600000,
      body: { path: cur.source, key: cur.key || 'auto', force: false }
    });
  } catch (err) {
    if (cur !== ui) return;
    cur.checking = false;
    cur.chk = { ok: false, checks: [], problems: [], warnings: [] };
    cur.msg = '校验失败：' + (err.message || err);
    toast(cur.msg, 'error');
    render();
    return;
  }
  if (cur !== ui) return;
  cur.checking = false;
  cur.chk = chk || { ok: false, checks: [], problems: [], warnings: [] };
  const detected = cur.chk.key && cur.chk.key !== 'auto' ? String(cur.chk.key) : '';
  if (detected) cur.key = detected;
  cur.dirname = String(cur.chk.dirname || cur.dirname || '');
  cur.label = String(cur.chk.label || cur.label || cur.key || '');
  if (cur.chk.target) cur.target = String(cur.chk.target);
  else cur.target = joinTarget(cur.modelsDir, cur.dirname);
  if (!cur.modelsDir && cur.target) cur.modelsDir = deriveBase(cur.target, cur.dirname);
  if (!cur.origDir) cur.origDir = cur.modelsDir;
  if (!cur._draftTouched) cur.dirInput = cur.modelsDir;
  render();
  if (!cur.chk.ok) {
    const probs = Array.isArray(cur.chk.problems) ? cur.chk.problems : [];
    const already = !!(cur.chk.code === 'ALREADY_INSTALLED' || cur.chk.installed);
    if (probs.length && !already) toast('模型压缩包校验未通过：' + probs[0], 'error');
  }
}

/* 草稿变更后的局部刷新：只重建「安装路径」底部与「应用」按钮状态（不重绘输入框，保留焦点/光标） */
function updatePathFoot() {
  const cur = ui;
  if (!cur) return;
  const foot = $('#impPathFoot');
  if (foot) foot.innerHTML = pathFootHtml(cur);
  const applyBtn = $('#impDirApplyBtn');
  if (applyBtn) {
    const base = trimSlash(cur.dirInput);
    applyBtn.disabled = !!(cur.dirBusy || cur.uploading || !base || base === trimSlash(cur.modelsDir));
  }
}

async function applyDir() {
  const cur = ui;
  if (!cur || cur.dirBusy || cur.uploading) return;
  const input = $('#impDirInput');
  const raw = (input ? input.value : cur.dirInput || '').trim();
  const dir = trimSlash(raw);
  cur.dirInput = dir;
  cur._draftTouched = true;
  if (!dir) {
    cur.msg = '请填写模型权重目录';
    cur.msgClass = 'err-text';
    render();
    toast(cur.msg, 'error');
    return;
  }
  if (dir === trimSlash(cur.modelsDir)) {
    cur.msg = '模型权重目录未变化';
    cur.msgClass = 'muted';
    render();
    return;
  }
  const orig = cur.origDir || cur.modelsDir;
  cur.dirBusy = true;
  cur.msg = '';
  cur.msgClass = 'err-text';
  render();
  try {
    const out = await api('/admin/api/settings/boot', { method: 'PUT', body: { MODELS_DIR: dir } });
    let saved = dir;
    const vals = (out && out.values) || {};
    if (vals.MODELS_DIR && typeof vals.MODELS_DIR.value === 'string' && vals.MODELS_DIR.value) {
      saved = trimSlash(vals.MODELS_DIR.value);
    }
    if (cur !== ui) {
      // 保存途中弹窗已被关闭：还原为打开弹窗时的目录，避免后台残留改动
      await restoreModelsDir(orig, cur);
      return;
    }
    cur.modelsDir = saved;
    cur.dirInput = saved;
    cur._draftTouched = false;
    cur.changedDir = true;
    cur.dirPicking = false;
    let models = null;
    try {
      const s = await api('/admin/api/models/import/status');
      if (cur === ui && s && s.models_dir) {
        cur.modelsDir = trimSlash(s.models_dir);
        cur.dirInput = cur.modelsDir;
      }
      if (s && s.models) models = s.models;
    } catch (e) { /* 状态拉取失败时以保存结果为准 */ }
    if (cur !== ui) {
      await restoreModelsDir(orig, cur);
      return;
    }
    if (cur.onModelsDirChanged) {
      try { cur.onModelsDirChanged(cur.modelsDir, models, { changed: true }); } catch (e) { /* 忽略页面刷新异常 */ }
    }
    cur.dirBusy = false;
    toast('模型权重目录已保存，重启服务后生效', 'ok');
    await runCheck(cur);
  } catch (err) {
    cur.dirBusy = false;
    if (cur !== ui) return;
    cur.msg = '保存失败：' + (err.message || err);
    cur.msgClass = 'err-text';
    toast(cur.msg, 'error');
    render();
  }
}

/* 选择目录：只把路径填入输入框（草稿），不保存；点「应用」后才写入配置 */
async function pickDir() {
  const cur = ui;
  if (!cur || cur.dirBusy || cur.uploading) return;
  const input = $('#impDirInput');
  const initial = trimSlash((input ? input.value : cur.dirInput) || cur.modelsDir || '');
  cur.dirBusy = true;
  cur.dirPicking = true;
  cur.msg = '';
  cur.msgClass = 'err-text';
  render();
  try {
    const out = await api('/admin/api/pick-folder', {
      method: 'POST', timeoutMs: 240000,
      body: { initial, title: '选择模型权重目录' }
    });
    if (cur !== ui) return;
    cur.dirBusy = false;
    cur.dirPicking = false;
    if (out && out.path) {
      cur.dirInput = trimSlash(out.path);
      cur._draftTouched = true;
      render();
      const el = $('#impDirInput');
      if (el) el.focus();
      toast('已选择目录，点击「应用」后才会保存', 'ok');
      return;
    }
    if (out && out.ok === false && !out.cancelled) {
      cur.msg = '目录选择不可用：' + (out.reason || '未知错误') + '，请直接输入路径';
      cur.msgClass = 'err-text';
      toast(cur.msg, 'error');
    }
    render();
  } catch (err) {
    cur.dirBusy = false;
    cur.dirPicking = false;
    if (cur !== ui) return;
    cur.msg = '目录选择失败：' + (err.message || err);
    cur.msgClass = 'err-text';
    toast(cur.msg, 'error');
    render();
  }
}

async function restartService() {
  const cur = ui;
  if (!cur || cur.restarting) return;
  const msg = cur.changedDir
    ? '模型权重目录已修改，需要重启服务后生效。重启会短暂中断服务与正在运行的模型（约 2~3 秒后自动恢复），继续？'
    : '重启服务会短暂中断服务与正在运行的模型（约 2~3 秒后自动恢复），继续？';
  if (!confirm(msg)) return;
  cur.restarting = true;
  cur.msg = '';
  cur.msgClass = 'err-text';
  render();
  try {
    const out = await api('/admin/api/service/restart', { method: 'POST', body: {} });
    if (cur !== ui) return;
    if (out && out.restarting) {
      toast('正在重启服务，约 2 秒后自动恢复…', 'ok');
      reloadWhenServiceBack();
      return;
    }
    cur.restarting = false;
    render();
  } catch (err) {
    if (cur !== ui) return;
    cur.restarting = false;
    cur.msg = '重启失败：' + (err.message || err);
    cur.msgClass = 'err-text';
    toast(cur.msg, 'error');
    render();
  }
}

async function startUpload(cur, force) {
  cur.uploading = true;
  cur.msg = '';
  cur.msgClass = 'err-text';
  showDialog();
  let ok = false;
  try {
    ok = !!(await cur.onUpload(cur.source, cur.key || 'auto', !!force));
  } catch (err) {
    ok = false;
    cur.msg = '导入失败：' + (err.message || err);
  }
  if (cur !== ui) return;
  cur.uploading = false;
  if (ok) {
    ui = null;
    closeModal();
    return;
  }
  if (!cur.msg) {
    cur.msg = '导入未开始，请查看提示后重试';
    cur.msgClass = 'err-text';
  }
  showDialog();
}

async function doUpload() {
  const cur = ui;
  if (!cur || cur.checking || cur.uploading || cur.dirBusy) return;
  const chk = cur.chk;
  if (!chk) return;
  if (chk.ok) {
    await startUpload(cur, false);
    return;
  }
  if (chk.code === 'ALREADY_INSTALLED' || chk.installed) {
    cur._confirmOpen = true;
    const yes = await confirmForce(cur.label || cur.key, cur.target || joinTarget(cur.modelsDir, cur.dirname));
    if (cur !== ui) return;
    cur._confirmOpen = false;
    if (!yes) {
      cur.msg = '已取消覆盖';
      cur.msgClass = 'muted';
      showDialog();
      return;
    }
    await startUpload(cur, true);
    return;
  }
  const probs = Array.isArray(chk.problems) ? chk.problems : [];
  toast('模型压缩包校验未通过：' + (probs[0] || '请查看校验信息'), 'error');
}

function onModalClick(e) {
  if (!ui) return;
  if (e.target.closest('#impDirPickBtn')) { pickDir(); return; }
  if (e.target.closest('#impDirApplyBtn')) { applyDir(); return; }
  if (e.target.closest('#impRestartBtn')) { restartService(); return; }
  if (e.target.closest('#impUploadBtn')) { doUpload(); return; }
}

function onModalInput(e) {
  const cur = ui;
  if (!cur) return;
  if (e.target && e.target.id === 'impDirInput') {
    cur.dirInput = e.target.value;
    cur._draftTouched = true;
    updatePathFoot();
  }
}

function onModalKeydown(e) {
  if (!ui || e.key !== 'Enter') return;
  if (e.target && e.target.id === 'impDirInput') {
    e.preventDefault();
    applyDir();
  }
}

let delegateReady = false;
function ensureDelegate() {
  if (delegateReady) return;
  const m = $('#modal');
  if (!m) return;
  delegateReady = true;
  m.addEventListener('click', onModalClick);
  m.addEventListener('input', onModalInput);
  m.addEventListener('keydown', onModalKeydown);
}

async function initDialog() {
  const cur = ui;
  if (!cur) return;
  if (!cur.modelsDir) {
    try {
      const s = await api('/admin/api/models/import/status');
      if (cur === ui && s && s.models_dir) cur.modelsDir = trimSlash(s.models_dir);
    } catch (e) { /* 忽略，后续以校验结果 target 为准 */ }
  }
  if (cur !== ui) return;
  await runCheck(cur);
}

/* 打开模型压缩包校验弹窗
 * opts: { path, key?, modelsDir?, onUpload(path,key,force)->Promise<boolean>, onModelsDirChanged(dir, models?, meta?) }
 * meta: { changed: true } 应用保存后 / { changed: false, rolledBack: true } 取消关闭还原后
 */
export function openModelImportDialog(opts = {}) {
  const source = String(opts.path || '');
  if (!source) return;
  const initialDir = trimSlash(opts.modelsDir || '');
  ui = {
    source,
    key: String(opts.key || 'auto') || 'auto',
    modelsDir: initialDir,
    origDir: initialDir,
    dirInput: initialDir,
    _draftTouched: false,
    dirname: '',
    label: '',
    target: '',
    chk: null,
    checking: true,
    uploading: false,
    dirBusy: false,
    dirPicking: false,
    restarting: false,
    changedDir: false,
    msg: '',
    msgClass: 'err-text',
    _confirmOpen: false,
    onUpload: typeof opts.onUpload === 'function' ? opts.onUpload : async () => false,
    onModelsDirChanged: typeof opts.onModelsDirChanged === 'function' ? opts.onModelsDirChanged : null
  };
  ensureDelegate();
  showDialog();
  initDialog();
}
