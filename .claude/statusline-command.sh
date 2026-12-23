#!/bin/bash

# Read JSON input from stdin
input=$(cat)
command -v jq >/dev/null || { echo "install jq to see your usage limits here"; exit 0; }

# The subscription's usage windows, saved in this login's own config dir with the account they belong to, for scripts
# to read: Claude Code passes them to a status line and to nothing else.
if echo "$input" | jq -e '.rate_limits' > /dev/null 2>&1; then
    config="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
    account=$(jq -r '.oauthAccount.emailAddress // empty' "${CLAUDE_CONFIG_DIR:-$HOME}/.claude.json" 2>/dev/null)
    if [ -n "$account" ]; then
        tmp=$(mktemp "$config/rate-limits.XXXXXX") &&
            echo "$input" | jq -c --arg account "$account" '{at: (now | floor), account: $account, rate_limits}' > "$tmp" &&
            mv "$tmp" "$config/rate-limits.json"
    fi
fi

# Extract current directory from JSON input
cwd=$(echo "$input" | jq -r '.workspace.current_dir')

# Get basename of current directory
dir_name=$(basename "$cwd")

# Get git branch and status (skip optional locks for reliability)
git_info=""
if git -C "$cwd" rev-parse --git-dir > /dev/null 2>&1; then
    branch=$(git -C "$cwd" -c core.fileMode=false symbolic-ref --short HEAD 2>/dev/null || git -C "$cwd" -c core.fileMode=false rev-parse --short HEAD 2>/dev/null)
    if [ -n "$branch" ]; then
        # Check if working directory is dirty (skip locks)
        if git -C "$cwd" -c core.fileMode=false diff --no-ext-diff --quiet --exit-code 2>/dev/null && \
           git -C "$cwd" -c core.fileMode=false diff --no-ext-diff --cached --quiet --exit-code 2>/dev/null; then
            # Clean
            git_info=$(printf " \033[1;34mgit:(\033[0;31m%s\033[1;34m)\033[0m" "$branch")
        else
            # Dirty
            git_info=$(printf " \033[1;34mgit:(\033[0;31m%s\033[1;34m) \033[0;33m✗\033[0m" "$branch")
        fi
    fi
fi

# Output status line (green arrow + cyan directory + git info)
printf "\033[1;32m➜\033[0m  \033[0;36m%s\033[0m%s" "$dir_name" "$git_info"


# Subscription usage: % used of the 5-hour and 7-day windows (green, yellow from 70, red from 90) + the reset time
echo "$input" | jq -r '
    def show($label; $fmt): select(.used_percentage != null)
        | (.used_percentage | round) as $p
        | (if $p >= 90 then "31" elif $p >= 70 then "33" else "32" end) as $c
        | "  \u001b[2m\($label)\u001b[0m \u001b[0;\($c)m\($p)%\u001b[0m"
          + (if .resets_at then " \u001b[2m↻\(.resets_at | strflocaltime($fmt))\u001b[0m" else "" end);
    [(.rate_limits.five_hour // {} | show("5h"; "%H:%M")),
     (.rate_limits.seven_day // {} | show("7d"; "%a %H:%M"))] | join("")' 2>/dev/null | tr -d '\n'
