# MySQL configuration

For an existing installation, preserve `.env`, both databases, model artifacts and backups. Do not rerun database bootstrap, reset, or recreate scripts when deploying source changes. The test database must be separate, end in `_test`, and use a distinct account without production privileges.

For a fresh MySQL 8.4 installation only, run `db/bootstrap.sql` once as a MySQL administrator. The script creates dedicated accounts with randomly generated passwords and creates the production schema. Save those passwords privately. Copy `.env.example` to `.env` and enter the two passwords and a strong initial administrator password. Set appropriate filesystem permissions (0600 on Linux). Do not commit `.env`. Start the application normally; the startup gate verifies both database connections before serving requests. For public deployment enroll TOTP and use production mode as documented in Authenticator.txt and SeparatedDeployment.md.
