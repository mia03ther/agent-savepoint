#!/usr/bin/env bash
# Claude Code Stop hook: auto-snapshot when an agent turn ends.
# Claude Code passes a JSON event on stdin (including transcript_path).
# This script records a checkpoint from git status; the agent never has
# to remember to save anything. Install via the example settings file
# next to this script. Requires `checkpoint` on PATH
# (pip install the blackbox-handoff repo).
set -euo pipefail

INPUT="$(cat)"
TRANSCRIPT="$(printf '%s' "$INPUT" | python3 -c \
  'import json,sys; print(json.load(sys.stdin).get("transcript_path",""))' \
  2>/dev/null || true)"

if command -v checkpoint >/dev/null 2>&1; then
  if [ -n "$TRANSCRIPT" ]; then
    checkpoint snapshot --auto --transcript "$TRANSCRIPT" \
      --note "claude-code stop hook" >/dev/null 2>&1 || true
  else
    checkpoint snapshot --auto --note "claude-code stop hook" \
      >/dev/null 2>&1 || true
  fi
fi
# Hooks must exit 0 so they never block the agent.
exit 0
