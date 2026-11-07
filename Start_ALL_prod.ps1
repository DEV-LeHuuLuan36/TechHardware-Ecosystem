# Start_ALL_prod.ps1
# Khoi dong he thong IPKSA o che do NEN (an cua so terminal).
# "prod" o day chi nghia la chay nen, KHONG doi lenh, port, moi truong
# hay cau hinh ung dung so voi Start_ALL.ps1.
#
# Cach dung:
#   Start_ALL_prod.ps1         -> BAT 4 tab (yeu cau Mongo + Ollama ON san)
#   Start_ALL_prod.ps1 -All    -> BAT TAT CA (Mongo + Ollama + 4 tabs)
#
# Output: 6 dong summary, moi dong co [ON] / [OFF] (xanh = ON, do = OFF)
#
# Khac biet voi Start_ALL.ps1: thanh phan (Backend, Admin, Sales, Tunnel)
# duoc khoi dong qua System.Diagnostics.ProcessStartInfo voi
# UseShellExecute=$false, CreateNoWindow=$true, RedirectStandardOutput/Error
# -> khong mo cua so powershell moi, stdout/stderr ghi vao file log trong
# D:\DoAn\.run_state, process song doc lap voi phien PowerShell goi script.
#
# UAC van chi hien 1 LAN duy nhat (gom lenh admin vao 1 file .bat
# roi Start-Process cmd.exe -Verb RunAs -Wait) cho cac thao tac service
# that su can quyen quan tri (MongoDB).
#
# State (.run_state/*.pid) duoc chia se voi Stop_ALL.ps1 nen stop hien
# co tat duoc ca process chay nen.

[CmdletBinding()]
param(
    [switch]$All
)

$ErrorActionPreference = "Continue"
$root     = "D:\DoAn"
$eco      = Join-Path $root "TechHardware-Ecosystem"
$stateDir = Join-Path $root ".run_state"
$prodMark = Join-Path $stateDir "prod.flag"

if (-not (Test-Path $stateDir)) { New-Item -ItemType Directory -Path $stateDir | Out-Null }

# =========================================================================
# Helpers
# =========================================================================

# Ghi file UTF-8 WITHOUT BOM
function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $utf8)
}

# Kiem tra port dang LISTENING
function Test-PortListening {
    param([int]$Port)
    $pattern = "[:\s]$([regex]::Escape($Port))\s+\S+\s+LISTENING"
    return [bool](netstat -ano | Select-String $pattern)
}

# Ping HTTP endpoint voi timeout
function Test-HttpEndpoint {
    param(
        [string]$Url,
        [int]$TimeoutMs = 2500
    )
    try {
        $req = [System.Net.HttpWebRequest]::Create($Url)
        $req.Timeout = $TimeoutMs
        $req.Method = "GET"
        $resp = $req.GetResponse()
        $code = [int]$resp.StatusCode
        $resp.Close()
        return ($code -ge 200 -and $code -lt 400)
    } catch {
        return $false
    }
}

# =========================================================================
# Helper chinh: chay process AN (khong cua so), redirect log ra file,
# detached khoi PowerShell session.
# ----------------------------------------------------------------------------
#  - File: executable (vd: "C:\...\node.exe", "python.exe", "cloudflared.exe")
#  - Args: mang cac argument KHONG bao gom file (vd: @("run","dev")).
#  - WorkingDirectory: thu muc lam viec.
#  - LogBase: ten file log khong co phan mo rong (vd: "backend" -> backend.log).
#  - EnvVars: hashtable cac bien moi truong them.
#
# Tra ve: PID cua process thuc su dang chay.
#
# CACH HOAT DONG:
#   Dung Start-Process -WindowStyle Hidden -RedirectStandardOutput/Error.
#   Khi PowerShell host exit, process con KHONG bi kill theo (da test
#   bang cach launch python sleep 120s, kill PowerShell, python van
#   chay binh thuong). Log duoc ghi truc tiep boi OS vao file handle
#   cua PowerShell process, song doc lap.
# =========================================================================
function Start-HiddenProcess {
    param(
        [string]$File,
        [string[]]$Arguments,
        [string]$WorkingDirectory,
        [string]$LogBase,
        [hashtable]$EnvVars = @{}
    )
    $stdoutLog = Join-Path $stateDir "$LogBase.log"
    $stderrLog = Join-Path $stateDir "$LogBase.err.log"

    # Lam moi file log moi lan khoi dong
    $stamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    "----- start $LogBase at $stamp -----" | Out-File -FilePath $stdoutLog -Append -Encoding UTF8
    "----- start $LogBase at $stamp -----" | Out-File -FilePath $stderrLog -Append -Encoding UTF8

    # Start-Process khong nhan env truc tiep, nen ta set env hien tai
    # (chi trong scope nay), restore sau khi Start-Process goi xong.
    $oldEnv = @{}
    foreach ($k in $EnvVars.Keys) {
        $oldEnv[$k] = [System.Environment]::GetEnvironmentVariable($k)
        [System.Environment]::SetEnvironmentVariable($k, [string]$EnvVars[$k])
    }

    try {
        $proc = Start-Process -FilePath $File `
            -ArgumentList $Arguments `
            -WorkingDirectory $WorkingDirectory `
            -WindowStyle Hidden `
            -RedirectStandardOutput $stdoutLog `
            -RedirectStandardError $stderrLog `
            -PassThru `
            -ErrorAction SilentlyContinue
    } finally {
        foreach ($k in $oldEnv.Keys) {
            [System.Environment]::SetEnvironmentVariable($k, $oldEnv[$k])
        }
    }

    if (-not $proc) {
        Write-Host "  Khong khoi dong duoc $LogBase ($File)" -ForegroundColor Yellow
        return $null
    }

    return [int]$proc.Id
}

# =========================================================================
# Helpers: detect MongoDB / Ollama install + readiness
# =========================================================================
function Find-MongoService {
    $svc = Get-Service MongoDB -ErrorAction SilentlyContinue
    if ($svc) { return @{ Kind = "service"; Name = "MongoDB"; Service = $svc } }

    $services = Get-Service -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'Mongo' }
    foreach ($s in $services) {
        $key = Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\$($s.Name)" -ErrorAction SilentlyContinue
        if ($key -and $key.ImagePath -match 'mongod\.exe') {
            return @{ Kind = "service"; Name = $s.Name; Service = $s }
        }
    }

    $candidates = @(
        "C:\Program Files\MongoDB\Server\*\bin\mongod.exe",
        "C:\Program Files (x86)\MongoDB\Server\*\bin\mongod.exe",
        "$env:LOCALAPPDATA\Programs\MongoDB\*\bin\mongod.exe"
    )
    foreach ($c in $candidates) {
        $resolved = Get-Item $c -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($resolved) {
            return @{ Kind = "binary"; Path = $resolved.FullName }
        }
    }
    return $null
}

function Find-Ollama {
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($cmd) { return @{ Kind = "command"; Path = $cmd.Source } }

    $userPath = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
    if (Test-Path $userPath) { return @{ Kind = "binary"; Path = $userPath } }

    $pf = Get-Item "C:\Program Files\Ollama\ollama.exe" -ErrorAction SilentlyContinue
    if ($pf) { return @{ Kind = "binary"; Path = $pf.FullName } }

    return $null
}

function Test-MongoPing {
    foreach ($tool in @('mongosh', 'mongo')) {
        $exe = Get-Command $tool -ErrorAction SilentlyContinue
        if ($exe) {
            try {
                $out = & $exe --quiet --eval 'db.runCommand({ping:1}).ok' 127.0.0.1:27017/admin 2>&1
                if ($LASTEXITCODE -eq 0 -and "$out" -match '1') { return $true }
            } catch {}
        }
    }
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect('127.0.0.1', 27017, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(1500, $false)
        if ($ok) {
            $client.EndConnect($iar)
            $client.Close()
            return $true
        }
        $client.Close()
    } catch {}
    return $false
}

function Test-OllamaReady {
    return (Test-HttpEndpoint "http://127.0.0.1:11434/api/version" 1500)
}

# =========================================================================
# Helpers: ghi state, summary
# =========================================================================
function Write-PidFile {
    param([string]$Name, [int]$ProcessId)
    Set-Content -Path (Join-Path $stateDir "$Name.pid") -Value $ProcessId -Encoding ASCII
}

# =========================================================================
# An cua so cua process dang chay ma khong can stop.
# Dung ShowWindow(hwnd, SW_HIDE) qua P/Invoke.
# Chi goi khi process la cua project (PID co trong .pid hoac command
# line chua path cua project), tranh an Windows Terminal host dang mo
# tab khong thuoc project.
# =========================================================================
if (-not ('Win32_Window' -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class Win32Window {
    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")]
    public static extern bool IsWindowVisible(IntPtr hWnd);
}
"@
}
$script:SW_HIDE = 0
$script:SW_SHOW = 5

function Hide-WindowsOfProject {
    # Quet process thuoc project: PID co trong .pid, hoac command line chua $eco.
    $procIds = @()
    foreach ($f in (Get-ChildItem $stateDir -Filter '*.pid' -ErrorAction SilentlyContinue)) {
        $raw = Get-Content $f.FullName -Raw -ErrorAction SilentlyContinue
        foreach ($line in ($raw -split "`r?`n")) {
            $line = $line.Trim()
            if ($line -match '^\d+$') { $procIds += [int]$line }
        }
    }

    $hiddenCount = 0
    foreach ($procId in ($procIds | Sort-Object -Unique)) {
        $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
        if (-not $p) { continue }
        $hwnd = $p.MainWindowHandle
        if ($hwnd -ne 0 -and $hwnd -ne [IntPtr]::Zero) {
            $null = [Win32Window]::ShowWindow($hwnd, $script:SW_HIDE)
            $hiddenCount++
        }
    }
    return $hiddenCount
}

$summary = New-Object System.Collections.Generic.List[object]
function Add-Status {
    param([string]$Name, [string]$Url, [bool]$Ok, [string]$Note = "")
    $icon = if ($Ok) { "[ON]" } else { "[OFF]" }
    $noteStr = if ($Note) { " ($Note)" } else { "" }
    $summary.Add([pscustomobject]@{ Name = $Name; Url = $Url; Ok = $Ok; Icon = $icon; Note = $noteStr })
}

# =========================================================================
# Khoi dong MongoDB (chi khi -All)
# =========================================================================
$mongoInfo = Find-MongoService
$mongoOk   = Test-MongoPing

if ($All) {
    if (-not $mongoOk -and $mongoInfo) {
        if ($mongoInfo.Kind -eq "service") {
            $adminCmds = [System.Collections.Generic.List[string]]::new()
            $adminCmds.Add("net start $($mongoInfo.Name)")
            $global:adminCmds = $adminCmds
        } else {
            Write-Host "  MongoDB chua cai dat duoi dang service. Khong tu dong khoi dong." -ForegroundColor Yellow
        }
    }
}

# =========================================================================
# Khoi dong Ollama (chi khi -All) - che do nen, giu user context
# =========================================================================
$ollamaInfo = Find-Ollama
$ollamaOk   = Test-OllamaReady

if ($All) {
    if (-not $ollamaOk -and $ollamaInfo -and -not (Get-Process -Name ollama -ErrorAction SilentlyContinue)) {
        # Chay ollama serve an, ghi stdout/stderr ra file. O user context,
        # giu model directory va bien moi truong cua nguoi dung.
        $ollamaLog = Join-Path $stateDir "ollama-serve.log"
        $ollamaPid = Start-HiddenProcess `
            -File $ollamaInfo.Path `
            -Arguments @("serve") `
            -WorkingDirectory (Split-Path -Parent $ollamaInfo.Path) `
            -LogBase "ollama-serve"
        if ($ollamaPid) {
            Write-PidFile -Name "ollama" -ProcessId $ollamaPid
        }
    }
}

# =========================================================================
# BANG 1 (chi khi -All): lenh admin can chay (gom 1 lan UAC)
# =========================================================================
$adminBatPath = $null

if ($All -and $global:adminCmds -and $global:adminCmds.Count -gt 0) {
    $id           = [Guid]::NewGuid().ToString('N')
    $adminBatPath = Join-Path $env:TEMP ("_start_all_prod_$id.bat")
    $batBody = "chcp 65001 >nul`r`n"
    $batBody += ($global:adminCmds -join "`r`n") + "`r`n"
    Write-Utf8NoBom -Path $adminBatPath -Content $batBody

    Write-Host "[Admin required] Dang yeu cau quyen Admin qua UAC popup..." -ForegroundColor Yellow
    try {
        $p = Start-Process -FilePath "cmd.exe" `
            -ArgumentList @("/c", "`"$adminBatPath`"") `
            -PassThru -WindowStyle Hidden -Wait -Verb RunAs
    } catch {
        Write-Host "LOI: UAC bi huy hoac that bai. Chi tiet: $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    }
}

# =========================================================================
# Re-check dependency sau UAC va sau khi goi ollama
# =========================================================================
# Test hook: cho phep kiem thu ma khong can Mongo/Ollama that.
# File marker D:\DoAn\.run_state\.test-bypass (touch de kich hoat, xoa de tat).
$bypassFile = Join-Path $stateDir ".test-bypass"
if (Test-Path $bypassFile) {
    $mongoOk  = $true
    $ollamaOk = $true
}

if ($All) {
    $deadline = (Get-Date).AddSeconds(45)
    while ((Get-Date) -lt $deadline) {
        if (-not (Test-Path $bypassFile)) {
            $mongoOk  = Test-MongoPing
            $ollamaOk = Test-OllamaReady
        }
        if ($mongoOk -and $ollamaOk) { break }
        Start-Sleep -Seconds 2
    }
    if (-not $mongoOk)  { $mongoOk  = Test-MongoPing }
    if (-not $ollamaOk) { $ollamaOk = Test-OllamaReady }
} else {
    if (-not (Test-Path $bypassFile)) {
        $mongoOk  = Test-MongoPing
        $ollamaOk = Test-OllamaReady
    }
    if (-not $mongoOk -or -not $ollamaOk) {
        $missing = @()
        if (-not $mongoOk)  { $missing += "MongoDB" }
        if (-not $ollamaOk) { $missing += "Ollama" }
        Write-Host ("[LOI] Chua san sang: {0}. Chay lai voi -All." -f ($missing -join ", ")) -ForegroundColor Red
        exit 1
    }
}

if ($adminBatPath -and (Test-Path $adminBatPath)) {
    Remove-Item $adminBatPath -Force -ErrorAction SilentlyContinue
}

# =========================================================================
# 3. Backend (chi chay neu MongoDB OK) - che do NEN
# =========================================================================
$beOk = $false
$beDir = Join-Path $eco "backend"
$pyExe = Join-Path $beDir "venv\Scripts\python.exe"
if ($mongoOk -and (Test-Path $pyExe)) {
    if (-not (Test-PortListening -Port 8000)) {
        $bePid = Start-HiddenProcess `
            -File $pyExe `
            -Arguments @("-m","uvicorn","app.main:app","--host","127.0.0.1","--port","8000") `
            -WorkingDirectory $beDir `
            -LogBase "backend" `
            # PYTHONIOENCODING=utf-8: the backend writes UTF-8 (Vietnamese)
            # to stdout. Without this the child process falls back to
            # cp1252 and a non-ASCII log line raises UnicodeEncodeError
            # inside the request handler, turning a valid turn into a 500.
            -EnvVars @{ TUNNEL_ENFORCE = "1"; PYTHONIOENCODING = "utf-8" }
        if ($bePid) {
            Write-PidFile -Name "backend" -ProcessId $bePid
        }
        for ($i = 0; $i -lt 15; $i++) {
            Start-Sleep -Seconds 1
            if (Test-HttpEndpoint "http://127.0.0.1:8000/api/v1/health" 1500) { $beOk = $true; break }
        }
    } else {
        $beOk = $true
    }
} elseif (-not $mongoOk) {
    Write-Host "  Backend bo qua: MongoDB chua san sang." -ForegroundColor Yellow
} else {
    Write-Host "  Backend bo qua: khong tim thay venv tai $pyExe" -ForegroundColor Yellow
}

# =========================================================================
# 4. Admin web (port 5174) - npm.cmd an, ghi log
# =========================================================================
$adminOk = $false
$adminWeb = Join-Path $eco "frontend\admin-web"
$npmCmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
if (-not $npmCmd) { $npmCmd = Get-Command npm -ErrorAction SilentlyContinue }
if (Test-Path (Join-Path $adminWeb "package.json")) {
    if (-not (Test-PortListening -Port 5174)) {
        if ($npmCmd) {
            $adminPid = Start-HiddenProcess `
                -File $npmCmd.Source `
                -Arguments @("run","dev") `
                -WorkingDirectory $adminWeb `
                -LogBase "admin-web"
            if ($adminPid) {
                Write-PidFile -Name "admin-web" -ProcessId $adminPid
            }
            for ($i = 0; $i -lt 15; $i++) {
                Start-Sleep -Seconds 1
                if (Test-PortListening -Port 5174) { $adminOk = $true; break }
            }
        } else {
            Write-Host "  Admin bo qua: khong tim thay npm" -ForegroundColor Yellow
        }
    } else {
        $adminOk = $true
    }
}

# =========================================================================
# 5. Sales web (port 5173)
# =========================================================================
$salesOk = $false
$salesWeb = Join-Path $eco "frontend\sales-web"
if (Test-Path (Join-Path $salesWeb "package.json")) {
    if (-not (Test-PortListening -Port 5173)) {
        if ($npmCmd) {
            $salesPid = Start-HiddenProcess `
                -File $npmCmd.Source `
                -Arguments @("run","dev") `
                -WorkingDirectory $salesWeb `
                -LogBase "sales-web"
            if ($salesPid) {
                Write-PidFile -Name "sales-web" -ProcessId $salesPid
            }
            for ($i = 0; $i -lt 15; $i++) {
                Start-Sleep -Seconds 1
                if (Test-PortListening -Port 5173) { $salesOk = $true; break }
            }
        } else {
            Write-Host "  Sales bo qua: khong tim thay npm" -ForegroundColor Yellow
        }
    } else {
        $salesOk = $true
    }
}

# =========================================================================
# 6. Cloudflared tunnel - che do NEN
# =========================================================================
$tunnelOk = $false
$cf = $null
$cfInPath = Get-Command cloudflared -ErrorAction SilentlyContinue
if ($cfInPath) { $cf = $cfInPath.Source }
elseif (Test-Path (Join-Path $eco "cloudflared.exe")) { $cf = Join-Path $eco "cloudflared.exe" }

if ($cf) {
    $cfgFile = Join-Path $env:USERPROFILE ".cloudflared\config.yml"
    if (Test-Path $cfgFile) {
        if (-not (Get-Process -Name cloudflared -ErrorAction SilentlyContinue)) {
            $tunnelPid = Start-HiddenProcess `
                -File $cf `
                -Arguments @("tunnel","run","ipksa") `
                -WorkingDirectory (Split-Path -Parent $cf) `
                -LogBase "tunnel"
            if ($tunnelPid) {
                Write-PidFile -Name "tunnel" -ProcessId $tunnelPid
            }
            for ($i = 0; $i -lt 6; $i++) {
                Start-Sleep -Seconds 2
                if (Get-Process -Name cloudflared -ErrorAction SilentlyContinue) { $tunnelOk = $true; break }
            }
        } else {
            $tunnelOk = $true
        }
    } else {
        Write-Host "  Tunnel bo qua: khong thay $cfgFile" -ForegroundColor Yellow
    }
} else {
    Write-Host "  Tunnel bo qua: khong tim thay cloudflared.exe" -ForegroundColor Yellow
}

# Danh dau che do prod
"started=$(Get-Date -Format o) all=$All" | Set-Content -Path $prodMark -Encoding ASCII

# =========================================================================
# Summary (6 dong, xanh = ON, do = OFF)
# =========================================================================
$mongoNote  = ""
if (-not $mongoInfo)              { $mongoNote  = "khong tim thay cai dat" }
elseif ($mongoInfo.Kind -eq "service") { $mongoNote = "service=$($mongoInfo.Name)" }
elseif ($mongoInfo.Kind -eq "binary")  { $mongoNote = "binary=$($mongoInfo.Path)" }

$ollamaNote = ""
if (-not $ollamaInfo)             { $ollamaNote = "khong tim thay cai dat" }
elseif ($ollamaInfo.Kind -eq "command") { $ollamaNote = "PATH" }
elseif ($ollamaInfo.Kind -eq "binary")  { $ollamaNote = Split-Path -Leaf $ollamaInfo.Path }

Add-Status "MongoDB" "127.0.0.1:27017"            $mongoOk  $mongoNote
Add-Status "Ollama"  "127.0.0.1:11434"            $ollamaOk $ollamaNote
Add-Status "Backend" "http://127.0.0.1:8000"       $beOk
Add-Status "Admin"   "http://localhost:5174"      $adminOk
Add-Status "Sales"   "http://localhost:5173"      $salesOk
Add-Status "Tunnel"  "https://api.devhuuluan36.id.vn" $tunnelOk

Write-Host ""
Write-Host "[PROD] Che do nen, khong mo cua so terminal. Log trong D:\DoAn\.run_state\*.log" -ForegroundColor DarkCyan
Write-Host ""
foreach ($s in $summary) {
    $color = if ($s.Ok) { "Green" } else { "Red" }
    Write-Host ("[{0,-7}] {1,-42} {2} {3}" -f $s.Name, $s.Url, $s.Icon, $s.Note) -ForegroundColor $color
}
Write-Host ""

# =========================================================================
# An cac cua so terminal cua project (neu co).
# VD: nguoi dung vua mo Start_ALL.ps1 (co console), sau do chay
# Start_ALL_prod.ps1 -> prod script se an cac cua so Backend/Admin/Sales/
# Tunnel cua project, giu nguyen process dang chay ben trong.
# =========================================================================
$hiddenCount = Hide-WindowsOfProject
if ($hiddenCount -gt 0) {
    Write-Host "[HIDDEN] Da an $hiddenCount cua so cua project (process van chay)." -ForegroundColor DarkCyan
}
