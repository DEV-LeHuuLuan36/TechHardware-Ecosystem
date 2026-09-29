# run-mobile.ps1
# Khoi dong backend + Cloudflare named tunnel "ipksa" de Flutter app
# (sales_app) ket noi tu xa qua https://api.devhuuluan36.id.vn.
#
# Chay tai thu muc goc repo:   .\run-mobile.ps1
#
# TUNNEL_ENFORCE=1 duoc dat cho backend process (env var forward qua
# moi uvicorn worker). Backend can doc bien nay de refuse cac request
# khong den qua public tunnel URL.
#
# Cloudflared binary duoc tim theo thu tu:
#   1. $env:PATH        (which cloudflared)
#   2. D:\DoAn\cloudflared.exe
# Neu khong co o ca hai, script thoat voi thong bao ro rang.
#
# File C:\Users\<user>\.cloudflared\config.yml (named tunnel,
# credentials, ingress) nam tren may ca nhan, KHONG nam trong repo nay.

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
if (-not $root) { $root = Get-Location }

Write-Host ""
Write-Host "=== run-mobile: backend + named tunnel ===" -ForegroundColor Cyan

# --- Locate cloudflared ---
$cf = $null
$cfInPath = Get-Command cloudflared -ErrorAction SilentlyContinue
if ($cfInPath) {
    $cf = $cfInPath.Source
    Write-Host "  cloudflared: $cf (PATH)" -ForegroundColor Green
} elseif (Test-Path 'D:\DoAn\cloudflared.exe') {
    $cf = 'D:\DoAn\cloudflared.exe'
    Write-Host "  cloudflared: $cf (fallback)" -ForegroundColor Green
} else {
    Write-Host "  LOI: khong tim thay cloudflared." -ForegroundColor Red
    Write-Host "       Can co 'cloudflared' trong PATH hoac D:\DoAn\cloudflared.exe." -ForegroundColor Red
    Write-Host "       Tai ve: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/" -ForegroundColor Red
    exit 1
}

# --- Backend with TUNNEL_ENFORCE=1 ---
$env:TUNNEL_ENFORCE = '1'
$backendCmd = "Set-Location '$root\backend'; " +
    "Write-Host 'BACKEND  http://127.0.0.1:8000  TUNNEL_ENFORCE=1' -ForegroundColor Green; " +
    "python -m uvicorn app.main:app --reload --port 8000"
Start-Process powershell -ArgumentList @("-NoExit", "-Command", $backendCmd)
Write-Host "  + Backend      http://127.0.0.1:8000 (TUNNEL_ENFORCE=1)" -ForegroundColor Green
Start-Sleep -Seconds 3

# --- Named tunnel ipksa ---
$cfQuoted = '"' + $cf + '"'
$tunnelCmd = "Write-Host 'TUNNEL ipksa -> https://api.devhuuluan36.id.vn' -ForegroundColor Green; " +
    "& $cfQuoted tunnel run ipksa"
Start-Process powershell -ArgumentList @("-NoExit", "-Command", $tunnelCmd)
Write-Host "  + Tunnel       https://api.devhuuluan36.id.vn" -ForegroundColor Green

Write-Host ""
Write-Host "Mo app sales_app, dang nhap va su dung." -ForegroundColor Cyan
Write-Host ""
