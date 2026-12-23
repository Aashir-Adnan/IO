#!/usr/bin/env bash
# IO setup wizard for Linux. Normally started by IO-<version>-linux-x86_64.run;
# from an unpacked tarball run ./install.sh.
#
# Installs for the current user only:
#   app       ~/.local/share/io-app            (--prefix to change)
#   launcher  ~/.local/bin/io-desktop, ~/.local/bin/io-uninstall
#   menu      ~/.local/share/applications/io.desktop
#   data      ~/.local/share/io  (models, backups; the database is the Docker
#             volume "io_pgdata")
#
# Every download is named with its source and size before it starts, and
# third-party software (Docker, Ollama) is only installed after you say yes.
#
# Options:
#   --prefix DIR     install folder
#   --yes            unattended: accept IO's own steps, but install NO
#                    third-party software unless --install-deps is also given
#   --install-deps   with --yes: also install Docker / Ollama if missing
#   --skip-deps      only the app + Python environment (no Docker/Ollama/models)
#   --no-launch      don't offer to start IO at the end
#   --plain          plain prompts instead of whiptail dialogs
#   --update         apply an update in place (used by IO's "Update & restart")
#   --wait-pid PID   (update) wait for this process to exit first
set -uo pipefail

FROM="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}
PREFIX="$DATA_HOME/io-app"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/512x512/apps"
IO_DATA="$HOME/.local/share/io"
YES=0 INSTALL_DEPS=0 SKIP_DEPS=0 NO_LAUNCH=0 PLAIN=0 UPDATE=0 WAIT_PID=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --from) FROM=$2; shift ;;
    --prefix) PREFIX=$2; shift ;;
    --yes|-y) YES=1 ;;
    --install-deps) INSTALL_DEPS=1 ;;
    --skip-deps) SKIP_DEPS=1 ;;
    --no-launch) NO_LAUNCH=1 ;;
    --plain) PLAIN=1 ;;
    --update) UPDATE=1 ;;
    --wait-pid) WAIT_PID=$2; shift ;;
    -h|--help) sed -n '2,27p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1 (try --help)"; exit 2 ;;
  esac
  shift
done
PREFIX=$(realpath -m "$PREFIX")

VERSION=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$FROM/release.json" | head -1)
MANIFEST_URL=$(sed -n 's/.*"manifest_url": *"\([^"]*\)".*/\1/p' "$FROM/release.json" | head -1)
[[ -n "$VERSION" ]] || { echo "release.json missing — run this from an IO release"; exit 1; }

# ── output helpers ──────────────────────────────────────────────────────────
c()    { [[ -t 1 ]] && printf '\033[%sm' "$1"; }
step() { printf '\n%s== %s ==%s\n' "$(c '1;35')" "$*" "$(c 0)"; }
info() { printf '%s>%s %s\n' "$(c 36)" "$(c 0)" "$*"; }
ok()   { printf '%sOK%s  %s\n' "$(c 32)" "$(c 0)" "$*"; }
warn() { printf '%s!!%s  %s\n' "$(c 33)" "$(c 0)" "$*"; }
die()  { printf '%sERR%s %s\n' "$(c 31)" "$(c 0)" "$*"; exit 1; }

HAVE_TTY=0; { : </dev/tty; } 2>/dev/null && HAVE_TTY=1
UI=plain
[[ $PLAIN == 0 && $YES == 0 && $HAVE_TTY == 1 ]] && command -v whiptail >/dev/null && UI=whiptail

_box_h() { local n; n=$(printf '%s\n' "$1" | wc -l); echo $((n + 8 > 24 ? 24 : n + 8)); }

# show TITLE TEXT — a message the user acknowledges
show() {
  if [[ $YES == 1 ]]; then printf '\n%s\n%s\n' "$1" "$2"; return; fi
  if [[ $UI == whiptail ]]; then
    whiptail --title "IO setup — $1" --scrolltext --msgbox "$2" "$(_box_h "$2")" 78 </dev/tty
  else
    printf '\n%s%s%s\n%s\n' "$(c 1)" "$1" "$(c 0)" "$2"
    read -r -p "Press Enter to continue " _ </dev/tty
  fi
}

# ask TITLE TEXT [default y|n] — 0 = yes
ask() {
  local def=${3:-y}
  if [[ $YES == 1 ]]; then [[ $def == y ]]; return; fi
  if [[ $UI == whiptail ]]; then
    local extra=(); [[ $def == n ]] && extra=(--defaultno)
    whiptail --title "IO setup — $1" "${extra[@]}" --yesno "$2" "$(_box_h "$2")" 78 </dev/tty
    return
  fi
  local a hint="[Y/n]"; [[ $def == n ]] && hint="[y/N]"
  printf '\n%s%s%s\n%s\n' "$(c 1)" "$1" "$(c 0)" "$2"
  read -r -p "$hint " a </dev/tty
  a=${a:-$def}; [[ $a =~ ^[Yy] ]]
}

# third-party installs need an explicit yes, even with --yes (unless --install-deps)
ask_third_party() {
  if [[ $YES == 1 ]]; then [[ $INSTALL_DEPS == 1 ]]; return; fi
  ask "$1" "$2" "${3:-y}"
}

run_sudo() { info "sudo $*"; sudo "$@"; }

# ── system facts ────────────────────────────────────────────────────────────
mem_gb()  { awk '/MemTotal/ { printf "%d", $2 / 1048576 + 0.5 }' /proc/meminfo; }
disk_gb() { local d=$1; while [[ ! -d $d ]]; do d=$(dirname "$d"); done; df -Pk "$d" | awk 'NR==2 { printf "%d", $4 / 1048576 }'; }
gpu_name() {
  if command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1; then
    nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null | head -1
  elif command -v lspci >/dev/null; then
    lspci 2>/dev/null | grep -iE 'vga|3d' | grep -i nvidia | head -1 | sed 's/.*: //'
  fi
}
distro() { ( . /etc/os-release 2>/dev/null; echo "${ID:-unknown} ${ID_LIKE:-}" ); }
is_distro() { [[ " $(distro) " == *" $1 "* ]]; }

docker_usable() { docker info >/dev/null 2>&1; }
ollama_up() { curl -s -o /dev/null --max-time 2 http://127.0.0.1:11434/api/version; }
has_unit() { systemctl list-unit-files "$1" 2>/dev/null | grep -q "^$1"; }

# ── update mode ─────────────────────────────────────────────────────────────
uv_env() {
  export UV_PYTHON_INSTALL_DIR="$PREFIX/python" UV_PYTHON_PREFERENCE=only-managed \
         UV_PROJECT_ENVIRONMENT="$PREFIX/.venv"
}
uv_sync() { uv_env; "$PREFIX/bin/uv" sync --frozen --no-dev --python 3.12 --project "$PREFIX"; }

# Replace the app files from $FROM, keeping .venv, python/, config.local.toml,
# .env and install.json. Old files go to .rollback until the update succeeds.
copy_app() {
  mkdir -p "$PREFIX"
  rm -rf "$PREFIX/.rollback"; mkdir -p "$PREFIX/.rollback"
  local e
  for e in $(ls -A "$FROM"); do
    [[ -e "$PREFIX/$e" ]] && mv "$PREFIX/$e" "$PREFIX/.rollback/$e"
    cp -a "$FROM/$e" "$PREFIX/$e"
  done
}
rollback_app() {
  local e
  [[ -d "$PREFIX/.rollback" ]] || return 0
  for e in $(ls -A "$FROM"); do
    rm -rf "${PREFIX:?}/$e"
    [[ -e "$PREFIX/.rollback/$e" ]] && mv "$PREFIX/.rollback/$e" "$PREFIX/$e"
  done
  rm -rf "$PREFIX/.rollback"
}

write_install_json() {
  cat >"$PREFIX/install.json" <<EOF
{"kind": "release", "version": "$VERSION", "platform": "linux-x86_64",
 "manifest_url": "$MANIFEST_URL", "installed_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"}
EOF
}

compose() { docker compose -p io -f "$PREFIX/docker-compose.yml" "$@"; }

# The database name IO is configured for (config.toml + config.local.toml).
db_name() {
  ( cd "$PREFIX" && .venv/bin/python -c "from urllib.parse import urlparse
from io_assistant.config import load_config
print(urlparse(load_config().database_url).path.lstrip('/') or 'io')" 2>/dev/null ) || echo io
}

snapshot_db() {
  local old=$1 dir="$IO_DATA/backups" db
  mkdir -p "$dir"
  docker_usable || { warn "Docker isn't reachable — no database snapshot taken"; return 1; }
  # exec reaches the running container; only start it (up) if it's down
  if ! compose exec -T db pg_isready -U io >/dev/null 2>&1; then
    compose up -d db >/dev/null 2>&1
    for _ in $(seq 60); do compose exec -T db pg_isready -U io >/dev/null 2>&1 && break; sleep 1; done
  fi
  db=$(db_name)
  local f="$dir/pre-update-$old.sql"
  compose exec -T db pg_dump -U io "$db" >"$f" 2>/dev/null && [[ $(stat -c %s "$f") -gt 100 ]] \
    || { rm -f "$f"; return 1; }
  ls -1t "$dir"/pre-update-*.sql 2>/dev/null | tail -n +4 | xargs -r rm -f
  ok "database snapshot ($db): $f"
}

relaunch() {
  [[ $NO_LAUNCH == 1 ]] && return 0
  setsid -f "$BIN_DIR/io-desktop" >/dev/null 2>&1 </dev/null || true
}

do_update() {
  mkdir -p "$IO_DATA"
  exec >>"$IO_DATA/update.log" 2>&1
  echo "--- $(date -u +%FT%TZ) update to $VERSION in $PREFIX"
  if [[ -n "$WAIT_PID" ]]; then
    for _ in $(seq 120); do kill -0 "$WAIT_PID" 2>/dev/null || break; sleep 0.5; done
  fi
  local old; old=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$PREFIX/install.json" 2>/dev/null | head -1)
  if ! snapshot_db "${old:-unknown}"; then
    warn "update aborted: couldn't snapshot the database"; relaunch; exit 1
  fi
  copy_app
  if ! uv_sync; then
    warn "uv sync failed — restoring $old"; rollback_app; uv_sync; relaunch; exit 1
  fi
  rm -rf "$PREFIX/.rollback"
  write_install_json
  install_launcher >/dev/null
  ok "updated ${old:-?} -> $VERSION (migrations run on launch)"
  relaunch
  exit 0
}

# ── desktop integration ─────────────────────────────────────────────────────
install_launcher() {
  mkdir -p "$BIN_DIR" "$APPS_DIR" "$ICON_DIR" "$IO_DATA"
  cp "$PREFIX/assets/io-512.png" "$ICON_DIR/io-assistant.png"
  cat >"$BIN_DIR/io-desktop" <<EOF
#!/bin/sh
# IO desktop launcher (written by the IO installer, $VERSION).
# Starts the database container if needed, migrates, opens the window; a
# second launch brings the running window to the front.
cd "$PREFIX" || exit 1
mkdir -p "$IO_DATA"
exec "$PREFIX/.venv/bin/python" -m io_assistant.app_entry >>"$IO_DATA/desktop.log" 2>&1
EOF
  chmod 755 "$BIN_DIR/io-desktop"
  ln -sf "$PREFIX/uninstall.sh" "$BIN_DIR/io-uninstall"
  cat >"$APPS_DIR/io.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=IO
GenericName=Personal assistant
Comment=Local-first personal assistant
Exec=$BIN_DIR/io-desktop
Icon=io-assistant
Terminal=false
Categories=Utility;
StartupWMClass=io
EOF
  command -v update-desktop-database >/dev/null && update-desktop-database "$APPS_DIR" >/dev/null 2>&1
  command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q "$DATA_HOME/icons/hicolor" >/dev/null 2>&1
  ok "launcher: $BIN_DIR/io-desktop, app menu: IO"
}

# ── the wizard ──────────────────────────────────────────────────────────────
[[ $UPDATE == 1 ]] && do_update

# Started from a file manager with no terminal: open one (best effort).
if [[ $HAVE_TTY == 0 && $YES == 0 ]]; then
  for t in x-terminal-emulator kgx gnome-terminal konsole xfce4-terminal kitty alacritty foot wezterm xterm; do
    command -v "$t" >/dev/null || continue
    args=(--from "$FROM" --prefix "$PREFIX"); [[ $PLAIN == 1 ]] && args+=(--plain)
    case $t in
      gnome-terminal|kgx) exec "$t" --wait -- bash "$FROM/install.sh" "${args[@]}" ;;
      *) exec "$t" -e bash "$FROM/install.sh" "${args[@]}" ;;
    esac
  done
  echo "Run this installer from a terminal: sh IO-$VERSION-linux-x86_64.run"; exit 1
fi

[[ $(uname -m) == x86_64 ]] || die "this build is for x86_64; you have $(uname -m)"

MEM=$(mem_gb); DISK=$(disk_gb "$PREFIX"); GPU=$(gpu_name)
MODEL=$(sed -n 's/.*"light": *{"instruct_model": *"\([^"]*\)".*/\1/p' "$FROM/io_assistant/config.py" | head -1)
MODEL=${MODEL:-qwen3:4b-instruct-2507-q4_K_M}
REINSTALL=""; [[ -f "$PREFIX/install.json" ]] && REINSTALL=" (an existing install is there; your settings are kept)"

show "Welcome" "This installs IO $VERSION, a private assistant that runs on this computer.

Where things go (only for you, no admin rights):
  app       $PREFIX$REINSTALL
  launcher  $BIN_DIR/io-desktop + \"IO\" in your app menu
  data      $IO_DATA and a Docker volume \"io_pgdata\"

What setup downloads (each step asks or tells you first):
  Python 3.12              ~30 MB   github.com (astral-sh/python-build-standalone)
  IO's Python packages    ~470 MB   pypi.org
  Database image          ~250 MB   Docker Hub (pgvector/pgvector:pg16)
  Docker (if missing)     your distro's packages (asks first)
  Ollama (if missing)     ollama.com or your distro (asks first)
  Local AI model           2.5 GB   ollama.com ($MODEL, asks first)
  Memory-search model     ~520 MB   huggingface.co (asks first)
  Voice (Kokoro)          ~327 MB   huggingface.co (asks first)
  "Hey IO" speech check    ~78 MB   huggingface.co (asks first)

Total: about 4.8 GB of downloads, ~7.5 GB on disk."

GPU_TXT=${GPU:-"none found (IO runs on the CPU; replies are slower)"}
WARN=""
(( MEM < 8 )) && WARN+="
!! Under 8 GB RAM: the local model will struggle. Consider the Anthropic backend."
(( DISK < 10 )) && WARN+="
!! Under 10 GB free in your home folder; setup needs about 7 GB."
show "Your computer" "Memory: ${MEM} GB  (8 GB minimum, 16 GB recommended)
Free disk: ${DISK} GB
NVIDIA GPU: $GPU_TXT
Linux: $(distro)$WARN"

ask "Install" "Install IO into $PREFIX now?" y || { echo "Nothing was installed."; exit 0; }

# 1. app files
step "1. Copying IO into $PREFIX"
copy_app && rm -rf "$PREFIX/.rollback"
if [[ ! -f "$PREFIX/config.local.toml" ]]; then
  {
    echo "# Your settings. IO's defaults are in config.toml (replaced on update);"
    echo "# anything here wins. The Account panel in IO edits this file."
    if [[ -z "$GPU" ]]; then
      echo; echo "[voice]"
      echo "# no NVIDIA GPU at install time: batch Whisper (base, ~145 MB) instead of streaming"
      echo 'stt_provider = "whisper"'
    fi
  } >"$PREFIX/config.local.toml"
fi
ok "app files in place"

# 2. python environment
step "2. Python + IO's packages"
info "uv downloads Python 3.12 (~30 MB, github.com) into $PREFIX/python and IO's"
info "locked packages (~470 MB, pypi.org) into $PREFIX/.venv. A few minutes."
uv_sync || die "installing the Python environment failed (see above). Re-run the installer to retry."
ok "Python environment ready"

install_launcher
write_install_json

if [[ $SKIP_DEPS == 1 ]]; then
  ok "skipped Docker, Ollama and models (--skip-deps)"
  echo; ok "IO $VERSION installed."; exit 0
fi

# 3. docker (the database)
step "3. Database (PostgreSQL in Docker)"
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  if is_distro arch; then cmd=(pacman -S --needed --noconfirm docker docker-compose)
  elif is_distro ubuntu; then cmd=(apt-get install -y docker.io docker-compose-v2)
  elif is_distro debian; then cmd=(apt-get install -y docker.io docker-compose)
  elif is_distro fedora; then cmd=(dnf install -y moby-engine docker-compose)
  elif is_distro suse || is_distro opensuse; then cmd=(zypper install -y docker docker-compose)
  else cmd=(); fi
  if [[ ${#cmd[@]} -gt 0 ]] && ask_third_party "Docker" "IO keeps its memory in PostgreSQL, run by Docker. Docker (with Compose) is not installed.

Install it from your distribution's packages now? This runs:
  sudo ${cmd[*]}
  sudo systemctl enable --now docker
  sudo usermod -aG docker $USER
(about 100-200 MB; sudo asks for your password)"; then
    run_sudo "${cmd[@]}" && run_sudo systemctl enable --now docker && run_sudo usermod -aG docker "$USER" \
      && ok "Docker installed" || warn "Docker install failed"
  else
    warn "Docker not installed. IO needs it to store anything: https://docs.docker.com/engine/install/"
  fi
fi
if command -v docker >/dev/null && ! docker_usable; then
  if has_unit docker.service && ! systemctl is-active -q docker; then
    ask_third_party "Docker" "Docker is installed but not running. Start it now and at boot?
  sudo systemctl enable --now docker" && run_sudo systemctl enable --now docker
  fi
  if ! docker_usable && ! id -nG "$USER" | grep -qw docker; then
    ask_third_party "Docker" "Your user isn't in the \"docker\" group, so IO can't talk to Docker. Add it?
  sudo usermod -aG docker $USER
(log out and back in once afterwards)" && run_sudo usermod -aG docker "$USER"
  fi
fi
DOCKER_RUN=(docker)
if ! docker_usable && command -v sg >/dev/null && getent group docker | grep -qw "$USER"; then
  DOCKER_RUN=(sg docker -c)   # the group was just added; this session doesn't have it yet
fi
info "pulling the database image pgvector/pgvector:pg16 (~250 MB, Docker Hub)"
if [[ ${DOCKER_RUN[0]} == sg ]]; then
  sg docker -c "docker compose -p io -f '$PREFIX/docker-compose.yml' pull db" && ok "database image ready" \
    || warn "couldn't pull the image now; IO pulls it on first launch"
elif docker_usable; then
  compose pull db && ok "database image ready" || warn "couldn't pull the image now; IO pulls it on first launch"
else
  warn "Docker isn't usable yet; IO will start the database once it is (log out/in if you were just added to the docker group)"
fi

# 4. ollama (the local model)
step "4. Local AI model (Ollama)"
if ! command -v ollama >/dev/null; then
  if is_distro arch; then
    pkg=ollama; [[ -n "$GPU" ]] && pkg=ollama-cuda
    ocmd="sudo pacman -S --needed $pkg   (Arch package, ~1-2 GB with GPU libraries)"
  else
    ocmd="curl -fsSL https://ollama.com/install.sh | sh   (official script; it uses sudo, ~1.5 GB)"
  fi
  if ask_third_party "Ollama" "IO's local model runs in Ollama, which isn't installed.

Install it now? This runs:
  $ocmd"; then
    if is_distro arch; then run_sudo pacman -S --needed --noconfirm "$pkg"
    else
      tmp=$(mktemp); info "downloading https://ollama.com/install.sh"
      curl -fsSL https://ollama.com/install.sh -o "$tmp" && sh "$tmp"; rm -f "$tmp"
    fi
  else
    warn "Ollama skipped. Install it later (https://ollama.com/download) or pick the Anthropic backend in IO's Account panel."
  fi
fi
if command -v ollama >/dev/null; then
  if ! ollama_up && has_unit ollama.service; then
    ask_third_party "Ollama" "Ollama is installed as a system service but not running. Start it now and at boot?
  sudo systemctl enable --now ollama" && run_sudo systemctl enable --now ollama
    for _ in $(seq 30); do ollama_up && break; sleep 0.5; done
  fi
  started=""
  if ! ollama_up; then
    OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_NUM_PARALLEL=1 ollama serve >/dev/null 2>&1 & started=$!
    for _ in $(seq 30); do ollama_up && break; sleep 0.5; done
  fi
  if ollama list 2>/dev/null | awk '{print $1}' | grep -qx "$MODEL"; then
    ok "model $MODEL already downloaded"
  elif ask "Model" "Download IO's local model now?
  $MODEL  (2.5 GB, from ollama.com)
Without it IO opens but can't answer until you run: ollama pull $MODEL" y; then
    ollama pull "$MODEL" && ok "model ready" || warn "model download failed; run: ollama pull $MODEL"
  fi
  [[ -n "$started" ]] && kill "$started" 2>/dev/null
fi

# 5. optional models
step "5. Memory search and voice"
if ask "Memory search" "Download the memory-search model now? (nomic-embed-text v1.5, ~520 MB, huggingface.co)
Otherwise it downloads the first time IO needs it." y; then
  ( cd "$PREFIX" && "$PREFIX/.venv/bin/io" doctor --fetch-embedder >/dev/null 2>&1 )
  [[ -d "$IO_DATA/models" ]] && ok "memory-search model ready" || warn "download failed; IO retries on first use"
fi
if ask "Voice" "Download IO's speaking voice now? (Kokoro, ~327 MB, huggingface.co)
Otherwise IO answers in text until you press Download voice in Settings -> Voice." y; then
  ( cd "$PREFIX" && "$PREFIX/.venv/bin/io" doctor --fetch-voice >/dev/null 2>&1 )
  [[ -f "$IO_DATA/kokoro/model.onnx" ]] && ok "voice ready" || warn "voice download failed; Settings -> Voice has a Download button"
fi

if ask "Hey IO" "Download the small speech check for the \"Hey IO\" wake word now? (~78 MB, huggingface.co)
Hey IO listens only while IO is open, entirely on this computer, and can be turned off any time.
Otherwise IO offers the download the first time it opens." y; then
  ( cd "$PREFIX" && "$PREFIX/.venv/bin/io" doctor --fetch-wake >/dev/null 2>&1 )
  [[ -f "$IO_DATA/models/wake/faster-whisper-tiny.en/model.bin" ]] && ok "Hey IO ready" || warn "download failed; IO offers it again when it opens"
fi

step "Done"
ok "IO $VERSION is installed. Open \"IO\" from your app menu, or run: io-desktop"
echo "    Uninstall: io-uninstall   ·   Settings: the Account panel in IO, or $PREFIX/config.local.toml"
if [[ $NO_LAUNCH == 0 && $YES == 0 ]] && ask "Done" "IO is installed. Open it now?" y; then
  setsid -f "$BIN_DIR/io-desktop" >/dev/null 2>&1 </dev/null
fi
exit 0
