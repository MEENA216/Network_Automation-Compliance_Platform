#!/usr/bin/env python3
"""Compare each device's running-config against its golden config."""

import sys

from datetime import datetime
from pathlib import Path

from netmiko import ConnectHandler

DEVICES = ["core1", "core2", "dist1", "dist2", "acc1", "acc2"]
GOLDEN_DIR = Path.home() / "lab" / "golden"
LOG_FILE = Path.home() / "lab" / "backups" / "compliance.log"

# substrings of lines to ignore as platform defaults
IGNORE = ["max-lsa"]


def parse_blocks(text):
    """Turn a config into {parent line: [child lines]}, stripped of comments."""
    blocks = {}
    parent = None
    for raw in text.splitlines():
        if not raw.strip() or raw.strip().startswith("!"):
            continue
        if raw.startswith((" ", "\t")):
            if parent is not None:
                blocks[parent].append(raw.strip())
        else:
            parent = raw.strip()
            blocks.setdefault(parent, [])
    return blocks


def fetch_config(name):
    device = {
        "device_type": "arista_eos",
        "host": f"clab-enterprise-{name}",
        "username": "admin",
        "password": os.environ.get("DEVICE_PASSWORD", "admin"),
        "secret": os.environ.get("DEVICE_PASSWORD", "admin"),
    }
    with ConnectHandler(**device) as conn:
        conn.enable()
        return conn.send_command("show running-config")


def log(message):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} {message}"
    print(line)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a") as fh:
        fh.write(line + "\n")



# Parents every cEOS device shows but golden intentionally omits - baseline
# platform defaults, the OOB management interface, and the default route out
# of band. Matched by PREFIX so hostname/username lines with device-specific
# tails are covered. A rogue section (e.g. "vlan 99") matches nothing here and
# is correctly flagged. This is what lets compare() catch whole unauthorized
# SECTIONS, not just unauthorized lines inside known sections.
DEVICE_ONLY_PARENTS = (
    "end",
    "hostname ",
    "interface Management",
    "ip route 0.0.0.0/0 172.20.20.1",
    "ipv6 route ::/0",
    "management api ",
    "no aaa root",
    "no ip routing",
    "no service interface",
    "router multicast",
    "service routing protocols model multi-agent",
    "spanning-tree mode mstp",
    "system l1",
    "transceiver qsfp default-mode",
    "username admin ",
)


def compare(name):
    """Return drift for one device as a list of (kind, parent, line) tuples.

    kind is one of: MISSING_BLOCK (whole section absent from device),
    MISSING (line in golden, not on device), UNAUTHORIZED (line on device,
    not in golden). line is "" for MISSING_BLOCK. Golden is the source of
    truth. This is the single comparison both compliance.py (reporting) and
    remediate.py (correction) call, so they can never disagree about what
    drifted.
    """
    golden_file = GOLDEN_DIR / f"{name}.cfg"
    if not golden_file.exists():
        return None  # no golden -> caller decides (main() prints SKIP)

    golden = parse_blocks(golden_file.read_text())
    live = parse_blocks(fetch_config(name))
    findings = []

    for parent, expected in golden.items():
        if parent not in live:
            findings.append(("MISSING_BLOCK", parent, ""))
            continue
        actual = [c for c in live[parent] if not any(i in c for i in IGNORE)]
        for line in expected:
            if line not in actual:
                findings.append(("MISSING", parent, line))
        for line in actual:
            if line not in expected:
                findings.append(("UNAUTHORIZED", parent, line))

    # Sections present on the device but ABSENT from golden. Without this,
    # an entirely new rogue block (a rogue VLAN, ACL, or interface) is never
    # examined, because the loop above only walks golden's own parents.
    for parent in live:
        if parent in golden:
            continue
        if any(parent.startswith(p) for p in DEVICE_ONLY_PARENTS):
            continue
        for line in live[parent]:
            if any(i in line for i in IGNORE):
                continue
            findings.append(("UNAUTHORIZED", parent, line))
        # a section header with no child lines still counts as drift
        if not live[parent]:
            findings.append(("UNAUTHORIZED", parent, ""))
    return findings


def main():
    total = 0

    for name in DEVICES:
        findings = compare(name)
        if findings is None:
            print(f"[SKIP] {name}: no golden config")
            continue

        problems = []
        for kind, parent, line in findings:
            if kind == "MISSING_BLOCK":
                problems.append(f"MISSING BLOCK  {parent}")
            elif kind == "MISSING":
                problems.append(f"MISSING        {parent} / {line}")
            else:
                problems.append(f"UNAUTHORIZED   {parent} / {line}")

        if not problems:
            print(f"[OK]   {name}: compliant")
            continue

        total += len(problems)
        for problem in problems:
            log(f"{name}: {problem}")

    print(
        f"\n{total} compliance violation(s) - see {LOG_FILE}"
        if total
        else "\nAll devices match their golden config."
    )
    return total


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
