# TechHardware Platform - Seed Database
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$BackendDir = Join-Path $ProjectRoot "backend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$SeedScript = Join-Path $ProjectRoot "scripts\seed_data.py"

Write-Host "==========================================================" -ForegroundColor Green
Write-Host "  TechHardware Platform - Seeding MongoDB (tech_hardware_db)" -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Green

Set-Location $ProjectRoot
& $VenvPython $SeedScript
