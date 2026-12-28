# RetroSyn 节点 · Windows 零前置在线 Python 准备脚本
# 当新电脑没有系统 Python 时，由 start.bat 调用：
#   1. 检测 GPU 并打开与 bootstrap.py 共用的「安装前确认」Web 页面；
#   2. 用户点击「确定安装」后才下载便携 Python 3.10 到 runtime/（多线程分片 + 断点续传）；
#   3. 便携 Python 就绪后停止安装页服务，直接调用 runtime\python.exe scripts\bootstrap.py --confirmed
#      继续安装 GPU/CPU 版 PyTorch 与全部依赖；bootstrap.py 退出码 42 表示全部完成，
#      由 start.bat 衔接启动正式管理后台。
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$root = Split-Path -Parent $PSScriptRoot
$rt = Join-Path $root 'runtime'
$boot = Join-Path $root 'data\bootstrap'
New-Item -ItemType Directory -Force -Path $boot | Out-Null

$statusFile = Join-Path $boot 'status.json'
$startFlag = Join-Path $boot 'start.flag'
$cancelFlag = Join-Path $boot 'cancel.flag'
$cleanupFlag = Join-Path $boot 'cleanup.flag'
$skipFlag = Join-Path $boot 'skip.flag'
$confirmFile = Join-Path $boot 'confirmed'
$logFile = Join-Path $boot 'install.log'
$port = 8001
# 优先读取 Web「设置」中的端口（rs:PORT）；未安装 Python 时回退默认 8001
try {
    $pyCmd = (Get-Command python -ErrorAction SilentlyContinue)
    if ($pyCmd) {
        $dbPath = Join-Path $root 'data\infer.sqlite3'
        if (Test-Path $dbPath) {
            $code = 'import json,sqlite3,sys;c=sqlite3.connect("file:"+sys.argv[1].replace(chr(92),"/")+"?mode=ro",uri=True);r=c.execute("SELECT value FROM kv WHERE key=''rs:PORT''").fetchone();print(int(json.loads(r[0])) if r else 0)'
            $p = & $pyCmd.Source -c $code $dbPath 2>$null
            if ($p -and [int]$p -ge 1 -and [int]$p -le 65535) { $port = [int]$p }
        }
    }
} catch {}

$asset = 'cpython-3.10.15+20241016-x86_64-pc-windows-msvc-install_only.tar.gz'
# 下载源候选：国内 CDN（npmmirror）优先，官方 GitHub 与代理兜底；运行时实测选最快
$dlSources = @(
    @{ name = 'npmmirror'; url = "https://registry.npmmirror.com/-/binary/python-build-standalone/20241016/$asset" },
    @{ name = 'github'; url = "https://github.com/astral-sh/python-build-standalone/releases/download/20241016/$asset" },
    @{ name = 'ghproxy'; url = "https://gh-proxy.com/https://github.com/astral-sh/python-build-standalone/releases/download/20241016/$asset" }
)
$url = $dlSources[0].url
$archive = Join-Path $boot $asset
$aliveFile = Join-Path $boot 'web-alive.stamp'
$pageAliveTimeoutSec = 10
$script:PageClosed = $false

function Write-TextNoBom([string]$path, [string]$text) {
    # 原子写入 + 重试：Web 服务进程可能同时在读 status.json，直接 WriteAllText 会报
    # 「being used by another process」。先写临时文件再 Move/Replace 覆盖，冲突时短暂重试。
    # 注意：PowerShell 会把 $null 转成空字符串，File.Replace 的备份路径必须传 [NullString]::Value，
    # 否则每次写入都会抛「路径的形式不合法」，状态永远停留在首次写入的 confirm。
    $enc = New-Object System.Text.UTF8Encoding($false)
    $tmp = $path + '.tmp-' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
    for ($i = 0; $i -lt 8; $i++) {
        try {
            [IO.File]::WriteAllText($tmp, $text, $enc)
            if (Test-Path -LiteralPath $path) {
                [IO.File]::Replace($tmp, $path, [NullString]::Value)
            } else {
                [IO.File]::Move($tmp, $path)
            }
            return
        } catch {
            try { if (Test-Path -LiteralPath $tmp) { Remove-Item -Force -LiteralPath $tmp -ErrorAction SilentlyContinue } } catch {}
            Start-Sleep -Milliseconds (40 * ($i + 1))
        }
    }
    # 兜底：Replace/Move 都不可用时直接覆盖写，避免状态文件长期停在旧值导致页面不刷新
    try { [IO.File]::WriteAllText($path, $text, $enc) } catch {}
}

function Test-PageClosed {
    # 页面每次轮询 /api/status 都会刷新 web-alive.stamp 的修改时间；
    # 超过阈值没刷新（浏览器标签被关闭/进程被杀）视为用户关闭了安装页面。
    if ($script:PageClosed) { return $true }
    try {
        if (Test-Path -LiteralPath $aliveFile) {
            $last = [IO.File]::GetLastWriteTimeUtc($aliveFile)
            if (((Get-Date).ToUniversalTime() - $last).TotalSeconds -gt $pageAliveTimeoutSec) {
                $script:PageClosed = $true
                return $true
            }
        }
    } catch {}
    return $false
}
function Add-BootLog([string]$msg) {
    $line = (Get-Date -Format 'HH:mm:ss') + '  ' + $msg
    $script:STATE['logs'] = @($script:STATE['logs'] + $line)
    if ($script:STATE['logs'].Count -gt 120) { $script:STATE['logs'] = @($script:STATE['logs'] | Select-Object -Last 100) }
    try { [IO.File]::AppendAllText($logFile, $line + "`n", (New-Object System.Text.UTF8Encoding($false))) } catch {}
    Write-Host $line
}
function Set-BootState([string]$status, [double]$percent, [string]$step, [string]$detail, $extra = $null) {
    $script:STATE['status'] = $status
    $script:STATE['percent'] = $percent
    $script:STATE['step'] = $step
    $script:STATE['detail'] = $detail
    if ($null -ne $extra) {
        if ($extra -is [System.Collections.IDictionary]) {
            foreach ($key in $extra.Keys) { $script:STATE[[string]$key] = $extra[$key] }
        } else {
            foreach ($p in $extra.PSObject.Properties) { $script:STATE[$p.Name] = $p.Value }
        }
    }
    Write-TextNoBom $statusFile (([PSCustomObject]$script:STATE) | ConvertTo-Json -Depth 8 -Compress)
}

function Remove-PathRetry([string]$path, [bool]$recurse) {
    # Windows 上文件可能被刚结束的下载线程/杀毒短暂占用：短暂重试，确保删除成功
    for ($i = 0; $i -lt 8; $i++) {
        if (-not (Test-Path -LiteralPath $path)) { return $true }
        try {
            if ($recurse) { Remove-Item -Recurse -Force -LiteralPath $path -ErrorAction SilentlyContinue }
            else { Remove-Item -Force -LiteralPath $path -ErrorAction SilentlyContinue }
            if (-not (Test-Path -LiteralPath $path)) { return $true }
        } catch {}
        Start-Sleep -Milliseconds (120 * ($i + 1))
    }
    return (-not (Test-Path -LiteralPath $path))
}

function Clear-InstallResiduals {
    $removed = @()
    foreach ($pat in @('*.part', '*.part.*', '*.tar.gz')) {
        foreach ($p in @(Get-ChildItem -LiteralPath $boot -Filter $pat -File -ErrorAction SilentlyContinue)) {
            if (Remove-PathRetry $p.FullName $false) { $removed += $p.Name }
        }
    }
    foreach ($d in @(Get-ChildItem -LiteralPath $boot -Filter 'dl-*' -Directory -ErrorAction SilentlyContinue)) {
        if (Remove-PathRetry $d.FullName $true) { $removed += $d.Name }
    }
    $extract = Join-Path $boot 'extract'
    if ((Test-Path $extract) -and (Remove-PathRetry $extract $true)) { $removed += 'extract/' }
    if ((Test-Path $rt) -and -not (Test-Path (Join-Path $rt 'python.exe'))) {
        if (Remove-PathRetry $rt $true) { $removed += 'runtime/' }
    }
    return $removed
}

# 便携 Python 分片下载器（.NET 后台线程，PowerShell 主线程只轮询进度/取消标记）
$dlCode = @'
using System;
using System.IO;
using System.Net;
using System.Threading;
using System.Collections.Generic;

public class RSMultiDownloader
{
    public long Total;
    public long Done;
    public volatile bool Cancel;
    public volatile string Error;
    public volatile bool IsDone;
    public int ThreadsUsed;

    static RSMultiDownloader()
    {
        try {
            ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072 | (SecurityProtocolType)768 | SecurityProtocolType.Tls;
            ServicePointManager.DefaultConnectionLimit = 16;
        } catch { }
    }

    static void Probe(string url, out bool range, out long total)
    {
        range = false; total = 0;
        // 先用 HEAD 探测大小与 Accept-Ranges
        try
        {
            var req = (HttpWebRequest)WebRequest.Create(url);
            req.Method = "HEAD";
            req.Timeout = 20000;
            req.UserAgent = "RetroSyn-Node-Bootstrap";
            using (var resp = (HttpWebResponse)req.GetResponse())
            {
                total = resp.ContentLength;
                string ar = resp.Headers["Accept-Ranges"];
                range = total > 0 && ar != null && ar.IndexOf("bytes", StringComparison.OrdinalIgnoreCase) >= 0;
            }
        }
        catch { total = 0; range = false; }
        if (total > 0 && range) return;
        // 回退用 Range: bytes=0-0 再确认一次
        try
        {
            var req = (HttpWebRequest)WebRequest.Create(url);
            req.Timeout = 20000;
            req.UserAgent = "RetroSyn-Node-Bootstrap";
            req.AddRange(0, 0);
            using (var resp = (HttpWebResponse)req.GetResponse())
            {
                string cr = resp.Headers["Content-Range"];
                if (resp.StatusCode == HttpStatusCode.PartialContent && !string.IsNullOrEmpty(cr))
                {
                    int slash = cr.LastIndexOf('/');
                    long t;
                    if (slash > 0 && long.TryParse(cr.Substring(slash + 1), out t) && t > 0)
                    {
                        total = t; range = true;
                    }
                }
            }
        }
        catch { }
    }

    public void Start(string url, string dir, string finalPath, int threads)
    {
        IsDone = false; Error = null; Done = 0; Total = 0;
        var th = new Thread(delegate() {
            try { Run(url, dir, finalPath, threads); }
            catch (Exception ex) { Error = ex.Message; }
            finally { IsDone = true; }
        });
        th.IsBackground = true;
        runThread = th;
        th.Start();
    }

    public void CancelNow()
    {
        // 终止下载并等待各分片线程退出（最多 ~6 秒），确保文件句柄已释放、上层可立即删除残留
        Cancel = true;
        try {
            if (workerThreads != null) {
                for (int i = 0; i < workerThreads.Length; i++)
                    if (workerThreads[i] != null) workerThreads[i].Join(1200);
            }
        } catch { }
        try { if (runThread != null) runThread.Join(3000); } catch { }
        try { IsDone = true; } catch { }
    }
    private Thread runThread;
    private Thread[] workerThreads;

    void Run(string url, string dir, string finalPath, int threads)
    {
        Directory.CreateDirectory(dir);
        bool range; long total;
        Probe(url, out range, out total);
        Total = total;
        if (range && total >= 2 * 1024 * 1024)
        {
            int n = threads;
            int bySize = (int)(total / (1024 * 1024));
            if (bySize < n) n = bySize;
            if (n < 2) n = 2;
            if (n > 8) n = 8;
            ThreadsUsed = n;
            long chunk = (total + n - 1) / n;
            var ths = new List<Thread>();
            Exception firstErr = null;
            long[] starts = new long[n];
            long[] ends = new long[n];
            int count = 0;
            for (int i = 0; i < n; i++)
            {
                long s = i * chunk;
                long e = Math.Min(total - 1, s + chunk - 1);
                if (s > e) break;
                starts[count] = s; ends[count] = e;
                int idx = count;
                count++;
                var th = new Thread(delegate() {
                    try { DownloadRange(url, Path.Combine(dir, "part-" + idx.ToString("00")), starts[idx], ends[idx]); }
                    catch (OperationCanceledException) { }
                    catch (Exception ex) { lock (this) { if (firstErr == null) firstErr = ex; } Cancel = true; }
                });
                th.IsBackground = true;
                th.Start();
                ths.Add(th);
            }
            workerThreads = ths.ToArray();
            foreach (var th in ths) th.Join();
            workerThreads = null;
            if (firstErr != null) throw firstErr;
            if (Cancel) throw new OperationCanceledException();
            using (var fs = new FileStream(finalPath, FileMode.Create, FileAccess.Write, FileShare.None))
            {
                for (int i = 0; i < count; i++)
                {
                    string p = Path.Combine(dir, "part-" + i.ToString("00"));
                    if (!File.Exists(p)) throw new Exception("分片缺失：" + p);
                    using (var pf = new FileStream(p, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                    {
                        byte[] buf = new byte[1048576];
                        int r;
                        while ((r = pf.Read(buf, 0, buf.Length)) > 0)
                        {
                            if (Cancel) throw new OperationCanceledException();
                            fs.Write(buf, 0, r);
                        }
                    }
                }
            }
            var fi = new FileInfo(finalPath);
            if (fi.Length != total) throw new Exception("合并后大小不一致：" + fi.Length + "/" + total);
        }
        else
        {
            ThreadsUsed = 1;
            DownloadSingle(url, finalPath);
        }
    }

    void DownloadSingle(string url, string finalPath)
    {
        for (int attempt = 0; attempt < 3; attempt++)
        {
            if (Cancel) throw new OperationCanceledException();
            try
            {
                var req = (HttpWebRequest)WebRequest.Create(url);
                req.Timeout = 40000; req.ReadWriteTimeout = 40000;
                req.UserAgent = "RetroSyn-Node-Bootstrap";
                long prev = Done;
                using (var resp = (HttpWebResponse)req.GetResponse())
                {
                    var buf = new byte[262144];
                    using (var s = resp.GetResponseStream())
                    using (var fs = new FileStream(finalPath, FileMode.Create, FileAccess.Write, FileShare.None))
                    {
                        int n;
                        while ((n = s.Read(buf, 0, buf.Length)) > 0)
                        {
                            if (Cancel) throw new OperationCanceledException();
                            fs.Write(buf, 0, n);
                            Interlocked.Add(ref doneField, n);
                        }
                    }
                }
                return;
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception) { if (attempt == 2) throw; Thread.Sleep(800); }
        }
    }

    void DownloadRange(string url, string path, long start, long end)
    {
        long expected = end - start + 1;
        for (int attempt = 0; attempt < 4; attempt++)
        {
            if (Cancel) throw new OperationCanceledException();
            long have = File.Exists(path) ? new FileInfo(path).Length : 0;
            if (have >= expected) { return; }
            if (attempt == 0 && have > 0) Interlocked.Add(ref doneField, have);
            try
            {
                var req = (HttpWebRequest)WebRequest.Create(url);
                req.Timeout = 30000; req.ReadWriteTimeout = 30000;
                req.UserAgent = "RetroSyn-Node-Bootstrap";
                req.AddRange(start + have, end);
                using (var resp = (HttpWebResponse)req.GetResponse())
                {
                    if (resp.StatusCode != HttpStatusCode.PartialContent)
                        throw new Exception("服务器不支持分片下载（HTTP " + (int)resp.StatusCode + "）");
                    var buf = new byte[262144];
                    using (var s = resp.GetResponseStream())
                    using (var fs = new FileStream(path, have > 0 ? FileMode.Append : FileMode.Create, FileAccess.Write, FileShare.Read))
                    {
                        int n;
                        while ((n = s.Read(buf, 0, buf.Length)) > 0)
                        {
                            if (Cancel) throw new OperationCanceledException();
                            fs.Write(buf, 0, n);
                            Interlocked.Add(ref doneField, n);
                        }
                    }
                }
                long got = new FileInfo(path).Length;
                if (got >= expected) return;
                throw new Exception("分片不完整：" + got + "/" + expected);
            }
            catch (OperationCanceledException) { throw; }
            catch (Exception)
            {
                if (attempt == 3) throw;
                Thread.Sleep(800);
            }
        }
    }

    private long doneField;
    public long DoneBytes { get { return Interlocked.Read(ref doneField); } }

    // 并行探测各下载源：每个源在独立线程读最多 512KB，返回按实测速度降序的索引数组（不可用速度 0）
    public static int[] RankSources(string[] urls, int sampleBytes)
    {
        int n = urls.Length;
        double[] speeds = new double[n];
        Thread[] ths = new Thread[n];
        for (int i = 0; i < n; i++)
        {
            int idx = i;
            ths[i] = new Thread(delegate() {
                var sw = System.Diagnostics.Stopwatch.StartNew();
                try
                {
                    var req = (HttpWebRequest)WebRequest.Create(urls[idx]);
                    req.Timeout = 8000; req.ReadWriteTimeout = 8000;
                    req.UserAgent = "RetroSyn-Node-Bootstrap";
                    req.AddRange(0, sampleBytes - 1);
                    using (var resp = (HttpWebResponse)req.GetResponse())
                    using (var s = resp.GetResponseStream())
                    {
                        byte[] buf = new byte[65536];
                        long got = 0;
                        int r;
                        while (got < sampleBytes && (r = s.Read(buf, 0, buf.Length)) > 0)
                        {
                            got += r;
                            if (sw.Elapsed.TotalSeconds > 8.0) break;
                        }
                        sw.Stop();
                        if (got > 0)
                        {
                            double sec = Math.Max(0.05, sw.Elapsed.TotalSeconds);
                            speeds[idx] = got / sec / (1024.0 * 1024.0);
                        }
                    }
                }
                catch { speeds[idx] = 0; }
            });
            ths[i].IsBackground = true;
            ths[i].Start();
        }
        for (int i = 0; i < n; i++) ths[i].Join(12000);
        int[] order = new int[n];
        for (int i = 0; i < n; i++) order[i] = i;
        Array.Sort(order, delegate(int a, int b) { return speeds[b].CompareTo(speeds[a]); });
        return order;
    }
}
'@
try {
    if (-not ('RSMultiDownloader' -as [type])) {
        Add-Type -TypeDefinition $dlCode -Language CSharp -ErrorAction Stop
    }
} catch {
    Write-Host ('[RetroSyn] 多线程下载组件初始化失败，将回退单连接：' + $_.Exception.Message)
}
if (Test-Path (Join-Path $rt 'python.exe')) {
    Write-Host '[RetroSyn] 便携 Python 已存在。'
    exit 0
}

# 每次启动重置确认标记；必须重新点击「确定安装」才继续
Remove-Item -Force -ErrorAction SilentlyContinue $startFlag, $cancelFlag, $cleanupFlag, $confirmFile

# 检测 GPU
$gpuName = ''; $vram = 0.0; $driver = ''; $cuda = ''; $available = $false
try {
    $smi = & nvidia-smi 2>$null | Out-String
    if ($smi -match 'CUDA Version:\s*([0-9.]+)') { $cuda = $Matches[1] }
    $q = & nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits 2>$null
    if ($q) {
        $parts = @($q)[0] -split ','
        if ($parts.Count -ge 1) { $gpuName = $parts[0].Trim(); $available = $true }
        if ($parts.Count -ge 2) { try { $vram = [Math]::Round([double]$parts[1].Trim() / 1024, 1) } catch {} }
        if ($parts.Count -ge 3) { $driver = $parts[2].Trim() }
    }
} catch {}

# 默认策略：按本机配置自动选择 —— 支持 GPU 时把 GPU 设为首选；无可用 GPU 时回退 CPU。
$canGpu = [bool]($available -and (-not $cuda -or [version]$cuda -ge [version]'12.1'))
$recommended = if ($canGpu) { 'gpu' } else { 'cpu' }
if ($canGpu) {
    $torchLabel = 'GPU 版 PyTorch 2.2.2+cu121（CUDA 12.1，GPU 首选）'
    $estMb = 2382
    $gpuReason = '检测到可用 GPU，默认首选 GPU 版（CUDA 12.1）；也可手动改选 CPU 版'
} else {
    $torchLabel = 'CPU 版 PyTorch 2.2.2（无可用 GPU 时默认）'
    $estMb = 295
    $gpuReason = if ($available) { '驱动 CUDA 版本低于 12.1，GPU 版不可用（将安装 CPU 版）' } else { '未识别到可用 GPU，将安装 CPU 版' }
}

$script:STATE = [ordered]@{
    status = 'confirm'; percent = 0; step = '等待确认安装'
    detail = '检查完成，点击「确定安装」后才会开始下载与安装'
    mode = $recommended; mirror = 'auto'; confirmed = $false; can_cancel = $false; cancelled = $false
    can_skip = $true; skipped = $false
    rehearse = $false; models_dir = ''; done = $false
    gpu = [ordered]@{ available = $available; name = $gpuName; vram_gb = $vram; driver = $driver; cuda = $cuda; recommended = $recommended; can_gpu = $canGpu; reason = $gpuReason }
    plan = [ordered]@{ need_python = $true; python_mb = 35; torch = $torchLabel; packages = 39; estimated_mb = $estMb; mirror = 'auto'; effective_mode = $recommended; gpu_optional = $true }
    runtime_python = ''; missing = @(); logs = @(); error = ''
    os = [Environment]::OSVersion.VersionString
}
Add-BootLog ('环境检查完成：GPU=' + ($gpuName -or '未检测到') + ' · 方案=' + $recommended.ToUpper() + ' · 等待用户点击「确定安装」')
Set-BootState 'confirm' 0 '等待确认安装' '检查完成，点击「确定安装」后才会开始下载与安装'

# 直接用独立 PowerShell 进程承载安装页服务（不用 Start-Job：后台作业会话会挂死 TcpListener 请求处理）
$webArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $PSScriptRoot 'bootstrap-web.ps1'), '-Port', [string]$port, '-ScriptsDir', $PSScriptRoot)
$webProc = [System.Diagnostics.Process]::new()
$webProc.StartInfo.FileName = (Get-Command powershell.exe -ErrorAction Stop).Source
$webProc.StartInfo.Arguments = ($webArgs | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
$webProc.StartInfo.UseShellExecute = $false
$webProc.StartInfo.CreateNoWindow = $true
$webProc.Start() | Out-Null
# 等待安装确认页监听就绪再打开浏览器；80ms 探测，就绪即开，不做额外 Add-Type/DoEvents 拖慢
$pageUrl = 'http://127.0.0.1:' + $port + '/'
Write-Host ('[RetroSyn] 安装确认页地址：' + $pageUrl)
# HTML 与目录选择均由独立进程承载，监听就绪即打印并打开，不再等待 /api/status 探测
Start-Sleep -Milliseconds 300
try { Start-Process $pageUrl } catch { Write-Host ('[RetroSyn] 若浏览器未自动打开，请手动访问：' + $pageUrl) }

function Get-DownloadSourceOrder {
    # 用 .NET 后台线程并行测速（不依赖 ThreadJob 模块），返回按速度降序的源列表
    try {
        if ('RSMultiDownloader' -as [type]) {
            $urls = [string[]]@($dlSources | ForEach-Object { $_.url })
            $order = [RSMultiDownloader]::RankSources($urls, 524288)
            $ranked = @()
            foreach ($i in $order) {
                $s = $dlSources[$i]
                $ranked += @{ name = $s.name; url = $s.url; speed = 0.0 }
            }
            # 实测速度记录：与 order 对应，仅用于日志
            $ranked = @($ranked)
            $desc = ($order | ForEach-Object { $dlSources[$_].name }) -join ' > '
            Add-BootLog ('Python 下载源测速结果（快→慢）：' + $desc)
            return $ranked
        }
    } catch {
        Add-BootLog ('下载源测速失败，使用默认顺序：' + $_.Exception.Message)
    }
    return @($dlSources | ForEach-Object { @{ name = $_.name; url = $_.url } })
}

function Invoke-DownloadArchive {
    # 下载便携 Python 到 $archive；多源测速选最快 + 多线程分片 + 断点续传，失败自动切换下一源
    if ((Test-Path $archive) -and ((Get-Item $archive).Length -gt 0)) {
        Add-BootLog '复用已下载的 Python 压缩包'
        return
    }
    $ordered = @(Get-DownloadSourceOrder)
    $lastErr = ''
    foreach ($src in $ordered) {
        if ((Test-Path $cancelFlag) -or (Test-Path $cleanupFlag) -or (Test-PageClosed)) { throw '用户已终止安装' }
        $url = $src.url
        Add-BootLog ('尝试下载源 ' + $src.name + '：' + $url)
        $dlDir = Join-Path $boot ('dl-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
        try {
            if ('RSMultiDownloader' -as [type]) {
                $dl = New-Object RSMultiDownloader
                $dl.Start($url, $dlDir, $archive, 6)
                $t0 = Get-Date
                $lastReport = [DateTime]::MinValue
                $loggedThreads = $false
                $stallSince = Get-Date
                $lastDone = -1L
                while (-not $dl.IsDone) {
                    if ((Test-Path $cancelFlag) -or (Test-Path $cleanupFlag) -or (Test-PageClosed)) {
                        # CancelNow 会等待分片线程退出并释放句柄，随后上层才能可靠删除残留
                        $dl.CancelNow()
                        throw '用户已终止安装'
                    }
                    if (-not $loggedThreads -and $dl.ThreadsUsed -gt 0) {
                        $loggedThreads = $true
                        Add-BootLog ('Python 下载方式：' + $(if ($dl.ThreadsUsed -gt 1) { '多线程分片 ' + $dl.ThreadsUsed + ' 线程' } else { '单连接' }) + '（' + $src.name + '）')
                    }
                    $now = Get-Date
                    $curDone = $dl.DoneBytes
                    if ($curDone -gt $lastDone) { $lastDone = $curDone; $stallSince = $now }
                    if (($now - $stallSince).TotalSeconds -gt 25) { throw ('下载停滞超过 25 秒（' + $src.name + '）') }
                    if (($now - $lastReport).TotalMilliseconds -ge 350) {
                        $lastReport = $now
                        $done = $dl.DoneBytes
                        $total = $dl.Total
                        $sec = [Math]::Max(0.1, ($now - $t0).TotalSeconds)
                        $speed = $done / $sec / 1MB
                        if ($total -gt 0) {
                            $pct = 2 + 30.0 * $done / $total
                            $detail = ('[{0}] {1:N1} / {2:N1} MB · {3:N1} MB/s' -f $src.name, ($done / 1MB), ($total / 1MB), $speed)
                        } else {
                            $pct = [Math]::Min(32.0, 2 + $done / (35MB) * 30.0)
                            $detail = ('[{0}] {1:N1} MB · {2:N1} MB/s' -f $src.name, ($done / 1MB), $speed)
                        }
                        Set-BootState 'installing' ([Math]::Round($pct, 1)) '下载便携 Python' $detail
                    }
                    Start-Sleep -Milliseconds 200
                }
                if ($dl.Error) { throw $dl.Error }
                try { Remove-Item -Recurse -Force -LiteralPath $dlDir -ErrorAction SilentlyContinue } catch {}
                if (-not (Test-Path $archive)) { throw '下载结果缺失' }
                return
            }
            # 回退：PowerShell 单连接下载
            $req = [System.Net.HttpWebRequest]::Create($url)
            $req.Timeout = 40000
            $req.ReadWriteTimeout = 40000
            $req.UserAgent = 'RetroSyn-Node-Bootstrap'
            $resp = $req.GetResponse()
            try {
                $total = [int64]$resp.ContentLength
                $stream = $resp.GetResponseStream()
                $tmp = $archive + '.part'
                $fs = [IO.File]::Create($tmp)
                $buf = New-Object byte[] (262144)
                $done = 0L
                $t0 = [DateTime]::UtcNow
                $lastReport = [DateTime]::MinValue
                try {
                    while (($n = $stream.Read($buf, 0, $buf.Length)) -gt 0) {
                        if ((Test-Path $cancelFlag) -or (Test-Path $cleanupFlag) -or (Test-PageClosed)) { throw '用户已终止安装' }
                        $fs.Write($buf, 0, $n)
                        $done += $n
                        if (((Get-Date) - $lastReport).TotalMilliseconds -ge 350) {
                            $lastReport = Get-Date
                            $pct = if ($total -gt 0) { 2 + 30.0 * $done / $total } else { [Math]::Min(32.0, 2 + $done / (35MB) * 30.0) }
                            $sec = [Math]::Max(0.1, ((Get-Date) - $t0).TotalSeconds)
                            $speed = $done / $sec / 1MB
                            $sizeTxt = if ($total -gt 0) { ('{0:N1} / {1:N1} MB' -f ($done / 1MB), ($total / 1MB)) } else { ('{0:N1} MB' -f ($done / 1MB)) }
                            Set-BootState 'installing' ([Math]::Round($pct, 1)) '下载便携 Python' ('[' + $src.name + '] ' + $sizeTxt + ' · ' + ('{0:N1}' -f $speed) + ' MB/s')
                        }
                    }
                } finally {
                    $fs.Close(); $stream.Close()
                }
                if ($total -gt 0 -and $done -lt $total) { throw '下载不完整，请重试' }
                Move-Item -Force $tmp $archive
                return
            } finally {
                $resp.Close()
            }
        } catch {
            $msg = $_.Exception.Message
            if ($msg -like '*用户已终止安装*') {
                try { Remove-Item -Recurse -Force -LiteralPath $dlDir -ErrorAction SilentlyContinue } catch {}
                Remove-Item -Force -ErrorAction SilentlyContinue ($archive + '.part')
                throw
            }
            $lastErr = $msg
            try { Remove-Item -Recurse -Force -LiteralPath $dlDir -ErrorAction SilentlyContinue } catch {}
            Remove-Item -Force -ErrorAction SilentlyContinue ($archive + '.part'), $archive
            Add-BootLog ('下载源 ' + $src.name + ' 失败，切换下一个：' + $msg.Substring(0, [Math]::Min(120, $msg.Length)))
        }
    }
    throw ('所有下载源均失败：' + $lastErr)
}

$deadline = (Get-Date).AddHours(2)
$handoffToBootstrap = $false
$skipMode = $false
try {
    while ($true) {
        while (-not (Test-Path $startFlag)) {
            if (Test-Path $cleanupFlag) {
                Remove-Item -Force -ErrorAction SilentlyContinue $cleanupFlag
                $removed = Clear-InstallResiduals
                Set-BootState 'confirm' 0 '残留已清理' '点击「确定安装」后才会开始下载与安装' @{ confirmed = $false; can_cancel = $false; error = '' }
                Add-BootLog ('已清理残留：' + ($removed -join ', '))
            }
            if (Test-Path $skipFlag) {
                # 用户点了「跳过完整安装」：用 skip.flag 触发后续分支（该标记同时驱动 start.bat 跳过完整检查）
                if (-not (Test-Path $startFlag)) { Write-TextNoBom $startFlag '1' }
            }
            if ((Get-Date) -gt $deadline) { throw '等待确认超时，请重新运行 start.bat' }
            if ($webProc.HasExited) { throw ('Web 服务异常退出，代码 ' + $webProc.ExitCode) }
            Start-Sleep -Milliseconds 300
        }
        Remove-Item -Force -ErrorAction SilentlyContinue $startFlag, $cancelFlag, $cleanupFlag
        # 重新开始安装：重置页面关闭标记与心跳，避免上次关闭页面的状态误伤新一轮安装
        $script:PageClosed = $false
        try { [IO.File]::WriteAllText($aliveFile, [string](Get-Date).Ticks, (New-Object System.Text.UTF8Encoding($false))) } catch {}
        $modelsDir = ''
        $modeSel = 'auto'
        $skipMode = Test-Path $skipFlag
        if (Test-Path $confirmFile) {
            try {
                $cdata = [IO.File]::ReadAllText($confirmFile, [Text.Encoding]::UTF8) | ConvertFrom-Json
                if ($cdata.models_dir) { $modelsDir = [string]$cdata.models_dir }
                if ($cdata.mode) { $modeSel = [string]$cdata.mode }
            } catch {}
        }
        if ($skipMode) { $modeSel = 'gateway' }
        # 模式决定口径：auto = 按检测结果（支持 GPU 即 GPU 首选）；gpu = 强制 GPU（不可用则回退 CPU）；cpu = 强制 CPU
        $planMode = if ($modeSel -eq 'cpu') { 'cpu' } elseif ($modeSel -eq 'gpu') { if ($canGpu) { 'gpu' } else { 'cpu' } } else { $recommended }
        $planTorch = if ($planMode -eq 'gpu') { 'GPU 版 PyTorch 2.2.2+cu121（CUDA 12.1，已选 GPU 方案）' } else { 'CPU 版 PyTorch 2.2.2（装完即可运行）' }
        $planEst = if ($planMode -eq 'gpu') { 2382 } else { 295 }
        Set-BootState 'installing' 2 '正在下载便携 Python' '准备连接下载源' @{ confirmed = $true; can_cancel = $true; cancelled = $false; error = ''; models_dir = $modelsDir; mode = $modeSel; effective_mode = $planMode; can_skip = $false; plan = [ordered]@{ need_python = $true; python_mb = 35; torch = $planTorch; packages = 39; estimated_mb = $planEst; mirror = 'auto'; effective_mode = $planMode; gpu_optional = $true } }
        if ($skipMode) {
            Add-BootLog '用户已点击「跳过完整安装」：先下载便携 Python，随后仅安装最小网关依赖（不装 PyTorch / 模型链）'
        } else {
            Add-BootLog ('用户已点击「确定安装」，开始在线下载便携 Python 3.10（模式=' + $modeSel + '，方案=' + $planMode.ToUpper() + '）')
        }

        try {
            Invoke-DownloadArchive
            Add-BootLog ('Python 下载完成：' + ('{0:N1}' -f ((Get-Item $archive).Length / 1MB)) + ' MB')

            Set-BootState 'installing' 34 '解压运行环境' ''
            $extract = Join-Path $boot 'extract'
            if (Test-Path $extract) { Remove-Item -Recurse -Force -LiteralPath $extract -ErrorAction SilentlyContinue }
            New-Item -ItemType Directory -Force -Path $extract | Out-Null
            & tar -xzf $archive -C $extract
            if ($LASTEXITCODE -ne 0) { throw '解压失败，系统 tar 不可用' }
            $inner = Join-Path $extract 'python'
            if (-not (Test-Path $inner)) { throw '解压后未找到 python 目录' }
            if (Test-Path $rt) { Remove-Item -Recurse -Force -LiteralPath $rt -ErrorAction SilentlyContinue }
            Move-Item -Path $inner -Destination $rt
            Remove-Item -Recurse -Force -LiteralPath $extract -ErrorAction SilentlyContinue
            Remove-Item -Force -LiteralPath $archive -ErrorAction SilentlyContinue
            if (-not (Test-Path (Join-Path $rt 'python.exe'))) { throw '便携 Python 未就绪' }

            Set-BootState 'installing' 36 '便携 Python 已就绪' '正在进入依赖安装…' @{ runtime_python = (Join-Path $rt 'python.exe') }
            Add-BootLog '便携 Python 3.10 已就绪，即将安装模型依赖'
            $handoffToBootstrap = $true
            break
        } catch {
            $msg = $_.Exception.Message
            $removed = Clear-InstallResiduals
            Remove-Item -Force -ErrorAction SilentlyContinue $cancelFlag, $cleanupFlag, $confirmFile, $aliveFile, $skipFlag
            if ($msg -like '*用户已终止安装*') {
                $reason = if ($script:PageClosed) { '用户关闭安装页面' } else { '用户终止安装' }
                Set-BootState 'cancelled' 0 '已终止安装' '残留文件已清理，可重新点击「确定安装」' @{ status = 'cancelled'; confirmed = $false; cancelled = $true; can_cancel = $false; error = '' }
                Add-BootLog ($reason + '，已清理残留：' + $(if ($removed.Count) { $removed -join ', ' } else { '无' }))
            } else {
                Set-BootState 'error' 0 '安装失败' $msg @{ status = 'error'; confirmed = $false; can_cancel = $false; error = $msg }
                Add-BootLog ('安装失败：' + $msg + '；残留已清理：' + ($removed -join ', '))
                Write-Host '[RetroSyn] 点击下方「重新安装 / 修复」可重试。'
            }
        }
    }
} finally {
    # 停止安装确认页 Web 服务：后续交给 bootstrap.py 在同一个端口继续提供安装页
    try {
        if (-not $webProc.HasExited) {
            Stop-Process -Id $webProc.Id -Force -Confirm:$false -ErrorAction SilentlyContinue
            $webProc.WaitForExit(3000) | Out-Null
        }
        $webProc.Dispose()
    } catch {}
}

if ($handoffToBootstrap) {
    $pyExe = Join-Path $rt 'python.exe'
    # 把用户选择的模式写回 confirmed，让 bootstrap.py 按同一模式继续（auto 时按配置自动选 GPU/CPU）
    if (-not $skipMode) {
        try {
            $c = [PSCustomObject]@{ at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); mode = $modeSel; mirror = 'auto'; models_dir = $modelsDir }
            Write-TextNoBom $confirmFile ($c | ConvertTo-Json -Compress)
        } catch {}
    }
    if ($skipMode) {
        Set-BootState 'installing' 37 '跳过完整安装' '正在安装最小网关依赖（不装 PyTorch / 模型链）…' @{ runtime_python = $pyExe; mode = 'gateway'; effective_mode = 'gateway'; can_cancel = $true }
        Add-BootLog '交接给 bootstrap.py：跳过完整安装，仅安装最小网关依赖（PyTorch 与模型依赖可在管理后台「设置 → 本机运行环境」补装）'
    } else {
        Set-BootState 'installing' 37 '安装依赖' '正在启动依赖安装器…' @{ runtime_python = $pyExe }
        Add-BootLog '交接给 bootstrap.py 继续安装 PyTorch 与全部依赖（浏览器页面无需重新打开）'
    }
    try {
        # 用独立进程调用 bootstrap.py，确保退出码与错误文件可靠传递
        $pyExePath = Join-Path $rt 'python.exe'
        $bootScript = Join-Path $PSScriptRoot 'bootstrap.py'
        $psiPy = New-Object System.Diagnostics.ProcessStartInfo
        $psiPy.FileName = $pyExePath
        $bootArgs = if ($skipMode) { '"' + $bootScript + '" --skip --no-open' } else { '"' + $bootScript + '" --confirmed --no-open' }
        $psiPy.Arguments = $bootArgs
        $psiPy.UseShellExecute = $false
        $p = [System.Diagnostics.Process]::Start($psiPy)
        $p.WaitForExit()
        $rc = $p.ExitCode
    } catch {
        $rc = 1
        Add-BootLog ('启动 bootstrap.py 失败：' + $_.Exception.Message)
        Write-TextNoBom (Join-Path $boot 'bootstrap-py.error') $_.Exception.Message
    }
    exit $rc
}

exit 42
