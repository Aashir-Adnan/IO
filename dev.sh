#!/usr/bin/env bash
# dev.sh — the Linux on/off switch for the IO stack (dev.ps1's counterpart).
#
#   ./dev.sh up            the desktop window at once (waiting screen) while
#                          Postgres, Ollama and SearXNG start concurrently
#                          behind it (close the window to stop the service + DB)
#   ./dev.sh serve         same, headless (service in the background)
#   ./dev.sh down [--wipe] stop the service and Postgres (--wipe drops the DB volume)
#   ./dev.sh restart | status | logs | app | listen | doctor
#   ./dev.sh test [args]   run the suite against io_test
#   ./dev.sh install       app-menu entry "IO" + `io-desktop` on PATH
#                          (launch = DB up if needed + window; a second launch
#                          brings the running window to the front)
#   ./dev.sh uninstall     remove those
#
# IO is a desktop app — it never opens in a browser.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PORT=8765
STATE="$ROOT/.io-dev"
PIDFILE="$STATE/serve.pid"
LOG="$STATE/serve.log"
TEST_DB="postgresql+psycopg://io:io@localhost:5432/io_test"
export PATH="$HOME/.local/bin:$PATH"

info() { printf '\033[36m> %s\033[0m\n' "$*"; }
ok()   { printf '\033[32mOK   %s\033[0m\n' "$*"; }
warn() { printf '\033[33mWARN %s\033[0m\n' "$*"; }
die()  { printf '\033[31mERR  %s\033[0m\n' "$*"; exit 1; }

http_ok() { curl -s -o /dev/null --max-time 2 "$1"; }
wait_http() {
  local url=$1 secs=${2:-30}
  for ((i = 0; i < secs * 2; i++)); do http_ok "$url" && return 0; sleep 0.5; done
  return 1
}
listen_pid() { ss -ltnpH "sport = :$1" 2>/dev/null | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2; }

# crude TOML peek: value of `key = "x"` inside [section]
toml_get() {
  awk -v sec="[$1]" -v key="$2" '
    /^\s*\[/ { insec = ($0 ~ "^\\s*\\[" substr(sec, 2, length(sec) - 2) "\\]") ; next }
    insec && $0 ~ "^\\s*" key "\\s*=" {
      sub(/^[^=]*=\s*/, ""); sub(/\s*#.*$/, ""); gsub(/"/, ""); print; exit }
  ' config.toml
}

docker_ok() {
  command -v docker >/dev/null || die "docker is not installed"
  docker info >/dev/null 2>&1 || die "can't talk to Docker. Is it running (systemctl start docker)? If you were just added to the docker group, log out and back in once."
}

ensure_postgres() {
  docker_ok
  info "PostgreSQL (docker compose up -d db)"
  docker compose up -d db >/dev/null || die "docker compose failed"
  if [[ "$(toml_get web enabled)" == "true" ]]; then
    info "web answers enabled — starting SearXNG"
    docker compose up -d searxng >/dev/null || warn "SearXNG did not start"
  fi
  for _ in $(seq 60); do
    docker compose exec -T db pg_isready -U io >/dev/null 2>&1 && break
    sleep 1
  done
  docker compose exec -T db pg_isready -U io >/dev/null 2>&1 || die "PostgreSQL did not become ready"
  for db in io io_test; do
    docker compose exec -T db psql -U io -d "$db" -qc "CREATE EXTENSION IF NOT EXISTS vector;" >/dev/null 2>&1
  done
  ok "PostgreSQL ready (databases io, io_test)"
}

# `test` never starts, stops or recreates containers: the app (and other
# worktrees' suites) may be using them. It only checks that io_test answers.
test_db_ready() {
  uv run python - "$TEST_DB" <<'PY' >/dev/null 2>&1 || die "io_test isn't reachable on localhost:5432 — start the stack once with ./dev.sh up (from the main checkout)"
import sys, psycopg
psycopg.connect(sys.argv[1].replace("postgresql+psycopg://", "postgresql://"), connect_timeout=3).close()
PY
}

ensure_ollama() {
  local provider embedder
  provider=$(toml_get backend provider); embedder=$(toml_get backend embedder)
  if [[ "$provider" == "anthropic" && "$embedder" != "ollama" ]]; then
    ok "Ollama not needed (provider=anthropic)"; return
  fi
  if http_ok http://127.0.0.1:11434/api/version; then ok "Ollama reachable"; return; fi
  warn "Ollama not reachable"
  if systemctl list-unit-files ollama.service >/dev/null 2>&1; then
    warn "start it with: sudo systemctl start ollama"
  else
    (nohup ollama serve >"$STATE/ollama.log" 2>&1 &) && wait_http http://127.0.0.1:11434/api/version 15 \
      && ok "Ollama started" || warn "Ollama still down — the local model won't answer"
  fi
}

migrate() {
  info "alembic upgrade head"
  uv run alembic upgrade head >"$STATE/migrate.log" 2>&1 || { cat "$STATE/migrate.log"; die "migration failed"; }
  ok "schema at head"
}

stop_service() {
  local pid; pid=$(listen_pid $PORT)
  [[ -n "$pid" ]] && kill "$pid" 2>/dev/null
  [[ -f "$PIDFILE" ]] && kill "$(cat "$PIDFILE")" 2>/dev/null
  rm -f "$PIDFILE"
}

do_up() {
  local headless=${1:-0}
  mkdir -p "$STATE"
  if [[ -n "$(listen_pid $PORT)" ]]; then warn "port $PORT busy — stopping the old listener"; stop_service; sleep 1; fi
  if [[ $headless == 0 ]]; then
    # The window opens at once on a waiting screen; `io run` brings up the
    # database, Ollama and SearXNG concurrently behind it.
    ok "opening IO (it finishes starting behind the waiting screen; close it to stop the stack)"
    uv run io run 2>>"$LOG"
    do_down
    return
  fi
  # headless: Postgres and Ollama come up side by side, then migrate + serve
  ensure_postgres & local pg=$!
  ensure_ollama & local ol=$!
  wait $pg || die "PostgreSQL did not start"
  wait $ol
  migrate
  if [[ $headless == 1 ]]; then
    info "starting io service (background)"
    nohup uv run io serve >"$LOG" 2>&1 &
    echo $! >"$PIDFILE"
    wait_http "http://localhost:$PORT/health" 40 && ok "io service on http://localhost:$PORT" \
      || warn "service did not answer /health — see $LOG"
    echo "     ./dev.sh app    open the desktop window"
    echo "     ./dev.sh down   stop everything"
  fi
}

do_down() {
  info "stopping the io service and containers (together)"
  stop_service &
  if [[ "${1:-}" == "--wipe" ]]; then docker compose down -v; warn "database volume deleted"
  else docker compose stop -t 5 db searxng >/dev/null 2>&1; fi
  wait
  ok "IO is down."
}

do_status() {
  [[ -n "$(listen_pid $PORT)" ]] && echo "io service : up  (http://localhost:$PORT)" || echo "io service : down"
  http_ok http://127.0.0.1:11434/api/version && echo "Ollama     : up" || echo "Ollama     : down"
  echo "PostgreSQL :"; docker compose ps 2>/dev/null || echo "  (docker unreachable)"
}

do_install() {
  local bin="$HOME/.local/bin" apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  local uvbin icon="$ROOT/assets/io-512.png"
  uvbin=$(command -v uv) || die "uv not found"
  [[ -f "$icon" ]] || uv run python scripts/make_icon.py >/dev/null 2>&1 || warn "icon not generated"
  mkdir -p "$bin" "$apps"
  cat >"$bin/io-desktop" <<EOF
#!/usr/bin/env bash
# IO desktop launcher (written by $ROOT/dev.sh install).
# Starts the database container if needed, migrates, opens the window; a
# second launch brings the running window to the front.
cd "$ROOT" || exit 1
mkdir -p .io-dev
exec "$uvbin" run --project "$ROOT" io run >>.io-dev/desktop.log 2>&1
EOF
  chmod +x "$bin/io-desktop"
  cat >"$apps/io.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=IO
GenericName=Personal assistant
Comment=Local-first assistant
Exec=$bin/io-desktop
Icon=$icon
Terminal=false
Categories=Utility;
StartupWMClass=io
EOF
  command -v update-desktop-database >/dev/null && update-desktop-database "$apps" >/dev/null 2>&1
  ok "installed: $bin/io-desktop and $apps/io.desktop"
  echo "     Launch \"IO\" from your app launcher, or run: io-desktop"
}

do_uninstall() {
  rm -f "$HOME/.local/bin/io-desktop" "${XDG_DATA_HOME:-$HOME/.local/share}/applications/io.desktop"
  ok "removed the launcher and app-menu entry"
}

cmd=${1:-help}; shift || true
case "$cmd" in
  up)        [[ "${1:-}" == "--no-window" ]] && do_up 1 || do_up 0 ;;
  serve)     do_up 1 ;;
  down)      do_down "${1:-}" ;;
  restart)   do_down; do_up 1 ;;
  status)    do_status ;;
  logs)      tail -n 40 -f "$LOG" ;;
  app)       [[ -n "$(listen_pid $PORT)" ]] && uv run io run || warn "service is down — run ./dev.sh up" ;;
  listen)    uv run io listen "$@" ;;
  doctor)    uv run io doctor ;;
  test)      test_db_ready; IO_TEST_DATABASE_URL=$TEST_DB uv run pytest "$@" ;;
  install)   do_install ;;
  uninstall) do_uninstall ;;
  *)         sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//' ;;
esac
