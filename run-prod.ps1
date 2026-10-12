# run-prod.ps1
# Khoi dong IPKSA o moi truong prod
#   Backend  : may nay, ENV=prod, noi MongoDB Atlas
#   Frontend : build production, serve tinh
#   Ollama   : 127.0.0.1:11434 — KHONG BAO GIO expose ra internet
#
# Cach dung:
#   .\run-prod.ps1                 # backend prod + frontend build, chi local
#   .\run-prod.ps1 -Tunnel         # them Cloudflare Tunnel cho backend
#   .\run-prod.ps1 -CheckOnly      # chi kiem tra dieu kien, khong khoi dong

param(
    [switch]$Tunnel,
    [switch]$CheckOnly
)

$ErrorActionPreference = "Continue"
$root = $PSScriptRoot
if (-not $root) { $root = Get-Location }

# --- OLLAMA model store ---------------------------------------------------
# Pin the kho at the canonical path. The Ollama UI on the desktop
# and any ``ollama serve`` started by this script MUST agree on
# the same directory; otherwise a ``ollama pull`` from one and a
# load from the other can land in different folders.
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
Write-Host "==============================================" -ForegroundColor Yellow
Write-Host "  MOI TRUONG PROD" -ForegroundColor Yellow
Write-Host "  Du lieu se ghi len MongoDB Atlas, khong phai local." -ForegroundColor Yellow
Write-Host "  Nghiem thu va demo bao ve dung run-dev.ps1." -ForegroundColor Yellow
Write-Host "==============================================" -ForegroundColor Yellow
Write-Host ""

if (-not $CheckOnly) {
    $confirm = Read-Host "Go 'prod' de xac nhan"
    if ($confirm -ne "prod") {
        Write-Host "Da huy." -ForegroundColor DarkGray
        exit 0
    }
}

Write-Host ""
Write-Host "=== Kiem tra dieu kien ===" -ForegroundColor Cyan

$fail = $false

# --- .env co MONGODB_URI_PROD ---
$envPath = Join-Path $root ".env"
if (-not (Test-Path $envPath)) {
    Write-Host "  LOI   Khong tim thay .env" -ForegroundColor Red
    $fail = $true
} elseif (-not (Select-String -Path $envPath -Pattern "^MONGODB_URI_PROD=" -Quiet)) {
    Write-Host "  LOI   .env thieu MONGODB_URI_PROD" -ForegroundColor Red
    $fail = $true
} else {
    Write-Host "  OK    .env co MONGODB_URI_PROD" -ForegroundColor Green
}

# --- Ket noi Atlas ---
if (-not $fail) {
    Write-Host "  ...   Dang thu ket noi Atlas" -ForegroundColor DarkGray
    Push-Location $root
    $probe = python -c @"
import os, sys
from dotenv import load_dotenv
from pymongo import MongoClient
load_dotenv()
uri = os.getenv('MONGODB_URI_PROD')
try:
    c = MongoClient(uri, serverSelectionTimeoutMS=8000)
    c.admin.command('ping')
    print('OK')
except Exception as e:
    print('FAIL: ' + str(e)[:120])
    sys.exit(1)
"@ 2>&1
    Pop-Location
    if ($probe -match "^OK") {
        Write-Host "  OK    Atlas ket noi duoc" -ForegroundColor Green
    } else {
        Write-Host "  LOI   Atlas: $probe" -ForegroundColor Red
        $fail = $true
    }
}

# --- Ollama ---
$ollama = netstat -ano | Select-String ":11434.*LISTENING"
if ($ollama) {
    Write-Host "  OK    Ollama dang chay tren 11434" -ForegroundColor Green
    $public = netstat -ano | Select-String "0.0.0.0:11434.*LISTENING"
    if ($public) {
        Write-Host "  CANH BAO  Ollama dang bind 0.0.0.0 — bi lo ra mang!" -ForegroundColor Red
        Write-Host "            Dat OLLAMA_HOST=127.0.0.1:11434 roi khoi dong lai." -ForegroundColor Red
        $fail = $true
    }
} else {
    Write-Host "  THIEU Ollama chua chay" -ForegroundColor Yellow
    $ollamaEnv = @{
        OLLAMA_MODELS = $OllamaModelsDir
        OLLAMA_HOST   = "127.0.0.1:11434"
        PATH          = $env:PATH
    }
    Start-Process -FilePath "ollama" -ArgumentList "serve" -WindowStyle Hidden -Environment $ollamaEnv
    Start-Sleep -Seconds 4
}

# --- cloudflared neu dung -Tunnel ---
if ($Tunnel) {
    $cf = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cf) {
        Write-Host "  OK    cloudflared da cai" -ForegroundColor Green
    } else {
        Write-Host "  LOI   Chua cai cloudflared. Chay: winget install Cloudflare.cloudflared" -ForegroundColor Red
        $fail = $true
    }
}

if ($fail) {
    Write-Host ""
    Write-Host "Dung lai — sua cac loi tren truoc." -ForegroundColor Red
    exit 1
}

if ($CheckOnly) {
    Write-Host ""
    Write-Host "Tat ca dieu kien dat. Chay lai khong co -CheckOnly de khoi dong." -ForegroundColor Green
    exit 0
}

# --- Build frontend ---
Write-Host ""
Write-Host "=== Build frontend ===" -ForegroundColor Cyan

foreach ($app in @("admin-web", "sales-web")) {
    $path = Join-Path $root "frontend\$app"
    if (Test-Path $path) {
        Write-Host "  ...   Building $app" -ForegroundColor DarkGray
        Push-Location $path
        npm run build 2>&1 | Select-Object -Last 3
        Pop-Location
        if (Test-Path (Join-Path $path "dist")) {
            Write-Host "  OK    $app -> dist/" -ForegroundColor Green
        } else {
            Write-Host "  LOI   $app build that bai" -ForegroundColor Red
        }
    }
}

# --- Backend prod ---
$backendEnv = @{
    PATH            = $env:PATH
    ENV             = "prod"
    OLLAMA_MODELS   = $OllamaModelsDir
    OLLAMA_HOST     = "127.0.0.1:11434"
    OLLAMA_BASE_URL = "http://127.0.0.1:11434"
    OLLAMA_MODEL    = "llama3.1:8b"
    OLLAMA_NUM_CTX  = "16384"
    OLLAMA_KEEP_ALIVE = "-1"
}
Write-Host ""
Write-Host "=== Khoi dong ===" -ForegroundColor Cyan

Start-Process powershell -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$root\backend'; " +
    "`$env:ENV='prod'; " +
    "Write-Host 'BACKEND PROD  http://127.0.0.1:8000  (Atlas)' -ForegroundColor Yellow; " +
    "python -m uvicorn app.main:app --port 8000"
) -Environment $backendEnv
Write-Host "  + Backend prod   http://127.0.0.1:8000" -ForegroundColor Green
Start-Sleep -Seconds 4

# --- Serve frontend da build ---
Start-Process powershell -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$root\frontend\admin-web'; " +
    "Write-Host 'ADMIN (build)  http://localhost:4174' -ForegroundColor Yellow; " +
    "npm run preview -- --port 4174"
)
Write-Host "  + Admin preview  http://localhost:4174" -ForegroundColor Green

Start-Process powershell -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$root\frontend\sales-web'; " +
    "Write-Host 'SALES (build)  http://localhost:4173' -ForegroundColor Yellow; " +
    "npm run preview -- --port 4173"
)
Write-Host "  + Sales preview  http://localhost:4173" -ForegroundColor Green

# --- Tunnel ---
if ($Tunnel) {
    # Tunnel URL needs to be discoverable to whoever rebuilds the
    # frontend (VITE_API_BASE_URL), so we capture it from the
    # cloudflared log and persist it to results/current_tunnel_url.txt
    # AND echo it to the user's stdout.
    $resultsDir = Join-Path $root "results"
    if (-not (Test-Path $resultsDir)) {
        New-Item -ItemType Directory -Path $resultsDir | Out-Null
    }
    $tunnelUrlFile = Join-Path $resultsDir "current_tunnel_url.txt"

    Write-Host "  ...   Dang khoi dong cloudflared va cho URL..." -ForegroundColor DarkGray
    # cloudflared in `--url` mode prints the *.trycloudflare.com URL to
    # stderr/stdout. Run it in the foreground with -Wait so we can
    # grep the URL line, then detach into a background window.
    $tunnelLog = Join-Path $env:TEMP "cloudflared_t54_$([guid]::NewGuid()).log"
    $proc = Start-Process powershell -ArgumentList @(
        "-NoExit", "-Command",
        "cloudflared tunnel --url http://127.0.0.1:8000 2>&1 | Tee-Object -FilePath '$tunnelLog'"
    ) -PassThru
    # Poll up to ~30 s for the URL line.
    $tunnelUrl = $null
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Path $tunnelLog) {
            $match = Select-String -Path $tunnelLog -Pattern "https://[a-zA-Z0-9-]+\.trycloudflare\.com" -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($match) {
                $tunnelUrl = $match.Matches[0].Value
                break
            }
        }
    }
    if ($tunnelUrl) {
        Set-Content -Path $tunnelUrlFile -Value $tunnelUrl -Encoding UTF8
        Write-Host ""
        Write-Host "  TUNNEL URL: $tunnelUrl" -ForegroundColor Cyan
        Write-Host "  (da ghi vao $tunnelUrlFile)" -ForegroundColor DarkGray
        Write-Host ""
        Write-Host "  Dat URL nay vao VITE_API_BASE_URL roi build lai frontend." -ForegroundColor DarkGray
    } else {
        Write-Host "  CANH BAO: Khong lay duoc URL tu cloudflared sau 30 s." -ForegroundColor Yellow
        Write-Host "            Xem cua so cloudflared hoac file $tunnelLog." -ForegroundColor Yellow
    }
    Write-Host ""
    Write-Host "  + Tunnel         xem URL trong cua so cloudflared" -ForegroundColor Green
}

Write-Host ""
Write-Host "Dang chay o che do PROD. Du lieu ghi len Atlas." -ForegroundColor Yellow
Write-Host "Kiem tra:  curl http://127.0.0.1:8000/healthz" -ForegroundColor DarkGray
Write-Host ""
