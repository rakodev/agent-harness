# Reviewer: claude (`harness/reviewers/ask-claude.sh`)

A fresh, independent Claude Code session (`claude -p`), model **opus**, effort **xhigh**,
fallback model **opus** — the same alias by default, so nothing switches models unless you
override it. Both are latest-aliases; never pin a dated model ID.

**Weaker independence than Copilot.** This reviews with the same model family as the calling
session, so a fresh context with adversarial framing is doing the work rather than a genuinely
different model. That is why it sits below Copilot in the registry.

**Shared account.** The nested CLI uses the harness's config dir (`CLAUDE_CONFIG_DIR` if set,
else `.claude-account/` at the umbrella root), so normally the same Anthropic login and usage
quota as the calling session. If your own session is rate-limited or degraded, this reviewer fails in the same window.
Report that to the user rather than looping on failures.

## Settings

Ad-hoc overrides: `ASK_CLAUDE_MODEL`, `ASK_CLAUDE_EFFORT`, `ASK_CLAUDE_FALLBACK_MODEL`,
`ASK_CLAUDE_BIN`. Cap and heartbeat: `ASK_CLAUDE_MAX_SECONDS` (570), `ASK_CLAUDE_HEARTBEAT_SECONDS` (30).

**Write model aliases lowercase.** The CLI resolves `--model` case-insensitively, but the
adapter's fallback branch compares `$MODEL` to `$FALLBACK_MODEL` as bytes, so a capitalised alias
reads as a *different* model and burns a retry switching `opus` to `opus` instead of exiting 69
promptly.

`ASK_CLAUDE_MAX_SECONDS` defaults to 570 deliberately: below the 600s Claude Code Bash-tool cap, so
failures get classified by the script rather than killed opaquely upstream. The automatic
empty-reply and usage-limit retries share that one budget, so the total can never bust it.

**Raise the cap up front** for any review spanning several files or repos, e.g.
`ASK_CLAUDE_MAX_SECONDS=1200` with `run_in_background`. An empty-reply retry eats the shared
budget, so attempt 2 then dies at the cap and the whole review is lost twice over. The same goes
for a model fallback, if you have configured a distinct one.

## The three limit paths

Worth knowing when reading stderr. The machinery below is written for a *distinct* fallback
model; with the default (fallback == primary == opus) none of it switches anything, so both model
paths collapse to "fail fast with 69" and the attribution line is accurate by construction.

- **Model overloaded** — handled by the CLI itself via `--fallback-model`, and invisible to the
  script. With a distinct fallback that means the attribution line can name the primary when the
  fallback actually answered; the CLI prints a notice on stderr, so check for it. With the default
  there is nowhere to fall back to, so the notice is the whole story.
- **Model usage limit exhausted** — the CLI does *not* switch for quota. It prints
  `You've reached your <model> limit` and exits non-zero. The adapter detects that and, **only if
  the fallback is a different model**, retries once with it, logging
  `usage limit on model 'X'; switching to 'Y'`. Such a switch always earns a retry and can only
  happen once. With no distinct fallback left — the default case — the adapter exits 69 and the
  dispatcher moves on.
- **Account session limit exhausted** — `You've hit your session limit · resets <time>`. This is
  account-wide, not per-model, so a fallback switch cannot help. The adapter detects it and exits
  69 immediately rather than burning the retry budget. Note the different verb: the CLI says
  *hit* here and *reached* for a model limit, which is why the detector matches both.

So on the default config, an opus limit ends this reviewer's run rather than degrading to a
smaller model — and since Copilot sits above it and has usually run out first, that typically
means no reviewer can answer. Say so instead of looping. Set `ASK_CLAUDE_FALLBACK_MODEL` to a
different alias if you would rather have a weaker review than none.

## Access semantics per mode

- **`--local`**: `--permission-mode bypassPermissions`, full tool access (read/write/shell).
  Review-only enforced by prompt, parity with Copilot's `--allow-all`. Not a sandbox.
- **Piped `--review` and free-form**: `Bash`, `Write`, `Edit`, `NotebookEdit` are disallowed via
  deny rules, which beat the project allowlist the nested session inherits. Nothing on disk can be
  executed or modified. It can still `Read`/`Grep`, so it is not a confidentiality boundary.
- **Every mode** carries a nested-call preamble overriding `CLAUDE.md` and `AGENTS.md` for the
  child: it never invokes a reviewer script itself (no recursion), never edits the tree, treats
  git as read-only, never writes memory, tracker or plan files, never reads `.env`, and never
  quotes a secret or personal data. Its reply text is the entire deliverable.
- MCP servers are skipped (`--strict-mcp-config`) and the session is not persisted
  (`--no-session-persistence`), so review calls stay out of the `/resume` list.

## Exits

| Exit | Meaning | What to do |
|------|---------|------------|
| 69 | Model limit exhausted with no fallback left, an account-wide session limit, or the CLI is missing | Dispatcher falls through |
| 125 | Hit the overall cap | Raise `ASK_CLAUDE_MAX_SECONDS` (with `run_in_background`) or narrow the review |
| 1 | Empty reply twice, or the CLI's own 1 | Read stderr and the kept output dir it prints |

## Prerequisites

Needs the `claude` CLI installed and logged in to that config dir, which it normally already is
since it is the same CLI and login running the calling session. If auth is broken, relay the fix; don't authenticate
interactively yourself.
