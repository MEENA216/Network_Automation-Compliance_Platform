#!/usr/bin/env python3
"""Build the detect->resolve/escalate timeline + MTTR chart from the run logs."""
import re
from datetime import datetime
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

B = Path.home() / "lab" / "backups"
OUT = Path.home() / "lab" / "reports" / "charts"
OUT.mkdir(parents=True, exist_ok=True)
TS = r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"

def parse(path, pat):
    rows = []
    if not path.exists(): return rows
    for ln in path.read_text().splitlines():
        m = re.search(pat, ln)
        if m:
            rows.append((datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"),
                         m.group(2).strip()))
    return rows

inj = parse(B/"injection.log",  TS + r" \[INJECTED\] (\w+):")
res = parse(B/"remediation.log", TS + r" \[RESOLVED\] (\w+):")
esc = parse(B/"remediation.log", TS + r" \[ESCALATED\] (\w+):")
cln = parse(B/"injection.log",  TS + r" \[CLEANUP\] (\w+):")

# ---- Chart 1: event timeline ----
fig, ax = plt.subplots(figsize=(12, 5))
def scat(rows, marker, color, label):
    if rows:
        ax.scatter([t for t,_ in rows], [d for _,d in rows],
                   marker=marker, s=120, color=color, label=label, zorder=3)
scat(inj, "v", "#d9534f", "Drift injected")
scat(res, "o", "#5cb85c", "Auto-resolved")
scat(esc, "X", "#f0ad4e", "Escalated (protected)")
scat(cln, "s", "#5bc0de", "Operator cleanup")
ax.set_title("Network Drift: Detect → Remediate Timeline")
ax.set_xlabel("Time"); ax.set_ylabel("Device")
ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
ax.grid(True, axis="x", alpha=0.3); ax.legend(loc="upper left")
plt.tight_layout(); plt.savefig(OUT/"drift_timeline.png", dpi=130); plt.close()

# ---- Chart 2: per-device MTTR (inject -> resolve) ----
mttr = {}
used = set()
for it, idev in inj:
    for j,(rt, rdev) in enumerate(res):
        if j in used: continue
        if rdev == idev and rt >= it:
            mttr.setdefault(idev, []).append((rt - it).total_seconds())
            used.add(j); break
if mttr:
    devs = sorted(mttr)
    avg = [sum(v)/len(v) for v in (mttr[d] for d in devs)]
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.bar(devs, avg, color="#5cb85c")
    ax.set_title("Mean Time To Remediation (inject → resolved)")
    ax.set_ylabel("Seconds"); ax.grid(True, axis="y", alpha=0.3)
    plt.tight_layout(); plt.savefig(OUT/"mttr_by_device.png", dpi=130); plt.close()

print(f"injections={len(inj)} resolved={len(res)} escalated={len(esc)} cleanups={len(cln)}")
print(f"charts written to {OUT}")
