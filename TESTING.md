# Fresh-server test checklist

Run this test on a new Ubuntu/Debian VPS, not on the production server.

## Before installation

- Confirm the server has a public IPv4 address and outbound internet access.
- If testing with a domain, set its A record to the server's public IPv4 address and remove conflicting AAAA records/proxying.
- Ensure TCP 80 and the chosen panel port can be reached through the provider firewall.
- Extract the release archive and run `sudo bash install.sh` from the extracted source directory.

## Installation checks

- The installer identifies Ubuntu/Debian and installs its prerequisites.
- A domain is DNS-validated, or the public IPv4 address is selected/detected.
- A free random port is suggested; a manual port is accepted only if it is valid and available.
- A 32-character security path and strong initial password are generated.
- TLS issuance succeeds and the local HTTPS health check passes.
- The installer prints the final panel URL and password.

## Runtime checks

```bash
systemctl is-active servercore.service
systemctl is-active servercore-admin.socket
systemctl is-active apache2
systemctl is-active servercore-admin-expire.timer
systemctl is-active servercore-certbot-renew.timer
```

- Open the printed URL and sign in with the generated password.
- Check CPU, RAM, disk and server information update.
- Open Telegram settings and test only with a test bot/token you control.
- Change the panel password in the web UI, then run `sudo ServerCore` → `2` and verify the menu shows the updated password.
- Change the password from the terminal menu and verify the new password works in the browser.
- Run the SSL option from the menu and verify that the certificate status/expiry is reported.
- Reboot the test VPS and confirm the panel returns automatically.
- Test Update only after the complete source has been published to GitHub `main`.
- Test option 6 only on a disposable VPS; it permanently removes ServerCore runtime data and credentials.

## Useful diagnostics

```bash
journalctl -u servercore.service -n 100 --no-pager
journalctl -u servercore-admin@.service -n 100 --no-pager
journalctl -u apache2 -n 100 --no-pager
apache2ctl configtest
```

Do not paste tokens, passwords, private keys or the contents of `/var/lib/servercore` into public issues or chats.
