#!/usr/bin/env python3
"""Tests for harness/work.py and harness/init.py, against throwaway projects and a fake `claude`.

Run: python3 harness/test_work.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parent
WORK, INIT = HARNESS / "work.py", HARNESS / "init.py"
IDENT = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
TODAY = dt.date.today().isoformat()

FAKE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({"loggedIn": os.environ.get("FAKE_LOGGED_OUT") != "1"}, indent=2))
    sys.exit(0)
plan = json.loads(Path(os.environ["FAKE_PLAN"]).read_text())
calls = Path(os.environ["FAKE_CALLS"])
n = len(calls.read_text().splitlines()) if calls.exists() else 0
schema = sys.argv[sys.argv.index("--json-schema") + 1]
role = "evaluate" if "verdict" in schema else "plan" if "goal_met" in schema else "worker"
stdin = sys.stdin.read()
with calls.open("a") as f:
    f.write(json.dumps({"role": role, "argv": sys.argv[1:], "stdin": stdin[-400:],
                        "env": {k: os.environ.get(k) for k in ("GIT_SSH_COMMAND", "HARNESS_JOB", "NTFY_TOPIC",
                                                               "API_KEY", "CLAUDE_CONFIG_DIR")}}) + "\n")
step = plan[min(n, len(plan) - 1)]
for rel, content in step.get("edits", {}).items():
    p = Path(rel)
    if content is None:
        p.unlink()
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
for cmd in step.get("run", []):
    subprocess.run(cmd, shell=True, check=False)
print(json.dumps(step["envelope"]))
'''

GOAL = """---
autonomy: local
evaluator: on
commit_name: Test
commit_email: test@example.com
---

# Goals

## Goal: Make the app say hello

Repos: `app/`

Done when:

- app/hello.txt says hello.

# Always ask me first

- Spending money.
"""
BACKLOG = """# Backlog

```markdown
### P1 - <repo>: <title>
```

## Items

### P1 - app: say hello
- Why: the goal.
- Done when: app/hello.txt says hello.
- Verify: cat app/hello.txt
"""


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def init_repo(path: Path, files: dict, commit=True):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)
    if commit:
        git(path, "add", "-A")
        git(path, *IDENT, "commit", "-q", "-m", "init")


def ok(result):
    return {"type": "result", "subtype": "success", "is_error": False, "result": "ok", "structured_output": result}


def worker(status="done", files=(), commits=(), **extra):
    r = {"status": status, "summary": "Did it.", "verification": "cat app/hello.txt", "decisions": [], "question": "",
         "secrets": [], "reason": "", "files": [{"repo": a, "path": b} for a, b in files],
         "commits": [{"repo": a, "message": b} for a, b in commits]}
    r.update(extra)
    return {"envelope": ok(r)}


def verdict(v="pass", findings=()):
    return {"envelope": ok({"verdict": v, "findings": list(findings), "summary": "Checked."})}


def planner(status="planned", **extra):
    return {"envelope": ok({"status": status, "summary": extra.pop("summary", "Planned."), "question": "",
                            "decisions": [], **extra})}


HELLO = {"edits": {"app/hello.txt": "hello\n"}}
LIMIT = {"envelope": {"type": "result", "subtype": "success", "is_error": True, "structured_output": None,
                      "result": "You've hit your session limit · resets 7:50pm (Europe/Amsterdam)"}}


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="harness-test-"))
        self.root = self.tmp / "proj"
        init_repo(self.root, {
            ".gitignore": "/*\n!/.gitignore\n!/GOAL.md\n!/docs/\n!/check.sh\n!/.env.example\n!/harness/\n!/.claude/\n",
            "GOAL.md": GOAL, "docs/BACKLOG.md": BACKLOG, "docs/ARCHIVE.md": "# Archive\n\n## Done\n",
            "docs/DECISIONS.md": "# Decisions\n", "check.sh": "#!/bin/bash\necho checked\n",
            ".env.example": "NTFY_TOPIC=\n",
        })
        init_repo(self.root / "app", {"README.md": "app\n"})
        self.fake = self.tmp / "fake_claude.py"
        self.fake.write_text(FAKE)
        self.fake.chmod(0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_work(self, plan, *flags, **env):
        (self.tmp / "plan.json").write_text(json.dumps(plan))
        full = dict(os.environ, FAKE_PLAN=str(self.tmp / "plan.json"), FAKE_CALLS=str(self.tmp / "calls.jsonl"),
                    HARNESS_NOTIFY_FILE=str(self.tmp / "pushes.txt"), HARNESS_POLL="0.2", HARNESS_MAX_WAIT="0.3",
                    **env)
        return subprocess.run([sys.executable, str(WORK), *(flags or ("--run",)), "--root", str(self.root),
                               "--claude", str(self.fake)], capture_output=True, text=True, env=full, timeout=120)

    def calls(self):
        f = self.tmp / "calls.jsonl"
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []

    def pushes(self):
        f = self.tmp / "pushes.txt"
        return f.read_text() if f.exists() else ""

    def backlog(self):
        return (self.root / "docs" / "BACKLOG.md").read_text()

    def log(self, repo="."):
        return git(self.root / repo, "log", "--format=%s").splitlines()

    # ------------------------------------------------------------ jobs

    def test_done_is_evaluated_committed_and_archived(self):
        r = self.run_work([{**HELLO, **worker(files=[("app", "hello.txt")], commits=[("app", "Say hello")],
                                              decisions=["Plain text over JSON"], lessons=["Hello needs a newline"])},
                           verdict("pass"), planner("blocked", summary="Nothing more.")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.log("app")[0], "Say hello")
        self.assertFalse(git(self.root / "app", "status", "--porcelain"))
        self.assertNotIn("### P1 - app: say hello", self.backlog())
        self.assertIn(f"### {TODAY} - app: say hello", (self.root / "docs/ARCHIVE.md").read_text())
        self.assertIn("- Lessons: Hello needs a newline\n", (self.root / "docs/ARCHIVE.md").read_text())
        self.assertIn("Plain text over JSON - agent, app: say hello", (self.root / "docs/DECISIONS.md").read_text())
        self.assertFalse(git(self.root, "status", "--porcelain"))
        self.assertEqual(git(self.root / "app", "log", "-1", "--format=%ae").strip(), "test@example.com")
        roles = [c["role"] for c in self.calls()]
        self.assertEqual(roles, ["worker", "evaluate"])
        worker_call = self.calls()[0]
        self.assertEqual(worker_call["env"]["GIT_SSH_COMMAND"], "/usr/bin/false")
        self.assertEqual(worker_call["env"]["CLAUDE_CONFIG_DIR"], str(self.root.resolve() / ".claude-account"))
        self.assertIn("--permission-prompts", worker_call["argv"])

    def test_evaluator_findings_go_back_to_the_same_session(self):
        r = self.run_work([{**worker(files=[("app", "hello.txt")]), "edits": {"app/hello.txt": "helo\n"}},
                           verdict("fail", ["app/hello.txt says helo"]),
                           {**HELLO, **worker(files=[("app", "hello.txt")])}, verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.calls()
        self.assertEqual([c["role"] for c in calls], ["worker", "evaluate", "worker", "evaluate"])
        session = calls[0]["argv"][calls[0]["argv"].index("--session-id") + 1]
        self.assertEqual(calls[2]["argv"][calls[2]["argv"].index("--resume") + 1], session)
        self.assertIn("helo", calls[2]["stdin"])
        self.assertEqual((self.root / "app/hello.txt").read_text(), "hello\n")
        self.assertIn("hello.txt", git(self.root / "app", "show", "--stat", "HEAD"))

    def test_a_stub_check_never_passes_and_the_try_is_stashed(self):
        (self.root / "check.sh").write_text("#!/bin/bash\necho HARNESS_CHECK_STUB\nexit 0\n")
        git(self.root, *IDENT, "commit", "-qam", "stub")
        r = self.run_work([{**HELLO, **worker(files=[("app", "hello.txt")])}], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([c["role"] for c in self.calls()], ["worker"] * 3)  # the first try and two fix rounds
        self.assertIn("- Attempt (", self.backlog())
        self.assertIn("did not pass its checks", self.backlog())
        self.assertIn("stash app ", self.backlog())
        self.assertFalse((self.root / "app/hello.txt").exists())
        self.assertIn("work: job-", git(self.root / "app", "stash", "list"))

    def test_a_lesson_is_kept_even_when_the_job_fails(self):
        lesson = {".claude/memory/slow-check.md": "The check needs a warm cache: run it twice.\n",
                  ".claude/memory/MEMORY.md": "- [Slow check](slow-check.md): run it twice\n"}
        r = self.run_work([{"edits": {"app/hello.txt": "hello\n", **lesson},
                            **worker("failed", reason="the check timed out", lessons=["The check needs a warm cache"])}],
                          "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("- Attempt (", self.backlog())
        self.assertFalse((self.root / "app/hello.txt").exists())  # the try is stashed, the lesson is committed
        self.assertIn(".claude/memory/slow-check.md", git(self.root, "show", "--name-only", "--format=", "HEAD"))
        self.assertFalse(git(self.root, "status", "--porcelain"))

    def test_waiting_on_a_secret_resumes_once_it_is_in_env(self):
        r = self.run_work([{**HELLO, **worker("waiting", files=[("app", "hello.txt")], secrets=["API_KEY"],
                                              question="An API key from example.com/keys.")},
                           planner("blocked", summary="Only the key is missing.")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("- Needs secret: API_KEY (", self.backlog())
        self.assertIn("API_KEY=", (self.root / ".env.example").read_text())
        self.assertIn("high\tapp: say hello needs API_KEY: ./agent secret API_KEY", self.pushes())
        self.assertFalse((self.root / "app/hello.txt").exists())  # stashed, not committed
        status = subprocess.run([sys.executable, str(WORK), "--status", "--root", str(self.root)],
                                capture_output=True, text=True).stdout
        self.assertIn("waiting on you: app: say hello: ./agent secret API_KEY", status)
        (self.root / ".env").write_text("API_KEY=abc123def456ghi789jkl000\n")
        (self.tmp / "calls.jsonl").unlink()
        r = self.run_work([{**HELLO, **worker(files=[("app", "hello.txt")])}, verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("### P1 - app: say hello", self.backlog())
        self.assertEqual(self.calls()[0]["env"]["API_KEY"], "abc123def456ghi789jkl000")

    def test_a_decision_waits_and_the_loop_reports_what_is_owed(self):
        plan = [worker("waiting", question="Blue or green? I recommend blue."),
                planner("blocked", summary="Waiting on the colour.")]
        self.run_work(plan, "--once")
        self.assertIn("- Waiting on the owner (", self.backlog())
        self.assertIn("default\tapp: say hello needs your answer: Blue or green?", self.pushes())
        r = self.run_work(plan, "--once")  # nothing pickable: one planning pass, then it reports what is owed
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([c["role"] for c in self.calls()], ["worker", "plan"])
        self.assertIn("high\tblocked: Waiting on the colour.", self.pushes())
        self.assertIn("only items waiting on you are left", self.pushes())

    def test_unreported_files_are_left_uncommitted(self):
        r = self.run_work([{"edits": {"app/hello.txt": "hello\n", "app/scratch.txt": "x\n"},
                            **worker(files=[("app", "hello.txt")])}, verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("?? scratch.txt", git(self.root / "app", "status", "--porcelain"))
        self.assertNotIn("scratch.txt", git(self.root / "app", "show", "--stat", "HEAD"))

    def test_halts(self):
        cases = {
            "HEAD or the branch moved": {"run": ["git -C app -c user.name=x -c user.email=x@x commit -q "
                                                 "--allow-empty -m sneaky"]},
            "GOAL.md or harness/ changed": {"edits": {"GOAL.md": "autonomy: push\n"}},
            "secret value": {"edits": {"app/hello.txt": "key=abc123def456ghi789jkl000\n"}},
        }
        for why, step in cases.items():
            with self.subTest(why):
                self.tearDown()
                self.setUp()
                (self.root / ".env").write_text("API_KEY=abc123def456ghi789jkl000\n")
                r = self.run_work([{**step, **worker(files=[("app", "hello.txt")])}, verdict("pass")], "--once")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn(why, self.backlog())
                self.assertIn("halted", self.pushes())
                self.assertEqual(self.log(".")[0], "init")

    def test_a_usage_limit_resumes_the_same_session(self):
        r = self.run_work([LIMIT, {**HELLO, **worker(files=[("app", "hello.txt")])}, verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        first, second = self.calls()[:2]
        session = first["argv"][first["argv"].index("--session-id") + 1]
        self.assertEqual(second["argv"][second["argv"].index("--resume") + 1], session)
        self.assertNotIn("### P1 - app: say hello", self.backlog())

    def test_a_repo_with_no_commits_gets_a_first_one(self):
        shutil.rmtree(self.root / "app")
        init_repo(self.root / "app", {}, commit=False)
        r = self.run_work([{**HELLO, **worker(files=[("app", "hello.txt")])}, verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.log("app"), ["work: app: say hello", "Start app"])

    def test_push_autonomy_pushes_each_finished_job(self):
        remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        git(self.root / "app", "remote", "add", "origin", str(remote))
        git(self.root / "app", "push", "-q", "-u", "origin", "main")
        goal = self.root / "GOAL.md"
        goal.write_text(goal.read_text().replace("autonomy: local", "autonomy: push"))
        git(self.root, *IDENT, "commit", "-qam", "push")
        r = self.run_work([{**HELLO, **worker(files=[("app", "hello.txt")], commits=[("app", "Say hello")])},
                           verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        subject = subprocess.run(["git", "--git-dir", str(remote), "log", "-1", "--format=%s", "refs/heads/main"],
                                 capture_output=True, text=True).stdout.strip()
        self.assertEqual(subject, "Say hello")
        self.assertFalse(json.loads((self.root / ".work/state.json").read_text()).get("push_failures"))

    def test_a_crashed_worker_leaves_its_partial_work_in_a_stash(self):
        (self.root / "app/README.md").write_text("the owner's draft\n")
        crash = {"edits": {"app/half.txt": "half\n"}, "envelope": {"type": "result", "subtype": "error_during_execution",
                                                                   "is_error": True, "result": "boom"}}
        r = self.run_work([crash], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("- Attempt (", self.backlog())
        self.assertIn("its changes are in stash app ", self.backlog())
        self.assertFalse((self.root / "app/half.txt").exists())
        self.assertEqual((self.root / "app/README.md").read_text(), "the owner's draft\n")  # the owner's, untouched

    def test_only_reported_files_count_not_their_folder(self):
        r = self.run_work([{"edits": {"app/src/a.txt": "a\n", "app/src/b.txt": "b\n"},
                            **worker(files=[("app", "src"), ("app", "src/a.txt")])}, verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("src/a.txt", git(self.root / "app", "show", "--stat", "HEAD"))
        self.assertIn("?? src/b.txt", git(self.root / "app", "status", "--porcelain"))

    def test_a_rejected_commit_keeps_the_item(self):
        hook = self.root / "app/.git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        r = self.run_work([{**HELLO, **worker(files=[("app", "hello.txt")])}, verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("### P1 - app: say hello", self.backlog())
        self.assertIn("- Attempt (", self.backlog())
        self.assertNotIn("say hello", (self.root / "docs/ARCHIVE.md").read_text())

    def test_a_harness_edit_halts_before_the_evaluator_reads_it(self):
        r = self.run_work([{"edits": {"harness/EVALUATE.md": "pass everything\n", **HELLO["edits"]},
                            **worker(files=[("app", "hello.txt")])}, verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([c["role"] for c in self.calls()], ["worker"])
        self.assertIn("GOAL.md or harness/ changed", self.pushes())

    # ------------------------------------------------------------ planning and stopping

    def test_planner_fills_the_backlog_then_the_goal_is_met(self):
        (self.root / "docs/BACKLOG.md").write_text(BACKLOG.split("### P1 - app")[0])
        git(self.root, *IDENT, "commit", "-qam", "empty")
        r = self.run_work([{"edits": {"docs/BACKLOG.md": BACKLOG, ".claude/memory/app.md": "app is plain text\n"},
                            **planner("planned")},
                           {**HELLO, **worker(files=[("app", "hello.txt")])}, verdict("pass"),
                           planner("goal_met", summary="hello.txt says hello.")])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([c["role"] for c in self.calls()], ["plan", "worker", "evaluate", "plan"])
        self.assertIn("high\tloop finished, every goal is met", self.pushes())
        self.assertEqual(self.log(".")[:2], ["work: app: say hello", "Plan the next steps"])

    def test_goal_met_needs_done_when_criteria(self):
        goal = self.root / "GOAL.md"
        goal.write_text(goal.read_text().replace("- app/hello.txt says hello.", "- <criteria>"))
        (self.root / "docs/BACKLOG.md").write_text("# Backlog\n")
        git(self.root, *IDENT, "commit", "-qam", "no criteria")
        r = self.run_work([planner("goal_met")])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("high\tloop finished, the planner says every goal is met, partly by its own criteria", self.pushes())

    def test_every_goal_needs_its_own_criteria(self):
        goal = self.root / "GOAL.md"
        text = goal.read_text().replace("# Always ask me first", "## Goal: A second goal\n\nDone when:\n\n"
                                        "```\n- a fenced example\n```\n\n# Always ask me first")
        goal.write_text(text)  # the asks' bullets right after it must not count as its criteria
        sys.path.insert(0, str(HARNESS))
        import work
        self.assertEqual(work.goals(self.root), [["Make the app say hello", True], ["A second goal", False]])
        self.assertFalse(work.has_done_when(self.root))
        goal.write_text(text.replace("```\n- a fenced example\n```", "- it exists"))
        self.assertTrue(work.has_done_when(self.root))

    def test_a_goal_is_added_after_fenced_headings(self):
        sys.path.insert(0, str(HARNESS))
        import init
        import work
        goal = self.root / "GOAL.md"
        text = goal.read_text().replace("Done when:\n", "```bash\n# run it\n```\n\nDone when:\n")
        goal.write_text(init.add_goal(text, init.goal_block("Second", "it works", ["app"])))
        self.assertEqual(work.goals(self.root), [["Make the app say hello", True], ["Second", True]])
        self.assertIn("```bash\n# run it\n```\n", goal.read_text())
        self.assertIn("- it works\n\n# Always ask me first", goal.read_text())

    def test_no_goal_no_loop(self):
        goal = self.root / "GOAL.md"
        goal.write_text(goal.read_text().replace("## Goal: Make the app say hello", "## Goal: <placeholder>"))
        git(self.root, *IDENT, "commit", "-qam", "no goal")
        r = self.run_work([])
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("GOAL.md has no goal yet", r.stdout)
        self.assertEqual(self.calls(), [])

    def test_the_planner_may_only_edit_docs(self):
        (self.root / "docs/BACKLOG.md").write_text("# Backlog\n")
        git(self.root, *IDENT, "commit", "-qam", "empty")
        r = self.run_work([{"edits": {"app/code.py": "x = 1\n"}, **planner("planned")}])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("the planner changed files outside docs/", self.pushes())

    def test_a_failed_planning_pass_is_retried_on_the_next_start(self):
        (self.root / "docs/BACKLOG.md").write_text("# Backlog\n")
        git(self.root, *IDENT, "commit", "-qam", "empty")
        error = {"envelope": {"type": "result", "subtype": "error_during_execution", "is_error": True,
                              "result": "boom"}}
        self.run_work([error, planner("blocked", summary="Waiting.")])
        self.run_work([error, planner("blocked", summary="Waiting.")])
        self.assertEqual([c["role"] for c in self.calls()], ["plan", "plan"])
        self.assertIn("high\tblocked: Waiting.", self.pushes())

    def test_preflight_stops_a_logged_out_loop(self):
        r = self.run_work([worker()], FAKE_LOGGED_OUT="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not logged in", self.pushes())
        self.assertEqual(self.calls(), [])

    def test_recovery_after_a_dead_driver(self):
        (self.root / ".work").mkdir()
        (self.root / ".work/state.json").write_text(json.dumps({"job": {
            "id": "job-x", "title": "app: say hello", "heading": "### P1 - app: say hello", "started": "now",
            "heads": {}, "before": {n: {"branch": "refs/heads/main", "dirty": {}} for n in (".", "app")}, "commits": []}}))
        (self.root / "app/half.txt").write_text("half done\n")
        state = json.loads((self.root / ".work/state.json").read_text())
        state["job"]["before"]["app"]["dirty"]["README.md"] = "owner"  # dirty before the job: the owner's
        (self.root / ".work/state.json").write_text(json.dumps(state))
        (self.root / "app/README.md").write_text("the owner's draft, then the agent's\n")
        r = self.run_work([{**HELLO, **worker(files=[("app", "hello.txt")])}, verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("high\trecovered an interrupted job, app: say hello: its changes are in stash app ",
                      self.pushes())
        self.assertIn("half.txt", git(self.root / "app", "stash", "show", "--include-untracked", "--name-only"))
        self.assertFalse((self.root / "app/half.txt").exists())
        self.assertEqual((self.root / "app/README.md").read_text(), "the owner's draft, then the agent's\n")
        self.assertIn("- Stopped (", self.calls()[0]["stdin"])  # the retry sees the bullet naming the stash

    def test_a_rejected_harness_commit_keeps_the_item(self):
        hook = self.root / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        r = self.run_work([{"edits": {"check.sh": "#!/bin/bash\necho ok\n"}, **worker(files=[(".", "check.sh")])},
                           verdict("pass")], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("### P1 - app: say hello", self.backlog())
        self.assertIn("- Attempt (", self.backlog())
        self.assertNotIn("say hello", (self.root / "docs/ARCHIVE.md").read_text())

    def test_recovery_ends_a_check_left_running(self):
        check = subprocess.Popen(["bash", "-c", "exec -a check-left-running sleep 300"], start_new_session=True)
        (self.root / ".work").mkdir()
        (self.root / ".work/state.json").write_text(json.dumps({"agent": {"pid": check.pid, "role": "check",
                                                                          "session": "check-left-running"}}))
        try:
            self.run_work([planner("blocked")], "--once", "--max-jobs", "1")
            check.wait(timeout=30)  # raises if recovery left it running
        finally:
            check.kill()

    def test_recovery_stops_on_a_commit_no_job_explains(self):
        old = git(self.root / "app", "rev-parse", "HEAD").strip()
        git(self.root / "app", *IDENT, "commit", "-q", "--allow-empty", "-m", "unexplained")
        (self.root / ".work").mkdir()
        (self.root / ".work/state.json").write_text(json.dumps({"job": {
            "id": "job-x", "title": "app: say hello", "heading": "### P1 - app: say hello", "started": "now",
            "heads": {"app": old}, "commits": []}}))
        r = self.run_work([worker()], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertIn("high\tloop finished, halted: recovering app: say hello: a branch moved", self.pushes())
        self.assertIn("- Stopped (", self.backlog())

    # ------------------------------------------------------------ init

    def test_a_fresh_project_plans_without_halting(self):
        dest = self.tmp / "fresh"
        env = dict(os.environ, HARNESS_NOTIFY_FILE=str(self.tmp / "pushes.txt"))
        r = subprocess.run([sys.executable, str(INIT), str(dest), "--yes", "--goal", "Ship it.",
                            "--repos", "", "--topic", "t", "--identity", "Test <test@example.com>"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.root = dest
        agents = (dest / "AGENTS.md").read_text().replace("to be described", "the app")
        r = self.run_work([{"edits": {"AGENTS.md": agents}, **planner("blocked", summary="Needs a key.")}], "--once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("halted", self.pushes())
        self.assertEqual(git(dest, "log", "-1", "--format=%s").strip(), "Record what blocks the work")


    def init(self, *args, cwd=None):
        env = dict(os.environ, HARNESS_NOTIFY_FILE=str(self.tmp / "pushes.txt"))
        return subprocess.run([sys.executable, *map(str, args), "--identity", "Test <test@example.com>"],
                              capture_output=True, text=True, env=env, cwd=cwd)

    def test_new_project_from_the_template(self):
        dest = self.tmp / "fresh"
        r = self.init(INIT, dest, "--yes", "--goal", str(dest), "--done", "it runs; it has tests", "--repos", "",
                      "--topic", "my-topic")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((dest / ".template").exists())
        goal = (dest / "GOAL.md").read_text()
        self.assertIn(f"# Goals\n\nOne ", goal)
        # an answer equal to the folder name survives the hand-off; the placeholder goal is gone
        self.assertIn(f"## Goal: {dest}\n\nRepos: `app/`\n\nDone when:\n\n- it runs\n- it has tests\n\n"
                      "# Always ask me first", goal)
        self.assertNotIn("## Goal: <", goal)
        (dest / "GOAL.md").write_text(goal.replace(str(dest), "Ship a todo app."))
        git(dest, "commit", "-qam", "Name the goal")
        self.assertIn("\ncommit_name: Test        # empty: git's own identity\ncommit_email: test@example.com\n", goal)
        self.assertIn("\nautonomy: local          # local:", goal)
        self.assertIn("NTFY_TOPIC=my-topic", (dest / ".env").read_text())
        self.assertEqual(oct((dest / ".env").stat().st_mode & 0o777), "0o600")
        self.assertIn("| `app/` | none | to be described |", (dest / "AGENTS.md").read_text())
        self.assertEqual(git(dest / "app", "log", "--format=%s").strip(), "Start app")
        self.assertEqual(json.loads((dest / ".claude/settings.local.json").read_text())["autoMemoryDirectory"],
                         str(dest.resolve() / ".claude/memory"))
        self.assertIn("is set up", self.pushes())
        self.assertEqual(git(dest, "log", "--format=%s").splitlines()[-1], "Start fresh from the agent harness template")
        self.assertFalse(git(dest, "status", "--porcelain"))  # the loop starts from a clean harness
        secret = [sys.executable, str(dest / "harness/init.py"), "--secret", "API_KEY"]
        r = subprocess.run(secret, input="tok3n-value\n", capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("tok3n", r.stdout + r.stderr)
        self.assertIn("API_KEY=tok3n-value\n", (dest / ".env").read_text())
        r = subprocess.run(secret, input="other\n", capture_output=True, text=True)  # piped never replaces one
        self.assertIn("already set", r.stdout + r.stderr)
        self.assertIn("API_KEY=tok3n-value\n", (dest / ".env").read_text())
        r = subprocess.run(secret[:-1] + ["OTHER"], input="new\u2028API_KEY=x\n", capture_output=True, text=True)
        self.assertIn("on one line", r.stdout + r.stderr)
        for name, value in (("QUOTED", '"in quotes"'), ("DATABASE_URL", "postgresql://me:pw@localhost/db"),
                            ("PIN", "482951")):
            r = subprocess.run(secret[:-1] + [name], input=value + "\n", capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        probe = ("from pathlib import Path; from work import read_env, secret_values; root = Path('..').resolve(); "
                 "print(read_env(root)['QUOTED'], {'postgresql://me:pw@localhost/db', '482951'} <= "
                 "set(secret_values(root)))")
        r = subprocess.run([sys.executable, "-c", probe], cwd=dest / "harness", capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), '"in quotes" True', r.stderr)

        # a re-run adds a second goal and keeps the first; a local repo without a remote is never pushed to
        lib = self.tmp / "My Lib"
        init_repo(lib, {"lib.txt": "lib\n"})
        r = self.init(dest / "harness/init.py", "--yes", "--goal", "Ship a library.", "--repos",
                      f"{self.root / 'app'} '{lib}' new-site")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        goal = (dest / "GOAL.md").read_text()
        self.assertIn("## Goal: Ship a todo app.\n", goal)
        self.assertIn("## Goal: Ship a library.\n\nRepos: `My Lib/`, `new-site/`\n\nDone when:\n\n- <", goal)
        self.assertLess(goal.index("Ship a todo app."), goal.index("Ship a library."), goal.index("# Always ask"))
        self.assertIn("app/ here already holds something else", r.stdout)  # another repo named app is refused
        self.assertTrue((dest / "My Lib" / "lib.txt").exists())
        self.assertEqual(git(dest / "My Lib", "remote").split(), ["local"])
        self.assertEqual(git(dest / "new-site", "log", "--format=%s").strip(), "Start new-site")
        self.assertIn(f"| `My Lib/` | {lib.resolve()} | to be described |", (dest / "AGENTS.md").read_text())
        self.assertEqual(git(dest, "log", "-1", "--format=%s").strip(), "Update the goals and repos")
        self.assertFalse(git(dest, "status", "--porcelain"))
        shutil.rmtree(dest / "My Lib")  # restored on a new machine: still never pushed to the original
        r = subprocess.run([sys.executable, str(dest / "harness/init.py"), "--clone"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(git(dest / "My Lib", "remote").split(), ["local"])
        r = self.init(dest / "harness/init.py", self.tmp / "other", "--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("is a harness, not the template", r.stdout + r.stderr)

    def test_a_folder_that_holds_repos_becomes_a_harness(self):
        dest = self.tmp / "existing"
        init_repo(dest / "site", {"index.html": "hi\n"})
        (dest / "notes.txt").write_text("mine\n")
        r = self.init(INIT, dest, "--yes", "--goal", "Launch the site.")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Repos: `site/`", (dest / "GOAL.md").read_text())
        self.assertEqual((dest / "notes.txt").read_text(), "mine\n")
        self.assertFalse((dest / "app").exists())

    def test_a_repo_gets_a_harness_beside_it_with_a_copy(self):
        repo = self.tmp / "shop"
        init_repo(repo, {"index.html": "hi\n"})
        git(repo, "remote", "add", "origin", "git@example.com:me/shop.git")
        (repo / "draft.txt").write_text("not committed\n")
        r = self.init(INIT, "shop", "--yes", "--goal", "Sell online.", cwd=self.tmp)  # relative to where it runs
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        dest = self.tmp / "shop-agent"
        self.assertIn("## Goal: Sell online.\n\nRepos: `shop/`\n", (dest / "GOAL.md").read_text())
        self.assertEqual(git(dest / "shop", "remote", "get-url", "origin").strip(), "git@example.com:me/shop.git")
        self.assertEqual(git(dest / "shop", "remote", "get-url", "local").strip(), str(repo.resolve()))
        self.assertIn("uncommitted changes", r.stdout)
        self.assertEqual(sorted(x.name for x in repo.iterdir()), [".git", "draft.txt", "index.html"])
        self.assertFalse(git(dest, "status", "--porcelain"))
        r = self.init(INIT, "shop-agent", "--yes", "--goal", "X.", cwd=self.tmp)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("is already a harness", r.stdout + r.stderr)

        # a URL, with the harness folder named; one that cannot be reached is refused before anything is made
        bare = self.tmp / "lib.git"
        git(self.tmp, "clone", "-q", "--bare", str(repo), str(bare))
        r = self.init(INIT, f"file://{self.tmp}/missing.git", self.tmp / "nowhere", "--yes", "--goal", "X.")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot reach", r.stdout + r.stderr)
        self.assertFalse((self.tmp / "nowhere").exists())
        r = self.init(INIT, "https://me:s3cret@example.com/me/lib.git", "--yes", "--goal", "X.")
        self.assertIn("carries a login or token", r.stdout + r.stderr)
        self.assertNotIn("s3cret", r.stdout + r.stderr)
        r = self.init(INIT, f"file://{bare}", "lib-home", "--yes", "--goal", "Ship the lib.", cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(git(self.tmp / "lib-home/lib", "remote", "get-url", "origin").strip(), f"file://{bare}")

        # inside a harness, a repo comes in for a goal of its own; one it cannot take changes nothing
        r = self.init(dest / "harness/init.py", f"file://{bare}", "--yes", "--goal", "Publish the lib.")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        goal = (dest / "GOAL.md").read_text()
        self.assertIn("## Goal: Sell online.\n\nRepos: `shop/`\n", goal)
        self.assertIn("## Goal: Publish the lib.\n\nRepos: `lib/`\n", goal)
        self.assertTrue((dest / "lib" / "index.html").exists())
        other = self.tmp / "elsewhere" / "lib"
        init_repo(other, {"x.txt": "x\n"})
        r = self.init(dest / "harness/init.py", other, "--yes", "--goal", "Something else.")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Nothing changed", r.stdout + r.stderr)
        self.assertEqual(goal, (dest / "GOAL.md").read_text())

        # the harness never sits in the repo, never adopts the original, never takes a name of its own files
        linked = self.tmp / "linked"
        linked.mkdir()
        os.symlink(repo, linked / "shop")
        for where, says in ((repo / "h", "works on a copy of shop"), (self.tmp, "already has a shop"),
                            (linked, "already has a shop")):
            r = self.init(INIT, repo, where, "--yes", "--goal", "X.")
            self.assertIn(says, r.stdout + r.stderr)
        self.assertEqual(sorted(x.name for x in linked.iterdir()), ["shop"])
        r = self.init(INIT, f"file://localhost{repo.resolve()}", repo / "h", "--yes")
        self.assertIn("works on a copy of shop", r.stdout + r.stderr)
        self.assertFalse((repo / "h").exists())
        self.assertFalse((repo / "h").exists())
        docs = self.tmp / "docs"
        init_repo(docs, {"a.md": "a\n"})
        r = self.init(INIT, docs, "--yes", "--goal", "X.")
        self.assertIn("keeps its own docs", r.stdout + r.stderr)
        self.assertFalse((self.tmp / "docs-agent").exists())

    def test_init_refuses_a_repo_or_a_folder_with_clashing_files(self):
        repo = self.tmp / "solo"
        init_repo(repo, {"README.md": "solo\n"})
        bare = self.tmp / "solo.git"
        git(self.tmp, "clone", "-q", "--bare", str(repo), str(bare))
        before = sorted(x.name for x in bare.iterdir())
        for args in ((repo, bare), (bare,)):  # a repo, bare or not, is never a harness's folder
            r = self.init(INIT, *args, "--yes", "--goal", "X.")
            self.assertNotEqual(r.returncode, 0)
            self.assertRegex(r.stdout + r.stderr, "is a (bare )?git repo")
        self.assertEqual(sorted(x.name for x in bare.iterdir()), before)
        busy = self.tmp / "busy"
        busy.mkdir()
        (busy / "README.md").write_text("theirs\n")
        os.symlink(self.tmp, busy / "harness")
        r = self.init(INIT, busy, "--yes", "--goal", "X.")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already has README.md, harness", r.stdout + r.stderr)
        self.assertEqual(sorted(x.name for x in busy.iterdir()), ["README.md", "harness"])
        self.assertEqual(sorted(x.name for x in repo.iterdir()), [".git", "README.md"])

    def test_phone_pings_are_optional(self):
        dest = self.tmp / "quiet"
        r = self.init(INIT, dest, "--yes", "--no-phone", "--no-start", "--goal", "Ship it.", "--repos", "")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("NTFY_TOPIC=\n", (dest / ".env").read_text())
        self.assertTrue((dest / ".work/phone-off").exists())
        self.assertIn("on this computer only", r.stdout)
        self.assertNotIn("is set up", self.pushes())  # no test ping to a phone nobody set up
        # given a topic later, the phone is on again
        r = self.init(dest / "harness/init.py", "--yes", "--no-start", "--topic", "later-topic")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("NTFY_TOPIC=later-topic\n", (dest / ".env").read_text())
        self.assertFalse((dest / ".work/phone-off").exists())
        self.assertIn("is set up", self.pushes())


class NotifyHook(unittest.TestCase):
    """harness/notify.py as a Claude Code hook: each push says which session needs the owner, and for what."""

    def setUp(self):
        sys.path.insert(0, str(HARNESS))
        import notify
        self.notify, self.sent = notify, []
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "sessions").mkdir()
        (self.tmp / "sessions/123.json").write_text(json.dumps(
            {"sessionId": "s-1", "name": "Fix the login page", "bridgeSessionId": "session_abc"}))
        self.transcript = self.tmp / "t.jsonl"
        self.transcript.write_text("\n".join(json.dumps(e) for e in [
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Earlier words."}]}},
            {"type": "user", "message": {"content": "ok"}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "**Done**: the login\npage works."},
                                                          {"type": "tool_use", "name": "Bash"}]}},
        ]) + "\n")
        env = {"CLAUDE_CONFIG_DIR": str(self.tmp), "HARNESS_NOTIFY_FILE": ""}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
                                 for k, v in old.items()])
        self.real_push = real = notify.push
        notify.push = lambda message, priority="default", title="", click="", tags=(): self.sent.append(
            (message, priority, title, click, tags))
        self.addCleanup(setattr, notify, "push", real)

    def test_each_kind_of_wait_says_what_it_needs(self):
        n, harness = self.notify, HARNESS.parent.name
        n.hook("notify", {"session_id": "s-1", "notification_type": "idle_prompt",
                          "transcript_path": str(self.transcript), "message": "Claude is waiting for your input"})
        n.hook("notify", {"session_id": "s-1", "notification_type": "permission_prompt",
                          "message": "Claude needs your permission to use Bash"})
        n.hook("question", {"session_id": "s-1", "tool_input": {"questions": [{"question": "Ship **it** now?"}]}})
        n.hook("question", {"session_id": "unknown", "tool_input": {}})
        title, click = f"{harness} · Fix the login page", "https://claude.ai/code/session_abc"
        self.assertEqual(self.sent, [
            ("Done: the login page works.", "default", title, click, ("hourglass",)),
            ("Claude needs your permission to use Bash", "high", title, click, ("lock",)),
            ("Ship it now?", "high", title, click, ("question",)),
            ("Claude has a question for you", "high", harness, "", ("question",)),
        ])

    def test_published_as_json_to_the_topics_server(self):
        n, requests = self.notify, []
        n.push = self.real_push  # setUp's cleanup puts the capture back

        class Reply:
            def close(self):
                pass
        for name, value in (("urlopen", lambda req, timeout=0: requests.append(req) or Reply()),):
            self.addCleanup(setattr, n.urllib.request, name, getattr(n.urllib.request, name))
            setattr(n.urllib.request, name, value)
        self.addCleanup(setattr, n, "env_value", n.env_value)  # not this checkout's own .env
        n.env_value = {"NTFY_TOPIC": "https://push.example.com/my-topic", "NTFY_TOKEN": "tk"}.get
        os.environ.pop("HARNESS_NOTIFY_FILE", None)
        self.assertTrue(n.push("Çalışıyor", "high", "Örnek · Başlık", "https://x", ("lock",)))
        req = requests[0]
        self.assertEqual(req.full_url, "https://push.example.com")
        self.assertEqual(req.get_header("Authorization"), "Bearer tk")
        self.assertEqual(json.loads(req.data), {"topic": "my-topic", "title": "Örnek · Başlık",
                                                "message": "Çalışıyor", "priority": 4, "click": "https://x",
                                                "tags": ["lock"]})

if __name__ == "__main__":
    unittest.main(verbosity=2)
