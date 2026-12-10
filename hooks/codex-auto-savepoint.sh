#!/usr/bin/env bash
# Codex auto-savepoint wrapper.
# Usage: ./codex-auto-savepoint.sh <codex args...>
#
# Runs codex, then records a savepoint from git status and the newest Codex
# rollout for this repo, whatever way codex ended: normal exit, crash,
# rate-limit death, Ctrl-C, or the terminal closing (SIGHUP/SIGTERM). The
# outgoing agent never has to remember to save.
#
# Codex's own hooks (codex-hooks.example.json) cover normal turn ends and
# compaction; this wrapper also covers the exits no hook sees. Only
# SIGKILL / power loss escape it; after those, run
#   savepoint snapshot --auto --transcript codex
# and the savepoint is rebuilt from the rollout file on disk.
set -u

# Catch (not ignore) these, so codex keeps its default signal handling
# while this script survives long enough to save.
trap ':' INT TERM HUP

codex "$@"
CODE=$?

if command -v savepoint >/dev/null 2>&1; then
  savepoint snapshot --auto --agent codex --transcript codex \
    --exit-code "$CODE" --note "codex wrapper" >/dev/null 2>&1 || true
fi

exit "$CODE"
