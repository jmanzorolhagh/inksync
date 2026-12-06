[CmdletBinding()]
param(
    [string] $AdbPath,
    [string] $Serial,
    [switch] $InstallPhone,
    [switch] $Startup,
    [switch] $Scrcpy,
    [switch] $SkipAdb
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$data = Join-Path $env:LOCALAPPDATA 'InkSync'
$venv = Join-Path $root '.venv'
$python = Join-Path $venv 'Scripts/python.exe'
New-Item -ItemType Directory -Path $data -Force | Out-Null
if (-not (Test-Path -LiteralPath $python)) {
    if (-not (Get-Command py.exe -ErrorAction SilentlyContinue)) {
        throw 'Install 64-bit Python 3.13 (or 3.12) and the Python launcher, then retry.'
    }
    py -3.13 -m venv $venv
    if ($LASTEXITCODE) { py -3.12 -m venv $venv }
    if ($LASTEXITCODE) { throw 'Could not create a Python 3.13 or 3.12 environment.' }
}
& $python -m pip install -r (Join-Path $root 'requirements.txt')
if ($LASTEXITCODE) { throw 'Desktop dependency installation failed.' }

$bundledAdb = Join-Path $data 'platform-tools/adb.exe'
if ($AdbPath) {
    $AdbPath = (Resolve-Path -LiteralPath $AdbPath).Path
} elseif (Test-Path -LiteralPath $bundledAdb) {
    $AdbPath = $bundledAdb
} elseif (Get-Command adb.exe -ErrorAction SilentlyContinue) {
    $AdbPath = (Get-Command adb.exe).Source
} elseif (-not $SkipAdb) {
    $zip = Join-Path $data ([System.IO.Path]::GetRandomFileName() + '.zip')
    try {
        Invoke-WebRequest -Uri 'https://dl.google.com/android/repository/platform-tools-latest-windows.zip' -OutFile $zip
        Expand-Archive -LiteralPath $zip -DestinationPath $data -Force
    } finally {
        if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip }
    }
    $AdbPath = $bundledAdb
}

if ($Scrcpy) {
    & $python -m pip install -r (Join-Path $root 'requirements-scrcpy.txt')
    if ($LASTEXITCODE) { throw 'scrcpy decoder installation failed.' }
    $scrcpyPath = Join-Path $data 'scrcpy-server-v3.3.4'
    Invoke-WebRequest -Uri 'https://github.com/Genymobile/scrcpy/releases/download/v3.3.4/scrcpy-server-v3.3.4' -OutFile $scrcpyPath
    Push-Location $root
    try {
        & $python -m inksync configure --scrcpy-server $scrcpyPath
        if ($LASTEXITCODE) { throw 'Could not save scrcpy server path.' }
    } finally { Pop-Location }
}

if ($AdbPath) {
    $argsForConfig = @('configure', '--adb', $AdbPath)
    if ($Serial) { $argsForConfig += @('--serial', $Serial) }
    Push-Location $root
    try {
        & $python -m inksync @argsForConfig
        if ($LASTEXITCODE) { throw 'Could not configure ADB.' }
    } finally { Pop-Location }
}

if ($InstallPhone) {
    if (-not $AdbPath) { throw 'Provide Windows adb.exe with -AdbPath or let the installer download it.' }
    $apk = Join-Path $root 'dist/InkSync-companion.apk'
    if (-not (Test-Path -LiteralPath $apk)) { throw 'Build the APK with Build-Android.ps1 first.' }
    $device = if ($Serial) { @('-s', $Serial) } else { @('-d') }
    & $AdbPath @device install -r $apk
    if ($LASTEXITCODE) { throw 'APK installation failed. Connect and authorize the USB device.' }
}

if ($Startup) {
    $shell = New-Object -ComObject WScript.Shell
    $folder = [Environment]::GetFolderPath('Startup')
    $shortcut = $shell.CreateShortcut((Join-Path $folder 'InkSync.lnk'))
    $shortcut.TargetPath = Join-Path $venv 'Scripts/pythonw.exe'
    $shortcut.Arguments = '-m inksync.app'
    $shortcut.WorkingDirectory = $root
    $shortcut.Description = 'InkSync tray application'
    $shortcut.Save()
}
Write-Host 'InkSync installed. Run .\Launch.ps1 to open the tray.'
