#!/usr/bin/env python3
"""Privileged ServerCore access and TLS manager.

This process is invoked through a root-owned systemd socket. Only the
unprivileged ServerCore service account can connect to that socket.
"""

import os
import sys
import json
import re
import time
import socket
import ssl
import subprocess
import fcntl
import fnmatch
import ipaddress
import hashlib
import shutil
import urllib.request
import getpass
import pwd
import tempfile
import secrets
import string
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
BUNDLED = APP_DIR == Path("/opt/ServerCore/app")
INSTANCE = ""
if BUNDLED:
    INSTANCE = (APP_DIR / ".servercore-instance").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{16}", INSTANCE):
        raise ValueError("Invalid installation identifier")
STATE = Path(os.environ.get("SERVERCORE_STATE_DIR", APP_DIR.parent/"state" if BUNDLED else "/var/lib/servercore"))
STORE = STATE / "admin-state.json"
ACCESS_FILE = STATE / "access.env"
PASSWORD_FILE = STATE / "password-v2.json"
LOGIN_INFO_FILE = STATE / "login-info.json"
PASSWORD_ITERATIONS = 600000
CONF = Path(os.environ.get(
    "SERVERCORE_APACHE_PANEL_CONF",
    "/etc/apache2/sites-available/servercore-panel.conf",
))
ACME = Path(os.environ.get(
    "SERVERCORE_APACHE_ACME_CONF",
    "/etc/apache2/sites-available/servercore-acme.conf",
))
WEB = Path(os.environ.get("SERVERCORE_ACME_WEBROOT", APP_DIR.parent/("acme-"+INSTANCE) if BUNDLED else "/var/www/servercore-acme"))
LE_LIVE = Path(os.environ.get("SERVERCORE_LE_LIVE", "/etc/letsencrypt/live"))
LOCK_FILE = Path("/run/lock/servercore-admin.lock")
APACHECTL = shutil.which("apache2ctl") or "/usr/sbin/apache2ctl"
A2ENSITE = shutil.which("a2ensite") or "/usr/sbin/a2ensite"
A2DISSITE = shutil.which("a2dissite") or "/usr/sbin/a2dissite"
SITES_ENABLED = Path(os.environ.get(
    "SERVERCORE_APACHE_SITES_ENABLED",
    "/etc/apache2/sites-enabled",
))
SYSTEMCTL = shutil.which("systemctl") or "/usr/bin/systemctl"
OPENSSL = shutil.which("openssl") or "/usr/bin/openssl"
CERTBOT = "/snap/bin/certbot" if Path("/snap/bin/certbot").is_file() else (shutil.which("certbot") or "/snap/bin/certbot")
PUBLIC_IP_URL = os.environ.get("SERVERCORE_PUBLIC_IP_URL", "https://api.ipify.org")
DOMAIN_RE = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
)


def run(*args, timeout=30):
    p = subprocess.run(
        args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=timeout,
    )
    if p.returncode:
        raise RuntimeError(args[0].split("/")[-1] + " failed; check the ServerCore administrator journal")
    return p.stdout


def atomic(path, content):
    path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-" + str(os.getpid()))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def save(data):
    atomic(STORE, json.dumps(data))


def state():
    data = json.loads(STORE.read_text())
    if not isinstance(data, dict) or not isinstance(data.get("current"), dict):
        raise ValueError("ServerCore access state is invalid")
    return data


def write_access_file(c):
    atomic(ACCESS_FILE, f"PANEL_PORT={c['port']}\nPANEL_PATH={c['path']}\n")


PASSWORD_SYMBOLS = "@#%_(&)!$"


def valid_password(password):
    return (
        isinstance(password, str)
        and re.fullmatch(r"[A-Za-z0-9@#%_(&)!$]{12,128}", password) is not None
        and re.search(r"[A-Z]", password)
        and re.search(r"[a-z]", password)
        and re.search(r"[0-9]", password)
        and re.search(r"[@#%_(&)!$]", password)
    )


def generate_password():
    chars = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice(PASSWORD_SYMBOLS),
    ]
    alphabet = string.ascii_letters + string.digits + PASSWORD_SYMBOLS
    chars.extend(secrets.choice(alphabet) for _ in range(16))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def generate_security_path():
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(10))


def free_panel_port(exclude=None):
    for _ in range(1000):
        port = 20000 + secrets.randbelow(40000)
        if port == exclude:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("0.0.0.0", port))
                return port
            except OSError:
                continue
    raise ValueError("Could not find a free panel port in the permitted range.")


def ufw_allow_panel(port):
    ufw = shutil.which("ufw") or "/usr/sbin/ufw"
    run(ufw, "allow", f"{port}/tcp", "comment", "ServerCore panel")


def ufw_remove_panel(port):
    ufw = shutil.which("ufw") or "/usr/sbin/ufw"
    try:
        subprocess.run(
            [ufw, "--force", "delete", "allow", f"{port}/tcp", "comment", "ServerCore panel"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def apply_immediate_access(data, old, new):
    old = dict(old)
    new = valid(new)
    port_changed = new["port"] != old["port"]
    if port_changed:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("0.0.0.0", new["port"]))
            except OSError:
                raise ValueError("The selected panel port is already in use.") from None
        ufw_allow_panel(new["port"])
    try:
        apply_config(new)
        data["current"] = new
        data.pop("pending", None)
        write_access_file(new)
        save(data)
    except Exception as error:
        try:
            apply_config(old)
            data["current"] = old
            data.pop("pending", None)
            write_access_file(old)
            save(data)
        except Exception as rollback_error:
            raise RuntimeError(
                "Access change failed and automatic rollback also failed: " + str(rollback_error)
            ) from error
        if port_changed:
            ufw_remove_panel(new["port"])
        raise
    if port_changed:
        ufw_remove_panel(old["port"])
    return {"ok": True, "url": url(new)}


def atomic_bytes(path, payload, mode=0o600, owner=None):
    path.parent.mkdir(mode=0o750, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".servercore-", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        if owner is not None:
            os.fchown(fd, owner[0], owner[1])
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def remove_saved_password():
    if not LOGIN_INFO_FILE.exists():
        return
    if LOGIN_INFO_FILE.is_symlink() or not LOGIN_INFO_FILE.is_file():
        raise ValueError("Unexpected legacy login file type")
    if not PASSWORD_FILE.is_file():
        raise RuntimeError("Cannot verify the active password file")
    verifier = json.loads(PASSWORD_FILE.read_text())
    if not (re.fullmatch(r"[a-fA-F0-9]{32}", verifier.get("salt", "")) and
            re.fullmatch(r"[a-fA-F0-9]{64}", verifier.get("hash", ""))):
        raise RuntimeError("Invalid active password verifier")
    LOGIN_INFO_FILE.unlink(missing_ok=True)


def set_password(password, expected_salt=None, expected_hash=None):
    if not valid_password(password):
        raise ValueError("Use 12-128 characters including uppercase, lowercase, a number and a symbol.")
    try:
        old = json.loads(PASSWORD_FILE.read_text())
    except Exception:
        raise RuntimeError("The current password file is missing or invalid") from None
    if expected_salt is not None and (old.get("salt") != expected_salt or old.get("hash") != expected_hash):
        raise ValueError("Credentials changed. Please sign in again and retry.")

    account = pwd.getpwnam("servercore")
    salt = os.urandom(16)
    digest = __import__("hashlib").pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ITERATIONS)
    password_data = {"salt": salt.hex(), "hash": digest.hex(), "iterations": PASSWORD_ITERATIONS}
    # No readable copy. Remove only the obsolete ServerCore file.
    remove_saved_password()
    atomic_bytes(PASSWORD_FILE, json.dumps(password_data).encode(), 0o600, (account.pw_uid, account.pw_gid))
    return password_data


def set_password_cli():
    print("Change panel password. Your existing sessions will close.")
    print("Use 12-128 English letters, digits and @#%_(&)!$. Include upper and lower case, a digit and a symbol.")
    password = getpass.getpass("New password (Enter generates a 20-character password): ")
    generated = not password
    if generated:
        password = generate_password()
    else:
        confirm = getpass.getpass("Repeat new password: ")
        if password != confirm:
            raise ValueError("Passwords do not match")
    set_password(password)
    if generated:
        print("Generated password:", password)
    print("Password updated. Only the verifier is stored.")


def change_port_cli():
    data = expire(state())
    if data.get("pending"):
        raise ValueError("Confirm or roll back the pending access change in the web panel first.")
    old = valid(data["current"])
    raw = input("New HTTPS port 20000-59999 (blank = random free port): ").strip()
    if raw:
        try:
            port = int(raw)
        except ValueError:
            raise ValueError("Enter a valid port number.") from None
        if not 20000 <= port <= 59999:
            raise ValueError("Port must be 20000-59999.")
    else:
        port = free_panel_port(exclude=old["port"])
    if port == old["port"]:
        print("The selected port is already active.")
        return
    new = valid({**old, "port": port})
    result = apply_immediate_access(data, old, new)
    print("Panel port changed successfully.")
    print("Panel URL:", result["url"])
    print("If your provider has a separate firewall, allow TCP", port, "there as well.")


def change_path_cli():
    data = expire(state())
    if data.get("pending"):
        raise ValueError("Confirm or roll back the pending access change in the web panel first.")
    old = valid(data["current"])
    path = input("New security path (10 letters/numbers; Enter = generate): ").strip()
    generated = not path
    if generated:
        path = generate_security_path()
    if not re.fullmatch(r"[A-Za-z0-9]{10}", path):
        raise ValueError("Security path must contain exactly 10 letters and numbers.")
    if path == old["path"]:
        print("The selected security path is already active.")
        return
    new = valid({**old, "path": path})
    result = apply_immediate_access(data, old, new)
    print("Security path changed successfully.")
    if generated:
        print("Generated security path:", path)
    print("Panel URL:", result["url"])


def ssl_manager_cli():
    print("\nServerCore SSL Manager")
    print("----------------------")
    print("Use the current address to check renewal. For a new host, point DNS here first.")
    print("Keep TCP 80 reachable. Enter only the hostname or public IPv4, without https:// or a port.")
    print("1) Check current SSL and renew if due")
    print("2) Change panel domain / SSL certificate")
    print("0) Back")
    choice = input("Select an option [0-2]: ").strip()
    if choice == "0":
        return
    data = expire(state())
    if data.get("pending"):
        raise ValueError("Confirm or roll back the pending access change in the web panel first.")
    old = valid(data["current"])
    if choice == "1":
        expiry = issue(data, old)
        reload_apache()
        check(old)
        print("Current certificate verified. Certbot renews it when due.")
        print("Certificate expires:", expiry)
        print("Panel URL:", url(old))
        return
    if choice != "2":
        raise ValueError("Invalid SSL Manager option.")
    domain = input("New domain or public IPv4 (blank = cancel): ").strip().lower()
    if not domain:
        print("SSL change cancelled.")
        return
    new = valid({**old, "domain": domain})
    if new["domain"] == old["domain"]:
        expiry = issue(data, old)
        reload_apache()
        check(old)
        print("Current SSL certificate checked / renewed.")
        print("Certificate expires:", expiry)
        print("Panel URL:", url(old))
        return
    print("New panel URL:", url(new))
    if input("Get SSL and switch now? [y/N] ").strip().lower() not in ("y","yes"):
        print("No changes made.")
        return
    expiry = issue(data, new)
    result = apply_immediate_access(data, old, new)
    print("Panel SSL and domain changed successfully.")
    print("Certificate expires:", expiry)
    print("New panel URL:", result["url"])


def migrate_legacy_state(quiet=False):
    if not STORE.exists():
        if not quiet:
            print("No existing ServerCore access state; migration skipped.")
        return
    data = state()
    pending = data.get("pending")
    old_raw = pending.get("old") if isinstance(pending, dict) else data.get("current")
    if not isinstance(old_raw, dict):
        raise ValueError("ServerCore access state is invalid.")
    old = dict(old_raw)
    path = old.get("path")
    if isinstance(path, str) and re.fullmatch(r"[A-Za-z0-9]{10}", path):
        if not pending:
            if not quiet:
                print("No security-path migration is required.")
            return
        new = valid(old)
    elif isinstance(path, str) and re.fullmatch(r"[A-Za-z0-9]{32}", path):
        new = valid({**old, "path": generate_security_path()})
    else:
        raise ValueError("The existing security path is invalid; refusing to change panel access.")
    try:
        apply_config(new)
        data["current"] = new
        data.pop("pending", None)
        write_access_file(new)
        save(data)
    except Exception as error:
        try:
            apply_config(old)
            data["current"] = old
            data.pop("pending", None)
            write_access_file(old)
            save(data)
        except Exception as rollback_error:
            raise RuntimeError(
                "Security-path migration failed and rollback also failed: " + str(rollback_error)
            ) from error
        raise
    print("ServerCore access migration completed.")
    print("New panel URL:", url(new))
    if len(path) == 32:
        print("The legacy 32-character security path was replaced with a 10-character path.")


def is_public_ipv4(value):
    try:
        address = ipaddress.ip_address(value)
        return isinstance(address, ipaddress.IPv4Address) and address.is_global and not address.is_multicast
    except ValueError:
        return False


def is_domain(value):
    return isinstance(value, str) and bool(DOMAIN_RE.fullmatch(value.lower()))


def valid(config):
    domain = config.get("domain")
    port = config.get("port")
    path = config.get("path")
    if not isinstance(domain, str):
        raise ValueError("Enter a domain name or public IPv4 address")
    domain = domain.strip().lower()
    if not (is_domain(domain) or is_public_ipv4(domain)):
        raise ValueError("Domain must be a valid hostname or a public IPv4 address")
    if type(port) is not int or not 20000 <= port <= 59999:
        raise ValueError("Port must be 20000–59999")
    if not isinstance(path, str) or not re.fullmatch(r"[A-Za-z0-9]{10}", path):
        raise ValueError("Security path must contain exactly 10 letters and numbers")
    return {"domain": domain, "port": port, "path": path}


RENEW_UNIT = Path("/etc/systemd/system/servercore-certbot-renew.service")
LEGACY_RENEW = """[Unit]
Description=Renew ServerCore TLS certificates

[Service]
Type=oneshot
ExecStart=/usr/local/bin/certbot renew --quiet"""
SCOPED_RENEW = """[Unit]
Description=Renew ServerCore TLS certificates

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -B /opt/servercore/admin.py renew-current
TimeoutStartSec=270
"""


def independent_renewal():
    for timer in ("snap.certbot.renew.timer", "certbot.timer"):
        if all(subprocess.run([SYSTEMCTL, check, "--quiet", timer], timeout=10).returncode == 0
               for check in ("is-active", "is-enabled")):
            return True
    return False


def legacy_timer():
    return (not RENEW_UNIT.is_symlink() and RENEW_UNIT.is_file()
            and RENEW_UNIT.read_text().strip()==LEGACY_RENEW)


def migrate_renewal():
    # Do not silently remove the host's only working renewal path.
    if not legacy_timer():
        return
    if not independent_renewal():
        print("WARNING: legacy renewal retained. Verify the host Certbot schedule before removal.", file=sys.stderr)
        return
    atomic_bytes(RENEW_UNIT, SCOPED_RENEW.encode(), 0o644)
    try:
        run(SYSTEMCTL, "daemon-reload")
    except Exception:
        atomic_bytes(RENEW_UNIT, (LEGACY_RENEW+"\n").encode(), 0o644)
        run(SYSTEMCTL, "daemon-reload")
        raise


def renew_current():
    config = valid(state()["current"])
    run(CERTBOT, "renew", "--quiet", "--cert-name", certificate_name(config["domain"]), timeout=240)


def certificate_name(identifier):
    # Stable, generic lineage names; no production domain or address is baked in.
    if INSTANCE:
        identifier = INSTANCE + ":" + identifier
    digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:20]
    return "servercore-" + digest


def cert(config):
    return str(LE_LIVE / certificate_name(config["domain"]))


def certificate_info(domain):
    # Certificate inspection only requires a valid hostname or public IPv4.
    if not (is_domain(domain) or is_public_ipv4(domain)):
        return None
    base = Path(cert({"domain": domain}))
    crt = base / "fullchain.pem"
    key = base / "privkey.pem"
    if not crt.is_file() or not key.is_file():
        return None
    try:
        run(OPENSSL, "x509", "-in", str(crt), "-noout", "-checkend", "0")
        check_flag = "-checkip" if is_public_ipv4(domain) else "-checkhost"
        run(OPENSSL, "x509", "-in", str(crt), "-noout", check_flag, domain)
        cert_pub = run(OPENSSL, "x509", "-in", str(crt), "-pubkey", "-noout").strip()
        key_pub = run(OPENSSL, "pkey", "-in", str(key), "-pubout").strip()
        if not cert_pub or cert_pub != key_pub:
            return None
        return run(OPENSSL, "x509", "-in", str(crt), "-noout", "-enddate").strip().split("=", 1)[1]
    except Exception:
        return None


def public_ipv4():
    try:
        with urllib.request.urlopen(PUBLIC_IP_URL, timeout=8) as response:
            value = response.read(64).decode("ascii").strip()
        if not is_public_ipv4(value):
            raise ValueError()
        return value
    except Exception:
        raise ValueError("Could not determine this server's public IPv4 address; check outbound internet access.") from None


def require_dns(domain):
    addresses = set()
    try:
        for item in socket.getaddrinfo(domain, 80, type=socket.SOCK_STREAM):
            raw = item[4][0].split("%", 1)[0]
            address = ipaddress.ip_address(raw)
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            addresses.add(str(address))
    except OSError:
        raise ValueError("DNS lookup failed for " + domain) from None
    expected = public_ipv4()
    if addresses != {expected}:
        raise ValueError(
            "DNS for " + domain + " must resolve only to this server's public IPv4 address. "
            "Correct the A record and remove any conflicting AAAA record or proxy."
        )


def url(config):
    return f"https://{config['domain']}:{config['port']}/{config['path']}/"


def render(config):
    domain, port, path = config["domain"], config["port"], config["path"]
    certificate = cert(config)
    return f'''Listen {port} https
<VirtualHost *:{port}>
 ServerName {domain}
 SSLEngine on
 SSLCertificateFile {certificate}/fullchain.pem
 SSLCertificateKeyFile {certificate}/privkey.pem
 SSLProtocol -all +TLSv1.2 +TLSv1.3
 ProxyRequests Off
 ProxyPreserveHost Off
 ProxyTimeout 20
 LimitRequestBody 4096
 <Location "/">
  Require all denied
 </Location>
 <Location "/{path}/">
  Require all granted
  RequestHeader set X-ServerCore-Access "{url(config)}"
 </Location>
 ProxyPass "/{path}/" "http://127.0.0.1:8765/"
 ProxyPassReverse "/{path}/" "http://127.0.0.1:8765/"
 ProxyPassReverseCookiePath "/" "/{path}/"
 ErrorLog /var/log/apache2/servercore-error.log
 CustomLog /var/log/apache2/servercore-access.log "%a %t %>s %b"
</VirtualHost>
'''


def reload_apache():
    run(APACHECTL, "configtest")
    run(SYSTEMCTL, "reload", "apache2")


def check(config):
    import http.client

    class Local(http.client.HTTPSConnection):
        def connect(self):
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=4)
            try:
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
            except Exception:
                sock.close()
                raise

    checks = [
        ("root access guard", "/", 403),
        ("panel login page", "/" + config["path"] + "/", 200),
        ("unauthenticated status endpoint", "/" + config["path"] + "/api/status", 401),
    ]
    last_failure = "No HTTPS response was received"

    for attempt in range(5):
        for label, request_path, expected in checks:
            conn = None
            try:
                conn = Local(
                    config["domain"], config["port"], timeout=5,
                    context=ssl.create_default_context(),
                )
                conn.request("GET", request_path)
                response = conn.getresponse()
                status = response.status
                response.read()
                if status != expected:
                    raise ValueError("HTTP " + str(status) + "; expected " + str(expected))
            except (OSError, http.client.HTTPException, ValueError) as error:
                detail = str(error).strip() or type(error).__name__
                last_failure = (
                    label + ": " + type(error).__name__ + ": " + detail[:240]
                )
                break
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except OSError:
                        pass
        else:
            return

        if attempt < 4:
            time.sleep(2)

    raise ValueError("Local HTTPS verification failed: " + last_failure)


def acme(data, domain):
    names = data.get("acme", [])
    if domain in names:
        return
    vhosts = run(APACHECTL, "-S").lower()
    if domain in vhosts:
        raise ValueError("This host already appears in another Apache virtual host")
    aliases = re.findall(r"alias\s+(\S+)", vhosts)
    if any(fnmatch.fnmatchcase(domain, alias) for alias in aliases if "*" in alias or "?" in alias):
        raise ValueError("This host matches an existing Apache ServerAlias")
    names = names + [domain]
    for name in names:
        if not (is_domain(name) or is_public_ipv4(name)):
            raise ValueError("Invalid ACME hostname in saved state")
    text = f'''<VirtualHost *:80>
 ServerName {names[0]}
'''
    if len(names) > 1:
        text += " ServerAlias " + " ".join(names[1:]) + "\n"
    text += f''' DocumentRoot {WEB}
 <Directory {WEB}>
  Options None
  AllowOverride None
  Require all denied
 </Directory>
 <Directory {WEB}/.well-known/acme-challenge>
  Options None
  AllowOverride None
  Require all granted
 </Directory>
</VirtualHost>
'''
    previous = ACME.read_text() if ACME.exists() else None
    try:
        atomic(ACME, text)
        run(A2ENSITE, ACME.name)
        reload_apache()
    except Exception:
        if previous is None:
            run(A2DISSITE, ACME.name)
            ACME.unlink(missing_ok=True)
        else:
            atomic(ACME, previous)
        reload_apache()
        raise
    data["acme"] = names
    save(data)


def certbot_version():
    output = run(CERTBOT, "--version")
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", output)
    return tuple(map(int, match.groups())) if match else (0, 0, 0)


def issue(data, config):
    domain = config["domain"]
    ip_mode = is_public_ipv4(domain)
    if ip_mode:
        if domain != public_ipv4():
            raise ValueError("The IP-address certificate must be issued for this server's public IPv4 address.")
        if certbot_version() < (5, 4, 0):
            raise ValueError("IP-address SSL requires Certbot 5.4.0 or newer; update Certbot and retry.")
    else:
        require_dns(domain)
    acme(data, domain)
    args = [
        CERTBOT, "certonly", "--webroot", "--webroot-path", str(WEB),
        "--cert-name", certificate_name(domain),
        "--non-interactive", "--agree-tos", "--keep-until-expiring",
    ]
    email = os.environ.get("SERVERCORE_LE_EMAIL", "").strip()
    if email:
        args += ["--email", email]
    else:
        args += ["--register-unsafely-without-email"]
    if ip_mode:
        # Let's Encrypt IP certificates use the short-lived profile (160 hours).
        args += ["--ip-address", domain, "--preferred-profile", "shortlived"]
    else:
        args += ["-d", domain]
    try:
        proc = subprocess.run(
            args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=180,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("Let's Encrypt timed out. Check DNS, port 80 reachability and the administrator journal.") from None
    if proc.returncode:
        detail = (proc.stdout or "").strip()
        if len(detail) > 1400:
            detail = detail[-1400:]
        raise ValueError("Let's Encrypt could not issue or renew SSL. " + (detail or "Certbot returned an error."))
    expiry = certificate_info(domain)
    if not expiry:
        raise ValueError("Certbot finished, but the certificate is missing, expired or does not match the requested host.")
    remember_issued(data, domain)
    return expiry


def remember_issued(data, domain):
    issued = data.get("issued", [])
    if not isinstance(issued, list):
        issued = []
    if domain not in issued:
        issued.append(domain)
    data["issued"] = sorted(set(x for x in issued if isinstance(x, str)))
    save(data)


def known_cert_domains(data, current_domain):
    values = {current_domain}
    for key in ("acme", "issued"):
        items = data.get(key, [])
        if isinstance(items, list):
            values.update(x for x in items if isinstance(x, str))
    result = []
    for domain in values:
        try:
            valid({"domain": domain, "port": 20000, "path": "aB12cdEf90"})
        except ValueError:
            continue
        result.append(domain)
    return sorted(result)


def enable_panel_site():
    """Enable the panel VirtualHost once, without replacing an unexpected entry."""
    enabled = SITES_ENABLED / CONF.name
    if enabled.is_symlink():
        if enabled.resolve() != CONF.resolve():
            raise RuntimeError("Apache panel site is enabled from an unexpected configuration file")
        return
    if enabled.exists():
        raise RuntimeError("Apache panel site entry exists but is not a symlink")

    run(A2ENSITE, CONF.name)
    if not enabled.is_symlink() or enabled.resolve() != CONF.resolve():
        raise RuntimeError("Apache did not enable the ServerCore panel virtual host")


def apply_config(config):
    atomic(CONF, render(config))
    enable_panel_site()
    reload_apache()
    check(config)


def expire(data):
    pending = data.get("pending")
    if pending and time.time() >= pending.get("until", 0):
        old = valid(pending["old"])
        apply_config(old)
        data["current"] = old
        write_access_file(old)
        data.pop("pending", None)
        save(data)
    return data


def handle(request):
    op = request.get("op")
    if op == "usage":
        groups = {}
        for label, path in (("MySQL","/var/lib/mysql"), ("Logs","/var/log"),
                            ("Web","/var/www"), ("Backups","/var/backups")):
            try:
                if Path(path).is_symlink() or os.stat(path).st_dev != os.stat("/").st_dev:
                    continue
                groups[label] = int(run("/usr/bin/du", "-sx", "-B1", "--", path,
                                        timeout=4).split()[0]) / 1024**3
            except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError):
                continue
        return {"groups": groups}
    if op == "install":
        from upgrade import validate
        tag = request.get("tag")
        validate(tag)
        if state().get("pending"):
            raise ValueError("Confirm pending access settings first")
        run("/usr/bin/systemd-run", "--collect", "--unit=servercore-update",
            "--property=UMask=0077", "/usr/bin/python3", str(APP_DIR/"upgrade.py"), tag)
        return {"ok": True}
    if op == "set-password":
        password = request.get("password")
        expected_salt = request.get("expected_salt")
        expected_hash = request.get("expected_hash")
        if not isinstance(expected_salt, str) or not isinstance(expected_hash, str):
            raise ValueError("Invalid password update request")
        updated = set_password(password, expected_salt, expected_hash)
        return {"ok": True, **updated}
    data = expire(state())
    config = valid(data["current"])
    if op == "status":
        if request.get("url_only") is True:
            return {"url": url(config)}
        result = dict(config)
        result["url"] = url(config)
        result["pending"] = data.get("pending", {}).get("until")
        result["ssl"] = "Missing or invalid"
        result["expiry"] = "Unknown"
        current_expiry = certificate_info(config["domain"])
        if current_expiry:
            result["ssl"] = "Valid (certificate date)"
            result["expiry"] = current_expiry
        issued = []
        for domain in known_cert_domains(data, config["domain"]):
            if certificate_info(domain):
                issued.append(domain)
        result["issued"] = issued
        return result

    if op == "confirm":
        if not data.get("pending") or request.get("via") != url(config):
            raise ValueError("Open the new address and sign in before confirming")
        write_access_file(config)
        data.pop("pending", None)
        save(data)
        return {"ok": True}

    if op == "rollback":
        if data.get("pending"):
            old = valid(data["pending"]["old"])
            apply_config(old)
            data["current"] = old
            write_access_file(old)
            data.pop("pending", None)
            save(data)
        return {"ok": True, "url": url(data["current"])}

    if data.get("pending"):
        raise ValueError("Confirm or roll back the previous change first")

    if op == "issue":
        supplied = request.get("config", {})
        if not isinstance(supplied, dict):
            raise ValueError("Invalid access settings")
        domain = supplied.get("domain", config["domain"])
        target = valid({**config, "domain": domain})
        expiry = issue(data, target)
        if domain==config['domain']:
            reload_apache()
            check(config)
        return {"ok": True, "domain": target["domain"], "ssl_ready": True, "expiry": expiry}

    if op == "renew":
        expiry = issue(data, config)
        reload_apache()
        check(config)
        return {"ok": True, "url": url(config), "expiry": expiry}

    if op != "apply":
        raise ValueError("Unknown operation")

    new = valid(request.get("config", {}))
    if new == config:
        return {"ok": True, "url": url(config)}
    if new["port"] != config["port"]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("0.0.0.0", new["port"]))
    if new["domain"] != config["domain"] and not is_public_ipv4(new["domain"]):
        require_dns(new["domain"])
    if not certificate_info(new["domain"]):
        raise ValueError("A valid SSL certificate for this host is required. Issue SSL first.")
    data["pending"] = {"old": config, "until": time.time() + 300}
    data["current"] = new
    save(data)
    try:
        apply_config(new)
    except Exception:
        apply_config(config)
        data["current"] = config
        data.pop("pending", None)
        save(data)
        raise
    return {"ok": True, "url": url(new), "pending": True}


def initialize():
    if not WEB.is_dir():
        raise RuntimeError("ACME webroot is missing; run the installer first")
    host = os.environ.get("SERVERCORE_INITIAL_HOST", "").strip().lower()
    try:
        port = int(os.environ.get("SERVERCORE_INITIAL_PORT", ""))
    except ValueError:
        raise ValueError("Initial panel port is invalid") from None
    path = os.environ.get("SERVERCORE_INITIAL_PATH", "").strip()
    config = valid({"domain": host, "port": port, "path": path})
    if STORE.exists():
        existing = state()
        if valid(existing["current"]) != config:
            raise ValueError("ServerCore is already initialized with different access settings")
        expiry = issue(existing, config)
        apply_config(config)
        save(existing)
        return {"ok": True, "url": url(config), "expiry": expiry}
    data = {"current": config, "acme": [], "issued": []}
    save(data)
    expiry = issue(data, config)
    apply_config(config)
    write_access_file(config)
    save(data)
    return {"ok": True, "url": url(config), "expiry": expiry}


if __name__ == "__main__":
    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOCK_FILE, "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if len(sys.argv) > 1:
                command = sys.argv[1]
                if command == "init":
                    print(json.dumps(initialize()), flush=True)
                elif command == "renew-current":
                    renew_current()
                elif command == "expire":
                    expire(state())
                elif command == "rollback":
                    print(json.dumps(handle({"op": "rollback"})), flush=True)
                elif command == "set-password-cli":
                    set_password_cli()
                elif command == "change-port-cli":
                    change_port_cli()
                elif command == "change-path-cli":
                    change_path_cli()
                elif command == "ssl-manager-cli":
                    ssl_manager_cli()
                elif command == "migrate-cli":
                    remove_saved_password()
                    migrate_renewal()
                    migrate_legacy_state(quiet="--quiet" in sys.argv[2:])
                else:
                    raise ValueError("Unknown command")
            else:
                raw = sys.stdin.buffer.readline(4097)
                if len(raw) > 4096 or not raw.endswith(b"\n"):
                    raise ValueError("Invalid request")
                request = json.loads(raw)
                if not isinstance(request, dict):
                    raise ValueError("Invalid request")
                print(json.dumps(handle(request)), flush=True)
    except Exception as error:
        message = str(error) if isinstance(error, (ValueError, RuntimeError)) else "Administrator busy or operation failed; check journal"
        if len(sys.argv) > 1:
            print(message, file=sys.stderr)
            sys.exit(1)
        print(json.dumps({"error": message}), flush=True)
