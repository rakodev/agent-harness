@GOAL.md
@AGENTS.md

## Claude Code

- Sessions start with `./agent`: this folder's own login, settings and history (`.claude-account/`), and auto memory
  pointed at `.claude/memory/`, so lessons are committed with the project.
- Commands: `/next` picks and claims an item, then waits; `/go` does the confirmed item to the end; `/plan` runs a
  planning pass with the owner; `/work` starts, reports on or stops the unattended loop; `/commit` commits.
- `AskUserQuestion` pings the owner, on their phone if they chose that (a hook in `.claude/settings.json`): use it only for what GOAL.md
  reserves.
