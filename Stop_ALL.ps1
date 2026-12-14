[CmdletBinding()]
param([switch]$All)

$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'backend') -PathType Container) {
    $root = $PSScriptRoot
    $eco = $PSScriptRoot
} else {
    $root = $PSScriptRoot
    $eco = Join-Path $root 'TechHardware-Ecosystem'
}
$stateDir = Join-Path $root '.run_state'
$tunnelName = if ($env:CLOUDFLARE_TUNNEL_NAME) { $env:CLOUDFLARE_TUNNEL_NAME } else { 'my-tunnel' }
$ProgressPreference = 'SilentlyContinue'
$InformationPreference = 'SilentlyContinue'
$VerbosePreference = 'SilentlyContinue'
$DebugPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
function Write-StopLog {
    param([string]$Message)
    try {
        if (-not (Test-Path -LiteralPath $stateDir)) {
            $null = New-Item -ItemType Directory -Path $stateDir -ErrorAction Stop
        }
        $line = ('{0} [PID {1}] {2}' -f (Get-Date -Format o), $PID, $Message) + [Environment]::NewLine
        [IO.File]::AppendAllText((Join-Path $stateDir 'stop.log'), $line, (New-Object Text.UTF8Encoding($false)))
    } catch {}
}
try {
Write-StopLog ('Begin stop; All=' + $All.IsPresent)
if (-not (Test-Path -LiteralPath (Join-Path $eco 'backend') -PathType Container)) {
    Write-StopLog 'TechHardware-Ecosystem backend directory not found near Stop_ALL.ps1.'
    exit 1
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if ($All -and -not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-StopLog 'All requested: elevating hidden worker.'
    $fileLiteral = "'" + $PSCommandPath.Replace("'", "''") + "'"
    $launch = '& ' + $fileLiteral
    if ($All) { $launch += ' -All' }
    $launch += '; exit $LASTEXITCODE'
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($launch))
    try {
        $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $child = Start-Process -FilePath $shell -ArgumentList "-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -EncodedCommand $encoded" -WindowStyle Hidden -Verb RunAs -Wait -PassThru
        Write-StopLog ('Elevated worker exit=' + $child.ExitCode)
        exit $child.ExitCode
    } catch {
        Write-StopLog ('Stop cancelled or elevation failed: ' + $_.Exception.Message)
        exit 1
    }
}

function Get-ListenerIds {
    param([int]$Port)
    $rows = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
    if ($rows.Count) { return @($rows | Select-Object -ExpandProperty OwningProcess -Unique) }
    $found = @()
    foreach ($line in (netstat -ano -p tcp)) {
        if ($line -match (':{0}\s+\S+\s+LISTENING\s+(\d+)\s*$' -f $Port)) { $found += [int]$Matches[1] }
    }
    return @($found | Sort-Object -Unique)
}
function Get-ProcessRecord {
    param([int]$ProcessId)
    return Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction SilentlyContinue
}
function Get-CommandText {
    param($Process)
    $line = [string]$Process.CommandLine
    if ($line -match '(?i)-EncodedCommand\s+([A-Za-z0-9+/=]+)') {
        try { $line += "`n" + [Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($Matches[1])) } catch {}
    }
    if ($line -match '(?i)-File\s+"([^"]+\.ps1)"') {
        $path = $Matches[1]
        if ((Split-Path -Leaf $path) -like '_start_window_*.ps1' -and (Test-Path -LiteralPath $path)) {
            $line += "`n" + (Get-Content -LiteralPath $path -Raw)
        }
    }
    return $line
}
function Test-ContainsPath {
    param([string]$Text, [string]$Path)
    return $Text.Replace('/', '\').IndexOf($Path.Replace('/', '\'), [StringComparison]::OrdinalIgnoreCase) -ge 0
}
function Test-Owned {
    param($Process, [string]$Name)
    if (-not $Process -or [int]$Process.ProcessId -eq $PID) { return $false }
    $line = Get-CommandText $Process
    switch ($Name) {
        'backend' { $dir = Join-Path $eco 'backend'; $marker = '(?i)\buvicorn\b.*app\.main:app' }
        'admin-web' { $dir = Join-Path $eco 'frontend\admin-web'; $marker = '(?i)(vite|npm(?:\.cmd)?\s+run\s+dev)' }
        'sales-web' { $dir = Join-Path $eco 'frontend\sales-web'; $marker = '(?i)(vite|npm(?:\.cmd)?\s+run\s+dev)' }
        'tunnel' {
            $escapedTunnel = [regex]::Escape($tunnelName)
            $tunnelPattern = '(?i)\btunnel\s+run\s+["'']?{0}["'']?(?:\s|["'';|]|$)' -f $escapedTunnel
            return $line -match '(?i)\bcloudflared(?:\.exe)?\b' -and $line -match $tunnelPattern
        }
        default { return $false }
    }
    if ($line -notmatch $marker) { return $false }
    if (Test-ContainsPath ($line + ' ' + $Process.ExecutablePath) $dir) { return $true }
    $cursor = $Process
    for ($depth = 0; $depth -lt 5; $depth++) {
        $parent = Get-ProcessRecord ([int]$cursor.ParentProcessId)
        if (-not $parent -or $parent.CreationDate -gt $cursor.CreationDate) { break }
        $text = (Get-CommandText $parent) + ' ' + $parent.ExecutablePath
        if ((Test-ContainsPath $text $dir) -and ($text -match $marker)) { return $true }
        $cursor = $parent
    }
    return $false
}
function Stop-VerifiedProcess {
    param($Process)
    $current = Get-ProcessRecord ([int]$Process.ProcessId)
    if (-not $current) { return $true }
    if ($current.CreationDate -ne $Process.CreationDate -or [int]$current.ProcessId -eq $PID) { return $false }
    try {
        Stop-Process -Id $current.ProcessId -Force -ErrorAction Stop
        for ($i = 0; $i -lt 20; $i++) {
            $live = Get-ProcessRecord ([int]$current.ProcessId)
            if (-not $live -or $live.CreationDate -ne $current.CreationDate) { return $true }
            Start-Sleep -Milliseconds 200
        }
    } catch { Write-StopLog "Could not stop PID $($current.ProcessId): $($_.Exception.Message)" }
    return $false
}
function Stop-App {
    param([string]$Name, [int]$Port)
    $workers = @(Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^(python(?:3)?|uvicorn|node|cloudflared)\.exe$' -and (Test-Owned $_ $Name)
    })
    $shells = @()
    $pidFile = Join-Path $stateDir "$Name.pid"
    if (Test-Path -LiteralPath $pidFile) {
        foreach ($value in (Get-Content -LiteralPath $pidFile)) {
            if ($value.Trim() -match '^\d+$') {
                $candidate = Get-ProcessRecord ([int]$value.Trim())
                if ($candidate -and $candidate.Name -match '^(conhost|powershell|pwsh)\.exe$' -and (Test-Owned $candidate $Name)) {
                    $shells += $candidate
                    $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$($candidate.ProcessId)")
                    $shells += @($children | Where-Object {
                        $_.Name -match '^(powershell|pwsh)\.exe$' -and $_.CreationDate -ge $candidate.CreationDate -and (Test-Owned $_ $Name)
                    })
                }
            }
        }
    }
    $ok = $true
    foreach ($worker in ($workers | Sort-Object CreationDate -Descending)) {
        Write-StopLog "Stopping $Name PID $($worker.ProcessId)..."
        if (-not (Stop-VerifiedProcess $worker)) { $ok = $false }
    }
    foreach ($console in ($shells | Sort-Object CreationDate -Descending)) {
        if (-not (Stop-VerifiedProcess $console)) { $ok = $false }
    }
    Start-Sleep -Milliseconds 400
    if ($Port -gt 0) {
        $remaining = @(Get-ListenerIds $Port)
        if ($remaining.Count) {
            Write-StopLog "Port $Port still listening (PID $($remaining -join ', ')). Unverified processes are not stopped."
            $ok = $false
        }
    }
    $left = @(Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^(python(?:3)?|uvicorn|node|cloudflared)\.exe$' -and (Test-Owned $_ $Name)
    })
    if ($left.Count) { $ok = $false }
    if ($ok) {
        Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
        if ($Name -eq 'backend') { Remove-Item -LiteralPath (Join-Path $stateDir 'backend-listener.pid') -Force -ErrorAction SilentlyContinue }
    }
    return $ok
}

$beOff = Stop-App 'backend' 8000
$adminOff = Stop-App 'admin-web' 5174
$salesOff = Stop-App 'sales-web' 5173
$tunnelOff = Stop-App 'tunnel' 0
$mongoOff = $null
$ollamaOff = $null
if ($All) {
    $services = @(Get-CimInstance Win32_Service | Where-Object { $_.PathName -match '(?i)\bmongod\.exe\b' })
    foreach ($service in $services) {
        try { Stop-Service -Name $service.Name -ErrorAction Stop } catch { Write-StopLog $_.Exception.Message }
    }
    if (-not $services.Count) {
        foreach ($listener in @(Get-ListenerIds 27017)) {
            $process = Get-ProcessRecord $listener
            if ($process -and $process.Name -ieq 'mongod.exe') { $null = Stop-VerifiedProcess $process }
        }
    }
    $ollamaProcesses = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('ollama app.exe', 'ollama.exe') })
    foreach ($process in ($ollamaProcesses | Sort-Object @{Expression={ if ($_.Name -eq 'ollama app.exe') { 0 } else { 1 } }})) {
        $null = Stop-VerifiedProcess $process
    }
    Start-Sleep -Seconds 1
    $mongoOff = @(Get-ListenerIds 27017).Count -eq 0
    foreach ($service in $services) {
        if ((Get-Service -Name $service.Name).Status -ne 'Stopped') { $mongoOff = $false }
    }
    $ollamaOff = @(Get-ListenerIds 11434).Count -eq 0 -and @(Get-Process -Name ollama,'ollama app' -ErrorAction SilentlyContinue).Count -eq 0
}
$rows = @(
    @('MongoDB', '127.0.0.1:27017', $mongoOff),
    @('Ollama', '127.0.0.1:11434', $ollamaOff),
    @('Backend', 'http://127.0.0.1:8000', $beOff),
    @('Admin', 'http://localhost:5174', $adminOff),
    @('Sales', 'http://localhost:5173', $salesOff),
    @('Tunnel', $tunnelName, $tunnelOff)
)
$failed = $false
foreach ($row in $rows) {
    $label = '[--]'
    if ($null -ne $row[2]) {
        if ($row[2]) { $label = '[OFF]' }
        else { $label = '[NOT STOPPED]'; $failed = $true }
    }
    Write-StopLog ('[{0,-7}] {1,-35} {2}' -f $row[0], $row[1], $label)
}
if ($failed) {
    if (-not $All) { Write-StopLog 'No elevation requested. An elevated or unverified process may need to be closed manually.' }
    exit 1
}
exit 0
} catch {
    Write-StopLog ('Stop failed: ' + $_.Exception.Message)
    exit 1
}
