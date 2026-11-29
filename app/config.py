"""Runtime configuration, read once from the environment (and an optional .env file)."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for raw in env.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def _b(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Boot-time settings only (things needed before the database is reachable).
    Everything else — provider keys, email, sign-up policy, gateway limits — lives in the app's Settings page."""
    env: str = os.environ.get("KESTREL_ENV", "development")
    database_url: str = os.environ.get("DATABASE_URL", f"sqlite:///{ROOT / 'data' / 'kestrel.db'}")
    secret_key: str = os.environ.get("KESTREL_SECRET_KEY", "")
    host: str = os.environ.get("KESTREL_HOST", "127.0.0.1")
    port: int = int(os.environ.get("KESTREL_PORT", "8740"))
    seed_demo: bool = _b("KESTREL_SEED_DEMO", False)
    disable_scheduler: bool = _b("KESTREL_DISABLE_SCHEDULER", False)
    log_level: str = os.environ.get("KESTREL_LOG_LEVEL", "INFO")
    extra: dict = field(default_factory=dict)

    @property
    def is_prod(self) -> bool:
        return self.env == "production"


settings = Settings()

if not settings.secret_key:
    # Persist a generated key so sessions survive restarts in development.
    keyfile = ROOT / "data" / ".secret_key"
    keyfile.parent.mkdir(exist_ok=True)
    if not keyfile.exists():
        keyfile.write_text(secrets.token_urlsafe(48))
        try:
            keyfile.chmod(0o600)
        except OSError:
            pass
    object.__setattr__(settings, "secret_key", keyfile.read_text().strip())
