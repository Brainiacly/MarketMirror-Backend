# Market Mirror — final full-version team handoff

This release uses the working full Market Mirror application as its base, not the Week 1 prototype's simulated backend. Week 1 supplies the visual design: navy and gold header, light blue/green background, white cards, consistent controls, responsive navigation and administrator sidebar. Home is the new landing page; Compare is the actual calculator; Results appears once a comparison exists. The public site and backend remain two separate Git repositories.

## 1. Architecture and repository locations

| Component | Location | Purpose |
|---|---|---|
| Frontend source | https://github.com/Brainiacly/MarketMirror | Public HTML, CSS, JavaScript and static assets |
| Public website | https://brainiacly.github.io/MarketMirror/ | GitHub Pages; deployed by successful Actions workflow after a push to `main` |
| Backend source | https://github.com/Brainiacly/MarketMirror-Backend | Private Python API, administrator pages, model/data processing, SQL and tests |
| Production backend | OVHCloud Ubuntu VPS, `142.44.240.172` | Runs the API and administrator site, behind HTTPS |
| Server checkout | `/opt/market` | Existing backend Git checkout |
| Systemd service | `marketmirror.service` | Starts the tested backend and its background workers |
| Database | MySQL 8.4, local to the backend | Separate app and test schemas; production data never lives on GitHub |

The frontend calls the backend API via HTTPS. The administrator footer link opens the backend's protected login page. GitHub stores source and history, not the running Python service. A successful frontend push can publish automatically; a backend push is only a source update until the server pulls it and the service restarts successfully.

## 2. Install on a Windows development computer

Install Git, Python 3.13 (64-bit), Node.js 22 (at least 22.16.0), and MySQL Community Server 8.4. Install MySQL Workbench if preferred. Use MySQL Installer/Windows services to start MySQL. Ensure `mysql` and `mysqldump` are on PATH (typically `C:\Program Files\MySQL\MySQL Server 8.4\bin`). Open a fresh PowerShell after editing PATH. Verify:

```powershell
git --version
py -3.13 --version
node --version
npm.cmd --version
mysql --version
mysqldump --version
```

The project owner must grant each teammate GitHub access to the private backend and appropriate contribution access to the frontend. Clone both repositories into a common parent directory; do not initialize nested Git repositories inside one another. For teammates using existing clones, check `git status` and save their work first. Once the project owner has published this release, use:

```powershell
New-Item -ItemType Directory -Force "$HOME\source\repos\market-mirror" | Out-Null
Set-Location "$HOME\source\repos\market-mirror"
git clone https://github.com/Brainiacly/MarketMirror.git frontend
git clone https://github.com/Brainiacly/MarketMirror-Backend.git backend
Set-Location .\backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd ci
.\.venv\Scripts\python.exe -m playwright install chromium firefox webkit
```

For an installation from the supplied ZIP before the release is published, extract it and work from its `market-mirror` folder; it contains both complete source trees, but no Git histories or credentials. To contribute, overlay the reviewed source files onto the appropriate existing Git clones or have the project owner publish the release first. Do not create a new unrelated history or replace `.git`, `.env`, or `runtime`.

## 3. Create a NEW local MySQL database

Run this only on your own machine if the application accounts and schemas do not already exist. Do not run the new-install script on the OVHCloud server or on a populated local database. From the backend folder, sign in to the local MySQL shell as the database administrator:

```powershell
mysql -u root -p
```

Enter the local MySQL root password when prompted. At `mysql>` run:

```sql
source db/01_database_and_tables.sql;
source db/02_views_procedures.sql;
source db/03_seed.sql;
exit;
```

These three rebuild scripts (described in `db/README.md`) create both local schemas and every table, the two loopback accounts with random passwords (shown once; save both privately), the reporting views and procedures, and the reference rows the application needs, then show the row counts. No fake market data or hard-coded administrator password is inserted. File 01 drops and recreates both databases: never run it on an existing installation. MySQL Workbench users can open and run the three files in order.

Copy the template, then open it privately in a text editor:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Set the following in `.env`, replacing the placeholders with your two generated MySQL passwords. Preserve all other necessary defaults. If a password contains special characters, use dotenv quoting as appropriate (single quotes for literal text, escaping embedded single quotes). Never paste your credentials into a commit, screenshot, team chat or issue.

```dotenv
MM_DEPLOYMENT=development
MM_DATABASE_TARGET=local
MM_DB_HOST=127.0.0.1
MM_DB_PORT=3306
MM_DB_NAME=marketmirror
MM_DB_USER=marketmirror_app
MM_DB_PASSWORD=<YOUR_LOCAL_APP_DATABASE_PASSWORD>
MM_TEST_DB_HOST=127.0.0.1
MM_TEST_DB_PORT=3306
MM_TEST_DB_NAME=marketmirror_test
MM_TEST_DB_USER=marketmirror_test
MM_TEST_DB_PASSWORD=<YOUR_LOCAL_TEST_DATABASE_PASSWORD>
MM_ADMIN_PASSWORD=
MM_ADMIN_TOTP_SECRET=
MM_AUTH_KEY=
MM_PUBLIC_FRONTEND_ORIGIN=https://brainiacly.github.io
MM_LOCAL_FRONTEND_ORIGIN=http://127.0.0.1:5173
MM_STRICT_STARTUP=true
MM_DISABLED_TESTS=
MM_DISABLED_JS_TESTS=
```

Keep the fresh-admin password, authenticator secret and encryption-key entries blank for the next step. A test database is required by the startup gate; its account must never have access to the application database. Do not use the MySQL root user as the app user. Never copy production `.env` to a teammate's computer.

## 4. Create your first local administrator and launch

From `backend` in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m scripts.init_local_admin
.\.venv\Scripts\python.exe -m scripts.local_dev
```

The first command generates a temporary password for the local `admin` account and prepares the private authenticator-encryption key in `.env`. It does not overwrite an existing admin account or connect to a remote DB. The password is displayed once and expires after 72 hours. Save it privately. If an existing account was detected, use that account instead; do not reset it. The second command runs the real startup checks, starts the Python API on `127.0.0.1:8000` and serves the sibling frontend on `127.0.0.1:5173` with an in-memory local API configuration. It does not edit the production frontend configuration in Git. Leave the PowerShell window open; Ctrl+C stops the local launcher. Use the explicit loopback URLs rather than mixing `localhost` and `127.0.0.1`.

- Public frontend: http://127.0.0.1:5173/
- API health: http://127.0.0.1:8000/api/health
- Admin login: http://127.0.0.1:8000/admin/login (also available from the local site's footer)

First login: enter `admin` and the temporary password. On First sign-in setup, choose a unique password of at least 15 characters, add a time-based account in Microsoft Authenticator or Google Authenticator using the displayed key (six digits, 30 seconds), and submit the current code. Save the one-time recovery codes offline. On future visits enter username/password, then the new six-digit authenticator code. If a code was just used, wait for the next one. Local and production accounts are independent; don't reuse their keys. If the temporary password expires before first login, have an authorized operator recover the local account using `scripts.admin_accounts` and `docs/Authenticator.txt`; do not wipe a populated database. Do not use a shared secret or development bypass.

To start the backend alone, from its folder run `.\.venv\Scripts\python.exe start.py`. This does not serve the public frontend. Use the integrated local launcher for ordinary development.

## 5. Populate real market data, use the website, and test

A fresh database contains no observations or approved forecasts. Sign in as local admin, open Data management (or Dashboard), select **Update data** and review its progress and per-source coverage. The actual full application downloads Zillow, Freddie Mac/BLS/FHFA through FRED, and Shiller data, validates them, archives the original data and publishes prepared observations. Review any failures and held revisions. Do not assume that a completed job means every source loaded; the source logs and Status page show what was retained or missing.

After historical data is available, open Home, then Compare. Choose a valid starting year, available cash and investment period, continue to the separate Assumptions step, review or optionally edit the market-based values, then select Compare to calculate. Results provides the graphs, tables, pinned scenario comparison and PDF/spreadsheet/report functions supported by the full application. For forecasts: Admin > Model management > Train model, review the candidate, Run model tests, and Approve model only if eligible. Do not approve a failed model or force a forecast when data are insufficient. Historical results may work before forecasts are approved. Test local admin accounts, data refresh, validation, backup/recovery, reports and browser navigation before deploying changes.

Run tests with the local launcher stopped and MySQL running:

```powershell
Set-Location "$HOME\source\repos\market-mirror\frontend"
npm.cmd test
Set-Location ..\backend
$env:MM_FRONTEND_ROOT = (Resolve-Path ..\frontend).Path
$env:MM_TEST_MODE = 'full'
$env:MM_STRICT_STARTUP = 'true'
.\.venv\Scripts\python.exe start.py --test-only
```

Investigate any FAIL or startup block rather than bypassing it. Inspect `backend/runtime/quality/startup-summary.txt` and the detailed logs. If you only want the offline Python tests (not the complete acceptance gate), use `.\.venv\Scripts\python.exe -m pytest -m "not mysql and not browser"` with `MM_FRONTEND_ROOT` still set. After testing, remove temporary shell overrides (`Remove-Item Env:MM_FRONTEND_ROOT,Env:MM_TEST_MODE,Env:MM_STRICT_STARTUP -ErrorAction SilentlyContinue`).

## 6. Existing Week 1 installation: restore the full database schema without wiping it

This is a migration, not a destructive reset. The original Week 1 `reset_to_week1*.sql` scripts remove functionality; do not run them. Stop the local application (or use the coordinated server procedure in section 9). Back up the existing `.env`, runtime folder and both schemas to a private directory **outside Git**. Keep MySQL running. For example, from Windows PowerShell:

```powershell
$backup = Join-Path $HOME ("marketmirror-private-backup-" + (Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory -Path $backup | Out-Null
Copy-Item .env (Join-Path $backup '.env')
if (Test-Path runtime) { Copy-Item runtime (Join-Path $backup 'runtime') -Recurse }
mysqldump -u root -p --single-transaction --no-tablespaces --routines --triggers --databases marketmirror marketmirror_test --result-file="$backup\marketmirror.sql"
if ($LASTEXITCODE -ne 0) { throw 'Database backup failed; do not migrate.' }
Get-Item "$backup\marketmirror.sql"
```

Verify the dump, including a test restore into an isolated instance, before changing the database. Confirm that the existing test schema and dedicated users exist; if not, have the DBA create the missing accounts/schema separately with random passwords and isolated grants (use the CREATE USER and GRANT lines at the top of `db/01_database_and_tables.sql`, never the whole file: it drops both databases).

Start normally with `start-all.ps1`. The backend checks both configured databases and brings the application database to the current structure automatically (`marketmirror/database/upgrade.py`: missing tables and columns, the Week 1 FLOAT field widened to DOUBLE, the third-normal-form changes and the clean-up of retired data). It uses the existing `.env` credentials (CREATE and ALTER on the application schema are required) and backs up an existing application schema before any DDL. No manual upgrade SQL is needed. It does not reset credentials; the only rows it removes are retired data sources and settings, which stay in the backup. If the schema is already current, no DDL is performed. The test schema is isolated and disposable. Read-only live preview does not migrate the live schema. Unknown schema differences or NULL values in columns that must become NOT NULL stop startup rather than guessing. The reporting views and procedures are not needed by the application; to add them to an existing database, a DBA runs `db/02_views_procedures.sql` and gives the application account CREATE VIEW, CREATE ROUTINE, ALTER ROUTINE and EXECUTE (so backups that include them can still be restored). Data or models removed by a prior reset must be restored from a compatible backup or downloaded/trained through the admin site.

To see what the startup upgrade would change without changing anything, stop the application and run:

```powershell
.\.venv\Scripts\python.exe -m marketmirror.database.upgrade --dry-run
```

Without `--dry-run` it applies the same steps by hand (it takes its own backup first). It keeps account enrollment and authenticator settings. The existing admin credentials and `MM_AUTH_KEY` must be preserved. Complete data update and model verification after the schema is current. For a lost/deleted database, only a known-good full backup can recover original rows, and only its matching runtime artifacts and `.env` can recover model files and encrypted authenticators. Never distribute those secret-bearing production backups to developers.

## 7. Administrator accounts on the live site

the project owner's existing administrator and authenticator should remain unchanged; do not replace its `.env` keys, delete accounts, or initialize a new production administrator for this release. Once deployed, the project owner signs in via the public site's footer and opens **Settings & security > Account security: administrator accounts**. Add each teammate using their own username, confirming with the project owner's password and a current authenticator code. Send the generated temporary password through a separate secure channel. The teammate visits the same footer link, uses their temporary credentials and completes the first-login enrollment flow described in section 4. Their password, authenticator key and recovery codes are their own. If they lose their device, another authorized admin can reset sign-in. SSH credentials and administrator-site credentials are separate. Do not send passwords, setup keys, recovery codes, or `.env` through GitHub.

## 8. How to contribute and publish from GitHub

Before editing, pull the latest main in the affected checkout. Prefer a short-lived feature branch and pull request for review; coordinate direct main pushes with the team. Never overwrite someone else's work, force push, or stage unknown files. These commands assume your work has already been reviewed and you are authorized to push to main.

Frontend (PowerShell):

```powershell
Set-Location "$HOME\source\repos\market-mirror\frontend"
git status --short
git pull --ff-only origin main
npm.cmd test
git add -A
git diff --cached --stat
git diff --cached
git ls-files -ci --exclude-standard
# Stop if any secrets, runtime, or unrelated files are staged.
git commit -m "Restore Week 1 design and add Home"
git push origin main
```

GitHub repository Settings > Pages should use GitHub Actions. Check Actions for a successful **Test and deploy Market Mirror** run, then open https://brainiacly.github.io/MarketMirror/ and hard refresh. The workflow publishes only the public HTML, CSS, JS and assets; `.env`, backend code and database dumps do not belong in this repository. A push does not guarantee a successful Pages deployment; confirm the run succeeded.

Backend (PowerShell):

```powershell
Set-Location "$HOME\source\repos\market-mirror\backend"
git status --short
git pull --ff-only origin main
# Run the local tests in section 5 first.
git add -A
git diff --cached --stat
git diff --cached
git ls-files -ci --exclude-standard
git check-ignore .env deploy.env runtime/
# STOP if a real .env, deployment secrets, model file or DB dump is staged.
git commit -m "Full Market Mirror release and database setup"
git push origin main
```

The private backend repository is for source and history. The approved SQL schema, reporting views, migration and non-secret `.env.example` belong in Git; actual environment files do not. `.gitignore` does not remove files already tracked. If a secret was previously committed, stop, notify the project owner, revoke/rotate it and coordinate Git history remediation. Never force-push shared history as an improvised fix. Do not set your frontend production API URL to localhost in committed files; the local launcher handles this automatically.

## 9. OVHCloud production: deploy the backend after pushing it to GitHub

The project owner will provide the SSH access details and password separately to authorized teammates. The server address from the supplied project is `142.44.240.172`; the server account used in the project is `ubuntu`. Prefer personal SSH keys and authorized access when feasible. Verify the server host fingerprint with the project owner before first connection. Do not place the SSH password in a command, source file, or commit.

In a separate PowerShell window:

```powershell
ssh ubuntu@142.44.240.172
```

After signing in, the prompt may resemble `ubuntu@vps-572906c9:/opt$`. Work on the existing checkout, not a fresh clone:

```bash
cd /opt/market
git remote -v
git status --short
git rev-parse HEAD
git fetch origin main
git diff --stat HEAD origin/main
```

Confirm the remote is the private backend repository and the working tree is clean. Record the current commit. Stop if there are conflicting tracked changes, active jobs or unexpected files. Coordinate maintenance with the project owner. Back up the database, `.env`, runtime/model files and source outside the Git checkout before deploying. Example for a DBA-authorized operator on Ubuntu (check disk space and privileges first):

```bash
sudo systemctl stop marketmirror.service
umask 077
backup="$HOME/marketmirror-private-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -m 700 "$backup"
cp -p .env "$backup/.env"
if [ -d runtime ]; then cp -a runtime "$backup/runtime"; fi
git rev-parse HEAD > "$backup/previous-commit.txt"
sudo mysqldump --single-transaction --no-tablespaces --routines --triggers --databases marketmirror marketmirror_test > "$backup/marketmirror.sql"
test -s "$backup/marketmirror.sql"
sha256sum "$backup/marketmirror.sql" > "$backup/marketmirror.sql.sha256"
```

Use `mysql -u <authorized DBA> -p` / `mysqldump -u <authorized DBA> -p` instead if your MySQL server does not permit socket-based `sudo mysql`. Stop if the dump, any copy, or verification fails; keep backups private. Check a restore on an isolated database where possible. Don't make these dumps public.

Pull the tested backend code from GitHub using exactly the normal fast-forward path:

```bash
cd /opt/market
git pull --ff-only origin main
.venv/bin/python -m pip install -r requirements.txt
npm ci
```

If dependencies and browser installations are already present and unchanged, retain them. If required, install Playwright browser engines using the service account's environment; consult your server setup before adding system libraries. Confirm `.env` exists privately (`test -f .env`) and retain its original MySQL app/test passwords and authenticator settings. The server database password is in `/opt/market/.env`, not on GitHub. Preserve the actual `MM_AUTH_KEY`, `MM_ADMIN_TOTP_SECRET` and any individual-account secrets. Check `MM_DEPLOYMENT=production`, `MM_DATABASE_TARGET=local`, and the existing public origin `https://brainiacly.github.io` in a private editor. Do not paste the file into chat or send its contents. Do not copy the local example over the server configuration. The production environment must not use the development database target or developer overrides.

The startup gate now migrates the known Week 1 schema automatically using `/opt/market/.env` when the service restarts. No manual SQL migration is required. The configured application user must have CREATE, ALTER, DROP and REFERENCES rights on its schema. Keep the verified backup; if migration fails, inspect the service journal and correct the database or permission problem before restarting. Never execute `db/01_database_and_tables.sql` or old reset scripts against production: it drops the databases. Existing accounts, authenticator keys and runtime model artifacts are preserved. Missing historical data and models still need a compatible backup or real provider refresh and model training.

Restart and check the service:

```bash
sudo systemctl restart marketmirror.service
sudo systemctl status marketmirror.service --no-pager -l
sudo journalctl -u marketmirror.service -n 100 --no-pager
sudo journalctl -u marketmirror.service -f
```

Ctrl+C exits the log viewer, not the service. The correct service name is `marketmirror.service` (not `martket`). Systemd can report active while the startup gate is still running. Wait for the gate's successful completion and verify API readiness; do not assume `active` alone means healthy. In a second shell after the API starts:

```bash
cd /opt/market
git rev-parse HEAD
sudo systemctl is-active marketmirror.service
curl --fail --show-error http://127.0.0.1:8000/api/health
curl --fail --show-error https://142.44.240.172/api/health
sudo tail -n 60 /opt/market/runtime/quality/startup-summary.txt
```

Check the HTTPS certificate, no warnings. If the local API works but HTTPS fails, check `sudo systemctl status nginx --no-pager`, `sudo nginx -t`, and the Nginx error log. A template is included at `docs/nginx-marketmirror-api.conf`; it exposes the public API plus the HTTPS administrator routes required by the full version's footer link, not private files, `.env`, database ports, backend docs or general backend source. If the current proxy already serves the protected admin correctly, do not replace it unnecessarily. If it blocks admin with 404, have the project owner review the included routing template, compare existing certificate paths and ACME settings, back up the current Nginx config, then apply the reviewed change and run `sudo nginx -t` before `sudo systemctl reload nginx`. Do not disable certificate validation, expose port 8000 or open MySQL to the internet. Verify unauthenticated admin access redirects to sign-in, existing TOTP works, and cookies are secure on HTTPS. The template is untested on the actual VPS.

Finally open the public GitHub Pages site on desktop and phone, check Home > Compare > Results, download a report, open Status, and verify Admin sign in from the footer. Test with an authorized account and log out. Avoid production training, resets or DB mutations merely to smoke-test the deployment. Check the GitHub Actions deployment status and record both deployed commit hashes.

If a deployment fails, stop and inspect `journalctl` and the quality logs. Do not force-pull, reset, or wipe the database to fix a code problem. Coordinate a reviewed Git revert or restoration of the previously recorded compatible code commit and restart. If schema migration or data changes occurred, have the DBA assess compatibility and recover from the verified private backup when necessary. Do not overwrite newer work or valid data casually.

## 10. Protect the source and secrets

Each developer uses their own local credentials. The OVHCloud production password and SSH credentials are distributed separately by the project owner, and only to people authorized for server operations. Store secrets in a password manager or the server's protected `.env` (`chmod 600 .env` if appropriate for the service account). Never run `git add -f .env`. Keep model artifacts and runtime data outside Git history. The source ZIP deliberately excludes `.env`, `deploy.env`, Git internals, local dependency installations, runtime data/model caches, database backups and generated test logs. Preserve these separately on existing machines; they are not replaced by the source delivery.

## Release verification and limitations

The delivery preserves the original full-version financial calculations, provider pipeline, forecasting and protected administrator functionality rather than transplanting prototype placeholders. The visible design and route changes are based on the supplied Week 1 source. SQL reporting objects are optional, newly supplied for DBA use, and the full app continues to use SQLAlchemy. The actual production database, OVHCloud service, live provider availability, certificate, Pages deployment, Windows installation and real MySQL migration must be validated on the target machines. See `ReleaseChecks.md` for the specific checks run on this release. No production changes have been made by preparing this package.
