#!/bin/zsh
# Wrapper for the scheduled run.
#
# launchd starts jobs with almost no environment, so PATH is set explicitly and
# the working directory is pinned. Output is appended to logs/daily.log rather
# than discarded, because a job that fails silently at 4am is worse than no job.

export PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")" || exit 1
mkdir -p logs

{
  echo ""
  echo "════════════════════════════════════════════════"
  echo "run started $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════"
  /usr/bin/python3 daily.py --notify --push
  echo "exit status: $?"
} >> logs/daily.log 2>&1
