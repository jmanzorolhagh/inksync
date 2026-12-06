[CmdletBinding()]
param([switch] $Offline)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$wrapper = Join-Path $root 'android/gradlew.bat'
$gradleArguments = @('-p', (Join-Path $root 'android'), ':app:assembleDebug')
if ($Offline) { $gradleArguments += '--offline' }
& $wrapper @gradleArguments
if ($LASTEXITCODE) { throw 'APK build failed. Verify JDK 17, ANDROID_HOME, and Android SDK Platform 35.' }
$dist = Join-Path $root 'dist'
New-Item -ItemType Directory -Path $dist -Force | Out-Null
$apk = Join-Path $dist 'InkSync-companion.apk'
Copy-Item -LiteralPath (Join-Path $root 'android/app/build/outputs/apk/debug/app-debug.apk') -Destination $apk -Force
Get-FileHash -LiteralPath $apk -Algorithm SHA256
