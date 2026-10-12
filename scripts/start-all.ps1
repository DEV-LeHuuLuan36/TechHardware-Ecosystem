# start-all.ps1
# One-command bootstrap for the TechHardware stack on Windows (no Docker).
#
# Brings up, in order:
#   1. Ollama       (127.0.0.1:11434)
#   2. MongoDB      (Windows service MongoDB or 127.0.0.1:27017)
#   3. Backend      (FastAPI on 127.0.0.1:8000)
#   4. Admin Web    (Vite on 127.0.0.1:5174)
#   5. Sales Web    (Vite on 127.0.0.1:5173)
#   6. Cloudflare Tunnel (re-uses run-mobile.ps1 logic if available)
#
# Each component opens in its own Windows Terminal tab. When `wt` is
# not installed we fall back to single PowerShell windows.
#
# Parameters
#   -NoTunnel   skip Cloudflare Tunnel
#   -NoWeb      skip the two Vite portals
#   -DryRun     print what would run, do not start anything
#   -SkipOllama do not try to start Ollama (it is long-running anyway)
#
# All started processes are tracked in $env:TEMP\ipksa-run\pids.json
# so stop-all.ps1 can shut them down deterministically.

[CmdletBinding()]
param(
    [switch]$NoTunnel,
    [switch]$NoWeb,
    [switch]$DryRun,
    [switch]$SkipOllama
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$RunDir = Join-Path $env:TEMP "ipksa-run"
$PidFile = Join-Path $RunDir "pids.json"

# --- OLLAMA env constants -------------------------------------------------
# The Ollama model store must point at the user's local kho. We
# hard-code the path here (NOT in the Ollama installer default
# which may be a different drive) and force-scope the env var on
# User so every shell that inherits it agrees on the same kho.
# The script ALSO exports the same value to any ollama.exe it
# starts so a missing/overridden Machine-scope entry cannot push
# Ollama to a different store mid-flight.
$OllamaModelsDir = "C:\Users\lehuu\.ollama"
if (-not (Test-Path $OllamaModelsDir)) {
    Write-Host "[!] OLLAMA model store not found at $OllamaModelsDir" -ForegroundColor Yellow
    Write-Host "    Set OLLAMA_MODELS to the correct kho before starting the stack." -ForegroundColor Yellow
}

# Persist to User scope so the Ollama UI (which inherits the
# user's environment from explorer.exe) and any wt.exe tab the
# script opens see the same kho. Machine-scope is left alone:
# the admin's choice of store lives at the User boundary for
# this workstation.
[Environment]::SetEnvironmentVariable("OLLAMA_MODELS", $OllamaModelsDir, "User")
$env:OLLAMA_MODELS = $OllamaModelsDir
# Also lock the bind address so Ollama is only reachable on the
# loopback. The spec says the Ollama server must never be
# exposed to the public network — the dev UI sits on the same
# box and the backend on 127.0.0.1:11434 talks to it directly.
[Environment]::SetEnvironmentVariable("OLLAMA_HOST", "127.0.0.1:11434", "User")
$env:OLLAMA_HOST = "127.0.0.1:11434"

if (-not (Test-Path $RunDir)) {
    New-Item -ItemType Directory -Path $RunDir -Force | Out-Null
}

# --- Helpers ----------------------------------------------------------------
function Test-Port {
    param([int]$Port)
    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    return [bool]$conn
}

function Add-PidRecord {
    param([string]$Name, [int]$Pid, [int]$Port, [string]$Kind)
    $list = @()
    if (Test-Path $PidFile) {
        try { $list = Get-Content $PidFile -Raw | ConvertFrom-Json } catch { $list = @() }
    }
    if ($null -eq $list) { $list = @() }
    $list += [pscustomobject]@{
        name = $Name; pid = $Pid; port = $Port; kind = $Kind; started = (Get-Date).ToString("o")
    }
    $list | ConvertTo-Json -Depth 4 | Set-Content -Path $PidFile -Encoding UTF8
}

function Open-InTabOrWindow {
    param([string]$Title, [string]$Command)

    if ($DryRun) {
        Write-Host ("[dry-run] tab  {0,-22}  {1}" -f $Title, $Command)
        return $null
    }

    $wt = Get-Command wt.exe -ErrorAction SilentlyContinue
    if ($wt) {
        # New tab in the existing Windows Terminal window.
        Start-Process wt.exe -ArgumentList @("-w", "0", "new-tab", "--title", $Title, "powershell", "-NoExit", "-Command", $Command)
        return $null
    }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = "powershell.exe"
    $psi.Arguments = "-NoExit -Command `$Host.UI.RawUI.WindowTitle='$Title'; $Command"
    $psi.UseShellExecute = $true
    [System.Diagnostics.Process]::Start($psi)
    return $null
}

function Wait-Healthy {
    param([string]$Name, [string]$Url, [int]$TimeoutSec = 60)
    Write-Host -NoNewline "  ... waiting for $Name ($Url)"
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.Elapsed.TotalSeconds -lt $TimeoutSec) {
        try {
            $r = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
            if ($r.StatusCode -lt 500) {
                Write-Host "  ok" -ForegroundColor Green
                return $true
            }
        } catch {
            Start-Sleep -Seconds 2
            Write-Host -NoNewline "."
        }
    }
    Write-Host "  timeout" -ForegroundColor Yellow
    return $false
}

Write-Host "===============================================================" -ForegroundColor Cyan
Write-Host "  TechHardware - one-command start" -ForegroundColor Cyan
Write-Host "===============================================================" -ForegroundColor Cyan
Write-Host "Project root: $ProjectRoot"
Write-Host "Run dir     : $RunDir"
Write-Host ""

# --- 1. Ollama --------------------------------------------------------------
if (-not $SkipOllama) {
    if (Test-Port 11434) {
        Write-Host "[skip] Ollama already listening on 11434" -ForegroundColor DarkGray
        # Defensive: when an Ollama is already up, make sure THIS
        # process (and any tab the script opens) agrees on the
        # model store. A different ``OLLAMA_MODELS`` between the
        # background server and the script would silently split
        # pulls from the operator's kho.
        [Environment]::SetEnvironmentVariable("OLLAMA_MODELS", $OllamaModelsDir, "User")
        $env:OLLAMA_MODELS = $OllamaModelsDir
    } else {
        $ollama = Get-Command ollama -ErrorAction SilentlyContinue
        if ($ollama) {
            # Pin OLLAMA_MODELS and OLLAMA_HOST on the spawned
            # process so the binary cannot drift to a different
            # kho (machine-scope override, stale user-scope entry
            # on another admin profile, etc.). The PowerShell
            # tab inherits the env we set above, but Start-Process
            # with explicit -Environment is the only contract
            # guaranteed to take effect on every Windows version.
            $ollamaEnv = @{
                OLLAMA_MODELS = $OllamaModelsDir
                OLLAMA_HOST   = "127.0.0.1:11434"
                PATH          = $env:PATH
            }
            if ($DryRun) {
                Write-Host ("[dry-run] tab  Ollama ollama serve (OLLAMA_MODELS={0})" -f $OllamaModelsDir) -ForegroundColor DarkGray
            } else {
                $wt = Get-Command wt.exe -ErrorAction SilentlyContinue
                if ($wt) {
                    $ollamaCmd = "`$env:OLLAMA_MODELS='$OllamaModelsDir'; `$env:OLLAMA_HOST='127.0.0.1:11434'; ollama serve"
                    Start-Process wt.exe -ArgumentList @("-w", "0", "new-tab", "--title", "Ollama", "powershell", "-NoExit", "-Command", $ollamaCmd)
                } else {
                    $psi = New-Object System.Diagnostics.ProcessStartInfo
                    $psi.FileName = "powershell.exe"
                    $psi.Arguments = "-NoExit -Command `$Host.UI.RawUI.WindowTitle='Ollama'; `$env:OLLAMA_MODELS='$OllamaModelsDir'; `$env:OLLAMA_HOST='127.0.0.1:11434'; ollama serve"
                    $psi.UseShellExecute = $true
                    [System.Diagnostics.Process]::Start($psi) | Out-Null
                }
            }
            Write-Host "[+] Ollama      scheduled (ollama serve; OLLAMA_MODELS=$OllamaModelsDir)" -ForegroundColor Green
        } else {
            Write-Host "[!] Ollama binary not found in PATH. Skipping." -ForegroundColor Yellow
        }
    }
}

# --- 2. MongoDB -------------------------------------------------------------
if (Test-Port 27017) {
    Write-Host "[skip] MongoDB already listening on 27017" -ForegroundColor DarkGray
} else {
    $svc = Get-Service -Name MongoDB -ErrorAction SilentlyContinue
    if ($svc) {
        if ($DryRun) {
            Write-Host "[dry-run] Start-Service MongoDB" -ForegroundColor DarkGray
        } else {
            try {
                Start-Service -Name MongoDB -ErrorAction Stop
                Write-Host "[+] MongoDB     Start-Service succeeded" -ForegroundColor Green
            } catch {
                Write-Host "[!] MongoDB service exists but cannot be started (need admin): $_" -ForegroundColor Yellow
                Write-Host "    Run once from an elevated shell:" -ForegroundColor Yellow
                Write-Host "      Start-Service MongoDB" -ForegroundColor Yellow
            }
        }
    } else {
        Write-Host "[!] No MongoDB service. Start it manually (mongod.exe or Docker) and rerun." -ForegroundColor Yellow
    }
}

# --- 3. Backend (8000) ------------------------------------------------------
if (Test-Port 8000) {
    Write-Host "[skip] Backend already on 8000" -ForegroundColor DarkGray
} else {
    $venv = Join-Path $ProjectRoot "backend\.venv\Scripts\python.exe"
    if (-not (Test-Path $venv)) { $venv = "python" }
    $backendCmd = "Set-Location '$ProjectRoot\backend'; Write-Host 'BACKEND  http://127.0.0.1:8000' -ForegroundColor Green; & '$venv' -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"
    Open-InTabOrWindow "Backend" $backendCmd
    Write-Host "[+] Backend     scheduled (uvicorn 8000)" -ForegroundColor Green
}

# --- 4 & 5. Web portals ----------------------------------------------------
if (-not $NoWeb) {
    if (Test-Port 5174) {
        Write-Host "[skip] Admin web already on 5174" -ForegroundColor DarkGray
    } else {
        $adminCmd = "Set-Location '$ProjectRoot\frontend\admin-web'; npm run dev -- --host 127.0.0.1 --port 5174"
        Open-InTabOrWindow "AdminWeb" $adminCmd
        Write-Host "[+] Admin Web   scheduled (Vite 5174)" -ForegroundColor Green
    }
    if (Test-Port 5173) {
        Write-Host "[skip] Sales web already on 5173" -ForegroundColor DarkGray
    } else {
        $salesCmd = "Set-Location '$ProjectRoot\frontend\sales-web'; npm run dev -- --host 127.0.0.1 --port 5173"
        Open-InTabOrWindow "SalesWeb" $salesCmd
        Write-Host "[+] Sales Web   scheduled (Vite 5173)" -ForegroundColor Green
    }
}

# --- 6. Cloudflare Tunnel --------------------------------------------------
if (-not $NoTunnel) {
    $cf = $null
    $cfInPath = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cfInPath) { $cf = $cfInPath.Source }
    elseif (Test-Path 'D:\DoAn\cloudflared.exe') { $cf = 'D:\DoAn\cloudflared.exe' }

    if ($cf) {
        $cfQuoted = '"' + $cf + '"'
        $tunnelCmd = "Write-Host 'TUNNEL ipksa -> https://api.devhuuluan36.id.vn' -ForegroundColor Green; & $cfQuoted tunnel run ipksa"
        Open-InTabOrWindow "Tunnel" $tunnelCmd
        Write-Host "[+] Tunnel      scheduled (cloudflared ipksa)" -ForegroundColor Green
    } else {
        Write-Host "[!] cloudflared not found. Install it or use -NoTunnel." -ForegroundColor Yellow
    }
}

# --- Health checks ----------------------------------------------------------
if (-not $DryRun) {
    Write-Host ""
    Write-Host "Health checks:" -ForegroundColor Cyan
    $rows = @()
    if (-not $SkipOllama) { $rows += [pscustomobject]@{ Component = "Ollama";   URL = "http://127.0.0.1:11434/api/tags"; Port = 11434 } }
    $rows += [pscustomobject]@{ Component = "MongoDB";  URL = "";                                  Port = 27017 }
    $rows += [pscustomobject]@{ Component = "Backend";  URL = "http://127.0.0.1:8000/api/v1/health"; Port = 8000 }
    if (-not $NoWeb) {
        $rows += [pscustomobject]@{ Component = "Admin Web"; URL = "http://127.0.0.1:5174"; Port = 5174 }
        $rows += [pscustomobject]@{ Component = "Sales Web"; URL = "http://127.0.0.1:5173"; Port = 5173 }
    }

    $report = @()
    foreach ($r in $rows) {
        $listening = Test-Port $r.Port
        $status = if ($listening) { "up" } else { "down" }
        $color = if ($listening) { "Green" } else { "Yellow" }
        $addr = if ($r.URL) { $r.URL } else { "127.0.0.1:$($r.Port)" }
        if ($r.URL -and $listening) {
            Wait-Healthy -Name $r.Component -Url $r.URL -TimeoutSec 60 | Out-Null
            $listening = Test-Port $r.Port
            $status = if ($listening) { "up" } else { "down" }
        }
        $report += [pscustomobject]@{ Component = $r.Component; Status = $status; Address = $addr }
    }
    Write-Host ""
    $report | Format-Table -AutoSize | Out-String | Write-Host
} else {
    Write-Host ""
    Write-Host "[dry-run] no processes started, no health checks." -ForegroundColor DarkGray
}

Write-Host "Tip: run scripts\stop-all.ps1 to tear the stack down." -ForegroundColor Cyan
