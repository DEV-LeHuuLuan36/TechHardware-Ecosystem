# SME Sales & Product Knowledge Base - System & AI Verification Script
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$BackendDir = Join-Path $ProjectRoot "backend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$VerifyScript = Join-Path $ScriptDir "verify_system.py"

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  Running System & Live AI Verification Suite" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Set-Location $ProjectRoot
& $VenvPython -u $VerifyScript
