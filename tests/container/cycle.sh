#!/bin/bash
# Disposable, network-disabled CI container only. Never run on a host.
set -euo pipefail
[[ -f /.dockerenv && -f /src/install.sh && ! -e /opt/ServerCore && ! -e /snap/bin/certbot ]]
cd /src
mkdir -p /run/systemd/system /etc/systemd/system /snap/bin /etc/letsencrypt/{live,renewal}
export PATH=/usr/local/bin:$PATH
export SERVERCORE_PUBLIC_IP_URL=file:///tmp/fixture-ip
echo 1.1.1.1 >/tmp/fixture-ip
printf '#!/bin/sh\ncat /tmp/fixture-ip\n' >/usr/local/bin/curl
printf '#!/bin/sh\necho installed\n' >/usr/local/bin/dpkg-query
printf '#!/bin/sh\necho "Status: inactive"\n' >/usr/local/bin/ufw
printf '#!/bin/sh\nexit 0\n' >/usr/local/bin/snap
cat >/usr/local/bin/systemctl <<'SH'
#!/bin/bash
set -e
case "$*" in
 'enable --now apache2') apache2ctl start ;;
 'reload apache2') apache2ctl graceful; sleep 1 ;;
 'enable --now servercore.service')
    setsid runuser -u servercore -- env SERVERCORE_STATE_DIR=/opt/ServerCore/state python3 -B /opt/ServerCore/app/server.py </dev/null >/tmp/service-log 2>&1 &
    sleep 1 ;;
 'disable --now servercore.service')
    pkill -TERM -u servercore || true
    sleep 1 ;;
esac
SH
cat >/snap/bin/certbot <<'SH'
#!/bin/bash
set -eu
[[ "$1" != --version ]] || { echo 'certbot 5.4.0'; exit; }
action=$1
while [[ "$1" != --cert-name ]]; do shift; done
name=$2
[[ $name =~ ^servercore-[a-f0-9]{20}$ ]]
dir=/etc/letsencrypt/live/$name
renew=/etc/letsencrypt/renewal/$name.conf
if [[ $action == delete ]]; then
    rm "$dir/fullchain.pem" "$dir/privkey.pem" "$renew"
    rmdir "$dir"
    exit
fi
mkdir "$dir"
touch "$renew"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=fixture -addext subjectAltName=IP:1.1.1.1 -keyout "$dir/privkey.pem" -out "$dir/fullchain.pem" 2>/dev/null
cp "$dir/fullchain.pem" /usr/local/share/ca-certificates/fixture.crt
update-ca-certificates >/dev/null
SH
chmod +x /usr/local/bin/{systemctl,snap,ufw,curl,dpkg-query} /snap/bin/certbot
mkdir -p /var/www/servercore-acme/.well-known/acme-challenge
for cycle in 1 2; do
    printf '\nn\nn\n' | timeout 100 script -qec 'bash /src/install.sh' /dev/null >/tmp/install-log || {
        grep -Ei 'error|failed|missing|invalid|fatal|exception|denied|not found|cannot|requires|could not' /tmp/install-log | tail -10
        exit 1
    }
    test -s /opt/ServerCore/state/password-v2.json
    test -x /usr/local/bin/ServerCore
    test -f /etc/letsencrypt/renewal/servercore-*.conf
    printf 'DELETE SERVERCORE\n' | servercore-uninstall
    test ! -e /opt/ServerCore
    test ! -e /usr/local/bin/ServerCore
    test ! -e /var/www/servercore-acme
    test -z "$(find /etc/letsencrypt /etc/systemd/system /etc/apache2 -name 'servercore*')"
    if id servercore 2>/dev/null; then exit 1; fi
    apache2ctl configtest
    echo "Install, HTTPS and removal cycle $cycle passed"
done
