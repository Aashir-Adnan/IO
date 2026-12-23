<#
  setup-deps.ps1 - IO's dependency step, run by the Windows installer in a
  visible console after the files are copied (and by updates, with -Update).

    1. Python 3.12 + IO's locked packages      (uv sync --frozen)
    2. Docker Desktop: check; install via winget only after a yes
    3. IO's database image                      (docker compose pull db)
    4. Ollama: check; download + run its installer only after a yes
    5. the local model                          (ollama pull)
    6. memory-search model + voice              (optional)

  Each step says what it downloads, from where and how big, before it runs.
  Exit code 0 = IO can start (the Python environment is ready); third-party
  steps that are skipped or fail are reported, not fatal.

  -Update: (used by "Update & restart") snapshot the database, uv sync, write
  install.json. No prompts, no third-party installs.
#>
param(
  [Parameter(Mandatory = $true)][string]$AppDir,
  [switch]$InstallDocker,
  [switch]$InstallOllama,
  [switch]$PullModel,
  [switch]$Extras,
  [switch]$Update
)
$ErrorActionPreference = "Continue"
$Host.UI.RawUI.WindowTitle = "IO setup"
Set-Location $AppDir
$IoData = Join-Path $HOME ".local\share\io"
New-Item -ItemType Directory -Force $IoData | Out-Null
$Log = Join-Path $IoData "setup.log"
Start-Transcript -Path $Log -Append | Out-Null

function Step($t) { Write-Host ""; Write-Host "== $t ==" -ForegroundColor Magenta }
function Info($t) { Write-Host "> $t" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "OK  $t" -ForegroundColor Green }
function Warn($t) { Write-Host "!!  $t" -ForegroundColor Yellow }
function Ask($q) {
  if ($Update) { return $false }
  $a = Read-Host "$q [Y/n]"
  return (-not $a) -or ($a -match '^[Yy]')
}

$release = Get-Content (Join-Path $AppDir "release.json") -Raw | ConvertFrom-Json
$Version = $release.version
$Compose = Join-Path $AppDir "docker-compose.yml"
$Uv = Join-Path $AppDir "bin\uv.exe"
$Py = Join-Path $AppDir ".venv\Scripts\python.exe"
$IoExe = Join-Path $AppDir ".venv\Scripts\io.exe"

function DockerUsable { docker info *> $null; return $LASTEXITCODE -eq 0 }
function HasCmd($n) { return [bool](Get-Command $n -ErrorAction SilentlyContinue) }
function OllamaUp {
  try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:11434/api/version).StatusCode -eq 200 } catch { $false }
}

Write-Host "IO $Version setup" -ForegroundColor White
Write-Host "Install folder: $AppDir"
Write-Host "Log: $Log"

# IO must not be running: uv can't replace files a running Python holds.
for ($i = 0; $i -lt 60; $i++) {
  try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 http://127.0.0.1:8765/health *> $null; $running = $true } catch { $running = $false }
  if (-not $running) { break }
  if ($i -eq 0) { Warn "IO is running - close its window to continue." }
  Start-Sleep 2
}

# -- update: snapshot first --------------------------------------------------
if ($Update -and (HasCmd docker) -and (DockerUsable)) {
  $old = ""
  try { $old = (Get-Content (Join-Path $AppDir "install.json") -Raw | ConvertFrom-Json).version } catch { }
  $backups = Join-Path $IoData "backups"
  New-Item -ItemType Directory -Force $backups | Out-Null
  $dump = Join-Path $backups "pre-update-$old.sql"
  cmd /c "docker compose -p io -f `"$Compose`" exec -T db pg_dump -U io io > `"$dump`" 2>nul"
  if ($LASTEXITCODE -eq 0 -and (Test-Path $dump) -and (Get-Item $dump).Length -gt 100) {
    Ok "database snapshot: $dump"
    Get-ChildItem $backups -Filter "pre-update-*.sql" | Sort-Object LastWriteTime -Descending |
      Select-Object -Skip 3 | Remove-Item -Force
  } else { Remove-Item -Force -ErrorAction SilentlyContinue $dump; Warn "no database snapshot (is the IO database running?)" }
}

# -- 1. python ---------------------------------------------------------------
Step "1. Python + IO's packages"
Info "uv downloads Python 3.12 (~30 MB, github.com) into $AppDir\python"
Info "and IO's locked packages (~200 MB, pypi.org) into $AppDir\.venv. A few minutes."
$env:UV_PYTHON_INSTALL_DIR = Join-Path $AppDir "python"
$env:UV_PYTHON_PREFERENCE = "only-managed"
$env:UV_PROJECT_ENVIRONMENT = Join-Path $AppDir ".venv"
& $Uv sync --frozen --no-dev --python 3.12 --project $AppDir
if ($LASTEXITCODE -ne 0) {
  Warn "Installing the Python environment failed (exit $LASTEXITCODE). Check your connection and run setup again."
  Stop-Transcript | Out-Null
  if (-not $Update) { Read-Host "Press Enter to close" }
  exit 1
}
Ok "Python environment ready"

@"
{"kind": "release", "version": "$Version", "platform": "windows-x64", "manifest_url": "$($release.manifest_url)", "installed_at": "$((Get-Date).ToUniversalTime().ToString('s'))Z"}
"@ | Set-Content -Encoding ascii (Join-Path $AppDir "install.json")

$local = Join-Path $AppDir "config.local.toml"
if (-not (Test-Path $local)) {
  $lines = @("# Your settings. IO's defaults are in config.toml (replaced on update);",
             "# anything here wins. The Account panel in IO edits this file.")
  if (-not (HasCmd nvidia-smi)) {
    $lines += @("", "[voice]", "# no NVIDIA GPU at install time: batch Whisper (base, ~145 MB)", 'stt_provider = "whisper"')
  }
  $lines | Set-Content -Encoding utf8 $local
}

if ($Update) { Stop-Transcript | Out-Null; exit 0 }

# -- 2-3. docker -------------------------------------------------------------
Step "2. Database (PostgreSQL in Docker Desktop)"
if (-not (HasCmd docker)) {
  Write-Host "IO keeps its memory in PostgreSQL, which runs in Docker Desktop. It isn't installed."
  Write-Host "Docker Desktop: ~600 MB from docker.com. Needs administrator rights (a UAC prompt),"
  Write-Host "WSL 2, and usually a restart. Free for personal use and small businesses."
  if ($InstallDocker -and (HasCmd winget) -and (Ask "Install Docker Desktop now with winget?")) {
    winget install -e --id Docker.DockerDesktop --accept-package-agreements
    if ($LASTEXITCODE -eq 0) { Ok "Docker Desktop installed. Start it (and restart Windows if it asks) before opening IO." }
    else { Warn "winget couldn't install Docker Desktop." }
  } elseif ($InstallDocker -and (Ask "Open the Docker Desktop download page instead?")) {
    Start-Process "https://www.docker.com/products/docker-desktop/"
  } else {
    Warn "Skipped. IO needs Docker Desktop running to store anything."
  }
} elseif (-not (DockerUsable)) {
  Warn "Docker Desktop is installed but not running. Start it; IO starts its database container itself."
} else {
  Info "pulling IO's database image pgvector/pgvector:pg16 (~250 MB, Docker Hub)"
  docker compose -p io -f $Compose pull db
  if ($LASTEXITCODE -eq 0) { Ok "database image ready" } else { Warn "couldn't pull it now; IO pulls it on first launch" }
}

# -- 4-5. ollama -------------------------------------------------------------
Step "3. Local AI model (Ollama)"
$ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
if (-not $ollama) {
  $cand = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
  if (Test-Path $cand) { $ollama = $cand }
}
if (-not $ollama) {
  Write-Host "IO's local model runs in Ollama, which isn't installed (~1 GB from ollama.com)."
  if ($InstallOllama -and (Ask "Download https://ollama.com/download/OllamaSetup.exe and run its installer?")) {
    $setup = Join-Path $env:TEMP "OllamaSetup.exe"
    Info "downloading OllamaSetup.exe from ollama.com"
    $ProgressPreference = "SilentlyContinue"   # the progress bar makes IWR very slow on PS 5.1
    try {
      Invoke-WebRequest -UseBasicParsing https://ollama.com/download/OllamaSetup.exe -OutFile $setup
      Info "running the Ollama installer ($([math]::Round((Get-Item $setup).Length / 1MB)) MB)"
      Start-Process -Wait $setup
      $cand = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
      if (Test-Path $cand) { $ollama = $cand; Ok "Ollama installed" }
    } catch { Warn "Ollama download failed: $_" }
    Remove-Item -Force -ErrorAction SilentlyContinue $setup
  } else {
    Warn "Skipped. Install Ollama later (https://ollama.com/download) or choose the Anthropic backend in IO's Account panel."
  }
}
$model = "qwen3:4b-instruct-2507-q4_K_M"
try {
  $model = (& $Py -c "from io_assistant.config import PROFILE_DEFAULTS as P; print(P['light']['instruct_model'])").Trim()
} catch { }
if ($ollama -and $PullModel) {
  if (-not (OllamaUp)) {
    $env:OLLAMA_MAX_LOADED_MODELS = "1"; $env:OLLAMA_NUM_PARALLEL = "1"
    Start-Process -WindowStyle Hidden $ollama -ArgumentList "serve"
    for ($i = 0; $i -lt 30 -and -not (OllamaUp); $i++) { Start-Sleep -Milliseconds 500 }
  }
  $have = (& $ollama list 2>$null) -match [regex]::Escape($model)
  if ($have) { Ok "model $model already downloaded" }
  else {
    Info "downloading $model (2.5 GB, ollama.com)"
    & $ollama pull $model
    if ($LASTEXITCODE -eq 0) { Ok "model ready" } else { Warn "model download failed; later run: ollama pull $model" }
  }
} elseif ($ollama) {
  Info "model not downloaded now; IO needs it before it can answer: ollama pull $model"
}

# -- 6. extras ---------------------------------------------------------------
if ($Extras) {
  Step "4. Memory search and voice"
  Info "memory-search model nomic-embed-text v1.5 (~520 MB, huggingface.co)"
  & $IoExe doctor --fetch-embedder *> $null
  if (Test-Path (Join-Path $IoData "models")) { Ok "memory-search model ready" } else { Warn "download failed; IO retries on first use" }
  Info "IO's voice, Kokoro (~327 MB, huggingface.co)"
  & $IoExe doctor --fetch-voice *> $null
  if (Test-Path (Join-Path $IoData "kokoro\model.onnx")) { Ok "voice ready" } else { Warn "voice download failed; Settings -> Voice has a Download button" }
  Info "the small speech check for Hey IO (~78 MB, huggingface.co)"
  & $IoExe doctor --fetch-wake *> $null
  if (Test-Path (Join-Path $IoData "models\wake\faster-whisper-tiny.en\model.bin")) { Ok "Hey IO ready" } else { Warn "download failed; IO offers it again when it opens" }
}

Step "Done"
Ok "IO $Version is set up. Open it from the Start menu."
Stop-Transcript | Out-Null
Read-Host "Press Enter to close this window"
exit 0
