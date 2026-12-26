$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error "Python was not found in PATH. Install Python 3.11+ and enable Add python.exe to PATH."
}

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Host "Creating virtual environment .venv ..."
    python -m venv .venv
}

& ".\.venv\Scripts\python.exe" -m pip install -r ".\backend\requirements.txt"

if (-not (Test-Path ".\.env")) {
    Copy-Item ".\.env.example" ".\.env"
    Write-Host "Created .env. Without XAI_API_KEY, the backend runs in Mock Mode."
}

Set-Location ".\backend"
Write-Host "Starting FastAPI: http://127.0.0.1:8765"
& "..\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8765
