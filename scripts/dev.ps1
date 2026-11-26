# Arranca el backend (puerto 8000) y el frontend (puerto 5173) en dos ventanas.
$raiz = Split-Path -Parent $PSScriptRoot
$python = Join-Path $raiz 'backend\.venv\Scripts\python.exe'

Start-Process powershell -ArgumentList '-NoExit', '-Command', "Set-Location '$raiz\backend'; & '$python' -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"
Start-Process powershell -ArgumentList '-NoExit', '-Command', "Set-Location '$raiz\frontend'; npm run dev"

Write-Host 'Backend: http://127.0.0.1:8000/docs'
Write-Host 'Frontend: http://localhost:5173'
