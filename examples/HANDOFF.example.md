# Handoff — resume this task

**Goal:** Migrate the auth module to sessions

**Checkpoint:** `20261208T080000Z-migrate-the-auth-module-to-sessions`  •  created 2026-12-08T08:00:00Z  •  agent: claude

## Plan

1. Read auth.py and list every place that issues a token
2. Add a session store backed by signed cookies
3. Migrate the tests; keep the old token path behind a flag until v0.2

## Files touched

- `src/auth.py` (M) sha256:9f86d081884c
- `tests/test_auth.py` (M) sha256:d4735e3a265e

## Decisions

- Use signed cookies, not JWTs
- Keep the old token path behind a flag until v0.2

## Open questions

- Does the mobile client send the cookie?

## Resume

Run `checkpoint resume --into <claude|codex>` in the repo root,
or read this file and continue from the plan above.
Machine-readable copy: `handoff.json` (schema v1).
