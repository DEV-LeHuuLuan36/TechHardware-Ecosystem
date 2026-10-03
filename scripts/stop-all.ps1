# stop-all.ps1
# Tear down the stack started by start-all.ps1.
#
# Reads the PIDs we wrote to $env:TEMP\ipksa-run\pids.json, terminates
# the matching processes, and (optionally) shuts down Cloudflared,
# Ollama, and MongoDB when -All is passed.
#
# Node processes that are NOT tracked (e.g. other dev tools the user
# is running) are left alone.
#
# Parameters:
#   -All          also stop Ollama + MongoDB
#   -DryRun       print what would happen, change nothing

[CmdletBinding()]
param(
    [switch]$All,
    [switch]$DryRun
)

$ErrorActionPreference = "Continue"
$RunDir = Join-Path $env:TEMP "ipksa-run"
$PidFile = Join-Path $RunDir "pids.json"

function Test-Port {
    param([int]$Port)
    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    return [bool]$conn
}

function Stop-TrackedPort {
    param([int]$Port, [string]$Label)
    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if (-not $conn) {
        Write-Host "[skip] $Label (port $Port) not listening" -ForegroundColor DarkGray
        return
    }
    foreach ($c in $conn) {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $($c.OwningProcess)" -ErrorAction SilentlyContinue
        if ($proc) {
            $pname = $proc.Name
            $pid = $proc.ProcessId
            if ($pname -eq 'node.exe' -or $pname -eq 'python.exe' -or $pname -eq 'cloudflared.exe' -or $pname -eq 'ollama.exe') {
                if ($DryRun) {
                    Write-Host ("[dry-run] stop  {0,-10} PID {1,-6} (port {2})" -f $pname, $pid, $Port)
                } else {
                    Write-Host ("[stop] {0,-10} PID {1,-6} (port {2})" -f $pname, $pid, $Port)
                    try { Stop-Process -Id $pid -Force -ErrorAction Stop } catch { Write-Host "    ! $_" -ForegroundColor Yellow }
                }
            } else {
                Write-Host "[skip] port $Port owned by $pname (not ours)" -ForegroundColor DarkGray
            }
        }
    }
}

Write-Host "===============================================================" -ForegroundColor Cyan
Write-Host "  TechHardware - stop stack" -ForegroundColor Cyan
Write-Host "===============================================================" -ForegroundColor Cyan

# --- 1. Web portals + backend (tracked by port) ---------------------------
Stop-TrackedPort 5173 "Sales Web"
Stop-TrackedPort 5174 "Admin Web"
Stop-TrackedPort 8000 "Backend"

# --- 2. Cloudflare Tunnel -------------------------------------------------
$cfProc = Get-Process cloudflared -ErrorAction SilentlyContinue
if ($cfProc) {
    foreach ($p in $cfProc) {
        if ($DryRun) {
            Write-Host "[dry-run] stop  cloudflared PID $($p.Id)"
        } else {
            Write-Host "[stop] cloudflared PID $($p.Id)"
            try { Stop-Process -Id $p.Id -Force } catch { Write-Host "    ! $_" -ForegroundColor Yellow }
        }
    }
} else {
    Write-Host "[skip] no cloudflared process" -ForegroundColor DarkGray
}

# --- 3. Optional: Ollama / MongoDB ----------------------------------------
if ($All) {
    if (Test-Port 11434) {
        $oll = Get-Process ollama -ErrorAction SilentlyContinue
        foreach ($p in $oll) {
            if ($DryRun) { Write-Host "[dry-run] stop  ollama PID $($p.Id)" }
            else { Write-Host "[stop] ollama PID $($p.Id)"; try { Stop-Process -Id $p.Id -Force } catch { Write-Host "    ! $_" -ForegroundColor Yellow } }
        }
    } else {
        Write-Host "[skip] ollama not listening" -ForegroundColor DarkGray
    }
    $svc = Get-Service -Name MongoDB -ErrorAction SilentlyContinue
    if ($svc -and $svc.Status -eq 'Running') {
        if ($DryRun) { Write-Host "[dry-run] Stop-Service MongoDB" }
        else { Write-Host "[stop] MongoDB service"; try { Stop-Service -Name MongoDB -Force -ErrorAction Stop } catch { Write-Host "    ! $_" -ForegroundColor Yellow } }
    } else {
        Write-Host "[skip] MongoDB service not running" -ForegroundColor DarkGray
    }
} else {
    Write-Host "[info] Ollama + MongoDB left running (use -All to stop them)." -ForegroundColor DarkGray
}

# --- 4. Clear pid file ----------------------------------------------------
if ((Test-Path $PidFile) -and -not $DryRun) {
    Remove-Item -Path $PidFile -Force
    Write-Host "[clean] $PidFile removed" -ForegroundColor DarkGray
} elseif ($DryRun -and (Test-Path $PidFile)) {
    Write-Host "[dry-run] would remove $PidFile" -ForegroundColor DarkGray
}

Write-Host "Done." -ForegroundColor Cyan
