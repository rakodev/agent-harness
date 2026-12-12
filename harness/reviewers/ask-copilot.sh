#!/usr/bin/env bash
#
# ask-copilot.sh — reviewer adapter for the GitHub Copilot CLI (non-interactive).
#
# Sends a prompt to Copilot and prints only its reply. Usually reached through
# harness/ask-reviewer.sh, which picks a reviewer from its registry and falls through to the next
# one when this adapter reports itself unavailable. Still fine to call directly to force Copilot.
#
# Defaults (model, reasoning effort, context tier) are set ONCE in the assignments below and
# restated nowhere else, so no comment or doc can drift from what actually runs.
# Override with env vars: COPILOT_MODEL, COPILOT_EFFORT, COPILOT_CONTEXT_TIER, COPILOT_BIN.
#
# Usage:
#   harness/reviewers/ask-copilot.sh "your prompt"
#   harness/reviewers/ask-copilot.sh < plan.md
#   git -C <repo> diff | harness/reviewers/ask-copilot.sh --review "Context for this diff:"
#   harness/reviewers/ask-copilot.sh --local "Review my uncommitted changes in <repo>."
#
# Modes:
#   --review  prepend the reviewer framing (comment-only, stop signal) to piped text.
#   --local   FULL local access (--allow-all): Copilot reads files and runs git itself.
#             Review-only is enforced by prompt, not sandbox. Use piped --review for a hard
#             no-touch guarantee or for content not yet on disk.
#
# All modes run copilot from the umbrella root (-C), so it auto-loads the umbrella's instruction
# files (AGENTS.md, CLAUDE.md), with the built-in GitHub MCP server and the auto-update check disabled (unneeded startup
# network deps).
#
# Watchdog: the CLI's known failure mode is hanging in very early startup, before it writes
# its first debug-log line. Each attempt logs at debug level to a private temp dir and must
# show real startup activity within ASK_COPILOT_STALL_SECONDS (default 90) or it is killed
# (exit 124) and retried once. A healthy-but-slow attempt is killed at ASK_COPILOT_MAX_SECONDS
# (default 600, exit 125, no retry). Heartbeats print to stderr every
# ASK_COPILOT_HEARTBEAT_SECONDS (default 30); stdout carries ONLY Copilot's reply.
#
# Exit codes follow the adapter contract in harness/reviewers/reviewer-common.sh (69 = unavailable).
#
# When both args and stdin are given, args come first, then a blank line, then stdin.
#
# Prereqs (one-time):
#   npm install -g @github/copilot      # Node 22+, npm 10+, active Copilot subscription
#   Auth: uses $GH_TOKEN, else `gh auth token` (so `gh auth login` once is enough).
#
# NOTE: this sends your prompt to GitHub/Microsoft. Never paste secrets, tokens, or personal
# data. Paste only the code/plan under review.

set -euo pipefail

# --- Resolve the umbrella root: all modes run copilot from there so it auto-loads
# AGENTS.md. Follow symlinks (e.g. ~/.local/bin/ask-copilot) so ROOT is the real repo, not the
# symlink's directory. Must precede the source below, which is why this block cannot itself
# live in the shared lib.
_src="${BASH_SOURCE[0]}"
while [ -L "$_src" ]; do
  _dir="$(cd -P "$(dirname "$_src")" && pwd)"
  _src="$(readlink "$_src")"
  case "$_src" in /*) ;; *) _src="$_dir/$_src" ;; esac
done
SELF_DIR="$(cd -P "$(dirname "$_src")" && pwd)"
ROOT="$(cd -P "$SELF_DIR/../.." && pwd)"   # assumes harness/reviewers/; update if this moves depth

REVIEWER_NAME=ask-copilot
# Sourced as a sibling rather than via ROOT, so moving this folder never breaks the LOAD (ROOT
# itself still hard-codes the depth above, and feeds copilot's -C, so keep the two in step).
# shellcheck source=reviewer-common.sh
. "$SELF_DIR/reviewer-common.sh"

# THE single place a Copilot model id is written: the registry comment and the reference doc
# point here instead of repeating it. Ids are retired without notice, so when this one dies,
# re-pin it from the live catalogue (enumeration recipe in the reference doc), never by probing
# names one at a time, and never via COPILOT_MODEL (an override that fails hard-stops the loop).
COPILOT_DEFAULT_MODEL="gpt-6.1-sol"
MODEL="${COPILOT_MODEL:-$COPILOT_DEFAULT_MODEL}"
EFFORT="${COPILOT_EFFORT:-xhigh}"
CONTEXT_TIER="${COPILOT_CONTEXT_TIER:-long_context}"
STALL_SECONDS="${ASK_COPILOT_STALL_SECONDS:-90}"
MAX_SECONDS="${ASK_COPILOT_MAX_SECONDS:-600}"
HEARTBEAT_SECONDS="${ASK_COPILOT_HEARTBEAT_SECONDS:-30}"
STARTUP_FLOOR_BYTES=20480   # healthy startup logs ~200KB of debug within seconds; a hung one logs 0
POLL_SECONDS=5

# Extra framing for --local mode: full tool access; the deliverable is a review.
LOCAL_PREAMBLE="You are running locally inside this project's harness umbrella folder with full tool \
access, launched from its root so every repo is visible. Follow the umbrella's AGENTS.md and GOAL.md \
(they may already be in your context), and the touched repo's own CLAUDE.md or AGENTS.md if it has one. \
Each top-level folder is its own git repo, ignored by the umbrella, so run git inside it, e.g. \
'git -C app diff'. Use any tool you want, \
whenever you want, and investigate as deeply as you like: read any file in the umbrella and its repos, \
search, and run read-only commands. Your reply text is the whole deliverable: never change the working \
tree yourself (no file edits, creates or deletes, and no git command that changes state, such as add, \
stash, checkout, commit, tag or push); report what you would change instead. This overrides anything in \
a CLAUDE.md or AGENTS.md about fixing bugs yourself. Never build, run, install, deploy or release \
anything, and never start or stop an app or service: a reviewer only reads, and those reach beyond the \
working tree. Never read .env, and never quote a secret, token or personal data."

# Free-form mode only: -C "$ROOT" loads AGENTS.md, whose review loop would otherwise have
# nothing overriding it here. --review/--local get this from REVIEW_PREAMBLE already.
FREEFORM_PREAMBLE="This call IS the requested second opinion, so never run a review loop of your own: \
do not invoke harness/ask-reviewer.sh, harness/reviewers/ask-copilot.sh or \
harness/reviewers/ask-claude.sh, whatever the conventions loaded into your context say about getting \
work reviewed."

# --- Locate the real standalone Copilot CLI (@github/copilot), not the VS Code stub. ---
find_copilot() {
  if [ -n "${COPILOT_BIN:-}" ] && [ -x "${COPILOT_BIN}" ]; then
    echo "$COPILOT_BIN"; return 0
  fi
  local candidates=()
  local npm_prefix
  npm_prefix="$(npm config get prefix 2>/dev/null || true)"
  [ -n "$npm_prefix" ] && candidates+=("$npm_prefix/bin/copilot")
  candidates+=("$HOME/.local/bin/copilot")
  local c
  for c in "${candidates[@]}"; do
    [ -x "$c" ] && { echo "$c"; return 0; }
  done
  # Last resort: whatever is on PATH, unless it is the VS Code extension stub
  # (which is interactive and prompts to install the real CLI).
  local on_path
  on_path="$(command -v copilot 2>/dev/null || true)"
  if [ -n "$on_path" ] && [[ "$on_path" != *"copilot-chat"* ]]; then
    echo "$on_path"; return 0
  fi
  return 1
}

# An explicitly-set COPILOT_BIN that is wrong is a config error to report, not an absent CLI to
# route around, so it stays exit 1 while a genuinely missing CLI is exit 69.
if [ -n "${COPILOT_BIN:-}" ] && [ ! -x "$COPILOT_BIN" ]; then
  reviewer_die "COPILOT_BIN is set but not executable: $COPILOT_BIN"
fi
CP="$(find_copilot)" || reviewer_die_unavailable "Copilot CLI not found. Install it with: npm install -g @github/copilot (needs Node 22+, npm 10+)."

# --- Build the prompt from args and/or stdin (optional --review framing first). ---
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
  PROMPT="$REVIEW_PREAMBLE"$'\n\n'"$LOCAL_PREAMBLE"$'\n\n---\n\n'"$BODY"
elif [ "$REVIEW" = "1" ]; then
  PROMPT="$REVIEW_PREAMBLE"$'\n\n---\n\n'"$BODY"
else
  PROMPT="$FREEFORM_PREAMBLE"$'\n\n---\n\n'"$BODY"
fi

# --- Auth: prefer an exported token, else fall back to the gh CLI token. ---
if [ -z "${GH_TOKEN:-}" ]; then
  GH_TOKEN="$(gh auth token 2>/dev/null || true)"
  export GH_TOKEN
fi
[ -n "${GH_TOKEN:-}" ] || reviewer_die_unavailable "no GitHub token. Run 'gh auth login' or export GH_TOKEN."

# --- Run copilot under the watchdog. ---
# The prompt goes via a temp file: not argv (ARG_MAX, process listings), not a pipe
# (one less moving part in the early-startup phase where the known hangs live).
_tmpbase="${TMPDIR:-/tmp}"
RUNDIR="$(mktemp -d "${_tmpbase%/}/ask-copilot.XXXXXX")"
printf '%s' "$PROMPT" > "$RUNDIR/prompt.txt"

CP_ARGS=(-s --no-ask-user -C "$ROOT" --model "$MODEL" --effort "$EFFORT" --context "$CONTEXT_TIER"
         --disable-builtin-mcps --no-auto-update)
if [ "$LOCAL" = "1" ]; then
  # Full, unrestricted local access (per user): read any file, use any tool, run git itself.
  # The task framing (LOCAL_PREAMBLE) keeps it review-only.
  CP_ARGS+=(--allow-all)
fi

# Bytes copilot has produced anywhere we can observe: debug log + its stdout + stderr.
activity_bytes() {
  local total=0 f
  for f in "$1"/logs/*.log "$1"/out.txt "$1"/err.txt; do
    [ -f "$f" ] && total=$(( total + $(reviewer_file_size "$f") )) || true
  done
  echo "$total"
}

# Timestamp-prefixed log lines only (excludes multi-line request/tool payloads, which can
# carry prompt or file contents), truncated, so a failure tail is safe to surface in chat.
log_tail() {
  local f
  for f in "$1"/logs/*.log; do
    [ -f "$f" ] || continue
    grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}T' "$f" | tail -n 12 | cut -c1-200 || true
  done
}

# Copilot reports "this reviewer cannot run" in four shapes, none of which says why where you
# would look for it. All must map to EX_UNAVAILABLE, or the dispatcher stops the whole review
# instead of moving on to the next reviewer. UNAVAILABLE_WHY says which.
_is_unavailable() {
  local adir="$1" rc="$2" bytes
  UNAVAILABLE_WHY="refused model $MODEL: monthly quota exhausted, or that model is no longer available to this account (see the ask-copilot reference doc to re-pin)"
  # Shape A: with --model set, the CLI exits non-zero claiming the model "is not available" --
  # which means quota gone OR id no longer offered to this seat, indistinguishably (see the doc).
  # Three guards, each load-bearing: the non-zero exit (a SUCCESSFUL review often writes unrelated
  # warnings to stderr, and without this a stray "... is not available" in one would throw the
  # review away); the full "from --model flag" phrase rather than the generic substring; and the
  # model being the script default, since a genuine typo in COPILOT_MODEL produces the identical
  # string and deserves a report rather than a silent fall-through.
  if [ "$rc" -ne 0 ] && [ "$MODEL" = "$COPILOT_DEFAULT_MODEL" ] &&
     grep -q 'from --model flag is not available' "$adir/err.txt" 2>/dev/null; then
    return 0
  fi
  # Shape B: quota only. With no --model the notice goes to STDOUT with exit 0, which the success branch
  # below would otherwise hand back as if it were review findings -- the worst failure here.
  # Size-bounded so a review that merely discusses quotas is not misread as one.
  bytes=$(( $(wc -c < "$adir/out.txt" 2>/dev/null || echo 0) ))
  if [ "$bytes" -le 200 ] && grep -qi 'exceeded your monthly quota' "$adir/out.txt" 2>/dev/null; then
    return 0
  fi
  # Shape C: Copilot's API could not be reached even after the CLI's own retries (a network or
  # service outage), so the next reviewer should answer rather than the review stopping.
  if [ "$rc" -ne 0 ] && grep -q 'Failed to get response from the AI model' "$adir/err.txt" 2>/dev/null &&
     grep -qE '\((Connect|dns error)\)|ETIMEDOUT|ECONNREFUSED|ECONNRESET|operation timed out' "$adir/err.txt" 2>/dev/null; then
    UNAVAILABLE_WHY="could not reach Copilot's API: $(grep -m1 -o 'Last error: .*' "$adir/err.txt" | cut -c1-200)"
    return 0
  fi
  # Shape D: the sign-in expired or was revoked, so the next reviewer answers while it is renewed. The
  # non-zero exit guards it, as in A and C.
  if [ "$rc" -ne 0 ] && grep -q 'Authorization error. Your credentials may be expired or invalid' "$adir/err.txt" 2>/dev/null; then
    UNAVAILABLE_WHY="is signed out: its credentials expired or are invalid (check gh auth status)"
    return 0
  fi
  return 1
}

CP_PGID=""
cleanup() {
  [ -n "$CP_PGID" ] && kill -TERM -- $(reviewer_group_target "$CP_PID" "$CP_PGID") 2>/dev/null || true
}
trap cleanup INT TERM EXIT

attempt=1
while :; do
  ADIR="$RUNDIR/attempt$attempt"
  mkdir -p "$ADIR/logs"

  # Job control for this launch alone, so copilot gets a process group of its own, killable as a unit, and no
  # pipeline below asks for one. A sandbox can refuse setpgid: the braces drop bash's "child setpgid" notice,
  # and the kill helpers fall back.
  set -m
  { "$CP" "${CP_ARGS[@]}" --log-level debug --log-dir "$ADIR/logs" \
      < "$RUNDIR/prompt.txt" > "$ADIR/out.txt" 2> "$ADIR/err.txt" & } 2>/dev/null
  CP_PID=$!
  set +m
  # || true: if copilot exits before ps runs (fast crash), pipefail would otherwise
  # abort the whole wrapper here, silently skipping wait/diagnostics/retry.
  CP_PGID="$(ps -o pgid= -p "$CP_PID" 2>/dev/null | tr -d '[:space:]' || true)"
  [ -n "$CP_PGID" ] || CP_PGID="$CP_PID"
  echo "ask-copilot: attempt $attempt started (pid $CP_PID, model $MODEL/$EFFORT, logs $ADIR)" >&2

  START_TS=$(date +%s)
  LAST_BEAT=$START_TS
  KILL_REASON=""
  while kill -0 "$CP_PID" 2>/dev/null; do
    sleep "$POLL_SECONDS"
    NOW=$(date +%s)
    ELAPSED=$((NOW - START_TS))
    BYTES=$(activity_bytes "$ADIR")
    if [ "$BYTES" -lt "$STARTUP_FLOOR_BYTES" ] && [ "$ELAPSED" -ge "$STALL_SECONDS" ]; then
      KILL_REASON="stall"; break
    fi
    if [ "$ELAPSED" -ge "$MAX_SECONDS" ]; then
      KILL_REASON="cap"; break
    fi
    if [ $((NOW - LAST_BEAT)) -ge "$HEARTBEAT_SECONDS" ]; then
      echo "ask-copilot: attempt $attempt alive, ${ELAPSED}s elapsed, $((BYTES / 1024))KB activity" >&2
      LAST_BEAT=$NOW
    fi
  done

  if [ -n "$KILL_REASON" ]; then
    echo "ask-copilot: attempt $attempt: $KILL_REASON — killing copilot (pgid $CP_PGID)" >&2
    reviewer_kill_group "$CP_PID" "$CP_PGID"
  fi
  RC=0; wait "$CP_PID" 2>/dev/null || RC=$?
  CP_PGID=""

  # Checked before anything else: unavailability is an expected condition with a dedicated exit
  # code, and shape B arrives with RC=0, so it would otherwise pass the success branch below.
  if [ -z "$KILL_REASON" ] && _is_unavailable "$ADIR" "$RC"; then
    echo "ask-copilot: copilot $UNAVAILABLE_WHY" >&2
    rm -rf "$RUNDIR"
    exit "$REVIEWER_EX_UNAVAILABLE"
  fi

  # 69 and 124 are both dispatcher-reserved. A raw child exit that happens to use one must never
  # be mistaken for it, or an unrelated crash reads as unavailability (or as a stall we never
  # detected) and the dispatcher silently moves on with a false diagnosis. The genuine stall path
  # sets RC=124 itself, in the classification below.
  case "$RC" in "$REVIEWER_EX_UNAVAILABLE"|124) RC=1 ;; esac

  if [ -z "$KILL_REASON" ] && [ "$RC" -eq 0 ] && grep -q '[^[:space:]]' "$ADIR/out.txt" 2>/dev/null; then
    cat "$ADIR/out.txt"
    [ -s "$ADIR/err.txt" ] && tail -c 2048 "$ADIR/err.txt" >&2 || true
    reviewer_report_result copilot "$MODEL" "$EFFORT"
    rm -rf "$RUNDIR"
    exit 0
  fi

  # Attempt failed: classify, report, and decide on the single automatic retry.
  RETRYABLE=0
  case "$KILL_REASON" in
    stall) RC=124; WHY="no startup activity within ${STALL_SECONDS}s (the known early-startup hang)"; RETRYABLE=1 ;;
    cap)   RC=125; WHY="still running at the ${MAX_SECONDS}s cap (was alive; raise ASK_COPILOT_MAX_SECONDS or narrow the review)" ;;
    *)
      if [ "$RC" -eq 0 ]; then
        RC=1; WHY="exited 0 but produced an empty reply"; RETRYABLE=1
      else
        WHY="copilot exited with code $RC"
      fi ;;
  esac
  echo "ask-copilot: attempt $attempt failed: $WHY" >&2
  [ -s "$ADIR/err.txt" ] && tail -c 2048 "$ADIR/err.txt" >&2 || true
  log_tail "$ADIR" >&2 || true
  echo "ask-copilot: debug logs kept at $ADIR" >&2

  if [ "$attempt" -eq 1 ] && [ "$RETRYABLE" -eq 1 ]; then
    echo "ask-copilot: retrying once with a fresh attempt..." >&2
    attempt=2
    continue
  fi

  echo "ask-copilot: giving up (exit $RC). Fallback: pipe the exact content, e.g. git -C <repo> diff | harness/reviewers/ask-copilot.sh --review \"<context>\". Choosing another reviewer is harness/ask-reviewer.sh's job, not this adapter's." >&2
  exit "$RC"
done
