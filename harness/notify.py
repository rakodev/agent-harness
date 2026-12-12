#!/usr/bin/env python3
"""Push a message to the owner's phone through ntfy (https://ntfy.sh), else a desktop notification.

Usage: harness/notify.py [--priority low|default|high] "message"
       harness/notify.py --hook notify|question   (a Claude Code hook; the event JSON arrives on stdin)

The topic is NTFY_TOPIC, from the environment or the harness's gitignored .env: a bare topic name
(sent to ntfy.sh) or a full URL (a self-hosted server). NTFY_TOKEN, when set, is sent as a bearer
token. Anyone who knows the topic can read the messages, so a message never carries a secret.
Exits 0 even when the push fails: a hook must never break the session.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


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


def push(message: str, priority: str = "default") -> bool:
    """Sends one notification; True when it reached ntfy or the desktop."""
    title = ROOT.name
    sink = os.environ.get("HARNESS_NOTIFY_FILE")  # tests read pushes from a file
    if sink:
        with open(sink, "a") as f:
            f.write(f"{priority}\t{message}\n")
        return True
    topic = env_value("NTFY_TOPIC")
    if topic:
        url = topic if topic.startswith(("http://", "https://")) else f"https://ntfy.sh/{topic}"
        headers = {"Title": title, "Priority": priority}
        token = env_value("NTFY_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            urllib.request.urlopen(urllib.request.Request(url, data=message.encode(), headers=headers),
                                   timeout=10).close()
            return True
        except OSError as e:
            print(f"notify: ntfy failed ({e}); falling back to the desktop", file=sys.stderr)
    if platform.system() == "Darwin":
        script = f"display notification {json.dumps(message)} with title {json.dumps(title)}"
        return subprocess.run(["osascript", "-e", script], capture_output=True).returncode == 0
    print(f"notify: {message}", file=sys.stderr)
    return False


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
        if args.hook == "question":
            push("Claude has a question for you", "high")
        else:
            push(str(event.get("message") or "Claude needs you")[:200])
        return 0
    if not args.message:
        ap.error("give a message")
    return 0 if push(args.message, args.priority) else 1


if __name__ == "__main__":
    sys.exit(main())
