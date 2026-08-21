#!/bin/bash
# Run backup + compliance check. Called by cron, so use absolute paths
# and the venv python directly — cron has no PATH to the virtualenv.

PY="$HOME/netauto/bin/python3"
cd "$HOME/lab/python" || exit 1

echo "===== $(date '+%Y-%m-%d %H:%M:%S') ====="
"$PY" backup.py

# Detect. compliance.py exits non-zero when any device has drifted.
if "$PY" compliance.py; then
    :  # all clean, nothing to do
else
    echo "----- drift detected, remediating -----"
    "$PY" remediate.py
    echo "----- re-verifying after remediation -----"
    "$PY" compliance.py
fi
