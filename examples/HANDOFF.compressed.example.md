# Handoff — resume this task

> Compressed: ~386/400 tokens, fidelity 0.808, extractive (no LLM). Omitted: 2 transcript texts. Full: `.savepoint/20261208T080000Z-migrate-the-auth-module-to-sessions/HANDOFF.md`

**Goal:** Migrate the auth module to sessions

**Savepoint:** `20261208T080000Z-migrate-the-auth-module-to-sessions`  •  created 2026-12-08T08:00:00.000000Z  •  agent: claude-code
**Last event:** StopFailure — rate_limit (429 Too Many Requests)
**Previous session:** claude-code `5f0c6a2e` died on a rate / usage limit: rate_limit: API Error: Rate limit reached

## Plan

_[x] done · [~] in progress · [ ] pending_

1. [x] Read auth.py and list every place that issues a token
2. [x] Add a session store backed by signed cookies
3. [~] Migrate the tests; keep the old token path behind a flag until v0.2
4. [ ] Remove the token path once the mobile client ships

## Agent todo list (from the transcript)

1. [x] Read auth.py
2. [x] Add a session store
3. [~] Migrate the tests

## Files touched

Uncommitted (work in progress):
- `tests/test_auth.py` (M) sha256:d4735e3a265e
- `src/session.py` (??) sha256:4e07408562be

Committed since the task base:
- `src/auth.py` (M) sha256:9f86d081884c

## Decisions

- Use signed cookies, not JWTs
- Keep the old token path behind a flag until v0.2

## Open questions

- Does the mobile client send the cookie?

## From the transcript

**Last agent message:**

> Session store done; moving on to the tests.

## Resume

Run `savepoint verify`, then continue from the first step not marked [x].
