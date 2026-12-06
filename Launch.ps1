$ErrorActionPreference = 'Stop'
$pythonw = Join-Path $PSScriptRoot '.venv/Scripts/pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) { throw 'Run Install.ps1 first.' }
Start-Process -FilePath $pythonw -ArgumentList '-m', 'inksync.app' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
