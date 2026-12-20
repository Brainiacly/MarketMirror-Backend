# /scripts/setup_authenticator.py
"""Kept for older instructions: sets up (or replaces) the authenticator for the original admin account. Use scripts.admin_accounts to add accounts for other administrators."""
from scripts.admin_accounts import main

if __name__ == '__main__':
    main(['authenticator', 'admin'])
