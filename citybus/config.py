import os
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    database_url: str
    origin: str | None = None
    session_seconds: int = 8 * 3600

    @property
    def production(self):
        return self.origin is not None

    def allowed_origin(self, origin: str, host: str) -> bool:
        if self.production:
            return origin == self.origin
        return origin == f"http://{host}"  # development hosts restricted in main.py

    def cookie(self, role: str):
        prefix = "__Host-" if self.production else ""
        return f"{prefix}citybus_{role.lower()}"

    @classmethod
    def load(cls):
        mode = os.getenv("CITYBUS_ENV", "development")
        if mode not in ("development", "production"):
            raise ValueError("CITYBUS_ENV must be development or production")
        db = os.getenv("DATABASE_URL", "").replace("postgresql://", "postgresql+psycopg://", 1)
        if not db and mode == "development":
            db = "sqlite:///data/citybus.sqlite3"
        origin = os.getenv("CITYBUS_ORIGIN", "").rstrip("/")
        if mode == "production":
            url = urlsplit(origin)
            if (
                not url.hostname
                or url.scheme != "https"
                or url.username is not None
                or "*" in origin
                or origin != f"https://{url.netloc}"
            ):
                raise ValueError("Set CITYBUS_ORIGIN to an exact HTTPS origin")
            if not db.startswith("postgresql+psycopg://"):
                raise ValueError("Set DATABASE_URL to a PostgreSQL database in production")
        elif origin:
            raise ValueError("Set CITYBUS_ENV=production when using CITYBUS_ORIGIN")
        ttl = int(os.getenv("CITYBUS_SESSION_MINUTES", "480"))
        if not 5 <= ttl <= 1440:
            raise ValueError("Session lifetime must be between 5 and 1440 minutes")
        return cls(db, origin or None, ttl * 60)
