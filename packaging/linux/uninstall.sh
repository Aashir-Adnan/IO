#!/usr/bin/env bash
# Remove IO (installed by the IO .run/.tar.gz installer). Also: io-uninstall
#
#   io-uninstall            asks before deleting your data
#   io-uninstall --yes      removes the app, keeps your data
#   io-uninstall --purge    also deletes your data (database volume, models)
#
# Docker and Ollama are left installed — other software may use them.
set -uo pipefail
SELF=$(readlink -f "${BASH_SOURCE[0]}")
PREFIX=$(dirname "$SELF")
DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}
IO_DATA="$HOME/.local/share/io"
YES=0 PURGE=0
for a in "$@"; do
  case $a in --yes|-y) YES=1 ;; --purge) PURGE=1 ;; -h|--help) sed -n '2,8p' "$SELF" | sed 's/^# \{0,1\}//'; exit 0 ;; esac
done
[[ -f "$PREFIX/install.json" ]] || { echo "$PREFIX is not an IO install"; exit 1; }

ask() { [[ $YES == 1 ]] && return 1; local a; read -r -p "$1 [y/N] " a </dev/tty; [[ $a =~ ^[Yy] ]]; }

if [[ $YES == 0 ]]; then
  read -r -p "Remove IO from $PREFIX? [y/N] " a </dev/tty
  [[ $a =~ ^[Yy] ]] || { echo "Nothing removed."; exit 0; }
fi

# stop IO and its database container (the data volume stays unless --purge)
pkill -f "$PREFIX/.venv/bin/python -m io_assistant" 2>/dev/null
docker compose -p io -f "$PREFIX/docker-compose.yml" stop -t 5 >/dev/null 2>&1

if [[ $PURGE == 1 ]] || ask "Also delete your data? (IO's database, models, backups in $IO_DATA — cannot be undone)"; then
  docker compose -p io -f "$PREFIX/docker-compose.yml" down -v >/dev/null 2>&1 && echo "deleted the database volume"
  rm -rf "$IO_DATA" && echo "deleted $IO_DATA"
else
  echo "kept your data ($IO_DATA and the Docker volume io_pgdata)"
fi

rm -f "$HOME/.local/bin/io-desktop" "$HOME/.local/bin/io-uninstall" \
      "$DATA_HOME/applications/io.desktop" "$DATA_HOME/icons/hicolor/512x512/apps/io-assistant.png"
command -v update-desktop-database >/dev/null && update-desktop-database "$DATA_HOME/applications" >/dev/null 2>&1
cd / && rm -rf "${PREFIX:?}"
echo "IO removed. Docker and Ollama were left installed."
