#!/bin/bash
# Deploy a LEGITIMATE change the safe way: re-render golden from host_vars,
# THEN push it to the devices - as one action, so golden and the live network
# can never disagree. Editing host_vars alone is not a deployment: until this
# runs, the golden file still describes the OLD intent and the self-healing
# loop would treat your new change as drift and revert it. Always change
# host_vars, then run this.
#
# Order is deliberate: golden first. If the device push fails midway, golden
# already reflects the new intent, so the next compliance run corrects the
# device TOWARD what you meant, never away from it.

set -e  # stop on first failure - a half-done deploy is worse than none
cd "$HOME/lab/ansible" || exit 1

echo "===== deploy $(date '+%Y-%m-%d %H:%M:%S') ====="

echo "----- 1/2 rendering golden from host_vars -----"
ansible-playbook playbooks/05-golden.yml

echo "----- 2/2 pushing config to devices -----"
ansible-playbook playbooks/site.yml

echo "----- deploy complete: golden and devices now match host_vars -----"
