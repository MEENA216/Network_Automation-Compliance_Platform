# Network Automation & Compliance Platform

A Python and Ansible-based network automation platform with self-healing config compliance, point-in-time rollback, and automated reporting — built on a 6-device Arista cEOS enterprise topology running OSPF, VLANs, and ACLs in containerlab.

## Results

| Metric | Value |
|--------|-------|
| Full-fabric deployment (from blank) | 28.5s vs ~1 hour manual |
| Config drift detection → remediation | < 5 seconds once detected |
| Poll interval (worst-case detection) | 5 minutes |
| Fabric-wide rollback (6 devices) | 9.57s |
| Drift injections in 1-hour run | 15 |
| Auto-resolved | 8 |
| Escalated (OSPF — protected) | 1 |

## Architecture

```
ansible/          # Infrastructure as Code
├── inventory/    # Hosts, group_vars, host_vars
├── playbooks/    # 01-routers, 02-switching, 03-acls, 05-golden, site.yml
├── templates/    # golden.j2 (Jinja2 golden config per device)
└── deploy.sh     # Safe two-path change: regenerate golden → push to devices

python/
├── backup.py           # Netmiko SSH backup — timestamped snapshots per device
├── compliance.py       # Diffs live config against golden; flags MISSING/UNAUTHORIZED
├── remediate.py        # Self-healing: fixes unauthorized lines, escalates OSPF changes
├── rollback.py         # Point-in-time fabric restore using configure session (atomic)
├── inject_drift.py     # Chaos engineer — injects realistic breakages for testing
├── alert_watch.sh      # Live escalation alert (red banner + bell on ESCALATED)
├── scheduled_check.sh  # Cron wrapper: backup + compliance every 5 minutes
├── report_data.py      # Parses logs → incidents, charts, Ansible stats
├── generate_report.py  # Renders HTML compliance report via Jinja2
└── build_timeline.py   # Matplotlib drift/resolve/escalate timeline + MTTR charts
```

## Tech Stack
Python · Ansible · Netmiko · Arista cEOS · containerlab · OSPF · VLANs · ACLs · Jinja2 · Matplotlib · Pandas

## Credentials
Device credentials are managed via environment variables (`DEVICE_PASSWORD`). Ansible inventory uses `ansible-vault` placeholders. Never commit plaintext credentials.

## Future Work
- Maintenance-mode flag to pause self-healing during planned changes
- Event-driven telemetry to replace polling-based detection
