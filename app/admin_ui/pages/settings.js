/* 设置：Web 化启动配置（零 .env）、云端地址自动发现、运行时入口与管理密码 */
import { $, esc, num, fmtBytes, toast, icon, openModal, closeModal, hashStr } from '../core/util.js';
import { api, setToken } from '../core/api.js';
import { state, renderIfChanged } from '../core/state.js';

const GROUPS = [
  ['basic', '基础与目录', '单文件夹部署默认路径；修改后重启生效'],
  ['security', '接入与安全', '按本机与公网场景调整，默认即可'],
  ['models', '模型与资源', '按本机硬件调整，大多数情况无需改动'],
];

/* ---------- 模型权重：在线下载 / 选择 zip 导入（归拢在「本机运行环境」内） ---------- */
const MD_PHASE = {
  preparing: '准备中', probing: '探测下载源', downloading: '下载中', verifying: '校验 MD5',
  extracting: '解压中', done: '完成', error: '失败', cancelled: '已取消'
};
const mdDlUi = {
  timer: null, impTimer: null, open: false, models: [], modelsDir: '',
  impPath: '', impKey: '', impForce: false, impHint: '', impHintClass: 'muted',
  last: null, impLast: null
};

function mdModels() {
  const raw = mdDlUi.models || (mdDlUi.impLast && mdDlUi.impLast.models) || [];
  return Array.isArray(raw) ? raw : Object.values(raw || {});
}

function mdDlSnapshot() {
  return mdDlUi.last || ((state.data.settings || {}).modelDownload) || {};
}
function mdImpSnapshot() {
  return mdDlUi.impLast || ((state.data.settings || {}).modelImport) || {};
}

function mdRowsHtml() {
  const dl = mdDlSnapshot(), im = mdImpSnapshot();
  const dlBusy = !!dl.running, imBusy = !!im.running;
  const models = mdModels();
  if (!models.length) return '<div class="small muted">正在读取模型清单…</div>';
  return models.map(m => {
    const st = m.installed
      ? '<span class="pill green">已安装</span>'
      : '<span class="pill orange">未安装</span>';
    const size = m.zip_bytes ? '压缩包约 ' + fmtBytes(m.zip_bytes) : '';
    const installing = dl.running && dl.key === m.key;
    const importing = im.running && (im.key === m.key);
    const busyAll = dlBusy || imBusy;
    return '<div class="row-between" style="padding:8px 0;border-top:1px dashed var(--line)">' +
      '<div><div><b>' + esc(m.label) + '</b> ' + st +
      (m.kind === 'forward' ? ' <span class="pill purple">独立正向</span>' : '') + '</div>' +
      '<div class="small muted"><span class="mono">' + esc(m.key) + '</span> · ' + esc(m.dirname || '') +
      (size ? ' · ' + esc(size) : '') + '</div></div>' +
      '<div class="btn-row" style="margin:0">' +
      '<button class="btn sm' + (m.installed ? '' : ' primary') + '" data-md-dl="' + esc(m.key) + '"' +
      ((busyAll || installing) ? ' disabled' : '') + (importing ? ' disabled' : '') + '>' +
      (installing ? '下载中…' : (m.installed ? '重新下载' : '在线下载安装')) + '</button>' +
      '<button class="btn sm" data-md-imp="' + esc(m.key) + '"' + (busyAll ? ' disabled' : '') + '>' +
      (importing ? '导入中…' : '选择 zip 安装') + '</button>' +
      '</div></div>';
  }).join('');
}

function mdStatusHtml() {
  const dl = mdDlSnapshot(), im = mdImpSnapshot();
  let html = '';
  if (dl.running) {
    const pct = Math.max(1, Math.min(100, num(dl.percent)));
    const logs = (dl.logs || []).slice(-6);
    html += '<div class="banner info" style="display:block;margin:10px 0 0">' +
      '<div class="row-between"><span>正在下载 <b>' + esc(dl.label || dl.key || '模型') + '</b> · ' +
      esc(MD_PHASE[dl.phase] || dl.phase || '处理中') + '</span><span class="pill blue">' + pct.toFixed(1) + '%</span></div>' +
      '<div style="margin:8px 0">' + '<progress value="' + pct + '" max="100"></progress>' + '</div>' +
      '<div class="small">' + esc(dl.detail || '') + '</div>' +
      (logs.length ? '<pre class="docspre" style="margin-top:8px;max-height:110px">' + esc(logs.join('\n')) + '</pre>' : '') +
      '<div class="btn-row" style="margin-top:8px"><button class="btn sm danger" id="mdDlCancel">取消下载</button>' +
      '<span class="small muted">取消后已下载的分片保留在 data/bootstrap/models_dl，下次下载自动续传。</span></div></div>';
  } else if (dl.result === 'ok' || dl.result === 'skipped') {
    html += '<div class="banner info" style="display:block;background:var(--green-bg);color:#0f6b48;margin:10px 0 0">' +
      (dl.result === 'skipped' ? '模型 ' + esc(dl.key || '') + ' 已安装，无需重复下载。'
        : '模型 ' + esc(dl.label || dl.key || '') + ' 在线下载并安装完成：' + esc(dl.detail || '') + '。可直接到「模型管理」点「加载」。') + '</div>';
  } else if (dl.result === 'failed') {
    html += '<div class="banner err" style="display:block;margin:10px 0 0">模型下载失败：' + esc(dl.error || dl.detail || '未知错误') +
      '<div class="small" style="margin-top:4px">可重试「在线下载安装」（已下载的分片会续传），或用「选择 zip 安装」导入浏览器/网盘下好的压缩包。</div></div>';
  } else if (dl.result === 'cancelled') {
    html += '<div class="banner warn" style="display:block;margin:10px 0 0">已取消下载，分片已保留，可随时重试续传。</div>';
  }
  if (im.running) {
    const pct = Math.max(1, Math.min(100, num(im.percent)));
    const logs = (im.logs || []).slice(-5);
    html += '<div class="banner info" style="display:block;margin:10px 0 0">' +
      '<div class="row-between"><span>正在导入 zip：<b>' + esc(im.label || im.key || '模型') + '</b></span><span class="pill blue">' + pct.toFixed(1) + '%</span></div>' +
      '<div style="margin:8px 0">' + '<progress value="' + pct + '" max="100"></progress>' + '</div>' +
      '<div class="small">' + esc(im.detail || '处理中…') + '</div>' +
      (logs.length ? '<pre class="docspre" style="margin-top:8px;max-height:90px">' + esc(logs.join('\n')) + '</pre>' : '') +
      '<div class="btn-row" style="margin-top:8px"><button class="btn sm danger" id="mdImpCancel">取消导入</button></div></div>';
  } else if (im.result === 'ok') {
    html += '<div class="banner info" style="display:block;background:var(--green-bg);color:#0f6b48;margin:10px 0 0">zip 导入完成：' +
      esc(im.label || im.key || '') + ' → ' + esc(im.target || '') + '</div>';
  } else if (im.result === 'failed') {
    html += '<div class="banner err" style="display:block;margin:10px 0 0">zip 导入失败：' + esc(im.error || im.detail || '未知错误') + '</div>';
  } else if (im.result === 'cancelled') {
    html += '<div class="banner warn" style="display:block;margin:10px 0 0">已取消 zip 导入，临时文件已清理，原有模型不受影响。</div>';
  }
  return html;
}

function mdImpFormHtml() {
  const im = mdImpSnapshot();
  const running = !!im.running;
  const models = mdModels();
  const key = mdDlUi.impKey || '';
  const hint = mdDlUi.impHint || (mdDlUi.modelsDir ? '将解压到模型权重目录：' + mdDlUi.modelsDir : '');
  return '<div class="group" style="margin-top:10px;padding:12px;border:1px solid var(--line);border-radius:10px">' +
    '<div class="small muted" style="margin-bottom:8px">选择浏览器或网盘下载好的模型压缩包（.zip，官方包名如 <span class="mono">retrochimera_uspto50k.zip</span>），' +
    '会先解压到临时目录、校验权重齐全后再替换正式目录；无需执行命令行脚本。</div>' +
    '<div class="field"><label for="mdZipPath">模型压缩包路径' +
    (key ? '（安装为 <span class="mono">' + esc(key) + '</span>）' : '') + '</label>' +
    '<div class="row"><div class="grow"><input type="text" id="mdZipPath" value="' + esc(mdDlUi.impPath || '') +
    '" placeholder="例如 D:/下载/retrochimera_uspto50k.zip" autocomplete="off" spellcheck="false"' + (running ? ' disabled' : '') + '></div>' +
    '<button class="btn sm" id="mdZipPick"' + (running ? ' disabled' : '') + '>选择 zip 文件…</button></div>' +
    '<div class="field-hint"><span class="' + esc(mdDlUi.impHintClass || 'muted') + '">' + esc(hint) + '</span></div></div>' +
    '<div class="grid c2">' +
    '<div class="field"><label for="mdZipKey">模型型号</label><select id="mdZipKey"' + (running ? ' disabled' : '') + '>' +
    '<option value=""' + (!key ? ' selected' : '') + '>按文件名 / 压缩包结构自动识别</option>' +
    models.map(m => '<option value="' + esc(m.key) + '"' + (key === m.key ? ' selected' : '') + '>' +
      esc(m.label) + '（' + esc(m.key) + '）</option>').join('') + '</select>' +
    '<div class="field-hint">三个逆向模型的压缩包内容相同（都只有 models.json），文件名不含型号时请手动选择。</div></div>' +
    '<div class="field"><label>选项</label><label class="switch"><input type="checkbox" id="mdZipForce"' +
    (mdDlUi.impForce ? ' checked' : '') + (running ? ' disabled' : '') + '><span class="track"></span><span>覆盖已安装模型</span></label>' +
    '<div class="field-hint">不勾选时目标模型已安装会拒绝导入；勾选后先解压校验，成功才替换旧目录，失败自动恢复。</div></div></div>' +
    '<div class="btn-row"><button class="btn primary" id="mdZipGo"' + (running ? ' disabled' : '') + '>开始导入 zip</button>' +
    '<button class="btn sm ghost" id="mdZipClose">收起</button>' +
    '<span class="small muted">大模型解压可能需要几十秒，期间可离开本页，导入会在后台继续。</span></div></div>';
}

function paintMdDlUi(force) {
  const rows = $('#mdRows');
  if (rows) {
    const html = mdRowsHtml();
    const sig = hashStr(html);
    if (force || rows.dataset.sig !== sig) { rows.innerHTML = html; rows.dataset.sig = sig; }
  }
  const st = $('#mdDlStatus');
  if (st) {
    const html = mdStatusHtml();
    const sig = hashStr(html);
    if (force || st.dataset.sig !== sig) { st.innerHTML = html; st.dataset.sig = sig; }
  }
  const form = $('#mdZipFormWrap');
  if (form) {
    const html = mdDlUi.open ? mdImpFormHtml() : '';
    const sig = hashStr(html);
    const active = document.activeElement;
    const typing = active && active.id === 'mdZipPath' && form.contains(active);
    if (form.dataset.sig !== sig && !typing) { form.innerHTML = html; form.dataset.sig = sig; }
  }
}

function stopMdDlPoll() {
  if (mdDlUi.timer) { clearTimeout(mdDlUi.timer); mdDlUi.timer = null; }
}
function stopMdImpPoll() {
  if (mdDlUi.impTimer) { clearTimeout(mdDlUi.impTimer); mdDlUi.impTimer = null; }
}

function startMdDlPoll() {
  stopMdDlPoll();
  let fails = 0;
  const tick = async () => {
    mdDlUi.timer = null;
    let st = null;
    try {
      st = await api('/admin/api/models/download/status');
      fails = 0;
    } catch (err) {
      fails += 1;
      if (fails > 30) return;
      mdDlUi.timer = setTimeout(tick, 1500);
      return;
    }
    if (!st) return;
    mdDlUi.last = st;
    if (st.models) mdDlUi.models = st.models;
    if (st.models_dir) mdDlUi.modelsDir = st.models_dir;
    if (state.page === 'settings') paintMdDlUi(false);
    if (st.running) { mdDlUi.timer = setTimeout(tick, 1000); return; }
    if (st.result === 'ok') {
      toast('模型 ' + (st.label || st.key || '') + ' 下载安装完成', 'ok');
      state.sig.settings = '';
      await load();
    } else if (st.result === 'failed') {
      toast('模型下载失败：' + (st.error || '未知错误'), 'error');
      state.sig.settings = '';
      await load();
    } else if (st.result === 'cancelled') {
      toast('已取消模型下载，分片已保留', 'warn');
      state.sig.settings = '';
      await load();
    } else if (st.result === 'skipped') {
      toast('模型已安装，无需重复下载', 'ok');
      state.sig.settings = '';
      await load();
    }
  };
  mdDlUi.timer = setTimeout(tick, 600);
}

function startMdImpPoll() {
  stopMdImpPoll();
  let fails = 0;
  const tick = async () => {
    mdDlUi.impTimer = null;
    let st = null;
    try {
      st = await api('/admin/api/models/import/status');
      fails = 0;
    } catch (err) {
      fails += 1;
      if (fails > 30) return;
      mdDlUi.impTimer = setTimeout(tick, 1500);
      return;
    }
    if (!st) return;
    mdDlUi.impLast = st;
    if (st.models) mdDlUi.models = st.models;
    if (st.models_dir) mdDlUi.modelsDir = st.models_dir;
    if (state.page === 'settings') paintMdDlUi(false);
    if (st.running) { mdDlUi.impTimer = setTimeout(tick, 1000); return; }
    if (st.result === 'ok') {
      toast('模型 ' + (st.label || st.key || '') + ' zip 导入完成', 'ok');
      state.sig.settings = '';
      await load();
    } else if (st.result === 'failed') {
      toast('zip 导入失败：' + (st.error || '未知错误'), 'error');
      state.sig.settings = '';
      await load();
    } else if (st.result === 'cancelled') {
      toast('已取消 zip 导入', 'warn');
      state.sig.settings = '';
      await load();
    }
  };
  mdDlUi.impTimer = setTimeout(tick, 600);
}

/* ---------- 模型权重区块事件处理 ---------- */

export async function load() {
  const [data, feedback, environment, envInstall, gpuPkg, mdlImp, mdlDl] = await Promise.all([
    api('/admin/api/settings/boot'),
    api('/admin/api/feedback'),
    api('/admin/api/environment').catch(() => null),
    api('/admin/api/environment/install').catch(() => null),
    api('/admin/api/environment/gpu-package').catch(() => null),
    api('/admin/api/models/import/status').catch(() => null),
    api('/admin/api/models/download/status').catch(() => null)
  ]);
  if (environment && envInstall) environment.install = envInstall;
  if (environment && gpuPkg) environment.gpuPackage = gpuPkg;
  if (gpuPkg) {
    gpuPkgUi.last = gpuPkg;
    if (gpuPkg.running) gpuPkgUi.open = true;
  }
  if (gpuPkg && gpuPkg.running) pollGpuPkgInstall(); else if (gpuPkg) stopGpuPkgPoll();
  const dlStatus = mdlDl;
  if (dlStatus) {
    mdDlUi.last = dlStatus;
    mdDlUi.models = dlStatus.models || mdDlUi.models;
    mdDlUi.modelsDir = dlStatus.models_dir || mdDlUi.modelsDir;
    if (dlStatus.running) { mdDlUi.open = true; startMdDlPoll(); }
  }
  if (mdlImp) {
    mdDlUi.impLast = mdlImp;
    if (mdlImp.models) mdDlUi.models = mdlImp.models;
    if (mdlImp.models_dir) mdDlUi.modelsDir = mdlImp.models_dir;
    if (mdlImp.running) { mdDlUi.open = true; startMdImpPoll(); }
  }
  if (state.page !== 'settings') return;
  window.RS_WINDOWS = /win/i.test(navigator.platform || '') || /windows/i.test(navigator.userAgent || '') ||
    String((data && data.platform && data.platform.os) || '').toLowerCase().includes('win') ||
    String((environment && environment.os) || '').toLowerCase().includes('win');
  const merged = { ...data, feedback, environment, modelDownload: dlStatus, modelImport: mdlImp };
  state.data.settings = merged;
  renderIfChanged('settings', merged);
}

function openChangePwdModal() {
  openModal('修改管理后台密码',
    '<div class="field"><label for="cpOld">当前密码</label><input type="password" id="cpOld" autocomplete="current-password"></div>' +
    '<div class="field"><label for="cpNew">新密码（至少 6 位）</label><input type="password" id="cpNew" autocomplete="new-password"></div>' +
    '<div class="field"><label for="cpNew2">确认新密码</label><input type="password" id="cpNew2" autocomplete="new-password"></div>',
    '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="cpSave">保存并重新登录</button>');
  $('#cpSave').addEventListener('click', async () => {
    const oldPwd = $('#cpOld').value || '', newPwd = $('#cpNew').value || '';
    if (newPwd.length < 6) { toast('新密码至少 6 位', 'error'); return; }
    if (newPwd !== ($('#cpNew2').value || '')) { toast('两次输入的新密码不一致', 'error'); return; }
    try {
      const out = await api('/admin/api/auth/password', { method: 'POST', body: { old_password: oldPwd, new_password: newPwd } });
      setToken(out.token);
      closeModal();
      toast('密码已更新，旧会话已失效', 'ok');
    } catch (err) { toast(err.message, 'error'); }
  });
}

function pollTorchSwitch() {
  const hint = $('#torchSwitching');
  let tries = 0;
  const timer = setInterval(async () => {
    tries += 1;
    try {
      const out = await api('/admin/api/environment/torch');
      if (!out.running) {
        clearInterval(timer);
        if (hint) hint.classList.add('hidden');
        if (out.result === 'ok') {
          toast('PyTorch 变体已切换完成，刷新页面查看', 'ok');
          await load();
        } else {
          toast('切换失败：' + (out.error || '未知错误'), 'error');
          await load();
        }
        return;
      }
    } catch (err) { /* 忽略轮询错误 */ }
    if (tries > 600) { clearInterval(timer); if (hint) hint.classList.add('hidden'); }
  }, 3000);
}

function paintGpuPkgUi(force) {
  const gp = gpuPkgUi.last || ((state.data.settings || {}).environment || {}).gpuPackage || {};
  const running = !!gp.running;
  const btn = $('#gpuPkgBtn');
  if (btn) btn.textContent = gpuPkgUi.open ? '收起 GPU 安装包导入' : '导入 GPU 安装包（离线）';
  const wrap = $('#gpuPkgPanelWrap');
  if (wrap) {
    const html = gpuPkgUi.open ? gpuPkgPanelHtml(running) : '';
    const sig = hashStr(html);
    const active = document.activeElement;
    const typing = active && active.id === 'gpuPkgPath' && wrap.contains(active);
    if (wrap.dataset.sig !== sig && !typing) { wrap.innerHTML = html; wrap.dataset.sig = sig; }
  }
  const st = $('#gpuPkgStatus');
  if (st) {
    const html = gpuPkgStatusHtml(gp);
    const sig = hashStr(html);
    if (force || st.dataset.sig !== sig) { st.innerHTML = html; st.dataset.sig = sig; }
  }
}

let envInstallTimer = null;
function stopEnvInstallPoll() {
  if (envInstallTimer) { clearInterval(envInstallTimer); envInstallTimer = null; }
}

function pollEnvInstall() {
  if (envInstallTimer) return;
  // 注意：按标签切换会重绘正文，所以每次轮询都重新取 #envInstalling，不能只抓一次引用
  let tries = 0;
  const render = (running, step, percent, detail, err) => {
    const box = $('#envInstalling');
    if (!box) return;
    box.style.display = '';
    const pct = percent != null ? ' · ' + Number(percent || 0).toFixed(1) + '%' : '';
    box.textContent = (err ? '补装失败：' + err : (step || '正在补装运行环境') + pct + (detail ? ' · ' + detail : ''));
  };
  envInstallTimer = setInterval(async () => {
    tries += 1;
    try {
      const out = await api('/admin/api/environment/install');
      const pr = out.progress || {};
      if (out.running) {
        render(true, pr.step || '正在补装运行环境', pr.percent || 0, pr.detail || '');
        return;
      }
      stopEnvInstallPoll();
      if (out.result === 'ok') {
        const box = $('#envInstalling');
        if (box) box.style.display = 'none';
        toast('运行环境补装完成，正在刷新环境信息…', 'ok');
        state.sig.settings = '';
        await load();
      } else {
        const msg = out.error || pr.error || pr.detail || '未知错误';
        render(false, '补装失败', 0, '', msg);
        toast('补装失败：' + msg, 'error');
        state.sig.settings = '';
        await load();
      }
    } catch (err) {
      if (tries > 600) {
        stopEnvInstallPoll();
        const box = $('#envInstalling');
        if (box) box.style.display = 'none';
      }
    }
  }, 2000);
}

/* ---------- 离线导入 GPU 安装包（cp310 GPU wheel zip / 目录） ---------- */
const GPU_PKG_FORMAT_HINT = '安装包需包含适配当前便携 Python 3.10（cp310 · win_amd64）的离线 wheel：' +
  'torch 2.2.2+cu121、torchvision 0.17.2+cu121，以及 PyG 扩展 torch_scatter / torch_sparse / torch_cluster（+pt22cu121）；' +
  '当前环境已装匹配 GPU 版 PyG 时可省略 PyG 三件套。支持 .zip（可含顶层目录）或 wheel 所在目录；' +
  '不支持原项目那种 cp39 的 gpu-pkgs.zip 已解压目录树。导入过程完全离线，不访问网络。';

const gpuPkgUi = { timer: null, open: false, path: '', hint: '', hintClass: 'muted' };

function stopGpuPkgPoll() {
  if (gpuPkgUi.timer) { clearInterval(gpuPkgUi.timer); gpuPkgUi.timer = null; }
}

function pollGpuPkgInstall() {
  if (gpuPkgUi.timer) return;
  let fails = 0;
  gpuPkgUi.timer = setInterval(async () => {
    try {
      const out = await api('/admin/api/environment/gpu-package');
      fails = 0;
      gpuPkgUi.last = out;
      if (state.page === 'settings') paintGpuPkgUi(false);
      if (out.running) return;
      stopGpuPkgPoll();
      if (out.result === 'ok') {
        toast('GPU 安装包导入完成，正在刷新环境信息…', 'ok');
        gpuPkgUi.hint = '导入完成，已在下方刷新 PyTorch 信息';
        gpuPkgUi.hintClass = 'muted';
        state.sig.settings = '';
        await load();
      } else if (out.result === 'cancelled') {
        toast('已取消 GPU 安装包导入', 'warn');
        state.sig.settings = '';
        await load();
      } else if (out.result === 'failed') {
        const msg = out.error || (out.progress && out.progress.error) || '未知错误';
        gpuPkgUi.hint = '导入失败：' + msg;
        gpuPkgUi.hintClass = 'err-text';
        toast('GPU 安装包导入失败：' + msg, 'error');
        state.sig.settings = '';
        await load();
      }
    } catch (err) {
      fails += 1;
      if (fails > 30) stopGpuPkgPoll();
    }
  }, 2000);
}

function gpuPkgPanelHtml(running) {
  return '<div id="gpuPkgPanel" class="group" style="margin-top:10px">' +
    '<div class="small muted" style="margin-bottom:8px">' + esc(GPU_PKG_FORMAT_HINT) + '</div>' +
    '<div class="field"><label for="gpuPkgPath">GPU 安装包路径（.zip 或 wheel 目录，本机磁盘）</label>' +
    '<div class="row"><div class="grow"><input type="text" id="gpuPkgPath" value="' + esc(gpuPkgUi.path) + '" placeholder="例如 D:/下载/gpu-package-cu121-cp310.zip" autocomplete="off" spellcheck="false"' + (running ? ' disabled' : '') + '></div>' +
    '<button class="btn sm" id="gpuPkgPick"' + (running ? ' disabled' : '') + '>选择 zip / 目录…</button></div>' +
    '<div class="field-hint" id="gpuPkgHint"><span class="' + esc(gpuPkgUi.hintClass || 'muted') + '">' + esc(gpuPkgUi.hint || '') + '</span></div></div>' +
    '<div class="btn-row"><button class="btn sm primary" id="gpuPkgGo"' + (running ? ' disabled' : '') + '>开始离线导入</button>' +
    '<span class="small muted">导入时会先卸载当前 PyTorch 再安装包内 GPU 版，期间模型服务不可加载新模型，请先卸载正在运行的模型。</span></div></div>';
}

function gpuPkgStatusHtml(out) {
  if (!out) return '';
  const pr = out.progress || {};
  if (out.running) {
    const pct = Math.max(1, Math.min(100, num(pr.percent)));
    const logs = (pr.logs || []).slice(-5);
    return '<div class="banner info" style="display:block;margin:10px 0 0">' +
      '<div class="row-between"><span>正在导入 GPU 安装包：' + esc(pr.step || out.step || '处理中…') + '</span><span class="pill blue">' + pct.toFixed(1) + '%</span></div>' +
      '<div style="margin:8px 0">' + '<progress value="' + pct + '" max="100"></progress>' + '</div>' +
      '<div class="small">' + esc(pr.detail || out.detail || '') + '</div>' +
      (logs.length ? '<pre class="docspre" style="margin-top:8px;max-height:110px">' + esc(logs.join('\n')) + '</pre>' : '') +
      '<div class="btn-row" style="margin-top:8px"><button class="btn sm danger" id="gpuPkgCancel">取消导入</button>' +
      '<span class="small muted">取消会中止当前 pip 步骤并清理临时目录；若已卸载旧 torch 可能需要重新安装 GPU 版。</span></div></div>';
  }
  if (out.result === 'ok') {
    return '<div class="banner info" style="background:var(--green-bg);color:#0f6b48;margin:10px 0 0">GPU 安装包导入完成：' +
      esc(pr.detail || out.detail || '') + '</div>';
  }
  if (out.result === 'cancelled') {
    return '<div class="banner warn" style="margin:10px 0 0">已取消 GPU 安装包导入。</div>';
  }
  if (out.result === 'failed') {
    return '<div class="banner err" style="margin:10px 0 0">GPU 安装包导入失败：' + esc(out.error || pr.error || pr.detail || '未知错误') + '</div>';
  }
  return '';
}

function fieldHtml(name, meta) {
  const id = 'boot_' + name;
  const val = meta.value;
  const badge = meta.restart ? '<span class="pill orange">重启生效</span>' : '<span class="pill blue">立即生效</span>';
  let input = '';
  if (meta.type === 'bool') {
    input = '<label class="switch"><input type="checkbox" id="' + id + '" data-boot="' + name + '" data-type="bool"' + (val ? ' checked' : '') + '><span class="track"></span><span class="switch-text">' + (val ? '开启' : '关闭') + '</span></label>';
  } else if (meta.type === 'secret') {
    input = '<div class="row"><input type="text" id="' + id + '" data-boot="' + name + '" data-type="secret" autocomplete="off" placeholder="' +
      esc(meta.set ? meta.value : '未设置（留空表示不修改）') + '">' +
      '<button class="btn sm" data-gen-secret="' + name + '">生成</button>' +
      '<button class="btn sm ghost" data-clear-secret="' + name + '">清空</button></div>';
  } else if (meta.type === 'int') {
    input = '<input type="number" id="' + id + '" data-boot="' + name + '" data-type="int" value="' + esc(val) + '">';
  } else if (meta.type === 'dir') {
    input = '<div class="row"><input type="text" id="' + id + '" data-boot="' + name + '" data-type="dir" value="' + esc(val || '') + '" placeholder="可直接点击右侧“选择目录”">' +
      '<button class="btn sm" data-pick-dir="' + name + '">选择目录</button></div>';
  } else {
    input = '<input type="text" id="' + id + '" data-boot="' + name + '" data-type="' + esc(meta.type) + '" value="' + esc(Array.isArray(val) ? val.join(', ') : (val || '')) + '">';
  }
  return '<div class="field" data-field="' + name + '"><div class="row"><label for="' + id + '">' + esc(meta.label) + '</label>' + badge + '</div>' +
    input + '<div class="small muted">' + esc(meta.desc) + '</div></div>';
}

function collectPayload(data) {
  const values = data.values || {};
  const payload = {};
  for (const [name, meta] of Object.entries(values)) {
    const el = $('#boot_' + name);
    if (!el) continue;
    if (meta.type === 'bool') {
      const next = !!el.checked;
      if (next !== !!meta.value) payload[name] = next;
    } else if (meta.type === 'secret') {
      const gen = el.getAttribute('data-generated') === '1';
      const cleared = el.getAttribute('data-cleared') === '1';
      const typed = el.value.trim();
      if (gen) payload[name] = '__generate__';
      else if (cleared) payload[name] = '';
      else if (typed) payload[name] = typed;
    } else {
      const next = el.value.trim();
      const cur = Array.isArray(meta.value) ? meta.value.join(', ') : String(meta.value == null ? '' : meta.value);
      if (next !== cur) payload[name] = next;
    }
  }
  return payload;
}

function showIssuedTokens(issued) {
  const rows = Object.entries(issued).map(([name, value]) =>
    '<div class="field"><label>' + esc((state.data.settings?.values?.[name] || {}).label || name) + '</label>' +
    '<div class="key-reveal"><div class="grow"><code>' + esc(value) + '</code></div>' +
    '<button class="btn primary sm" data-global="copy-revealed">' + icon('copy') + '复制</button></div>' +
    '<div class="small muted"><code>' + esc(name) + '</code> · 仅展示这一次，请立即保存到主后端对应配置</div></div>').join('');
  state._revealedKey = Object.values(issued)[0] || '';
  openModal('新令牌已生成（仅显示一次）', rows, '<button class="btn primary" data-modal-close>已保存</button>');
}

export function paint(data) {
  const box = $('#content');
  if (!$('#stRoot')) {
    box.innerHTML = '<div id="stRoot"><div id="stTabs"></div><div id="stBody"></div></div>';
    $('#stRoot').addEventListener('change', async e => {
      const el = e.target;
      if (el.matches('[data-boot][data-type="bool"]')) {
        const span = el.parentElement.querySelector('.switch-text');
        if (span) span.textContent = el.checked ? '开启' : '关闭';
      }
    });
    $('#stRoot').addEventListener('input', e => {
      if (e.target.id === 'gpuPkgPath') gpuPkgUi.path = e.target.value;
      else if (e.target.id === 'mdZipPath') mdDlUi.impPath = e.target.value;
    });
    $('#stRoot').addEventListener('change', e => {
      if (e.target.id === 'mdZipKey') mdDlUi.impKey = e.target.value;
      else if (e.target.id === 'mdZipForce') mdDlUi.impForce = !!e.target.checked;
    });
    $('#stRoot').addEventListener('click', async e => {
      /* ---- 页内分组标签切换 ---- */
      const stTab = e.target.closest('[data-st-tab]');
      if (stTab) {
        const tab = stTab.getAttribute('data-st-tab');
        if (tab && ST_TABS.some(t => t[0] === tab) && tab !== state.settingsTab) {
          state.settingsTab = tab;
          paint(state.data.settings || data || {});
        }
        return;
      }
      /* ---- 模型权重：在线下载 ---- */
      const dlBtn = e.target.closest('[data-md-dl]');
      if (dlBtn) {
        if (dlBtn.disabled) return;
        const key = dlBtn.getAttribute('data-md-dl');
        const m = mdModels().find(x => x.key === key) || {};
        if (m.installed && !confirm('模型 ' + (m.label || key) + ' 已安装。重新在线下载会覆盖现有目录（下载到临时目录校验通过后才替换），继续？')) return;
        dlBtn.disabled = true;
        try {
          await api('/admin/api/models/download', { method: 'POST', body: { key, force: !!m.installed } });
          toast('已开始在线下载 ' + (m.label || key), 'ok');
          mdDlUi.last = { ...(mdDlUi.last || {}), running: true, key, label: m.label || key, phase: 'preparing',
            percent: 0, detail: '正在准备下载…', logs: [], result: '', error: '' };
          paintMdDlUi(true);
          startMdDlPoll();
        } catch (err) {
          toast(err.message, 'error');
          dlBtn.disabled = false;
        }
        return;
      }
      if (e.target.closest('#mdDlCancel')) {
        const btn = e.target.closest('#mdDlCancel');
        if (btn.disabled) return;
        btn.disabled = true;
        try {
          await api('/admin/api/models/download/cancel', { method: 'POST', body: {} });
          toast('正在取消下载，已下载的分片会保留', 'warn');
        } catch (err) { toast(err.message, 'error'); btn.disabled = false; }
        return;
      }
      /* ---- 模型权重：选择 zip 导入 ---- */
      const impBtn = e.target.closest('[data-md-imp]');
      if (impBtn) {
        if (impBtn.disabled) return;
        const key = impBtn.getAttribute('data-md-imp');
        mdDlUi.open = true;
        mdDlUi.impKey = key || '';
        mdDlUi.impHint = '';
        mdDlUi.impHintClass = 'muted';
        paintMdDlUi(true);
        const el = $('#mdZipPath');
        if (el) el.focus();
        return;
      }
      if (e.target.closest('#mdZipPick')) {
        const btn = e.target.closest('#mdZipPick');
        if (btn.disabled) return;
        if (!window.RS_WINDOWS) { toast('当前系统不支持原生文件选择，请直接输入压缩包路径', 'warn'); return; }
        const input = $('#mdZipPath');
        mdDlUi.impPath = (input ? input.value : (mdDlUi.impPath || '')).trim();
        btn.disabled = true;
        try {
          const out = await api('/admin/api/pick-file', {
            method: 'POST', timeoutMs: 240000,
            body: { initial: mdDlUi.impPath, title: '选择模型压缩包（.zip）', filter: '模型压缩包 (*.zip)|*.zip|所有文件 (*.*)|*.*' }
          });
          if (out && out.path) {
            mdDlUi.impPath = out.path;
            mdDlUi.impHint = '已选择：' + out.path;
            mdDlUi.impHintClass = 'mono';
            toast('已选择：' + out.path, 'ok');
          } else if (out && out.ok === false && !out.cancelled) {
            mdDlUi.impHint = '原生文件选择不可用：' + (out.reason || '未知错误') + '，请直接输入路径';
            mdDlUi.impHintClass = 'err-text';
          }
        } catch (err) {
          mdDlUi.impHint = '文件选择失败：' + err.message;
          mdDlUi.impHintClass = 'err-text';
          toast(err.message, 'error');
        } finally {
          btn.disabled = false;
          paintMdDlUi(true);
        }
        return;
      }
      if (e.target.closest('#mdZipGo')) {
        const go = e.target.closest('#mdZipGo');
        if (go.disabled) return;
        const input = $('#mdZipPath');
        const keyEl = $('#mdZipKey');
        const forceEl = $('#mdZipForce');
        mdDlUi.impPath = (input ? input.value : (mdDlUi.impPath || '')).trim();
        mdDlUi.impKey = keyEl ? keyEl.value : (mdDlUi.impKey || '');
        mdDlUi.impForce = !!(forceEl && forceEl.checked);
        if (!mdDlUi.impPath) { toast('请先选择或填写模型压缩包（.zip）路径', 'error'); return; }
        go.disabled = true;
        try {
          const out = await api('/admin/api/models/import', {
            method: 'POST', timeoutMs: 60000,
            body: { path: mdDlUi.impPath, key: mdDlUi.impKey || 'auto', force: mdDlUi.impForce }
          });
          mdDlUi.impLast = out;
          mdDlUi.impHint = '已开始导入 zip，进度会在下方实时显示…';
          mdDlUi.impHintClass = 'muted';
          toast('已开始导入模型 ' + (out.label || out.key || ''), 'ok');
          paintMdDlUi(true);
          startMdImpPoll();
        } catch (err) {
          mdDlUi.impHint = err.message;
          mdDlUi.impHintClass = 'err-text';
          toast(err.message, 'error');
          paintMdDlUi(true);
        }
        return;
      }
      if (e.target.closest('#mdZipClose')) {
        mdDlUi.open = false;
        paintMdDlUi(true);
        return;
      }
      if (e.target.closest('#mdImpCancel')) {
        const btn = e.target.closest('#mdImpCancel');
        if (btn.disabled) return;
        btn.disabled = true;
        try {
          await api('/admin/api/models/import/cancel', { method: 'POST', body: {} });
          toast('正在取消导入并清理临时文件…', 'warn');
        } catch (err) { toast(err.message, 'error'); btn.disabled = false; }
        return;
      }
      if (e.target.closest('#gpuPkgBtn')) {
        gpuPkgUi.open = !gpuPkgUi.open;
        paintGpuPkgUi(true);
        return;
      }
      const gpuPick = e.target.closest('#gpuPkgPick');
      if (gpuPick) {
        if (gpuPick.disabled) return;
        if (!window.RS_WINDOWS) { toast('当前系统不支持原生选择，请直接输入路径', 'warn'); return; }
        const input = $('#gpuPkgPath');
        gpuPkgUi.path = (input ? input.value : (gpuPkgUi.path || '')).trim();
        gpuPick.disabled = true;
        try {
          const out = await api('/admin/api/pick-file', {
            method: 'POST', timeoutMs: 240000,
            body: { initial: gpuPkgUi.path, title: '选择 GPU 安装包（.zip）', filter: 'GPU 安装包 (*.zip)|*.zip|所有文件 (*.*)|*.*' }
          });
          if (out && out.path) {
            gpuPkgUi.path = out.path;
            gpuPkgUi.hint = '已选择：' + out.path;
            gpuPkgUi.hintClass = 'mono';
            toast('已选择：' + out.path, 'ok');
          } else if (out && out.ok === false && !out.cancelled) {
            gpuPkgUi.hint = '原生选择不可用：' + (out.reason || '未知错误') + '，请直接输入路径';
            gpuPkgUi.hintClass = 'err-text';
          }
        } catch (err) {
          gpuPkgUi.hint = '选择失败：' + err.message;
          gpuPkgUi.hintClass = 'err-text';
          toast(err.message, 'error');
        } finally {
          gpuPick.disabled = false;
          paintGpuPkgUi(true);
        }
        return;
      }
      if (e.target.closest('#gpuPkgGo')) {
        const go = e.target.closest('#gpuPkgGo');
        if (go.disabled) return;
        const input = $('#gpuPkgPath');
        gpuPkgUi.path = (input ? input.value : (gpuPkgUi.path || '')).trim();
        if (!gpuPkgUi.path) { toast('请先选择或填写 GPU 安装包（.zip 或 wheel 目录）路径', 'error'); return; }
        if (!confirm('离线导入 GPU 安装包会先卸载当前 PyTorch 再安装包内 GPU 版（torch 2.2.2+cu121 等），期间模型无法加载。继续？')) return;
        go.disabled = true;
        try {
          const out = await api('/admin/api/environment/gpu-package', { method: 'POST', body: { path: gpuPkgUi.path } });
          gpuPkgUi.hint = '已开始离线导入，进度会在下方实时显示…';
          gpuPkgUi.hintClass = 'muted';
          toast('已开始离线导入 GPU 安装包', 'ok');
          pollGpuPkgInstall();
          // 立即拉一次状态并重绘（不等下一轮 load 的 renderIfChanged 签名变化）
          const gp0 = await api('/admin/api/environment/gpu-package').catch(() => null);
          if (gp0) gpuPkgUi.last = gp0;
          gpuPkgUi.open = true;
          paintGpuPkgUi(true);
          state.sig.settings = '';
          await load();
        } catch (err) {
          toast(err.message, 'error');
          gpuPkgUi.hint = err.message;
          gpuPkgUi.hintClass = 'err-text';
          go.disabled = false;
          paintGpuPkgUi(true);
        }
        return;
      }
      if (e.target.closest('#gpuPkgCancel')) {
        const btn = e.target.closest('#gpuPkgCancel');
        if (btn.disabled) return;
        btn.disabled = true;
        try {
          const out = await api('/admin/api/environment/gpu-package/cancel', { method: 'POST', body: {} });
          toast(out.cancelled ? '正在取消 GPU 安装包导入…' : '当前没有正在运行的导入任务', 'warn');
        } catch (err) {
          toast(err.message, 'error');
          btn.disabled = false;
        }
        return;
      }
      const gen = e.target.closest('[data-gen-secret]');
      if (gen) {
        const name = gen.getAttribute('data-gen-secret');
        const el = $('#boot_' + name);
        if (el) { el.value = '将自动生成新令牌'; el.setAttribute('data-generated', '1'); el.removeAttribute('data-cleared'); }
        return;
      }
      const clear = e.target.closest('[data-clear-secret]');
      if (clear) {
        const name = clear.getAttribute('data-clear-secret');
        const el = $('#boot_' + name);
        if (el) { el.value = ''; el.removeAttribute('data-generated'); el.setAttribute('data-cleared', '1'); }
        return;
      }
      const pickDir = e.target.closest('[data-pick-dir]');
      if (pickDir) {
        const name = pickDir.getAttribute('data-pick-dir');
        const el = $('#boot_' + name);
        if (!el || !window.RS_WINDOWS) { toast('当前系统不支持原生目录选择，请直接输入路径', 'warn'); return; }
        pickDir.disabled = true;
        try {
          const out = await api('/admin/api/pick-folder', { method: 'POST', timeoutMs: 240000, body: { initial: el.value.trim(), title: '选择' + ((state.data.settings?.values?.[name] || {}).label || '目录') } });
          if (out.path) { el.value = out.path; toast('已选择：' + out.path, 'ok'); }
          else if (out.ok === false) { toast('原生目录选择不可用：' + (out.reason || '未知错误') + '，请直接输入路径', 'error'); }
        } catch (err) { toast(err.message, 'error'); }
        finally { pickDir.disabled = false; }
        return;
      }
      if (e.target.closest('#envRepair')) {
        const btn = e.target.closest('#envRepair');
        if (btn.disabled) return;
        const env = (state.data.settings || {}).environment || {};
        const skipped = !!env.skipped_install;
        const tc0 = env.torch || {};
        const msg = skipped
          ? '将补装完整运行环境（PyTorch 与模型依赖；GPU 可用时默认首选 GPU 版，约 2.3GB，可能需几分钟）。期间请勿关闭服务，继续？'
          : '将重新校验运行环境并补装缺失 / 损坏的依赖（已就绪的组件会跳过；当前 PyTorch：' +
            (tc0.variant === 'gpu' ? 'GPU 版 ' + (tc0.version || '') : tc0.variant === 'cpu' ? 'CPU 版 ' + (tc0.version || '') : '未安装') +
            '，如只需更换 PyTorch 变体请用旁边按钮）。可能需几分钟，继续？';
        if (!confirm(msg)) return;
        btn.disabled = true;
        const box = $('#envInstalling');
        if (box) { box.style.display = ''; box.textContent = '正在启动补装任务…'; }
        try {
          await api('/admin/api/environment/install', { method: 'POST', body: { target: 'full', mode: 'auto', mirror: 'auto' } });
          toast('已开始补装运行环境，完成后会提示', 'ok');
          pollEnvInstall();
        } catch (err) {
          toast(err.message, 'error');
          btn.disabled = false;
          if (box) box.style.display = 'none';
        }
        return;
      }
      if (e.target.closest('#torchToGpu')) {
        const btn = e.target.closest('#torchToGpu');
        if (btn.disabled) return;
        if (!confirm('安装 GPU 版 PyTorch（CUDA 12.1，约 2.3GB）会下载并替换当前 CPU 版，可能需要几分钟。继续？')) return;
        btn.disabled = true;
        const hint = $('#torchSwitching');
        if (hint) hint.classList.remove('hidden');
        try {
          await api('/admin/api/environment/torch', { method: 'POST', body: { variant: 'gpu' } });
          toast('已开始安装 GPU 版，完成后刷新页面可看到新变体', 'ok');
          pollTorchSwitch();
        } catch (err) {
          toast(err.message, 'error');
          btn.disabled = false;
          if (hint) hint.classList.add('hidden');
        }
        return;
      }
      if (e.target.closest('#torchToCpu')) {
        const btn = e.target.closest('#torchToCpu');
        if (!confirm('卸载 GPU 版 PyTorch 并安装 CPU 版，会释放约 2.3GB 磁盘空间。继续？')) return;
        btn.disabled = true;
        const hint = $('#torchSwitching');
        if (hint) hint.classList.remove('hidden');
        try {
          await api('/admin/api/environment/torch', { method: 'POST', body: { variant: 'cpu' } });
          toast('已开始卸载 GPU 版并安装 CPU 版', 'ok');
          pollTorchSwitch();
        } catch (err) {
          toast(err.message, 'error');
          btn.disabled = false;
          if (hint) hint.classList.add('hidden');
        }
        return;
      }
      if (e.target.closest('#saveBoot')) {
        const cur = state.data.settings || {};
        const payload = collectPayload(cur);
        if (!Object.keys(payload).length) { toast('没有需要保存的改动', 'ok'); return; }
        const btn = $('#saveBoot');
        btn.disabled = true;
        try {
          const out = await api('/admin/api/settings/boot', { method: 'PUT', body: payload });
          const issued = out.issued || {};
          const restart = out.restart_required || [];
          if (Object.keys(issued).length) showIssuedTokens(issued);
          if (restart.length) {
            const hint = $('#stRestart');
            if (hint) hint.classList.remove('hidden');
          }
          toast('配置已保存' + (restart.length ? '（部分设置需重启生效）' : ''), 'ok');
          state.data.settings = { ...cur, values: out.values || cur.values };
          await load();
          const hint = $('#stRestart');
          if (restart.length && hint) hint.classList.remove('hidden');
        } catch (err) { toast(err.message, 'error'); }
        finally { btn.disabled = false; }
        return;
      }
      if (e.target.closest('#restartService')) {
        try {
          const out = await api('/admin/api/service/restart', { method: 'POST', body: {} });
          if (out.restarting) {
            toast('正在重启服务，约 2 秒后自动恢复…', 'ok');
            setTimeout(() => location.reload(), 2500);
          }
        } catch (err) { toast(err.message, 'error'); }
        return;
      }
      if (e.target.closest('#refreshEndpoint')) {
        try {
          await api('/admin/api/cloud/endpoint/refresh', { method: 'POST', body: {} });
          await load();
          toast('已从固定 GitHub 地址刷新云端配置', 'ok');
        } catch (err) { toast(err.message, 'error'); }
        return;
      }
      if (e.target.closest('#copyDeviceCode')) {
        const code = ((state.data.settings || {}).feedback || {}).device_code || '';
        if (!code) { toast('设备码尚未生成', 'error'); return; }
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(code);
          } else {
            const ta = document.createElement('textarea');
            ta.value = code;
            document.body.appendChild(ta);
            ta.select();
            document.execCommand('copy');
            ta.remove();
          }
          toast('设备码已复制', 'ok');
        } catch (err) { toast('复制失败，请手动选择设备码', 'error'); }
        return;
      }
      if (e.target.closest('#fbSend')) {
        const msg = ($('#fbMessage') && $('#fbMessage').value || '').trim();
        if (!msg) { toast('请填写问题描述', 'error'); return; }
        const btn = $('#fbSend');
        btn.disabled = true;
        try {
          const out = await api('/admin/api/feedback/report', { method: 'POST', body: { message: msg } });
          $('#fbMessage').value = '';
          toast(out.sent ? '已上报到云端，感谢反馈' : '网络暂不可用，已存入本地待发队列', out.sent ? 'ok' : 'warn');
          await load();
        } catch (err) { toast(err.message, 'error'); }
        finally { btn.disabled = false; }
        return;
      }
      if (e.target.closest('#changeAdminPwd')) openChangePwdModal();
    });
  }

  const s = data || {};
  if (!ST_TABS.some(t => t[0] === state.settingsTab)) state.settingsTab = 'env';
  const tabsEl = $('#stTabs');
  if (tabsEl) {
    const tabsHtml = '<div class="doc-tabs" style="margin-bottom:var(--sp-3)">' + stTabsHtml() + '</div>';
    const sig = hashStr(tabsHtml);
    if (tabsEl.dataset.sig !== sig) { tabsEl.innerHTML = tabsHtml; tabsEl.dataset.sig = sig; }
  }
  const envInstall = (s.environment || {}).install || {};
  if (envInstall.running) pollEnvInstall();
  let bodyHtml = '';
  if (state.settingsTab === 'weights') bodyHtml = weightsTabHtml();
  else if (state.settingsTab === 'app') bodyHtml = appTabHtml(s);
  else if (state.settingsTab === 'account') bodyHtml = accountTabHtml(s);
  else bodyHtml = envTabHtml(s);
  const bodyEl = $('#stBody');
  if (bodyEl) {
    // 注意：必须按标签分别记录签名——切回某标签时正文可能没变，但 DOM 已被其它标签覆盖
    const tab = state.settingsTab;
    const sig = tab + '|' + hashStr(bodyHtml);
    if (bodyEl.dataset.sig !== sig) {
      bodyEl.innerHTML = bodyHtml;
      bodyEl.dataset.sig = sig;
    }
  }
  if (state.settingsTab === 'env') {
    paintGpuPkgUi(false);
  }
  if ($('#mdRows')) paintMdDlUi(true);
}

/* ---------- 页内标签：运行环境 / 模型权重 / 应用设置 / 账号与反馈 ---------- */
const ST_TABS = [
  ['env', '运行环境'],
  ['weights', '模型权重'],
  ['app', '应用设置'],
  ['account', '账号与反馈'],
];

function stTabsHtml() {
  const cur = state.settingsTab || 'env';
  return ST_TABS.map(t =>
    '<button class="doc-tab' + (t[0] === cur ? ' active' : '') + '" data-st-tab="' + t[0] + '">' + t[1] + '</button>'
  ).join('');
}

function weightsTabHtml() {
  return '<div class="card"><div class="card-head"><h3 class="card-title">模型权重（在线下载 / 选择 zip 安装）</h3>' +
    '<button class="btn sm ghost" data-nav="models">到模型管理加载 ' + icon('arrow') + '</button></div>' +
    '<div class="small muted" style="margin-bottom:6px">模型权重体积较大（单个 0.2～4.4 GB），安装阶段不会自动下载；' +
    '可在线下载需要的模型，或选择已有的官方 zip 导入。装好后到「模型管理」点「加载」即可。</div>' +
    '<div id="mdRows"></div><div id="mdDlStatus"></div><div id="mdZipFormWrap"></div></div>';
}

function envTabHtml(s) {
  const env = s.environment || {};
  const gpu = env.gpu || {};
  const paths = env.paths || {};
  const ALIAS = { none: '纯 ASCII 路径', short: '8.3 短路径', junction: 'NTFS 目录联接', symlink: '符号链接', hardlink: '同卷硬链接镜像', fallback: 'UTF-8 模式直读' };
  const aliasText = k => ALIAS[k] || '—';
  const tc = env.torch || {};
  const torchVariant = tc.variant || 'none';
  const torchLabel = torchVariant === 'gpu' ? 'GPU 版（CUDA）' : torchVariant === 'cpu' ? 'CPU 版' : '未安装';
  const canGpu = !!env.can_install_gpu;
  const envInstall = env.install || {};
  const gpuPkg = env.gpuPackage || gpuPkgUi.last || {};
  const gpuPkgRunning = !!gpuPkg.running;
  const skipped = !!env.skipped_install;
  const missingMods = Array.isArray(env.missing) ? env.missing : [];
  const envBusy = !!envInstall.running || !!envInstall.gpu_package_running || !!env.install_running;
  const envOtherBusy = !!envInstall.running;   // 补装 / 切换 torch 在跑（不含 GPU 安装包导入）
  const needsRepair = skipped || missingMods.length > 0;
  const envInstallState = {
    running: envBusy,
    target: envInstall.target || '',
    percent: envInstall.percent || 0,
    step: envInstall.step || '',
    detail: envInstall.detail || '',
    error: envInstall.error || '',
    result: envInstall.result || '',
  };
  window.RS_ENV_INSTALL = envInstallState;
  const titleHint = skipped
    ? '当前为「跳过完整安装」模式：仅装了管理后台最小依赖，推理 / 模型功能需补装完整环境'
    : (missingMods.length ? '检测到缺失模块：' + missingMods.join(', ') : '运行环境已就绪；可修复 / 重装运行环境，或按需切换 GPU 版 PyTorch');
  const installedAny = torchVariant !== 'none';
  return '<div class="card"><div class="card-head"><h3 class="card-title">本机运行环境</h3>' +
    '<span class="card-sub">' + esc(titleHint) + '</span></div>' +
    '<div class="kv small">' +
    '<span class="k">Python</span><span class="mono">' + esc(env.python || (s.platform || {}).python || '—') + ' · ' + esc(env.portable_runtime ? '便携 runtime/' : '系统 Python') + '</span>' +
    '<span class="k">PyTorch</span><span>' + esc(torchLabel) + (tc.version ? ' · <span class="mono">' + esc(tc.version) + '</span>' : '') +
      (torchVariant === 'gpu' ? ' · CUDA ' + (tc.cuda ? '<span class="pill green">可用</span>' : '<span class="pill orange">不可用</span>') : '') + '</span>' +
    '<span class="k">GPU</span><span>' + (gpu.name ? esc(gpu.name) + ' · 显存 ' + num(gpu.memory_total_mb ? gpu.memory_total_mb / 1024 : 0) + ' GB · 驱动 ' + esc(gpu.driver || '—') : '未检测到 NVIDIA GPU（使用 CPU 推理）') + '</span>' +
    (missingMods.length ? '<span class="k">缺失模块</span><span class="mono">' + esc(missingMods.slice(0, 12).join(', ') + (missingMods.length > 12 ? ' …' : '')) + '</span>' : '') +
    '</div>' +
    '<div class="btn-row">' +
    '<button class="btn sm' + (needsRepair ? ' primary' : '') + '" id="envRepair"' + (envBusy ? ' disabled' : '') + '>' + (needsRepair ? '补装 / 修复运行环境（推荐）' : '修复 / 重新安装运行环境') + '</button>' +
    (torchVariant === 'gpu'
      ? '<button class="btn sm" id="torchToCpu"' + (envBusy ? ' disabled' : '') + '>卸载 GPU 版并回到 CPU 版</button>'
      : '<button class="btn sm' + (installedAny ? '' : ' primary') + '" id="torchToGpu"' + (canGpu && !envBusy ? '' : ' disabled title="' + (envBusy ? '环境任务进行中' : '本机未检测到可用 NVIDIA GPU') + '"') + '>安装 GPU 版（CUDA 12.1，约 2.3GB）</button>') +
    '<span id="torchSwitching" class="small muted hidden">正在切换 PyTorch 变体，可能需要几分钟…</span></div>' +
    '<div id="envInstalling" class="small muted" style="margin-top:8px' + (envBusy ? '' : ';display:none') + '">' +
    (envBusy ? esc((envInstallState.step || '正在补装运行环境') + ' · ' + (envInstallState.percent || 0).toFixed(1) + '%' + (envInstallState.detail ? ' · ' + envInstallState.detail : '')) : '') + '</div>' +
    '<div class="row-between" style="margin-top:12px"><div class="row"><button class="btn sm" id="gpuPkgBtn"' + (envOtherBusy ? ' disabled title="其它环境任务进行中"' : '') + '>' + (gpuPkgUi.open ? '收起 GPU 安装包导入' : '导入 GPU 安装包（离线）') + '</button>' +
    '<span class="small muted">用离线 zip / wheel 目录导入 GPU 版 PyTorch，不联网</span></div></div>' +
    '<div id="gpuPkgPanelWrap">' + (gpuPkgUi.open ? gpuPkgPanelHtml(!!gpuPkgRunning) : '') + '</div>' +
    '<div id="gpuPkgStatus">' + gpuPkgStatusHtml(gpuPkgUi.last) + '</div>' +
    '<div class="btn-row" style="margin-top:12px"><button class="btn sm" data-st-tab="weights">' + icon('models') + ' 去安装 / 下载模型权重</button>' +
    '<span class="small muted">模型权重与运行环境分开管理，点击切换到「模型权重」</span></div>' +
    '<div class="kv small" style="margin-top:10px">' +
    '<span class="k">中文路径兼容</span><span>' + esc(aliasText(paths.root_alias)) + ' · UTF-8 模式 ' + (env.utf8_mode ? '已开启' : '子进程已开启') + '</span>' +
    '<span class="k">设备码</span><span class="mono">' + esc((s.feedback || {}).device_code || '—') + '</span>' +
    '<button class="btn sm" id="copyDeviceCode">复制设备码</button>' +
    '<span class="k">模型目录</span><span class="mono">' + esc(paths.models || '—') + '</span>' +
    (paths.models_alias && paths.models_alias !== 'none' ? '<span class="k">子进程访问</span><span class="mono">' + esc(paths.models_native || '') + '（' + esc(aliasText(paths.models_alias)) + '）</span>' : '') +
    '</div><div class="sep"></div><div class="small muted">「修复 / 重新安装运行环境」用于补装缺失模块或恢复损坏的依赖，已就绪组件会跳过；' +
    '若环境异常，重新双击 <code>start.bat</code> / <code>start.sh</code> 也会自动检查并修复。设备码为每台设备的永久标识。</div></div>';
}

function appTabHtml(s) {
  const values = s.values || {};
  return '<div class="card"><div class="card-head"><h3 class="card-title">应用设置</h3>' +
    '<span class="card-sub">保存即写入本机 data/infer.sqlite3，无需编辑任何环境变量</span></div>' +
    '<div id="stRestart" class="banner warn hidden">部分设置需重启生效：' +
    (s.launcher_managed
      ? '<button class="btn sm primary" id="restartService">立即重启服务</button>'
      : '请关闭窗口后重新双击 <code>start.bat</code> / <code>start.sh</code>') + '</div>' +
    GROUPS.map(([group, title, sub]) => {
      const fields = Object.entries(values).filter(([, meta]) => meta.group === group)
        .map(([name, meta]) => fieldHtml(name, meta)).join('');
      return '<div class="group"><div class="access-step-title">' + esc(title) + '</div>' +
        '<div class="group-sub small muted">' + esc(sub) + '</div>' +
        '<div class="boot-grid">' + fields + '</div></div>';
    }).join('') +
    '<div class="sep"></div><div class="btn-row"><button class="btn primary" id="saveBoot">保存设置</button></div></div>';
}

function accountTabHtml(s) {
  const ep = s.endpoint || {};
  const fb = s.feedback || {};
  const devCode = fb.device_code || '—';
  const endpointCard = '<div class="card"><div class="card-head"><h3 class="card-title">云端服务地址（自动获取）</h3>' +
    '<button class="btn sm" id="refreshEndpoint">' + icon('refresh') + '立即刷新</button></div>' +
    '<div class="kv small"><span class="k">当前后端地址</span><span class="mono">' + esc(ep.api_base || '未获取到（使用本地缓存）') + '</span>' +
    '<span class="k">发现来源</span><span class="mono">' + esc(ep.source || '—') + '</span>' +
    '<span class="k">更新时间</span><span>' + esc(ep.updated_at || '—') + '</span>' +
    '<span class="k">版本</span><span>v' + esc(s.version || '') + ' · ' + esc((s.platform || {}).os || '') + ' · Python ' + esc((s.platform || {}).python || '') + ' · CPU ' + num((s.platform || {}).cpu_count) + ' 核</span></div>' +
    '<div class="sep"></div><div class="small muted">云端地址来自固定 GitHub <code>endpoint.json</code>（GitHub Pages / raw / jsDelivr 多源回退），服务器更换地址后本机自动跟随。</div></div>';
  const adminCard = '<div class="card"><div class="card-head"><h3 class="card-title">后台管理密码</h3>' +
    '<button class="btn sm" id="changeAdminPwd">修改管理密码</button></div>' +
    '<div class="small muted">修改后旧会话立即失效，其它标签页需重新输入新密码。</div></div>';
  const feedbackCard = '<div class="card"><div class="card-head"><h3 class="card-title">问题反馈与上报</h3>' +
    '<span class="card-sub">' + (fb.enabled ? '匿名异常明细自动上报已开启' : '异常明细上报已关闭') + ' · 无需登录云端账号</span></div>' +
    '<div class="field"><label for="fbMessage">描述遇到的问题（自动附带脱敏运行环境与最近错误日志；允许匿名上报）</label>' +
    '<textarea id="fbMessage" rows="3" placeholder="例如：加载模型时提示内存不足，或某次请求报错"></textarea></div>' +
    '<div class="btn-row"><button class="btn primary" id="fbSend">上报问题</button></div>' +
    '<div class="sep"></div><div class="kv small"><span class="k">设备码</span><span class="mono">' + esc(devCode) + '</span>' +
    '<button class="btn sm" id="copyDeviceCode">复制设备码</button>' +
    '<span class="k">明细上报地址</span><span class="mono">' + esc(fb.endpoint || '—') + '</span>' +
    '<span class="k">匿名存在上报</span><span>' + (fb.presence_enabled ? '已开启（仅节点计数）' : '已关闭') + '</span>' +
    '<span class="k">待发送</span><span>' + num(fb.pending || 0) + ' 条</span>' +
    '<span class="k">节点标识</span><span class="mono">' + esc(fb.node_id || '—') + '</span></div>' +
    '<div class="small muted">把设备码发给开发者即可检索该设备的报错日志；同一设备同一错误只记录一次。' +
    '「匿名存在上报」与「异常自动上报」可在「应用设置 · 接入与安全」中调整。</div></div>';
  const runtimeCard = '<div class="card"><div class="card-head"><h3 class="card-title">更多设置</h3><span class="card-sub">模型加载、共享算力与 API Key</span></div>' +
    '<div class="btn-row">' +
    '<button class="btn sm ghost" data-nav="models">模型配置 ' + icon('arrow') + '</button>' +
    '<button class="btn sm ghost" data-nav="provider">共享配置 ' + icon('arrow') + '</button>' +
    '<button class="btn sm ghost" data-nav="users">Key 管理中心 ' + icon('arrow') + '</button></div></div>';
  return endpointCard + adminCard + feedbackCard + runtimeCard;
}
