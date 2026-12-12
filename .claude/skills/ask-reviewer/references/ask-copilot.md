# Reviewer: copilot (`harness/reviewers/ask-copilot.sh`)

GitHub Copilot CLI at 1M context (`long_context`), effort **xhigh**. A different model family
from the calling session, which is what makes it the primary reviewer.

**The model id lives in exactly one place**: `COPILOT_DEFAULT_MODEL` in
`harness/reviewers/ask-copilot.sh`. Read it there and quote it from there; this doc deliberately
does not name it, because a second copy drifts the moment an id is retired.

## Settings

Leave the model and context tier alone unless asked. Ad-hoc overrides: `COPILOT_MODEL`,
`COPILOT_EFFORT`, `COPILOT_CONTEXT_TIER`, `COPILOT_BIN`. Watchdog knobs (rarely needed):
`ASK_COPILOT_STALL_SECONDS` (90), `ASK_COPILOT_MAX_SECONDS` (600), `ASK_COPILOT_HEARTBEAT_SECONDS` (30).

Stay on `xhigh` whenever unsure. Drop to `high` only for a small, self-contained, low-risk review
where turnaround matters:

```bash
COPILOT_EFFORT=high harness/ask-reviewer.sh --reviewer copilot --local "Review the copy change in <file>."
```

## Access

`--local` runs with `--allow-all`: read/write/shell/network, all paths. Review-only, no builds or
launches, and no `.env` or secret reads are enforced by the prompt (`LOCAL_PREAMBLE`), not by a sandbox.
Disabling the built-in GitHub MCP server and the auto-update check is not an access restriction;
it only removes startup network dependencies a local review never needs.

## Unavailable: the shapes

This is the common failure, and the first two shapes do not say why where you would look for it. The
adapter maps every shape to exit 69 so the dispatcher moves on.

- **With `--model` set** (always, in practice): exit 1 with
  `Error: Model "<id>" from --model flag is not available.` It reads as a bad model name. Two
  unrelated causes produce this exact string and the CLI does not distinguish them: the monthly
  quota is gone, **or** that id is no longer offered to this seat. Diagnose before assuming
  (below). The adapter only falls through when the failing model is the script default, because a
  genuine typo in `COPILOT_MODEL` produces the identical string and deserves a report instead of a
  silent fall-through — so never "work around" a dead id via `COPILOT_MODEL`, as an unavailable
  override exits 1 and **hard-stops the whole review loop**. Fix the default instead.
- **Without `--model`**: the quota notice goes to **stdout with exit 0**. The adapter catches this
  with a size-bounded check before its success branch, so it can never be handed back as if it
  were review findings.
- **An outage**: exit 1 with `Failed to get response from the AI model` and a connection error.
- **Signed out**: exit 1 with `Authorization error. Your credentials may be expired or invalid` on
  stderr. It can clear by itself; if it persists, `gh auth status`, then `gh auth login`: the CLI's
  `/login` hint does not apply, since auth comes from gh (below).

**Which one is it?** Run `copilot -p "Say OK"` with no `--model`. Real quota exhaustion prints
"You have exceeded your monthly quota" and, confusingly, exits 0. If it instead answers normally,
the quota is fine and the model id is dead — re-pin `COPILOT_DEFAULT_MODEL`.

### Enumerating the models this seat may use

Do **not** probe ids one at a time. The CLI fetches the whole catalogue at startup and logs it:

```bash
d=$(mktemp -d); copilot -p "say OK" --log-level debug --log-dir "$d" >/dev/null 2>&1
python3 - "$d" <<'EOF'
import glob, json, re, sys
t = ''.join(open(f, encoding='utf-8', errors='replace').read() for f in glob.glob(sys.argv[1] + '/*'))
m = re.search(r'fetched models from CAPI /models (\{.*?\})\n\d{4}-', t, re.S)
if not m:
    sys.exit('NO MATCH: the CLI changed its log format again')
for x in json.loads(json.loads(m.group(1))['models']):
    tiers = sorted(((x.get('billing') or {}).get('token_prices') or {}).keys() - {'batch_size'})
    effort = ((x.get('capabilities') or {}).get('supports') or {}).get('reasoning_effort')
    print(f"{x['id']:28} {x.get('vendor')!s:13} {x.get('model_picker_category')!s:12} tiers={tiers} effort={effort}")
EOF
rm -rf "$d"
```

Use a dedicated `--log-dir`, not the newest file in `~/.copilot/logs`: a concurrent CLI run (a
real review, an IDE session) would otherwise hand you its catalogue instead. The catalogue is the
debug line `fetched models from CAPI /models`, whose `models` field is itself a JSON string (hence
the double `json.loads`), and an id's context tiers are the keys of its `billing.token_prices`. On
`NO MATCH` the CLI has changed its log format: find the catalogue line in the log, never probe ids.

That prints each id with its vendor, picker category (`powerful` / `versatile` / `lightweight`,
the catalogue's own strength hint), context tiers and effort levels. Pick the strongest
**non-Anthropic** id that lists `long_context`, then write it to `COPILOT_DEFAULT_MODEL`. Vendor
matters more than benchmark here: a same-family reviewer forfeits the independence that puts
copilot first in the registry, and would make the `claude` fall-through dead config. The catalogue
is deliberately not copied into this doc — run the recipe, which is always current. The per-id
**effort** list is informational only: an effort above an id's listed maximum is accepted rather
than rejected, so it neither fails the call nor proves the level was honoured.

If no non-Anthropic id remains, that is a model-policy question for whoever administers the
Copilot seat — comment the `copilot` line out of the `REVIEWERS` registry in the meantime rather
than re-pointing it at an Anthropic model.

Account/quota state (plan, `quota_reset_date`, per-dimension snapshots) is visible with
`gh api /copilot_internal/user`. Treat it as secondary: it reports *quota*, and a dead model id is
a *policy/catalogue* matter those fields cannot disprove. A billed, successful unpinned call is
the stronger proof that quota is intact.

## Other exits

| Exit | Meaning | What to do |
|------|---------|------------|
| 124 | Startup stall even after the automatic retry | Environment issue; the dispatcher falls through. If it persists, use piped `--review` with the diff inline |
| 125 | Alive but hit the per-attempt cap | Raise `ASK_COPILOT_MAX_SECONDS` or narrow the review scope |
| other | Copilot's own exit code (auth, bad flag, crash) | The dispatcher stops rather than falling through. Read stderr and the kept debug-log dir it prints |

The known failure mode is hanging in very early startup. Each attempt writes debug logs to a
private temp dir; healthy startup produces ~200KB within seconds. No startup activity within
`ASK_COPILOT_STALL_SECONDS` means a process-group kill and one automatic retry. On failure the
script keeps the temp dir, prints its path, and shows a payload-safe tail (timestamp-prefixed
lines only, truncated).

## Prerequisites

- `npm install -g @github/copilot` (Node 22+, npm 10+, active Copilot subscription). The `copilot`
  bundled with the VS Code extension is a different interactive stub; the adapter deliberately
  skips it and finds the real one via the npm global prefix, `~/.local/bin`, or `$COPILOT_BIN`.
- Auth uses `$GH_TOKEN`, falling back to `gh auth token`. One `gh auth login` is enough, no
  interactive Copilot `/login` needed.

If the adapter reports the CLI missing or unauthenticated, relay the one-line fix; don't try to
authenticate interactively on the user's behalf.
