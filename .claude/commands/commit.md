---
description: Commit every repo's changes locally, one commit per repo, never pushing
argument-hint: "[optional repo]"
---

Typing this command is my instruction to commit; do not ask again. Scope: `$ARGUMENTS`, else every repo (this
harness and each top-level folder with its own `.git`).

1. If `./agent status` says the loop is running, commit nothing: it halts when a HEAD moves under it. Say so, and
   that `/work stop` ends it after the current job.
2. One call reads every repo in scope: `git -C <repo> status --short --branch`, `git -C <repo> diff --stat HEAD`,
   `git -C <repo> log -5 --format=%s`. Skip clean repos.
3. Read what would be committed (`git -C <repo> diff HEAD` and the new files) for credentials and secret values:
   keys, tokens, passwords, private keys. Name a path that has one, never the value.
4. Stop a repo (report it, go on with the next) only for: a merge, rebase or cherry-pick in progress, a detached
   HEAD, or a secret found in step 3.
5. One call commits each repo: `git -C <repo> add -A && git -C <repo> commit -m "<message>"`. The message follows
   the repo's own style: an imperative subject of at most 72 characters, then at most four bullets. No AI
   attribution, no `Co-Authored-By`.
6. Report one line per repo: repo, branch, short sha, file count, subject. Never push, tag, amend or rewrite history.
