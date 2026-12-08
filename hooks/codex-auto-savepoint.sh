#!/usr/bin/env bash
# Codex auto-savepoint wrapper (example).
# Usage: ./codex-auto-savepoint.sh <codex args...>
# Runs codex, then snapshots whatever it touched — including on crash
# or rate-limit death (the `savepoint snapshot --auto` runs even when
# codex exits non-zero, which is exactly the point: the outgoing agent
# never has to remember to save).
#
# NOTE: this is a wrapper example, not a Codex plugin. It records
# files via git status after the run; it does not parse Codex transcripts.
set -u

codex "$@"
CODE="$?"

if command -v savepoint >/dev/null 2>&1; then
  savepoint snapshot --auto --agent codex \
    --note "codex wrapper exit code $CODE" >/dev/null 2>&1 || true
fi

exit "$CODE"
