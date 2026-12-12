---
description: Pick and claim the next backlog item, explain it, then wait for a go
argument-hint: "[optional topic or repo]"
---

Tell me the next job and what it is worth, then **stop and wait for my go**. Do not start it.

1. Release this session's earlier `/next` pick if I never started it.
2. List the open items: `grep -n -A4 '^### P[0-2] - ' docs/BACKLOG.md`. The first pickable item wins: highest
   priority, then file order; skip items that are claimed or carry a Waiting, Needs secret or two Attempt bullets.
   `$ARGUMENTS` naming a topic or repo limits the pick to matching items. Nothing pickable: say so, and offer `/plan`.
3. Claim it: re-read the item, add `- Status: In progress (<you>, <date>)` as its first bullet.
4. Tell me, in four short blocks: **Next** (priority and title), **Why** (from the item; say so if it states no
   reason), **Done when** (as filed), **Step** (what it touches, and any decision it needs from me). Then stop.

If I decline or ask for something else, release the claim.
