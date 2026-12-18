# Separate frontend and backend deployment

The current, complete release procedure is [TEAM-HANDOFF.md](TEAM-HANDOFF.md).
Frontend source is published by GitHub Pages after tests; backend source is pushed
privately to GitHub, then pulled on OVHCloud in `/opt/market` with `git pull --ff-only origin main`.
After a verified backup, required migrations and dependency checks, restart
`marketmirror.service` and verify the API, logs, site and authorized admin login.
Keep `.env`, data, model artifacts and Git history separate from the distributed source archive.
