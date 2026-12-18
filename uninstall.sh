#!/usr/bin/env bash
set -euo pipefail
if [[ -f /opt/ServerCore/app/.servercore-instance ]]; then
    exec /usr/bin/python3 -B /opt/ServerCore/app/upgrade.py --uninstall
fi
exec /usr/bin/python3 -B /opt/servercore/upgrade.py --uninstall
