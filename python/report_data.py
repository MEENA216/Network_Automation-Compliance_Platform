#!/usr/bin/env python3
"""Collect Phase 4/5 artefacts into a dataset and render report charts."""

import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

HOME = Path.home()
BACKUP_DIR = HOME / "lab" / "backups"
REPORT_DIR = HOME / "lab" / "reports"
CHART_DIR = REPORT_DIR / "charts"
RUN_JSON = REPORT_DIR / "last_run.json"

DEVICES = ["core1", "core2", "dist1", "dist2", "acc1", "acc2"]

# Tooling defects from the first compliance run, since fixed:
#   max-lsa 12000            - cEOS default, never configured by us
#   switchport mode access   - cEOS does not display it (access is default)
# Kept in the report for transparency, excluded from the drift chart.
FALSE_POSITIVES = ["max-lsa", "switchport mode access"]
MANUAL_MINUTES = 60.0         # ~1 h estimated manual build time
AUTOMATED_SECONDS = 29.453    # measured rebuild from blank devices


def ansible_stats():
    if not RUN_JSON.exists():
        return {}
    return json.loads(RUN_JSON.read_text()).get("stats", {})


def backup_index():
    """{device: {'count': n, 'latest': datetime}}"""
    pattern = re.compile(r"config_(\w+)_(\d{4}-\d{2}-\d{2})_(\d{6})\.txt")
    seen = defaultdict(list)
    for path in BACKUP_DIR.glob("config_*.txt"):
        match = pattern.match(path.name)
        if match:
            device, date, clock = match.groups()
            seen[device].append(datetime.strptime(f"{date} {clock}", "%Y-%m-%d %H%M%S"))
    return {d: {"count": len(v), "latest": max(v)} for d, v in seen.items()}


def parse_compliance():
    """compliance.log: '<ts> <device>: <TYPE> <detail>'"""
    path = BACKUP_DIR / "compliance.log"
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            m = re.match(r"([\d-]+ [\d:]+)\s+(\w+):\s+(\w+)\s+(.*)", line)
            if m:
                stamp, device, kind, detail = m.groups()
                rows.append({
                    "time": datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S"),
                    "device": device, "source": "compliance",
                    "kind": kind, "detail": detail.strip(),
                })
    return rows


def parse_remediation():
    """remediation.log: '<ts> [RESOLVED|ESCALATED|FAILED] <device>: <KIND> <parent> / <line>'
    Returns list of {time, device, outcome, detail}."""
    path = BACKUP_DIR / "remediation.log"
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            m = re.match(r"([\d-]+ [\d:]+) \[(\w+)\] (\w+): \w+ (.*)", line)
            if m:
                stamp, outcome, device, detail = m.groups()
                rows.append({
                    "time": datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S"),
                    "device": device, "outcome": outcome,
                    "detail": detail.strip(),
                })
    return rows


def parse_cleanup():
    """injection.log: '<ts> [CLEANUP] <device>: operator removed escalated <detail>'
    The true end of an ESCALATED incident - remediation.log only records the
    automated escalation-to-operator moment (seconds after detection), not
    when a human actually cleared the config. Returns {time, device, detail}."""
    path = BACKUP_DIR / "injection.log"
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            m = re.match(r"([\d-]+ [\d:]+) \[CLEANUP\] (\w+): operator removed escalated (.*)", line)
            if m:
                stamp, device, detail = m.groups()
                rows.append({
                    "time": datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S"),
                    "device": device, "detail": detail.strip(),
                })
    return rows


def build_incidents():
    """Pair each drift DETECTION with its RESOLUTION into one row per cycle.

    compliance.log re-logs a drift every poll while it persists, so we collapse
    a run of consecutive same-device+detail detections into ONE incident whose
    'detected' time is the first sighting. We then find the earliest RESOLVED /
    ESCALATED in remediation.log for that device+detail at or after detection.
    A fresh injection of the same drift later (after a gap in detections) starts
    a NEW incident with its own timestamps. Returns a DataFrame:
    device, detail, detected, resolved, outcome.
    """
    dets = [r for r in parse_compliance()
            if not any(f in r["detail"] for f in FALSE_POSITIVES)]
    dets.sort(key=lambda r: r["time"])
    rems = parse_remediation()
    rems.sort(key=lambda r: r["time"])

    # collapse consecutive detections of the same (device, detail) into episodes
    episodes = []
    for r in dets:
        key = (r["device"], r["detail"])
        prev = episodes[-1] if episodes else None
        # continue the same episode if it's the same drift AND this detection is
        # NOT after that episode's resolution (a later detection past the resolve
        # time means the drift was re-injected -> new episode)
        same = (prev and prev["key"] == key
                and (prev.get("resolved") is None or r["time"] <= prev["resolved"]))
        if same:
            prev["last"] = r["time"]
        else:
            episodes.append({"key": key, "device": r["device"],
                             "detail": r["detail"], "detected": r["time"],
                             "last": r["time"], "resolved": None, "outcome": None})
            # first sighting of this episode: bind the earliest resolution/escalation
            # at or after the detection time
            for rem in rems:
                # ESCALATED lines append explanatory text after the drift
                # detail (" - protected parent, needs operator"), so match on
                # prefix rather than exact equality or escalations never bind.
                if (rem["device"] == r["device"]
                        and rem["detail"].startswith(r["detail"])
                        and rem["time"] >= r["time"]):
                    episodes[-1]["resolved"] = rem["time"]
                    episodes[-1]["outcome"] = rem["outcome"]
                    break

    cleanups = parse_cleanup()

    rows = []
    for e in episodes:
        resolved = e.get("resolved")
        outcome = e.get("outcome", "OPEN")
        if outcome == "ESCALATED":
            # remediation.log's ESCALATED timestamp is when the automation
            # flagged the drift to a human, not when the human actually fixed
            # it - swap in the real operator cleanup time if we have one.
            for c in cleanups:
                if (c["device"] == e["device"] and c["detail"] == e["detail"]
                        and c["time"] >= e["detected"]):
                    resolved = c["time"]
                    break
        rows.append({
            "device": e["device"],
            "detail": e["detail"],
            "detected": e["detected"],
            "resolved": resolved,
            "outcome": outcome,
        })
    return pd.DataFrame(rows)


def parse_drift():
    """drift.log: '<ts> DRIFT <device>: <detail>'"""
    path = BACKUP_DIR / "drift.log"
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            m = re.match(r"([\d-]+ [\d:]+)\s+DRIFT\s+(\w+):\s+(.*)", line)
            if m:
                stamp, device, detail = m.groups()
                rows.append({
                    "time": datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S"),
                    "device": device, "source": "drift",
                    "kind": "DRIFT", "detail": detail.strip(),
                })
    return rows


def chart_success(stats):
    devices = [d for d in DEVICES if d in stats]
    ok = [stats[d]["ok"] for d in devices]
    changed = [stats[d]["changed"] for d in devices]
    failed = [stats[d]["failures"] + stats[d]["unreachable"] for d in devices]

    fig, ax = plt.subplots(figsize=(8, 4.5))
    ax.bar(devices, ok, label="ok", color="#4c72b0")
    ax.bar(devices, changed, bottom=ok, label="changed", color="#dd8452")
    ax.bar(devices, failed, bottom=[o + c for o, c in zip(ok, changed)],
           label="failed", color="#c44e52")
    ax.set_title("Ansible task results per device (site.yml)")
    ax.set_ylabel("tasks")
    ax.legend()
    fig.tight_layout()
    fig.savefig(CHART_DIR / "success_rate.png", dpi=120)
    plt.close(fig)


def chart_drift(events):
    fig, ax = plt.subplots(figsize=(8, 4.5))
    if events.empty:
        ax.text(0.5, 0.5, "No drift events recorded", ha="center", va="center")
        ax.set_axis_off()
    else:
        series = events.set_index("time").resample("1h").size()
        ax.bar(series.index, series.values, width=0.03, color="#c44e52")
        ax.set_title("Config drift / compliance violations over time")
        ax.set_ylabel("events per hour")
        fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(CHART_DIR / "drift_over_time.png", dpi=120)
    plt.close(fig)


def chart_time_saved():
    automated_minutes = AUTOMATED_SECONDS / 60
    fig, ax = plt.subplots(figsize=(6, 4.5))
    bars = ax.bar(["Manual\n(Phases 2-3)", "Ansible\n(site.yml)"],
                  [MANUAL_MINUTES, automated_minutes],
                  color=["#c44e52", "#55a868"])
    ax.set_yscale("log")
    ax.set_ylabel("minutes (log scale)")
    ax.set_title("Time to configure 6 devices")
    for bar, value in zip(bars, [MANUAL_MINUTES, automated_minutes]):
        ax.text(bar.get_x() + bar.get_width() / 2, value,
                f"{value:.2f} min", ha="center", va="bottom")
    fig.tight_layout()
    fig.savefig(CHART_DIR / "time_saved.png", dpi=120)
    plt.close(fig)


CRON_LOG = BACKUP_DIR / "cron.log"
RUN_HEADER = re.compile(r"^=+\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s*=+$")
VERDICT = re.compile(r"^\s*\[.*?\]\s+(\w+):\s+compliant\s*$")


def latest_run_state():
    """Present compliance state, taken from the last completed run in cron.log.

    compliance.log is an EVENT log: it is only appended to when something is
    wrong, so its newest entry is not the current state of the network. cron.log
    records every scheduled run including clean ones, so it is the correct
    source for 'right now'. A device counts as compliant only if it positively
    reported so in the most recent run - silence is not compliance.

    Returns {'time': datetime|None, 'compliant': set(), 'runs': int}
    """
    if not CRON_LOG.exists():
        return {"time": None, "compliant": set(), "runs": 0}

    blocks = []
    for line in CRON_LOG.read_text(errors="replace").splitlines():
        header = RUN_HEADER.match(line.strip())
        if header:
            blocks.append({
                "time": datetime.strptime(header.group(1), "%Y-%m-%d %H:%M:%S"),
                "compliant": set(),
                "verdicts": 0,
            })
        elif blocks:
            verdict = VERDICT.match(line)
            if verdict:
                blocks[-1]["compliant"].add(verdict.group(1))
                blocks[-1]["verdicts"] += 1

    # walk backwards to the newest block that actually recorded verdicts, so a
    # run caught mid-flight by cron does not blank out the whole report
    for block in reversed(blocks):
        if block["verdicts"]:
            return {"time": block["time"],
                    "compliant": block["compliant"],
                    "runs": len(blocks)}
    return {"time": None, "compliant": set(), "runs": len(blocks)}


def main():
    CHART_DIR.mkdir(parents=True, exist_ok=True)

    stats = ansible_stats()
    backups = backup_index()
    events = pd.DataFrame(parse_compliance() + parse_drift())
    if not events.empty:
        events["status"] = [
            "false positive" if any(f in d for f in FALSE_POSITIVES) else "genuine"
            for d in events["detail"]
        ]
        events = events.sort_values("time").reset_index(drop=True)
    genuine = events[events["status"] == "genuine"] if not events.empty else events

    print(f"Ansible stats:     {len(stats)} devices, "
          f"{sum(s['failures'] + s['unreachable'] for s in stats.values())} failures")
    print(f"Backup snapshots:  {sum(b['count'] for b in backups.values())} files "
          f"across {len(backups)} devices")
    print(f"Recorded events:   {len(events)}")
    if not events.empty:
        print(events[["time", "device", "source", "kind", "status"]].to_string(index=False))
        print(f"\n  genuine: {len(genuine)}   false positive: {len(events) - len(genuine)}")

    chart_success(stats)
    chart_drift(genuine)
    events.to_csv(REPORT_DIR / "events.csv", index=False)
    incidents = build_incidents()
    incidents.to_csv(REPORT_DIR / "incidents.csv", index=False)
    print(f"Incidents (detect->resolve): {len(incidents)}")
    if not incidents.empty:
        print(incidents.to_string(index=False))
    chart_time_saved()
    print(f"\nCharts written to {CHART_DIR}")


if __name__ == "__main__":
    main()
