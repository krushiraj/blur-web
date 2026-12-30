#!/usr/bin/env bash
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
for b in /opt/homebrew/bin/brew /usr/local/bin/brew /home/linuxbrew/.linuxbrew/bin/brew; do
  if [ -x "$b" ]; then eval "$("$b" shellenv)"; break; fi
done
PY=""
for c in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys, venv; assert sys.version_info >= (3, 8)' >/dev/null 2>&1; then
    PY="$(command -v "$c")"
    break
  fi
done
if [ -z "$PY" ]; then
  MSG="Blur Launcher needs Python 3.8+ with venv. Install Xcode Command Line Tools (xcode-select --install) or Homebrew Python (brew install python), then open Blur Launcher again."
  if [ "$(uname -s)" = Darwin ] && command -v osascript >/dev/null 2>&1; then
    osascript -e "display alert \"Blur Launcher\" message \"$MSG\"" >/dev/null 2>&1 || true
  fi
  printf '%s\n' "$MSG" >&2
  exit 1
fi
exec "$PY" "$ROOT/tools/launcher/server.py" "$@"
