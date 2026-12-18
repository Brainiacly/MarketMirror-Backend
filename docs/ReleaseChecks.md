# Final Week 1 visual alignment — release checks

The full application is the source baseline. Week 1 is the visual/navigation reference only. No prototype calculator or dummy model replaces the working application.

## Executed checks

- Backend Python: `MM_FRONTEND_ROOT=../frontend python -m pytest -m "not mysql and not browser"` — 278 passed, 27 deselected, two dependency deprecation warnings. The xlrd dependency was made available via a temporary Python package path in the test environment.
- Backend JavaScript: `node --test tests/js/*.test.mjs` — 7 passed.
- Frontend JavaScript: `npm test` — 25 passed.

Total: 310 passing tests. These checks do not certify the production environment, a browser session, or a real MySQL migration. Run the MySQL and browser suites with the configured local databases and dependencies before publishing. Follow `TEAM-HANDOFF.md` for database backups, local installation, admin enrollment, and deployment verification. No production server, Git repository, or existing database was changed during preparation of this source package.
