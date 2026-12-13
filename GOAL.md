---
autonomy: local          # local: commit locally, never push | push: also push each finished job
model: opus              # the model every agent session uses
effort: high             # low | medium | high | xhigh | max
permission_mode: auto    # auto: a classifier blocks risky actions | bypassPermissions: nothing is checked
evaluator: on            # on: a fresh session checks each job before it is committed | off
job_timeout_minutes: 180
commit_name:             # empty: git's own identity
commit_email:
---

# Goals

One `## Goal:` section per goal, the most important first: what should exist and for whom, the repos it lives in,
and how you will know it is done. `./agent init` adds one; you can also write or change them here. The loop stops
when every goal is done.

## Goal: <What should exist when the agent is done, and for whom. Run `./agent init` to fill this in.>

Repos: <the folders it lives in>

Done when:

- <Observable outcomes, each one checkable. Leave them out and the planner proposes its own.>

# Always ask me first

The agent pings your phone and waits on these, and decides everything else on its own (logged in
`docs/DECISIONS.md`). Delete a line to hand that decision over; add a line to take one back.

- Spending money: a paid plan, a purchase, anything billed.
- New accounts and credentials it cannot get itself: sign-ups, MFA, keys only you hold. It first uses what this
  computer already has (a logged-in CLI, `.env`) and creates the tokens that allows; then asks you to run
  `./agent secret NAME`.
- Anything irreversible: deleting data or repos, force-pushing, rewriting history.
- Production: deploys, releases, migrations on real data.
- Speaking for me: messages to real people, public posts, legal terms.
- Changing this file.

# Constraints and preferences

- <Stack, style, things to avoid. The agent chooses the rest and logs each choice.>
