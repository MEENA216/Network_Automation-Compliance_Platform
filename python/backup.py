#!/usr/bin/env python3
import os
"""Pull running-config from every lab device and save a timestamped copy."""

from datetime import datetime
from pathlib import Path

from netmiko import ConnectHandler

DEVICES = ["core1", "core2", "dist1", "dist2", "acc1", "acc2"]
BACKUP_DIR = Path.home() / "lab" / "backups"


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


def main():
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    for name in DEVICES:
        try:
            config = fetch_config(name)
        except Exception as exc:
            print(f"[FAIL] {name}: {exc}")
            continue
        path = BACKUP_DIR / f"config_{name}_{stamp}.txt"
        path.write_text(config + "\n")
        print(f"[OK]   {name}: {len(config.splitlines())} lines -> {path.name}")


if __name__ == "__main__":
    main()
