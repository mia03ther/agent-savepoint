# Changelog

## 0.2.0 — 2026-12-08

### Fixed

- `git status` paths with non-ASCII characters (e.g. `文档.md`) were stored
  C-quoted (`"\346\226\207..."`), so `verify` reported them as MISSING.
  Status is now read with `--porcelain=v1 -z`.
- New untracked directories were recorded as one `dir/` entry with no hash
  and then reported as MISSING. Untracked files are now listed one by one
  (`-uall`).
- A savepoint that recorded a deleted file always failed `verify`
  (MISSING). A deletion that is still deleted is now OK; a deleted file
  that reappears is CHANGED.
- `verify` resolved paths against the absolute repo path recorded at
  snapshot time, so a committed savepoint could not be verified from
  another clone or machine.
- Files changed by commits made after a savepoint were invisible to
  `verify` (false OK). They are now reported as UNMENTIONED, and `verify`
  says how many commits HEAD moved.
- `compress` kept a long plan step's *later* short steps after dropping
  it, and renumbered them, hiding the gap. Plans are now a strict prefix
  (or progress-aware, see below) and omitted ranges are shown in place.
- `compress` measured the budget on Python's `str(dict)` instead of on
  the text the next agent reads, and its fidelity could exceed 1 (17.15
  for a tiny record). Both are now measured on the rendered markdown /
  on content characters.
- The token estimate (`chars / 4`) under-counted Chinese / Japanese /
  Korean text about 4x, so compressed savepoints blew their budget.
- Two snapshots in the same second with the same goal shared a directory
  (the second overwrote the first), and with different goals the slug,
  not the time, decided which one was "latest".
- `test_resume_without_binary_fails_honestly` launched the real `claude`
  CLI whenever it was installed (an interactive session on a dev machine).
- `resume` could fail with "Argument list too long" for large savepoints,
  and the printed manual command was not shell-safe (`$(...)` in a goal
  would run when pasted).
- The Codex wrapper did not save when Codex was stopped with Ctrl-C or the
  terminal closed.
- `hooks/*.sh` were checked out with CRLF line endings on Windows
  (`core.autocrlf=true`), so bash refused to run them; `.gitattributes`
  now keeps them LF.

### Added

- Native transcript importers for Claude Code and Codex
  (`savepoint/transcripts/`), `snapshot --transcript PATH|claude|codex`,
  and `savepoint transcript` to inspect what is extracted.
- `savepoint hook claude-code|codex`: one hook entry point; example
  configs for Claude Code (`Stop`, `StopFailure`, `PreCompact`,
  `SessionEnd`) and Codex (`Stop`, `PreCompact`, `SessionEnd`, `notify`).
- Plan step statuses (`[x]` / `[~]` / `[ ]`, `--done N`, `--doing N`),
  `--resolve` for open questions, task base commit (`--base`) with files
  split into uncommitted / committed since the base.
- Progress-aware compression; `resume --budget N`; `resume --exec`;
  agent flags after `--`; verification results in the resume prompt.
- `savepoint list`, `savepoint prune`, `verify --json`, `snapshot --exit-code`.
- Atomic savepoint writes; corrupt or half-written savepoints are skipped.
- GitHub Actions CI (Linux, macOS; Windows experimental), 94 tests.

### Changed

- Schema v2 (`plan` items are objects with `text` and `status`; new
  `goal_source`, `plan_source`, `repo.base`, `session`, `event` fields).
  v1 savepoints are still read.
- `snapshot --auto` *appends* `--decisions` / `--open` to the inherited
  lists instead of replacing them, and skips writing when nothing changed.
- `resume --into codex` launches interactive `codex "<prompt>"` instead
  of `codex exec "<prompt>"`, which runs in a read-only sandbox by
  default; use `--exec` (and `-- --sandbox workspace-write`) for headless.
- `resume` runs the agent from the repo root.

## 0.1.0

- First version: snapshot / verify / compress / resume, Claude Code Stop
  hook and Codex wrapper examples.
