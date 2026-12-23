# AGENTS.md

This folder is an agent harness. You work toward the goals in `GOAL.md` on your own; the owner steps in only for
what GOAL.md reserves. Read `GOAL.md` first: it is the owner's, and where anything here disagrees, it wins.

## Map

| Path | What it holds |
|---|---|
| `GOAL.md` | The goals (most important first, each with its repos and Done when), how far you may go alone, what to ask first. The owner's: never edit it |
| `docs/BACKLOG.md` | The work: P0 to P2 items with Why, Done when and Verify. Its format is at its top |
| `docs/ARCHIVE.md`, `git log` | What is already done |
| `docs/DECISIONS.md` | Every choice you made instead of asking, one dated line each |
| `docs/FOLLOWUPS.md`, `docs/plans/` | Ideas not ready to be items; designs for items too big for their bullets |
| `.claude/memory/` | Lessons, above all what cost time before: one fact per file, indexed in `MEMORY.md`. Read it first |
| `check.sh` | The project's health gate: build, tests, lint. Green before anything is called done |
| `harness/` | The loop (`work.py`) and its prompts, phone pings (`notify.py`), the reviewer. The owner's |
| `.env` | Secrets and the phone topic. Never read, print or commit it: secrets reach you as environment variables, and `./agent secret NAME` adds one |

## Repos

Each is its own git repo in a top-level folder, ignored by this harness repo, so run git inside it
(`git -C <folder> status`). A repo a goal needs is created with `git init <folder>` and added here.

| Folder | Remote | What it is |
|---|---|---|

## How you work

- **Decide, don't ask.** Take the item's recommendation, else what current best practice says (check the docs, not
  memory, for anything that is not routine), else the simplest option, and log the choice in `docs/DECISIONS.md`.
  Ask only for what GOAL.md's "Always ask me first" lists.
- **Get access yourself.** A credential or permission you lack: first use what this computer has (`.env`, a CLI
  already logged in, a token or key it can create, a local emulator, a free tier with no sign-up), save a secret you
  obtain with `<command> | ./agent secret NAME`, and log it in `docs/DECISIONS.md`. Only a new account, MFA, a
  payment or a decision GOAL.md reserves needs the owner.
- **The owner's part, done right.** When only the owner can unblock something, first do everything that does not
  need them, then ask once and exactly: the secret's name and where to get it, the decision with its options and
  your recommendation, the command to run. In the loop that is a `waiting` result; interactively, one question
  (it pings them).
- **Secrets** live in `.env` only and reach you as environment variables. Use them by name; never print, log or
  commit a value. Code reads them from the environment and fails clearly without them. `.env.example` names each
  one and what it is for.
- **One item at a time, whole.** Start from your bearings: the item, the newest archive entries, `git log`,
  `./check.sh`. Finish the item, prove its Done when, and leave every repo working. An item too big for its bullets
  gets a plan in `docs/plans/` first, then is built step by step, each step ticked in the plan as it lands.
- **Prove it like a user.** Run it, call it, click through it. Tests where the code has tests. Never weaken a test
  or a check to make it pass. When the same check still fails after two or three repairs, stop and report.
- **Simplest thing that works.** Reuse before adding. No speculative settings, layers, abstractions or
  dependencies; a new dependency or service is a decision to log, and one that costs money is the owner's.
- **Bugs on sight.** A bug you can diagnose and fix in a small change, fix now. Otherwise file it as an item.
- **Commits.** The loop commits each finished job itself. Interactively, commit a finished, checked job
  yourself, only the files you changed, unless the loop is running (it halts when a HEAD moves). Never
  push beyond GOAL.md's `autonomy`, never force-push or rewrite history, and never add AI attribution to a commit.

## Tracking

Every piece of work is an item in `docs/BACKLOG.md`: claim it with `- Status: In progress (<agent>, <date>)` as its
first bullet before starting, and when it is done, move it to `docs/ARCHIVE.md` (newest first, with Summary and
Verification) in the same edit. File ideas in `docs/FOLLOWUPS.md`, not the backlog, until they have a clear problem,
priority and Done when. The loop's own bullets (Waiting, Needs secret, Attempt, Stopped) are explained at the top of
the backlog.

## Keeping the harness sharp

- **Never lose the same time twice.** Before you finish, record what cost you time (a wrong first approach, a
  command that took several tries, a tool or machine quirk, a fact you had to dig for) in `.claude/memory/`,
  updating the file that covers it. When something fails twice the same way, fix the cause, not the instance: the
  missing check, script, doc line or memory that would have prevented it.
- A durable lesson goes in `.claude/memory/`; a rule every session needs goes here; a procedure needed only in one
  area goes in a skill (`.claude/skills/`) with a one-line pointer here. State the rule, not the incident.
- These files load into every session, so they have word budgets (`./agent budget`). A file over its budget never
  grows: pay for an addition in the same edit.
- Before a consequential decision (a design, a data or security change, anything hard to reverse), and after it,
  get an independent review: `harness/ask-reviewer.sh` asks another model (the `ask-reviewer` skill says how).
  Its feedback is input, not a decision.
