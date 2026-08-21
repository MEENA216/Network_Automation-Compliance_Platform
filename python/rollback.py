#!/usr/bin/env python3
"""Roll a device (or the whole fabric) back to a saved snapshot."""

import argparse
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from time import perf_counter

from netmiko import ConnectHandler

DEVICES = ["core1", "core2", "dist1", "dist2", "acc1", "acc2"]
BACKUP_DIR = Path.home() / "lab" / "backups"
LOG = BACKUP_DIR / "rollback.log"
MIN_LINES = 20
STAMP_RE = re.compile(r"_(\d{4}-\d{2}-\d{2}_\d{6})\.txt$")


def log(tag, name, msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{tag}] {name}: {msg}"
    with LOG.open("a") as fh:
        fh.write(line + "\n")
    print(line)


def strip(lines):
    """Drop comments, blanks and the trailing 'end' - EOS ignores them anyway."""
    return [l.rstrip() for l in lines
            if l.strip() and not l.lstrip().startswith("!") and l.strip() != "end"]


def snapshots(name):
    found = []
    for p in BACKUP_DIR.glob(f"config_{name}_*.txt"):
        m = STAMP_RE.search(p.name)
        if m:
            found.append((datetime.strptime(m.group(1), "%Y-%m-%d_%H%M%S"), p))
    return sorted(found)


def pick(name, at=None):
    snaps = snapshots(name)
    if not snaps:
        raise FileNotFoundError(f"no snapshots for {name}")
    if at is None:
        return snaps[-1]
    cutoff = datetime.strptime(at, "%Y-%m-%d_%H%M%S")
    older = [s for s in snaps if s[0] <= cutoff]
    if not older:
        raise FileNotFoundError(f"no {name} snapshot at or before {at}")
    return older[-1]


def validate(name, path):
    """Refuse to push anything that isn't recognisably this device's config."""
    text = path.read_text()
    body = strip(text.splitlines())
    if f"hostname {name}" not in text:
        raise ValueError(f"{path.name}: no 'hostname {name}' - refusing to push")
    if len(body) < MIN_LINES:
        raise ValueError(f"{path.name}: only {len(body)} lines - refusing to push")
    return body


def rollback(name, at=None, dry_run=False):
    stamp, path = pick(name, at)
    body = validate(name, path)
    session = f"rb_{datetime.now():%H%M%S}"
    dev = {"device_type": "arista_eos", "host": f"clab-enterprise-{name}",
           "username": "admin", "password": "admin", "secret": "admin"}

    t0 = perf_counter()
    with ConnectHandler(**dev) as conn:
        conn.enable()
        # staged in a session: nothing touches running-config until commit
        conn.send_config_set(["rollback clean-config"] + body,
                             config_mode_command=f"configure session {session}",
                             exit_config_mode=False, cmd_verify=False)
        diffs = conn.send_command_timing("show session-config diffs")

        if dry_run:
            conn.send_command_timing("abort")
            log("DRYRUN", name, f"{path.name} staged then aborted "
                                f"({len(body)} lines, {len(diffs.splitlines())} diff lines)")
            return diffs

        conn.send_command_timing("commit")
        running = conn.send_command("show running-config")

    elapsed = perf_counter() - t0
    want, got = set(body), set(strip(running.splitlines()))
    missing, extra = want - got, got - want

    if not missing and not extra:
        log("OK", name, f"restored to {stamp:%Y-%m-%d %H:%M:%S} in {elapsed:.2f}s")
    else:
        log("PARTIAL", name, f"restored to {stamp:%Y-%m-%d %H:%M:%S} in {elapsed:.2f}s "
                             f"- {len(missing)} missing, {len(extra)} extra")
        for l in sorted(missing)[:5]:
            print(f"   missing: {l}")
        for l in sorted(extra)[:5]:
            print(f"   extra:   {l}")
    return elapsed


def main():
    ap = argparse.ArgumentParser(description="Roll devices back to a saved snapshot.")
    ap.add_argument("device", help="device name, or 'all'")
    ap.add_argument("--at", help="restore newest snapshot at or before YYYY-MM-DD_HHMMSS")
    ap.add_argument("--dry-run", action="store_true", help="stage and show diffs, then abort")
    ap.add_argument("--list", action="store_true", help="list snapshots and exit")
    args = ap.parse_args()

    targets = DEVICES if args.device == "all" else [args.device]
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    if args.list:
        for name in targets:
            snaps = snapshots(name)
            print(f"\n{name}: {len(snaps)} snapshots")
            for stamp, p in snaps[-5:]:
                print(f"   {stamp:%Y-%m-%d %H:%M:%S}  {p.name}")
        return

    t0 = perf_counter()
    if len(targets) == 1:
        try:
            out = rollback(targets[0], args.at, args.dry_run)
            if args.dry_run:
                print(out)
        except Exception as exc:
            log("FAIL", targets[0], str(exc))
    else:
        with ThreadPoolExecutor(max_workers=len(targets)) as pool:
            futures = {pool.submit(rollback, n, args.at, args.dry_run): n for n in targets}
            for fut, name in futures.items():
                try:
                    fut.result()
                except Exception as exc:
                    log("FAIL", name, str(exc))
        print(f"\nfabric-wide rollback: {perf_counter() - t0:.2f}s")


if __name__ == "__main__":
    main()


