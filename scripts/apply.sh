#!/bin/sh
# Idempotent apply/sync script for the Neutrino-2 local serving & Codex/MCP stack.
# Wires live symlinks into ~/.fermion and ~/.local/bin, syncs skills, and installs
# the LaunchAgent plist (optionally reloading it with --reload).
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
RELOAD=0
for arg in "$@"; do
    case "$arg" in
        --reload) RELOAD=1 ;;
        -h|--help)
            printf 'Usage: %s [--reload]\n' "$0"
            printf '  --reload  Reload ~/Library/LaunchAgents/com.fermion.neutrino2.plist via launchctl\n'
            exit 0
            ;;
        *)
            printf 'Unknown option: %s\n' "$arg" >&2
            exit 2
            ;;
    esac
done

# 1. CLI launcher symlink
mkdir -p "$HOME/.local/bin"
ln -sfn "$ROOT/codex-neutrino2" "$HOME/.local/bin/codex-neutrino2"

# 2. Live symlinks for shared MCP worker & lifecycle helper
mkdir -p "$HOME/.fermion" "$HOME/.fermion/logs"
ln -sfn "$ROOT/worker/neutrino2_worker_mcp.py" "$HOME/.fermion/neutrino2_worker_mcp.py"
ln -sfn "$ROOT/worker/neutrino2_lifecycle.py" "$HOME/.fermion/neutrino2_lifecycle.py"

# 3. Sync neutrino2-worker SKILL.md to Antigravity, Claude Code, and Codex
for skill_dir in \
    "$HOME/.gemini/config/skills/neutrino2-worker" \
    "$HOME/.claude/skills/neutrino2-worker" \
    "$HOME/.codex/skills/neutrino2-worker"
do
    mkdir -p "$skill_dir"
    cp "$ROOT/skills/neutrino2-worker/SKILL.md" "$skill_dir/SKILL.md"
done

# 4. Install LaunchAgent plist (regular file for macOS launchd; render __HOME__ -> $HOME)
PLIST_SRC="$ROOT/launchd/com.fermion.neutrino2.plist"
PLIST_DST="$HOME/Library/LaunchAgents/com.fermion.neutrino2.plist"
mkdir -p "$HOME/Library/LaunchAgents"
sed "s|__HOME__|${HOME}|g" "$PLIST_SRC" > "$PLIST_DST"
plutil -lint "$PLIST_DST" >/dev/null

if [ "$RELOAD" -eq 1 ]; then
    UID_NUM=$(id -u)
    launchctl bootout "gui/${UID_NUM}/com.fermion.neutrino2" 2>/dev/null || true
    launchctl bootstrap "gui/${UID_NUM}" "$PLIST_DST"
    launchctl kickstart -k "gui/${UID_NUM}/com.fermion.neutrino2"
    printf 'Reloaded launchd service: com.fermion.neutrino2\n'
fi

printf 'Applied Neutrino-2 local stack from %s\n' "$ROOT"
