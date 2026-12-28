# RetroSyn 节点 · 安装确认页 Web 服务（零前置依赖，供 bootstrap.ps1 在无 Python 设备上使用）
# 只读取 status.json 与处理「确定安装」点击，不执行任何下载或安装。
# 使用普通 TcpListener（不经过 HTTP.sys），避免 HttpListener 异常退出后 URL 注册残留导致
# 端口 8001 被内核挂死、后续 start.bat 报「与计算机上的现有注册冲突」。
param([int]$Port = 8001, [string]$ScriptsDir = '')
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8

if (-not $ScriptsDir) { $ScriptsDir = $PSScriptRoot }
$root = Split-Path -Parent $ScriptsDir
$boot = Join-Path $root 'data\bootstrap'
New-Item -ItemType Directory -Force -Path $boot | Out-Null
$statusFile = Join-Path $boot 'status.json'
$startFlag = Join-Path $boot 'start.flag'
$cancelFlag = Join-Path $boot 'cancel.flag'
$cleanupFlag = Join-Path $boot 'cleanup.flag'
$skipFlag = Join-Path $boot 'skip.flag'
$confirmFile = Join-Path $boot 'confirmed'
$pageFile = Join-Path $ScriptsDir 'install-page.html'
$aliveFile = Join-Path $boot 'web-alive.stamp'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$utf8Bom = New-Object System.Text.UTF8Encoding($true)
function Write-TextBom([string]$path, [string]$text) {
    # PowerShell 5.1 读无 BOM 脚本按 ANSI/GBK 解析，含中文的 .ps1 必须带 UTF-8 BOM，否则中文乱码
    [IO.File]::WriteAllText($path, $text, $utf8Bom)
}

function Write-TextNoBom([string]$path, [string]$text) {
    try { [IO.File]::WriteAllText($path, $text, $utf8NoBom) } catch {}
}

function Read-TextShared([string]$path) {
    # 共享读：bootstrap.ps1 正在原子替换 status.json，偶发占用时短暂重试，避免 /api/status 500
    for ($i = 0; $i -lt 6; $i++) {
        try {
            if (-not (Test-Path -LiteralPath $path)) { return '' }
            $fs = [IO.File]::Open($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]'ReadWrite, Delete')
            try {
                $sr = New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8)
                return $sr.ReadToEnd()
            } finally { $fs.Close() }
        } catch {
            Start-Sleep -Milliseconds (30 * ($i + 1))
        }
    }
    return ''
}

function Touch-Alive {
    # 页面每次轮询刷新心跳文件时间，bootstrap.ps1 依据它判断浏览器页面是否已关闭
    try { [IO.File]::WriteAllText($aliveFile, [string](Get-Date).Ticks, $utf8NoBom) } catch {}
}
function Send-Raw($client, [int]$code, [string]$body, [string]$ctype) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($body)
    $reason = if ($code -eq 200) { 'OK' } elseif ($code -eq 503) { 'Service Unavailable' } else { 'Error' }
    $head = "HTTP/1.1 $code $reason`r`nContent-Type: $ctype`r`nContent-Length: $($bytes.Length)`r`nCache-Control: no-store`r`nConnection: close`r`n`r`n"
    $hb = [Text.Encoding]::ASCII.GetBytes($head)
    $s = $client.GetStream()
    $s.Write($hb, 0, $hb.Length)
    $s.Write($bytes, 0, $bytes.Length)
    $s.Flush()
}
function Send-Response($client, [int]$code, [string]$body, [string]$ctype) {
    Send-Raw $client $code $body $ctype
}
function Read-Request($client) {
    $stream = $client.GetStream()
    $ms = New-Object IO.MemoryStream
    $buf = New-Object byte[] 8192
    $headerEnd = -1
    $total = 0
    while ($total -lt 262144) {
        $n = $stream.Read($buf, 0, $buf.Length)
        if ($n -le 0) { break }
        $ms.Write($buf, 0, $n)
        $total += $n
        $arr = $ms.ToArray()
        $idx = [Text.Encoding]::ASCII.GetString($arr).IndexOf("`r`n`r`n")
        if ($idx -ge 0) { $headerEnd = $idx + 4; break }
    }
    if ($headerEnd -lt 0) { return $null }
    $arr = $ms.ToArray()
    $headText = [Text.Encoding]::ASCII.GetString($arr, 0, $headerEnd - 4)
    $lines = $headText -split "`r`n"
    $parts = $lines[0] -split ' '
    $method = if ($parts.Count -ge 1) { $parts[0] } else { 'GET' }
    $target = if ($parts.Count -ge 2) { $parts[1] } else { '/' }
    $contentLength = 0
    foreach ($ln in $lines[1..($lines.Count - 1)]) {
        if ($ln -match '(?i)^Content-Length:\s*(\d+)') { $contentLength = [int]$Matches[1] }
    }
    $bodyBytes = New-Object 'System.Collections.Generic.List[byte]'
    if ($total -gt $headerEnd) { foreach ($b in $arr[$headerEnd..($total - 1)]) { $bodyBytes.Add($b) } }
    while ($bodyBytes.Count -lt $contentLength) {
        $n = $stream.Read($buf, 0, [Math]::Min($buf.Length, $contentLength - $bodyBytes.Count))
        if ($n -le 0) { break }
        foreach ($b in $buf[0..($n - 1)]) { $bodyBytes.Add($b) }
    }
    $bodyText = if ($bodyBytes.Count -gt 0) { [Text.Encoding]::UTF8.GetString($bodyBytes.ToArray()) } else { '' }
    $uri = [Uri]::new('http://127.0.0.1' + $target)
    return [PSCustomObject]@{
        method = $method
        path = $uri.AbsolutePath
        query = $uri.Query.TrimStart('?')
        body = $bodyText
    }
}
function Parse-Query([string]$qs) {
    $q = [ordered]@{}
    if (-not $qs) { return $q }
    foreach ($pair in ($qs -split '&')) {
        if (-not $pair) { continue }
        $kv = $pair -split '=', 2
        $k = [Uri]::UnescapeDataString($kv[0].Replace('+', ' '))
        $v = if ($kv.Count -gt 1) { [Uri]::UnescapeDataString($kv[1].Replace('+', ' ')) } else { '' }
        $q[$k] = $v
    }
    return $q
}

# 目录选择子进程脚本：独立 -STA 进程弹原生对话框，结果写入 JSON 文件（主服务无需阻塞等待）# 安装页服务是隐藏控制台进程，直接 ShowDialog() 会被浏览器盖住/无法抢焦点；
# 用一个 1x1 透明 TopMost 宿主窗口作为 owner 并置前台，确保目录选择框可见。
$pickPs = @'
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$argFile = $args[0]
$argJson = [IO.File]::ReadAllText($argFile, [Text.Encoding]::UTF8)
$a = $argJson | ConvertFrom-Json
$initial = [string]$a.initial
$title = [string]$a.title
$resultFile = [string]$a.resultFile
$chosen = ''; $err = ''
$owner = $null
try {
  Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
  Add-Type -Namespace RSWin -Name Foreground -MemberDefinition '[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);' -ErrorAction SilentlyContinue
  # owner 必须放在主屏可见区域内：模态对话框会相对 owner 居中，放到屏幕外会导致选择框不可见
  $wa = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
  $owner = New-Object System.Windows.Forms.Form
  $owner.FormBorderStyle = 'None'
  $owner.ShowInTaskbar = $false
  $owner.TopMost = $true
  $owner.StartPosition = 'Manual'
  $owner.Location = New-Object System.Drawing.Point([int]($wa.Left + $wa.Width / 2), [int]($wa.Top + $wa.Height / 2))
  $owner.Size = New-Object System.Drawing.Size(1, 1)
  $owner.Opacity = 0
  $owner.Show()
  $owner.Activate()
  try { [void][RSWin.Foreground]::SetForegroundWindow($owner.Handle) } catch {}
  $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
  $dlg.Description = $title
  $dlg.ShowNewFolderButton = $true
  if ($initial -and (Test-Path -LiteralPath $initial -PathType Container)) { $dlg.SelectedPath = $initial }
  if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { $chosen = $dlg.SelectedPath }
} catch {
  $err = $_.Exception.Message
  try {
    $shell = New-Object -ComObject Shell.Application
    $folder = $shell.BrowseForFolder(0, $title, 0, $initial)
    if ($folder -and $folder.Self) { $chosen = [string]$folder.Self.Path }
    if ($chosen) { $err = '' }
  } catch {}
} finally {
  if ($owner) { try { $owner.Close(); $owner.Dispose() } catch {} }
}
$res = [ordered]@{
  ok = [bool](-not $err)
  path = $chosen
  cancelled = [bool](-not $chosen -and -not $err)
  reason = $err
}
try { [IO.File]::WriteAllText($resultFile, (([PSCustomObject]$res) | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding($false))) } catch {}
'@
$lastHomeQuery = [ordered]@{}

# models_dir 只在服务启动时读一次，避免每次 /api/status 都 fork Python 阻塞单线程请求处理
$cachedModelsDir = ''
$dbPath = Join-Path $root 'data\infer.sqlite3'
if (Test-Path $dbPath) {
    try {
        $py = (Get-Command python -ErrorAction SilentlyContinue)
        if ($py) {
            $code = 'import json,sqlite3,sys;c=sqlite3.connect("file:"+sys.argv[1].replace(chr(92),"/")+"?mode=ro",uri=True);r=c.execute("SELECT value FROM kv WHERE key=''rs:MODELS_DIR''").fetchone();print(json.loads(r[0]) if r else "")'
            $v = & $py.Source -c $code $dbPath 2>$null
            if ($v) { $cachedModelsDir = [string]$v }
        }
    } catch {}
}

$listener = New-Object System.Net.Sockets.TcpListener([Net.IPAddress]::Loopback, $Port)
$listener.Start()
# 启动时写入初始心跳，避免页面尚未打开就被判超时
Touch-Alive
# 启动时清理上一次残留的目录选择请求，避免旧结果被误读
foreach ($old in @(Get-ChildItem -LiteralPath $boot -Filter 'pick-*.json' -File -ErrorAction SilentlyContinue)) {
    try { Remove-Item -Force -ErrorAction SilentlyContinue $old.FullName } catch {}
}
try {
    while ($true) {
        $client = $null
        try { $client = $listener.AcceptTcpClient() } catch { break }
        try {
            $req = Read-Request $client
            if (-not $req) { continue }
            $path = $req.path
            $q = Parse-Query $req.query
            if ($path -eq '/') {
                $lastHomeQuery = $q
                Touch-Alive
                $html = if (Test-Path $pageFile) { [IO.File]::ReadAllText($pageFile, [Text.Encoding]::UTF8) } else { '<html><body>安装页面缺失</body></html>' }
                $injected = '<script>window.RS_BOOT_QUERY=' + (([PSCustomObject]$q) | ConvertTo-Json -Compress -Depth 4).Replace('</', '<\/') + ';</script>'
                $html = $html.Replace('</head>', $injected + '</head>')
                Send-Response $client 200 $html 'text/html; charset=utf-8'
            } elseif ($path -eq '/api/status') {
                Touch-Alive
                $state = [ordered]@{
                    status = 'confirm'; percent = 0; step = '等待确认安装'
                    detail = '检查完成，点击「确定安装」后才会开始下载与安装'
                    mode = 'auto'; mirror = 'auto'; gpu = @{}; plan = @{}
                    runtime_python = ''; missing = @(); logs = @(); error = ''
                    confirmed = $false; can_cancel = $false; cancelled = $false; rehearse = $false
                    can_skip = $true; skipped = $false; skip_reason = ''
                    models_dir = $cachedModelsDir; done = $false; os = [Environment]::OSVersion.VersionString
                }
                if (Test-Path $statusFile) {
                    try {
                        $raw = Read-TextShared $statusFile
                        if ($raw) {
                            $saved = $raw | ConvertFrom-Json
                            foreach ($p in $saved.PSObject.Properties) { $state[$p.Name] = $p.Value }
                        }
                    } catch {}
                }
                $state['port'] = $Port
                $state['query'] = if ($q.Count) { $q } else { $lastHomeQuery }
                Send-Response $client 200 (([PSCustomObject]$state) | ConvertTo-Json -Depth 8 -Compress) 'application/json; charset=utf-8'
            } elseif ($path -eq '/api/cancel' -and $req.method -eq 'POST') {
                Write-TextNoBom $cancelFlag '1'
                Remove-Item -Force -ErrorAction SilentlyContinue $startFlag
                Send-Response $client 200 '{"ok":true,"status":"cancelled"}' 'application/json; charset=utf-8'
            } elseif ($path -eq '/api/cleanup' -and $req.method -eq 'POST') {
                Write-TextNoBom $cleanupFlag '1'
                Remove-Item -Force -ErrorAction SilentlyContinue $startFlag, $cancelFlag
                Send-Response $client 200 '{"ok":true}' 'application/json; charset=utf-8'
            } elseif ($path -eq '/api/skip' -and $req.method -eq 'POST') {
                # 「跳过完整安装」：标记 skip.flag 并触发 bootstrap.ps1 走跳过路径（仅下载便携 Python → 网关最小依赖）
                $mirror = 'auto'
                try {
                    $r = $req.body | ConvertFrom-Json
                    if ($r.mirror) { $mirror = [string]$r.mirror }
                } catch {}
                Write-TextNoBom $skipFlag (([PSCustomObject]@{ at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); reason = 'user_skip'; mirror = $mirror }) | ConvertTo-Json -Compress)
                Write-TextNoBom $confirmFile (([PSCustomObject]@{ at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); mode = 'gateway'; mirror = $mirror; models_dir = '' }) | ConvertTo-Json -Compress)
                Remove-Item -Force -ErrorAction SilentlyContinue $cancelFlag
                Write-TextNoBom $startFlag '1'
                Send-Response $client 200 '{"ok":true,"skipped":true}' 'application/json; charset=utf-8'
            } elseif ($path -eq '/api/start' -and $req.method -eq 'POST') {
                $mode = 'auto'; $mirror = 'auto'; $modelsDir = ''
                try {
                    $r = $req.body | ConvertFrom-Json
                    if ($r.mode) { $mode = [string]$r.mode }
                    if ($r.mirror) { $mirror = [string]$r.mirror }
                    if ($r.models_dir) { $modelsDir = [string]$r.models_dir }
                } catch {}
                Write-TextNoBom $confirmFile (([PSCustomObject]@{ at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds(); mode = $mode; mirror = $mirror; models_dir = $modelsDir }) | ConvertTo-Json -Compress)
                Remove-Item -Force -ErrorAction SilentlyContinue $skipFlag
                Write-TextNoBom $startFlag '1'
                Send-Response $client 200 '{"ok":true}' 'application/json; charset=utf-8'
            } elseif ($path -eq '/api/pick-folder' -and $req.method -eq 'POST') {
                $initial = ''; $title = '选择模型权重目录'
                try {
                    $r = $req.body | ConvertFrom-Json
                    if ($r.initial) { $initial = [string]$r.initial }
                    if ($r.title) { $title = [string]$r.title }
                } catch {}
                $token = [Guid]::NewGuid().ToString('N')
                $resultFile = Join-Path $boot ('pick-' + $token + '.json')
                $argFile = Join-Path $boot ('pick-arg-' + $token + '.json')
                $argObj = [PSCustomObject]@{ initial = $initial; title = $title; resultFile = $resultFile }
                Write-TextNoBom $argFile (($argObj | ConvertTo-Json -Compress -Depth 3))
                $pickScriptFile = Join-Path $boot 'pick-dialog.ps1'
                Write-TextBom $pickScriptFile $pickPs
                # 用 System.Diagnostics.Process 直接启动独立交互进程；Start-Process 在某些宿主会话里拉起的子进程会随会话退出
                try {
                    $psi = New-Object System.Diagnostics.ProcessStartInfo
                    $psi.FileName = (Get-Command powershell.exe -ErrorAction Stop).Source
                    $psi.Arguments = @('-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $pickScriptFile + '"'), ('"' + $argFile + '"')) -join ' '
                    $psi.UseShellExecute = $false
                    $psi.CreateNoWindow = $true
                    [System.Diagnostics.Process]::Start($psi) | Out-Null
                } catch {
                    $msg = $_.Exception.Message.Replace('"', '')
                    try { [IO.File]::WriteAllText($resultFile, ('{"ok":false,"reason":"' + $msg + '"}'), $utf8NoBom) } catch {}
                }
                Send-Response $client 200 ('{"ok":true,"pending":true,"token":"' + $token + '"}') 'application/json; charset=utf-8'
            } elseif ($path -eq '/api/pick-result' -and $req.method -eq 'GET') {
                # 文件驱动：不依赖内存 token 表，服务重启或页面刷新后仍可读取结果
                $token = [string]$q['token']
                if ($token -notmatch '^[0-9a-fA-F]{32}$') {
                    Send-Response $client 200 '{"ok":false,"reason":"bad_token"}' 'application/json; charset=utf-8'
                } else {
                    $resultFile = Join-Path $boot ('pick-' + $token + '.json')
                    $argFile = Join-Path $boot ('pick-arg-' + $token + '.json')
                    if (Test-Path $resultFile) {
                        $json = [IO.File]::ReadAllText($resultFile, [Text.Encoding]::UTF8)
                        Remove-Item -Force -ErrorAction SilentlyContinue $resultFile, $argFile
                        Send-Response $client 200 $json 'application/json; charset=utf-8'
                    } elseif ((Test-Path $argFile) -and ((Get-Date) - (Get-Item $argFile).LastWriteTime).TotalSeconds -gt 600) {
                        Remove-Item -Force -ErrorAction SilentlyContinue $argFile
                        Send-Response $client 200 '{"ok":false,"reason":"timeout"}' 'application/json; charset=utf-8'
                    } else {
                        Send-Response $client 200 '{"ok":true,"pending":true}' 'application/json; charset=utf-8'
                    }
                }
            } else {
                $msg = "<html><body style='font:15px/1.7 sans-serif;padding:40px'><h2>RetroSyn 环境尚未安装完成</h2><p>请先 <a href='/'>打开安装确认页</a> 点击「确定安装」。</p></body></html>"
                Send-Response $client 503 $msg 'text/html; charset=utf-8'
            }
        } catch {
            try { Send-Response $client 500 ('{"error":"' + $_.Exception.Message.Replace('"', '') + '"}') 'application/json' } catch {}
        } finally {
            try { $client.Close() } catch {}
        }
    }
} finally {
    try { $listener.Stop(); $listener.Close() } catch {}
}
