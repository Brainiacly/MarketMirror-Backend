# Installation

Requirements: Python 3.13 (64-bit), Node.js 22.16 or later within version 22, MySQL Server 8.4 with `mysql` and `mysqldump` on the PATH.

1. From `backend/`, run `py -3.13 scripts/setup.py` on Windows or `python3 scripts/setup.py` on Ubuntu.
2. Run `npm ci`, then `.venv\Scripts\python.exe -m playwright install chromium` if you want the browser tests.
3. New database: run the three scripts in `db/` as a MySQL administrator (`db/README.md`) and copy the two generated passwords into `.env`.
   Existing database: nothing to run; the server upgrades it when it starts.
4. Set up the authenticator (`docs/Authenticator.txt`), then start with `python start.py`.
