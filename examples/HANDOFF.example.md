# Handoff — resume this task

**Goal:** Migrate the auth module to sessions

**Savepoint:** `20261208T080000Z-migrate-the-auth-module-to-sessions`  •  created 2026-12-08T08:00:00.000000Z  •  agent: claude-code
**Repo:** branch `feature/sessions` at `3fc1c7369b33`; task base `14182601ad68`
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

Committed since the task base `14182601ad68`:
- `src/auth.py` (M) sha256:9f86d081884c

## Decisions

- Use signed cookies, not JWTs
- Keep the old token path behind a flag until v0.2

## Open questions

- Does the mobile client send the cookie?

## From the transcript

**First user prompt (the original request):**

> Migrate the auth module to sessions. Keep the old token path behind a flag.

**Last user prompt:**

> continue, and add tests for the cookie path

**Last agent message:**

> Session store done; moving on to the tests.

## Resume

1. Run `savepoint verify` (or diff the files above yourself) to check the savepoint still matches the repo.
2. Continue from the first step that is not [x]; do not redo completed work.
3. Machine-readable copy: `handoff.json` (schema v2).
