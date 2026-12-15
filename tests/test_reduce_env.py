from scripts.reduce_env import EnvReducer

DEPLOYED = """# production settings
MM_DEPLOYMENT=production
MM_DB_HOST=127.0.0.1
MM_DB_PORT=3306
MM_DB_NAME=marketmirror
MM_DB_USER=marketmirror_app
MM_DB_PASSWORD=p@ss$word{1}
MM_ADMIN_TOTP_SECRET=ABCDEF
MM_EMAIL_APP_PASSWORD=secret
MM_PUBLIC_FRONTEND_ORIGIN=https://brainiacly.github.io
MM_LOCAL_FRONTEND_ORIGIN=
"""

DEVELOPMENT = """MM_DEPLOYMENT=development
MM_DATABASE_TARGET=local
MM_DB_HOST=127.0.0.1
MM_DB_PORT=3306
MM_DB_NAME=marketmirror
MM_DB_USER=local_user
MM_DB_PASSWORD=local-pass
MM_LIVE_DB_HOST=142.44.240.172
MM_LOCAL_FRONTEND_ORIGIN=http://127.0.0.1:5173
"""


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


def test_plan_lists_kept_added_and_removed_keys(tmp_path):
    kept, added, removed, changed, missing = EnvReducer(write(tmp_path, ".env", DEPLOYED)).plan()
    assert "MM_DB_PASSWORD" in kept
    assert "MM_DEV_DB_USER" in added
    assert removed == ["MM_ADMIN_TOTP_SECRET", "MM_EMAIL_APP_PASSWORD"]
    assert changed == []
    assert missing == []


def test_write_keeps_values_exactly_and_backs_up_the_original(tmp_path):
    env = write(tmp_path, ".env", DEPLOYED)
    backup = EnvReducer(env).write(stamp="test")
    reduced = env.read_text()
    assert backup.read_text() == DEPLOYED
    assert "MM_DB_PASSWORD=p@ss$word{1}" in reduced
    assert "MM_DEPLOYMENT=production" in reduced
    assert "MM_ADMIN_TOTP_SECRET" not in reduced
    assert "MM_EMAIL_APP_PASSWORD" not in reduced


def test_write_adds_an_empty_development_section(tmp_path):
    env = write(tmp_path, ".env", DEPLOYED)
    EnvReducer(env).write(stamp="test")
    reduced = env.read_text()
    assert "# Development database (your computer)" in reduced
    assert "MM_DEV_DB_USER=" in reduced


def test_development_env_gets_both_databases_and_starts_on_deployment(tmp_path):
    env = write(tmp_path, ".env", DEVELOPMENT)
    deploy = write(tmp_path, "deploy.env", DEPLOYED)
    EnvReducer(env, deployment_env=deploy, start="production", tunnel_port=13306).write(stamp="test")
    reduced = env.read_text()
    assert "MM_DEPLOYMENT=production" in reduced
    assert "MM_DEV_DB_USER=local_user" in reduced
    assert "MM_DEV_DB_PASSWORD=local-pass" in reduced
    assert "MM_DB_USER=marketmirror_app" in reduced
    assert "MM_DB_PASSWORD=p@ss$word{1}" in reduced
    assert "MM_DB_HOST=127.0.0.1" in reduced
    assert "MM_DB_PORT=13306" in reduced
    assert "MM_LOCAL_FRONTEND_ORIGIN=http://127.0.0.1:5173" in reduced
    assert "MM_LIVE_DB_HOST" not in reduced
    assert "MM_DATABASE_TARGET" not in reduced


def test_missing_database_credentials_are_reported(tmp_path):
    _, _, _, _, missing = EnvReducer(write(tmp_path, ".env", "MM_DB_HOST=127.0.0.1\n")).plan()
    assert missing == ["MM_DB_USER", "MM_DB_PASSWORD"]
