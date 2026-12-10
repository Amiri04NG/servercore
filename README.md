<!-- Release staging notice: Do not run the installer until the complete source release is committed to main. -->

# ServerCore

ServerCore is a lightweight Linux server monitoring panel with a bilingual English/Persian interface, Telegram alerts, password-protected access, configurable HTTPS address, and automatic TLS renewal.

## Features

- Live CPU, RAM, disk, uptime, hostname, operating-system and network-interface information.
- Telegram notifications when CPU, RAM or disk usage reaches the configured threshold.
- Password-protected web access with session expiry and login throttling.
- Changeable panel domain/IP, HTTPS port and random security path.
- Automatic rollback if a new panel address is not confirmed.
- Terminal menu: Update, Login Information, Change Password, SSL, Exit.
- No third-party Python packages are required.

## Installation

Supported targets: Ubuntu and Debian servers with systemd, root access, a public IPv4 address and outbound internet access.

Download the installer, inspect it, then run it as root:

```bash
curl -fsSL https://raw.githubusercontent.com/Amiri04NG/servercore/main/install.sh -o install.sh
less install.sh
sudo bash install.sh
```

The installer asks for a domain name or public IPv4 address. Leave the domain field blank to detect the server's public IPv4 address automatically. It then asks for an HTTPS port (or selects a free random port), generates a random security path and creates a strong initial password.

At the end, the installer prints the panel URL and initial password. Save the password securely; the panel stores only its password hash.

## Network requirements

- TCP port 80 must be reachable from the public internet for ACME HTTP-01 validation.
- The selected HTTPS panel port must be reachable from your IP addresses.
- When using a domain, its DNS A record must point directly to this server's public IPv4 address. Remove conflicting AAAA records and disable proxy/CDN mode during certificate issuance.
- If UFW is installed, the installer adds allow rules for TCP port 80 and the selected panel port. If your hosting provider has a separate firewall, open the same ports there.

## TLS certificates

For domain names, ServerCore uses Let's Encrypt certificates and schedules renewal checks twice daily.

For a public IPv4 address, ServerCore requests a Let's Encrypt IP-address certificate using the `shortlived` profile. These certificates are valid for 160 hours and require Certbot 5.4.0 or newer with webroot IP support. ServerCore checks for renewal twice daily and reloads Apache after successful renewal.

References:
- https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability
- https://letsencrypt.org/2026/03/11/shorter-certs-certbot

## Terminal menu

After installation, open the menu with:

```bash
sudo servercore
```

1. **Update** — backs up the application source, fetches the latest `main` branch and restarts the panel.
2. **Login Information** — displays the panel URL and username. Passwords are stored as secure hashes and cannot be recovered in plain text.
3. **Change Password** — sets a new 15-character password.
4. **SSL** — checks and renews the active certificate.
5. **Exit**

If you lose the password, use **Change Password** from the root terminal menu.

## Data and privacy

Application files are installed in `/opt/servercore`. Runtime configuration, password hashes, Telegram credentials and panel access state are stored outside the Git repository in `/var/lib/servercore`.

Do not commit runtime state, `.env` files, access tokens, bot tokens, passwords, private keys, certificates, or server-specific configuration.

## Architecture

- `server.py` — unprivileged monitoring and web application process.
- `admin.py` — privileged Apache and certificate manager, invoked through a permission-restricted systemd Unix socket.
- `index.html`, `login.html` — web interface.
- `systemd/` — service, socket and timer units.
- `install.sh` — initial installation and setup.
- `servercore` — root terminal management menu.

## Development checks

```bash
python3 -m py_compile server.py admin.py
bash -n install.sh servercore
```

## Security notes

The panel is designed for a dedicated Linux server. Keep the operating system, Apache and Certbot updated. Use a strong password, restrict the HTTPS port at the firewall where practical, and never share the contents of `/var/lib/servercore`.
