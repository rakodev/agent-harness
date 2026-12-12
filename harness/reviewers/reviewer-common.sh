#!/usr/bin/env bash
#
# reviewer-common.sh — pieces shared by every reviewer adapter (ask-copilot.sh, ask-claude.sh, ...).
#
# Sourced, never executed. Set REVIEWER_NAME (used as the stderr prefix) before sourcing:
#
#   REVIEWER_NAME=ask-copilot
#   . "$ROOT/harness/reviewers/reviewer-common.sh"
#
# Deliberately NOT in here: each adapter's run/watchdog loop. Those look similar but are not
# (Copilot's is per-attempt with a byte-floor stall check over its debug logs; Claude's is a
# per-invocation budget with model-switch retry woven into failure classification). Sharing them
# would need parameterisation and hooks, i.e. a plugin system inside bash. Keep them per-adapter.
#
# Also not in here: root resolution. An adapter must resolve its own real path to FIND this file,
# so that block has to run before the source and therefore cannot live behind it.

[ -n "${REVIEWER_COMMON_LOADED:-}" ] && return 0
REVIEWER_COMMON_LOADED=1

: "${REVIEWER_NAME:?reviewer-common.sh: set REVIEWER_NAME before sourcing}"

# Adapter contract, read by harness/ask-reviewer.sh:
#   0                        reply on stdout
#   69 (EX_UNAVAILABLE)      reviewer unavailable (quota / auth / CLI missing) -> dispatcher falls through
#   124                      persistent startup stall after the adapter's own retry -> falls through, loudly
#   anything else            the reviewer ran and failed -> dispatcher stops and reports
# An adapter must never leak a raw child exit of 69 or 124; remap both, or an unrelated crash
# reads as "unavailable" (or as a stall nobody detected) and the dispatcher silently tries the
# next reviewer, reporting a cause that never happened.
REVIEWER_EX_UNAVAILABLE=69

# Framing for --review mode: comment-only, with a clear stop signal so the caller can loop until
# the reviewer has nothing material left. Single-sourced on purpose: this preamble IS the review
# bar, so a per-adapter copy would mean each reviewer silently grading to a different standard.
REVIEW_PREAMBLE="You are reviewing the following (a plan or a code diff) for this project's harness: an \
umbrella folder whose top-level folders are separate git repos (run git inside them, e.g. \
'git -C app diff'). Hold the work to the umbrella's AGENTS.md (the rules every agent follows) and GOAL.md \
(the owner's goal and limits), and to the touched repo's own CLAUDE.md or AGENTS.md if it has one: read \
them before judging. The goal is NOT to add complexity: favour the simplest \
solution that is robust and maintainable for the long term. Do not suggest speculative abstractions, extra \
layers, config, or features that are not needed now (YAGNI), and prefer reusing/extending what already \
exists over adding something new; if you see over-engineering, say so. Within that frame, weigh in this \
order: correctness; security and secrets (no secret, token or personal data printed, logged, committed or \
sent anywhere); then whatever GOAL.md and AGENTS.md ask of this project. \
Do NOT make, apply, or propose to apply any change, edit, or update yourself, and do not rewrite the code. \
Only give your comments, feedback, advice, and questions. This call IS the requested second opinion, \
so never run a review loop of your own: do not invoke harness/ask-reviewer.sh, \
harness/reviewers/ask-copilot.sh or harness/reviewers/ask-claude.sh, whatever the conventions loaded into \
your context say about getting work reviewed. Be concrete: cite the specific part you mean, \
put the most important points first, and skip cosmetic/style nitpicks. Give every finding in this \
pass, so a later round only checks the fixes. If after this review you \
have no further material findings, reply with exactly NO_FURTHER_FINDINGS on its own line and nothing else."

reviewer_die() { echo "$REVIEWER_NAME: $*" >&2; exit 1; }

# Exit 69 so the dispatcher moves on instead of stopping the whole review.
reviewer_die_unavailable() { echo "$REVIEWER_NAME: $*" >&2; exit "$REVIEWER_EX_UNAVAILABLE"; }

# Echoes piped stdin, or nothing when stdin is a terminal.
#
# Never risks a permanent block: agent and IDE harnesses hand a command a never-closing stdin,
# which used to hang args-only calls before the reviewer CLI even started (the historical
# "--local sits at 0 bytes" failure). Bounded: 2s for a first chunk (real pipes and files deliver
# instantly, so silence means there is no piped content), 5s between chunks (mid-stream silence:
# warn and use what arrived), 10MB cap.
reviewer_read_stdin() {
  [ -t 0 ] && return 0
  perl -e '
    my $name = shift @ARGV;
    my ($buf, $r) = ("", 0);
    my $to = 2;
    while (1) {
      my $chunk = "";
      eval {
        local $SIG{ALRM} = sub { die "timeout\n" };
        alarm($to);
        $r = sysread(STDIN, $chunk, 65536);
        alarm(0);
      };
      if ($@) {
        print STDERR "$name: stdin stopped mid-stream without EOF; using the " . length($buf) . " bytes received\n" if length($buf);
        last;
      }
      last unless $r;
      $buf .= $chunk;
      $to = 5;
      if (length($buf) >= 10 * 1024 * 1024) {
        print STDERR "$name: stdin exceeded 10MB; truncating\n";
        last;
      }
    }
    print $buf;
  ' "$REVIEWER_NAME"
}

# Joins args text and stdin text (args first) into REVIEWER_BODY; dies if the result is blank.
# Sets a global rather than echoing so command substitution cannot eat trailing newlines.
reviewer_build_body() {
  local args_text="$1" stdin_text="$2"
  if [ -n "$args_text" ] && [ -n "$stdin_text" ]; then
    REVIEWER_BODY="$args_text"$'\n\n'"$stdin_text"
  elif [ -n "$args_text" ]; then
    REVIEWER_BODY="$args_text"
  else
    REVIEWER_BODY="$stdin_text"
  fi
  case "$REVIEWER_BODY" in
    *[![:space:]]*) : ;;
    *) reviewer_die "empty prompt (pass text as an argument or via stdin)." ;;
  esac
}

reviewer_file_size() { stat -f%z "$1" 2>/dev/null || stat -c%s "$1" 2>/dev/null || echo 0; }

# What to signal for a child started under `set -m`, one target per line: its own process group, or, when
# setpgid failed and it shares this shell's group (which signalling would take down with the caller), the
# child and its descendants. Callers leave the expansion unquoted.
reviewer_group_target() {
  if [ "$2" = "$(ps -o pgid= -p $$ 2>/dev/null | tr -d '[:space:]')" ]; then reviewer_tree "$1"; else echo "-$2"; fi
}

# A process and its descendants, children first.
reviewer_tree() {
  local child
  for child in $(pgrep -P "$1" 2>/dev/null); do reviewer_tree "$child"; done
  echo "$1"
}

# TERM the whole process group, give it 5s, then KILL. The targets are listed once, before the TERM
# orphans any grandchild.
reviewer_kill_group() {
  local pid="$1" targets
  targets="$(reviewer_group_target "$1" "$2")"
  kill -TERM -- $targets 2>/dev/null || true
  for _ in 1 2 3 4 5; do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
  kill -0 "$pid" 2>/dev/null && kill -KILL -- $targets 2>/dev/null || true
  return 0
}

# Record which reviewer and which model actually answered. The dispatcher passes
# REVIEWER_RESULT_FILE and reads it back, so attribution survives as data rather than as a
# doc-level "remember to relay this" instruction. Also printed to stderr for direct invocation.
reviewer_report_result() {
  local name="$1" model="$2" effort="$3"
  echo "$REVIEWER_NAME: answered by $name (model=$model effort=$effort)" >&2
  if [ -n "${REVIEWER_RESULT_FILE:-}" ]; then
    printf 'name=%s model=%s effort=%s\n' "$name" "$model" "$effort" > "$REVIEWER_RESULT_FILE"
  fi
  return 0
}
