# TechHardware Platform - Start Sales Web (eCommerce & PC Builder)
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$SalesDir = Join-Path $ProjectRoot "frontend\sales-web"

Write-Host "==========================================================" -ForegroundColor Blue
Write-Host "  TechHardware Platform - Starting Sales Web" -ForegroundColor Blue
Write-Host "==========================================================" -ForegroundColor Blue
Write-Host "Directory:    $SalesDir"
Write-Host "Listening on: http://127.0.0.1:5173"
Write-Host "Features:     Catalog, PC Builder, Compatibility Engine, AI Advisor"
Write-Host "==========================================================" -ForegroundColor Blue

Set-Location $SalesDir
npm run dev -- --host 127.0.0.1 --port 5173
