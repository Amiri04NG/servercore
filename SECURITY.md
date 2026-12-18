# Security Policy

Do not publish credentials, tokens, private keys, certificates, saved passwords, server addresses or exploit details in public issues.

Before sharing logs or configuration, remove all secrets and server-specific values. Never upload `/opt/ServerCore/state`, automatic backups, `/var/lib/servercore`, `.env` files, `login-info.json`, password hashes, certificates or private keys.

New passwords use a salted PBKDF2 verifier. Keep the installation password in a password manager. Running the updated ServerCore menu removes the previous login-info.json once the verifier format is checked. Option 3 resets access. Check older backups separately for readable credentials.

For a suspected vulnerability, contact the project maintainer privately through the GitHub profile associated with this repository.
