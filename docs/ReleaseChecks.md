# Separated Market Mirror release checks

## Executed in the isolated Linux build environment

- Combined offline Python regression suite: 326 passed, plus one separately executed two-origin HTTP integration test (327 total). Backend-only offline suite: 310 passed without any public frontend checkout. MySQL and browser cases excluded; frontend-dependent cases also deselected in backend-only scope. Existing runpy and WebSocket deprecation warnings were reported.
- JavaScript: 28 public tests and 3 private administrator tests passed in their separate repositories. Tests are split by public page and shared responsibilities; private admin workflows have their own tests.
- Theme, public asset inventory, CORS, local preview and shared asset checks are included in the Python regression suites. The separate HTTP integration test starts two loopback HTTP origins, retrieves the public HTML/config and submits a 24-month comparison. It uses synthetic fixture data, not the live database.
- CSS: all six stylesheets parsed; imports and custom-property references verified by the theme test. The old numbered CSS fragments have been consolidated into five imported modules and the main stylesheet. The existing palette was retained.
- Previous integrated release Nginx configuration (routing unchanged in this release): syntax and 30 route/forwarding assertions passed with a temporary local TLS certificate and mock upstream. The API allowlist, 404 responses, credential-header stripping and ACME route were tested.
- The checks above exercise source and simulated integrations, not a real production dataset or the actual OVH VPS. Test output does not establish 100% coverage or security.

## Remaining release gates

- Real Windows PowerShell execution of the parent launcher and local MySQL integration.
- The real-browser tests attempted here failed because browser navigation to the local test server returned ERR_BLOCKED_BY_ADMINISTRATOR in this environment. They were not counted as passing. Run Chromium, Firefox and WebKit tests on your own computer/VPS.
- Live MySQL integration, data-provider access (including normal Python headers and IPv4 curl fallback), migrated model paths, saved models, operations, and actual GitHub Pages origin/HTTPS behavior must be checked on your server.
- Run dependency vulnerability scans against installed packages, check security settings and review staged Git files before pushing. No guarantee of absence of vulnerabilities is made.
- The supplied source export lacked original binary branding and some existing documentation (including the original traceability matrix). A fallback SVG is supplied; preserve the real assets and traceability matrix during migration. Do not interpret the missing matrix as completed requirements acceptance.
- Existing private admin HTML fragments and some legacy compact coding patterns are retained to limit behavioral regressions. File path headers are checked; complete manual review of all comments, variable names and every mathematical statement is not certified.

## Release policy

Use the complete source trees, not a chain of patches. Preserve database, environment settings, runtime, models, checkpoints and original artwork. Back up first. Follow `SeparatedDeployment.md`, apply the API-only Nginx configuration during deployment, then verify public Pages and private administrator functionality. Never publish private data or administrator code to the public repository. Do not change the live server until these checks are understood.
