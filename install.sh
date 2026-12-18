#!/usr/bin/env bash
set -Eeuo pipefail

REPO_URL="https://github.com/Amiri04NG/servercore.git"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
HOME_DIR="/opt/ServerCore"
APP_DIR="$HOME_DIR/app"
STATE_DIR="$HOME_DIR/state"
WEBROOT=""
CREATED_HOME=0
SYSTEMD_DIR="/etc/systemd/system"
CERT_NAME=""
CREATED_APP=0
CREATED_USER=0
CREATED_STATE=0
CREATED_WEBROOT=0
CONFIG_STARTED=0
UNITS_INSTALLED=0
COMMANDS_INSTALLED=0
HOOK_INSTALLED=0
CERT_ISSUANCE_STARTED=0
FIREWALL_RULES=0
UFW_ENABLED_BY_INSTALLER=0
SSH_SAFETY_RULE_ADDED=0

fail() { echo "ERROR: $*" >&2; exit 1; }
log() { printf '\n\033[1;36m[ServerCore]\033[0m %s\n' "$*"; }

STAGE_FILE=""
STAGE_ACTIVE=0
begin_stage() {
    printf '  ↓  [%s/3] %s ... ' "$1" "$2"
    exec 3>&1 4>&2
    STAGE_ACTIVE=1
    exec >"$STAGE_FILE" 2>&1
}
finish_stage() {
    exec 1>&3 2>&4 3>&- 4>&-
    STAGE_ACTIVE=0
    if [[ $1 == 0 ]]; then
        printf '✓\n'
    else
        printf 'FAILED\n' >&2
        tail -n 20 "$STAGE_FILE" >&2
    fi
}
ask_yes() {
    local answer
    while true; do
        read -r -p "$1 [y/N]: " answer || fail "Input closed."
        case "${answer,,}" in
            y|yes) return 0 ;;
            n|no|'') return 1 ;;
            *) echo "Enter y or n." ;;
        esac
    done
}

remove_tagged_ufw_rules() {
    command -v ufw >/dev/null 2>&1 || return 0
    ufw --force delete allow 80/tcp comment 'ServerCore ACME' >/dev/null 2>&1 || true
    if [[ "${PANEL_PORT:-}" =~ ^[0-9]+$ ]]; then
        ufw --force delete allow "${PANEL_PORT}/tcp" comment 'ServerCore panel' >/dev/null 2>&1 || true
    fi

    local tag_pattern='ACME|panel'
    if [[ "$SSH_SAFETY_RULE_ADDED" -eq 1 ]]; then
        local ssh_port
        ssh_port="$(sshd -T 2>/dev/null | awk '$1 == "port" {print $2; exit}')"
        [[ "$ssh_port" =~ ^[0-9]+$ ]] || ssh_port=22
        ufw --force delete allow "${ssh_port}/tcp" comment 'ServerCore SSH safety' >/dev/null 2>&1 || true
        tag_pattern='ACME|panel|SSH safety'
    fi

    mapfile -t rule_ids < <(ufw status numbered 2>/dev/null | sed -nE "/# ServerCore (${tag_pattern})$/s/^\\[ *([0-9]+)\\].*/\\1/p" | sort -rn)
    for rule_id in "${rule_ids[@]:-}"; do
        [[ -n "$rule_id" ]] && ufw --force delete "$rule_id" >/dev/null 2>&1 || true
    done
}

cleanup_failed_install() {
    local rc=$?
    if (( STAGE_ACTIVE )); then finish_stage "$rc"; fi
    if [[ -n "$STAGE_FILE" ]]; then rm -f -- "$STAGE_FILE"; fi
    if [[ $rc -ne 0 ]]; then
        echo "Installation failed. Removing only the partial ServerCore installation..." >&2
        if [[ $UNITS_INSTALLED -eq 1 ]]; then
            for unit in servercore.service servercore-admin.socket servercore-admin@.service servercore-admin-expire.service servercore-admin-expire.timer servercore-certbot-renew.service servercore-certbot-renew.timer; do
                systemctl disable --now "$unit" >/dev/null 2>&1 || true
                rm -f "$SYSTEMD_DIR/$unit"
            done
        fi
        if [[ $COMMANDS_INSTALLED -eq 1 ]]; then
            rm -f /usr/local/bin/ServerCore /usr/local/bin/servercore /usr/local/sbin/servercore-uninstall
        fi
        if [[ $CONFIG_STARTED -eq 1 ]]; then
            a2dissite servercore-panel.conf >/dev/null 2>&1 || true
            a2dissite servercore-acme.conf >/dev/null 2>&1 || true
            rm -f /etc/apache2/sites-available/servercore-panel.conf /etc/apache2/sites-available/servercore-acme.conf
            if apache2ctl configtest >/dev/null 2>&1; then systemctl reload apache2 >/dev/null 2>&1 || true; fi
        fi
        if [[ $CERT_ISSUANCE_STARTED -eq 1 && -n "$CERT_NAME" ]] && [[ -x /snap/bin/certbot ]]; then
            /snap/bin/certbot delete --cert-name "$CERT_NAME" --non-interactive --quiet >/dev/null 2>&1 || true
        fi
        [[ $HOOK_INSTALLED -eq 1 ]] && rm -f /etc/letsencrypt/renewal-hooks/deploy/servercore-reload-apache
        systemctl daemon-reload >/dev/null 2>&1 || true
        if [[ $FIREWALL_RULES -eq 1 ]]; then
            if [[ $UFW_ENABLED_BY_INSTALLER -eq 1 ]]; then
                if ! ufw --force disable >/dev/null 2>&1; then
                    echo "WARNING: Could not restore the original inactive UFW state; preserving the SSH safety rule." >&2
                    SSH_SAFETY_RULE_ADDED=0
                fi
            fi
            remove_tagged_ufw_rules
        fi
        [[ $CREATED_APP -eq 1 ]] && rm -rf --one-file-system -- "$APP_DIR"
        [[ $CREATED_STATE -eq 1 ]] && rm -rf --one-file-system -- "$STATE_DIR"
        [[ $CREATED_WEBROOT -eq 1 ]] && rm -rf --one-file-system -- "$WEBROOT"
        if (( CREATED_HOME )); then rmdir -- "$HOME_DIR" 2>/dev/null || true; fi
        [[ $CREATED_USER -eq 1 ]] && userdel servercore >/dev/null 2>&1 || true
        echo "Partial ServerCore files have been removed. System packages were left installed." >&2
    fi
    exit "$rc"
}


[[ ${EUID} -eq 0 ]] || fail "Run as root: sudo bash install.sh"
[[ -r /etc/os-release ]] || fail "Cannot identify this Linux distribution."
[[ -d /run/systemd/system ]] || fail "ServerCore requires systemd."
. /etc/os-release
case "${ID:-}" in
    ubuntu|debian) ;;
    *) fail "Supported operating systems: Ubuntu and Debian. Detected: ${PRETTY_NAME:-unknown}" ;;
esac

# The legacy public ACME directory is never a prerequisite for a new installation.
for reserved in /opt/servercore /var/lib/servercore "$APP_DIR" "$STATE_DIR"; do
    [[ ! -e "$reserved" && ! -L "$reserved" ]] || fail "Existing installation or state at $reserved. Use the ServerCore menu first."
done
[[ ! -e /etc/apache2/sites-available/servercore-panel.conf && ! -e /etc/apache2/sites-available/servercore-acme.conf ]] || fail "ServerCore Apache configuration already exists. Inspect the previous installation first."
for unit in servercore.service servercore-admin.socket servercore-admin@.service servercore-admin-expire.service servercore-admin-expire.timer servercore-certbot-renew.service servercore-certbot-renew.timer; do
    [[ ! -e "$SYSTEMD_DIR/$unit" && ! -L "$SYSTEMD_DIR/$unit" ]] || fail "A ServerCore systemd unit already exists: $unit. Inspect the previous installation first."
done
for command_path in /usr/local/bin/ServerCore /usr/local/bin/servercore /usr/local/sbin/servercore-uninstall; do
    [[ ! -e "$command_path" && ! -L "$command_path" ]] || fail "A ServerCore terminal command already exists: $command_path. Inspect the previous installation first."
done
[[ ! -e /etc/letsencrypt/renewal-hooks/deploy/servercore-reload-apache && ! -L /etc/letsencrypt/renewal-hooks/deploy/servercore-reload-apache ]] || fail "A ServerCore Certbot renewal hook already exists. Inspect the previous installation first."
! id servercore >/dev/null 2>&1 || fail "The servercore system account already exists. Inspect the previous installation before continuing."

[[ -t 0 ]] || fail "Run interactively with bash <(curl -fsSL https://raw.githubusercontent.com/Amiri04NG/servercore/main/install.sh)"
trap cleanup_failed_install EXIT
unset SERVERCORE_STATE_DIR SERVERCORE_ACME_WEBROOT
STAGE_FILE="$(mktemp /tmp/servercore-install.XXXXXXXX)"
log "ServerCore  |  $PRETTY_NAME"
begin_stage 1 "System packages"
export DEBIAN_FRONTEND=noninteractive
missing=()
for pkg in openssh-client apache2 snapd python3 python3-venv curl git openssl iproute2 ufw ca-certificates geoip-bin geoip-database; do
    if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$pkg" 2>/dev/null || true)" != installed ]]; then
        missing+=("$pkg")
    fi
done
if (( ${#missing[@]} )); then
    apt-get update
    required=()
    for pkg in "${missing[@]}"; do
        if [[ $pkg == geoip-* ]]; then continue; fi
        required+=("$pkg")
    done
    if (( ${#required[@]} )); then apt-get install -y "${required[@]}"; fi
    if [[ " ${missing[*]} " == *" geoip-"* ]]; then
        apt-get install -y geoip-bin geoip-database || echo "Optional country lookup unavailable" >&4
    fi
fi
command -v python3 >/dev/null || fail "Python 3 installation failed."
command -v apache2ctl >/dev/null || fail "Apache installation failed."

finish_stage 0
begin_stage 2 "Certbot / HTTPS"
systemctl enable --now snapd.socket
if ! snap list certbot >/dev/null 2>&1; then
    snap install certbot --classic
else
    current="$(/snap/bin/certbot --version 2>/dev/null || true)"
    if ! dpkg --compare-versions "${current##* }" ge 5.4.0; then
        snap refresh certbot --channel=latest/stable
    fi
fi
CERTBOT_VERSION="$(/snap/bin/certbot --version 2>&1)"
python3 - "$CERTBOT_VERSION" <<'PY'
import re, sys
m = re.search(r"(\d+)\.(\d+)\.(\d+)", sys.argv[1])
version = tuple(map(int, m.groups())) if m else (0, 0, 0)
if version < (5, 4, 0):
    sys.exit("Certbot 5.4.0+ is required for Let's Encrypt IP-address certificates via webroot.")
PY

finish_stage 0
begin_stage 3 "ServerCore"
# Reserve only our own paths. Retained shared ACME directories are never reused.
if [[ ! -e "$HOME_DIR" && ! -L "$HOME_DIR" ]]; then
    mkdir -m 0755 -- "$HOME_DIR"
    CREATED_HOME=1
fi
[[ -d "$HOME_DIR" && ! -L "$HOME_DIR" && "$(stat -c '%u:%a' "$HOME_DIR")" == 0:755 ]] || fail "Unsafe ServerCore root."
mkdir -m 0755 -- "$APP_DIR"
CREATED_APP=1
if [[ -f "$SCRIPT_DIR/server.py" && -f "$SCRIPT_DIR/admin.py" && -f "$SCRIPT_DIR/systemd/servercore.service" ]]; then
    echo "Using the local source package for this installation/test."
    install -d -m 0755 "$APP_DIR"
    for item in V2.md monitor.py features.py upgrade.py dashboard.html server.py admin.py index.html login.html install.sh servercore uninstall.sh requirements.txt README.md SECURITY.md TESTING.md VERSION .gitignore .github systemd tests; do
        [[ -e "$SCRIPT_DIR/$item" ]] && cp -a "$SCRIPT_DIR/$item" "$APP_DIR/"
    done
    if [[ -d "$SCRIPT_DIR/.git" ]]; then
        cp -a "$SCRIPT_DIR/.git" "$APP_DIR/.git"
    fi
    if [[ ! -d "$APP_DIR/.git" ]]; then
        git -C "$APP_DIR" init -b main >/dev/null
        git -C "$APP_DIR" add -A
        git -C "$APP_DIR" -c user.name="ServerCore Installer" -c user.email="servercore@localhost" commit -m "Prepare local ServerCore test install" >/dev/null
    fi
    if git -C "$APP_DIR" remote get-url origin >/dev/null 2>&1; then
        git -C "$APP_DIR" remote set-url origin "$REPO_URL"
    else
        git -C "$APP_DIR" remote add origin "$REPO_URL"
    fi
else
    echo "No local source package detected; cloning the published GitHub source."
    git clone --quiet --depth 1 --branch main "$REPO_URL" "$APP_DIR"
fi
[[ -f "$APP_DIR/dashboard.html" && -f "$APP_DIR/features.py" && -f "$APP_DIR/monitor.py" && -f "$APP_DIR/upgrade.py" && -f "$APP_DIR/server.py" && -f "$APP_DIR/admin.py" && -f "$APP_DIR/uninstall.sh" && -f "$APP_DIR/VERSION" && -f "$APP_DIR/systemd/servercore.service" ]] || fail "The selected source does not contain a complete ServerCore release."

log "Preparing the dedicated service account and private state directory"
useradd --system --home-dir "$STATE_DIR" --shell /usr/sbin/nologin servercore
CREATED_USER=1
mkdir -m 0750 -- "$STATE_DIR"
CREATED_STATE=1
chown servercore:servercore "$STATE_DIR"
INSTANCE="$(python3 -c 'import secrets; print(secrets.token_hex(8))')"
printf '%s\n' "$INSTANCE" > "$APP_DIR/.servercore-instance"
chmod 0644 "$APP_DIR/.servercore-instance"
chmod 0755 "$APP_DIR"
WEBROOT="$HOME_DIR/acme-$INSTANCE"
mkdir -m 0755 -- "$WEBROOT"
CREATED_WEBROOT=1
install -d -o root -g root -m 0755 "$WEBROOT/.well-known/acme-challenge"
chmod 0755 "$WEBROOT" "$WEBROOT/.well-known" "$WEBROOT/.well-known/acme-challenge"

log "Enabling Apache modules"
a2enmod ssl proxy proxy_http headers >/dev/null
systemctl enable --now apache2

log "Detecting the public IPv4 address"
PUBLIC_IPV4="$(curl -4fsS --max-time 10 https://api.ipify.org | tr -d '[:space:]')" || fail "Could not detect the public IPv4 address. Check outbound internet access."

finish_stage 0
rm -f -- "$STAGE_FILE"
STAGE_FILE=""
log "Panel setup"
echo "Press Enter for defaults. SSL and a private URL are automatic."
while true; do
read -r -p "Domain or server IP [$PUBLIC_IPV4]: " PANEL_HOST
PANEL_HOST="$(printf '%s' "${PANEL_HOST:-$PUBLIC_IPV4}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
if python3 - "$PANEL_HOST" "$PUBLIC_IPV4" <<'PY'
import ipaddress, re, socket, sys
host, public_ip = sys.argv[1:]
try:
    address = ipaddress.ip_address(host)
    if not isinstance(address, ipaddress.IPv4Address) or not address.is_global:
        raise ValueError()
    if str(address) != public_ip:
        sys.exit("The selected IP must be this server's detected public IPv4 address: " + public_ip)
except ValueError as exc:
    if str(exc).startswith("The selected IP"):
        raise
    if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host):
        sys.exit("Enter a valid domain name or this server's public IPv4 address.")
    try:
        records = {item[4][0].split("%", 1)[0] for item in socket.getaddrinfo(host, 80, type=socket.SOCK_STREAM)}
    except OSError:
        sys.exit("DNS lookup failed. Create an A record pointing to " + public_ip + " and retry.")
    if records != {public_ip}:
        sys.exit("DNS for this domain must resolve only to " + public_ip + ". Correct the A record and remove conflicting AAAA records or proxying.")
PY

then break; fi
done

CUSTOM=0
if ask_yes "Customize port, password or SSL email? (default: random port and password)"; then
    CUSTOM=1
fi
while true; do
    PORT_INPUT=""
    if (( CUSTOM )); then
        read -r -p "HTTPS port 20000-59999 [random]: " PORT_INPUT
    fi
    if [[ -z "$PORT_INPUT" ]]; then
        PANEL_PORT="$(python3 - <<'PY'
import secrets, socket, sys
for _ in range(1000):
    port = 20000 + secrets.randbelow(40000)
    sock = socket.socket()
    try:
        sock.bind(("0.0.0.0", port))
        print(port)
        sock.close()
        break
    except OSError:
        sock.close()
else:
    sys.exit("Could not find a free port in the permitted range.")
PY
)" || fail "Could not select a free port."
    else
        PANEL_PORT="$PORT_INPUT"
    fi
    if python3 - "$PANEL_PORT" <<'PY'
import socket, sys
try:
    if not (len(sys.argv[1]) == 5 and sys.argv[1].isascii() and sys.argv[1].isdigit()): sys.exit(1)
    port = int(sys.argv[1])
except ValueError:
    sys.exit(1)
if not 20000 <= port <= 59999:
    sys.exit(1)
sock = socket.socket()
try:
    sock.bind(("0.0.0.0", port))
except OSError:
    sys.exit(1)
finally:
    sock.close()
PY
    then
        break
    fi
    echo "Invalid or occupied port. Choose another one."
done

PANEL_PATH="$(python3 - <<'PY'
import secrets, string
alphabet = string.ascii_letters + string.digits
print(''.join(secrets.choice(alphabet) for _ in range(10)))
PY
)"
echo "Panel port: $PANEL_PORT"
while true; do
PASSWORD_INPUT=""
if (( CUSTOM )); then
    echo '12-128 characters with A-Z, a-z, 0-9 and one of @#%_(&)!$'
    IFS= read -r -s -p "Panel password [generate]: " PASSWORD_INPUT
    printf '\n'
fi
if [[ -z "$PASSWORD_INPUT" ]]; then
    INITIAL_PASSWORD="$(python3 - <<'PY'
import secrets, string
symbols = "@#%_(&)!$"
alphabet = string.ascii_letters + string.digits + symbols
while True:
    chars = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice(symbols),
    ] + [secrets.choice(alphabet) for _ in range(16)]
    secrets.SystemRandom().shuffle(chars)
    print(''.join(chars))
    break
PY
)"
else
    IFS= read -r -s -p "Repeat panel password: " PASSWORD_CONFIRM
    printf '\n'
    [[ "$PASSWORD_INPUT" == "$PASSWORD_CONFIRM" ]] || { echo "Passwords do not match."; continue; }
    if ! SERVERCORE_PASSWORD_INPUT="$PASSWORD_INPUT" python3 - <<'PY'
import os, re, sys
password = os.environ.get("SERVERCORE_PASSWORD_INPUT", "")
if not (
    re.fullmatch(r"[A-Za-z0-9@#%_(&)!$]{12,128}", password)
    and re.search(r"[A-Z]", password)
    and re.search(r"[a-z]", password)
    and re.search(r"[0-9]", password)
    and re.search(r"[@#%_(&)!$]", password)
):
    sys.exit("Use 12-128 characters including uppercase, lowercase, a number and a symbol.")
PY
    then continue; fi
    INITIAL_PASSWORD="$PASSWORD_INPUT"
fi
break
done
unset PASSWORD_INPUT PASSWORD_CONFIRM 2>/dev/null || true
LE_EMAIL=""
if (( CUSTOM )); then
    read -r -p "Let's Encrypt email [skip]: " LE_EMAIL
fi
ENABLE_UFW=n
if ! ufw status | grep -q '^Status: active'; then
    if ask_yes "Enable UFW? Other services may be blocked"; then ENABLE_UFW=y; fi
fi
log "Starting services and verifying HTTPS"
CERT_NAME="$(cd "$APP_DIR" && /usr/bin/python3 -B -c 'import admin,sys; print(admin.certificate_name(sys.argv[1]))' "$PANEL_HOST")"

SERVERCORE_INITIAL_PASSWORD="$INITIAL_PASSWORD" python3 - "$STATE_DIR/password-v2.json" <<'PY'
import hashlib, json, os, pwd, secrets, sys
password_path = sys.argv[1]
password = os.environ["SERVERCORE_INITIAL_PASSWORD"]
salt = secrets.token_bytes(16)
iterations = 600000
digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
account = pwd.getpwnam("servercore")

def write(path, data, mode, uid, gid):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.fchown(fd, uid, gid)
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        try: os.close(fd)
        except OSError: pass
        raise

write(password_path, {"salt": salt.hex(), "hash": digest.hex(), "iterations": iterations}, 0o600, account.pw_uid, account.pw_gid)
PY

UNITS_INSTALLED=1
COMMANDS_INSTALLED=1
for unit in servercore.service servercore-admin.socket servercore-admin@.service servercore-admin-expire.service servercore-admin-expire.timer servercore-certbot-renew.service servercore-certbot-renew.timer; do
    sed -e "s|/opt/servercore|$APP_DIR|g" -e "s|/var/lib/servercore|$STATE_DIR|g" \
        -e '/^StateDirectory=/d' -e '/^StateDirectoryMode=/d' "$APP_DIR/systemd/$unit" > "$SYSTEMD_DIR/$unit"
    chmod 0644 "$SYSTEMD_DIR/$unit"
done
install -m 0755 "$APP_DIR/servercore" /usr/local/bin/ServerCore
ln -sfn /usr/local/bin/ServerCore /usr/local/bin/servercore
install -m 0755 "$APP_DIR/uninstall.sh" /usr/local/sbin/servercore-uninstall

install -d -m 0755 /etc/letsencrypt/renewal-hooks/deploy
HOOK_INSTALLED=1
cat > /etc/letsencrypt/renewal-hooks/deploy/servercore-reload-apache <<'HOOK'
#!/bin/sh
case "${RENEWED_LINEAGE##*/}" in
    servercore-*) /usr/bin/systemctl reload apache2 ;;
esac
HOOK
chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/servercore-reload-apache

systemctl daemon-reload
systemctl enable --now servercore-admin.socket
systemctl enable --now servercore.service

if ufw status 2>/dev/null | grep -q '^Status: active' || [[ "$ENABLE_UFW" == y ]]; then
    FIREWALL_RULES=1
    ufw allow 80/tcp comment 'ServerCore ACME' >/dev/null
    ufw allow "${PANEL_PORT}/tcp" comment 'ServerCore panel' >/dev/null
    if [[ "$ENABLE_UFW" == y ]]; then
        SSH_PORT="$(sshd -T 2>/dev/null | awk '$1 == "port" {print $2; exit}')"
        [[ "$SSH_PORT" =~ ^[0-9]+$ ]] || fail "Could not verify the SSH port."
        ufw allow "${SSH_PORT}/tcp" comment 'ServerCore SSH safety' >/dev/null
        SSH_SAFETY_RULE_ADDED=1
        UFW_ENABLED_BY_INSTALLER=1
        ufw --force enable
    fi
else
    echo "Inactive UFW unchanged. Allow TCP 80 and ${PANEL_PORT} in your provider firewall if needed."
fi

CONFIG_STARTED=1
if [[ ! -e "/etc/letsencrypt/renewal/$CERT_NAME.conf" && ! -e "/etc/letsencrypt/live/$CERT_NAME" ]]; then
    CERT_ISSUANCE_STARTED=1
fi
SERVERCORE_INITIAL_HOST="$PANEL_HOST" \
SERVERCORE_INITIAL_PORT="$PANEL_PORT" \
SERVERCORE_INITIAL_PATH="$PANEL_PATH" \
SERVERCORE_LE_EMAIL="$LE_EMAIL" \
    /usr/bin/python3 "$APP_DIR/admin.py" init

systemctl enable --now servercore-admin-expire.timer
systemctl enable --now servercore-certbot-renew.timer
systemctl is-active --quiet servercore.service || fail "ServerCore service did not start."
systemctl is-active --quiet servercore-admin.socket || fail "ServerCore administrator socket did not start."
systemctl is-active --quiet apache2 || fail "Apache did not start."

(cd "$APP_DIR" && /usr/bin/python3 -B -c 'import upgrade; upgrade.clean_empty_legacy_webroots()') || echo "Legacy ACME cleanup skipped."
print_success_box() {
    local title="SERVERCORE INSTALLED SUCCESSFULLY"
    local width line border
    local -a rows=(
        "Panel address    : ${PANEL_HOST}"
        "Port             : ${PANEL_PORT}"
        "Security address : /${PANEL_PATH}/"
        "Full panel URL   : https://${PANEL_HOST}:${PANEL_PORT}/${PANEL_PATH}/"
        "Password         : ${INITIAL_PASSWORD}"
        "Login            : Password only (no username)"
    )

    width=${#title}
    for line in "${rows[@]}"; do
        if (( ${#line} > width )); then
            width=${#line}
        fi
    done

    printf -v border '%*s' "$((width + 4))" ''
    border=${border// /━}

    printf '\n\033[1;34m┏%s┓\033[0m\n' "$border"
    printf '\033[1;34m┃\033[0m  \033[1;36m%-*s\033[0m  \033[1;34m┃\033[0m\n' "$width" "$title"
    printf '\033[1;34m┣%s┫\033[0m\n' "$border"
    for line in "${rows[@]}"; do
        printf '\033[1;34m┃\033[0m  %-*s  \033[1;34m┃\033[0m\n' "$width" "$line"
    done
    printf '\033[1;34m┗%s┛\033[0m\n' "$border"
}

print_success_box
echo
echo "Terminal menu: sudo ServerCore"
echo "The password is displayed only once. Use menu option 3 to reset it."
echo "IP-address certificates are short-lived (160 hours); the renewal timer checks twice daily."
echo "If your provider has a separate firewall, allow TCP 80 and ${PANEL_PORT}."
echo "Save the initial password securely."

unset INITIAL_PASSWORD
trap - EXIT
exit 0
