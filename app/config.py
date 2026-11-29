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
    env: str = os.environ.get("KESTREL_ENV", "development")
    database_url: str = os.environ.get("DATABASE_URL", f"sqlite:///{ROOT / 'data' / 'kestrel.db'}")
    secret_key: str = os.environ.get("KESTREL_SECRET_KEY", "")
    host: str = os.environ.get("KESTREL_HOST", "127.0.0.1")
    port: int = int(os.environ.get("KESTREL_PORT", "8740"))
    public_url: str = os.environ.get("KESTREL_PUBLIC_URL", "")
    cookie_secure: bool = _b("KESTREL_COOKIE_SECURE", False)
    session_hours: int = int(os.environ.get("KESTREL_SESSION_HOURS", "12"))
    seed_demo: bool = _b("KESTREL_SEED_DEMO", True)
    scout_interval_minutes: int = int(os.environ.get("KESTREL_SCOUT_INTERVAL_MIN", "360"))
    gateway_rpm_default: int = int(os.environ.get("KESTREL_GATEWAY_RPM", "120"))
    upstream_timeout_s: float = float(os.environ.get("KESTREL_UPSTREAM_TIMEOUT", "120"))
    # Upstream providers (any that are unset are simply unavailable)
    openai_api_key: str = os.environ.get("OPENAI_API_KEY", "")
    anthropic_api_key: str = os.environ.get("ANTHROPIC_API_KEY", "")
    openrouter_api_key: str = os.environ.get("OPENROUTER_API_KEY", "")
    google_api_key: str = os.environ.get("GEMINI_API_KEY", "")
    ollama_url: str = os.environ.get("OLLAMA_URL", "")
    helper_model: str = os.environ.get("KESTREL_HELPER_MODEL", "claude-sonnet-5-5")
    allow_simulated_provider: bool = _b("KESTREL_ALLOW_SIM", True)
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
