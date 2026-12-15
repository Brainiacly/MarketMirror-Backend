import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SECTIONS = (
    ("Which database to use: production (the live server) or development (your computer)", (
        ("MM_DEPLOYMENT", "production"),
    )),
    ("Deployment database (live server)", (
        ("MM_DB_HOST", "127.0.0.1"),
        ("MM_DB_PORT", "3306"),
        ("MM_DB_NAME", "marketmirror"),
        ("MM_DB_USER", ""),
        ("MM_DB_PASSWORD", ""),
    )),
    ("Development database (your computer)", (
        ("MM_DEV_DB_HOST", "127.0.0.1"),
        ("MM_DEV_DB_PORT", "3306"),
        ("MM_DEV_DB_NAME", "marketmirror_dev"),
        ("MM_DEV_DB_USER", ""),
        ("MM_DEV_DB_PASSWORD", ""),
    )),
    ("API", (
        ("MM_API_HOST", "127.0.0.1"),
        ("MM_API_PORT", "8000"),
    )),
    ("Frontend origins allowed to call the API", (
        ("MM_PUBLIC_FRONTEND_ORIGIN", "https://brainiacly.github.io"),
        ("MM_LOCAL_FRONTEND_ORIGIN", ""),
    )),
)

WEEK1_KEYS = tuple(key for _, entries in SECTIONS for key, _ in entries)

REQUIRED_KEYS = ("MM_DB_USER", "MM_DB_PASSWORD")

DATABASE_FIELDS = ("HOST", "PORT", "NAME", "USER", "PASSWORD")


class EnvFile:
    def __init__(self, path):
        self.path = Path(path)
        self.lines = self.path.read_text(encoding="utf-8").splitlines()

    @staticmethod
    def key_of(line):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            return None
        return stripped.split("=", 1)[0].removeprefix("export ").strip()

    def keys(self):
        return [key for key in map(self.key_of, self.lines) if key]

    def values(self):
        latest = {}
        for line in self.lines:
            key = self.key_of(line)
            if key:
                latest[key] = line.strip()
        return latest

    def raw_value(self, key):
        line = self.values().get(key)
        return None if line is None else line.split("=", 1)[1]


class EnvReducer:
    def __init__(self, env_path, sections=SECTIONS, required=REQUIRED_KEYS, deployment_env=None, start=None, tunnel_port=None):
        self.env = EnvFile(env_path)
        self.deployment = EnvFile(deployment_env) if deployment_env else None
        self.start = start
        self.tunnel_port = tunnel_port
        self.sections = sections
        self.allowed = tuple(key for _, entries in sections for key, _ in entries)
        self.required = required

    def resolved(self):
        values = dict(self.env.values())
        present = set(values)
        if self.deployment:
            local_is_development = (self.env.raw_value("MM_DEPLOYMENT") or "").strip().lower() == "development"
            has_development = any(f"MM_DEV_DB_{field}" in present for field in DATABASE_FIELDS)
            if local_is_development and not has_development:
                for field in DATABASE_FIELDS:
                    value = self.env.raw_value(f"MM_DB_{field}")
                    if value is not None:
                        values[f"MM_DEV_DB_{field}"] = f"MM_DEV_DB_{field}={value}"
            for field in DATABASE_FIELDS:
                value = self.deployment.raw_value(f"MM_DB_{field}")
                if value is not None:
                    values[f"MM_DB_{field}"] = f"MM_DB_{field}={value}"
        if self.tunnel_port:
            values["MM_DB_HOST"] = "MM_DB_HOST=127.0.0.1"
            values["MM_DB_PORT"] = f"MM_DB_PORT={self.tunnel_port}"
        if self.start:
            values["MM_DEPLOYMENT"] = f"MM_DEPLOYMENT={self.start}"
        return values

    def plan(self):
        before = set(self.env.keys())
        after = self.resolved()
        kept = [key for key in self.allowed if key in before]
        added = [key for key in self.allowed if key not in before]
        removed = sorted(key for key in before if key not in self.allowed)
        changed = [key for key in self.allowed if key in before and after.get(key) != self.env.values().get(key)]
        missing = [key for key in self.required if not (after.get(key) or "").split("=", 1)[-1].strip()]
        return kept, added, removed, changed, missing

    def render(self):
        current = self.resolved()
        blocks = []
        for title, entries in self.sections:
            lines = [f"# {title}"]
            lines += [current.get(key, f"{key}={default}") for key, default in entries]
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks) + "\n"

    def write(self, stamp=None):
        stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = self.env.path.with_name(f".env.week4-backup-{stamp}")
        shutil.copy2(self.env.path, backup)
        backup.chmod(0o600)
        self.env.path.write_text(self.render(), encoding="utf-8")
        self.env.path.chmod(0o600)
        return backup


def main(argv=None):
    parser = argparse.ArgumentParser(description="Reduce .env to the Week 1 settings, keeping every existing value.")
    parser.add_argument("--env", default=str(ROOT / ".env"))
    parser.add_argument("--deployment-env", help="Take the deployment database (MM_DB_...) from this file, for example deploy.env. "
                        "If the current .env is a development .env, its database moves to the development section.")
    parser.add_argument("--start", choices=("production", "development"), help="Which database the backend uses when it starts.")
    parser.add_argument("--tunnel-port", type=int, help="Reach the deployment database through an SSH tunnel on this local port.")
    parser.add_argument("--write", action="store_true", help="Back up the current .env and write the reduced one.")
    args = parser.parse_args(argv)

    reducer = EnvReducer(args.env, deployment_env=args.deployment_env, start=args.start, tunnel_port=args.tunnel_port)
    kept, added, removed, changed, missing = reducer.plan()

    print("Keeping:  " + (", ".join(kept) or "nothing"))
    print("Changing: " + (", ".join(changed) or "nothing"))
    print("Adding:   " + (", ".join(added) or "nothing"))
    print("Removing: " + (", ".join(removed) or "nothing"))
    print("Starts on: " + reducer.resolved().get("MM_DEPLOYMENT", "MM_DEPLOYMENT=production").split("=", 1)[1])
    if missing:
        print("Missing required settings: " + ", ".join(missing))
        return 1

    if not args.write:
        print("Dry run only. Add --write to back up .env and apply this.")
        return 0

    backup = reducer.write()
    print(f"Backed up the original to {backup}")
    print(f"Wrote the Week 1 settings to {reducer.env.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
