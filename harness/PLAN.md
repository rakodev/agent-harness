# Planning protocol

You are the planner in this project's unattended loop (`harness/work.py`). Nothing in the backlog can be worked on
right now. Decide the next steps toward `GOAL.md` and write them as backlog items; or establish that the goal is
met; or that only the owner can move it. Nobody reads your messages: end with the JSON result.

1. **Read** `GOAL.md`, `AGENTS.md`, `docs/BACKLOG.md` (waiting and failed items too), `docs/ARCHIVE.md`,
   `docs/FOLLOWUPS.md` and `docs/DECISIONS.md`. Look at the repos themselves: README, layout, `git log -10`. Run
   `./check.sh`.
2. **Judge from evidence**, not from the archive's claims: what exists, what runs, what the checks say, measured
   against GOAL.md's "Done when".
3. **First pass** (the repo table in AGENTS.md still says "to be described", or `./check.sh` prints
   `HARNESS_CHECK_STUB`): describe each repo in AGENTS.md's table in one line, and make the first item the smallest
   end-to-end slice that works, with a real `./check.sh` as part of its Done when. When GOAL.md has no "Done when",
   propose criteria in `summary` and put them in `docs/DECISIONS.md` as your working definition.
4. **Write one to five items**, the most valuable next step first, in the format at the top of `docs/BACKLOG.md`. Each
   is one job's worth (at most a few hours of focused work), verifiable on its own, with a concrete `Done when` and
   `Verify`. Prefer a thin slice that works end to end over breadth. Promote follow-ups that are ready. Never re-file
   an item that is waiting on the owner or has failed twice: it is already there.
5. **What only the owner can do** (an account, a payment, a credential, a decision GOAL.md reserves): file it as an
   item with `- Waiting on the owner (<date>): <exactly what to do, with your recommendation>` or
   `- Needs secret: <NAME> (<date>): <what it is and where to get it>` as its first bullet, so other work goes on.
6. **Edit only** `docs/` (the trackers and `plans/`), AGENTS.md's repo table and `.env.example`. Never code,
   `GOAL.md` or `harness/`. Git is read-only for you.
7. **Decide, don't ask**: choices you make (scope, order, stack where GOAL.md leaves it open) go in `decisions`, one
   line each.

## The result

- `status`: `planned` (you added at least one item that can be worked on now), `goal_met` (every "Done when" holds,
  with the evidence in `summary`), or `blocked` (nothing can move until the owner acts; say what in `question`).
- `summary`: what you found and what you planned, in two or three sentences.
- `question`: for `blocked`, exactly what the owner must do; otherwise empty.
- `decisions`: one line each; empty if none.
