#!/usr/bin/env python3
"""Assemble the HTML compliance report from collected data and charts."""

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

import pandas as pd

import report_data
from jinja2 import Environment, FileSystemLoader

HOME = Path.home()
PY_DIR = HOME / "lab" / "python"
REPORT_DIR = HOME / "lab" / "reports"

ROLES = {
    "core1": "Core router", "core2": "Core router",
    "dist1": "Distribution router", "dist2": "Distribution router",
    "acc1": "Access switch", "acc2": "Access switch",
}
MANUAL_MINUTES = 60.0         # ~1 h estimated manual build time
AUTOMATED_SECONDS = 29.453


def main():
    # refresh data and charts first
    subprocess.run(["python3", str(PY_DIR / "report_data.py")], check=True)

    stats = json.loads((REPORT_DIR / "last_run.json").read_text())["stats"]
    events = pd.read_csv(REPORT_DIR / "events.csv")
    events["time"] = pd.to_datetime(events["time"])
    inc = pd.read_csv(REPORT_DIR / "incidents.csv")
    # blank resolved cells (escalated / open) come in as NaN -> show empty string
    inc = inc.where(pd.notna(inc), "")
    incidents = inc.to_dict("records")

    pattern = re.compile(r"config_(\w+)_(\d{4}-\d{2}-\d{2})_(\d{6})\.txt")
    snaps = {}
    for path in (HOME / "lab" / "backups").glob("config_*.txt"):
        m = pattern.match(path.name)
        if m:
            device, date, clock = m.groups()
            stamp = datetime.strptime(f"{date} {clock}", "%Y-%m-%d %H%M%S")
            entry = snaps.setdefault(device, {"count": 0, "latest": stamp})
            entry["count"] += 1
            entry["latest"] = max(entry["latest"], stamp)

    # Present state comes from cron.log, not compliance.log. compliance.log is
    # an event log - it is only written to when something is wrong, so its most
    # recent entry stays "current" forever once resolved. cron.log records every
    # scheduled run, clean ones included, so it can tell us about right now.
    run = report_data.latest_run_state()
    open_devices = {name for name in ROLES if name not in run["compliant"]}
    last_check = (run["time"].strftime("%Y-%m-%d %H:%M:%S")
                  if run["time"] else "never")

    devices = []
    for name, role in ROLES.items():
        s = stats.get(name, {})
        snap = snaps.get(name, {"count": 0, "latest": None})
        devices.append({
            "name": name, "role": role,
            "ok": s.get("ok", 0), "changed": s.get("changed", 0),
            "failed": s.get("failures", 0) + s.get("unreachable", 0),
            "compliant": name not in open_devices,
            "snapshots": snap["count"],
            "last_backup": snap["latest"].strftime("%Y-%m-%d %H:%M:%S")
                           if snap["latest"] else "never",
        })

    genuine = events[events["status"] == "genuine"]
    env = Environment(loader=FileSystemLoader(PY_DIR))
    html = env.get_template("report_template.html").render(
        generated=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        device_count=len(devices),
        failures=sum(d["failed"] for d in devices),
        open_violations=len(open_devices),
        last_check=last_check,
        snapshot_count=sum(d["snapshots"] for d in devices),
        speedup=int(MANUAL_MINUTES * 60 / AUTOMATED_SECONDS),
        manual_minutes=MANUAL_MINUTES,
        automated_seconds=AUTOMATED_SECONDS,
        devices=devices,
        events=events.assign(
            time=events["time"].dt.strftime("%Y-%m-%d %H:%M:%S")
        ).to_dict("records"),
        incidents=incidents,
        genuine_count=len(genuine),
        fp_count=len(events) - len(genuine),
    )

    out = REPORT_DIR / "compliance_report.html"
    out.write_text(html)
    print(f"\nReport written to {out}  ({len(html)} bytes)")


if __name__ == "__main__":
    main()
