#!/usr/bin/env python3
"""Print each part of what agent sessions load that is over its budget.

Usage: harness/context-budget.py [--json]

Counts words as `wc -w` does (whitespace-separated tokens) in AGENTS.md, CLAUDE.md and GOAL.md, the
CLAUDE.md and AGENTS.md at the root of each repo (a top-level directory with its own .git), the loop's
prompts (harness/*.md), the memory index, each skill file and each skill, agent and command
description (its frontmatter value as YAML reads it), and
checks that the index links every memory file and only files that exist, against BUDGETS. A file
that does not exist is not measured: it loads nothing. Prints one line per item over budget, with
its value and budget; --json prints {"over": [{"what", "path", "value", "budget"}, ...],
"measured": {path: {what: value}}} instead, where a list value (file names) counts as its length.
Read-only.

Exits 0 when everything is within budget, 1 when anything is over, and 2 on an error, named in one
line on stderr.
"""
import argparse
import itertools
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLAUDE_DIR = ROOT / ".claude"
MEMORY = CLAUDE_DIR / "memory"
INDEX = MEMORY / "MEMORY.md"
# In words, except the last.
BUDGETS = {
    "AGENTS.md": 1500,
    "CLAUDE.md": 300,            # an import of AGENTS.md and GOAL.md plus what only Claude needs
    "GOAL.md": 800,
    "repo instructions": 3000,   # each <repo>/CLAUDE.md and <repo>/AGENTS.md
    "prompt": 1500,              # each harness/*.md: what the loop sends a worker, planner or evaluator
    "memory index": 1500,        # .claude/memory/MEMORY.md
    "skill": 2000,               # each .claude/skills/*/SKILL.md, frontmatter included
    "description": 80,           # each skill, agent and command frontmatter description
    "skill descriptions": 1000,  # all skill descriptions together
    "index gaps": 0,             # memory files the index does not link, and its links to no file
}
KEY = re.compile(r"description:(?:\s|$)")
BLOCK = re.compile(r"[|>](?:[1-9][-+]?|[-+][1-9]?)?(?:\s+#.*)?$")
QUOTED = {'"': re.compile(r'"((?:[^"\\]|\\.)*)"', re.DOTALL), "'": re.compile(r"'((?:[^']|'')*)'")}
ESCAPE = re.compile(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|\n[ \t]*|.)", re.DOTALL)
SPACE_ESCAPES = "ntvfrNLP_ \t"
LINK = re.compile(r"\]\(([^)\s#]+)")
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")


def words(text):
    """`wc -w` in the C locale: runs of anything but ASCII whitespace."""
    return len(re.findall(r"[^ \t\n\v\f\r]+", text))


def rel(path):
    return path.relative_to(ROOT).as_posix()


def read(path):
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:  # its message does not name the file
        raise ValueError(f"{rel(path)} is not UTF-8 ({error})") from None


def frontmatter(text):
    """The lines between a file's opening --- line and the next ---; [] when it has no such block."""
    lines = text.splitlines()
    if lines and lines[0].rstrip() == "---":
        for n, line in enumerate(lines[1:], 1):
            if line.rstrip() == "---":
                return lines[1:n]
    return []


def unescape(match):
    """A double-quoted escape, decoded only as far as a word count needs: whitespace or not."""
    char = match.group(1)
    if char[0] in "xuU" and len(char) > 1:
        char = chr(int(char[1:], 16))
        return " " if char.isspace() else char
    return "" if char[0] == "\n" else " " if char in SPACE_ESCAPES else char


def description(path):
    """A file's top-level frontmatter description as YAML reads it, as far as a word count can tell:
    plain (up to a comment), single- or double-quoted, or a | or > block, on one line or more."""
    lines = frontmatter(read(path))
    at = next((n for n, line in enumerate(lines) if KEY.match(line)), None)
    if at is None:
        return ""
    head, after = lines[at][len("description:"):].strip(), lines[at + 1:]
    if not head or head.startswith("#"):  # the value, if any, starts on a later, indented line
        start = next((n for n, line in enumerate(after) if line.strip() and not line.lstrip().startswith("#")), None)
        if start is None or not after[start][0].isspace():
            return ""
        head, after = after[start].strip(), after[start + 1:]
    if head[0] in QUOTED:
        found = QUOTED[head[0]].match("\n".join([head] + after))
        body = found.group(1) if found else head[1:]
        return body.replace("''", "'") if head[0] == "'" else ESCAPE.sub(unescape, body)
    # Any other value ends at the next non-blank line in column 0.
    rest = list(itertools.takewhile(lambda line: not line.strip() or line[0].isspace(), after))
    if BLOCK.match(head):
        digit = re.search(r"[1-9]", head.split()[0])
        indent, body = int(digit.group()) if digit else None, []
        for line in rest:
            width = len(line) - len(line.lstrip(" "))
            if line.strip():
                indent = width if indent is None else indent
                if width < indent:
                    break
            body.append(line)
        return "\n".join(body)
    return re.split(r"\s#", "\n".join([head] + rest), maxsplit=1)[0]  # a plain value ends at a comment


def index_gaps():
    """The memory files the index does not link, and the index's links to no file."""
    # A link written inside a code span is text, not a link. A missing index links nothing.
    text = re.sub(r"`[^`\n]*`", "", read(INDEX)) if INDEX.is_file() else ""
    targets = {t for t in LINK.findall(text) if not SCHEME.match(t)}
    linked = {(MEMORY / t).resolve() for t in targets}
    unindexed = [p.name for p in sorted(MEMORY.glob("*.md")) if p != INDEX and p.resolve() not in linked]
    return unindexed, sorted(t for t in targets if not (MEMORY / t).is_file())


def checks():
    """(path, what, value, budget) for everything measured; a list value counts as its length."""
    skills = sorted(CLAUDE_DIR.glob("skills/*/SKILL.md"))
    repos = sorted(git.parent / name for git in ROOT.glob("*/.git") for name in ("CLAUDE.md", "AGENTS.md"))
    sized = [(ROOT / name, BUDGETS[name]) for name in ("AGENTS.md", "CLAUDE.md", "GOAL.md")]
    sized += [(p, BUDGETS["repo instructions"]) for p in repos]
    sized += [(p, BUDGETS["prompt"]) for p in sorted((ROOT / "harness").glob("*.md"))]
    sized += [(INDEX, BUDGETS["memory index"])] + [(p, BUDGETS["skill"]) for p in skills]
    for path, budget in sized:
        if path.is_file():
            yield rel(path), "words", words(read(path)), budget
    described = {p: words(description(p)) for p in skills + sorted(CLAUDE_DIR.glob("agents/*.md"))
                 + sorted(CLAUDE_DIR.glob("commands/**/*.md"))}
    for path, n in described.items():
        yield rel(path), "description words", n, BUDGETS["description"]
    yield (rel(CLAUDE_DIR / "skills"), "description words in all skills", sum(described[p] for p in skills),
           BUDGETS["skill descriptions"])
    unindexed, dangling = index_gaps()
    yield rel(INDEX), "memory files not in the index", unindexed, BUDGETS["index gaps"]
    yield rel(INDEX), "index links to no file", dangling, BUDGETS["index gaps"]


def main():
    parser = argparse.ArgumentParser(description="Print each part of the loaded context that is over its budget.")
    parser.add_argument("--json", action="store_true", help='print {"over": [...], "measured": {...}} instead')
    args = parser.parse_args()
    measured, over = {}, []
    for path, what, value, budget in checks():
        measured.setdefault(path, {})[what] = value
        count = len(value) if isinstance(value, list) else value
        if count > budget:
            over.append({"what": what, "path": path, "value": count, "budget": budget})
    if args.json:
        print(json.dumps({"over": over, "measured": measured}, indent=2))
    else:
        for row in over:
            names = measured[row["path"]][row["what"]]
            listed = f": {', '.join(names)}" if isinstance(names, list) else ""
            print(f"{row['path']}: {row['value']:,} {row['what']}, budget {row['budget']:,}{listed}")
        if not over:
            print("Everything is within its budget.")
    return 1 if over else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # never exit 1 here: a caller would read a crash as over budget
        print(f"context-budget.py: {type(error).__name__}: {' '.join(str(error).split())}", file=sys.stderr)
        sys.exit(2)
