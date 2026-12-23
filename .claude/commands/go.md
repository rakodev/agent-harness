---
description: Do the confirmed job to the end, verify it, and close it out
argument-hint: "[optional job or extra instruction]"
---

Go ahead and do it. Extra instruction or scope, may be empty: $ARGUMENTS

**What "it" is**: the job `$ARGUMENTS` names, else the one I just confirmed (usually the `/next` pick), and nothing
adjacent. If neither names one job, ask me which. Claim it first if nobody did.

**Do the whole item**, the way `harness/JOB.md` describes for the loop, with two differences: I am here, so a
decision GOAL.md reserves for me is one question (then carry on), and you commit it yourself once it is closed out.

1. Read the item and any plan it links, then the code: an item goes stale. One that needs a design gets one first,
   in `docs/plans/`, then is built in the same run.
2. Build it, prove its Done when the way a user would, and get `./check.sh` green. Before the next part of a
   multi-part item, tick what is done in the item or its plan: the file on disk is the run's memory.
3. For a consequential change, have a fresh sub-agent check it against the Done when, briefed with
   `harness/EVALUATE.md`, and fix what it finds.
4. Close out in one edit: remove the item from `docs/BACKLOG.md` and add `### <date> - <title>` with Summary and
   Verification at the top of `docs/ARCHIVE.md`'s Done list. Log the choices you made in `docs/DECISIONS.md`.
5. Commit, one commit per repo you touched, only the files you changed, never pushing. If `./agent status` says the
   loop is running, leave it uncommitted and say so: the loop halts when a HEAD moves under it.

Report once, at the end: what changed, how it was verified, decisions taken, bugs fixed or filed.
