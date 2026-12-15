import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import URL

ROOT = Path(__file__).resolve().parents[2]

ENVIRONMENTS = {
    "production": "MM_DB_",
    "development": "MM_DEV_DB_",
}


@dataclass(frozen=True)
class DatabaseSettings:
    host: str
    port: int
    name: str
    user: str
    password: str
    url_override: str = ""
    prefix: str = "MM_DB_"

    @classmethod
    def from_environment(cls, prefix):
        return cls(
            host=os.getenv(prefix + "HOST", "127.0.0.1"),
            port=int(os.getenv(prefix + "PORT", "3306")),
            name=os.getenv(prefix + "NAME", "marketmirror"),
            user=os.getenv(prefix + "USER", ""),
            password=os.getenv(prefix + "PASSWORD", ""),
            url_override=os.getenv("MM_DATABASE_URL", "").strip(),
            prefix=prefix,
        )

    def url(self):
        if self.url_override:
            return self.url_override
        if not self.user or not self.password or self.user.casefold() == "root":
            raise ValueError(f"{self.prefix}USER and {self.prefix}PASSWORD must identify a dedicated non-root MySQL account.")
        if not 1 <= self.port <= 65535:
            raise ValueError(f"{self.prefix}PORT must be between 1 and 65535.")
        return URL.create(
            "mysql+pymysql",
            username=self.user,
            password=self.password,
            host=self.host,
            port=self.port,
            database=self.name,
            query={"charset": "utf8mb4"},
        )


@dataclass(frozen=True)
class Settings:
    deployment: str
    api_host: str
    api_port: int
    frontend_origins: tuple
    database: DatabaseSettings

    @classmethod
    def load(cls, env_file=ROOT / ".env"):
        load_dotenv(env_file, interpolate=False)
        deployment = os.getenv("MM_DEPLOYMENT", "production").strip().lower()
        if deployment not in ENVIRONMENTS:
            raise ValueError(f"MM_DEPLOYMENT must be one of: {', '.join(ENVIRONMENTS)}.")

        origin_keys = ("MM_PUBLIC_FRONTEND_ORIGIN",) if deployment == "production" else ("MM_LOCAL_FRONTEND_ORIGIN", "MM_PUBLIC_FRONTEND_ORIGIN")
        origins = tuple(value for value in (os.getenv(key, "").strip() for key in origin_keys) if value)

        return cls(
            deployment=deployment,
            api_host=os.getenv("MM_API_HOST", "127.0.0.1"),
            api_port=int(os.getenv("MM_API_PORT", "8000")),
            frontend_origins=origins,
            database=DatabaseSettings.from_environment(ENVIRONMENTS[deployment]),
        )
