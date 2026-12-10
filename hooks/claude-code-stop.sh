#!/usr/bin/env bash
# Claude Code hook: auto-savepoint when a turn ends (Stop), dies on an API
# error such as a rate limit (StopFailure), before compaction (PreCompact)
# or when the session ends (SessionEnd).
#
# Kept so existing installs keep working. New installs can put
# `savepoint hook claude-code` in the settings file directly (see
# claude-code-settings.example.json): it reads the same JSON event on
# stdin, imports the transcript, never blocks the agent and never prints
# to stdout. Requires `savepoint` on PATH (pip install the repo).
if command -v savepoint >/dev/null 2>&1; then
  savepoint hook claude-code "$@" >/dev/null || true
else
  cat >/dev/null 2>&1 || true   # drain the event so the agent is not blocked
fi
# Hooks must exit 0 so they never block the agent.
exit 0
