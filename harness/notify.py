#!/usr/bin/env python3
"""Push a message to the owner's phone through ntfy (https://ntfy.sh), else a desktop notification.

Usage: harness/notify.py [--priority low|default|high] "message"
       harness/notify.py --hook notify|question   (a Claude Code hook; the event JSON arrives on stdin)

The topic is NTFY_TOPIC, from the environment or the harness's gitignored .env: a bare topic name
(sent to ntfy.sh) or a full URL (a self-hosted server). NTFY_TOKEN, when set, is sent as a bearer
token. Anyone who knows the topic can read the messages, so a message never carries a secret.
Phone pings are optional: with no topic (the owner said no at ./agent init), a push is a desktop
notification on macOS, else a line on stderr.

A hook's push says which session needs the owner, as "<harness> · <session title>", and what for:
Claude's last words when it waits for input, the tool behind a permission prompt, the question asked
with AskUserQuestion. Tapping it opens the session on claude.ai when it has a Remote Control link.
Exits 0 even when the push fails: a hook must never break the session.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRIORITY = {"min": 1, "low": 2, "default": 3, "high": 4, "urgent": 5}


def env_value(name: str) -> str:
    """A value from the root .env (the last KEY=VALUE line wins, even an empty one), else from the environment."""
    found, env = None, ROOT / ".env"
    if env.is_file():
        for line in env.read_text(errors="ignore").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip().removeprefix("export ").strip() == name:
                value = value.strip()
                found = value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"" else value
    return found if found is not None else os.environ.get(name, "").strip()


def push(message: str, priority: str = "default", title: str = "", click: str = "", tags: tuple = ()) -> bool:
    """Sends one notification; True when it reached ntfy or the desktop."""
    title = title or ROOT.name
    sink = os.environ.get("HARNESS_NOTIFY_FILE")  # tests read pushes from a file
    if sink:
        with open(sink, "a") as f:
            f.write(f"{priority}\t{message}\n")
        return True
    topic = env_value("NTFY_TOPIC")
    if topic:
        # Published as JSON, so a title or message in any language arrives intact (a header must be Latin-1).
        server, name = topic.rstrip("/").rsplit("/", 1) if "://" in topic else ("https://ntfy.sh", topic)
        body = {"topic": name, "title": title, "message": message, "priority": PRIORITY.get(priority, 3),
                **({"click": click} if click else {}), **({"tags": list(tags)} if tags else {})}
        headers = {"Content-Type": "application/json"}
        token = env_value("NTFY_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            urllib.request.urlopen(urllib.request.Request(server, data=json.dumps(body).encode(), headers=headers),
                                   timeout=10).close()
            return True
        except (OSError, ValueError) as e:
            print(f"notify: ntfy failed ({e}); falling back to the desktop", file=sys.stderr)
    if platform.system() == "Darwin":
        script = f"display notification {json.dumps(message)} with title {json.dumps(title)}"
        return subprocess.run(["osascript", "-e", script], capture_output=True).returncode == 0
    print(f"notify: {message}", file=sys.stderr)
    return False


def one_line(text: str, limit: int = 200) -> str:
    """Text for a push: markdown marks dropped, whitespace folded, at most `limit` characters."""
    return " ".join(re.sub(r"[*`#>]+", "", text).split())[:limit]


def session_info(session_id: str) -> tuple[str, str]:
    """The session's title and Remote Control id, from the registry Claude Code keeps in its config folder."""
    homes = [os.environ.get("CLAUDE_CONFIG_DIR", ""), str(ROOT / ".claude-account"), str(Path.home() / ".claude")]
    for home in dict.fromkeys(h for h in homes if h):
        for path in (Path(home) / "sessions").glob("*.json"):
            try:
                entry = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if session_id and entry.get("sessionId") == session_id:
                return str(entry.get("name") or ""), str(entry.get("bridgeSessionId") or "")
    return "", ""


def last_words(transcript: str) -> str:
    """The last text Claude wrote in the session, from the end of its transcript."""
    try:
        with open(transcript, "rb") as f:
            f.seek(max(0, f.seek(0, 2) - 2_000_000))
            lines = f.read().decode(errors="ignore").splitlines()
    except (OSError, TypeError):
        return ""
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        content = (entry.get("message") or {}).get("content") if entry.get("type") == "assistant" else None
        texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"] \
            if isinstance(content, list) else []
        if any(t.strip() for t in texts):
            return one_line(texts[-1])
    return ""


def hook(kind: str, event: dict) -> None:
    """A Claude Code hook's push: which session needs the owner, and for what."""
    name, bridge = session_info(str(event.get("session_id") or ""))
    title = f"{ROOT.name} · {name}" if name else ROOT.name
    click = f"https://claude.ai/code/{bridge}" if bridge else ""
    said = one_line(str(event.get("message") or ""))
    if kind == "question":
        questions = (event.get("tool_input") or {}).get("questions") or [{}]
        asked = one_line(str(questions[0].get("question") or "")) if isinstance(questions[0], dict) else ""
        push(asked or "Claude has a question for you", "high", title, click, ("question",))
    elif event.get("notification_type") == "idle_prompt":
        push(last_words(str(event.get("transcript_path") or "")) or said or "Waiting for you", "default", title,
             click, ("hourglass",))
    elif event.get("notification_type") == "permission_prompt":
        push(said or "Claude needs your permission", "high", title, click, ("lock",))
    else:
        push(said or "Claude needs you", "default", title, click, ("bell",))


def main() -> int:
    ap = argparse.ArgumentParser(description="Push a message to the owner's phone.")
    ap.add_argument("message", nargs="?", default="")
    ap.add_argument("--priority", default="default", choices=("min", "low", "default", "high", "urgent"))
    ap.add_argument("--hook", choices=("notify", "question"))
    args = ap.parse_args()
    if args.hook:
        try:
            event = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            event = {}
        try:
            hook(args.hook, event if isinstance(event, dict) else {})
        except Exception as e:  # a hook must never break the session
            print(f"notify: {e}", file=sys.stderr)
        return 0
    if not args.message:
        ap.error("give a message")
    return 0 if push(args.message, args.priority) else 1


if __name__ == "__main__":
    sys.exit(main())
