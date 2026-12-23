# Agent harness

A starting point for a project that an AI agent builds on its own toward the goals you set. It plans, works one
item at a time, checks its own work, commits, and pings your phone only when it truly needs you: a credential, a
decision you reserved, or the work being done.

## Before you start

You need macOS or Linux with:

- [Claude Code](https://code.claude.com/docs/en/setup) and a Claude account. Each harness keeps its own login; the
  first `./agent` asks for it.
- `git` and Python 3.9 or newer, with nothing to install through pip.
- `jq`, for the usage limits in the status line (optional).

**It uses your Claude limits while you are away.** Every job is a worker session plus an evaluator session, on Opus
at high effort by default, and the loop goes on until every goal is met, waiting out a limit it reaches. To spend
less, set `model: sonnet` or a lower `effort` in `GOAL.md`. To try it out, run one job with `./agent work --once`, or
a few with `./agent work --max-jobs 3`. The status line in `./agent` shows how much of your limits is used.

## Start

In this template, run `init` with the folder your project's harness should live in, or with a repo you already have:

```bash
./agent init ~/projects/my-project          # a new folder, or one that already holds your repos
./agent init git@github.com:me/my-app.git   # a repo, by URL or local path
```

Given a repo, it suggests a folder for the harness (`my-app-agent/`) and clones the repo into it: the agent works on
that copy, never in your original folder. Then it asks what to build and how you'll know it is done, which repos to
work in (folders already there, git URLs, local paths, or a name for a new one), and whether it may push. Then it
offers to ping your phone when it needs you (optional), and starts working.

One harness can pursue several goals, each with its own repos, the way one folder can hold a family of tools.
Inside the harness, `./agent init` adds a goal or changes whether it may push, and `./agent init <repo>` brings in
another repo with its goal. `GOAL.md` holds every answer, and you can edit it any time.

## How it runs

```mermaid
flowchart TD
    init["./agent init<br/>goals, repos, push or not, phone"] --> pick{"An item ready<br/>to work on?"}
    pick -- no --> plan["Planner: compares each goal<br/>with the repos, writes the next 1-5 items"]
    plan -- planned --> pick
    plan -- "every goal met, check.sh green" --> done(["Phone: all done, the loop stops"])
    plan -- blocked --> ask
    pick -- yes --> work["Worker: one item, fresh session,<br/>never asks, logs its decisions"]
    work -- "needs a secret or<br/>a reserved decision" --> ask(["Phone: exactly what it needs.<br/>That item waits, the rest go on"])
    ask --> pick
    work -- says done --> check["check.sh, then an evaluator<br/>in a separate, skeptical session"]
    check -- "fails: back to the worker<br/>(twice at most, then set aside)" --> work
    check -- passes --> commit["Commit the reported files,<br/>push if allowed, archive the item"]
    commit --> pick
```

Each job is a new session, so a long project never runs out of context: the backlog, the archive, the
decisions log and git are its memory. It also gets better as it goes: whatever cost a job time (a wrong first try, a
tool's quirk, a flaky check) becomes a lesson in `.claude/memory/`, committed even when the job failed and read by
every later session. When you add a secret or answer in the item, the loop picks that item up again on its own.

## When it needs you

Your phone gets one push per need, titled with the harness and, from a Claude Code session, the session's name: it
says what is waiting (the question, the permission, Claude's last words). Phone pings are optional: if you said no at
`./agent init`, they show on this computer instead (a desktop notification on macOS). `./agent status` lists
everything waiting on you.

| It asks for | You do |
|---|---|
| A secret (`Needs secret: STRIPE_KEY`) | `./agent secret STRIPE_KEY`, then paste it (it stays hidden). The loop resumes the item |
| A decision you reserved | Write your answer into the item in `docs/BACKLOG.md` and delete its `Waiting` line |
| Help after two failed tries | Read its `Attempt` lines, adjust the item, delete them |

It asks for a credential only after trying to get it itself: a CLI already logged in on this computer, a token
that CLI can create, a local emulator, a free tier with no sign-up. What it may decide alone is in `GOAL.md`: delete
a line under "Always ask me first" to hand that decision over.
Every decision it took instead of asking is one line in `docs/DECISIONS.md`, so you can reverse any of them.

## Commands

| | |
|---|---|
| `./agent` | Talk to the agent (Claude Code): `/next`, `/go`, `/plan`, `/work`, `/commit` |
| `./agent init [repo]` | Add a goal, or change whether it may push; with a repo, bring it in for a new goal. `--no-phone` turns phone pings off |
| `./agent work [--once]` | Start the loop (`--once`: one job, in the foreground) |
| `./agent stop [now]` | Stop after the current job, or at once |
| `./agent status` | What it is doing, and what waits on you |
| `./agent ping` | Send a test push to your phone |
| `./agent secret NAME` | Save a secret in `.env` without showing it |
| `./agent clone` | On a new machine: clone the repos listed in `AGENTS.md` |
| `./agent budget` | Check the instruction files against their word budgets |

## What is where

| | |
|---|---|
| `GOAL.md` | Yours: the goals with their repos and done-when, autonomy, model, what to ask first |
| `AGENTS.md` | The rules every agent follows (any tool reads it); `CLAUDE.md` imports it for Claude Code |
| `docs/` | Backlog, archive, decisions, follow-ups, plans |
| `check.sh` | The health gate: build, tests, lint. The first job makes it real |
| `harness/` | The loop, its prompts and schemas, phone pings, the independent reviewer, tests |
| `.claude/` | Commands, skills, hooks and memory, all committed |
| `<repo>/` | Your project repos, each its own git repo, ignored by this one |
| `.env`, `.claude-account/`, `.work/` | Secrets, this folder's own Claude login and history, the loop's state. Never committed |

## Safety

The agent never commits or pushes: the loop does, after `check.sh` and the evaluator pass, and only the files the
agent reported. It halts and pings you if a job moves a branch, edits `GOAL.md` or `harness/`, touches files you
had left uncommitted, or writes something that looks like a secret. Git push is blocked inside jobs, `autonomy:
local` (the default) never pushes, and Claude Code's auto mode blocks destructive and exfiltrating actions. These
are guardrails against accidents, not a sandbox: for untrusted code, run it in a container or VM.

## Other agents

`AGENTS.md`, the docs and the loop's protocol are tool-neutral. The loop drives Claude Code today, through one
function (`agent_cmd` in `harness/work.py`); another CLI with headless JSON output needs only an adapter there.

Built on Anthropic's [effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)
and [harness design for long-running apps](https://www.anthropic.com/research/harness-design-long-running-apps),
and OpenAI's [harness engineering](https://openai.com/index/harness-engineering/).

## License

[MIT](LICENSE). The license file is not copied into the harnesses you make: what your agent builds is yours, under
whatever license you choose.
