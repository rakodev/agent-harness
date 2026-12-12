#!/bin/bash
# Custom file suggestion for nested git repos structure.
#
# This harness repo contains separate git repositories, one per
# top-level directory that has its own .git, all gitignored by the umbrella.
#
# The default Claude Code file suggestion uses `git ls-files` which only
# shows files tracked by the umbrella repo, ignoring these nested repos.
# This script iterates through each nested repo to include all their files.

# Configuration
MAX_RESULTS=150  # Limit results to prevent truncation by Claude Code

# Read the JSON input and extract the query
input=$(cat)
query=$(printf '%s' "$input" | sed -n 's/.*"query"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')

# Collect all files from root and nested repos
all_files=$(
{
    git ls-files --cached --others --exclude-standard 2>/dev/null
    for dir in */; do
        dir=${dir%/}
        [ -e "$dir/.git" ] && git -C "$dir" ls-files --cached --others --exclude-standard 2>/dev/null | sed "s|^|$dir/|"
    done
}
)

if [ -n "$query" ]; then
    # Prioritize results in this order:
    # 1. Exact filename match (query equals the filename without extension)
    # 2. Filename starts with query
    # 3. Filename contains query
    # 4. Path contains query (but not in filename)
    {
        # Exact filename match (e.g., "MenuBarController" matches "MenuBarController.swift")
        echo "$all_files" | grep -iE "(^|/)${query}\.[^/]+$"
        # Filename starts with query
        echo "$all_files" | grep -iE "(^|/)${query}[^/]*$" | grep -ivE "(^|/)${query}\.[^/]+$"
        # Filename contains query (but doesn't start with it)
        echo "$all_files" | grep -iE "/[^/]*${query}[^/]*$" | grep -ivE "(^|/)${query}"
        # Path contains query (directory match)
        echo "$all_files" | grep -i "$query" | grep -ivE "/[^/]*${query}[^/]*$"
    } | awk '!seen[$0]++' | head -$MAX_RESULTS
else
    # No query - return all files (limited)
    echo "$all_files" | head -$MAX_RESULTS
fi
