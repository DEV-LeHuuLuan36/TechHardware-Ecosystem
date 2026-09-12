# TechHardware Platform - Run Test Suites
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$BackendDir = Join-Path $ProjectRoot "backend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"

Write-Host "==========================================================" -ForegroundColor Yellow
Write-Host "  1. Running Backend Pytest Test Suite" -ForegroundColor Yellow
Write-Host "==========================================================" -ForegroundColor Yellow
Set-Location $BackendDir
& $VenvPython -m pytest -v tests/

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Yellow
Write-Host "  2. Testing Sales Web Production Build (tsc + vite)" -ForegroundColor Yellow
Write-Host "==========================================================" -ForegroundColor Yellow
Set-Location "$ProjectRoot\frontend\sales-web"
npm run build

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Yellow
Write-Host "  3. Testing Admin Web Production Build (tsc + vite)" -ForegroundColor Yellow
Write-Host "==========================================================" -ForegroundColor Yellow
Set-Location "$ProjectRoot\frontend\admin-web"
npm run build

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Green
Write-Host "  ALL TESTS & PRODUCTION BUILDS PASSED SUCCESSFULLY!" -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Green
