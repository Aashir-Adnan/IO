<#
  stage.ps1 - lay out the files the Windows installer ships, then (optionally)
  compile it with Inno Setup.

    powershell -ExecutionPolicy Bypass -File packaging\windows\stage.ps1 -Version 0.1.0
    ... -Compile            also run ISCC -> dist\IO-<ver>-windows-x64-setup.exe

  Ships IO's source (packaging\payload.txt), a pinned uv.exe, setup-deps.ps1
  and release.json. Python and the packages are NOT bundled: setup-deps.ps1
  runs `uv sync --frozen` against uv.lock on the user's machine.
#>
param(
  [Parameter(Mandatory = $true)][string]$Version,
  [string]$Stage = "build\windows\stage",
  [string]$OutDir = "dist",
  [string]$UvExe = "",
  [string]$ManifestUrl = "https://github.com/Aashir-Adnan/IO/releases/latest/download/latest.json",
  [switch]$Compile
)
$ErrorActionPreference = "Stop"
$Version = $Version.TrimStart("v")
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root
if ($env:IO_MANIFEST_URL) { $ManifestUrl = $env:IO_MANIFEST_URL }
if (-not $UvExe) { $UvExe = (Get-Command uv).Source }

if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
New-Item -ItemType Directory -Force (Join-Path $Stage "bin") | Out-Null

$paths = Get-Content "packaging\payload.txt" | Where-Object { $_ -and -not $_.Trim().StartsWith("#") }
$files = git ls-files --cached --others --exclude-standard -- @paths
foreach ($f in $files) {
  if (-not (Test-Path $f -PathType Leaf)) { continue }
  $dest = Join-Path $Stage $f
  New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
  Copy-Item $f $dest
}
if (Test-Path LICENSE) { Copy-Item LICENSE $Stage }

# icon (git-ignored, generated from assets\io-logo.png)
if (-not (Test-Path "assets\io.ico")) { uv run --quiet --no-project --with pillow python scripts\make_icon.py | Out-Null }
Copy-Item "assets\io.ico", "assets\io-512.png" (Join-Path $Stage "assets")

# The signed phone APK + checksum record (IO serves it to the user's own phone
# behind the pairing code). No APK: warns and ships without; tag builds set
# IO_REQUIRE_PHONE_APK=1. See packaging\stage_phone_apk.py.
& $UvExe run --quiet --no-project python packaging\stage_phone_apk.py (Join-Path $Stage "phone-app") --version $Version
if ($LASTEXITCODE -ne 0) { throw "stage_phone_apk failed ($LASTEXITCODE)" }

Copy-Item $UvExe (Join-Path $Stage "bin\uv.exe")
Copy-Item "packaging\windows\setup-deps.ps1" $Stage
$uvVersion = ((& $UvExe --version) -split " ")[1]
@"
{"version": "$Version", "platform": "windows-x64", "manifest_url": "$ManifestUrl", "uv": "$uvVersion"}
"@ | Set-Content -Encoding ascii (Join-Path $Stage "release.json")
Write-Host "staged $Stage ($((Get-ChildItem -Recurse $Stage | Measure-Object -Sum Length).Sum / 1MB) MB)"

if ($Compile) {
  $iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
  if (-not $iscc) { $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
  if (-not (Test-Path $iscc)) { throw "Inno Setup 6 (ISCC.exe) not found - install it: choco install innosetup" }
  New-Item -ItemType Directory -Force $OutDir | Out-Null
  & $iscc "/DAppVersion=$Version" "/DStageDir=$((Resolve-Path $Stage).Path)" `
          "/DOutDir=$((Resolve-Path $OutDir).Path)" "packaging\windows\io.iss"
  if ($LASTEXITCODE -ne 0) { throw "ISCC failed ($LASTEXITCODE)" }
}
