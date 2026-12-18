# Administrator and authenticator enrollment

See [Authenticator.txt](Authenticator.txt) and [TEAM-HANDOFF.md](TEAM-HANDOFF.md).
Each administrator has a separate account, password, TOTP setup key and one-time recovery codes.
The existing administrator adds teammates from Settings & security > Account security: administrator accounts.
Each teammate completes first sign-in with their temporary password and their own authenticator.
The encryption key is `MM_AUTH_KEY` in the private backend `.env`; keep the existing key and backup securely.
Older `MM_ADMIN_TOTP_SECRET` settings remain supported for existing accounts; do not replace them to add another person.
For a fresh local installation only, use `python -m scripts.init_local_admin` before starting the app.
