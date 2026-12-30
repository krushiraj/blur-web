#!/usr/bin/env bash
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
exec "$HERE/tools/launcher/launch.sh" --open "$@"
