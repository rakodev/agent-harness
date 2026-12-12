#!/usr/bin/env bash
#
# ask-reviewer.sh — run the independent review with the first available reviewer.
#
# This is the entry point for the before/after review loop (see AGENTS.md and the ask-reviewer
# skill). It owns ONE thing: choosing which reviewer answers. Everything else -- prompts,
# watchdogs, retries, model handling -- belongs to the per-reviewer adapters
# (harness/reviewers/ask-<name>.sh) and the shared harness/reviewers/reviewer-common.sh.
#
# Usage:
#   harness/ask-reviewer.sh --local "Review my uncommitted changes in <repo>. Context: ..."
#   git -C <repo> diff | harness/ask-reviewer.sh --review "Context for this diff:"
#   harness/ask-reviewer.sh --reviewer claude --local "..."   # force one, no fall-through
#   harness/ask-reviewer.sh "Free-form question, no review framing."
#
# Modes are passed straight through to the adapter: --local (full local access, the default for
# work already on disk), --review (piped payload), or neither (free-form question).
#
# Deliberately has NO watchdog, timeout, or retry of its own: every adapter already
# self-supervises with limits tuned to its own CLI, and a third supervision layer here would
# only fight them. Do not add one.

set -euo pipefail

# ---------------------------------------------------------------------------
# Reviewer registry. Order IS priority: the first one that is available answers.
# Comment a line out to disable a reviewer without deleting it.
# Each name maps to harness/reviewers/ask-<name>.sh and must honour the adapter contract
# documented in harness/reviewers/reviewer-common.sh.
#
# Copilot stays first on purpose. It is a different model family from the calling session, which
# is what makes the review independent, and when its monthly quota is gone it fails in ~10s, so
# falling through costs almost nothing. Putting an always-available reviewer first would make
# every reviewer below it dead config.
# ---------------------------------------------------------------------------
REVIEWERS=(
  copilot   # GitHub/Microsoft - different model family, monthly quota
  claude    # Anthropic - shares this session's account and quota
# codex     # example third slot: add harness/reviewers/ask-codex.sh, then uncomment
)

# --- Resolve the umbrella root (follow symlinks), then load the shared helpers. ---
_src="${BASH_SOURCE[0]}"
while [ -L "$_src" ]; do
  _dir="$(cd -P "$(dirname "$_src")" && pwd)"
  _src="$(readlink "$_src")"
  case "$_src" in /*) ;; *) _src="$_dir/$_src" ;; esac
done
ROOT="$(cd -P "$(dirname "$_src")/.." && pwd)"

REVIEWER_NAME=ask-reviewer
# shellcheck source=reviewers/reviewer-common.sh
. "$ROOT/harness/reviewers/reviewer-common.sh"

EX_CONFIG=78

MODE_FLAGS=()
PINNED=""
while :; do
  case "${1:-}" in
    --review) MODE_FLAGS=(--review); shift ;;
    --local)  MODE_FLAGS=(--local);  shift ;;
    --reviewer) PINNED="${2:-}"; [ -n "$PINNED" ] || reviewer_die "--reviewer needs a name"; shift 2 ;;
    --reviewer=*) PINNED="${1#*=}"; [ -n "$PINNED" ] || reviewer_die "--reviewer needs a name"; shift ;;
    -h|--help) sed -n '3,21p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) break ;;
  esac
done

# A local reviewer runs with full tool access, outside a harness job's deny rules.
if [ -n "${HARNESS_JOB:-}" ] && [ "${MODE_FLAGS[0]:-}" = "--local" ]; then
  echo "ask-reviewer: --local is refused inside a harness job (HARNESS_JOB is set); pipe the diff and new files with --review." >&2
  exit "$EX_CONFIG"
fi

# --- Capture stdin ONCE, then replay it to every adapter we try. ---
# Without this, adapter #1 drains the pipe and adapter #2 sees EOF: on a
# `git diff | ask-reviewer.sh --review "context"` fall-through the second reviewer would get the
# context sentence with no diff and confidently review nothing.
ARGS_TEXT="${*:-}"
STDIN_TEXT="$(reviewer_read_stdin)"

# Validate here so a blank prompt never reaches an adapter (and never gets retried against
# every reviewer in turn). Adapters keep their own identical check for direct invocation.
reviewer_build_body "$ARGS_TEXT" "$STDIN_TEXT"

_tmpbase="${TMPDIR:-/tmp}"
RUNDIR="$(mktemp -d "${_tmpbase%/}/ask-reviewer.XXXXXX")"
trap 'rm -rf "$RUNDIR"' EXIT
STDIN_FILE="$RUNDIR/stdin"
RESULT_FILE="$RUNDIR/result"
printf '%s' "$STDIN_TEXT" > "$STDIN_FILE"
export REVIEWER_RESULT_FILE="$RESULT_FILE"

adapter_path() { echo "$ROOT/harness/reviewers/ask-$1.sh"; }

# Emits the attribution line naming who actually answered, from data the adapter wrote rather
# than from a "remember to relay this" instruction. Falls back to the registry name if an adapter
# predates the contract.
report_and_exit() {
  local name="$1" detail=""
  if [ -s "$RESULT_FILE" ]; then detail="$(cat "$RESULT_FILE")"; fi
  echo "ask-reviewer: REVIEWED BY ${detail:-name=$name}" >&2
  exit 0
}

run_one() {
  local name="$1"; shift          # the rest is the caller's prompt args, passed through verbatim
  local adapter rc=0
  adapter="$(adapter_path "$name")"
  if [ ! -x "$adapter" ]; then
    echo "ask-reviewer: registry error: no executable adapter for '$name' (expected $adapter)." >&2
    echo "ask-reviewer: fix the REVIEWERS array in this script, or chmod +x the adapter." >&2
    exit "$EX_CONFIG"
  fi
  rm -f "$RESULT_FILE"
  echo "ask-reviewer: asking $name..." >&2
  "$adapter" "${MODE_FLAGS[@]+"${MODE_FLAGS[@]}"}" "$@" < "$STDIN_FILE" || rc=$?
  return "$rc"
}

# --- Pinned: run exactly that reviewer, never fall through. ---
# The loop protocol depends on this: rounds 2+ pin whoever answered round 1, and an explicit
# "ask Copilot" from the user must report unavailability rather than quietly substituting.
if [ -n "$PINNED" ]; then
  rc=0
  run_one "$PINNED" "$@" || rc=$?
  [ "$rc" -eq 0 ] && report_and_exit "$PINNED"
  if [ "$rc" -eq "$REVIEWER_EX_UNAVAILABLE" ]; then
    echo "ask-reviewer: $PINNED is unavailable (quota/auth/CLI) and was pinned with --reviewer, so nothing was substituted." >&2
  fi
  exit "$rc"
fi

if [ "${#REVIEWERS[@]}" -eq 0 ]; then
  echo "ask-reviewer: registry error: the REVIEWERS array is empty; every reviewer is commented out." >&2
  exit "$EX_CONFIG"
fi

warned_budget=0
for name in "${REVIEWERS[@]}"; do
  rc=0
  run_one "$name" "$@" || rc=$?
  case "$rc" in
    0) report_and_exit "$name" ;;
    "$REVIEWER_EX_UNAVAILABLE")
      echo "ask-reviewer: skipping $name: unavailable (quota/auth/CLI missing)." >&2 ;;
    124)
      echo "ask-reviewer: $name stalled during startup even after its own retry; moving on." >&2 ;;
    *)
      # The reviewer ran and failed on its own terms. Trying the next one would repeat a usage
      # error against every reviewer, and an oversized payload that busts one cap will bust the
      # next (which may be lower). Stop so the caller can fix the real cause.
      echo "ask-reviewer: $name ran and failed (exit $rc). Not falling through: fix the cause, narrow the payload, or pin another reviewer with --reviewer <name>." >&2
      exit "$rc" ;;
  esac
  if [ "$warned_budget" -eq 0 ]; then
    echo "ask-reviewer: note: a fall-through runs two reviewers back to back and can exceed a 600s foreground call — prefer run_in_background for --local reviews." >&2
    warned_budget=1
  fi
done

echo "ask-reviewer: every reviewer in the registry is unavailable. Check quotas/auth, or add another reviewer to the REVIEWERS array." >&2
exit "$REVIEWER_EX_UNAVAILABLE"
