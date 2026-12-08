# agent-savepoint

[![linux.do](https://shorturl.at/ggSqS)](https://linux.do)

> **The save point for long agent tasks.**
> Auto-saves on turn-end / crash / rate-limit, verifies the savepoint
> against the real files, and compresses it to a portable, commit-able
> file any agent can load and resume from — like a game save: save
> anytime, load anytime, continue where you left off.

> **长任务 Agent 的存档读档点。**
> 每轮结束、崩溃、限流时自动存档，对照 git 和文件校验存档，再压缩成
> 一个可提交、任何 Agent 都能读档续跑的便携文件——就像游戏存档：
> 随时存，随时读，接着上次的地方继续玩。

---

## Demo

> 🎬 Demo GIF — not recorded yet. The first real demo will be a screen
> recording of the weekend test: kill a long agent run mid-task, then resume
> it in a *different* agent. This README deliberately contains no
> placeholder image and no faked screenshot.
>
> 🎬 演示 GIF —— 尚未录制。第一支真实演示将是周末测试的录屏：
> 中途杀掉一个长任务 Agent，再用另一个 Agent 续跑。本 README
> 刻意不放任何占位图和假截图。

## Quickstart / 快速开始

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
# or, without a venv on Debian/Ubuntu: pip install -e . --break-system-packages

# 1. Snapshot the current task (writes .savepoint/<timestamp>/HANDOFF.md + handoff.json)
savepoint snapshot --goal "Migrate the auth module to sessions" \
  --plan "1. read auth.py  2. add session store  3. migrate tests" \
  --decisions "Use signed cookies, not JWTs" \
  --open "Does the mobile client send the cookie?"

# 2. Check the savepoint still matches the real files
savepoint verify

# 3. Compress it to a fixed token budget (no LLM call, extractive only)
savepoint compress --budget 2000

# 4. Resume it in another agent (launches the agent CLI with the savepoint)
savepoint resume --into codex
savepoint resume --into claude
```

Auto-save on every turn (see `hooks/`):

```bash
# Claude Code: add hooks/claude-code-settings.example.json to your settings
# Codex: wrap runs with hooks/codex-auto-savepoint.sh
```

## What it is / 这是什么

- **Auto-snapshots**: a hook (or `--auto`) records goal, plan, files
  touched, decisions and open questions after every turn — the agent
  does not have to remember to save anything.
- **Verified savepoints**: `savepoint verify` diffs every claimed file
  against `git status` and the filesystem and flags stale claims.
- **Portable format**: one human-readable `HANDOFF.md` + one
  machine-readable `handoff.json` under `.savepoint/`. Commit it.
  Any agent can read it; no server, no account, no vendor API.
- **Fixed-budget compression**: extractive only, no LLM call. You set a
  token budget; the compressor keeps goal/decisions/open questions first
  and reports exactly what was dropped and a fidelity score.

## What it is NOT / 它不是什么

- Not a transcript dump: `resume` carries verified state, not a replay.
- Not a skill that asks the agent to remember: snapshots are automatic.
- Not a workspace / control plane: no server, no dashboard, no harness.
- Not a gateway or proxy: it never touches your traffic, config, or
  tokens. Read-only on your repo, plus a file it writes.

## Why not X? / 为什么不用现成的？

| Project | What it does | Why agent-savepoint is different |
|---|---|---|
| [CatchUp](https://github.com/wilbeibi/catchup) (88★) | Local CLI that replays a local session transcript into another agent (`catchup fork`) | Transcript-only fork: no savepoints, no crash recovery, no compression. Cross-agent fork drops native state by its own admission. |
| [cross-agent-handoff](https://github.com/kristianrolando/cross-agent-handoff) (0★, created 4 Dec 2026) | Skill-only `HANDOFF.md` schema + snapshot script, 8 agent routes | Excellent schema, but it only works if the agent *remembers* to write it. No daemon, no auto-save on crash, no compression, no verification that the savepoint matches the files. |
| [Codeg](https://github.com/spacering-net/codeg) (4,891★) | Multi-agent workspace: 20 ACP agents, sessions travel between agents | A whole workspace/desktop app, not a savepoint tool. No crash recovery, no compression, no portable savepoint file you can commit. |
| [T3 Code](https://github.com/pingdotgg/t3code) (92,382★) | Control plane over official CLIs: threads, mid-thread model switch, Claude → Codex handoff | Sessions live inside T3's server. If T3 dies mid-task, nothing portable is left. No savepoint format, no compression, no crash recovery. |

Star counts are a 2026-12-08 snapshot. Full competitor analysis and
sources are in [`SPEC.md`](SPEC.md).

## Project layout / 目录结构

```
savepoint/            # the CLI package (stdlib only, no vendor API calls)
  cli.py               # snapshot / verify / compress / resume
  snapshot.py          # collect goal, plan, files, decisions, questions
  verify.py            # diff savepoint claims vs git + filesystem
  compress.py          # fixed-budget extractive compressor
  resume.py            # launch claude / codex with the savepoint
hooks/                 # auto-savepoint hook examples (Claude Code, Codex)
examples/              # an example HANDOFF.md
tests/                 # stdlib-only tests: savepoint test_savepoint.py
SPEC.md                # v0.1 spec: what it does, what it does NOT do, weekend test
```

## Community / 社区

- Community: [LINUX DO](https://linux.do) — this project is shared on
  LINUX DO, see the launch post (link added after the post is approved).

## License / 许可证

MIT — see [LICENSE](LICENSE).
