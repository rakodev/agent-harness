---
description: Start the unattended loop, report on it, or stop it
argument-hint: "[stop | stop now | status]"
---

Arguments, may be empty: $ARGUMENTS

- `stop` or `stop now`: run `./agent stop` (with `now` when given), then `./agent status`, and report both.
- `status`, or the loop already runs (`./agent status` says `running`): report what `./agent status` prints, the
  items waiting on me first. Then stop.
- Otherwise run `./agent status`, then `./agent work`, and report the first pick (or that it plans first), the log
  path, and that `/work stop` stops it. Do not watch the loop.

While it runs, leave the repos alone: it commits only the files its job reports, and halts if a repo's HEAD moves
under it. My way back from what it leaves: answer a `Waiting on the owner` item by writing the decision into it and
deleting that bullet; give a `Needs secret` name with `./agent secret NAME` (the loop resumes the item itself); retry a failed item by
deleting its `Attempt` bullets.
