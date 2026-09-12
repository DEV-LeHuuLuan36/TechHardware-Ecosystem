# TechHardware Platform - Start Admin Web (Console, Knowledge Base, AI Settings)
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$AdminDir = Join-Path $ProjectRoot "frontend\admin-web"

Write-Host "==========================================================" -ForegroundColor Magenta
Write-Host "  TechHardware Platform - Starting Admin Web Console" -ForegroundColor Magenta
Write-Host "==========================================================" -ForegroundColor Magenta
Write-Host "Directory:    $AdminDir"
Write-Host "Listening on: http://127.0.0.1:5174"
Write-Host "Credentials:  admin / admin123"
Write-Host "==========================================================" -ForegroundColor Magenta

Set-Location $AdminDir
npm run dev -- --host 127.0.0.1 --port 5174
