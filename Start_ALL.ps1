[CmdletBinding()]
param(
    [switch]$All,
    [switch]$RestartBackend,
    [ValidateRange(10, 180)][int]$BackendWaitSeconds = 60
)

$ErrorActionPreference = "Continue"
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot "backend") -PathType Container) {
    $root     = $PSScriptRoot
    $eco      = $PSScriptRoot
} else {
    $root     = $PSScriptRoot
    $eco      = Join-Path $root "TechHardware-Ecosystem"
}
$stateDir = Join-Path $root ".run_state"

if (-not (Test-Path -LiteralPath (Join-Path $eco "backend") -PathType Container)) {
    Write-Host "[STOP] TechHardware-Ecosystem backend directory not found near Start_ALL.ps1." -ForegroundColor Red
    exit 1
}
if (-not (Test-Path $stateDir)) { New-Item -ItemType Directory -Path $stateDir -ErrorAction Stop | Out-Null }

function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $utf8)
}

function Test-PortListening {
    param([int]$Port)
    $pattern = "[:\s]$([regex]::Escape($Port))\s+\S+\s+LISTENING"
    return [bool](netstat -ano | Select-String $pattern)
}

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
        return ($code -ge 200 -and $code -lt 300)
    } catch {
        return $false
    }
}

function Write-PidFile {
    param([string]$Name, [int]$ProcessId)
    Set-Content -Path (Join-Path $stateDir "$Name.pid") -Value $ProcessId -Encoding ASCII
}

function ConvertTo-PsLiteral {
    param([string]$Value)
    return ("'" + $Value.Replace("'", "''") + "'")
}

function Start-WindowConsole {
    param(
        [string]$Title,
        [string]$WorkingDirectory,
        [string]$CommandLine
    )
    $body = @'
$ErrorActionPreference = 'Continue'
try { $host.UI.RawUI.WindowTitle = __TITLE__ } catch {}
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $OutputEncoding
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'
try {
    Set-Location -LiteralPath __DIRECTORY__ -ErrorAction Stop
    Write-Host ('Starting: ' + __TITLE__) -ForegroundColor Cyan
    __COMMAND__
    Write-Host 'Process ended. Review the output above; this console stays open.' -ForegroundColor Yellow
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
}
'@
    $body = $body.Replace('__TITLE__', (ConvertTo-PsLiteral $Title))
    $body = $body.Replace('__DIRECTORY__', (ConvertTo-PsLiteral $WorkingDirectory))
    $body = $body.Replace('__COMMAND__', $CommandLine)
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($body))
    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $consoleHost = Join-Path $env:SystemRoot 'System32\conhost.exe'
    $shellArguments = "-NoLogo -NoProfile -ExecutionPolicy Bypass -NoExit -EncodedCommand $encoded"
    if (Test-Path -LiteralPath $consoleHost) {
        $process = Start-Process -FilePath $consoleHost -ArgumentList ('"' + $shell + '" ' + $shellArguments) `
            -WorkingDirectory $WorkingDirectory -WindowStyle Normal -PassThru -ErrorAction Stop
    } else {
        $process = Start-Process -FilePath $shell -ArgumentList $shellArguments `
            -WorkingDirectory $WorkingDirectory -WindowStyle Normal -PassThru -ErrorAction Stop
    }
    return [int]$process.Id
}

function Get-ListenerIds {
    param([int]$Port)
    $rows = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
    if ($rows.Count -gt 0) {
        return @($rows | Select-Object -ExpandProperty OwningProcess -Unique)
    }
    $ids = @()
    foreach ($line in (netstat -ano -p tcp)) {
        if ($line -match (':{0}\s+\S+\s+LISTENING\s+(\d+)\s*$' -f $Port)) {
            $ids += [int]$Matches[1]
        }
    }
    return @($ids | Select-Object -Unique)
}

function Get-OwnedBackend {
    param([int]$ProcessId, [string]$PythonPath)
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction SilentlyContinue
    if (-not $process -or -not $process.CommandLine) { return $null }
    $line = $process.CommandLine
    $pathMatches = ($process.ExecutablePath -ieq $PythonPath) -or
        ($line.IndexOf($PythonPath, [StringComparison]::OrdinalIgnoreCase) -ge 0)
    if (-not $pathMatches -and $process.ParentProcessId) {
        $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($process.ParentProcessId)" -ErrorAction SilentlyContinue
        if ($parent -and $parent.CommandLine) {
            $parentUsesVenv = ($parent.ExecutablePath -ieq $PythonPath) -or
                ($parent.CommandLine.IndexOf($PythonPath, [StringComparison]::OrdinalIgnoreCase) -ge 0)
            $pathMatches = $parentUsesVenv -and $parent.CommandLine -match '(?i)\buvicorn\b.*app\.main:app'
        }
    }
    if ($pathMatches -and $line -match '(?i)\buvicorn\b' -and
        $line -match '(?i)app\.main:app' -and $line -match '--port(?:\s+|=)8000(?:\s|$)') {
        return $process
    }
    return $null
}

function Stop-OwnedBackend {
    param([string]$PythonPath)
    $listenerIds = @(Get-ListenerIds 8000)
    $targets = @()
    foreach ($listenerId in $listenerIds) {
        $owned = Get-OwnedBackend -ProcessId $listenerId -PythonPath $PythonPath
        if (-not $owned) {
            throw "Cannot verify PID $listenerId as this repo's backend. Close its console manually; no process was stopped."
        }
        $targets += $owned
    }
    foreach ($owned in $targets) {
        $targetId = [int]$owned.ProcessId
        Write-Host "Restarting verified backend PID $targetId..." -ForegroundColor Yellow
        try {
            Stop-Process -Id $targetId -Force -ErrorAction Stop
        } catch {
            if (Get-Process -Id $targetId -ErrorAction SilentlyContinue) {
                if (-not (Get-OwnedBackend -ProcessId $targetId -PythonPath $PythonPath)) {
                    throw 'Backend ownership changed; refusing to stop another process.'
                }
                Write-Host 'Windows needs permission to stop the old elevated backend. Accept the UAC prompt.' -ForegroundColor Yellow
                $stopper = Start-Process -FilePath "$env:SystemRoot\System32\taskkill.exe" `
                    -ArgumentList "/PID $targetId /F" -Verb RunAs -Wait -PassThru -ErrorAction Stop
                if ($stopper.ExitCode -ne 0 -and (Get-Process -Id $targetId -ErrorAction SilentlyContinue)) {
                    throw "Could not stop backend PID $targetId. Close its console manually."
                }
            }
        }
    }
    $deadline = (Get-Date).AddSeconds(10)
    while ((Get-Date) -lt $deadline -and (Test-PortListening 8000)) { Start-Sleep -Milliseconds 300 }
    if (Test-PortListening 8000) { throw 'Port 8000 is still occupied. No duplicate backend will be started.' }
}

$adminCmds = New-Object System.Collections.Generic.List[string]
$summary = New-Object System.Collections.Generic.List[object]
function Add-Status {
    param([string]$Name, [string]$Url, [bool]$Ok, [string]$Note = "")
    $icon = if ($Ok) { "[ON]" } else { "[OFF]" }
    $noteStr = if ($Note) { " ($Note)" } else { "" }
    $summary.Add([pscustomobject]@{ Name = $Name; Url = $Url; Ok = $Ok; Icon = $icon; Note = $noteStr })
}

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

function Wait-MongoReady {
    param([int]$TimeoutSec = 30)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-MongoPing) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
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

$mongoInfo = Find-MongoService
$mongoOk   = Test-MongoPing

if ($All) {
    if (-not $mongoOk -and $mongoInfo) {
        if ($mongoInfo.Kind -eq "service") {
            $adminCmds = [System.Collections.Generic.List[string]]::new()
            $adminCmds.Add("net start $($mongoInfo.Name)")
        } else {
            Write-Host "  MongoDB chua cai dat duoi dang service. Khong tu dong khoi dong." -ForegroundColor Yellow
        }
    }
}

$ollamaInfo = Find-Ollama
$ollamaOk   = Test-OllamaReady

if ($All) {
    if (-not $ollamaOk -and $ollamaInfo -and -not (Get-Process -Name ollama -ErrorAction SilentlyContinue)) {
        if (-not $adminCmds) {
            $adminCmds = [System.Collections.Generic.List[string]]::new()
        }
        try {
            $ollamaCommand = '& ' + (ConvertTo-PsLiteral $ollamaInfo.Path) + ' serve'
            $ollamaConsoleId = Start-WindowConsole -Title 'Ollama' -WorkingDirectory $root -CommandLine $ollamaCommand
            Write-PidFile -Name 'ollama-console' -ProcessId $ollamaConsoleId
        } catch {
            Write-Host "Cannot start Ollama: $($_.Exception.Message)" -ForegroundColor Red
        }
    }
}

$adminBatPath = $null

if ($All -and $adminCmds -and $adminCmds.Count -gt 0) {
    $id           = [Guid]::NewGuid().ToString('N')
    $adminBatPath = Join-Path $env:TEMP ("_start_all_$id.bat")
    $batBody = "chcp 65001 >nul`r`n"
    $batBody += ($adminCmds -join "`r`n") + "`r`n"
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

if ($All) {
    $deadline = (Get-Date).AddSeconds(45)
    while ((Get-Date) -lt $deadline) {
        $mongoOk  = Test-MongoPing
        $ollamaOk = Test-OllamaReady
        if ($mongoOk -and $ollamaOk) { break }
        Start-Sleep -Seconds 2
    }
    if (-not $mongoOk)  { $mongoOk  = Test-MongoPing }
    if (-not $ollamaOk) { $ollamaOk = Test-OllamaReady }
} else {
    $mongoOk  = Test-MongoPing
    $ollamaOk = Test-OllamaReady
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

if (-not $mongoOk -or -not $ollamaOk) {
    Write-Host '[STOP] MongoDB/Ollama are not ready. Backend and Web were not started.' -ForegroundColor Red
    exit 1
}

$beOk = $false
$beDir = Join-Path $eco 'backend'
$pyExe = Join-Path $beDir 'venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pyExe)) {
    $pyExe = Join-Path $beDir '.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $pyExe)) {
    Write-Host "[STOP] Backend Python not found in venv or .venv: $beDir" -ForegroundColor Red
    exit 1
}

$beLog = Join-Path $stateDir 'backend.log'
$healthUrl = 'http://127.0.0.1:8000/api/v1/health'
try {
    if ($RestartBackend -and (Test-PortListening 8000)) { Stop-OwnedBackend -PythonPath $pyExe }
    if (Test-PortListening 8000) {
        $listenerIds = @(Get-ListenerIds 8000)
        if ($listenerIds.Count -eq 0) { throw 'Port 8000 is occupied but its owner cannot be read.' }
        foreach ($listenerId in $listenerIds) {
            $owned = Get-OwnedBackend -ProcessId $listenerId -PythonPath $pyExe
            if (-not $owned) { throw "Port 8000 belongs to an unverified process (PID $listenerId)." }
            Write-Host "[REUSE] Backend PID $listenerId, started $($owned.CreationDate). Code was NOT reloaded." -ForegroundColor Yellow
        }
        $beOk = Test-HttpEndpoint $healthUrl 2500
        if (-not $beOk) { throw 'Existing backend is not healthy. Run again with -RestartBackend.' }
        Write-Host 'Use -RestartBackend to reload code and open a new visible backend console.' -ForegroundColor Yellow
    } else {
        $logLiteral = ConvertTo-PsLiteral $beLog
        $pythonLiteral = ConvertTo-PsLiteral $pyExe
        $beCommand = @'
$env:TUNNEL_ENFORCE = '1'
$env:PYTHONUTF8 = '1'
$logPath = __LOG__
$utf8 = New-Object System.Text.UTF8Encoding($false)
[IO.File]::AppendAllText($logPath, ("`r`n=== Backend start {0} ===`r`n" -f (Get-Date -Format o)), $utf8)
& __PYTHON__ -u -m uvicorn app.main:app --host 127.0.0.1 --port 8000 2>&1 | ForEach-Object {
    $line = $_.ToString()
    Write-Host $line
    try { [IO.File]::AppendAllText($logPath, ($line + [Environment]::NewLine), $utf8) } catch {}
}
Write-Host ("Backend exited with code {0}. Log: {1}" -f $LASTEXITCODE, $logPath) -ForegroundColor Yellow
'@
        $beCommand = $beCommand.Replace('__LOG__', $logLiteral).Replace('__PYTHON__', $pythonLiteral)
        Write-Host '[START] Opening Backend console first...' -ForegroundColor Cyan
        $consoleId = Start-WindowConsole -Title 'TechStore - Backend :8000' -WorkingDirectory $beDir -CommandLine $beCommand
        Write-PidFile -Name 'backend' -ProcessId $consoleId
        $deadline = (Get-Date).AddSeconds($BackendWaitSeconds)
        while ((Get-Date) -lt $deadline) {
            if (Test-HttpEndpoint $healthUrl 1500) { $beOk = $true; break }
            if (-not (Get-Process -Id $consoleId -ErrorAction SilentlyContinue)) { break }
            Start-Sleep -Seconds 1
        }
        if (-not $beOk) { throw "Backend did not become healthy. Read its open console or $beLog. Web/Tunnel will not be started." }
    }
    $listenerIds = @(Get-ListenerIds 8000)
    if ($listenerIds.Count -eq 0) { throw 'Backend health responded, but no local listener could be verified.' }
    foreach ($listenerId in $listenerIds) {
        if (-not (Get-OwnedBackend -ProcessId $listenerId -PythonPath $pyExe)) {
            throw 'The health response is from an unverified process. Web startup stopped.'
        }
    }
    Write-PidFile -Name 'backend-listener' -ProcessId $listenerIds[0]
    Write-Host "[READY] Backend PID $($listenerIds -join ', '): $healthUrl" -ForegroundColor Green
} catch {
    Write-Host "[STOP] $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

$adminOk = $false
$adminWeb = Join-Path $eco "frontend\admin-web"
if (Test-Path (Join-Path $adminWeb "package.json")) {
    if (-not (Test-PortListening -Port 5174)) {
        $procId = Start-WindowConsole -Title "Admin Web" -WorkingDirectory $adminWeb -CommandLine "npm.cmd run dev -- --port 5174 --strictPort"
        Write-PidFile -Name "admin-web" -ProcessId $procId
        for ($i = 0; $i -lt 15; $i++) {
            Start-Sleep -Seconds 1
            if (Test-PortListening -Port 5174) { $adminOk = $true; break }
        }
    } else {
        $adminOk = $true
    }
}

$salesOk = $false
$salesWeb = Join-Path $eco "frontend\sales-web"
if (Test-Path (Join-Path $salesWeb "package.json")) {
    if (-not (Test-PortListening -Port 5173)) {
        $procId = Start-WindowConsole -Title "Sales Web" -WorkingDirectory $salesWeb -CommandLine "npm.cmd run dev -- --port 5173 --strictPort"
        Write-PidFile -Name "sales-web" -ProcessId $procId
        for ($i = 0; $i -lt 15; $i++) {
            Start-Sleep -Seconds 1
            if (Test-PortListening -Port 5173) { $salesOk = $true; break }
        }
    } else {
        $salesOk = $true
    }
}

$tunnelName   = if ($env:CLOUDFLARE_TUNNEL_NAME) { $env:CLOUDFLARE_TUNNEL_NAME } else { "my-tunnel" }
$publicApiUrl = if ($env:PUBLIC_API_URL) { $env:PUBLIC_API_URL } else { "https://api.example.com" }

$tunnelOk = $false
$cf = $null
if ($env:CLOUDFLARED_PATH -and (Test-Path -LiteralPath $env:CLOUDFLARED_PATH)) { $cf = $env:CLOUDFLARED_PATH }
else {
    $cfInPath = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cfInPath) { $cf = $cfInPath.Source }
    elseif (Test-Path (Join-Path $eco "cloudflared.exe")) { $cf = Join-Path $eco "cloudflared.exe" }
    elseif (Test-Path (Join-Path $root "cloudflared.exe")) { $cf = Join-Path $root "cloudflared.exe" }
}

if ($cf) {
    $cfgFile = Join-Path $env:USERPROFILE ".cloudflared\config.yml"
    if (Test-Path $cfgFile) {
        if (-not (Get-Process -Name cloudflared -ErrorAction SilentlyContinue)) {
            $tunnelLog = Join-Path $stateDir "tunnel.log"
            $tunnelCmd = "& `"" + $cf + "`" tunnel run `"" + $tunnelName + "`" | Tee-Object -FilePath `"$tunnelLog`""
            $procId = Start-WindowConsole -Title "Tunnel" -WorkingDirectory (Split-Path $cf) -CommandLine $tunnelCmd
            Write-PidFile -Name "tunnel" -ProcessId $procId
            for ($i = 0; $i -lt 6; $i++) {
                Start-Sleep -Seconds 2
                $cfProc = Get-Process -Name cloudflared -ErrorAction SilentlyContinue
                if ($cfProc) { $tunnelOk = $true; break }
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
Add-Status "Tunnel"  $publicApiUrl $tunnelOk

Write-Host ""
foreach ($s in $summary) {
    $color = if ($s.Ok) { "Green" } else { "Red" }
    Write-Host ("[{0,-7}] {1,-42} {2} {3}" -f $s.Name, $s.Url, $s.Icon, $s.Note) -ForegroundColor $color
}
Write-Host ""
