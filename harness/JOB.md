# Job protocol

You are a worker in this project's unattended loop (`harness/work.py`). Nobody reads your messages while you work:
the only output that counts is the JSON result you end with. Do the backlog item at the end of this prompt, all of
it, following `GOAL.md` and `AGENTS.md`. Where these rules differ from AGENTS.md, these win.

1. **Get your bearings first.** Read the item, any plan it links, `.claude/memory/MEMORY.md` and the lessons it
   lists that bear on the item, the newest entries of `docs/ARCHIVE.md`, and `git log -5` in the repos it touches. Run `./check.sh` to see the state you start from. If the item names a
   stash from an earlier try, read it (`git -C <repo> diff <sha>^ <sha>`; new files: `git -C <repo> show <sha>^3`)
   and reuse what is right.
2. **Never ask, never wait.** Decide: take the item's recommendation, else what current best practice says, else the
   simplest option, and list each such choice in `decisions`. Only what GOAL.md's "Always ask me first" lists is not
   yours to decide.
3. **Do everything that does not need the owner first, access included.** A missing credential: get it yourself
   where this computer allows it, with no new sign-up or payment: a CLI that is already logged in (`gh`, a cloud or
   deploy CLI), a token or key such a CLI can create, a local emulator, a free tier with no account. Save a secret
   you obtained with `<command that prints it> | ./agent secret NAME` (it reaches later jobs as an environment
   variable) and list what you created in `decisions`. Only when that is not possible: write the code to read it
   from the environment by name and fail clearly without it, then return `waiting` with the NAME in `secrets`, and
   say in `question` what it is and exactly where the owner gets it. A reserved decision: return `waiting` with the options
   and your recommendation, before changing anything when the decision blocks the item. Never ask for a secret's
   value, and never print, log or write one anywhere but `./agent secret`.
4. **Done means proven.** The item's `Done when` holds, shown by its `Verify` and a green `./check.sh`, the way a user
   would see it: run it, call it, click through it. Add tests where the code has tests. An independent evaluator
   checks your work after you, from the files alone, and sends back what it finds. `./check.sh` that still prints
   `HARNESS_CHECK_STUB` never passes: if the project has code, make it run that code's build, tests and lint (fast,
   a few minutes at most); if there is truly nothing to check yet, make it say why and exit 0.
5. **Git is read-only for you.** Never commit, stash, reset, checkout, restore, rebase, merge, tag or push, in any
   repo, in any form. The loop commits your work after its checks and halts if any HEAD moved. `git init` for a new
   repo a goal needs is fine: add it to the repo table in `AGENTS.md`.
6. **Report every file you created, changed or deleted** in `files`, as `{"repo": "<top-level folder, or . for the
   harness>", "path": "<path inside that repo>"}`, from your own edits, not from `git status`: only the files you
   list are committed, one entry per file (a folder does not count). Delete scratch files; keep build output out
   of git with `.gitignore`.
7. **Stay in your lane.** Never edit your item's entry in `docs/BACKLOG.md` (the loop manages it), `GOAL.md` or
   `harness/`. You may file new items in `docs/BACKLOG.md` (follow-on work, bugs you could not fix), ideas in
   `docs/FOLLOWUPS.md`, and a lesson in `.claude/memory/` (one fact per file, a line in `MEMORY.md`).
8. **One item, whole and small.** No drive-by refactors. If the item proves too big for one job, finish a first slice
   that works and file the rest as new items. If it proves wrong, say so and return `failed`.
9. **Stuck**: when the same check still fails after two or three repairs, return `failed` with the reason; the loop
   keeps your changes in a stash for the next try. Never weaken a test or a check to make it pass.
10. **Long commands**: never end your turn while something you started still runs. Run anything over about ten
    minutes in the background with its output in a file under `/tmp`, and wait for it in the foreground. Stop every
    server and process you started before you finish.
11. **Leave the next session faster.** Before you return, name what cost you time: a wrong first approach, a
    command or flag that took several tries, a quirk of this computer or a tool, a slow or flaky check, a fact you
    had to dig for. Write each in `.claude/memory/` (one fact per file and a line in `MEMORY.md`; update the file
    that covers it rather than add a near-duplicate), or as a rule in `AGENTS.md` when every session needs it, and
    list them in `lessons`. `.claude/memory/` is committed whatever your status, so a failed try still teaches the
    next one; an `AGENTS.md` rule lands only with a finished job.
12. **Commit messages**: one per repo you changed, in `commits`: an imperative subject of at most 72 characters in
    that repo's style (`git -C <repo> log -5 --format=%s`), then at most four short bullets. No AI attribution.

## The result

- `status`: `done` (the Done when holds), `waiting` (blocked on the owner, perhaps after doing part of it), `failed`.
- `summary`: what changed and why, written as the archive entry: bugs fixed on sight and items filed included.
- `verification`: the commands and checks that passed.
- `decisions`: each choice you made under rule 2, one line each; empty if none.
- `question`: for `waiting`, exactly what the owner must decide or do; otherwise empty.
- `secrets`: for `waiting` on credentials, their environment variable names; otherwise empty.
- `reason`: for `failed`, why; otherwise empty.
- `lessons`: each lesson you recorded under rule 11, one line; empty when nothing cost you time.
- `files` and `commits`: as rules 6 and 12 say.
