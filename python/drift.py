#!/usr/bin/env python3
"""Compare the two most recent backups per device and flag any difference."""

import difflib
from datetime import datetime
from pathlib import Path

DEVICES = ["core1", "core2", "dist1", "dist2", "acc1", "acc2"]
BACKUP_DIR = Path.home() / "lab" / "backups"
LOG_FILE = BACKUP_DIR / "drift.log"


def latest_two(name):
    files = sorted(BACKUP_DIR.glob(f"config_{name}_*.txt"))
    return files[-2:]


def log(message):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} {message}"
    print(line)
    with LOG_FILE.open("a") as fh:
        fh.write(line + "\n")


def main():
    drift_found = False

    for name in DEVICES:
        files = latest_two(name)
        if len(files) < 2:
            print(f"[SKIP] {name}: need two backups to compare")
            continue

        old, new = files
        changes = [
            line
            for line in difflib.unified_diff(
                old.read_text().splitlines(),
                new.read_text().splitlines(),
                lineterm="",
            )
            if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
        ]

        if not changes:
            print(f"[OK]   {name}: no drift")
            continue

        drift_found = True
        log(f"DRIFT {name}: {len(changes)} line(s) changed ({old.name} -> {new.name})")
        for line in changes:
            log(f"  {name} {line}")

    print(
        f"\nUnauthorized changes logged to {LOG_FILE}"
        if drift_found
        else "\nNo drift detected on any device."
    )


if __name__ == "__main__":
    main()
