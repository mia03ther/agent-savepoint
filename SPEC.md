# blackbox-handoff — v0.1 spec

> Positioning: **the black-box recorder for long agent tasks.**
> Auto-snapshots on turn-end / crash / rate-limit, verifies the checkpoint
> against the real files, and compresses it to a portable, commit-able
> file any agent can resume from.

## What v0.1 does

1. **`checkpoint snapshot`** — records goal, plan, files touched (from
   `git status`, with sha256), decisions and open questions into
   `.checkpoint/<timestamp>-<slug>/HANDOFF.md` + `handoff.json`
   (schema v1). `--auto` reuses the previous checkpoint's goal/plan/
   decisions and only refreshes the file list, so hooks can call it
   after every turn without the agent remembering anything.
2. **`checkpoint verify`** — diffs every claimed file against the
   filesystem and `git status`. Reports OK / CHANGED / MISSING per file,
   plus files touched since that the checkpoint never mentioned.
   Exit 0 = all claims verified, 1 = stale, 2 = no checkpoint.
3. **`checkpoint compress --budget N`** — fixed-budget *extractive*
   compression, no LLM call. Priority: goal, decisions, open questions
   always kept; plan steps kept in order until the budget runs out;
   file entries trimmed to path + short sha. Writes
   `handoff.compressed.json` + `HANDOFF.compressed.md` and reports
   exactly what was dropped and a fidelity score.
4. **`checkpoint resume --into <claude|codex>`** — writes
   `.checkpoint/resume-prompt.md` and launches the target agent's own
   CLI with the checkpoint as initial context (`claude "<prompt>"`,
   `codex exec "<prompt>"`). If the binary is not installed it fails
   loudly with the exact command to run manually — it never pretends
   to have launched anything. `--no-launch` only writes the prompt.
5. **Auto-checkpoint hooks (examples)** — Claude Code Stop hook
   (`hooks/claude-code-stop.sh` + settings example) and a Codex
   wrapper (`hooks/codex-auto-checkpoint.sh`) that snapshots even when
   the agent exits non-zero (crash / rate-limit death).
6. **Stdlib only, no vendor API calls.** No server, no account, no
   gateway, no proxy, no token handling. Works in any git repo;
   degrades gracefully outside one (empty file list, never crashes).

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
   across 3+ files) with the Stop hook installed.
2. Mid-task, kill the agent process (`kill`, terminal close, or just
   let it hit a rate limit). Do **not** ask it to save anything.
3. Run `checkpoint verify` — it must show the last auto-snapshot and
   flag any file the agent touched after that snapshot as
   UNMENTIONED (expected), with no false OKs.
4. Run `checkpoint resume --into codex` and continue the same task
   in Codex. The new agent must be able to state the goal, the plan,
   and what is already done, from the checkpoint alone.
5. Pass criteria: the Codex session finishes the task without
   re-doing completed work and without asking for information that
   was in the checkpoint. Fail criteria: the checkpoint is stale
   and `verify` did not catch it, or the resumed agent cannot tell
   what was already done.

Record the test as a screen recording — that recording becomes the
README demo GIF and the first Bilibili video. Do not record it
before the test passes for real.

## Competitors (2026-12-08 snapshot)

| Project | Stars | What it does | Gap this project owns |
|---|---|---|---|
| [CatchUp](https://github.com/wilbeibi/catchup) | 88 | Transcript replay into another agent | No checkpointing, crash recovery, or compression |
| [cross-agent-handoff](https://github.com/kristianrolando/cross-agent-handoff) | 0 (created 4 Dec 2026) | `HANDOFF.md` skill schema | Agent must remember to write it; no crash recovery or verification |
| [Codeg](https://github.com/spacering-net/codeg) | 4,891 | Multi-agent workspace, sessions travel | No crash recovery, compression, or portable checkpoint file |
| [T3 Code](https://github.com/pingdotgg/t3code) | 92,382 | Control plane over official CLIs | Sessions live inside T3; nothing portable if it dies |

## Still missing for v0.1 (known gaps, not hidden)

- **No live-agent test yet.** The CLI is unit-tested locally, but no
  real Claude Code / Codex binary exists in this environment, so the
  `--launch` path and the hooks are untested against real agents.
  The weekend test above is the first real run.
- **Transcript parsing is out of scope.** Snapshots record the
  transcript *path* only; they do not parse transcripts. Importers
  for Claude Code / Codex native session formats are v0.2 work.
- **Compression is extractive only.** It trims; it does not
  summarise. A fidelity score is reported, but a badly-cut plan is
  still a badly-cut plan — v0.2 can add an optional LLM pass.
- **No Windows testing.** Developed and tested on Linux; `claude` /
  `codex` launch paths assume a Unix-like shell.
- **No demo GIF yet.** Deliberately. See the weekend test.
