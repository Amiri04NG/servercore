# Security Policy

Do not publish credentials, tokens, private keys, certificates, saved passwords, server addresses or exploit details in public issues.

Before sharing logs or configuration, remove all secrets and server-specific values. Never upload `/var/lib/servercore`, `.env` files, `login-info.json`, password hashes, certificates or private keys.

The terminal menu can display the panel password. To support this, the current password is stored in `/var/lib/servercore/login-info.json` with owner `root:root` and mode `0600`. This is readable by root only; anyone with root access can retrieve it. The password hash is stored separately for login verification.

For a suspected vulnerability, contact the project maintainer privately through the GitHub profile associated with this repository.
