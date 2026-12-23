#!/usr/bin/env python3
"""Sets up a harness: makes its folder from this template, asks a few questions, offers phone pings, starts.

Usage: ./agent init <folder>     in the template: make a harness in <folder>, a new one or one holding your repos
       ./agent init <git repo>   in the template: make a harness beside it (it asks where) and clone it in;
                                 in a harness: clone it in for a goal of its own. A URL or a local path
       ./agent init              in a harness: add a goal, or change whether it may push
Options, for scripts: <git repo> <folder> (the harness's folder, not asked) --goal TEXT --done "A; B"
                      --repos "SPEC ..." --autonomy local|push --topic TOPIC --identity "Name <email>"
                      --no-phone (no phone pings) --yes (accept every default) --no-start
       harness/init.py --clone | --secret NAME | --launch [claude options]   (what `./agent clone`,
       `./agent secret` and `./agent` run)

Re-running it is safe: it adds goals and never rewrites them, keeps every other line of .env, and never
overwrites a folder.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

from work import HEADING_RE, Paths, config, goals, outside_fences, read_env, running, unquote

ROOT = Path(__file__).resolve().parent.parent
MARKER = ".template"  # only the template has it, and a harness made from it does not
ROW_RE = re.compile(r"^\| `?([^`|/]+)/?`? \| ([^|]*) \| ([^|]*) \|\s*$")


def caller_path(text: str) -> Path:
    """A path as typed, from where ./agent was run: the wrapper itself runs from the harness."""
    return (Path(os.environ.get("AGENT_CWD") or os.getcwd()) / Path(text).expanduser()).resolve()


def is_url(spec: str) -> bool:
    return ":" in spec.split("/")[0]  # git's own rule: a colon before any slash makes it a URL


def local_source(spec: str) -> Path | None:
    """The folder a repo spec clones from on this computer: a path, or a file:// URL; None for a remote."""
    if not is_url(spec):
        return Path(spec)
    url = urllib.parse.urlparse(spec)
    return (Path(urllib.parse.unquote(url.path)).resolve()
            if url.scheme == "file" and url.netloc in ("", "localhost") else None)


def is_harness(path: Path) -> bool:
    return (path / "harness" / "work.py").is_file() and (path / "GOAL.md").is_file()


def as_repo(target: str) -> str:
    """target as a repo to clone in: a git URL as given, a local git repo as its absolute path; else empty."""
    if is_url(target):
        return target
    path = caller_path(target)
    return str(path) if os.path.lexists(path / ".git") and not is_harness(path) else ""


def has_login(spec: str) -> bool:
    return bool(re.match(r"^(?!ssh://)[\w+.-]+://[^/]*@", spec))  # https://user:token@host/...: kept out of files


def is_bare(path: Path) -> bool:
    return path.is_dir() and run("git", "-C", str(path), "rev-parse", "--is-bare-repository", check=False) == "true"


def template_files() -> list[str]:
    return [rel for rel in run("git", "-C", str(ROOT), "ls-files", "-co", "--exclude-standard", "-z").split("\0")
            if rel and rel not in (MARKER, "LICENSE") and (ROOT / rel).is_file()]


def repo_name(spec: str) -> str:
    return re.sub(r"\.git$", "", spec.rstrip("/").split("/")[-1].split(":")[-1])


def run(*cmd, cwd=None, check=True) -> str:
    r = subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise SystemExit(f"{' '.join(cmd[:3])}: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def interactive(args) -> bool:
    return not args.yes and sys.stdin.isatty()


def ask(question: str, default: str, args) -> str:
    if not interactive(args):
        return default
    shown = f" [{default}]" if default and "\n" not in default else ""
    answer = input(f"{question}{shown}\n> ").strip()
    print()
    return answer or default


# ---------------------------------------------------------------- GOAL.md

def set_front(text: str, key: str, value: str) -> str:
    """Sets one front-matter value, keeping its comment aligned."""
    def line(m):
        out = f"{key}: {value}".rstrip() if value else f"{key}:"
        return f"{out.ljust(24)} {m.group(1)}" if m.group(1) else out
    return re.sub(rf"^{re.escape(key)}:[^#\n]*(#[^\n]*)?$", line, text, count=1, flags=re.M)


def front(text: str, key: str) -> str:
    m = re.search(rf"^{re.escape(key)}:[ \t]*([^#\n]*)", text, re.M)
    return m.group(1).strip() if m else ""


def goal_block(goal: str, done: str, folders: list[str]) -> str:
    """One `## Goal:` section: the answer's first line is its title, any further lines its description."""
    title, _, body = goal.strip().partition("\n")
    criteria = [c for c in (part.strip().lstrip("-* ").strip() for part in re.split(r";|\n", done)) if c]
    return "\n".join([
        f"## Goal: {title.strip()}", "", *([body.strip(), ""] if body.strip() else []),
        "Repos: " + (", ".join(f"`{f}/`" for f in folders) or "none yet"), "", "Done when:", "",
        *([f"- {c}" for c in criteria] or ["- <The planner proposes these when it thinks this goal is met; "
                                           "write the ones you accept here.>"]), ""])


def add_goal(text: str, block: str) -> str:
    """Puts a goal last under `# Goals`, in place of the template's placeholder goal while that is there."""
    def headings(lines):  # the heading lines outside code fences, as work.goals() reads them
        outside = outside_fences([line.rstrip("\n") for line in lines])
        return [i for i, line in enumerate(lines) if outside[i] and HEADING_RE.match(line)]
    lines = text.splitlines(keepends=True)
    heads = headings(lines)
    placeholder = next((i for i in heads if lines[i].startswith("## Goal: <")), None)
    if placeholder is not None:
        del lines[placeholder:next((i for i in heads if i > placeholder), len(lines))]
        heads = headings(lines)
    top = next((i for i in heads if lines[i].rstrip() == "# Goals"), None)
    if top is None:
        return f"{''.join(lines).rstrip()}\n\n# Goals\n\n{block}"
    end = next((i for i in heads if i > top and lines[i].startswith("# ")), len(lines))
    rest = "".join(lines[end:])
    return f"{''.join(lines[:end]).rstrip()}\n\n{block}" + (f"\n{rest}" if rest else "")


# ---------------------------------------------------------------- repos

def table_rows(root: Path) -> list[tuple[str, str, str]]:
    text = (root / "AGENTS.md").read_text()
    body = text.split("## Repos", 1)[1].split("\n## ", 1)[0] if "## Repos" in text else ""
    return [m.groups() for line in body.splitlines() if (m := ROW_RE.match(line))
            and m.group(1).strip() not in ("Folder", "---")]


def add_row(root: Path, folder: str, remote: str) -> None:
    path = root / "AGENTS.md"
    text = path.read_text()
    if any(f.strip() == folder for f, _, _ in table_rows(root)):
        return
    header = "| Folder | Remote | What it is |\n|---|---|---|\n"
    text = text.replace(header, header + f"| `{folder}/` | {remote or 'none'} | to be described |\n", 1)
    path.write_text(text)


def repos_here(root: Path) -> list[str]:
    return [d.name for d in sorted(root.iterdir()) if d.is_dir() and (d / ".git").exists()]


def remote_url(repo: Path, name: str = "origin") -> str:
    return run("git", "-C", str(repo), "remote", "get-url", name, check=False)


def add_repo(root: Path, spec: str, identity: tuple[str, str]) -> str:
    """Puts one repo in the harness and returns its folder, or empty when it was skipped. A folder here is used
    as it is; any other bare name becomes a new empty repo; a local path or a git URL is cloned in."""
    if has_login(spec):
        print("  skipped a URL with a login or token in it: give it without, and git's credential helper supplies it")
        return ""
    if "/" not in spec and ":" not in spec and not spec.startswith("~"):
        here = root / spec
        if spec.startswith("."):
            print(f"  skipped {spec}: a name starting with a dot is the harness's own")
            return ""
        if (here / ".git").exists():
            add_row(root, spec, remote_url(here))
            return spec
        if os.path.lexists(here) or not re.fullmatch(r"[A-Za-z0-9._-]+", spec):
            print(f"  skipped {spec}: not a repo here, nor a usable name for a new one")
            return ""
        run("git", "init", "-q", "-b", "main", str(here))
        set_identity(here, identity)
        run("git", "-C", str(here), "commit", "-q", "--allow-empty", "-m", f"Start {spec}")
        add_row(root, spec, "")
        print(f"  created {spec}/, a new empty repo")
        return spec
    local = caller_path(spec)
    if local.is_dir():
        if not (local / ".git").exists():
            print(f"  skipped {spec}: not a git repo")
            return ""
        src, name = local.resolve(), repo_name(str(local.resolve()))
        remote = remote_url(src)
        if has_login(remote):
            remote = re.sub(r"(://)[^/]*@", r"\1", remote, count=1)
            print(f"  note: {spec}'s remote carries a login; the copy's does not, so git's credential helper supplies it")
        if remote and not is_url(remote) and not Path(remote).expanduser().is_absolute():
            remote = str((src / remote).resolve())  # a relative remote names the same place from the copy
    else:
        src, name, remote = spec, repo_name(spec), spec
    dest = root / name
    if name.startswith("."):
        print(f"  skipped {spec}: a name starting with a dot is the harness's own")
        return ""
    if os.path.lexists(dest):
        same = (dest / ".git").exists() and (dest.resolve() == src or bool(
            {remote_url(dest), remote_url(dest, "local")} & ({remote, str(src)} - {""})))
        if not same:
            print(f"  skipped {spec}: {name}/ here already holds something else")
            return ""
        print(f"  kept {name}/: it is already here")
        add_row(root, name, remote_url(dest))
        return name
    run("git", "clone", "-q", str(src), str(dest))
    if isinstance(src, Path):
        if remote:  # pushes go where the original pushes; the original stays reachable as `local`
            run("git", "-C", str(dest), "remote", "set-url", "origin", remote)
            run("git", "-C", str(dest), "remote", "add", "local", str(src))
        else:
            source_only(dest)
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


def source_only(repo: Path) -> None:
    """A clone of a local repo with no remote: the original is a source to fetch from, never a push target."""
    run("git", "-C", str(repo), "remote", "rename", "origin", "local")
    run("git", "-C", str(repo), "branch", "--unset-upstream", check=False)


def clone_missing(root: Path) -> int:
    for folder, remote, _ in table_rows(root):
        folder, remote = folder.strip(), remote.strip()
        if not (root / folder).exists() and remote and remote != "none":
            run("git", "clone", "-q", remote, str(root / folder))
            if Path(remote).expanduser().is_dir():
                source_only(root / folder)
            print(f"cloned {folder}/")
    return 0


# ---------------------------------------------------------------- .env, memory, login

def env_set(root: Path, key: str, value: str) -> None:
    path = root / ".env"
    if not path.exists():
        path.touch(mode=0o600)  # private before anything is in it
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


def save_secret(root: Path, name: str) -> int:
    """`./agent secret NAME`: the value into .env, never shown. Typed at a terminal (hidden), it may replace one;
    piped in, as an agent saves a token it obtained, it only adds a name that is set nowhere yet."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise SystemExit(f"{name} is not a variable name")
    typed = sys.stdin.isatty() and not os.environ.get("HARNESS_JOB")  # a loop job never replaces one
    value = (getpass.getpass(f"{name} (the value stays hidden): ") if typed else sys.stdin.read()).strip()
    if len(value.splitlines()) != 1:  # every separator .env's reader splits on
        raise SystemExit(f"{name}: give the value alone, on one line")
    if not typed and (read_env(root).get(name) or os.environ.get(name, "").strip()):
        raise SystemExit(f"{name} is already set; only the owner replaces it, with ./agent secret {name} typed in")
    if unquote(value) != value:  # .env's reader drops one pair of outer quotes: keep the value's own
        value = ("'" if value[0] == '"' else '"') + value + ("'" if value[0] == '"' else '"')
    env_set(root, name, value)
    saved = Paths(root).work / "secrets"  # always scanned for before a commit, whatever the value looks like
    saved.parent.mkdir(exist_ok=True)
    names = set(saved.read_text().split()) if saved.exists() else set()
    saved.write_text("".join(f"{n}\n" for n in sorted(names | {name})))
    print(f"{name} is saved in .env")
    return 0


def env_get(root: Path, key: str) -> str:
    return read_env(root).get(key, "")


def launch(root: Path, claude_args: list[str]) -> int:
    """Runs Claude Code here: .env's secrets (not the phone's), this folder's own login, GOAL.md's model."""
    memory_dir(root)
    env = {**os.environ, **{k: v for k, v in read_env(root).items() if not k.startswith("NTFY_")}}
    env["CLAUDE_CONFIG_DIR"] = str(root / ".claude-account")  # last, so .env cannot move the login elsewhere
    if not logged_in(root):
        print("This folder has its own Claude login; sign in once.")
        subprocess.run(["claude", "auth", "login"], env=env)
    conf = config(root)
    os.execvpe("claude", ["claude", "--model", conf["model"], "--effort", conf["effort"],
                          "--permission-mode", conf["permission_mode"], *claude_args], env)


def commit_setup(root: Path, identity: tuple[str, str]) -> None:
    """Commits the answers, so the loop starts from a clean harness: the whole scaffold the first time."""
    set_identity(root, identity)
    if not run("git", "-C", str(root), "rev-parse", "-q", "--verify", "HEAD", check=False):
        run("git", "-C", str(root), "add", "-A")
        run("git", "-C", str(root), "commit", "-q", "-m", f"Start {root.name} from the agent harness template")
    elif run("git", "-C", str(root), "status", "--porcelain", "--", "GOAL.md", "AGENTS.md", check=False):
        run("git", "-C", str(root), "commit", "-q", "--only", "-m", "Update the goals and repos", "--",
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
    """Makes a harness in dest, a new folder or a plain one holding repos, from this template; then sets it up."""
    dest = dest.expanduser().resolve()
    if dest == ROOT:
        raise SystemExit("This folder is the template. Give the folder for your project: "
                         "./agent init ~/projects/my-project")
    if is_harness(dest):
        raise SystemExit(f"{dest} is already a harness: cd there and run ./agent init to add a goal or a repo.")
    if os.path.lexists(dest / ".git"):
        raise SystemExit(f"{dest} is a git repo, and a harness needs a folder of its own: pick another. "
                         f"(./agent init {dest} makes one beside it, with a copy of the repo.)")
    if is_bare(dest):
        raise SystemExit(f"{dest} is a bare git repo, and a harness needs a folder of its own: pick another. "
                         f"(./agent init file://{dest} makes one with a copy of the repo.)")
    if dest.exists() and not dest.is_dir():
        raise SystemExit(f"{dest} is a file, not a folder")
    files = template_files()
    clash = sorted({rel.split("/")[0] for rel in files if os.path.lexists(dest / rel.split("/")[0])})
    if clash:
        raise SystemExit(f"{dest} already has {', '.join(clash)}, where the harness puts its own files: move "
                         "them, or pick another folder.")
    for rel in files:
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest / rel)
    run("git", "init", "-q", "-b", "main", str(dest))
    for key in ("user.name", "user.email"):  # the harness commits as the template does
        value = run("git", "-C", str(ROOT), "config", "--local", key, check=False)
        if value:
            run("git", "-C", str(dest), "config", "--local", key, value)
    print(f"Made {dest} from the template.\n")
    os.execv(sys.executable, [sys.executable, str(dest / "harness" / "init.py"), *rest])


def author(root: Path, text: str, args) -> tuple[str, str]:
    """Who commits: --identity, else GOAL.md's, else this repo's own git identity, else ("", "") for git's global
    one. Asks only when git has none at all, so a global identity is never copied into a file."""
    def parse(who: str):
        m = re.match(r"^\s*(.+?)\s*<([^>]+)>\s*$", who)
        return (m.group(1), m.group(2)) if m else None
    if args.identity:
        return parse(args.identity) or sys.exit("--identity is 'Name <address>'")
    local = tuple(run("git", "-C", str(root), "config", "--local", f"user.{k}", check=False) for k in ("name", "email"))
    for found in ((front(text, "commit_name"), front(text, "commit_email")), local):
        if all(found):
            return found
    if subprocess.run(["git", "-C", str(root), "config", "--get", "user.email"],
                      stdout=subprocess.DEVNULL).returncode == 0:
        return "", ""
    return parse(ask("Git has no commit author yet. Commits are made as (Name <address>)", "", args)) or sys.exit(
        "A commit author is needed: --identity 'Name <address>', or set one with git config --global.")


def phone(root: Path, args) -> bool:
    """Asks whether pings go to the owner's phone. If so, saves the topic and, the first time, shows how to get
    them on the phone and sends a test. Optional: without a topic, pings stay on this computer (a desktop
    notification on macOS) and ./agent status lists what waits. False only when the test did not arrive."""
    from notify import push
    known, tested = env_get(root, "NTFY_TOPIC"), Paths(root).work / "phone-tested"
    off = Paths(root).work / "phone-off"  # the owner said no; asked again at each ./agent init, no as the default
    if known and not args.topic and not args.no_phone and tested.exists():
        return True
    wanted = not args.no_phone and (bool(args.topic) or ask(
        "Ping your phone when it needs you? Through ntfy, a free app with no account (y/n; n keeps the pings on "
        "this computer)", "n" if off.exists() else "y", args).lower().startswith("y"))
    if not wanted:
        env_set(root, "NTFY_TOPIC", "")
        tested.unlink(missing_ok=True)
        off.parent.mkdir(exist_ok=True)
        off.touch()
        return True
    off.unlink(missing_ok=True)
    shared = os.environ.get("NTFY_TOPIC", "")  # a topic the owner already subscribes to
    slug = re.sub(r"[^a-z0-9]+", "-", root.name.lower()).strip("-") or "harness"
    topic = args.topic or known or shared or f"{slug}-{secrets.token_hex(6)}"
    env_set(root, "NTFY_TOPIC", topic)
    tested.unlink(missing_ok=True)
    if interactive(args) and topic != shared:
        print("Phone pings: when it needs you, the harness pings your phone through ntfy, a free notification app\n"
              "that needs no account.\n"
              "  1. Install ntfy from the App Store or Google Play.\n"
              f"  2. In the app, tap + and subscribe to:  {topic}\n")
        input("Press Enter when done, and a test ping goes out. ")
    sent = push(f"{root.name} is set up: pings from its agent arrive here.")
    if not interactive(args):
        return sent
    if not sent or not ask("Did it arrive on your phone? (y/n)", "", args).lower().startswith("y"):
        print(f"Check that the app shows the topic exactly as {topic}; ./agent ping sends another test, and "
              "./agent init tries again.")
        return False
    tested.parent.mkdir(exist_ok=True)
    tested.touch()
    return True


def setup(root: Path, args) -> int:
    if running(Paths(root)):
        raise SystemExit("The loop is running: ./agent stop, then ./agent init again.")
    path = root / "GOAL.md"
    text = path.read_text()
    print(f"Setting up the harness in {root}. Enter accepts the [suggestion]; your answers go in GOAL.md, which "
          "you can edit any time.\n")
    before = [title for title, _ in goals(root)]
    if before:
        print("Goals so far:\n" + "".join(f"  - {t}\n" for t in before))
    identity = author(root, text, args)
    adopted = add_repo(root, args.adopt, identity) if args.adopt else ""
    if args.adopt and not adopted:
        raise SystemExit(f"Nothing changed: {repo_name(args.adopt)} could not come in, as said above.")
    have, added = repos_here(root), []
    while True:
        first = not added
        if first and args.goal:
            goal = args.goal
        elif args.goal or not interactive(args):
            break
        else:
            goal = ask("What should the agent build or achieve, and for whom?" if first and not before else
                       f"What should the agent do in {adopted}/? Describe that goal, or press Enter to skip"
                       if first and adopted else "Another goal? Describe it, or press Enter to finish", "", args)
        if not goal:
            break
        done = args.done if first and args.done is not None else ask(
            "How will you know it is done? Checkable outcomes, separated by ';' (Enter: the agent proposes them)",
            "", args)
        default = (shlex.quote(adopted) if first and adopted else " ".join(shlex.quote(h) for h in have)) or "app"
        specs = (args.repos if first and args.repos is not None else "") or ask(
            "Which repos does it work in? Folders here, git URLs or local paths, or a name for a new empty repo",
            default, args)
        folders = list(dict.fromkeys(f for spec in shlex.split(specs or default)
                                     if (f := add_repo(root, spec, identity))))
        have += [f for f in folders if f not in have]
        text = add_goal(text, goal_block(goal, done, folders))
        added.append(goal)
    if not before and not added:
        raise SystemExit("A goal is needed: run ./agent init again, or write one in GOAL.md.")

    was = front(text, "autonomy") or "local"
    autonomy = args.autonomy or {"y": "push", "n": "local"}.get(ask(
        "May it push finished work to your repos' remotes? (y/n; n keeps every commit on this computer)",
        "y" if was == "push" else "n", args).lower()[:1], "")
    if autonomy not in ("local", "push"):
        raise SystemExit("Answer y or n (or --autonomy local|push).")
    text = set_front(text, "autonomy", autonomy)
    if all(identity):
        text = set_front(set_front(text, "commit_name", identity[0]), "commit_email", identity[1])
    path.write_text(text)
    memory_dir(root)
    for name in repos_here(root):
        add_row(root, name, remote_url(root / name))
    commit_setup(root, identity)

    arrived = phone(root, args)
    topic = env_get(root, "NTFY_TOPIC")
    pings = (f"ntfy topic {topic} (./agent ping sends a test)" if topic else
             "on this computer only (./agent init turns on phone pings)")
    if interactive(args) and not logged_in(root):
        if ask("This harness keeps its own Claude login, in .claude-account/. Log in now? (y/n)", "y", args) == "y":
            subprocess.run(["claude", "auth", "login"],
                           env={**os.environ, "CLAUDE_CONFIG_DIR": str(root / ".claude-account")})
    print(f"\nReady: {root}\n"
          f"  Goals   {len(before) + len(added)}, in GOAL.md (./agent init adds one)\n"
          f"  Repos   {', '.join(repos_here(root)) or 'none yet'}\n"
          f"  Pushes  {'yes, each finished job' if autonomy == 'push' else 'no, commits stay on this computer'}\n"
          f"  Pings   {pings}\n")
    if arrived and not args.no_start and interactive(args) and ask(
            "Start working now? It plans first, then works item by item, in the background. (y/n)", "y", args) == "y":
        subprocess.run([sys.executable, str(root / "harness" / "work.py"), "--start"], cwd=root)
    where = "" if Path.cwd().resolve() == root else f"cd {shlex.quote(str(root))}, then "
    print(f"Next: {where}./agent status (what it is doing, what waits on you), ./agent (talk to it), "
          "./agent work (start), ./agent stop.")
    return 0


def main() -> int:
    if sys.argv[1:2] == ["--launch"]:  # everything after it is Claude Code's own
        return launch(ROOT, sys.argv[2:])
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("target", nargs="?", help="the harness's folder, or a git repo (URL or path) to make one for")
    ap.add_argument("where", nargs="?", help="after a repo: the harness's folder, instead of asking")
    ap.add_argument("--clone", action="store_true")
    ap.add_argument("--secret", metavar="NAME")
    for flag in ("--goal", "--done", "--repos", "--autonomy", "--topic", "--identity"):
        ap.add_argument(flag)
    ap.add_argument("--yes", action="store_true", help="accept the default for every question not given")
    ap.add_argument("--no-start", action="store_true")
    ap.add_argument("--no-phone", action="store_true", help="no phone pings: they stay on this computer")
    args = ap.parse_args()
    if args.clone:
        return clone_missing(ROOT)
    if args.secret:
        return save_secret(ROOT, args.secret)
    template = (ROOT / MARKER).exists()
    if template and not args.target:
        args.target = ask("Where should the harness live? A new folder, one that holds your project's repos, or a "
                          "git repo to make it for (for example ~/projects/my-project)", "", args)
        if not args.target:
            raise SystemExit("Usage: ./agent init <folder or git repo>, for example ./agent init ~/projects/my-project")
    args.adopt = as_repo(args.target) if args.target else ""
    if has_login(args.adopt):
        raise SystemExit("That URL carries a login or token, which would end up in AGENTS.md: give it without, and "
                         "git's credential helper supplies it.")
    if args.where and not args.adopt:
        raise SystemExit(f"{args.target} is not a git repo, so it takes no second folder: ./agent init <folder>, or "
                         "./agent init <git repo> [<folder>]")
    if args.where and not template:
        raise SystemExit("In a harness, ./agent init <git repo> takes no folder: the repo comes in here.")
    if not template:
        if args.target and not args.adopt and caller_path(args.target) != ROOT:
            raise SystemExit(f"{ROOT} is a harness, not the template: run ./agent init {args.target} in the "
                             "template to make another. Here, ./agent init <git repo> brings a repo in.")
        return setup(ROOT, args)
    if args.adopt:
        name = repo_name(args.adopt)
        if name.startswith(".") or name in {rel.split("/")[0] for rel in template_files()}:
            raise SystemExit(f"The harness keeps its own {name} at its top, so a repo named {name} cannot come in "
                             f"under that name: run ./agent init <folder>, clone the repo there under another name, "
                             "and run ./agent init in it.")
        if is_url(args.adopt):
            r = subprocess.run(["git", "ls-remote", "-q", args.adopt, "HEAD"], capture_output=True, text=True)
            if r.returncode:
                raise SystemExit(f"Git cannot reach {args.adopt}: {r.stderr.strip()[:300]}")
        default = str((ROOT.parent if is_url(args.adopt) else Path(args.adopt).parent) / f"{name}-agent")
        home = str(Path.home())
        shown = "~" + default[len(home):] if default.startswith(home + "/") else default
        folder = caller_path(args.where or ask(f"Where should the harness for {name} live? It clones {name} into "
                                               "it and works on that copy", shown, args))
        src = local_source(args.adopt)
        if src and (folder == src or src in folder.parents):
            raise SystemExit(f"The harness works on a copy of {name}, so its folder cannot be inside the repo: "
                             "pick another.")
        if os.path.lexists(folder / name):
            raise SystemExit(f"{folder} already has a {name}, and the harness clones {name} there as a copy: pick "
                             "another folder.")
    else:
        folder = caller_path(args.target)
    answers = [x for k in ("goal", "done", "repos", "autonomy", "topic", "identity")
               if getattr(args, k) is not None for x in (f"--{k}", getattr(args, k))]
    flags = [f for f, on in (("--yes", args.yes), ("--no-start", args.no_start), ("--no-phone", args.no_phone)) if on]
    return new(folder, [args.adopt] * bool(args.adopt) + answers + flags)


if __name__ == "__main__":
    sys.exit(main())


