# Separate frontend and backend deployment

The public Pages repository (`Brainiacly/MarketMirror`) is the only public website source. The private repository (`Brainiacly/MarketMirror-Backend`) contains the API, data/training logic, database schema, private administrator assets and backend tests. No `backend/frontend/` folder or export step is required. Local integrated tests read the sibling public checkout. The backend-only production test scope excludes public-page fixture tests explicitly, not backend API or administrator tests.

## Windows migration

Stop the old local application and back up both databases and runtime. Leave MySQL running. Keep the existing clones under `C:\Users\Atdtu\source\repos\market-mirror`. Extract the separated workspace ZIP elsewhere and run the included installer from that extraction folder:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\install-workspace.ps1 -MigrateLocalState
```

The installer verifies the remotes, stages source replacement and obsolete tracked source deletions, and keeps source backups outside both repositories. It does not commit or push. Local state is copied only if absent; use `-OldLocal` for a different old local path. Inspect local `.env` privately and use development settings and local database credentials. Do not copy VPS credentials or reset either database. Keep the original local installation intact.

Launch from the parent workspace:

```powershell
Set-Location C:\Users\Atdtu\source\repos\market-mirror
pwsh -NoProfile -ExecutionPolicy Bypass -File .\start-all.ps1
```

Open the public site at http://127.0.0.1:5173/ and local administrator at http://127.0.0.1:8000/admin. Test comparison, saved models, data, report, login, provider recovery and cancellation. For a comprehensive integrated test-only run, stop the local launcher and use the installed backend environment:

```powershell
Set-Location C:\Users\Atdtu\source\repos\market-mirror\backend
$env:MM_FRONTEND_ROOT = (Resolve-Path ..\frontend).Path
$env:MM_TEST_MODE = 'full'
try { & .\.venv\Scripts\python.exe start.py --test-only; if ($LASTEXITCODE -ne 0) { throw 'Full tests failed' } } finally { Remove-Item Env:MM_FRONTEND_ROOT,Env:MM_TEST_MODE -ErrorAction SilentlyContinue }
```

Run `npm test` from `frontend/` independently. The browser tests require installed Chromium, Firefox and WebKit; MySQL tests require the separate configured test database. Review actual logs. Do not suppress failures to proceed.

Review `git diff --cached` and `git ls-files -ci --exclude-standard` in each clone. Do not upload any credentials, database dumps, private source to the public repo, runtime, or local scripts. Commit and push separately after testing. Configure public repository Settings > Pages > Source > GitHub Actions, then use the supplied workflow to test and publish. If the initial run occurs before Pages is configured, rerun it after configuration. The frontend points to `https://142.44.240.172` and the production origin is `https://brainiacly.github.io` (no repository path in an origin).

## Ubuntu backend migration

The existing Git checkout is `/opt/market`. Confirm the origin is the private `MarketMirror-Backend` repository. Stop active jobs through admin first; make a verified backup of databases, runtime/model artifacts, `.env`, and source outside the repository. Do not run any reset/recreate/clean operation. Use a read-only deploy key for routine server access after initial repository setup. Check local tracked changes; never force a pull or discard them.

```bash
cd /opt/market
git status --short
git fetch origin main
git diff --stat HEAD origin/main
```

Review the change list. Stop the app service (not MySQL), complete the verified backup, then use `git pull --ff-only origin main`. Old tracked `frontend/` files will be removed by Git; move any verified obsolete untracked public assets into the private backup, rather than deleting unknown files. `git ls-files frontend` must be empty. Preserve `runtime/`, `.env`, virtual environments, original source backup, database schema and models. The new admin files belong under `admin_ui/`.

Keep the existing production settings; edit or add the single `MM_PUBLIC_FRONTEND_ORIGIN=https://brainiacly.github.io` entry to `.env`. Leave `MM_LOCAL_FRONTEND_ORIGIN` blank in production and do not set `MM_FRONTEND_ROOT` on the production service. Keep the existing database credentials and authenticator configuration. Run `.venv/bin/python -m pip install -r requirements.txt`, `.venv/bin/python -m pip check`, and `npm ci`. Stop on errors. Use the existing installed Playwright browser engines. Do not run database setup against production.

## Public API and private admin cutover

Keep Uvicorn on loopback. Back up the existing `/etc/nginx/sites-available/marketmirror` file privately, then install `docs/nginx-marketmirror-api.conf` at that path (review certificate paths and ACME webroot against the live configuration first). Run `sudo nginx -t` before reload. If validation fails, restore the previous proxy file and investigate; do not leave an invalid configuration. Reload the validated proxy and start `marketmirror.service`. Inspect service logs and the mandatory test gate. Do not expose administrator routes via the public proxy. The API remains publicly reachable; CORS is not authentication.

Verify `/api/health` returns 200 and test CORS preflight from the exact Pages origin. Check public comparisons and reports from https://brainiacly.github.io/MarketMirror/.

Administrators open https://brainiacly.github.io/MarketMirror/admin.html (report section 3.3.4.1). That page fetches each admin screen from this server with the header `X-MM-Shell`, keeps the sign-in for its browser tab only, and sends it as the header `X-MM-Cookie`; `marketmirror/web/admin_shell.py` answers only `MM_PUBLIC_FRONTEND_ORIGIN`. After the Pages admin works, set `MM_ADMIN_SHELL_ONLY=true` in `.env` and restart: `/admin` at the server's own address then returns 404. Code-server stays private through the SSH tunnel (`-L 127.0.0.1:18080:127.0.0.1:8080`). Do not add public ports for MySQL. Retain existing certificate renewal and check it independently.

Record both verified commit IDs. If rollback is necessary, restore reviewed source from the known-good commit or private source backup and the compatible proxy configuration. Do not roll back or overwrite the live database or model files as part of a routine source rollback. Check schema compatibility and stop the app first.

See ReleaseChecks.md for executed checks and outstanding real-host verification. The original `Brainiacly/market` upload may have exposed account notes or database exports; secure that repository, review history and rotate affected credentials.
