#!/usr/bin/env python3
"""Inject unauthorized config drift onto devices, to exercise the detect/heal loop.

Every injection plants a line the golden config does NOT contain, so the next
compliance run flags it UNAUTHORIZED. Most breakages are FIXABLE - remediate.py
negates them in their parent context. One breakage is deliberately UNFIXABLE (a
rogue OSPF network under router ospf, which remediate.py refuses to touch to
avoid tearing down adjacencies) so the ESCALATE path fires visibly in the data.

Usage:
  python3 inject_drift.py            # pick a random FIXABLE breakage
  python3 inject_drift.py --menu     # choose interactively
  python3 inject_drift.py --random   # random across ALL, incl. the unfixable one
  python3 inject_drift.py --id N     # inject a specific breakage by number
Logs every injection to ~/lab/backups/injection.log so the report can mark
exactly when each drift was introduced.
"""

import argparse
import random
import sys
from datetime import datetime
from pathlib import Path

from netmiko import ConnectHandler

LOG_FILE = Path.home() / "lab" / "backups" / "injection.log"
LAST_UNFIXABLE = Path.home() / "lab" / "backups" / ".last_unfixable"


def cleanup_previous():
    """Operator-clears the prior UNFIXABLE injection before planting the next.

    The escalate story is: automation detects the rogue OSPF line, refuses to
    touch it (protected), and escalates to a human. This function IS that human
    - it removes the line the automation wouldn't. So the PROTECTED guard in
    remediate.py (which restrains AUTOMATED action) correctly does not apply.
    Without this, the escalated drift would sit forever and pollute the baseline.
    """
    if not LAST_UNFIXABLE.exists():
        return
    parts = LAST_UNFIXABLE.read_text().strip().split("|")
    if len(parts) != 3:
        LAST_UNFIXABLE.unlink()
        return
    device, parent, line = parts
    d = {
        "device_type": "arista_eos",
        "host": f"clab-enterprise-{device}",
        "username": "admin", "password": os.environ.get("DEVICE_PASSWORD", "admin"), "secret": os.environ.get("DEVICE_PASSWORD", "admin"),
    }
    try:
        conn = ConnectHandler(**d)
        conn.enable()
        conn.send_config_set([parent, f"no {line}"])
        conn.send_command("write memory")
        conn.disconnect()
        log(f"[CLEANUP] {device}: operator removed escalated {parent} / {line}")
    except Exception as exc:
        log(f"[CLEANUP-FAILED] {device}: {parent} / {line} -> {exc}")
    LAST_UNFIXABLE.unlink()

# id: (device, parent, line-to-plant, fixable?, human description)
BREAKAGES = [
    ("acc1", "ip access-list HR_IN",
     "5 permit ip 192.168.10.0/24 192.168.20.0/24", True,
     "rogue permit line in HR_IN ACL"),
    ("acc1", "ip access-list ENG_IN",
     "5 permit ip 192.168.20.0/24 192.168.99.0/24", True,
     "rogue permit line in ENG_IN ACL"),
    ("acc2", "vlan 99", "name ROGUE_VLAN", True,
     "unauthorized VLAN 99"),
    ("dist1", "interface Ethernet1", "description UNAUTHORIZED_CHANGE", True,
     "stray description on Ethernet1"),
    ("dist2", "interface Ethernet1", "description UNAUTHORIZED_CHANGE", True,
     "stray description on Ethernet1"),
    ("core2", "vlan 88", "name ANOTHER_ROGUE", True,
     "unauthorized VLAN 88"),
    # --- deliberately UNFIXABLE: remediate.py won't 'no' under router ospf ---
    ("core1", "router ospf 1", "network 10.99.99.0/30 area 0.0.0.0", False,
     "rogue OSPF network (protected parent -> ESCALATE)"),
]


def log(message):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} {message}"
    print(line)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a") as fh:
        fh.write(line + "\n")


def inject(idx):
    device, parent, line, fixable, desc = BREAKAGES[idx]
    d = {
        "device_type": "arista_eos",
        "host": f"clab-enterprise-{device}",
        "username": "admin",
        "password": os.environ.get("DEVICE_PASSWORD", "admin"),
        "secret": os.environ.get("DEVICE_PASSWORD", "admin"),
    }
    conn = ConnectHandler(**d)
    conn.enable()
    conn.send_config_set([parent, line])
    conn.disconnect()
    tag = "FIXABLE" if fixable else "UNFIXABLE"
    if not fixable:
        LAST_UNFIXABLE.write_text(f"{device}|{parent}|{line}")
    log(f"[INJECTED] {device}: {tag} {parent} / {line}  ({desc})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--menu", action="store_true", help="choose interactively")
    ap.add_argument("--random", action="store_true",
                    help="random across ALL breakages incl. unfixable")
    ap.add_argument("--id", type=int, help="inject a specific breakage id")
    ap.add_argument("--scheduled", action="store_true",
                    help="cron mode: clean up prior unfixable, then inject on rotation")
    args = ap.parse_args()

    if args.scheduled:
        cleanup_previous()  # operator clears whatever automation escalated last run
        counter_file = Path.home() / "lab" / "backups" / ".inject_counter"
        n = int(counter_file.read_text()) if counter_file.exists() else 0
        unfix = next(i for i, b in enumerate(BREAKAGES) if not b[3])
        fixable = [i for i, b in enumerate(BREAKAGES) if b[3]]
        seen = set(); ordered = []
        for i in fixable:
            if BREAKAGES[i][0] not in seen:
                ordered.append(i); seen.add(BREAKAGES[i][0])
        pool = ordered + ordered
        plan = (pool[:3] + [unfix] + pool[3:6])[:7]
        if n >= len(plan):
            print("scheduled run complete - all 7 injections done")
            return
        counter_file.write_text(str(n + 1))
        inject(plan[n])
        return

    if args.id is not None:
        if not 0 <= args.id < len(BREAKAGES):
            sys.exit(f"id must be 0..{len(BREAKAGES)-1}")
        inject(args.id)
        return

    if args.menu:
        for i, (dev, parent, line, fixable, desc) in enumerate(BREAKAGES):
            tag = "fixable" if fixable else "UNFIXABLE"
            print(f"  {i}: [{tag:9}] {dev:6} {desc}")
        choice = input("inject which? ")
        inject(int(choice))
        return

    # default: random FIXABLE only; --random opens it to everything
    pool = range(len(BREAKAGES)) if args.random else \
        [i for i, b in enumerate(BREAKAGES) if b[3]]
    inject(random.choice(list(pool)))


if __name__ == "__main__":
    main()
