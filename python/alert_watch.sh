#!/bin/bash
LOG="$HOME/lab/backups/remediation.log"
touch "$LOG"
echo "=== escalation watcher armed — watching $LOG ==="
echo "(waiting for ESCALATED events... Ctrl+C to stop)"
tail -Fn0 "$LOG" | while read -r line; do
    if echo "$line" | grep -q "\[ESCALATED\]"; then
        printf '\a'
        echo ""
        echo -e "\033[41m\033[1;37m ############################################## \033[0m"
        echo -e "\033[41m\033[1;37m  ESCALATION — MANUAL INTERVENTION REQUIRED    \033[0m"
        echo -e "\033[41m\033[1;37m ############################################## \033[0m"
        echo -e "\033[1;31m$line\033[0m"
        echo ""
    fi
done
