# ServerCore

ServerCore is a lightweight Linux server monitoring panel with a bilingual English/Persian interface, Telegram alerts, password-protected access, configurable HTTPS access and automatic TLS renewal.

## Features

- Live CPU, RAM, disk, uptime, hostname, operating-system and local network information.
- Telegram notifications when CPU, RAM or disk usage reaches the configured threshold.
- Password-only panel login, session expiry and login throttling.
- HTTPS access through a user-provided domain or the server's public IPv4 address.
- Automatic DNS validation for domains before requesting a certificate.
- Secure random HTTPS port and a 10-character random security path.
- Strong generated 10-character initial password.
- Automatic service startup after reboot and health checks after installation.
- Terminal management menu for updates, login details, password changes, SSL renewal and complete removal.
- Python standard library only; system packages are installed by the installer.

## Supported systems

- Ubuntu or Debian with systemd.
- Root access and outbound internet access.
- A public IPv4 address. For a domain, its DNS A record must point to this server.

## Installation

ServerCore's one-command installer is for a **fresh installation** on Ubuntu or Debian with systemd. It refuses to overwrite an existing ServerCore installation or its runtime state. For an existing installation, use the **Update** option in the terminal menu.

Run this command from a root shell. If you are not root, enter one first with `sudo -i`:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/Amiri04NG/servercore/main/install.sh)
```

The installer:

1. Checks the operating system and installs Python, Apache, Git, OpenSSL, UFW and supporting tools.
2. Installs Certbot 5.4.0 or newer.
3. Asks for a domain name or public IPv4 address. Leave the field blank to detect the server's public IPv4 address.
4. For a domain, checks that DNS resolves only to the server's public IPv4 address. Remove conflicting AAAA records and disable DNS proxying during certificate validation.
5. Offers a secure random free HTTPS port or accepts a manual port from 20000 to 59999.
6. Generates a 10-character random security path and a strong initial password.
7. Requests and verifies the TLS certificate, configures Apache, creates the systemd services and timers, configures tagged firewall rules, and runs an HTTPS health check.
8. Displays the installation details in a blue summary box, with the panel address, port, security address, full login URL and initial password shown on separate lines.

If UFW is inactive, the installer asks before enabling it. If enabled, it adds an allow rule for the detected SSH port before turning the firewall on. If your hosting provider has a separate firewall, allow TCP 80 and the selected panel port there as well.

Keep the initial password private. It is also saved in a root-only file so the **Login Information** menu option can display it later.

### TLS certificate behavior

- **Domain:** Let's Encrypt DNS/HTTP validation is used after DNS has been checked.
- **Public IPv4:** Let's Encrypt IP-address certificates use the `shortlived` profile and are valid for 160 hours. This requires Certbot 5.4.0 or newer with webroot IP support. The ServerCore renewal timer checks twice daily and reloads Apache after successful renewal.
- TCP port 80 must be reachable from the public internet for HTTP-01 validation.

Official references:
- https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability
- https://letsencrypt.org/2026/03/11/shorter-certs-certbot

## Terminal menu

After installation, run:

```bash
sudo ServerCore
```

The lowercase alias `sudo servercore` is also installed.

Menu options:

1. **Update** — checks and installs missing system prerequisites (Apache, Python, Git, OpenSSL, UFW, Snap and Certbot 5.4.0+), creates a source backup, validates the downloaded release, migrates older 32-character security paths to 10 characters, updates systemd units and restarts ServerCore.
2. **Login Information** — displays the panel URL, host, port, security path and password.
3. **Change Password** — changes the panel password (exactly 10 characters, with uppercase, lowercase, a number and a symbol). Press Enter to generate a strong password automatically, or enter one manually.
4. **SSL Manager** — renews the current certificate or changes the panel domain and obtains a matching certificate.
5. **Change Panel Port** — chooses a free random port or accepts a manual port, updates UFW rules and prints the new panel URL.
6. **Change Security Path** — generates a new 10-character path or accepts a manual one.
7. **Uninstall ServerCore** — removes the panel, runtime state, ServerCore services, Apache site configuration, ServerCore certificates and tagged firewall rules. It requires typing `DELETE SERVERCORE`.
8. **Exit** — closes the menu.

The panel has no username; login uses the password only.

The terminal menu uses a six-row ANSI Shadow-style blue ServerCore logo matching the original BackPack banner lettering, with red option numbers, bold white option titles, gray descriptions and separator, plus a clean white selection prompt with a green block cursor. It displays the ServerCore version, Telegram contact `@Amiri04Bot`, and the project GitHub repository. The web panel sidebar also links to Telegram and GitHub. On the first launch after updating from an older release, the terminal menu automatically migrates the old 32-character security path and prints the new panel URL.

## Password storage

The password hash is stored in `/var/lib/servercore/password-v2.json` and is readable only by the `servercore` service account and root. To support the requested **Login Information** menu option, the current password is also stored in `/var/lib/servercore/login-info.json`, owned by root with mode `0600`. Only root can read that file. Anyone with root access to the server can therefore read the password; protect root access accordingly. The password file is outside the Git repository and is removed by the uninstaller.

## Runtime data and privacy

- Application source: `/opt/servercore`
- Runtime configuration and credentials: `/var/lib/servercore`
- ACME webroot: `/var/www/servercore-acme`
- Apache configuration: `/etc/apache2/sites-available/servercore-panel.conf` and `servercore-acme.conf`

Runtime configuration, Telegram bot credentials, Telegram user IDs, password hashes, saved passwords, private keys and certificates are never part of the Git source release.

## Development checks

```bash
python3 -m py_compile server.py admin.py
bash -n install.sh servercore uninstall.sh
```

## Security

Keep Ubuntu/Debian, Apache and Certbot updated. Use a strong password and restrict the HTTPS port at the firewall where practical. Do not publish `/var/lib/servercore`, `.env` files, access tokens, bot tokens, passwords, private keys or certificates. See [SECURITY.md](SECURITY.md).

## Support the Developer

If ServerCore is useful to you, you can support its continued development:

[Donate via NOWPayments](https://nowpayments.io/donation/AliNG)
