#!/bin/sh
# Start b3py with the default configuration.
# Before starting, it checks GitHub for a newer version and only shows a notice – the bot starts anyway.
# Turn the check off with:  B3PY_NO_UPDATE_CHECK=1 ./run.sh
# !restart in game ends the bot with exit code 3, it is then started again here.
cd "$(dirname "$0")" || exit 1

if [ -z "$B3PY_NO_UPDATE_CHECK" ] && [ -d .git ] && command -v git >/dev/null 2>&1; then
    # at most 10 s, never asks for a password, any error is ignored
    tmo=""
    command -v timeout >/dev/null 2>&1 && tmo="timeout 10"
    if GIT_TERMINAL_PROMPT=0 $tmo git fetch --quiet origin 2>/dev/null; then
        branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null)
        behind=$(git rev-list --count "HEAD..origin/$branch" 2>/dev/null)
        if [ -n "$behind" ] && [ "$behind" != "0" ]; then
            new=$(git show "origin/$branch:b3/__init__.py" 2>/dev/null | sed -n 's/^__version__ = "\(.*\)"/\1/p')
            cur=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' b3/__init__.py)
            echo "=================================================================="
            echo " b3py update available: ${cur:-?} -> ${new:-?} ($behind new change(s))"
            git log --oneline "HEAD..origin/$branch" 2>/dev/null | head -n 10 | sed 's/^/   /'
            echo " Install it with ./update.sh and restart the bot."
            echo "=================================================================="
        fi
    else
        echo "(update check skipped: GitHub not reachable)"
    fi
fi

while :; do
    python3 -m b3 -c conf/b3.json "$@"
    code=$?
    [ "$code" -eq 3 ] || exit "$code"
    echo "b3py restarting in 2 seconds ..."
    sleep 2
done
