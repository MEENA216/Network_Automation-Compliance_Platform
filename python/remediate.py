#!/usr/bin/env python3
"""Auto-correct drift by pushing each device back to its golden config.

Reads drift from compliance.compare() - the SAME comparison the reporting
path uses, so detection and correction never disagree. Golden is the source
of truth. Repairs are line-level, not section-level: an unauthorized extra
line is negated in its parent context; a missing line is re-added from golden.
Writes a timestamped RESOLVED / FAILED / ESCALATED event per action so the
report can pair detected-at with resolved-at.
"""

from datetime import datetime
from pathlib import Path

from netmiko import ConnectHandler

from compliance import compare, GOLDEN_DIR, parse_blocks

LOG_FILE = Path.home() / "lab" / "backups" / "remediation.log"
ATTEMPTS_FILE = Path.home() / "lab" / "backups" / ".remediation_attempts"
MAX_ATTEMPTS = 1

# never send "no ..." inside these parents - dropping a line here can tear
# down routing. They get the additive path (re-add missing) but never negation.
PROTECTED_PARENTS = ("router ospf",)


def log(message):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} {message}"
    print(line)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a") as fh:
        fh.write(line + "\n")


ESCALATED_FILE = Path.home() / "lab" / "backups" / ".remediation_escalated"


def load_escalated():
    if ESCALATED_FILE.exists():
        return set(l for l in ESCALATED_FILE.read_text().splitlines() if l)
    return set()


def save_escalated(keys):
    ESCALATED_FILE.write_text("".join(k + "\n" for k in keys))


def load_attempts():
    counts = {}
    if ATTEMPTS_FILE.exists():
        for row in ATTEMPTS_FILE.read_text().splitlines():
            if "\t" in row:
                key, n = row.rsplit("\t", 1)
                counts[key] = int(n)
    return counts


def save_attempts(counts):
    ATTEMPTS_FILE.write_text(
        "".join(f"{k}\t{v}\n" for k, v in counts.items())
    )


def connect(name):
    device = {
        "device_type": "arista_eos",
        "host": f"clab-enterprise-{name}",
        "username": "admin",
        "password": os.environ.get("DEVICE_PASSWORD", "admin"),
        "secret": os.environ.get("DEVICE_PASSWORD", "admin"),
    }
    conn = ConnectHandler(**device)
    conn.enable()
    return conn


def golden_parents(name):
    """Set of parent section headers in the golden config for a device."""
    gf = GOLDEN_DIR / f"{name}.cfg"
    if not gf.exists():
        return set()
    return set(parse_blocks(gf.read_text()).keys())


def build_commands(name, findings, escalated):
    """Turn findings into (config_set, human_label) pairs, honoring guards."""
    actions = []
    for kind, parent, line in findings:
        protected = any(parent.startswith(p) for p in PROTECTED_PARENTS)

        if kind == "UNAUTHORIZED":
            # A rogue VLAN section: whichever line was flagged (its name, or the
            # bare header), delete the WHOLE vlan in one command so it clears in
            # a single cycle instead of leaving an empty "vlan N" for the next
            # pass. Only for vlan parents not present in golden.
            if parent.startswith("vlan ") and parent not in golden_parents(name):
                actions.append((kind, parent, line, [f"no {parent}"]))
                continue
            if protected:
                # cannot safely auto-negate under a protected parent (e.g. OSPF
                # -> risks tearing down adjacencies). This is unremediatable by
                # automation, so escalate to a human immediately. Log ESCALATED
                # once (guarded) so the report + live watcher both see it.
                key = f"{name}|{parent}|{line}|ESCALATED"
                if key not in escalated:
                    log(f"[ESCALATED] {name}: {kind} {parent} / {line} "
                        f"- protected parent, needs operator")
                    escalated.add(key); save_escalated(escalated)
                continue
            if line:
                # unauthorized line inside a section -> enter it, negate the line
                cmds = [parent, f"no {line}"] if parent else [f"no {line}"]
            else:
                # bare unauthorized parent (whole rogue section, e.g. "vlan 99")
                # -> delete the entire section with a single "no <parent>"
                cmds = [f"no {parent}"]
            actions.append((kind, parent, line, cmds))

        elif kind == "MISSING":
            cmds = [parent, line] if parent else [line]
            actions.append((kind, parent, line, cmds))

        elif kind == "MISSING_BLOCK":
            golden_file = GOLDEN_DIR / f"{name}.cfg"
            block = parse_blocks(golden_file.read_text()).get(parent, [])
            cmds = [parent] + list(block)
            actions.append((kind, parent, line, cmds))
    return actions


def main():
    counts = load_attempts()
    escalated = load_escalated()
    any_action = False

    for name in ("core1", "core2", "dist1", "dist2", "acc1", "acc2"):
        findings = compare(name)
        if not findings:
            continue

        actions = build_commands(name, findings, escalated)
        if not actions:
            continue

        conn = None
        for kind, parent, line, cmds in actions:
            key = f"{name}|{parent}|{line}|{kind}"
            if counts.get(key, 0) >= MAX_ATTEMPTS:
                # already at the attempt ceiling -> escalate, but log it only
                # on the transition so repeat cron passes don't spam the log.
                if key not in escalated:
                    log(f"[ESCALATED] {name}: {kind} {parent} / {line} "
                        f"- cannot auto-remediate (protected), needs operator")
                    escalated.add(key)
                    save_escalated(escalated)
                continue

            counts[key] = counts.get(key, 0) + 1
            any_action = True
            try:
                if conn is None:
                    conn = connect(name)
                conn.send_config_set(cmds)
                counts.pop(key, None)  # fix stuck -> reset
                escalated.discard(key); save_escalated(escalated)
                log(f"[RESOLVED] {name}: {kind} {parent} / {line}")
            except Exception as exc:
                log(f"[FAILED] {name}: {kind} {parent} / {line} -> {exc}")

        if conn is not None:
            try:
                conn.send_command("write memory")
            except Exception:
                pass
            conn.disconnect()

    save_attempts(counts)
    if not any_action:
        log("[OK] no drift to remediate")


if __name__ == "__main__":
    main()
