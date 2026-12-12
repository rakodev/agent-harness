# Adding a third or fourth reviewer

Two files change: a new `harness/reviewers/ask-<name>.sh` adapter, and one line in the `REVIEWERS` array at
the top of `harness/ask-reviewer.sh`. Nothing else in the loop, the skill, or `AGENTS.md` needs to
know the new reviewer exists.

Prefer a **different model family** from the ones already wired. The whole value of the loop is a
reviewer that fails differently from the calling session; a third reviewer from a family already
in the registry mostly buys quota headroom, not independence.

## The adapter contract

An adapter takes `--local` / `--review` / no flag, plus prompt text as args and/or stdin, and
prints **only the reviewer's reply on stdout**. Everything else goes to stderr.

| Exit | Meaning | Dispatcher action |
|------|---------|-------------------|
| 0 | Reply on stdout | Done |
| 69 | Unavailable: quota, auth, or CLI missing | Note on stderr, try the next reviewer |
| 124 | Persistent startup stall after the adapter's own retry | Loud note, try the next reviewer |
| anything else | The reviewer ran and failed | Stop and report |

Four rules that are easy to get wrong:

- **Never leak a raw child exit of 69 or 124.** Remap both
  (`case "$RC" in "$REVIEWER_EX_UNAVAILABLE"|124) RC=1 ;; esac`), or an unrelated crash reads as
  unavailability, or as a stall nobody detected, and the dispatcher silently moves on while
  reporting a cause that never happened. Set 124 deliberately only if your adapter really does
  detect a startup stall and retry.
- **Gate a quota-signature match on a non-zero exit** unless the signature genuinely appears on a
  successful run. A successful review often writes unrelated warnings to stderr, and an ungated
  substring match there throws the review away and misreports it as quota exhaustion.
- **Detect the CLI's quota signature explicitly**, before the success branch. Some CLIs report an
  exhausted quota on **stdout with exit 0**, which otherwise gets handed back as if it were review
  findings. Size-bound any such check so a review that merely *discusses* quotas isn't misread.
- **An explicitly-set-but-broken `*_BIN` override is exit 1, not 69.** That is a config error to
  report, not an absent CLI to route around.

## Skeleton

```bash
#!/usr/bin/env bash
set -euo pipefail

# Resolve own real path first: it locates the lib, so it cannot live behind the source.
# The loop follows symlinks (adapters may be linked into ~/.local/bin).
_src="${BASH_SOURCE[0]}"
while [ -L "$_src" ]; do
  _dir="$(cd -P "$(dirname "$_src")" && pwd)"
  _src="$(readlink "$_src")"
  case "$_src" in /*) ;; *) _src="$_dir/$_src" ;; esac
done
SELF_DIR="$(cd -P "$(dirname "$_src")" && pwd)"
ROOT="$(cd -P "$SELF_DIR/../.." && pwd)"   # harness/reviewers/ -> umbrella root

REVIEWER_NAME=ask-<name>
. "$SELF_DIR/reviewer-common.sh"           # sibling, so moving this folder never breaks it

# ... locate the CLI (reviewer_die_unavailable when missing), parse --review/--local ...

ARGS_TEXT="${*:-}"
STDIN_TEXT="$(reviewer_read_stdin)"
reviewer_build_body "$ARGS_TEXT" "$STDIN_TEXT"

# Compose: REVIEW_PREAMBLE (from the lib, shared by every reviewer) + your own
# local/nested framing + "$REVIEWER_BODY". Run the CLI from "$ROOT" so it picks up AGENTS.md.
# On success: print the reply on stdout, then reviewer_report_result <name> <model> <effort>.
```

Use the lib for everything it already provides: `REVIEW_PREAMBLE` (single-sourced on purpose, it
*is* the review bar), `reviewer_read_stdin`, `reviewer_build_body`, `reviewer_die`,
`reviewer_die_unavailable`, `reviewer_file_size`, `reviewer_kill_group`, `reviewer_report_result`.
Carry the local-mode guardrails of the existing adapters' `LOCAL_PREAMBLE` (no tree changes, no
builds or launches, no `.env` or secret reads) into the new one.

Write your own run/watchdog loop. Those are deliberately not shared: each CLI fails differently,
and parameterising them would mean a plugin system inside bash.

`chmod +x` the new adapter, or the dispatcher exits 78 with a registry error.

## Verifying it

Stub the CLI rather than burning real quota. A stub that `exec cat`s echoes the assembled prompt
back as the "reply", which proves prompt assembly and stdin replay in one call:

```bash
printf '#!/bin/sh\nexec cat\n' > /tmp/stub-echo && chmod +x /tmp/stub-echo
printf 'DIFF_MARKER\n' | <NAME>_BIN=/tmp/stub-echo harness/ask-reviewer.sh --reviewer <name> --review "CTX_MARKER"
```

Both markers must appear in stdout. Then check the quota path: a stub reproducing the CLI's real
quota signature must make the dispatcher print `skipping <name>` and move on, not stop.

## Candidates

- **Gemini CLI** (Google): a third family, and its free tier is the natural answer to quota
  exhaustion. Verify current limits when wiring, don't assume them.
- **OpenAI Codex CLI**: a third family; the commented-out `codex` line in the registry is its slot.
  If the OS flags the installed binary as malware, do not wire it, and do not clear the quarantine
  attribute to work around it.
