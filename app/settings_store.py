"""Runtime settings, edited on the Settings page and stored in the database.

Resolution order for every setting: value saved in the app > environment variable (if one is named) > default.
Secrets (API keys, SMTP password) are encrypted at rest with a key derived from KESTREL_SECRET_KEY and are never
returned to the browser, only whether they are set and their last four characters."""
from __future__ import annotations

import base64
import hashlib
import os
import threading
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select

from .config import settings as boot
from .db import SessionLocal
from .models import AppSetting, utcnow


@dataclass(frozen=True)
class Def:
    key: str
    label: str
    group: str
    kind: str = "str"  # str|int|float|bool|secret|select|url
    default: object = ""
    env: str = ""
    help: str = ""
    options: tuple = ()
    minimum: float | None = None
    maximum: float | None = None


DEFS: list[Def] = [
    # Providers
    Def("anthropic_api_key", "Anthropic API key", "Providers", "secret", env="ANTHROPIC_API_KEY",
        help="Claude models on the gateway, and Bystander's answers."),
    Def("anthropic_base_url", "Anthropic base URL", "Providers", "url", "https://api.anthropic.com", env="ANTHROPIC_BASE_URL"),
    Def("openai_api_key", "OpenAI API key", "Providers", "secret", env="OPENAI_API_KEY"),
    Def("openai_base_url", "OpenAI base URL", "Providers", "url", "https://api.openai.com/v1", env="OPENAI_BASE_URL",
        help="Change this for Azure OpenAI or any OpenAI-compatible endpoint."),
    Def("google_api_key", "Google Gemini API key", "Providers", "secret", env="GEMINI_API_KEY"),
    Def("google_base_url", "Gemini base URL", "Providers", "url", "https://generativelanguage.googleapis.com/v1beta/openai",
        env="GEMINI_BASE_URL"),
    Def("openrouter_api_key", "OpenRouter API key", "Providers", "secret", env="OPENROUTER_API_KEY",
        help="One key for hundreds of models (DeepSeek, Llama, Mistral…)."),
    Def("openrouter_base_url", "OpenRouter base URL", "Providers", "url", "https://openrouter.ai/api/v1", env="OPENROUTER_BASE_URL"),
    Def("ollama_url", "Ollama URL", "Providers", "url", "", env="OLLAMA_URL",
        help="Local models, e.g. http://127.0.0.1:11434. Leave blank to turn off."),
    Def("brave_api_key", "Brave Search API key", "Providers", "secret", env="BRAVE_API_KEY",
        help="Web search for agents. Without it, agents search DuckDuckGo (no key, lower limits)."),
    # File sources (one OAuth app per server; people connect their own accounts from the Files page)
    Def("gdrive_client_id", "Google Drive client ID", "File sources", "str", env="KESTREL_GDRIVE_CLIENT_ID",
        help="Google Cloud console › Credentials › OAuth client ID (Web). Redirect: <this site>/api/sources/gdrive/callback."),
    Def("gdrive_client_secret", "Google Drive client secret", "File sources", "secret", env="KESTREL_GDRIVE_CLIENT_SECRET"),
    Def("onedrive_client_id", "OneDrive / SharePoint client ID", "File sources", "str", env="KESTREL_ONEDRIVE_CLIENT_ID",
        help="Azure portal › App registrations. Redirect: <this site>/api/sources/onedrive/callback."),
    Def("onedrive_client_secret", "OneDrive / SharePoint client secret", "File sources", "secret", env="KESTREL_ONEDRIVE_CLIENT_SECRET"),
    Def("dropbox_client_id", "Dropbox app key", "File sources", "str", env="KESTREL_DROPBOX_CLIENT_ID",
        help="dropbox.com/developers/apps. Redirect: <this site>/api/sources/dropbox/callback."),
    Def("dropbox_client_secret", "Dropbox app secret", "File sources", "secret", env="KESTREL_DROPBOX_CLIENT_SECRET"),
    Def("box_client_id", "Box client ID", "File sources", "str", env="KESTREL_BOX_CLIENT_ID",
        help="Box developer console. Redirect: <this site>/api/sources/box/callback."),
    Def("box_client_secret", "Box client secret", "File sources", "secret", env="KESTREL_BOX_CLIENT_SECRET"),
    # Voice
    Def("stt_url", "Speech-to-text address", "Voice", "url", "", env="KESTREL_STT_URL",
        help="An OpenAI-compatible transcription endpoint base, e.g. https://api.openai.com/v1 or a local Whisper server "
             "(http://127.0.0.1:8080/v1). Blank: use the OpenAI base URL when an OpenAI key is set."),
    Def("stt_api_key", "Speech-to-text API key", "Voice", "secret", env="KESTREL_STT_KEY",
        help="Blank: the OpenAI API key. Not needed for a local server."),
    Def("stt_model", "Speech-to-text model", "Voice", "str", "whisper-1", env="KESTREL_STT_MODEL"),
    # Studio
    Def("default_chat_model", "Default model in the AI engine", "Studio", "str", "claude-sonnet-5-5", env="KESTREL_CHAT_MODEL",
        help="Used when someone does not pick a model. Falls back to a simulated model if its provider is off."),
    Def("architect_model", "Architect and app-builder model", "Studio", "str", "claude-sonnet-5-5", env="KESTREL_ARCHITECT_MODEL",
        help="The model that turns ideas into build specs and writes generated apps."),
    Def("echo_threshold", "Duplicate hint threshold", "Studio", "float", 0.32, minimum=0.05, maximum=0.95,
        help="How similar (0–1) an idea must be to an existing build before Echo warns it may be a duplicate."),
    Def("sandbox_seconds", "Python tool time limit (seconds)", "Studio", "int", 20, minimum=2, maximum=300),
    Def("http_allow_private", "HTTP tool may call private network addresses", "Studio", "bool", False,
        help="Off blocks agents from reaching localhost and LAN addresses (SSRF protection). Turn on only to let agents call your own services."),
    Def("public_apps", "Allow public app links", "Studio", "bool", False,
        help="Lets owners share generated apps with people who are not signed in. Usage is billed to the app's owner."),
    # Slack and Teams
    Def("slack_bot_token", "Slack bot token", "Slack & Teams", "secret", env="SLACK_BOT_TOKEN", help="xoxb-… from your Slack app (OAuth & Permissions)."),
    Def("slack_signing_secret", "Slack signing secret", "Slack & Teams", "secret", env="SLACK_SIGNING_SECRET",
        help="Basic Information → App Credentials. Every Slack request is verified with it."),
    Def("teams_app_id", "Teams bot app ID", "Slack & Teams", "str", "", env="TEAMS_APP_ID", help="Microsoft App ID of your Azure Bot."),
    Def("teams_app_password", "Teams bot client secret", "Slack & Teams", "secret", env="TEAMS_APP_PASSWORD"),
    Def("teams_tenant_id", "Teams bot tenant ID", "Slack & Teams", "str", "", env="TEAMS_TENANT_ID",
        help="For a single-tenant Azure Bot. Leave blank for multi-tenant."),
    # Gateway
    Def("allow_simulated", "Serve simulated models", "Gateway", "bool", True, env="KESTREL_ALLOW_SIM",
        help="kestrel-sim-* models answer without any provider key. Useful for demos and testing; turn off in production."),
    Def("gateway_rpm", "Default requests per minute per key", "Gateway", "int", 120, env="KESTREL_GATEWAY_RPM", minimum=1, maximum=100000),
    Def("upstream_timeout_s", "Upstream timeout (seconds)", "Gateway", "float", 120.0, env="KESTREL_UPSTREAM_TIMEOUT", minimum=5, maximum=900),
    # Agents
    Def("helper_model", "Bystander model", "Agents", "str", "claude-sonnet-5-5", env="KESTREL_HELPER_MODEL",
        help="Anthropic model id Bystander uses when the Anthropic key is set."),
    Def("scout_interval_min", "Scout runs every (minutes)", "Agents", "int", 360, env="KESTREL_SCOUT_INTERVAL_MIN",
        minimum=0, maximum=10080, help="0 turns the schedule off; Scout still runs on demand."),
    # Accounts
    Def("signup_mode", "Who can create an account", "Accounts", "select", "open", env="KESTREL_SIGNUP_MODE",
        options=(("open", "Anyone, no email check"), ("verify", "Anyone, after confirming their email"), ("closed", "Nobody (invite only)")),
        help="New accounts get their own company and are its admin. 'Confirm email' needs Email settings."),
    Def("session_hours", "Stay signed in for (hours)", "Accounts", "int", 12, env="KESTREL_SESSION_HOURS", minimum=1, maximum=720),
    Def("public_url", "Public URL", "Accounts", "url", "", env="KESTREL_PUBLIC_URL",
        help="Used in email links, e.g. https://kestrel.fueldeskpro.com. Blank = the address the request came in on."),
    # Email
    Def("smtp_host", "SMTP host", "Email", "str", "", env="SMTP_HOST", help="e.g. smtp.gmail.com, smtp.sendgrid.net"),
    Def("smtp_port", "SMTP port", "Email", "int", 587, env="SMTP_PORT", minimum=1, maximum=65535),
    Def("smtp_security", "Connection security", "Email", "select", "starttls", env="SMTP_SECURITY",
        options=(("starttls", "STARTTLS (port 587)"), ("ssl", "SSL/TLS (port 465)"), ("none", "None (local relay only)"))),
    Def("smtp_user", "SMTP username", "Email", "str", "", env="SMTP_USER"),
    Def("smtp_password", "SMTP password", "Email", "secret", env="SMTP_PASSWORD", help="For Gmail use an app password."),
    Def("smtp_from", "From address", "Email", "str", "", env="SMTP_FROM", help='e.g. Kestrel <kestrel@fueldeskpro.com>'),
]
BY_KEY = {d.key: d for d in DEFS}

_fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("kestrel-settings:" + boot.secret_key).encode()).digest()))
_cache: dict[str, AppSetting] | None = None
_lock = threading.Lock()


def _load() -> dict[str, AppSetting]:
    global _cache
    with _lock:
        if _cache is None:
            with SessionLocal() as db:
                rows = list(db.scalars(select(AppSetting)))
                for r in rows:
                    db.expunge(r)
            _cache = {r.key: r for r in rows}
        return _cache


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def _coerce(d: Def, raw):
    if raw is None:
        return d.default
    if d.kind == "bool":
        return raw if isinstance(raw, bool) else str(raw).strip().lower() in {"1", "true", "yes", "on"}
    if d.kind == "int":
        return int(float(raw))
    if d.kind == "float":
        return float(raw)
    return str(raw)


def get(key: str):
    d = BY_KEY[key]
    row = _load().get(key)
    if row is not None:
        raw = row.value
        if row.secret and raw:
            try:
                raw = _fernet.decrypt(raw.encode()).decode()
            except InvalidToken:
                raw = ""  # secret key changed: treat as unset rather than crash
        try:
            return _coerce(d, raw)
        except (TypeError, ValueError):
            return d.default
    if d.env and os.environ.get(d.env) not in (None, ""):
        try:
            return _coerce(d, os.environ[d.env])
        except (TypeError, ValueError):
            return d.default
    return d.default


def source(key: str) -> str:
    d = BY_KEY[key]
    if key in _load():
        return "app"
    if d.env and os.environ.get(d.env) not in (None, ""):
        return "env"
    return "default"


def validate(key: str, value):
    d = BY_KEY.get(key)
    if d is None:
        raise ValueError(f"Unknown setting {key}")
    if d.kind in ("int", "float"):
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{d.label} must be a number")
        if d.minimum is not None and v < d.minimum or d.maximum is not None and v > d.maximum:
            raise ValueError(f"{d.label} must be between {d.minimum:g} and {d.maximum:g}")
        return int(v) if d.kind == "int" else v
    if d.kind == "bool":
        return bool(value)
    if d.kind == "select":
        if value not in [o[0] for o in d.options]:
            raise ValueError(f"{d.label} must be one of {', '.join(o[0] for o in d.options)}")
        return value
    v = str(value or "").strip()
    if len(v) > 2000:
        raise ValueError(f"{d.label} is too long")
    if d.kind == "url" and v and not v.startswith(("http://", "https://")):
        raise ValueError(f"{d.label} must start with http:// or https://")
    return v.rstrip("/") if d.kind == "url" else v


def save(changes: dict, by: int | None) -> list[str]:
    """Persist validated changes. For secrets, None/'' means 'leave unchanged'; use clear=[keys] to remove."""
    done = []
    with SessionLocal() as db:
        for key, value in changes.items():
            d = BY_KEY[key]
            v = validate(key, value)
            row = db.get(AppSetting, key)
            if d.kind == "secret":
                stored = _fernet.encrypt(str(v).encode()).decode()
            else:
                stored = "true" if v is True else "false" if v is False else str(v)
            if row is None:
                db.add(AppSetting(key=key, value=stored, secret=d.kind == "secret", updated_by=by))
            else:
                row.value, row.secret, row.updated_by, row.updated_at = stored, d.kind == "secret", by, utcnow()
            done.append(key)
        db.commit()
    invalidate()
    return done


def clear(keys: list[str]) -> None:
    with SessionLocal() as db:
        for k in keys:
            if k in BY_KEY:
                row = db.get(AppSetting, k)
                if row is not None:
                    db.delete(row)
        db.commit()
    invalidate()


def public_view() -> list[dict]:
    out = []
    for d in DEFS:
        v = get(d.key)
        item = {"key": d.key, "label": d.label, "group": d.group, "kind": d.kind, "help": d.help,
                "options": [list(o) for o in d.options], "source": source(d.key), "env": d.env,
                "min": d.minimum, "max": d.maximum}
        if d.kind == "secret":
            item["is_set"] = bool(v)
            item["hint"] = ("…" + v[-4:]) if v and len(v) > 8 else ("set" if v else "")
        else:
            item["value"] = v
        out.append(item)
    return out


def seal(value: str) -> str:
    """Encrypt a secret for storage (vault entries, webhook URLs)."""
    return _fernet.encrypt(value.encode()).decode() if value else ""


def unseal(value: str) -> str:
    if not value:
        return ""
    try:
        return _fernet.decrypt(value.encode()).decode()
    except InvalidToken:
        return ""
