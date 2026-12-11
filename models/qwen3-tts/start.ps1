$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
& "$PSScriptRoot\.venv-stream\Scripts\python.exe" -m uvicorn service:app --host 127.0.0.1 --port 8008 --workers 1
