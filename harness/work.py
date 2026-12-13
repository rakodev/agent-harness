#!/usr/bin/env python3
"""The work loop: plans toward GOAL.md, does one backlog item per fresh agent session, checks it, commits it.

Usage: harness/work.py --start | --run | --once | --dry-run | --status | --stop [--now]

Each job runs in a new headless session (a clean context), so the files on disk are the only memory:
docs/BACKLOG.md, the archive, the decisions log and git. The agent never commits; this script does,
after its checks. The prompts it sends are harness/JOB.md, PLAN.md and EVALUATE.md.
Guardrails here catch an agent's accidents; they are not a sandbox against a hostile one.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

HARNESS = Path(__file__).resolve().parent
sys.path.insert(0, str(HARNESS))
from notify import push  # noqa: E402

AGENT = "work-loop"
LEVELS = ("P0", "P1", "P2")
ITEM_RE = re.compile(r"^### (P[0-2]) - (.+?)\s*$")
HEADING_RE = re.compile(r"^#{1,3} ")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
STATUS_RE = re.compile(r"^- Status: In progress \((?P<agent>[^,()]+), (?P<date>\d{4}-\d{2}-\d{2})\)")
NEEDS_RE = re.compile(r"^- Needs secret: (?P<name>[A-Za-z_][A-Za-z0-9_]*)\b")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SECRET_NAME_RE = re.compile(r"KEY|TOKEN|SECRET|PASS|PWD|PRIVATE|CREDENTIAL|AUTH|DSN|COOKIE|SESSION", re.I)
WAITING, ATTEMPT, STOPPED = "- Waiting on the owner", "- Attempt", "- Stopped"
TRACKERS = ("docs/BACKLOG.md", "docs/ARCHIVE.md", "docs/DECISIONS.md", ".env.example")
MEMORY = ".claude/memory/"  # lessons, committed with the trackers whatever the job's outcome
PROTECTED = ("GOAL.md", "harness/")
HEADING_RE = re.compile(r"^#{1,6}(?:\s|$)")
STUB_MARK = "HARNESS_CHECK_STUB"
LIMIT_RE = re.compile(r"(?:reached|hit) your [^\n]{0,40}limit|usage limit|session limit", re.I)
DROPPED_RE = re.compile(
    r"API Error: (?:Connection (?:refused|reset|error)|Request timed out|.*\b(?:ECONNREFUSED|ECONNRESET"
    r"|ETIMEDOUT|EAI_AGAIN|socket hang up|overloaded|50[0234]|529)\b)", re.I)
RESET_RE = re.compile(r"resets (?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ampm>[ap]m)(?:\s*\((?P<tz>[^)]+)\))?", re.I)
SECRET_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"
    r"|\bsk-ant-[A-Za-z0-9_-]{20,}|\bsk-(?:proj-)?[A-Za-z0-9]{32,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[0-9A-Za-z_-]{35}"
    r"|\b[rs]k_live_[0-9A-Za-z]{20,}|\bxox[abprs]-[0-9A-Za-z-]{20,}")
AI_TRAILER_RE = re.compile(r"^[ \t]*(?:co-authored-by:|generated (?:with|by) |🤖).*\n?", re.I | re.M)
BUSY = ("MERGE_HEAD", "REBASE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG", "rebase-merge", "rebase-apply")
GIT_ENV_DROP = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME",
                "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
DEFAULTS = {"autonomy": "local", "model": "opus", "effort": "high", "permission_mode": "auto", "evaluator": "on",
            "job_timeout_minutes": "180", "commit_name": "", "commit_email": ""}
RESUME_PROMPT = ("You were stopped by {why}. Carry on with the same job from where you were, by the same "
                 "protocol, and end with the result JSON.")
FIX_PROMPT = ("An independent check of your work did not pass:\n\n{findings}\n\nFix what it found, by the same "
              "protocol, re-run the item's Verify and ./check.sh, and end with the result JSON again.")
MAX_RESUMES, MAX_DROPS, FIX_ROUNDS = 24, 5, 2
POLL = float(os.environ.get("HARNESS_POLL", "600"))
MAX_WAIT = float(os.environ.get("HARNESS_MAX_WAIT", "inf"))


def today() -> str:
    return dt.date.today().isoformat()


def log(msg: str) -> None:
    print(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def one_line(text) -> str:
    """Agent text flattened, so it can never add a heading or a control bullet to a tracker."""
    return " ".join(str(text).split())


class Halt(Exception):
    """A condition that stops the loop with the job's files left exactly as they are."""


class Paths:
    def __init__(self, root: Path):
        self.root = root
        self.backlog = root / "docs" / "BACKLOG.md"
        self.archive = root / "docs" / "ARCHIVE.md"
        self.decisions = root / "docs" / "DECISIONS.md"
        self.work = root / ".work"
        self.lock = self.work / "lock"
        self.state = self.work / "state.json"
        self.log = self.work / "driver.log"
        self.jobs = self.work / "jobs"
        self.stop = self.work / "stop"
        self.stop_now = self.work / "stop-now"


# ---------------------------------------------------------------- settings and secrets

def config(root: Path) -> dict:
    """GOAL.md's front matter (`key: value  # comment` lines between --- lines) over DEFAULTS."""
    conf = dict(DEFAULTS)
    goal = root / "GOAL.md"
    lines = goal.read_text().splitlines() if goal.exists() else []
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            key, sep, value = line.partition(":")
            if sep and key.strip() in DEFAULTS:
                conf[key.strip()] = value.split(" #")[0].strip().strip("'\"")
    return conf


def goals(root: Path) -> list[list]:
    """GOAL.md's goals as [title, has a real criterion under its `Done when:`]; placeholders (`<...>`) left out."""
    path = root / "GOAL.md"
    lines = path.read_text().splitlines() if path.exists() else []
    found, current, criteria = [], None, False
    for line, outside in zip(lines, outside_fences(lines)):
        text = line.strip()
        if not outside:
            continue
        if HEADING_RE.match(line):  # any heading ends a goal, so a later section's bullets never count
            title = line.removeprefix("## Goal:").strip() if line.startswith("## Goal:") else ""
            current, criteria = ([title, False] if title and not title.startswith("<") else None), False
            if current:
                found.append(current)
        elif current and text.lower() == "done when:":
            criteria = True
        elif current and criteria and text.startswith("- ") and not text.startswith("- <"):
            current[1] = True
    return found


def has_done_when(root: Path) -> bool:
    """True when GOAL.md has a goal, and every goal has at least one real criterion."""
    found = goals(root)
    return bool(found) and all(criteria for _, criteria in found)


def tracker(f: str) -> bool:
    """A harness file the loop commits with each job's bookkeeping: the trackers and the lessons."""
    return f in TRACKERS or f.startswith(MEMORY)


def read_env(root: Path) -> dict:
    """The root .env as a dict (KEY=VALUE lines, `export` and # comments allowed)."""
    env, path = {}, root / ".env"
    if path.is_file():
        for line in path.read_text(errors="ignore").splitlines():
            key, sep, value = line.partition("=")
            key = key.strip().removeprefix("export ").strip()
            if sep and NAME_RE.match(key):
                env[key] = unquote(value.strip())
    return env


def unquote(value: str) -> str:
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"" else value


def secret_set(root: Path, name: str) -> bool:
    return bool(read_env(root).get(name) or os.environ.get(name, "").strip())


def secret_values(root: Path) -> list[str]:
    """Values that look like secrets, from .env and from the environment the agent inherits, so none is committed."""
    saved = root / ".work" / "secrets"  # the names `./agent secret` saved: secrets whatever they look like
    named = set(saved.read_text().split()) if saved.exists() else set()
    values = [v for k, v in read_env(root).items() if (k in named and len(v) >= 6) or len(v) >= 8 and (
        SECRET_NAME_RE.search(k) or (len(v) >= 20 and re.search(r"[A-Za-z]", v) and re.search(r"\d", v)))]
    return values + [v for k, v in os.environ.items() if len(v) >= 8 and SECRET_NAME_RE.search(k)
                     and k not in ("PWD", "OLDPWD") and not v.startswith("/")]


# ---------------------------------------------------------------- git

def git(repo: Path, *args: str, check: bool = True) -> str:
    env = {k: v for k, v in os.environ.items() if k not in GIT_ENV_DROP}
    env["GIT_LITERAL_PATHSPECS"] = "1"
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, errors="replace", env=env)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} in {repo.name or '.'}: {r.stderr.strip()[:300]}")
    return r.stdout


def repos(root: Path) -> list[str]:
    """The harness itself (".") and every top-level folder that is its own git repo."""
    return ["."] + sorted(d.name for d in root.iterdir() if d.is_dir() and (d / ".git").exists())


def dirty_paths(repo: Path) -> set[str]:
    parts = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all").split("\0")
    paths, i = set(), 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if not entry:
            continue
        paths.add(entry[3:])
        if entry[0] in "RC":
            paths.add(parts[i])
            i += 1
    return paths


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "-q", "--verify", "HEAD", check=False).strip()


def unsound(repo: Path) -> str:
    """Why committing or stashing in this repo would be unsound, or empty."""
    if not git(repo, "symbolic-ref", "-q", "HEAD", check=False).strip():
        return "a detached HEAD"
    gitdir = Path(git(repo, "rev-parse", "--absolute-git-dir").strip())
    busy = [n for n in BUSY if (gitdir / n).exists()]
    return f"{busy[0]} in progress" if busy else ""


def digest(path: Path) -> str:
    if path.is_symlink():
        return "link:" + os.readlink(path)
    return hashlib.sha1(path.read_bytes()).hexdigest() if path.is_file() else "-"


def snapshot(root: Path) -> dict:
    """Per repo: HEAD, branch, and each uncommitted path with a digest of its content."""
    return {n: {"head": head(root / n), "branch": git(root / n, "symbolic-ref", "-q", "HEAD", check=False).strip(),
                "dirty": {d: digest(root / n / d) for d in sorted(dirty_paths(root / n))}} for n in repos(root)}


def changes(before: dict, after: dict) -> dict[str, list[str]]:
    """Per repo, the uncommitted paths whose content differs from the snapshot `before`."""
    out = {}
    for n, snap in after.items():
        old = before.get(n, {}).get("dirty", {})
        found = {d for d, h in snap["dirty"].items() if old.get(d) != h} | {d for d in old if d not in snap["dirty"]}
        if found:
            out[n] = sorted(found)
    return out


def set_identity(repo: Path, conf: dict) -> None:
    for key in ("name", "email"):
        value = conf[f"commit_{key}"]
        if value and git(repo, "config", "--local", f"user.{key}", check=False).strip() != value:
            git(repo, "config", "--local", f"user.{key}", value)


def ensure_head(repo: Path, conf: dict) -> None:
    """Gives a repo with no commits an empty first one (never the owner's staged files), so it can be stashed."""
    if not head(repo):
        set_identity(repo, conf)
        git(repo, "commit", "-q", "--allow-empty", "--only", "-m", f"Start {repo.name}")


def commit(repo: Path, paths: list[str], message: str, conf: dict) -> str:
    set_identity(repo, conf)
    tracked = set(git(repo, "ls-files", "-z", "--", *paths).split("\0"))
    untracked = [f for f in paths if f not in tracked and os.path.lexists(repo / f)]
    if untracked:
        git(repo, "add", "--", *untracked)
    git(repo, "commit", "-q", "--only", "-m", message, "--", *paths)
    landed = git(repo, "log", "-1", "--format=%ae%n%B")
    if conf["commit_email"] and landed.split("\n", 1)[0] != conf["commit_email"]:
        raise Halt(f"the commit in {repo.name or '.'} carries the wrong author")
    if AI_TRAILER_RE.search(landed.split("\n", 1)[-1]):
        raise Halt(f"the commit in {repo.name or '.'} carries an AI attribution line")
    return git(repo, "rev-parse", "--short", "HEAD").strip()


def stash(repo: Path, paths: list[str], label: str) -> str:
    """Stashes exactly these paths; returns the stash's short sha, or empty when none changed."""
    live = [f for f in paths if f in dirty_paths(repo)]
    if not live:
        return ""
    before = git(repo, "rev-parse", "-q", "--verify", "refs/stash", check=False).strip()
    git(repo, "stash", "push", "-u", "-q", "-m", label, "--", *live)
    after = git(repo, "rev-parse", "-q", "--verify", "refs/stash", check=False).strip()
    if not after or after == before:
        raise Halt(f"no stash was created in {repo.name or '.'}")
    return after[:10]


def added_text(repo: Path, paths: list[str]) -> str:
    """What a job adds: the added diff lines of tracked files, the whole of untracked ones."""
    tracked = set(git(repo, "ls-files", "-z", "--", *paths).split("\0")) - {""} if head(repo) else set()
    chunks = []
    if tracked:
        diff = git(repo, "diff", "--text", "HEAD", "--", *sorted(tracked), check=False)
        chunks += [line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]
    for rel in paths:
        f = repo / rel
        if rel in tracked:
            continue
        if f.is_symlink():
            chunks.append(os.readlink(f))
        elif f.is_file():
            if f.stat().st_size > 50_000_000:
                raise Halt(f"{repo.name or '.'}/{rel} is too large to check for secrets")
            chunks.append(f.read_bytes().decode(errors="ignore"))
    return "\n".join(chunks)


def push_target(repo: Path) -> tuple[str, str]:
    """(remote, ref) the current branch pushes to: its upstream, else origin's branch of the same name."""
    branch = git(repo, "symbolic-ref", "-q", "--short", "HEAD", check=False).strip()
    remote = git(repo, "config", f"branch.{branch}.remote", check=False).strip() or "origin"
    if not branch or remote not in git(repo, "remote", check=False).split():
        return "", ""
    return remote, git(repo, "config", f"branch.{branch}.merge", check=False).strip() or f"refs/heads/{branch}"


def push_repo(repo: Path) -> str:
    """Pushes the current branch, and only it; returns an error or empty. No remote: nothing to push."""
    remote, ref = push_target(repo)
    if not remote:
        return ""
    args = ["push", "-q", "-u", remote, f"HEAD:{ref}"]
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return "the push ran past 5 minutes"
    return "" if r.returncode == 0 else one_line(r.stderr)[:200]


def unpushed(root: Path) -> list[str]:
    """The repos with a remote whose current branch has commits the remote lacks."""
    out = []
    for n in repos(root):
        remote, ref = push_target(root / n)
        if remote and head(root / n):
            tracking = f"refs/remotes/{remote}/{ref.removeprefix('refs/heads/')}"
            theirs = git(root / n, "rev-parse", "-q", "--verify", tracking, check=False).strip()
            if not theirs or git(root / n, "rev-list", "--count", f"{theirs}..HEAD", check=False).strip() != "0":
                out.append(n)
    return out


def publish(p: "Paths", names: list[str]) -> None:
    """Pushes these repos and any that failed before; keeps the failures current in state, pings about new ones."""
    failures = dict(load_state(p).get("push_failures") or {})
    new = {}
    for n in dict.fromkeys([*names, *failures]):
        error = push_repo(p.root / n) if (p.root / n).is_dir() else ""
        failures.pop(n, None)
        if error:
            failures[n] = new[n] = error
    save_state(p, push_failures=failures)
    if new:
        push(f"could not push {', '.join(new)}: {'; '.join(new.values())}; the commits stay local", "high")


# ---------------------------------------------------------------- the backlog

def outside_fences(lines: list[str]) -> list[bool]:
    """Per line: True when it sits outside every backtick or tilde fence (fence lines count as inside)."""
    out, fence = [], ""
    for line in lines:
        if not fence:
            m = FENCE_RE.match(line)
            fence = m.group(1) if m else ""
            out.append(not m)
            continue
        indent = len(line) - len(line.lstrip(" "))
        bare = line.strip(" ").rstrip(" \t")
        if indent <= 3 and bare and set(bare) == {fence[0]} and len(bare) >= len(fence):
            fence = ""
        out.append(False)
    return out


def item_end(lines: list[str], outside: list[bool], start: int) -> int:
    end = start + 1
    while end < len(lines) and not (outside[end] and HEADING_RE.match(lines[end])):
        end += 1
    return end


def parse_items(p: Paths) -> list[dict]:
    lines = p.backlog.read_text().splitlines() if p.backlog.exists() else []
    outside = outside_fences(lines)
    headings = [l for l, o in zip(lines, outside) if o and ITEM_RE.match(l)]
    items = []
    for i, line in enumerate(lines):
        m = ITEM_RE.match(line) if outside[i] else None
        if not m:
            continue
        end = item_end(lines, outside, i)
        body = [l for l, o in zip(lines[i + 1:end], outside[i + 1:end]) if o]
        claim = next((c for c in map(STATUS_RE.match, body) if c), None)
        items.append({
            "level": m.group(1), "title": m.group(2), "heading": line, "text": "\n".join(lines[i:end]).rstrip(),
            "claim": f"{claim['agent']}, {claim['date']}" if claim else "",
            "waiting": [l for l in body if l.startswith(WAITING)],
            "needs": [n["name"] for n in map(NEEDS_RE.match, body) if n],
            "attempts": [l for l in body if l.startswith(ATTEMPT)],
            "ambiguous": headings.count(line) > 1,
            "key": (LEVELS.index(m.group(1)), i),
        })
    return sorted(items, key=lambda it: it["key"])


def pickable(it: dict) -> bool:
    return not (it["claim"] or it["waiting"] or it["needs"] or len(it["attempts"]) >= 2 or it["ambiguous"])


def pick(p: Paths) -> dict | None:
    return next((it for it in parse_items(p) if pickable(it)), None)


def owed(p: Paths) -> list[str]:
    """What only the owner can unblock, one line per item."""
    out = []
    for it in parse_items(p):
        asks = [f"./agent secret {n}" for n in it["needs"]] + [w.split(":", 1)[-1].strip() for w in it["waiting"]]
        if len(it["attempts"]) >= 2 and not it["claim"]:
            asks.append("failed twice; delete its Attempt bullets to retry")
        if asks:
            out.append(f"{it['title']}: {'; '.join(asks)}")
    return out


def rewrite_item(p: Paths, heading: str, change) -> None:
    lines = p.backlog.read_text().splitlines(keepends=True)
    bare = [l.rstrip("\n") for l in lines]
    outside = outside_fences(bare)
    found = [i for i, l in enumerate(bare) if outside[i] and l == heading]
    if len(found) != 1:
        raise LookupError(f"{heading!r} is {'no longer' if not found else 'more than once'} in the backlog")
    start = found[0]
    end = item_end(bare, outside, start)
    lines[start:end] = change(lines[start:end])
    p.backlog.write_text("".join(lines))


def without(block: list[str], drop) -> list[str]:
    mask = outside_fences([l.rstrip("\n") for l in block])
    return [l for l, o in zip(block, mask) if not (o and drop(l))]


def release(block: list[str]) -> list[str]:
    return without(block, lambda l: (m := STATUS_RE.match(l)) and m["agent"] == AGENT)


def with_bullets(*texts: str):
    def change(block):
        block = release(block)
        at = 1
        while at < len(block) and not block[at].strip():
            at += 1
        if at == len(block) and len(block) == 1:
            block, at = block + ["\n"], 2
        return block[:at] + [one_line(t) + "\n" for t in texts] + block[at:]
    return change


def claim(block: list[str]) -> list[str]:
    mask = outside_fences([l.rstrip("\n") for l in block])
    if any(o and STATUS_RE.match(l) for l, o in zip(block, mask)):
        raise LookupError("another session claimed it meanwhile")
    return with_bullets(f"- Status: In progress ({AGENT}, {today()})")(block)


def unblock(p: Paths) -> None:
    """Removes each `Needs secret` bullet whose secret the owner has since added to .env."""
    for it in parse_items(p):
        ready = [n for n in it["needs"] if secret_set(p.root, n)]
        if ready:
            rewrite_item(p, it["heading"],
                         lambda b: without(b, lambda l: (m := NEEDS_RE.match(l)) and m["name"] in ready))
            log(f"unblocked {it['title']}: {', '.join(ready)} now set")


def archive(p: Paths, entry: str) -> None:
    lines = p.archive.read_text().splitlines(keepends=True) if p.archive.exists() else ["# Archive\n"]
    at = next((i for i, l in enumerate(lines) if l.strip() == "## Done"), None)
    if at is None:
        lines += ["\n", "## Done\n"]
        at = len(lines) - 1
    lines[at + 1:at + 1] = ["\n", entry.rstrip("\n") + "\n"]
    p.archive.write_text("".join(lines))


def log_decisions(p: Paths, decisions: list, source: str) -> None:
    rows = [f"- {today()} - {one_line(d).rstrip('.')} - agent, {source}\n" for d in decisions if one_line(d)]
    if rows:
        text = p.decisions.read_text() if p.decisions.exists() else "# Decisions\n\n"
        p.decisions.write_text(text.rstrip("\n") + "\n" + "".join(rows))


def note_secrets(p: Paths, names: list[str], why: str) -> None:
    """Adds each missing name to .env.example, so the owner sees what goes in .env."""
    example = p.root / ".env.example"
    text = example.read_text() if example.exists() else ""
    known = {l.partition("=")[0].strip().removeprefix("export ").strip() for l in text.splitlines()}
    new = [n for n in names if n not in known]
    if new:
        example.write_text(text.rstrip("\n") + f"\n\n# {one_line(why)[:200]}\n" + "".join(f"{n}=\n" for n in new))


# ---------------------------------------------------------------- state

def load_state(p: Paths) -> dict:
    """The driver's state; a missing file is empty, an unreadable one is an error, never overwritten."""
    try:
        return json.loads(p.state.read_text())
    except FileNotFoundError:
        return {}


def save_state(p: Paths, **changes) -> None:
    state = load_state(p)
    state.update(changes)
    tmp = p.state.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, default=str))
    tmp.replace(p.state)


def plan_key(p: Paths) -> str:
    """Changes when the owner or a job changes what the planner would see."""
    parts = [(p.root / f).read_bytes() if (p.root / f).exists() else b"" for f in ("GOAL.md", "docs/BACKLOG.md")]
    parts.append(" ".join(sorted(k for k, v in read_env(p.root).items() if v)).encode())
    return hashlib.sha1(b"\0".join(parts)).hexdigest()


# ---------------------------------------------------------------- running an agent

def agent_env(root: Path, job_id: str) -> dict:
    """The agent's environment: ours plus .env, without the phone topic, and unable to push."""
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    env.update(read_env(root))
    for k in [k for k in env if k.startswith("NTFY_")]:
        del env[k]
    env["CLAUDE_CONFIG_DIR"] = str(root / ".claude-account")  # the harness's own login, never ~/.claude
    env.update({"GIT_SSH_COMMAND": "/usr/bin/false", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": "", "HARNESS_JOB": job_id})
    return env


def agent_cmd(args, conf: dict, role: str, session: str, resume: bool) -> list[str]:
    """The one place that knows the agent CLI: another CLI would be an adapter here."""
    settings = HARNESS / ("evaluator-settings.json" if role == "evaluate" else "worker-settings.json")
    return [args.claude, "-p", "--model", conf["model"], "--effort", conf["effort"],
            "--permission-mode", conf["permission_mode"], "--permission-prompts", "none",
            "--settings", str(settings), "--output-format", "json",
            "--json-schema", (HARNESS / f"{role}.schema.json").read_text(),
            "--resume" if resume else "--session-id", session]


def preflight(p: Paths, args) -> str:
    """Why the agent CLI cannot run jobs here, or empty."""
    try:
        r = subprocess.run([args.claude, "auth", "status"], capture_output=True, text=True, timeout=60,
                           env=agent_env(p.root, "preflight"), cwd=p.root)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"cannot run `{args.claude}` ({e})"
    if '"loggedIn": true' not in r.stdout:
        return "the agent is not logged in: run ./agent once and log in"
    if not goals(p.root):
        return "GOAL.md has no goal yet: run ./agent init"
    return ""


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def end_group(pgid: int, alive) -> None:
    """Ends a process group's leader (`alive` says whether it still runs) and everything it started."""
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            return
        for _ in range(20):
            if not alive():
                break
            time.sleep(0.5)
    try:
        os.killpg(pgid, signal.SIGKILL)  # what it left running in the background
    except (ProcessLookupError, PermissionError):
        pass


def usage_wait(message: str) -> float:
    m = RESET_RE.search(message)
    if not m:
        return 1800
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(m["tz"]) if m["tz"] else None
    except Exception:
        tz = None
    now = dt.datetime.now(tz) if tz else dt.datetime.now().astimezone()
    hour = int(m["h"]) % 12 + (12 if m["ampm"].lower() == "pm" else 0)
    reset = now.replace(hour=hour, minute=int(m["m"] or 0), second=0, microsecond=0)
    if reset <= now:
        if now - reset < dt.timedelta(hours=1):
            return 300
        reset += dt.timedelta(days=1)
    return (reset - now).total_seconds() + 60


def sleep_unless_stopped(p: Paths, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if p.stop.exists():
            return False
        time.sleep(min(2.0, max(0.0, end - time.time())))
    return not p.stop.exists()


def run_agent(p: Paths, args, conf: dict, job: dict, role: str, prompt: str, session: str, resume: bool = False):
    """The agent's structured result, {"error": ...} when it failed, or None when the owner stopped it."""
    job_dir = p.jobs / job["id"]
    job_dir.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + float(conf["job_timeout_minutes"] or 180) * 60
    text, drops = prompt, 0
    for n in range(MAX_RESUMES + 1):
        if p.stop_now.exists():
            return None
        stem = job_dir / f"{role}-{len(list(job_dir.glob(f'{role}-*.prompt.txt')))}"
        Path(f"{stem}.prompt.txt").write_text(text)
        timed_out = False
        with open(f"{stem}.prompt.txt") as stdin, open(f"{stem}.json", "w") as out, open(f"{stem}.stderr", "w") as err:
            proc = subprocess.Popen(agent_cmd(args, conf, role, session, resume or n > 0), cwd=p.root, stdin=stdin,
                                    stdout=out, stderr=err, env=agent_env(p.root, job["id"]), start_new_session=True)
            # Keeps the Mac awake while an agent works, and only then.
            awake = (subprocess.Popen(["caffeinate", "-i", "-w", str(proc.pid)])
                     if platform.system() == "Darwin" and shutil.which("caffeinate") else None)
            save_state(p, agent={"pid": proc.pid, "role": role, "session": session})
            while proc.poll() is None:
                time.sleep(2)
                if p.stop_now.exists() or time.time() > deadline:
                    timed_out = not p.stop_now.exists()
                    break
            end_group(proc.pid, lambda: proc.poll() is None)
            if awake:
                awake.wait()
        if p.stop_now.exists():
            return None
        if timed_out:
            return {"error": f"timed out after {conf['job_timeout_minutes']} minutes"}
        try:
            envelope = json.loads(Path(f"{stem}.json").read_text())
        except ValueError:
            envelope = {}
        if envelope and not envelope.get("is_error") and envelope.get("subtype") == "success":
            result = envelope.get("structured_output")
            return result if isinstance(result, dict) else {"error": "the result did not match the schema"}
        message = str(envelope.get("result", ""))[:400]
        tail = Path(f"{stem}.stderr").read_text(errors="ignore")[-2000:]
        if LIMIT_RE.search(message) or LIMIT_RE.search(tail):
            wait, why, drops = usage_wait(message + " " + tail), "a usage limit", 0
        elif DROPPED_RE.search(message + " " + tail) and drops < MAX_DROPS:
            wait, why, drops = 120.0, "a dropped API connection", drops + 1
        else:
            return {"error": f"the agent stopped with an error: {one_line(message or tail[-300:]) or 'no output'}"}
        wait = min(wait, MAX_WAIT)
        log(f"{job['id']} {role}: {why}, resuming in {wait / 60:.0f} min")
        if wait > 3600:
            push(f"{why} pauses the loop until about {dt.datetime.now() + dt.timedelta(seconds=wait):%H:%M}")
        if not sleep_unless_stopped(p, wait):
            return None
        deadline += wait
        text = RESUME_PROMPT.format(why=why)
    return {"error": f"still interrupted after {MAX_RESUMES} resumes"}


def worker_ok(result: dict) -> bool:
    return (result.get("status") in ("done", "waiting", "failed")
            and all(isinstance(result.get(k), str) for k in ("summary", "verification", "question", "reason"))
            and all(isinstance(result.get(k), list) for k in ("decisions", "secrets", "files", "commits")))


def run_check(p: Paths, job_id: str) -> tuple[bool, str]:
    """Runs check.sh, the project's health gate: (passed, the tail of its output). The stub never passes."""
    script = p.root / "check.sh"
    if not script.is_file():
        return False, "there is no check.sh"
    (p.jobs / job_id).mkdir(parents=True, exist_ok=True)
    out_path, deadline = p.jobs / job_id / "check.log", time.time() + 1800
    with open(out_path, "w") as out:
        proc = subprocess.Popen(["bash", str(script)], cwd=p.root, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, env=agent_env(p.root, job_id), start_new_session=True)
        save_state(p, agent={"pid": proc.pid, "role": "check", "session": str(script)})
        while proc.poll() is None and time.time() < deadline and not p.stop_now.exists():
            time.sleep(1)
        cut = proc.poll() is None
        end_group(proc.pid, lambda: proc.poll() is None)
    text = out_path.read_text(errors="ignore")
    if cut:
        return False, "check.sh was stopped" if p.stop_now.exists() else "check.sh ran past 30 minutes"
    return proc.returncode == 0 and STUB_MARK not in text, text[-1500:]


# ---------------------------------------------------------------- one job

def job_prompt(name: str, p: Paths, job: dict, extra: str) -> str:
    return (HARNESS / name).read_text() + (f"\n## This job\n\n- Job id: {job['id']}\n- Today: {today()}\n"
                                           f"- Repos: {', '.join(repos(p.root))}\n{extra}")


def by_repo(root: Path, files: list) -> dict[str, list[str]]:
    """The worker's reported files, grouped by the repo that holds each one."""
    bases = sorted(((n, os.path.abspath(root / n)) for n in repos(root)), key=lambda nb: -len(nb[1]))
    grouped: dict[str, list[str]] = {}
    for f in files:
        if not isinstance(f, dict):
            continue
        path = str(f.get("path", "")).strip()
        repo = str(f.get("repo") or ".").strip() or "."
        full = os.path.abspath(path if os.path.isabs(path) else root / repo / path)
        for name, base in bases:
            if full == base or full.startswith(base + os.sep):
                rel = os.path.relpath(full, base)
                if rel != "." and rel not in grouped.setdefault(name, []):
                    grouped[name].append(rel)
                break
    return grouped


def owned(changed: dict, reported: dict) -> tuple[dict, list[str]]:
    """(the changed paths the worker reported, by repo; the changed paths it did not report)."""
    mine, others = {}, []
    for n, fs in changed.items():
        for d in fs:
            if d in reported.get(n, []):
                mine.setdefault(n, []).append(d)
            elif not (n == "." and tracker(d)):
                others.append(f"{n}/{d}")
    return mine, others


def stash_job(p: Paths, conf: dict, before: dict, label: str) -> str:
    """Stashes what changed since the job began, except the trackers and the files that were dirty before it (the
    owner's, left in place); returns "; its changes are in stash ..." or empty."""
    found = []
    for n, fs in changes(before, snapshot(p.root)).items():
        fs = [f for f in fs if f not in before.get(n, {}).get("dirty", {}) and not (n == "." and tracker(f))]
        if fs and not unsound(p.root / n):
            ensure_head(p.root / n, conf)
            if sha := stash(p.root / n, fs, label):
                found.append(f"{n} {sha}")
    return f"; its changes are in stash {', '.join(found)}" if found else ""


def guard(p: Paths, before: dict, it: dict | None = None) -> None:
    """Halts, before anything acts on an agent's output, when it moved a branch, made a commit, left a repo
    mid-operation, changed GOAL.md or harness/, or rewrote the loop's bullets on its own item."""
    after = snapshot(p.root)
    moved = [n for n in before if n not in after or
             (before[n]["head"], before[n]["branch"]) != (after[n]["head"], after[n]["branch"])]
    moved += [n for n in after if n not in before and after[n]["head"]]
    busy = [f"{n} ({unsound(p.root / n)})" for n in after if unsound(p.root / n)]
    protected = [f for f in changes(before, after).get(".", []) if f == PROTECTED[0] or f.startswith(PROTECTED[1])]
    now = next((x for x in parse_items(p) if it and x["heading"] == it["heading"]), None)
    edited = ["its own backlog item"] if it and (not now or not now["claim"] or len(now["attempts"]) < len(
        it["attempts"]) or set(now["needs"]) != set(it["needs"])) else []
    for found, what in ((moved, "HEAD or the branch moved, or a repo appeared or vanished:"),
                        (busy, "a repo is mid-operation:"), (protected, "GOAL.md or harness/ changed during the job:"),
                        (edited, "the agent rewrote the loop's bullets on")):
        if found:
            raise Halt(f"{what} {', '.join(found)}")


def check_job(p: Paths, before: dict, mine: dict, texts: list[str], it: dict | None = None) -> None:
    """A Halt naming what is wrong with what is about to be committed, if anything."""
    root = p.root
    guard(p, before, it)
    reused = [f"{n}/{f}" for n, fs in mine.items() for f in fs
              if f in before.get(n, {}).get("dirty", {}) and not (n == "." and tracker(f))]
    scan = {n: list(fs) for n, fs in mine.items()}
    dirty = dirty_paths(root)
    scan["."] = scan.get(".", []) + sorted(f for f in dirty if tracker(f) and f not in scan.get(".", []))
    values = secret_values(root)
    leaks = [n for n, fs in scan.items()
             if fs and (SECRET_RE.search(added := added_text(root / n, fs)) or any(v in added for v in values))]
    text = "\n".join(texts)
    leaks += ["the agent's result"] if SECRET_RE.search(text) or any(v in text for v in values) else []
    for found, what in ((reused, "it changed files that had uncommitted changes before the job:"),
                        (leaks, "a secret value or credential-shaped string in")):
        if found:
            raise Halt(f"{what} {', '.join(found)}")


def evaluate(p: Paths, args, conf: dict, job: dict, it: dict, result: dict, before: dict) -> str:
    """Empty when the work passes check.sh and the evaluator; otherwise what failed, for the worker to fix."""
    passed, out = run_check(p, job["id"])
    if not passed:
        return f"./check.sh did not pass (a stub never passes: make it run the real checks):\n{out}"
    if conf["evaluator"] != "on":
        return ""
    mine, others = owned(changes(before, snapshot(p.root)), by_repo(p.root, result["files"]))
    prompt = job_prompt("EVALUATE.md", p, job, (
        f"- Files that will be committed: {json.dumps(mine)}\n"
        f"- Changed files that will NOT be committed: {json.dumps(others)}\n- ./check.sh: passed\n"
        f"- The worker's summary: {one_line(result['summary'])}\n"
        f"- The worker's verification: {one_line(result['verification'])}\n- The item:\n\n{it['text']}\n"))
    seen = snapshot(p.root)
    verdict = run_agent(p, args, conf, job, "evaluate", prompt, str(uuid.uuid4()))
    if verdict is None:
        return ""
    touched = [f"{n}/{f}" for n, fs in changes(seen, snapshot(p.root)).items() for f in fs if f in mine.get(n, [])
               or (n == "." and (tracker(f) or f == PROTECTED[0] or f.startswith(PROTECTED[1])))]
    if touched:
        raise Halt(f"the evaluator changed files it must only read: {', '.join(touched)}")
    if "error" in verdict or verdict.get("verdict") not in ("pass", "fail"):
        return f"- the evaluator could not judge it ({verdict.get('error', 'no verdict')}); make the result checkable"
    log(f"{job['id']} evaluator: {verdict['verdict']}")
    findings = "\n".join(f"- {one_line(f)}" for f in verdict.get("findings", []))
    return "" if verdict["verdict"] == "pass" else (findings or "- it does not meet the item's Done when")


def do_job(p: Paths, args, conf: dict, it: dict) -> tuple[str, str]:
    """Runs one item; returns (outcome, note): done, waiting, failed, skipped, stopped or halted."""
    title = it["title"]
    job = {"id": f"job-{dt.datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}", "title": title,
           "heading": it["heading"], "started": dt.datetime.now().isoformat(timespec="seconds")}
    busy = [f"{n} ({unsound(p.root / n)})" for n in repos(p.root) if unsound(p.root / n)]
    if busy:
        return "halted", f"a repo is not in a state to commit to: {', '.join(busy)}"
    for n in repos(p.root):
        ensure_head(p.root / n, conf)
    before = snapshot(p.root)
    save_state(p, job={**job, "heads": {n: s["head"] for n, s in before.items()}, "before": before, "commits": []})
    try:
        rewrite_item(p, it["heading"], claim)
    except LookupError as e:
        return "skipped", f"{title}: {e}"
    log(f"{job['id']}: start {it['level']} {title}")
    session = str(uuid.uuid4())
    result = run_agent(p, args, conf, job, "worker", job_prompt("JOB.md", p, job, f"- The item:\n\n{it['text']}\n"),
                       session)
    try:
        rounds = 0
        while result and "error" not in result:
            guard(p, before, it)
            if not worker_ok(result) or result["status"] != "done":
                break
            problems = evaluate(p, args, conf, job, it, result, before)
            if not problems or p.stop_now.exists():
                break
            if rounds == FIX_ROUNDS:
                reason = f"did not pass its checks: {one_line(problems)[:300]}"
                result = {**result, "status": "failed", "reason": reason}
                break
            rounds += 1
            log(f"{job['id']}: fix round {rounds}")
            result = run_agent(p, args, conf, job, "worker", FIX_PROMPT.format(findings=problems), session, resume=True)
        if result is None or p.stop_now.exists():
            kept = stash_job(p, conf, before, f"work: {job['id']} {title} (stopped)")
            rewrite_item(p, it["heading"], with_bullets(f"{STOPPED} ({today()}): stopped mid-job ({job['id']}){kept}"))
            return "stopped", f"stopped during {title}{kept}"
        if "error" in result or not worker_ok(result):
            result = {"status": "failed", "summary": "", "verification": "", "decisions": [], "question": "",
                      "secrets": [], "files": [], "commits": [],
                      "reason": result.get("error", "the result did not match the schema")}
        (p.jobs / job["id"] / "result.json").write_text(json.dumps(result, indent=2))
        mine, others = owned(changes(before, snapshot(p.root)), by_repo(p.root, result["files"]))
        texts = [result[k] for k in ("summary", "verification", "question", "reason")] + result["decisions"] + [
            str(c.get("message", "")) for c in result["commits"] if isinstance(c, dict)] + [
            str(x) for x in result.get("lessons", [])]
        check_job(p, before, mine, texts, it)
        if others and result["status"] == "done":
            log(f"{job['id']}: changed but not reported, left uncommitted: {', '.join(others)}")
        return finish(p, conf, it, job, result, mine, before)
    except (Halt, RuntimeError, LookupError, OSError, ValueError) as e:
        landed = (load_state(p).get("job") or {}).get("commits", [])
        trail = f"; committed {', '.join(landed)}" if landed else "; nothing was committed or stashed"
        try:
            rewrite_item(p, it["heading"], with_bullets(f"{ATTEMPT} ({today()}, halted): {e}{trail} ({job['id']})"))
        except (LookupError, OSError):
            pass
        return "halted", f"{title}: {e}{trail}"


def commit_all(p: Paths, conf: dict, mine: dict, messages: dict, fallback: str, trackers: bool = True) -> list[str]:
    """Commits each repo's paths (plus the trackers and lessons, unless told not to), project repos first, the
    harness last."""
    mine = {n: list(fs) for n, fs in mine.items()}
    if trackers:
        dirty = dirty_paths(p.root)
        mine.setdefault(".", [])
        mine["."] += sorted(f for f in dirty if tracker(f) and f not in mine["."])
    landed = []
    for n in sorted(mine, key=lambda r: r == "."):
        if mine[n]:
            sha = commit(p.root / n, mine[n], messages.get(n) or fallback, conf)
            landed.append(f"{n} {sha}")
            job = load_state(p).get("job") or {}
            save_state(p, job={**job, "commits": job.get("commits", []) + [f"{n} {sha}"]})
    return landed


def finish(p: Paths, conf: dict, it: dict, job: dict, result: dict, mine: dict, before: dict) -> tuple[str, str]:
    title, status = it["title"], result["status"]
    messages = {str(c.get("repo") or ".").strip().strip("/") or ".": AI_TRAILER_RE.sub("", str(c["message"])).strip()
                for c in result["commits"] if isinstance(c, dict) and str(c.get("message", "")).strip()}
    log_decisions(p, result["decisions"], title)
    if status in ("waiting", "failed"):
        kept = stash_job(p, conf, before, f"work: {job['id']} {title}")
        names = [n for n in result["secrets"] if NAME_RE.match(str(n)) and not secret_set(p.root, n)]
        question = one_line(result["question"])
        if status == "waiting" and names:
            why = question or "needed to finish this item"
            bullets = [f"- Needs secret: {n} ({today()}): {why}{kept}" for n in names]
            note_secrets(p, names, f"Needed by: {title}")
            ask, level = f"needs {', '.join(names)}: {'; '.join(f'./agent secret {n}' for n in names)}", "high"
        elif status == "waiting":
            bullets = [f"{WAITING} ({today()}): {question or 'no question given'}{kept}"]
            ask, level = f"needs your answer: {question}", "default"
        else:
            reason = one_line(result["reason"]).rstrip(".") or "no reason given"
            bullets = [f"{ATTEMPT} ({today()}): {reason}{kept} ({job['id']})"]
            ask, level = f"failed: {reason}", "default"
        rewrite_item(p, it["heading"], with_bullets(*bullets))
        outcome = "waits on the owner" if status == "waiting" else "attempt failed"
        commit_all(p, conf, {}, {}, f"backlog: {title}: {outcome}")
        push(f"{title} {ask}"[:900], level)
        return status, f"{title}: {ask}"
    # The project repos first: if one cannot commit, the item is still in the backlog to say so.
    landed = commit_all(p, conf, {n: fs for n, fs in mine.items() if n != "."}, messages, f"work: {title}", False)
    saved = {f: f.read_text() if f.exists() else None for f in (p.backlog, p.archive)}
    rewrite_item(p, it["heading"], lambda block: [])
    lessons = "; ".join(one_line(str(x)) for x in result.get("lessons", []) if str(x).strip())
    archive(p, f"### {today()} - {title}\n\n- Summary: {one_line(result['summary'])}\n"
               f"- Verification: {one_line(result['verification'])}\n"
               + (f"- Lessons: {lessons}\n" if lessons else ""))
    try:
        landed += commit_all(p, conf, {".": mine.get(".", [])}, messages, f"work: {title}")
    except (Halt, RuntimeError):
        for f, text in saved.items():  # the item stays, to carry the halt
            f.write_text(text) if text is not None else f.unlink(missing_ok=True)
        raise
    if conf["autonomy"] == "push":
        publish(p, [line.split()[0] for line in landed])
    return "done", title


# ---------------------------------------------------------------- planning

def plan(p: Paths, args, conf: dict) -> tuple[str, str]:
    """Runs the planner; returns (status, note): planned, goal_met, blocked, stopped or halted."""
    job = {"id": f"plan-{dt.datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}", "title": "planning",
           "started": dt.datetime.now().isoformat(timespec="seconds")}
    before = snapshot(p.root)
    save_state(p, job={**job, "heads": {n: s["head"] for n, s in before.items()}, "before": before, "commits": []})
    log(f"{job['id']}: planning")
    result = run_agent(p, args, conf, job, "plan", job_prompt("PLAN.md", p, job, ""), str(uuid.uuid4()))
    if result is None or "error" in result or result.get("status") not in ("planned", "goal_met", "blocked"):
        try:
            guard(p, before)
            kept = stash_job(p, conf, before, f"work: {job['id']} planning")
        except (Halt, RuntimeError) as e:
            kept = f"; {e}"
        if result is None:
            return "stopped", f"stopped while planning{kept}"
        return "halted", f"the planner failed: {result.get('error', 'no valid result')}{kept}"
    summary = one_line(result.get("summary", "")) + (
        f" Question: {one_line(result['question'])}" if one_line(result.get("question", "")) else "")
    try:
        changed = changes(before, snapshot(p.root))
        outside = [f"{n}/{f}" for n, fs in changed.items() for f in fs
                   if n != "." or not (f.startswith(("docs/", MEMORY)) or f in ("AGENTS.md", ".env.example"))]
        if outside:
            raise Halt(f"the planner changed files outside docs/, AGENTS.md and {MEMORY}: {', '.join(outside)}")
        check_job(p, before, changed, [summary] + list(result.get("decisions", [])))
        log_decisions(p, result.get("decisions", []), "planning")
        subject = {"planned": "Plan the next steps", "goal_met": "Record that every goal is met",
                   "blocked": "Record what blocks the work"}[result["status"]]
        landed = commit_all(p, conf, changed, {}, f"{subject}\n\n{one_line(result.get('summary', ''))}".strip())
        if landed and conf["autonomy"] == "push":
            publish(p, [line.split()[0] for line in landed])
    except (Halt, RuntimeError, OSError) as e:
        return "halted", f"planning: {e}"
    return result["status"], summary


# ---------------------------------------------------------------- the loop

def recover(p: Paths) -> str:
    """Tidies up after a driver that died mid-job; returns why the loop must not go on, or empty."""
    state = load_state(p)
    job, agent = state.get("job"), state.get("agent") or {}
    pid = agent.get("pid")
    command = subprocess.run(["ps", "-o", "command=", "-p", str(pid or 0)], capture_output=True, text=True).stdout
    if pid and agent.get("session") and agent["session"] in command:  # still that agent or check, not a reused pid
        end_group(pid, lambda: group_alive(pid))
    if not job:
        save_state(p, agent=None)
        return ""
    landed = job.get("commits", [])
    last = {c.split()[0]: c.split()[1] for c in landed}
    before = job.get("before") or {}
    moved = [n for n, h in job.get("heads", {}).items() if not (p.root / n).exists() or (
        head(p.root / n) != h and not (n in last and head(p.root / n).startswith(last[n])))]
    moved += [n for n in repos(p.root) if before and n not in before and head(p.root / n)]
    moved += [n for n, b in before.items() if n not in moved and (p.root / n).exists()
              and git(p.root / n, "symbolic-ref", "-q", "HEAD", check=False).strip() != b["branch"]]
    facts = [f"committed {', '.join(landed)}"] if landed else []
    facts += ["HEAD moved in " + ", ".join(moved)] if moved else []
    try:
        kept = stash_job(p, config(p.root), before, f"work: {job['id']} {job['title']} (recovered)") \
            if before and not moved else ""
        facts += [kept.lstrip("; ")] if kept else []
        if job.get("heading"):
            rewrite_item(p, job["heading"], with_bullets(
                f"{STOPPED} ({today()}): the loop died mid-job ({job['id']})" + "".join(f"; {f}" for f in facts)
                + ("" if kept else "; its changes, if any, are uncommitted")))
    except (Halt, RuntimeError, LookupError, OSError) as e:
        facts.append(f"could not tidy up after it ({e})")
    save_state(p, job=None, agent=None)
    summary = "; ".join(facts) or "nothing had landed"
    if moved:
        return f"recovering {job['title']}: a branch moved or a repo appeared or vanished in {', '.join(moved)}, " \
               f"which no job explains; look, then start the loop again ({summary})"
    push(f"recovered an interrupted job, {job['title']}: {summary}", "high")
    return ""


def run_loop(p: Paths, args, once: bool = False) -> int:
    started = time.time()
    lock = open(p.lock, "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("the loop is already running")
        return 1
    for flag in (p.stop, p.stop_now):
        if flag.exists() and flag.stat().st_mtime < started:
            flag.unlink()
    try:
        load_state(p)
    except ValueError:
        print(f"{p.state} is unreadable; fix or move it first")
        return 1
    problem = preflight(p, args)
    if problem:
        push(f"the loop cannot start: {problem}", "high")
        print(f"the loop cannot start: {problem}")
        return 1
    save_state(p, pid=os.getpid(), started=dt.datetime.now().isoformat(timespec="seconds"), stopped_because="",
               planned_key=None)
    counts = {"done": 0, "waiting": 0, "failed": 0}
    failures, told, why = 0, "", "nothing left to do"
    halted = recover(p)
    if halted:
        why = f"halted: {halted}"
    while not halted:
        if p.stop.exists():
            why = "stopped by the owner"
            break
        if args.max_jobs and sum(counts.values()) >= args.max_jobs:
            why = f"ran {args.max_jobs} jobs"
            break
        conf = config(p.root)
        unblock(p)
        it = pick(p)
        if it is None:
            if plan_key(p) != load_state(p).get("planned_key"):
                status_, note = plan(p, args, conf)
                save_state(p, job=None, agent=None)
                if status_ in ("halted", "stopped"):
                    why = note
                    break
                if status_ == "goal_met":
                    passed, _ = run_check(p, "goal-check")
                    behind = unpushed(p.root) if conf["autonomy"] == "push" else []
                    if behind:
                        publish(p, behind)
                        behind = unpushed(p.root)
                    if passed and has_done_when(p.root) and not behind:
                        why = f"every goal is met: {note}"
                    elif not passed:
                        why = f"the planner says every goal is met, but check.sh does not pass. Planner: {note}"
                    elif behind:
                        why = f"every goal is met, but {', '.join(behind)} could not be pushed. Planner: {note}"
                    else:
                        why = ("the planner says every goal is met, partly by its own criteria (docs/DECISIONS.md): "
                               "add the ones you accept under each goal's Done when in GOAL.md, then ./agent work to "
                               f"confirm. Planner: {note}")
                    break
                save_state(p, planned_key=plan_key(p))  # replan only when the goal, backlog or secrets change
                if status_ == "blocked" and note != told:
                    push(f"blocked: {note}"[:900], "high")
                    told = note
                continue
            asks = owed(p)
            if not asks or once:
                why = "nothing left to do" if not asks else "only items waiting on you are left"
                break
            if "; ".join(asks) != told:
                told = "; ".join(asks)
                push(f"{len(asks)} item(s) wait on you: " + " | ".join(asks)[:900], "high")
            if not sleep_unless_stopped(p, POLL):
                why = "stopped by the owner"
                break
            continue
        outcome, note = do_job(p, args, conf, it)
        try:
            save_state(p, job=None, agent=None)
        except (OSError, ValueError) as e:
            push(f"stopped: cannot write {p.state} ({e})", "high")
            return 1
        if outcome == "skipped":
            log(f"skipped {note}")
            continue
        if outcome in ("stopped", "halted"):
            why = f"{'halted' if outcome == 'halted' else 'stopped'}: {note}"
            break
        counts[outcome] += 1
        save_state(p, counts=counts)
        log(f"{outcome}: {note}")
        failures = failures + 1 if outcome == "failed" else 0
        if failures >= 3:
            why = "three jobs in a row failed"
            break
        if once:
            why = "ran one job"
            break
    save_state(p, counts=counts, stopped_because=why, pid=None)
    urgent = why.startswith(("halted", "three", "the planner says")) or "goal is met" in why
    push(f"loop finished, {why} ({counts['done']} done, {counts['waiting']} waiting on you, "
         f"{counts['failed']} failed)"[:900], "high" if urgent else "default")
    p.stop.unlink(missing_ok=True)
    p.stop_now.unlink(missing_ok=True)
    return 0


def running(p: Paths) -> bool:
    if not p.lock.exists():
        return False
    with open(p.lock, "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


def status(p: Paths) -> int:
    try:
        state = load_state(p)
    except ValueError:
        print(f"{p.state} is unreadable")
        return 1
    job = state.get("job") or {}
    print(("running" if running(p) else "not running")
          + (f"; job since {job['started']}: {job['title']}" if job else "")
          + (f"; last stop: {state['stopped_because']}" if state.get("stopped_because") else ""))
    items = parse_items(p)
    nxt = pick(p)
    print("backlog: " + ", ".join(f"{sum(it['level'] == lv for it in items)} {lv}" for lv in LEVELS)
          + (f"; next: {nxt['level']} {nxt['title']}" if nxt else "; next: a planning pass"))
    for ask in owed(p):
        print(f"waiting on you: {ask}")
    for repo, error in (state.get("push_failures") or {}).items():
        print(f"not pushed: {repo}: {error}")
    print(f"log: {p.log}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    for flag in ("--start", "--run", "--once", "--dry-run", "--stop", "--status"):
        mode.add_argument(flag, action="store_true")
    ap.add_argument("--now", action="store_true", help="with --stop: end the current job at once")
    ap.add_argument("--max-jobs", type=int, default=0, help="stop after this many jobs (0: no limit)")
    ap.add_argument("--root", type=Path, default=HARNESS.parent)
    ap.add_argument("--claude", default=shutil.which("claude") or "claude")
    args = ap.parse_args()
    p = Paths(args.root.resolve())

    if args.status:
        return status(p)
    if args.dry_run:
        it = pick(p)
        print(f"next: {it['level']} {it['title']}" if it else "next: a planning pass (nothing pickable)")
        return 0
    p.work.mkdir(exist_ok=True)
    if args.stop:
        if not running(p):
            print("the loop is not running")
            return 0
        p.stop.touch()
        if args.now:
            p.stop_now.touch()
        print("stopping " + ("now" if args.now else "after the current job"))
        return 0
    if args.start:
        if running(p):
            print(f"the loop is already running; log {p.log}")
            return 0
        with open(p.log, "a") as out:
            proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--run", "--root", str(p.root),
                                     "--claude", args.claude, "--max-jobs", str(args.max_jobs)],
                                    stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                    start_new_session=True, cwd=p.root)
        print(f"the loop started (pid {proc.pid}); log {p.log}")
        return 0
    return run_loop(p, args, once=args.once)


if __name__ == "__main__":
    sys.exit(main())
