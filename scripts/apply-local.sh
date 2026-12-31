#!/bin/sh
# Install the editable kit and migrate the legacy checkout on explicit request.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
case "$*" in
    -h|--help) echo "Usage: $0 [--reload] [--dry-run]"; exit 0 ;;
esac
dry=0
for arg in "$@"; do
    case "$arg" in
        --reload) ;;
        --dry-run) dry=1 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done
if [ "$dry" = 1 ]; then
    echo "Would install editable kit from $ROOT, migrate codex-home, install shims, skills and macOS LaunchAgent $*"
    exit 0
fi
uv tool install --force --editable "$ROOT"
BIN=$(uv tool dir --bin)
"$BIN/neutrino2-kit" --help >/dev/null
"$(uv tool dir)/neutrino2-agent-kit/bin/python" -m neutrino2_kit.apply_local "$ROOT" "$@"
