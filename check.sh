#!/usr/bin/env bash
# The project's health gate: exits non-zero when the project is broken. The loop runs it before
# every commit and the agent runs it before starting work, so keep it fast (a few minutes at most).
# The first job replaces this stub with each repo's real build, tests and lint, for example:
#   (cd app && npm ci --silent && npm test)
# While the HARNESS_CHECK_STUB line below remains, it never counts as a pass.
set -euo pipefail
cd "$(dirname "$0")"

echo "HARNESS_CHECK_STUB: no checks yet; make this run the project's build and tests"
exit 1
