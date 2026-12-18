# Security Policy

Do not publish credentials, tokens, private keys, certificates, saved passwords, server addresses or exploit details in public issues.

Before sharing logs or configuration, remove all secrets and server-specific values. Never upload `/opt/ServerCore/state`, automatic backups, `/var/lib/servercore`, `.env` files, `login-info.json`, password hashes, certificates or private keys.

New passwords use a salted PBKDF2 verifier. Keep the installation password in a password manager. Running the updated ServerCore menu removes the previous login-info.json once the verifier format is checked. Option 3 resets access. Check older backups separately for readable credentials.

For a suspected vulnerability, contact the project maintainer privately through the GitHub profile associated with this repository.

## Review scope for 2.2.8

Notification settings and test requests explicitly validate body length and JSON type, including under optimized Python. The CI regression test uses a mock sender. Temporary IPv4 binds in the administrator module check port availability. The HTTP application binds to loopback. SQL identifiers in monitoring queries come from fixed internal choices and filter values use parameters. Outbound requests use application-defined endpoints or the administrator-configured public IP lookup. Keep service environment overrides under administrator control.

Review subprocess arguments, URL destinations and dynamic SQL again when modifying these modules. Static scan results alone cannot establish that a deployment is secure.
