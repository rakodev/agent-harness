#!/usr/bin/env python3
"""Sets up the harness: a few questions, then GOAL.md, .env, the repos and a test push.

Usage: harness/init.py [--goal TEXT] [--done TEXT] [--repos "URL-or-path ..."] [--autonomy local|push]
                       [--topic TOPIC] [--identity "Name <email>"] [--yes] [--no-start]
       harness/init.py --new <dir> [the options above]   copy this template to <dir>, then set it up
       harness/init.py --clone | --launch [claude options]   (what `./agent clone` and `./agent` run)

Re-running it is safe: every question defaults to the current value, and it never overwrites the
parts of GOAL.md it does not ask about, other secrets in .env, or a repo folder that exists.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent
ROW_RE = re.compile(r"^\| `?([^`|/]+)/?`? \| ([^|]*) \| ([^|]*) \|\s*$")


def run(*cmd, cwd=None, check=True) -> str:
    r = subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise SystemExit(f"{' '.join(cmd[:3])}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def ask(question: str, default: str, args) -> str:
    if args.yes or not sys.stdin.isatty():
        return default
    shown = f" [{default}]" if default and "\n" not in default else ""
    answer = input(f"{question}{shown}\n> ").strip()
    print()
    return answer or default


# ---------------------------------------------------------------- GOAL.md

def section(text: str, heading: str) -> str:
    """The body under a heading (up to the next `## ` heading), stripped."""
    if heading not in text:
        return ""
    return text.split(heading, 1)[1].split("\n## ", 1)[0].strip()


def set_section(text: str, heading: str, body: str) -> str:
    if heading not in text:  # the owner removed the section: put it back before the asks, or at the end
        anchor, block = "## Always ask me first", f"{heading}\n\n{body}\n\n"
        return text.replace(anchor, block + anchor, 1) if anchor in text else f"{text.rstrip()}\n\n{block}"
    old = section(text, heading)
    start = text.index(heading) + len(heading)
    at = text.index(old, start) if old else start
    return text[:at] + (body if old else "\n\n" + body) + text[at + len(old):]


def set_front(text: str, key: str, value: str) -> str:
    """Sets one front-matter value, keeping its comment aligned."""
    def line(m):
        out = f"{key}: {value}".rstrip() if value else f"{key}:"
        return f"{out.ljust(24)} {m.group(1)}" if m.group(1) else out
    return re.sub(rf"^{re.escape(key)}:[^#\n]*(#[^\n]*)?$", line, text, count=1, flags=re.M)


def front(text: str, key: str) -> str:
    m = re.search(rf"^{re.escape(key)}:[ \t]*([^#\n]*)", text, re.M)
    return m.group(1).strip() if m else ""


def placeholder(body: str) -> bool:
    return not body or body.lstrip("- ").startswith("<")


# ---------------------------------------------------------------- repos

def table_rows(root: Path) -> list[tuple[str, str, str]]:
    text = (root / "AGENTS.md").read_text()
    return [m.groups() for line in section(text, "## Repos").splitlines() if (m := ROW_RE.match(line))
            and m.group(1).strip() not in ("Folder", "---")]


def add_row(root: Path, folder: str, remote: str) -> None:
    path = root / "AGENTS.md"
    text = path.read_text()
    if any(f.strip() == folder for f, _, _ in table_rows(root)):
        return
    header = "| Folder | Remote | What it is |\n|---|---|---|\n"
    text = text.replace(header, header + f"| `{folder}/` | {remote or 'none'} | to be described |\n", 1)
    path.write_text(text)


def add_repo(root: Path, spec: str, identity: tuple[str, str]) -> str:
    """Clones a URL, or a local repo with its commits and branches; returns the folder, or empty."""
    local = Path(spec).expanduser()
    if local.is_dir():
        if not (local / ".git").exists():
            print(f"  skipped {spec}: not a git repo")
            return ""
        src, name = local.resolve(), local.resolve().name
        remote = run("git", "-C", str(src), "remote", "get-url", "origin", check=False)
    else:
        src, name, remote = spec, re.sub(r"\.git$", "", spec.rstrip("/").split("/")[-1].split(":")[-1]), spec
    dest = root / name
    if dest.exists():
        print(f"  kept {name}/: the folder exists")
        if not (dest / ".git").exists():
            return ""
        add_row(root, name, run("git", "-C", str(dest), "remote", "get-url", "origin", check=False))
        return name
    run("git", "clone", "-q", str(src), str(dest))
    if isinstance(src, Path):
        if remote:  # pushes go where the original pushes; the original stays reachable as `local`
            run("git", "-C", str(dest), "remote", "set-url", "origin", remote)
            run("git", "-C", str(dest), "remote", "add", "local", str(src))
        if run("git", "-C", str(src), "status", "--porcelain", check=False):
            print(f"  note: {spec} has uncommitted changes, which the copy in {name}/ does not have")
    set_identity(dest, identity)
    print(f"  cloned {name}/")
    add_row(root, name, remote or str(src))
    return name


def set_identity(repo: Path, identity: tuple[str, str]) -> None:
    for key, value in zip(("name", "email"), identity):
        if value:
            run("git", "-C", str(repo), "config", "--local", f"user.{key}", value)


def clone_missing(root: Path) -> int:
    for folder, remote, _ in table_rows(root):
        folder, remote = folder.strip(), remote.strip()
        if not (root / folder).exists() and remote and remote != "none":
            run("git", "clone", "-q", remote, str(root / folder))
            print(f"cloned {folder}/")
    return 0


# ---------------------------------------------------------------- .env, memory, login

def env_set(root: Path, key: str, value: str) -> None:
    path = root / ".env"
    lines, done = [], False
    for line in path.read_text().splitlines() if path.exists() else []:
        if line.partition("=")[0].strip().removeprefix("export ").strip() != key:
            lines.append(line)
        elif not done:  # the first one is set, any later duplicate dropped
            lines.append(f"{key}={value}")
            done = True
    if not done:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o600)


def env_get(root: Path, key: str) -> str:
    sys.path.insert(0, str(root / "harness"))
    from work import read_env
    return read_env(root).get(key, "")


def launch(root: Path, claude_args: list[str]) -> int:
    """Runs Claude Code here: .env's secrets (not the phone's), this folder's own login, GOAL.md's model."""
    sys.path.insert(0, str(root / "harness"))
    import work
    memory_dir(root)
    env = {**os.environ, **{k: v for k, v in work.read_env(root).items() if not k.startswith("NTFY_")}}
    env["CLAUDE_CONFIG_DIR"] = str(root / ".claude-account")  # last, so .env cannot move the login elsewhere
    if not logged_in(root):
        print("This folder has its own Claude login; sign in once.")
        subprocess.run(["claude", "auth", "login"], env=env)
    conf = work.config(root)
    os.execvpe("claude", ["claude", "--model", conf["model"], "--effort", conf["effort"],
                          "--permission-mode", conf["permission_mode"], *claude_args], env)


def commit_setup(root: Path, identity: tuple[str, str]) -> None:
    """Commits the answers, so the loop starts from a clean harness: the whole scaffold the first time."""
    set_identity(root, identity)
    if not run("git", "-C", str(root), "rev-parse", "-q", "--verify", "HEAD", check=False):
        run("git", "-C", str(root), "add", "-A")
        run("git", "-C", str(root), "commit", "-q", "-m", f"Start {root.name} from the agent harness template")
    elif run("git", "-C", str(root), "status", "--porcelain", "--", "GOAL.md", "AGENTS.md", check=False):
        run("git", "-C", str(root), "commit", "-q", "--only", "-m", "Update the goal and repos", "--",
            "GOAL.md", "AGENTS.md")


def memory_dir(root: Path) -> int:
    """Points Claude's auto memory at the committed .claude/memory (the setting needs an absolute path)."""
    path = root / ".claude" / "settings.local.json"
    try:
        settings = json.loads(path.read_text()) if path.exists() else {}
    except ValueError:
        return 0  # the owner's file, left as it is
    want = str(root / ".claude" / "memory")
    if settings.get("autoMemoryDirectory") != want:
        settings["autoMemoryDirectory"] = want
        path.write_text(json.dumps(settings, indent=2) + "\n")
    return 0


def logged_in(root: Path) -> bool:
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(root / ".claude-account")}
    r = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, env=env)
    return '"loggedIn": true' in r.stdout


# ---------------------------------------------------------------- the commands

def new(dest: Path, rest: list[str]) -> int:
    dest = dest.expanduser().resolve()
    if dest.exists() and any(dest.iterdir()):
        raise SystemExit(f"{dest} exists and is not empty")
    files = run("git", "-C", str(TEMPLATE), "ls-files", "-co", "--exclude-standard", "-z").split("\0")
    for rel in filter(None, files):
        if (TEMPLATE / rel).is_file():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(TEMPLATE / rel, dest / rel)
    run("git", "init", "-q", "-b", "main", str(dest))
    for key in ("user.name", "user.email"):  # the new project commits as the template does
        value = run("git", "-C", str(TEMPLATE), "config", "--local", key, check=False)
        if value:
            run("git", "-C", str(dest), "config", "--local", key, value)
    print(f"Created {dest} from the template.\n")
    os.execv(sys.executable, [sys.executable, str(dest / "harness" / "init.py"), *rest])


def setup(root: Path, args) -> int:
    goal_path = root / "GOAL.md"
    text = goal_path.read_text()
    print(f"Setting up the agent harness in {root.name}/. Enter keeps the [current value]; GOAL.md can be edited "
          "any time.\n")

    old_goal = section(text, "# Goal")
    goal = args.goal or ask("1/6 The goal: what should exist when the agent is done, and for whom?",
                            "" if placeholder(old_goal) else old_goal, args)
    if not goal:
        raise SystemExit("A goal is needed: run ./agent init again, or edit GOAL.md.")
    text = set_section(text, "# Goal", goal)

    old_done = section(text, "## Done when")
    done = args.done or ask("2/6 How will you know it is done? Criteria separated by ';' (Enter: the planner "
                            "proposes them, and you confirm them when it thinks it is done)",
                            "" if placeholder(old_done) else old_done, args)
    if done and done != old_done:
        text = set_section(text, "## Done when", "\n".join(f"- {d.strip().lstrip('- ')}" for d in
                                                          re.split(r";|\n", done) if d.strip()))

    have = [d.name for d in sorted(root.iterdir()) if (d / ".git").exists() and d != root]
    specs = args.repos if args.repos is not None else ask(
        "3/6 Existing repos to work on: git URLs or local paths, separated by spaces (quote a path with spaces)"
        + (f" (already here: {', '.join(have)})" if have else " (Enter: start fresh)"), "", args)

    autonomy = args.autonomy or ask("4/6 How far may it go on its own? 'local': commit locally, never push; 'push': "
                                    "also push each finished job", front(text, "autonomy") or "local", args)
    if autonomy not in ("local", "push"):
        raise SystemExit("autonomy is 'local' or 'push'")
    text = set_front(text, "autonomy", autonomy)

    topic = args.topic or ask("5/6 Phone pings: the ntfy topic. Install the ntfy app (ntfy.sh), tap +, and subscribe "
                              "to this topic", env_get(root, "NTFY_TOPIC") or os.environ.get("NTFY_TOPIC")
                              or f"{re.sub(r'[^a-z0-9]+', '-', root.name.lower())}-{secrets.token_hex(8)}", args)

    detected = (front(text, "commit_name") or run("git", "-C", str(root), "config", "user.name", check=False),
                front(text, "commit_email") or run("git", "-C", str(root), "config", "user.email", check=False))
    who = args.identity or ask("6/6 Commits are authored as", f"{detected[0]} <{detected[1]}>", args)
    m = re.match(r"^\s*(.+?)\s*<([^>]+)>\s*$", who)
    identity = (m.group(1), m.group(2)) if m else detected
    text = set_front(set_front(text, "commit_name", identity[0]), "commit_email", identity[1])

    goal_path.write_text(text)
    env_set(root, "NTFY_TOPIC", topic)
    memory_dir(root)
    set_identity(root, identity)
    for name in have:
        add_row(root, name, run("git", "-C", str(root / name), "remote", "get-url", "origin", check=False))
    added = [n for spec in shlex.split(specs) if (n := add_repo(root, spec, identity)) and n not in have]
    if not added and not have:
        run("git", "init", "-q", "-b", "main", str(root / "app"))
        set_identity(root / "app", identity)
        run("git", "-C", str(root / "app"), "commit", "-q", "--allow-empty", "-m", "Start app")
        add_row(root, "app", "")
        added = ["app"]
        print("  created app/, an empty repo for the project's code")
    commit_setup(root, identity)

    sys.path.insert(0, str(root / "harness"))
    from notify import push
    sent = push(f"{root.name} is set up: pings from its agent arrive here.")
    print(f"\nGoal, done-when and autonomy: GOAL.md\nRepos: {', '.join(have + added) or 'none'}\n"
          f"Phone: ntfy topic {topic} ({'test push sent' if sent else 'the push failed; check the topic'})")
    if not args.yes and sys.stdin.isatty() and not logged_in(root):
        if ask("This folder keeps its own Claude login, in .claude-account/. Log in now? (y/n)", "y", args) == "y":
            subprocess.run(["claude", "auth", "login"],
                           env={**os.environ, "CLAUDE_CONFIG_DIR": str(root / ".claude-account")})
    if not (args.no_start or args.yes) and sys.stdin.isatty() and ask(
            "Start the loop now? It plans first, then works item by item. (y/n)", "y", args) == "y":
        subprocess.run([sys.executable, str(root / "harness" / "work.py"), "--start"], cwd=root)
    print("\nNext: ./agent work (start the loop), ./agent (talk to it), ./agent status (what waits on you).")
    return 0


def main() -> int:
    if sys.argv[1:2] == ["--launch"]:  # everything after it is Claude Code's own
        return launch(TEMPLATE, sys.argv[2:])
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--new", type=Path)
    ap.add_argument("--clone", action="store_true")
    ap.add_argument("--goal")
    ap.add_argument("--done")
    ap.add_argument("--repos")
    ap.add_argument("--autonomy")
    ap.add_argument("--topic")
    ap.add_argument("--identity")
    ap.add_argument("--yes", action="store_true", help="accept the default for every question not given")
    ap.add_argument("--no-start", action="store_true")
    args = ap.parse_args()
    root = TEMPLATE
    if args.new:
        answers = [x for k in ("goal", "done", "repos", "autonomy", "topic", "identity")
                   if getattr(args, k) is not None for x in (f"--{k}", getattr(args, k))]
        return new(args.new, answers + [f for f, on in (("--yes", args.yes), ("--no-start", args.no_start)) if on])
    if args.clone:
        return clone_missing(root)
    return setup(root, args)


if __name__ == "__main__":
    sys.exit(main())
