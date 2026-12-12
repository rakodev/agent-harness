---
name: ask-reviewer
description: Get an independent second opinion on a plan, diff, answer or analysis via harness/ask-reviewer.sh, which asks the first available reviewer in its registry and falls through when one is out of quota or signed out. Use before implementing and after finishing work that carries a decision, or when the user says "ask Copilot", "ask Claude", "get a review", "second opinion" or "sanity check this".
---

# Ask a reviewer (independent second opinion)

`harness/ask-reviewer.sh` sends a prompt to an independent reviewer and prints only its reply.
`AGENTS.md` decides which work gets the loop (plans and consequential or hard-to-reverse changes);
this skill is how to run it. Run it yourself rather than offering it, and relay the reply: the
user cannot see a tool result.

## Calling it

```bash
# Work on disk: the reviewer reads the files and runs git itself
harness/ask-reviewer.sh --local "Review my uncommitted changes in <repo> (git -C <repo> diff). Context: <conventions that bear on it>."
# A draft not on disk, or a hard no-touch guarantee
git -C <repo> diff | harness/ask-reviewer.sh --review "Context: <goal, conventions>."
# Pin one reviewer, no fall-through
harness/ask-reviewer.sh --reviewer claude --local "..."
# Free-form question, no review framing
harness/ask-reviewer.sh "<question>"
```

The reviewer runs from the umbrella root, and the shared framing (`REVIEW_PREAMBLE` in
`harness/reviewers/reviewer-common.sh`) carries the review bar and has it read `AGENTS.md`,
`GOAL.md` and the touched repo's own rules; spend the prompt on the exact repo, files or diff and
the conventions that bear on the change. A free-form call gets no framing, so use `--review` to
judge a question against that bar.

**Keep it narrow.** Each adapter's watchdog (Claude 570s overall, Copilot 600s per attempt) kills
the reviewer with exit 125, which does not fall through. Name the repo and files, split a large
change by repo, and in a piped payload write "answer from the payload; do not explore the tree; at
most open" and the paths. Background a long `--local` review, or one with a raised cap
(`ASK_CLAUDE_MAX_SECONDS`, `ASK_COPILOT_MAX_SECONDS`): a foreground call is cut at 600s.

**Send whole files, or say it is a slice**, and check a "this is missing" finding against the
payload. A piped payload holds the target (BEFORE plan or AFTER diff, repo, goal), the relevant
conventions, a few bullets of intent, the diff with new files in full, what you validated, and
where to focus.

**Never edit the tree while a `--local` review runs**: the reviewer would review your half-made
change.

## Reading the outcome

stdout carries only the reply; stderr ends with the attribution line:

```
ask-reviewer: REVIEWED BY name=copilot model=<id> effort=xhigh
```

**Always tell the user which reviewer and model answered**, explicitly when it was not the first
in the registry.

| Exit | Meaning | What to do |
|------|---------|------------|
| 0 | Reply on stdout | Use it; relay the attribution |
| 69 | No reviewer available (all, or the pinned one) | Tell the user; never silently skip the loop |
| 78 | Registry config error, or `--local` inside a loop job | Fix `REVIEWERS` or `chmod +x` the adapter; in a job, review without `--local` |
| other | A reviewer ran and failed (125: its watchdog) | Read stderr; narrow the payload or pin another |

A reviewer skipped every time means quota, auth or a missing CLI: say so, so it gets fixed.

## The loop

1. **Send** the plan or diff with the relevant conventions as context.
2. **Judge each finding**: the reviewer is sometimes wrong or out of scope. Apply only what
   improves the work and fits the conventions and the user's intent.
3. **Re-send pinned** with `--reviewer <whoever answered round 1>`. The dispatcher is stateless:
   another reviewer would re-raise rejected points, and its `NO_FURTHER_FINDINGS` says nothing
   about the first. If the pinned one becomes unavailable, tell the user.
4. **Stop** on `NO_FURTHER_FINDINGS`, or when every remaining point is one you have reasoned
   through and reject. Cap at ~4 rounds.
5. **Relay** the material findings, which reviewer and model gave them, what you applied, and
   what you rejected and why. The feedback is input, not a decision.

When the user names a reviewer ("ask Copilot"), pin it; if it is unavailable, report that rather
than substitute another.

## Guardrails

- **Never paste secrets, tokens or personal data** into a prompt (Copilot sends to
  GitHub/Microsoft, Claude to Anthropic); use synthetic placeholders.
- **Review-only is instruction-deep, not a sandbox.** `--local` grants full tool access, and piped
  `--review` can still read the tree, so its findings may cite files you never sent: verify them.

## The registry

The ordered `REVIEWERS` array in `harness/ask-reviewer.sh` is the config: order is priority;
comment a line out to disable it. Copilot comes first because a different model family makes the
review independent. Details: `references/ask-copilot.md` (model id, re-pinning a retired one),
`references/ask-claude.md` (limits, knobs), `references/adding-a-reviewer.md`.
