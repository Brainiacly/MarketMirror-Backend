"""Set up or replace an administrator's authenticator, and issue new recovery codes.

Run from the backend folder with the administrator and their phone present:
    .venv/bin/python -m api.authenticator USERNAME

A new setup key is shown once for the phone. The change is saved only after a
current six-digit code from the phone is entered. The old phone, old codes and
open sessions stop working. Restart Market Mirror afterwards.
"""
import sys

from scripts.admin_accounts import main as accounts


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__)
        return 2
    accounts(['authenticator', argv[0]])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
