<div align="center">

![ServerCore dashboard preview](docs/images/servercore-dashboard.svg)

[English](README.md) · [فارسی](README.fa.md)

</div>

> **2.0.0-dev** · The main installer now includes the V2 dashboard, 30-day history, storage analysis, optional TOTP and Telegram reports. Test on a fresh VPS first. Terminal option 1 installs main after confirmation without release signature verification. Option 9 and web updates require a trusted signing key. [Details](V2.md)

## Install

Run this command on a **fresh Ubuntu or Debian server** with root access:

~~~bash
bash <(curl -fsSL https://raw.githubusercontent.com/Amiri04NG/servercore/main/install.sh)
~~~

The installer downloads and configures the latest ServerCore release from this repository.

### Step-by-step installation

1. **Connect to your server over SSH.** Sign in as root. If you are using a sudo-enabled account, switch to root first:

   ~~~bash
   sudo -i
   ~~~

2. **Run the installation command** shown above. Keep the SSH session open until the installer finishes.

3. **Wait for prerequisites to install.** ServerCore installs the required packages automatically, including Apache, Python, Git, UFW and Certbot (through Snap).

4. **Choose the panel address.** Enter your domain name or the server's public IPv4 address. Leave the field empty to use the public IPv4 detected by the installer.

   - If you use a domain, create an A record pointing to this server's public IPv4 before installing.
   - The domain must resolve to this server only. Remove conflicting DNS records (including an incorrect AAAA record) and disable DNS proxying during certificate issuance.
   - If you enter an IP address, it must match the public IPv4 detected by the installer.

5. **Choose an HTTPS port.** Enter an unused port between **20000 and 59999**, or press Enter to let the installer select a random available port.

6. **Set your panel password.** Enter exactly 10 characters containing uppercase and lowercase letters, a number and a supported symbol. Or press Enter to generate a strong password automatically. Confirm a manually entered password when prompted.

7. **Enter an email address (optional).** This can be used for Let's Encrypt certificate notices. Press Enter to skip.

8. **Review the firewall prompt.** The installer adds rules for TCP port 80 and your chosen panel port. If UFW is inactive, it asks whether to enable it. If you agree, it adds an SSH access rule before enabling the firewall. If you decline, UFW remains inactive; make sure your provider firewall allows the required ports.

9. **Wait for HTTPS setup and the health check.** The installer requests the TLS certificate, configures the services, starts ServerCore and checks that the panel is running.

10. **Save the installation details.** At the end, the installer displays the full panel URL and your initial password. Save the password securely. Sign in with the password only; there is no username.

### Requirements and network access

- Ubuntu or Debian with systemd.
- Root privileges (or a sudo-enabled account).
- A public IPv4 address and outbound internet access.
- TCP **80** reachable from the internet for Let's Encrypt HTTP validation.
- The selected panel TCP port (20000–59999) allowed by both the server firewall and your hosting provider's firewall.
- For domain installations, an A record that resolves to the server's detected public IPv4 address.

> **Important:** Run the installer only for a fresh installation. If ServerCore is already installed, do not run the installation command again; use the update menu instead.

---

# ServerCore

**ServerCore** is a lightweight, responsive Linux server monitoring panel. It provides live resource metrics, server information and optional Telegram alerts, with a secure HTTPS interface.

## Features

- **Live monitoring:** CPU, RAM and disk usage with a live resource history chart.
- **Server information:** hostname, public IP, operating system, CPU, memory, disk capacity, free disk space and uptime.
- **Telegram notifications:** alerts when CPU, RAM or disk usage reaches the configured threshold (80% by default).
- **Secure access:** password login with optional TOTP, protected sessions and a randomly generated private panel path.
- **HTTPS:** TLS certificate setup and automated renewal.
- **Terminal manager:** update, view login details, change the password, manage SSL, change the panel port or security path, and uninstall.
- **Responsive interface:** designed for mobile and desktop, with dark and light themes.
- **Two interface languages:** the panel opens in English by default. Use the language control to switch to Persian; the selection is remembered in that browser.

## After installation

Open the ServerCore terminal menu:

~~~bash
sudo ServerCore
~~~

The lowercase command also works:

~~~bash
sudo servercore
~~~

### Terminal menu

| Option | Action |
|---|---|
| 1. Update | Back up and update an existing installation |
| 2. Login Information | Show the panel URL and saved login password |
| 3. Change Password | Set a new panel password |
| 4. SSL Manager | Renew SSL or change the panel domain |
| 5. Change Panel Port | Change the HTTPS listening port |
| 6. Change Security Path | Change the private URL path |
| 7. Uninstall ServerCore | Remove ServerCore and its services |
| 8. Exit | Close the menu |

**Updating an existing server:** run the menu command above and select **1 — Update**. Do not run the fresh-install command on a server that already has ServerCore installed.

## Telegram notifications

1. Open the ServerCore panel.
2. Go to **Notifications → Telegram Bot**.
3. Enter your bot token and numeric Telegram user ID.
4. Start your bot in Telegram, save the settings and send a test message.

Developer Telegram: [@Amiri04Bot](https://t.me/Amiri04Bot)

## Security notes

- Application files are stored in /opt/servercore.
- Private runtime state and login information are stored in /var/lib/servercore.
- The saved login information file is root-only (mode 0600).
- Never publish /var/lib/servercore, bot tokens, passwords, password hashes, private keys or TLS certificates in GitHub issues or commits.
- For a complete removal, choose **7 — Uninstall ServerCore** in the terminal menu and follow its confirmation prompt.

## 💖 Support ServerCore

If ServerCore is useful to you, you can support its continued development:

**[Donate with NOWPayments](https://nowpayments.io/donation/AliNG)**

## Links

- **GitHub:** [Amiri04NG/ServerCore](https://github.com/Amiri04NG/servercore)
- **Telegram:** [@Amiri04Bot](https://t.me/Amiri04Bot)
- **Security policy:** [SECURITY.md](SECURITY.md)
- **Test checklist:** [TESTING.md](TESTING.md)

---

<div align="center">

**ServerCore · v1.1.9**

Built to make Linux server monitoring and management simpler.

</div>
