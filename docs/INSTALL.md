# Installation

Follow [TEAM-HANDOFF.md](TEAM-HANDOFF.md) for complete Windows setup, fresh and existing MySQL schemas, local administrator creation and TOTP enrollment, and OVHCloud deployment. The new database scripts are in `db/`. Use `python -m scripts.init_local_admin` for a fresh local database, then `python -m scripts.local_dev` from `backend/` with the sibling frontend checkout present. Keep the existing `.env` and runtime state for upgrades.
