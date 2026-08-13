#!/usr/bin/env bash
# Install Axiom into its own venv and put `axiom` on your PATH.
# Re-run this any time you change the source.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/axiom"
VENV="$DATA/venv"
BIN="$HOME/.local/bin"

WITH_DAEMON=1
WITH_SHELL=1
for arg in "$@"; do
  case "$arg" in
    --no-daemon) WITH_DAEMON=0 ;;
    --no-shell)  WITH_SHELL=0 ;;
    -h|--help)
      echo "usage: ./install.sh [--no-daemon] [--no-shell]"
      exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

echo "==> Creating venv at $VENV"
mkdir -p "$DATA" "$BIN"
if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
fi

echo "==> Installing dependencies (once — never at runtime)"
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet "$SRC"

# The console script's shebang points straight at the venv's python, so the
# command works from any shell with no activation and no PYTHONPATH juggling.
ln -sfn "$VENV/bin/axiom" "$BIN/axiom"
echo "==> Linked $BIN/axiom -> $VENV/bin/axiom"

if ! command -v axiom >/dev/null 2>&1; then
  echo
  echo "!! $BIN is not on your PATH. Add this to ~/.bashrc:"
  echo "     export PATH=\"\$HOME/.local/bin:\$PATH\""
fi

if [ "$WITH_SHELL" = 1 ]; then
  echo "==> Installing the daily brief shell hook"
  "$BIN/axiom" install-shell
fi

if [ "$WITH_DAEMON" = 1 ]; then
  echo "==> Starting the reminder service"
  "$BIN/axiom" daemon start
fi

echo
echo "Done. Run 'axiom' to open the app."
