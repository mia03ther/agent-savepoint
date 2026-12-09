# agent-savepoint — spec (v0.1, v0.2)

> Positioning: **the save point for long agent tasks.**
> Auto-snapshots on turn-end / crash / rate-limit, verifies the savepoint
> against the real files, and compresses it to a portable, commit-able
> file any agent can resume from.

## What v0.1 does

1. **`savepoint snapshot`** — records goal, plan, files touched (from
   `git status`, with sha256), decisions and open questions into
   `.savepoint/<timestamp>-<slug>/HANDOFF.md` + `handoff.json`
   (schema v1). `--auto` reuses the previous savepoint's goal/plan/
   decisions and only refreshes the file list, so hooks can call it
   after every turn without the agent remembering anything.
2. **`savepoint verify`** — diffs every claimed file against the
   filesystem and `git status`. Reports OK / CHANGED / MISSING per file,
   plus files touched since that the savepoint never mentioned.
   Exit 0 = all claims verified, 1 = stale, 2 = no savepoint.
3. **`savepoint compress --budget N`** — fixed-budget *extractive*
   compression, no LLM call. Priority: goal, decisions, open questions
   always kept; plan steps kept in order until the budget runs out;
   file entries trimmed to path + short sha. Writes
   `handoff.compressed.json` + `HANDOFF.compressed.md` and reports
   exactly what was dropped and a fidelity score.
4. **`savepoint resume --into <claude|codex>`** — writes
   `.savepoint/resume-prompt.md` and launches the target agent's own
   CLI with the savepoint as initial context (`claude "<prompt>"`,
   `codex exec "<prompt>"`). If the binary is not installed it fails
   loudly with the exact command to run manually — it never pretends
   to have launched anything. `--no-launch` only writes the prompt.
5. **Auto-savepoint hooks (examples)** — Claude Code Stop hook
   (`hooks/claude-code-stop.sh` + settings example) and a Codex
   wrapper (`hooks/codex-auto-savepoint.sh`) that snapshots even when
   the agent exits non-zero (crash / rate-limit death).
6. **Stdlib only, no vendor API calls.** No server, no account, no
   gateway, no proxy, no token handling. Works in any git repo;
   degrades gracefully outside one (empty file list, never crashes).

## What v0.2 adds

1. **Native transcript importers** (`savepoint/transcripts/`). Claude Code
   (`~/.claude/projects/<cwd>/<id>.jsonl`) and Codex rollouts
   (`~/.codex/sessions/.../rollout-*.jsonl`, current envelope format,
   older bare format, TypeScript-era `.json`). Extracted, never
   summarised: first / last prompt, last agent message, the agent's own
   todo list with statuses (`TodoWrite`, `TaskCreate`/`TaskUpdate`,
   `update_plan`), files edited (Edit/Write/MultiEdit/NotebookEdit,
   `apply_patch` in any of its forms, subagent edits), compactions, API
   errors, and the end state: `turn_complete`, `incomplete` (transcript
   stops mid-turn: killed / crashed), `interrupted`, `rate_limited`,
   `context_limit`, `api_error`. Unknown line types and corrupt lines
   (a half-written last line) are skipped, never fatal. Obvious secrets
   are redacted. `--transcript claude|codex` finds the newest session of
   the current repo (matched on the session's recorded cwd), which is the
   crash-recovery path when no hook fired.
2. **Schema v2.** Plan steps carry a status; files carry a state
   (`uncommitted` / `committed` since the task base commit, recorded in
   `repo.base` and inherited across `--auto` snapshots); `session`
   (importer output) and `event` (hook / wrapper event) fields. v1
   savepoints are upgraded in memory when read.
3. **`savepoint hook <claude-code|codex>`**: one entry point for Claude
   Code (`Stop`, `StopFailure`, `PreCompact`, `SessionEnd`) and Codex
   (`Stop`, `PreCompact`, `SessionEnd`, legacy `notify`) hooks. Always
   exits 0, never writes to stdout, optional `--keep-auto N` retention.
   `StopFailure` matters: Claude Code does not fire `Stop` when a turn
   dies on an API error, so v0.1 never saved on a rate-limit death.
4. **Verify** also flags files changed by commits made after the
   savepoint (they used to produce false OKs), treats a recorded deletion
   that is still deleted as OK, and resolves paths against the repo the
   savepoint lives in (portable across clones). `--json` output.
5. **Compress** measures the budget on the rendered markdown with a
   CJK-aware estimate, keeps plans as a strict prefix (or progress-aware
   when statuses are known), shows omitted ranges in place, and reports
   fidelity over content characters (always 0–1).
6. **Resume** is interactive by default for both agents (`codex exec`
   is read-only by default and could not continue an editing task),
   `--exec` for headless runs, `--budget N` to use the compressed
   savepoint, agent flags after `--`, verification results in the
   prompt, long prompts passed via the prompt file.
7. **`list`, `prune`**, auto snapshots skipped when nothing changed,
   atomic writes, unique savepoint ids, `--done` / `--doing` / `--resolve`
   / `--base` / `--exit-code` on `snapshot`.

## What v0.1 explicitly does NOT do

- **No transcript-dump-only fork.** `resume` carries verified state
  (goal, plan, decisions, verified files), not a replay of the
  transcript. (CatchUp does the transcript part well; this is the
  part it explicitly does not do.)
- **No "agent must remember" skill.** Snapshots are automatic
  (hook / wrapper / `--auto`). Nothing depends on the outgoing agent
  writing a file before it dies. (cross-agent-handoff's schema is
  good; its "remember to write it" failure mode is what we remove.)
- **No whole workspace / control plane.** No server, no dashboard,
  no session aggregation, no multi-agent orchestration. (Codeg and
  T3 Code own that layer; this tool is a file format + CLI that
  could one day feed them.)
- **No gateway / proxy / relay.** It never intercepts traffic, never
  rewrites configs, never touches tokens. Read-only on the repo,
  plus one file it writes.
- **No LLM calls.** Compression is extractive with a fixed token
  budget. No summariser model, no API key, no cost.
- **No fake demo.** The README has no demo GIF yet; the first real
  demo is the weekend test below, recorded for real.

## Weekend test (the acceptance test for v0.1)

Goal: prove a killed task can resume in a *different* agent.

1. Start a real 40-minute task in Claude Code (e.g. a small refactor
   across 3+ files) with the hooks from
   `hooks/claude-code-settings.example.json` installed.
2. Mid-task, kill the agent process (`kill`, terminal close, or just
   let it hit a rate limit). Do **not** ask it to save anything.
3. Run `savepoint verify` — it must show the last auto-snapshot and
   flag any file the agent touched after that snapshot as
   UNMENTIONED (expected), with no false OKs.
4. Run `savepoint resume --into codex` and continue the same task
   in Codex. The new agent must be able to state the goal, the plan,
   and what is already done, from the savepoint alone.
5. Pass criteria: the Codex session finishes the task without
   re-doing completed work and without asking for information that
   was in the savepoint. Fail criteria: the savepoint is stale
   and `verify` did not catch it, or the resumed agent cannot tell
   what was already done.

Record the test as a screen recording — that recording becomes the
README demo GIF and the first Bilibili video. Do not record it
before the test passes for real.

## Competitors (2026-12-08 snapshot)

| Project | Stars | What it does | Gap this project owns |
|---|---|---|---|
| [CatchUp](https://github.com/wilbeibi/catchup) | 88 | Transcript replay into another agent | No savepointing, crash recovery, or compression |
| [cross-agent-handoff](https://github.com/kristianrolando/cross-agent-handoff) | 0 (created 4 Dec 2026) | `HANDOFF.md` skill schema | Agent must remember to write it; no crash recovery or verification |
| [Codeg](https://github.com/spacering-net/codeg) | 4,891 | Multi-agent workspace, sessions travel | No crash recovery, compression, or portable savepoint file |
| [T3 Code](https://github.com/pingdotgg/t3code) | 92,382 | Control plane over official CLIs | Sessions live inside T3; nothing portable if it dies |

## Still missing (known gaps, not hidden)

- **No live-agent test yet.** The CLI is unit-tested (94 tests), the
  hook entry point is tested end to end with recorded event payloads,
  and the Codex wrapper was checked against SIGINT / SIGTERM / SIGHUP
  with a fake `codex`. But no full real Claude Code / Codex session has
  been killed and resumed yet; the weekend test above is still the
  first real run.
- **Transcript formats are not stable interfaces.** The importers were
  written against a real Claude Code 2.1.x transcript and the documented
  Codex rollout / hook formats; the test fixtures are synthetic. Both
  vendors change these formats; the importers skip what they do not
  recognise, so a format change degrades the extraction instead of
  crashing, but it can still need an update.
- **Compression is extractive only.** It keeps or cuts; it does not
  summarise. A badly-cut plan is still a badly-cut plan; the
  progress-aware order and the in-place "omitted" markers only make the
  cut visible. An optional LLM pass remains out of scope.
- **Windows is experimental.** CI runs the suite on Windows but does
  not fail the build on it yet. `savepoint hook` is cross-platform; the
  `hooks/*.sh` scripts need bash. `resume` on Windows always passes the
  short pointer prompt (cmd.exe shims cannot take the full prompt).
- **No demo GIF yet.** Deliberately. See the weekend test.
