# Backlog

The work toward `GOAL.md`, one `###` item each. Priority first (P0 broken or unsafe, P1 the next step toward a goal,
P2 polish), then file order: the top pickable item is the next job. The planner adds items when this runs dry.

Each item is a small, verifiable step: one job's worth. Its `Done when` is the contract the evaluator checks.

```markdown
### P1 - <repo>: <title, imperative>
- Why: <the problem, or which goal it moves and how>
- Done when: <observable outcomes, each one checkable>
- Verify: <the commands or checks that prove it>
```

The loop manages these bullets; the owner may edit or delete them:

- `- Status: In progress (<agent>, <date>)`: claimed; nobody else takes it.
- `- Waiting on the owner (<date>): <question>`: answer by writing the decision into the item, then delete the bullet.
- `- Needs secret: <NAME> (<date>): <why>`: run `./agent secret NAME`; the loop removes the bullet itself.
- `- Attempt (<date>): <reason>`: a failed try; two of them and the loop skips it until you delete them.
- `- Stopped (<date>): ...`: the loop was stopped or died mid-job; it picks the item up again.

A try that did not finish leaves its changes in a git stash the bullet names, so the next try can reuse them
(`git -C <repo> stash list`). The loop commits this file, the archive, the decisions log, `.env.example` and
`.claude/memory/` with each job, your own edits to them included.

## Items
