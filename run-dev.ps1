# run-dev.ps1
# Khoi dong toan bo he thong IPKSA o moi truong dev
# Chay tai thu muc goc repo:   .\run-dev.ps1

$ErrorActionPreference = "Continue"
$root = $PSScriptRoot
if (-not $root) { $root = Get-Location }

Write-Host ""
Write-Host "=== Kiem tra dieu kien ===" -ForegroundColor Cyan

# --- MongoDB ---
$mongo = netstat -ano | Select-String ":27017.*LISTENING"
if ($mongo) {
    Write-Host "  OK    MongoDB dang chay tren 27017" -ForegroundColor Green
} else {
    Write-Host "  THIEU MongoDB chua chay. Thu khoi dong service..." -ForegroundColor Yellow
    try {
        Start-Service MongoDB -ErrorAction Stop
        Start-Sleep -Seconds 3
        Write-Host "  OK    Da khoi dong MongoDB" -ForegroundColor Green
    } catch {
        Write-Host "  LOI   Khong khoi dong duoc MongoDB service." -ForegroundColor Red
        Write-Host "        Chay tay:  mongod --dbpath `"D:\data\db`"" -ForegroundColor Red
        exit 1
    }
}

# --- Ollama ---
$ollama = netstat -ano | Select-String ":11434.*LISTENING"
if ($ollama) {
    Write-Host "  OK    Ollama dang chay tren 11434" -ForegroundColor Green
} else {
    Write-Host "  THIEU Ollama chua chay. Dang khoi dong nen..." -ForegroundColor Yellow
    Start-Process -FilePath "ollama" -ArgumentList "serve" -WindowStyle Hidden
    Start-Sleep -Seconds 4
}

Write-Host ""
Write-Host "=== Mo 3 cua so ===" -ForegroundColor Cyan

# --- Backend ---
Start-Process powershell -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$root\backend'; " +
    "Write-Host 'BACKEND  http://127.0.0.1:8000' -ForegroundColor Green; " +
    "python -m uvicorn app.main:app --reload --port 8000"
)
Write-Host "  + Backend      http://127.0.0.1:8000/docs" -ForegroundColor Green
Start-Sleep -Seconds 3

# --- Admin web ---
Start-Process powershell -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$root\frontend\admin-web'; " +
    "Write-Host 'ADMIN  http://localhost:5174' -ForegroundColor Green; " +
    "npm run dev"
)
Write-Host "  + Admin web    http://localhost:5174" -ForegroundColor Green

# --- Sales web ---
Start-Process powershell -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$root\frontend\sales-web'; " +
    "Write-Host 'SALES  http://localhost:5173' -ForegroundColor Green; " +
    "npm run dev"
)
Write-Host "  + Sales web    http://localhost:5173" -ForegroundColor Green

Write-Host ""
Write-Host "Cho khoang 10 giay roi mo trinh duyet." -ForegroundColor Cyan
Write-Host "Kiem tra backend:  curl http://127.0.0.1:8000/healthz" -ForegroundColor DarkGray
Write-Host ""
