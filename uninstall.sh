#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="/opt/servercore"
STATE_DIR="/var/lib/servercore"
WEBROOT="/var/www/servercore-acme"

if [[ ${EUID} -ne 0 ]]; then
    echo "Run as root: sudo servercore-uninstall" >&2
    exit 1
fi

cat <<'NOTICE'
WARNING: This permanently removes ServerCore from this server:
- the ServerCore web application and terminal menu
- ServerCore runtime configuration, Telegram settings and saved login password
- ServerCore systemd services and timers
- ServerCore Apache virtual-host configuration and ACME webroot
- TLS certificates whose Certbot lineage is owned by ServerCore
- ServerCore tagged firewall rules (panel, ACME and installer-added SSH safety rule)

Apache, Python, Git, Certbot and unrelated websites/certificates are NOT removed.
NOTICE

read -r -p 'To confirm complete removal, type DELETE SERVERCORE: ' confirmation
[[ "$confirmation" == "DELETE SERVERCORE" ]] || { echo "Cancelled. Nothing was removed."; exit 0; }

# Determine only the certificate lineages created by ServerCore.
mapfile -t CERT_NAMES < <(python3 - "$STATE_DIR/admin-state.json" <<'PY'
import hashlib, json, sys
try:
    data = json.load(open(sys.argv[1]))
except Exception:
    data = {}
hosts = set()
current = data.get("current", {})
if isinstance(current, dict) and isinstance(current.get("domain"), str):
    hosts.add(current["domain"])
for key in ("acme", "issued"):
    values = data.get(key, [])
    if isinstance(values, list):
        hosts.update(x for x in values if isinstance(x, str))
for host in sorted(hosts):
    print("servercore-" + hashlib.sha256(host.encode()).hexdigest()[:20])
PY
)

for unit in servercore.service servercore-admin.socket servercore-admin@.service servercore-admin-expire.service servercore-admin-expire.timer servercore-certbot-renew.service servercore-certbot-renew.timer; do
    systemctl disable --now "$unit" >/dev/null 2>&1 || true
done

if command -v a2dissite >/dev/null 2>&1; then
    a2dissite servercore-panel.conf >/dev/null 2>&1 || true
    a2dissite servercore-acme.conf >/dev/null 2>&1 || true
fi
rm -f /etc/apache2/sites-enabled/servercore-panel.conf /etc/apache2/sites-enabled/servercore-acme.conf
rm -f /etc/apache2/sites-available/servercore-panel.conf /etc/apache2/sites-available/servercore-acme.conf
if command -v apache2ctl >/dev/null 2>&1 && apache2ctl configtest >/dev/null 2>&1; then
    systemctl reload apache2 >/dev/null 2>&1 || true
else
    echo "Warning: Apache configuration test failed; ServerCore site files were removed but Apache was not reloaded."
fi

if command -v certbot >/dev/null 2>&1; then
    for cert_name in "${CERT_NAMES[@]:-}"; do
        [[ "$cert_name" == servercore-* ]] || continue
        certbot delete --cert-name "$cert_name" --non-interactive --quiet >/dev/null 2>&1 || \
            echo "Warning: Could not remove certificate lineage $cert_name automatically."
    done
fi
rm -f /etc/letsencrypt/renewal-hooks/deploy/servercore-reload-apache

if command -v ufw >/dev/null 2>&1; then
    # Delete tagged rules directly as well, so rules are removed even if UFW is inactive.
    ufw --force delete allow 80/tcp comment 'ServerCore ACME' >/dev/null 2>&1 || true
    PANEL_PORT="$(python3 - "$STATE_DIR/admin-state.json" <<'PYPORT'
import json, sys
try:
    print(int(json.load(open(sys.argv[1]))["current"]["port"]))
except Exception:
    pass
PYPORT
)"
    if [[ "$PANEL_PORT" =~ ^[0-9]+$ ]]; then
        ufw --force delete allow "${PANEL_PORT}/tcp" comment 'ServerCore panel' >/dev/null 2>&1 || true
    fi
    SSH_PORT="$(sshd -T 2>/dev/null | awk '$1 == "port" {print $2; exit}')"
    [[ "$SSH_PORT" =~ ^[0-9]+$ ]] || SSH_PORT=22
    ufw --force delete allow "${SSH_PORT}/tcp" comment 'ServerCore SSH safety' >/dev/null 2>&1 || true
    if ufw status 2>/dev/null | grep -q '^Status: active'; then
        mapfile -t rule_ids < <(ufw status numbered 2>/dev/null | sed -nE '/# ServerCore (ACME|panel|SSH safety)$/s/^\[ *([0-9]+)\].*/\1/p' | sort -rn)
        for rule_id in "${rule_ids[@]:-}"; do
            [[ -n "$rule_id" ]] && ufw --force delete "$rule_id" >/dev/null 2>&1 || true
        done
    fi
fi

for unit in servercore.service servercore-admin.socket servercore-admin@.service servercore-admin-expire.service servercore-admin-expire.timer servercore-certbot-renew.service servercore-certbot-renew.timer; do
    rm -f "/etc/systemd/system/$unit"
done
rm -f /usr/local/bin/ServerCore /usr/local/bin/servercore /usr/local/sbin/servercore-uninstall
rm -f /run/servercore-admin.sock /run/lock/servercore-admin.lock
rm -rf "$APP_DIR" "$STATE_DIR" "$WEBROOT"
if id servercore >/dev/null 2>&1; then
    userdel servercore >/dev/null 2>&1 || true
fi
systemctl daemon-reload >/dev/null 2>&1 || true

printf '\nServerCore has been removed. Shared system packages and unrelated services were left intact.\n'
