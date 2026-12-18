# ServerCore

**Linux monitoring for desktop and mobile** · `2.2.9` · [فارسی](README.fa.md)

Watch CPU, memory and disk usage every two seconds, inspect busy processes and review up to 30 days of history. ServerCore runs on Ubuntu and Debian with Python, SQLite, systemd and Apache.
Open **Explore** for device history, P95, previous averages and CSV. **Hardware** shows pressure, mounts and supported sensors. See [monitoring notes](V2.md#monitoring-in-227) for retention, alert rules and optional SMART checks.

![Live dashboard in Chrome with simulated metrics](docs/images/en-1440.jpg)

<details>
<summary>Mobile screenshots in English and Persian</summary>

<img src="docs/images/en-390.jpg" width="320" alt="Live dashboard in Chrome with simulated metrics"> <img src="docs/images/fa-390.jpg" width="320" alt="Live dashboard in Chrome with simulated metrics">

</details>

*Live dashboard in Chrome with simulated metrics* · [QA](TESTING.md)

[Install](#install) · [Update](#update) · [Telegram](#telegram-notifications) · [V2 guide](V2.md) · [Security](SECURITY.md)

## Dashboard and history

| View | What you can do |
| --- | --- |
| **Live** | Follow the last two minutes at two-second intervals. Refresh pauses in background tabs. |
| **1h · 6h · 24h · 7d · 30d** | Compare minimum, average and peak usage. Minute aggregates survive service restarts. |
| **Resource History** | Tap or hover for a timestamp. Select a legend item to hide its line and shaded area. |
| **Top Processes** | Sort the top ten processes by CPU or resident memory. 100% CPU represents the whole server. |
| **Storage** | Run a read-only scan, inspect large files and folders, and estimate time to full after a day of sustained growth. Restricted paths may be missing. |
| **Security** | Change your password, check SSL, review login history and sign out other sessions. |

New installations use a password only. If your previous installation requires a code, enter it and select the permanent removal option at sign-in to switch. Keep your password in a password manager. History is kept for up to 30 days with a 256 MiB active SQLite page target.

Use the sidebar on desktop or **More** on mobile for GitHub and Telegram. Switch between light and dark themes or English and Persian at any time.

## Update

The Live legend uses the current sample. Longer ranges show averages. CPU percentages use total host capacity, and RSS is shown as a share of installed RAM. See the [changelog](CHANGELOG.md).

Already running V2 with the new terminal menu? Run `sudo ServerCore`, choose **1 — Update**, review the commit and changed files, then press Enter at `[Y/n]` to install or type `n` to cancel. Older menus showing `[y/N]` require `y` for this update. The panel restarts when runtime files change. Sign in again after the update.

- **Option 1** fetches GitHub `main` over HTTPS without verifying a release signature. Since 2.2.9 the updater keeps previous files in memory only until local HTTPS passes. It creates no backup directory. An older updater may save one last backup during the transition.
- **Option 8 and web updates** require a signed release and a trusted key. See [update channels and limits](V2.md). Changes to the installer, dependencies and systemd units require separate deployment.

Source archives create a local Git history. Use the signed release channel on those installations. The main updater requires a checkout with shared upstream history.

## Install

Run this command on a **fresh Ubuntu or Debian server** with root access:

~~~bash
bash <(curl -fsSL https://raw.githubusercontent.com/Amiri04NG/servercore/main/install.sh)
~~~

The installer downloads and configures the development build from the `main` branch.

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

6. **Set your panel password.** Enter 12–128 characters containing uppercase and lowercase letters, a number and a supported symbol. Or press Enter to generate a strong password automatically. Confirm a manually entered password when prompted.

7. **Enter an email address (optional).** This can be used for Let's Encrypt certificate notices. Press Enter to skip.

8. **Review the firewall prompt.** With UFW enabled, the installer adds rules for TCP port 80 and your chosen panel port. If UFW is inactive, it asks whether to enable it. If you agree, it adds an SSH access rule before enabling the firewall. If you decline, UFW remains inactive; make sure your provider firewall allows the required ports.

9. **Wait for HTTPS setup and the health check.** The installer requests the TLS certificate, configures the services, starts ServerCore and checks that the panel is running.

10. **Save the installation details.** At the end, the installer displays the full panel URL and your initial password. Save the password securely. Sign in with the password only; there is no username.

> Before updating, save your password. The updated menu removes the legacy readable password file. Use option 3 if you forget it.

### Requirements and network access

- Ubuntu or Debian with systemd.
- Root privileges (or a sudo-enabled account).
- A public IPv4 address and outbound internet access.
- TCP **80** reachable from the internet for Let's Encrypt HTTP validation.
- The selected panel TCP port (20000–59999) allowed by both the server firewall and your hosting provider's firewall.
- For domain installations, an A record that resolves to the server's detected public IPv4 address.

> **Important:** Run the installer only for a fresh installation. If ServerCore is already installed, do not run the installation command again; use the update menu instead.

---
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
| 1. Update | Update the panel and verify HTTPS |
| 2. Login Information | Show the panel URL and port |
| 3. Change Password | Set a new panel password |
| 4. SSL Manager | Renew SSL or change the panel domain |
| 5. Change Panel Port | Change the HTTPS listening port |
| 6. Change Security Path | Change the private URL path |
| 7. Uninstall ServerCore | Permanently remove the panel, credentials, history and legacy automatic backups |
| 8. Signed Release | Install a verified release tag |
| 0. Exit | Close the menu |

## Telegram notifications

1. Open the ServerCore panel.
2. Go to **Notifications → Telegram**.
3. Enter your bot token and numeric Telegram user ID.
4. Start your bot in Telegram, save the settings and send a test message.

Choose thresholds, sign-in, sign-out and recovery alerts, then schedule reports in UTC. Save alert preferences separately from bot credentials. Enable **Include private panel URL in Telegram** only for a trusted recipient. Each alert then opens the relevant panel view. Otherwise the button opens the corresponding [guide](V2.md#telegram). Updates always link to GitHub.

Notifications and Security show the latest 10 events by day in local time. Select **Show all** for pages of 25, then choose a page or use Previous and Next.

Developer Telegram: [@Amiri04Bot](https://t.me/Amiri04Bot)

## Security notes

- Fresh installations use `/opt/ServerCore` for the application, private state and a separate ACME directory per installation. Older installations retain their original paths during updates.
- Use menu option 7 to uninstall. Removing the directory manually leaves system registrations in place. Shared certificates, unrelated files and shared services are preserved. An old ACME directory no longer blocks installation.
- Private runtime state and login information are stored in /opt/ServerCore/state.
- The password verifier uses mode 0600. The menu cannot recover the password.
- Never publish /opt/ServerCore/state, bot tokens, passwords, password hashes, private keys or TLS certificates in GitHub issues or commits.
- For a complete removal, choose **7 — Uninstall ServerCore** in the terminal menu and type `DELETE SERVERCORE`. Shared SSH and HTTP rules, shared certificates, system packages and manual backups are preserved.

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

**ServerCore · v2.2.9**

Built to make Linux server monitoring and management simpler.

</div>
