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
- Change the panel password in the web UI, then run `sudo ServerCore` → `2` and verify the menu displays the URL without a password. Sign in with the new password and verify the old one fails.
- Change the password from the terminal menu and verify the new password works in the browser.
- Run the SSL option from the menu and verify that the certificate status/expiry is reported.
- Reboot the test VPS and confirm the panel returns automatically.
- Test Update only after the complete source has been published to GitHub `main`.
- Test option 7 only on a disposable VPS; it permanently removes ServerCore runtime data and credentials.

## Useful diagnostics

```bash
journalctl -u servercore.service -n 100 --no-pager
journalctl -u servercore-admin@.service -n 100 --no-pager
journalctl -u apache2 -n 100 --no-pager
apache2ctl configtest
```

Do not paste tokens, passwords, private keys or the contents of `/opt/ServerCore/state or /var/lib/servercore` into public issues or chats.

## Automated checks

The validation workflow runs Python, Node and Chrome tests. Browser fixtures contain simulated data, including the three README screenshots. The installer matrix uses Ubuntu 22.04 and 24.04 and Debian 12 and 13. Each container runs two installation and removal cycles from an archive, with the network disabled. Apache, the Python service, local HTTPS checks, the system account and filesystem changes are real. Dependencies are preinstalled. Test fixtures replace public IP discovery, Certbot, service management, package detection and the firewall. These checks do not cover public ACME, reboot, a live firewall or delivery to Telegram.

Bandit checks the five runtime modules for high severity findings with at least medium confidence. ShellCheck checks for errors. Review lower severities separately before signing. These tools do not constitute an independent security audit.

## Continuous sampling

From an isolated Linux checkout with Python 3, run the following for 24 hours. Keep the process running throughout. Standard error records a heartbeat every minute. Standard output contains the final JSON only after all samples finish.

```bash
python3 tools/check_live.py --samples 43200 >soak.json 2>heartbeat.log
```

Check for at least 99% valid samples, P95 CPU and RAM error at most two percentage points, stable memory and no prolonged gaps. The test samples the local host and uses temporary storage. It excludes HTTP traffic, Apache, TLS and notifications. Use 129600 samples for 72 hours. An accelerated database replay tests retention separately.

## Container resource comparison

Run `python3 tools/idle_bench.py` on a disposable Linux Docker host with cgroup v2 and OpenSSH. For a CI run, include `[idle-benchmark]` in a main commit message. Images are pulled before measurement. Retain the reported digests because upstream tags move. Each container runs alone with internal networking only, two CPUs and a 1 GiB limit. After the listener opens, allow 15 seconds of warm-up and collect 30 readings at two-second intervals. CPU is the fraction of one logical CPU. Memory is cgroup usage less inactive file cache. Peak is the highest sampled value.

These are idle process costs at native settings. Beszel runs as a disconnected agent without its hub. ServerCore excludes Apache. No dashboard sessions or host mounts are provided. Do not extrapolate to production performance or equivalent collection workloads.

## Maintainer release

Run the continuous test against the exact release code. Review the report and heartbeat, complete the VPS checks above and confirm the GitHub workflow passed. Use an annotated SSH-signed tag matching VERSION on the verified main commit. Push the tag from the signing workstation. Use an independently verified allowed-signers file with identity `servercore` as described in [V2.md](V2.md).

From the same checkout run `bash tools/release.sh soak.json /path/to/allowed_signers`. The report is local evidence and must be checked by the maintainer against the tested revision. The script checks the numbers, remote tag signature, commit and validation status. Only append `--publish` to publish the archive, SHA-256 checksum and changelog with GitHub CLI. Never upload the private key.

## Idle measurements for 2.2.7

[Run 50275853589](https://github.com/Amiri04NG/servercore/actions/runs/50275853589/job/155069453169) measured each process for about one minute on one Ubuntu runner. The job log includes the exact image digests. Results are one observation per image with the limitations described above.

| Container | One CPU | Mean MiB | Peak MiB |
| --- | ---: | ---: | ---: |
| ServerCore without Apache | 0.105% | 21.97 | 22.05 |
| Beszel disconnected agent only | 0.002% | 3.85 | 4.04 |
| Glances web | 0.387% | 64.65 | 64.98 |
| Netdata | 1.227% | 103.84 | 108.34 |
