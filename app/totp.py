"""Two-factor sign-in: TOTP (RFC 6238, 30 s, 6 digits, SHA-1, works with every authenticator app) plus
single-use recovery codes. Secrets are encrypted at rest; recovery codes are stored only as hashes."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from . import settings_store as S
from .security import token_hash


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _code(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    h = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def now_code(secret: str) -> str:
    return _code(secret, int(time.time()) // 30)


def verify(secret: str, code: str, last_step: int = 0) -> int | None:
    """Returns the matched time step (to block replays), or None. Accepts one step of clock drift either way."""
    code = "".join(c for c in (code or "") if c.isdigit())
    if len(code) != 6 or not secret:
        return None
    now = int(time.time()) // 30
    for step in (now - 1, now, now + 1):
        if step > last_step and hmac.compare_digest(_code(secret, step), code):
            return step
    return None


def otpauth_uri(secret: str, email: str) -> str:
    return f"otpauth://totp/Kestrel:{quote(email)}?secret={secret}&issuer=Kestrel&digits=6&period=30"


def recovery_codes(n: int = 10) -> tuple[list[str], list[str]]:
    codes = [f"{secrets.token_hex(3)}-{secrets.token_hex(3)}" for _ in range(n)]
    return codes, [token_hash(c) for c in codes]


def use_recovery(person, code: str) -> bool:
    h = token_hash((code or "").strip().lower())
    if h in (person.recovery_codes or []):
        person.recovery_codes = [x for x in person.recovery_codes if x != h]
        return True
    return False


def check_login(person, code: str) -> bool:
    """For a person with 2FA on: a fresh TOTP code or an unused recovery code."""
    secret = S.unseal(person.totp_secret)
    step = verify(secret, code, person.totp_last_step or 0)
    if step is not None:
        person.totp_last_step = step
        return True
    return use_recovery(person, code)
