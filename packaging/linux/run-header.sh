#!/bin/sh
# IO installer for Linux (x86_64). Run it from a terminal:
#
#   sh IO-<version>-linux-x86_64.run            the setup wizard
#   sh IO-<version>-linux-x86_64.run --help     options
#
# This file is a small shell script followed by a .tar.gz of IO. It unpacks
# into a temporary folder and starts install.sh from there; nothing is
# installed before the wizard asks.
set -e
TMP=$(mktemp -d "${TMPDIR:-/tmp}/io-install.XXXXXX")
trap 'rm -rf "$TMP"' EXIT INT TERM
LINE=$(awk '/^__IO_ARCHIVE_BELOW__$/ { print NR + 1; exit 0 }' "$0")
tail -n +"$LINE" "$0" | tar -xzf - -C "$TMP"
set +e
bash "$TMP/io/install.sh" --from "$TMP/io" "$@"
rc=$?
exit $rc
__IO_ARCHIVE_BELOW__
