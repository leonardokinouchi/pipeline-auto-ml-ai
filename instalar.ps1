$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao criar ambiente Python' }
}
& '.venv/Scripts/python.exe' -m pip install -r requirements-lock.txt
if ($LASTEXITCODE -ne 0) { throw 'Falha ao instalar dependências' }
& '.venv/Scripts/python.exe' -m conic.cli init
if ($LASTEXITCODE -ne 0) { throw 'Falha ao inicializar bancos' }
