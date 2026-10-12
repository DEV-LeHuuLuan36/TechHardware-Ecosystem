# run-dev.ps1
# Khoi dong toan bo he thong IPKSA o moi truong dev
# Chay tai thu muc goc repo:   .\run-dev.ps1

$ErrorActionPreference = "Continue"
$root = $PSScriptRoot
if (-not $root) { $root = Get-Location }

# --- OLLAMA model store ---------------------------------------------------
# Always pin OLLAMA_MODELS to the user's local kho so the
# background ``ollama serve`` started below and the Ollama UI
# (inherited from explorer.exe) both agree on the same place
# to read/pull. Without this, an old Machine-scope entry or a
# second admin profile could split the operator's collection
# across two stores.
$OllamaModelsDir = "C:\Users\lehuu\.ollama"
if (Test-Path $OllamaModelsDir) {
    [Environment]::SetEnvironmentVariable("OLLAMA_MODELS", $OllamaModelsDir, "User")
    $env:OLLAMA_MODELS = $OllamaModelsDir
    [Environment]::SetEnvironmentVariable("OLLAMA_HOST", "127.0.0.1:11434", "User")
    $env:OLLAMA_HOST = "127.0.0.1:11434"
} else {
    Write-Host "  CANH BAO  Khong tim thay kho OLLAMA tai $OllamaModelsDir." -ForegroundColor Yellow
}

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
    # Pass the env explicitly so a Machine-scope override cannot
    # redirect the new server to a different kho.
    $ollamaEnv = @{
        OLLAMA_MODELS = $OllamaModelsDir
        OLLAMA_HOST   = "127.0.0.1:11434"
        PATH          = $env:PATH
    }
    Start-Process -FilePath "ollama" -ArgumentList "serve" -WindowStyle Hidden -Environment $ollamaEnv
    Start-Sleep -Seconds 4
}

Write-Host ""
Write-Host "=== Mo 3 cua so ===" -ForegroundColor Cyan

# --- Backend ---
$backendEnv = @{
    PATH            = $env:PATH
    OLLAMA_MODELS   = $OllamaModelsDir
    OLLAMA_HOST     = "127.0.0.1:11434"
    OLLAMA_BASE_URL = "http://127.0.0.1:11434"
    OLLAMA_MODEL    = "llama3.1:8b"
    OLLAMA_NUM_CTX  = "16384"
    OLLAMA_KEEP_ALIVE = "-1"
}
Start-Process powershell -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$root\backend'; " +
    "Write-Host 'BACKEND  http://127.0.0.1:8000' -ForegroundColor Green; " +
    "python -m uvicorn app.main:app --reload --port 8000"
) -Environment $backendEnv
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
