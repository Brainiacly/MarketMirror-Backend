# MySQL configuration

For an existing installation, preserve `.env`, both databases, model artifacts and backups. Do not rerun the database rebuild scripts when deploying source changes: the server upgrades the database structure itself at every start (`marketmirror/database/upgrade.py`, after a verified backup). The test database must be separate, end in `_test`, and use a distinct account without production privileges.

For a fresh MySQL 8.4 installation only, run the three rebuild scripts in `db/` once as a MySQL administrator (see `db/README.md`, which also lists the tables). They create dedicated accounts with randomly generated passwords and both databases. Save those passwords privately. Copy `.env.example` to `.env` and enter the two passwords and a strong initial administrator password. Set appropriate filesystem permissions (0600 on Linux). Do not commit `.env`. Start the application normally; the startup gate verifies both database connections before serving requests. For public deployment enroll TOTP and use production mode as documented in Authenticator.txt and SeparatedDeployment.md.

## Development database selection

Copy new settings from `.env.example` into your private `.env`; preserve existing values. No live `.env` is distributed. Keep MM_DB_* for the local application database, or for the production application on Ubuntu.

### Development local
Set MM_DEPLOYMENT=development and MM_DATABASE_TARGET=local. Enable MM_DEV_AUTH_ENABLED only for isolated loopback development, and set a four-digit MM_DEV_AUTH_CODE in the private .env. A valid administrator username and password are still required. Real TOTP also works when enrolled. Do not use a production account or a forwarded development login.

### Development live preview
Set MM_DATABASE_TARGET=live. Use a dedicated database account with SELECT only on the application schema. Never grant INSERT, UPDATE, DELETE, CREATE, ALTER, DROP, or production administrator privileges. Do not reuse production database credentials. The API supports read-only comparisons and reports; admin login, feedback, background jobs and data updates are disabled. Restore local mode for administration and training. This is a read-only preview, not a remote editing tool.

Recommended secure access: leave MySQL bound to loopback on Ubuntu. In a separate Windows terminal establish an SSH tunnel for developer database access only: `ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:13306:127.0.0.1:3306 ubuntu@142.44.240.172`. Set MM_LIVE_DB_HOST=127.0.0.1 and MM_LIVE_DB_PORT=13306. If a properly restricted direct MySQL TLS listener already exists, use its server IP or certificate hostname, port and MM_LIVE_DB_SSL_CA (trusted CA certificate file; certificate identity must match host). Do not expose port 3306 publicly just to use this option. The backend does not create or provision this account automatically. Have the database operator grant only SELECT for the schema, scoped to the tunnel or authorized client; verify grants before use.

Automated tests use local isolated MM_TEST_DB_* and do not use the remote database. Always restart after changing targets. Production uses existing MM_DB_* values, not the development remote group. Never enable MM_DEV_AUTH_ENABLED on Ubuntu.

Production administrator access is through the website HTTPS route, not an SSH tunnel. The tunnel above is solely for optional developer database access.
