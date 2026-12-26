$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path '.venv/Scripts/python.exe')) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Python 가상 환경 생성 실패' }
}
& ./.venv/Scripts/python.exe -c "import flask, PIL, websocket" 2>$null
if ($LASTEXITCODE -ne 0) {
    & ./.venv/Scripts/python.exe -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw '패키지 설치 실패. 네트워크와 Python 설치를 확인하세요.' }
}
Write-Host 'Open http://127.0.0.1:5000 (Ctrl+C to stop)'
& ./.venv/Scripts/python.exe app.py
