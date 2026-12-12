#!/usr/bin/env bash
#
# ask-claude.sh — reviewer adapter for Claude (opus, xhigh) via the Claude Code CLI (`claude -p`).
#
# Usually reached through harness/ask-reviewer.sh, which picks a reviewer from its registry.
# Same interface, review framing, and NO_FURTHER_FINDINGS stop signal as every other adapter, so
# the review loop is identical whichever reviewer answers. Still fine to call directly.
#
# Defaults: model opus (latest-alias, never a dated ID), effort xhigh, fallback model opus.
# The fallback is used two ways: passed to the CLI as --fallback-model (which handles model
# OVERLOAD), and re-tried explicitly by this script when the primary model reports a USAGE
# LIMIT — the CLI does not switch models for quota, it just exits non-zero.
# Both currently resolve to opus, so neither path changes model: an overload or a usage limit
# now fails fast (exit 69) instead of retrying elsewhere. Set ASK_CLAUDE_FALLBACK_MODEL to a
# different alias to get the switching behaviour back.
# Override with env vars: ASK_CLAUDE_MODEL, ASK_CLAUDE_EFFORT, ASK_CLAUDE_FALLBACK_MODEL, ASK_CLAUDE_BIN.
#
# Usage:
#   harness/reviewers/ask-claude.sh "your prompt"
#   harness/reviewers/ask-claude.sh < plan.md
#   git -C <repo> diff | harness/reviewers/ask-claude.sh --review "Context for this diff:"
#   harness/reviewers/ask-claude.sh --local "Review my uncommitted changes in <repo>."
#
# Modes:
#   --review  prepend the reviewer framing (comment-only, stop signal) to piped text.
#   --local   full tool access (--permission-mode bypassPermissions): Claude reads files
#             and runs git itself. Review-only is enforced by prompt, not sandbox.
#   default   free-form question; can read the repo but cannot execute or write.
#
# All modes run from the umbrella root so the nested session auto-loads CLAUDE.md (which imports
# AGENTS.md and GOAL.md), under the harness's own config dir (CLAUDE_CONFIG_DIR, default
# $ROOT/.claude-account). Because AGENTS.md asks for the review loop and for bugs to be fixed on
# sight, every mode carries a nested-call preamble overriding both (the reviewer must never
# recurse into another reviewer script or edit the tree). Non---local modes additionally disallow
# Bash/Write/Edit/NotebookEdit — deny rules beat the project allowlist the nested session would
# otherwise inherit — so nothing on disk can be executed or touched.
#
# Watchdog: a hard overall cap shared by all attempts (ASK_CLAUDE_MAX_SECONDS, default 570
# — below the 600s Claude Code Bash-tool cap so failures get classified here, not killed
# opaquely upstream; raise it for run_in_background calls) with process-group kill, stderr
# heartbeats every ASK_CLAUDE_HEARTBEAT_SECONDS (default 30), and one automatic retry on an
# empty reply (only when enough budget remains).
# No stall detection: that machinery in ask-copilot.sh exists for a Copilot-CLI-specific
# early-startup hang with no claude equivalent. stdout carries ONLY Claude's reply.
#
# Exit codes follow the adapter contract in harness/reviewers/reviewer-common.sh (69 = unavailable).
#
# When both args and stdin are given, args come first, then a blank line, then stdin.
#
# Prereqs: the Claude Code CLI (`claude`) installed and logged in to that config dir — normally
# the same CLI and account running the calling session, so it shares that auth and usage quota.
#
# NOTE: this sends your prompt to Anthropic. Never paste secrets, tokens, or personal data.
# Paste only the code/plan under review.

set -euo pipefail

# --- Resolve the umbrella root (follow symlinks) and run from there so CLAUDE.md and AGENTS.md load.
# Must precede the source below, which is why this block cannot live in the shared lib.
_src="${BASH_SOURCE[0]}"
while [ -L "$_src" ]; do
  _dir="$(cd -P "$(dirname "$_src")" && pwd)"
  _src="$(readlink "$_src")"
  case "$_src" in /*) ;; *) _src="$_dir/$_src" ;; esac
done
SELF_DIR="$(cd -P "$(dirname "$_src")" && pwd)"
ROOT="$(cd -P "$SELF_DIR/../.." && pwd)"   # assumes harness/reviewers/; update if this moves depth

REVIEWER_NAME=ask-claude
# Sourced as a sibling rather than via ROOT, so moving this folder never breaks the LOAD (ROOT
# itself still hard-codes the depth above, and feeds the cd below, so keep the two in step).
# shellcheck source=reviewer-common.sh
. "$SELF_DIR/reviewer-common.sh"

# Lowercase deliberately: the usage-limit branch below compares MODEL to FALLBACK_MODEL as bytes,
# so a capitalised alias would read as a different model and burn a retry switching opus->opus.
MODEL="${ASK_CLAUDE_MODEL:-opus}"
EFFORT="${ASK_CLAUDE_EFFORT:-xhigh}"
FALLBACK_MODEL="${ASK_CLAUDE_FALLBACK_MODEL:-opus}"
MAX_SECONDS="${ASK_CLAUDE_MAX_SECONDS:-570}"
HEARTBEAT_SECONDS="${ASK_CLAUDE_HEARTBEAT_SECONDS:-30}"
POLL_SECONDS=5

# Applied in EVERY mode: the nested session auto-loads CLAUDE.md and AGENTS.md, whose review-loop
# and fix-on-sight rules must not apply to a one-shot reviewer call (recursion / tree edits).
NESTED_PREAMBLE="You are running as a one-shot nested consultation call from another Claude Code session, \
launched from the root of this project's harness: an umbrella folder whose top-level folders are separate \
git repos (its CLAUDE.md, AGENTS.md and GOAL.md are loaded; their conventions are your context). A repo's \
own CLAUDE.md or AGENTS.md, if it has one, holds that repo's rules. Overrides for this call, taking \
precedence over every CLAUDE.md and AGENTS.md: this call itself IS the requested second opinion, so never \
invoke harness/ask-reviewer.sh, harness/reviewers/ask-copilot.sh, harness/reviewers/ask-claude.sh, or any \
review loop yourself; do not modify the working tree in any way (no edits/creates/deletes, whatever a \
CLAUDE.md or AGENTS.md says about fixing bugs yourself); treat git as strictly read-only (no \
add/stash/checkout/restore/commit/tag/push); do not write to memory, tracker, or plan files; never read \
.env and never quote a secret, token or personal data. Your reply text is the entire deliverable — answer \
or report in text only, never by making changes."

# Extra framing for --local mode: full tool access; the deliverable is still only a review.
LOCAL_PREAMBLE="You have full local tool access for this call: read any file in the umbrella and its \
repos, search, and run read-only commands, including git inside the relevant repo (each top-level folder \
is its own git repo, ignored by the umbrella, e.g. 'git -C app diff'). Investigate as deeply as you like \
before answering, but never build, run, install, deploy or release anything, and never start or stop an \
app or service: a reviewer only reads, and those reach beyond the working tree."

# An explicitly-set ASK_CLAUDE_BIN that is wrong is a config error to report, not an absent CLI
# to route around, so it stays exit 1 while a genuinely missing CLI is exit 69.
if [ -n "${ASK_CLAUDE_BIN:-}" ]; then
  [ -x "$ASK_CLAUDE_BIN" ] || reviewer_die "ASK_CLAUDE_BIN is set but not executable: $ASK_CLAUDE_BIN"
  CLAUDE_BIN="$ASK_CLAUDE_BIN"
else
  CLAUDE_BIN="$(command -v claude 2>/dev/null || true)"
  [ -n "$CLAUDE_BIN" ] || reviewer_die_unavailable "claude CLI not found on PATH. Install Claude Code or set ASK_CLAUDE_BIN."
fi

# --- Build the prompt from args and/or stdin (optional --review/--local framing). ---
REVIEW=0
LOCAL=0
while :; do
  case "${1:-}" in
    --review) REVIEW=1; shift ;;
    --local)  LOCAL=1; REVIEW=1; shift ;;   # local mode implies review framing
    *) break ;;
  esac
done

ARGS_TEXT="${*:-}"
STDIN_TEXT="$(reviewer_read_stdin)"
reviewer_build_body "$ARGS_TEXT" "$STDIN_TEXT"
BODY="$REVIEWER_BODY"

if [ "$LOCAL" = "1" ]; then
  PROMPT="$NESTED_PREAMBLE"$'\n\n'"$REVIEW_PREAMBLE"$'\n\n'"$LOCAL_PREAMBLE"$'\n\n---\n\n'"$BODY"
elif [ "$REVIEW" = "1" ]; then
  PROMPT="$NESTED_PREAMBLE"$'\n\n'"$REVIEW_PREAMBLE"$'\n\n---\n\n'"$BODY"
else
  PROMPT="$NESTED_PREAMBLE"$'\n\n---\n\n'"$BODY"
fi

cd "$ROOT"

# --strict-mcp-config: skip the project's MCP servers — startup weight a review call never
# needs. --no-session-persistence: keep review calls out of the /resume list.
CLAUDE_ARGS=(-p --model "$MODEL" --effort "$EFFORT" --strict-mcp-config --no-session-persistence)
[ -n "$FALLBACK_MODEL" ] && CLAUDE_ARGS+=(--fallback-model "$FALLBACK_MODEL")

# Rewrite the --model value in place (by position, not index) so the retry below can
# switch models without rebuilding the whole array.
set_model_arg() {
  local i
  for i in "${!CLAUDE_ARGS[@]}"; do
    if [ "${CLAUDE_ARGS[$i]}" = "--model" ]; then CLAUDE_ARGS[$((i + 1))]="$1"; return 0; fi
  done
  return 1
}

# True when an attempt failed because a usage limit is exhausted. Two phrasings are observed and
# the difference decides what to do about it:
#   "You've reached your <model> limit"          -> model-specific; the fallback model may work
#   "You've hit your session limit · resets <t>" -> account-wide; a model switch cannot help
# out.txt is model-authored text, so require the notice to BE essentially the whole of a tiny
# stdout (the real ones are ~60 bytes and the only thing printed) rather than merely appear in
# it — otherwise a review that discusses usage limits, plus any non-zero exit, would burn an
# attempt on a misdiagnosis. stderr carries no model prose, so a plain match is enough there.
_matches_notice_stdout() {
  local adir="$1" pattern="$2" bytes
  bytes=$(( $(wc -c < "$adir/out.txt" 2>/dev/null || echo 0) ))
  [ "$bytes" -le 200 ] && grep -qiE "$pattern" "$adir/out.txt" 2>/dev/null
}

_matches_notice() {
  local adir="$1" pattern="$2"
  _matches_notice_stdout "$adir" "$pattern" && return 0
  grep -qiE "$pattern" "$adir/err.txt" 2>/dev/null
}

_is_usage_limit_notice() { _matches_notice "$1" "(reached|hit) your .*limit"; }

# stdout-only variant, for the exit-0 guard below. A successful run legitimately writes notices to
# stderr while out.txt holds a large delivered reply, so matching stderr there would throw away a
# finished review -- exactly the failure gated out of ask-copilot's shape A.
_is_usage_limit_on_stdout() { _matches_notice_stdout "$1" "(reached|hit) your .*limit"; }

# Account-wide rather than model-specific, so retrying on the fallback model is pointless.
_is_session_limit_notice() { _matches_notice "$1" "session limit"; }

# Surface whichever stream carried a notice; the "resets <time>" detail is the one thing the
# caller needs to decide when to retry.
_tail_streams() {
  local adir="$1"
  [ -s "$adir/out.txt" ] && tail -c 200 "$adir/out.txt" >&2 || true
  [ -s "$adir/err.txt" ] && tail -c 500 "$adir/err.txt" >&2 || true
  return 0
}
if [ "$LOCAL" = "1" ]; then
  # Full access (parity with ask-copilot --local/--allow-all); review-only by prompt.
  CLAUDE_ARGS+=(--permission-mode bypassPermissions --disallowedTools "AskUserQuestion")
else
  # Deny rules beat the inherited project allowlist, so non-local modes genuinely cannot
  # execute or write — reads/greps stay available.
  CLAUDE_ARGS+=(--disallowedTools "Bash,Write,Edit,NotebookEdit,AskUserQuestion")
fi

# Prompt via temp file (not argv: ARG_MAX, process listings) fed through stdin.
_tmpbase="${TMPDIR:-/tmp}"
RUNDIR="$(mktemp -d "${_tmpbase%/}/ask-claude.XXXXXX")"
printf '%s' "$PROMPT" > "$RUNDIR/prompt.txt"

CL_PGID=""
cleanup() {
  [ -n "$CL_PGID" ] && kill -TERM -- $(reviewer_group_target "$CL_PID" "$CL_PGID") 2>/dev/null || true
}
trap cleanup INT TERM EXIT

SCRIPT_START=$(date +%s)
attempt=1
while :; do
  ADIR="$RUNDIR/attempt$attempt"
  mkdir -p "$ADIR"

  # env -u: don't leak the calling session's nested-session markers into the child CLI.
  # CLAUDE_CONFIG_DIR: the harness's own login unless the caller already chose one.
  # Job control for this launch alone, so claude gets a process group of its own, killable as a unit, and no
  # pipeline below asks for one. A sandbox can refuse setpgid: the braces drop bash's "child setpgid" notice,
  # and the kill helpers fall back.
  set -m
  { env -u CLAUDECODE -u CLAUDE_CODE_ENTRYPOINT CLAUDE_CONFIG_DIR="${CLAUDE_CONFIG_DIR:-$ROOT/.claude-account}" \
      "$CLAUDE_BIN" "${CLAUDE_ARGS[@]}" \
      < "$RUNDIR/prompt.txt" > "$ADIR/out.txt" 2> "$ADIR/err.txt" & } 2>/dev/null
  CL_PID=$!
  set +m
  CL_PGID="$(ps -o pgid= -p "$CL_PID" 2>/dev/null | tr -d '[:space:]' || true)"
  [ -n "$CL_PGID" ] || CL_PGID="$CL_PID"
  echo "ask-claude: attempt $attempt started (pid $CL_PID, model $MODEL/$EFFORT)" >&2

  START_TS=$(date +%s)
  LAST_BEAT=$START_TS
  KILL_REASON=""
  while kill -0 "$CL_PID" 2>/dev/null; do
    sleep "$POLL_SECONDS"
    NOW=$(date +%s)
    ELAPSED=$((NOW - START_TS))
    # The cap is per invocation, not per attempt, so a retry can never bust it.
    if [ $((NOW - SCRIPT_START)) -ge "$MAX_SECONDS" ]; then
      KILL_REASON="cap"; break
    fi
    if [ $((NOW - LAST_BEAT)) -ge "$HEARTBEAT_SECONDS" ]; then
      echo "ask-claude: attempt $attempt alive, ${ELAPSED}s elapsed" >&2
      LAST_BEAT=$NOW
    fi
  done

  if [ -n "$KILL_REASON" ]; then
    echo "ask-claude: attempt $attempt hit the ${MAX_SECONDS}s cap — killing claude (pgid $CL_PGID)" >&2
    reviewer_kill_group "$CL_PID" "$CL_PGID"
  fi
  RC=0; wait "$CL_PID" 2>/dev/null || RC=$?
  CL_PGID=""

  # 69 and 124 are both dispatcher-reserved. A raw child exit that happens to use one must never
  # be mistaken for it. This adapter has no stall machinery, so any 124 from it is a leak.
  case "$RC" in "$REVIEWER_EX_UNAVAILABLE"|124) RC=1 ;; esac

  # If a usage-limit notice ever arrives on stdout with exit 0 -- the shape ask-copilot already
  # sees -- the success branch below would hand it back as if it were the review. Force it into
  # the classification below, which already knows how to switch models or report this reviewer
  # as out. Today the CLI exits non-zero for this, so the guard is symmetry, not a live fix.
  if [ -z "$KILL_REASON" ] && [ "$RC" -eq 0 ] && _is_usage_limit_on_stdout "$ADIR"; then
    RC=1
  fi

  if [ -z "$KILL_REASON" ] && [ "$RC" -eq 0 ] && grep -q '[^[:space:]]' "$ADIR/out.txt" 2>/dev/null; then
    cat "$ADIR/out.txt"
    # Surface CLI notices (e.g. a fallback to the opus model) so they are never silent.
    [ -s "$ADIR/err.txt" ] && tail -c 2048 "$ADIR/err.txt" >&2 || true
    # $MODEL tracks this script's own usage-limit switch. The CLI's internal --fallback-model
    # swap for OVERLOAD is invisible to us and stays a stderr notice only.
    reviewer_report_result claude "$MODEL" "$EFFORT"
    rm -rf "$RUNDIR"
    exit 0
  fi

  # Attempt failed: classify, report, and decide on the automatic retry.
  RETRYABLE=0
  SWITCHED_MODEL=0
  # A usage limit is not tied to one exit code (observed: the notice is the whole of stdout
  # with exit 1, but an empty reply on exit 0 would look the same to the branch below), so
  # test for it BEFORE classifying. The CLI's own --fallback-model covers model OVERLOAD,
  # not quota, so without this the retry re-runs the same exhausted model and is certain to
  # fail again. Can fire at most once — afterwards MODEL == FALLBACK_MODEL blocks the test.
  if [ "$KILL_REASON" != "cap" ] && _matches_notice_stdout "$ADIR" "not logged in"; then
    echo "ask-claude: this Claude account is not logged in" >&2
    exit "$REVIEWER_EX_UNAVAILABLE"
  elif [ "$KILL_REASON" != "cap" ] && _is_session_limit_notice "$ADIR"; then
    # Account-wide limit: every model is out until it resets, so report unavailable immediately
    # rather than burning the retry budget switching to a fallback that cannot work either.
    echo "ask-claude: account session limit reached; a model switch cannot help" >&2
    _tail_streams "$ADIR"
    echo "ask-claude: output kept at $ADIR" >&2
    exit "$REVIEWER_EX_UNAVAILABLE"
  elif [ "$KILL_REASON" != "cap" ] && [ -n "$FALLBACK_MODEL" ] && [ "$MODEL" != "$FALLBACK_MODEL" ] &&
     _is_usage_limit_notice "$ADIR" && set_model_arg "$FALLBACK_MODEL"; then
    WHY="usage limit on model '$MODEL'; switching to '$FALLBACK_MODEL'"
    MODEL="$FALLBACK_MODEL"
    SWITCHED_MODEL=1
    RETRYABLE=1
    [ "$RC" -eq 0 ] && RC=1
  elif [ "$KILL_REASON" != "cap" ] && _is_usage_limit_notice "$ADIR"; then
    # Limit hit with no model left to switch to: this reviewer is out, so say so with the
    # reserved code and let the dispatcher move to the next one.
    echo "ask-claude: usage limit exhausted on model '$MODEL' with no fallback left" >&2
    _tail_streams "$ADIR"
    echo "ask-claude: output kept at $ADIR" >&2
    exit "$REVIEWER_EX_UNAVAILABLE"
  elif [ "$KILL_REASON" = "cap" ]; then
    RC=125; WHY="still running at the ${MAX_SECONDS}s cap (raise ASK_CLAUDE_MAX_SECONDS — use run_in_background for big --local reviews — or narrow the review)"
  elif [ "$RC" -eq 0 ]; then
    RC=1; WHY="exited 0 but produced an empty reply"; RETRYABLE=1
  else
    WHY="claude exited with code $RC"
  fi
  echo "ask-claude: attempt $attempt failed: $WHY" >&2
  [ -s "$ADIR/err.txt" ] && tail -c 2048 "$ADIR/err.txt" >&2 || true
  echo "ask-claude: output kept at $ADIR" >&2

  # A model switch always earns a retry, even on attempt 2: it is the retry most likely to
  # succeed (different model), and it can only happen once, so this cannot loop.
  if [ "$RETRYABLE" -eq 1 ] && { [ "$attempt" -eq 1 ] || [ "$SWITCHED_MODEL" -eq 1 ]; }; then
    NOW=$(date +%s)
    if [ $((MAX_SECONDS - (NOW - SCRIPT_START))) -ge 60 ]; then
      echo "ask-claude: retrying with the remaining budget..." >&2
      attempt=$((attempt + 1))
      continue
    fi
    echo "ask-claude: not retrying — under 60s of the ${MAX_SECONDS}s budget left" >&2
  fi

  exit "$RC"
done
