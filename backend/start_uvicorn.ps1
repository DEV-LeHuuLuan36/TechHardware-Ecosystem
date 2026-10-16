Set-Location D:\DoAn\TechHardware-Ecosystem\backend
$env:PYTHONIOENCODING = "utf-8"
$proc = Start-Process -FilePath ".\venv\Scripts\python.exe" -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000" -RedirectStandardOutput "uvicorn.out.log" -RedirectStandardError "uvicorn.err.log" -PassThru -NoNewWindow
Write-Host "started pid $($proc.Id)"
