"""Accounts: first-run setup, email sign-up, sign-in, email confirmation, password reset, invitations,
plus the owner's Settings API (provider keys, email, sign-up policy) and the demo-data switch."""
from __future__ import annotations

import re
import secrets
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from . import mailer
from . import settings_store as S
from . import vixmode
from .auth import (COOKIE, Principal, audit, client_ip, create_session, current, optional, require,
                   set_session_cookie)
from .db import get_db
from .gateway import providers as P
from .models import Company, EmailToken, Person, Session, utcnow
from .security import hash_password, token_hash, verify_password

router = APIRouter(prefix="/api")
EMAIL_RE = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


# ------------------------------------------------------------------ small per-IP limiter for public endpoints
class _IPLimit:
    """Per-IP hourly limit for public endpoints (Redis-backed when REDIS_URL is set)."""

    def __init__(self, name: str, per_hour: int):
        self.name, self.n = name, per_hour

    def check(self, ip: str) -> None:
        from .ratelimit import backend
        ok, _ = backend.hit(f"ip:{self.name}:{ip}", self.n, 3600)
        if not ok:
            raise HTTPException(429, "Too many attempts from your network. Try again later.")


signup_limit, mail_limit, login_limit = _IPLimit("signup", 10), _IPLimit("mail", 10), _IPLimit("login", 300)


def _base(request: Request) -> str:
    return (S.get("public_url") or str(request.base_url)).rstrip("/")


def _token(db: DB, person: Person, purpose: str, hours: int, payload: dict | None = None) -> str:
    tok = secrets.token_urlsafe(32)
    db.execute(EmailToken.__table__.update().where(EmailToken.person_id == person.id, EmailToken.purpose == purpose,
                                                   EmailToken.used_at.is_(None)).values(used_at=utcnow()))
    db.add(EmailToken(token_hash=token_hash(tok), person_id=person.id, purpose=purpose, payload=payload or {},
                      expires_at=utcnow() + timedelta(hours=hours)))
    return tok


def _take(db: DB, tok: str, purposes: tuple[str, ...]) -> EmailToken | None:
    t = db.scalar(select(EmailToken).where(EmailToken.token_hash == token_hash(tok or "")))
    if not t or t.used_at or t.expires_at < utcnow() or t.purpose not in purposes:
        return None
    t.used_at = utcnow()
    return t


def _company_for(db: DB, name: str) -> Company:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:70] or "company"
    base, n = slug, 2
    while db.scalar(select(Company).where(Company.slug == slug)):
        slug, n = f"{base}-{n}", n + 1
    c = Company(name=name, slug=slug)
    db.add(c)
    db.flush()
    return c


def send_verify(bg: BackgroundTasks, request: Request, person: Person, tok: str) -> None:
    url = f"{_base(request)}/api/auth/verify?token={tok}"
    text, html = mailer.button_email("Confirm your email", f"Hi {person.name.split()[0]}, confirm this address to finish setting up your Kestrel account.",
                                     "Confirm email", url, "The link works once and expires in 48 hours. If you did not sign up, ignore this email.")
    bg.add_task(mailer.send_quietly, person.email, "Confirm your Kestrel account", text, html)


def send_reset(bg: BackgroundTasks, request: Request, person: Person, tok: str, invite: bool = False) -> None:
    url = f"{_base(request)}/#reset={tok}"
    if invite:
        text, html = mailer.button_email("You're invited to Kestrel", f"Hi {person.name.split()[0]}, an administrator added you to Kestrel. Choose a password to sign in.",
                                         "Set my password", url, "The link works once and expires in 72 hours.")
        subj = "You're invited to Kestrel"
    else:
        text, html = mailer.button_email("Reset your password", "Someone (hopefully you) asked to reset your Kestrel password.",
                                         "Choose a new password", url, "The link works once and expires in 1 hour. If you did not ask, ignore this email.")
        subj = "Reset your Kestrel password"
    bg.add_task(mailer.send_quietly, person.email, subj, text, html)


def invite(db: DB, bg: BackgroundTasks, request: Request, person: Person) -> bool:
    """Called when an admin adds someone without a password. Returns True if an invitation was emailed."""
    if not mailer.enabled():
        return False
    send_reset(bg, request, person, _token(db, person, "invite", 72), invite=True)
    return True


# ------------------------------------------------------------------ public state + first-run setup
@router.get("/auth/state")
def state(db: DB = Depends(get_db)):
    from .main import __version__
    return {"needs_setup": not db.scalar(select(func.count(Person.id)).where(Person.role == "owner")),
            "signup_mode": "closed" if vixmode.headless() else S.get("signup_mode"), "email": mailer.enabled(), "version": __version__,
            "vix": vixmode.state()}


@router.get("/session")
def session_state(pr: Principal | None = Depends(optional)):
    return {"signed_in": pr is not None}


class Password(BaseModel):
    password: str = Field(min_length=10, max_length=200)

    @field_validator("password")
    @classmethod
    def _strength(cls, v):
        if v.lower() == v and v.upper() == v and v.isdigit():
            raise ValueError("password needs more than digits")
        if len(set(v)) < 5:
            raise ValueError("password is too repetitive")
        return v


class SetupIn(Password):
    name: str = Field(min_length=2, max_length=160)
    email: str = Field(max_length=200, pattern=EMAIL_RE)
    demo: bool = False


@router.post("/auth/setup")
def setup(body: SetupIn, request: Request, response: Response, db: DB = Depends(get_db)):
    signup_limit.check(client_ip(request))
    if db.scalar(select(func.count(Person.id)).where(Person.role == "owner")):
        raise HTTPException(409, "Kestrel is already set up. Sign in instead.")
    if db.scalar(select(Person).where(func.lower(Person.email) == body.email.lower())):
        raise HTTPException(409, "That email is already used")
    p = Person(name=body.name.strip(), email=body.email.lower().strip(), title="Platform owner", role="owner",
               password_hash=hash_password(body.password), email_verified_at=utcnow(), signup_source="setup")
    db.add(p)
    db.commit()
    token, s = create_session(db, p, request)
    audit(db, Principal(p), "auth.setup", "person", p.id, ip=client_ip(request))
    db.commit()
    set_session_cookie(response, request, token)
    demo = load_demo(db, p) if body.demo else None
    return {"ok": True, "csrf": s.csrf, "demo": demo}


# ------------------------------------------------------------------ sign-up
class SignupIn(Password):
    name: str = Field(min_length=2, max_length=160)
    email: str = Field(max_length=200, pattern=EMAIL_RE)
    company: str = Field("", max_length=160)


@router.post("/auth/signup")
def signup(body: SignupIn, request: Request, response: Response, bg: BackgroundTasks, db: DB = Depends(get_db)):
    signup_limit.check(client_ip(request))
    if not db.scalar(select(func.count(Person.id)).where(Person.role == "owner")):
        raise HTTPException(409, "Kestrel needs its first-run setup before anyone can sign up")
    mode = S.get("signup_mode")
    email = body.email.lower().strip()
    existing = db.scalar(select(Person).where(func.lower(Person.email) == email))
    if existing and existing.password_hash:
        raise HTTPException(409, "An account with this email exists. Sign in, or reset your password.")
    if existing:
        # Someone an admin already added: they can claim the account only by proving they own the inbox.
        if not mailer.enabled():
            raise HTTPException(409, "Your administrator already added you. Ask them to set your password.")
        tok = _token(db, existing, "verify", 48, {"password_hash": hash_password(body.password)})
        audit(db, None, "auth.claim_requested", "person", existing.id, ip=client_ip(request), company_id=existing.company_id)
        db.commit()
        send_verify(bg, request, existing, tok)
        return {"status": "check_email"}
    if mode == "closed":
        raise HTTPException(403, "Sign-up is closed. Ask an administrator for an invitation.")
    if mode == "verify" and not mailer.enabled():
        raise HTTPException(503, "Sign-up needs email confirmation, but email is not set up yet. Ask the administrator.")
    from . import vixmode
    if vixmode.enabled():
        if vixmode.headless():
            raise HTTPException(403, "vix runs on its agents now, so new accounts are closed.")
        co, role, title = vixmode.company(db), "member", "Member"
    else:
        co = _company_for(db, body.company.strip() or f"{body.name.strip().split()[0]}'s company")
        role, title = "company_admin", "Company admin"
    p = Person(name=body.name.strip(), email=email, role=role, title=title, company_id=co.id,
               password_hash=hash_password(body.password), signup_source="signup",
               active=mode != "verify", email_verified_at=None)
    db.add(p)
    db.flush()
    audit(db, None, "auth.signup", "person", p.id, {"company": co.name, "mode": mode}, ip=client_ip(request), company_id=co.id)
    if mode == "verify":
        tok = _token(db, p, "verify", 48)
        db.commit()
        send_verify(bg, request, p, tok)
        return {"status": "check_email"}
    db.commit()
    if mailer.enabled():  # open mode: still confirm the address, but don't block sign-in on it
        tok = _token(db, p, "verify", 48)
        db.commit()
        send_verify(bg, request, p, tok)
    token, s = create_session(db, p, request)
    set_session_cookie(response, request, token)
    return {"status": "signed_in", "csrf": s.csrf}


@router.get("/auth/verify")
def verify(token: str, request: Request, db: DB = Depends(get_db)):
    t = _take(db, token, ("verify",))
    if t is None:
        db.commit()
        return RedirectResponse("/#link-expired", status_code=303)
    p = db.get(Person, t.person_id)
    p.email_verified_at = utcnow()
    if (t.payload or {}).get("password_hash"):
        p.password_hash = t.payload["password_hash"]
    if p.signup_source == "signup" or (t.payload or {}).get("password_hash"):
        p.active = True
    audit(db, Principal(p), "auth.email_verified", "person", p.id, ip=client_ip(request), company_id=p.company_id)
    db.commit()
    resp = RedirectResponse("/#welcome", status_code=303)
    if p.active:
        tok, _ = create_session(db, p, request)
        set_session_cookie(resp, request, tok)
    return resp


# ------------------------------------------------------------------ sign-in, forgot, reset
class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)
    code: str = Field("", max_length=20)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: DB = Depends(get_db)):
    login_limit.check(client_ip(request))
    p = db.scalar(select(Person).where(func.lower(Person.email) == body.email.strip().lower()))
    if p and p.locked_until and p.locked_until > utcnow():
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    if not p or not verify_password(body.password, p.password_hash):
        if p:
            p.failed_logins += 1
            if p.failed_logins >= 5:
                p.locked_until, p.failed_logins = utcnow() + timedelta(minutes=15), 0
            audit(db, None, "auth.login_failed", "person", p.id, ip=client_ip(request), company_id=p.company_id)
            db.commit()
        raise HTTPException(401, "Email or password is wrong")
    from . import vixmode
    if vixmode.blocked_session(p):
        raise HTTPException(403, "vix runs on its agents now; people's sign-in is off. The founder enters from vix.")
    if not p.active:
        if p.signup_source == "signup" and p.email_verified_at is None:
            raise HTTPException(403, "Confirm your email first. We sent you a link when you signed up.")
        raise HTTPException(403, "This account is turned off. Ask your administrator.")
    from .sso import password_login_blocked
    if password_login_blocked(db, p):
        raise HTTPException(403, {"message": "Your company signs in with single sign-on. Use 'Sign in with SSO'.", "sso": True})
    if p.totp_enabled:
        from . import totp
        if not body.code:
            raise HTTPException(401, {"message": "Enter the 6-digit code from your authenticator app.", "needs_2fa": True})
        if not totp.check_login(p, body.code):
            p.failed_logins += 1
            if p.failed_logins >= 5:
                p.locked_until, p.failed_logins = utcnow() + timedelta(minutes=15), 0
            audit(db, None, "auth.2fa_failed", "person", p.id, ip=client_ip(request), company_id=p.company_id)
            db.commit()
            raise HTTPException(401, {"message": "That code didn't work. Try the next one, or a recovery code.", "needs_2fa": True})
    p.failed_logins, p.locked_until = 0, None
    token, s = create_session(db, p, request)
    audit(db, Principal(p), "auth.login", "person", p.id, ip=client_ip(request))
    db.commit()
    set_session_cookie(response, request, token)
    return {"ok": True, "csrf": s.csrf}


@router.post("/auth/logout")
def logout(response: Response, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.session is not None:
        db.delete(db.get(Session, pr.session.id))
        db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


class ForgotIn(BaseModel):
    email: str = Field(max_length=200)


@router.post("/auth/forgot")
def forgot(body: ForgotIn, request: Request, bg: BackgroundTasks, db: DB = Depends(get_db)):
    mail_limit.check(client_ip(request))
    if not mailer.enabled():
        return {"ok": True, "email": False}
    p = db.scalar(select(Person).where(func.lower(Person.email) == body.email.strip().lower()))
    if p and p.active:
        tok = _token(db, p, "reset", 1)
        audit(db, None, "auth.reset_requested", "person", p.id, ip=client_ip(request), company_id=p.company_id)
        db.commit()
        send_reset(bg, request, p, tok)
    return {"ok": True, "email": True}  # same answer whether or not the account exists


class ResetIn(Password):
    token: str = Field(min_length=10, max_length=200)


@router.post("/auth/reset")
def reset(body: ResetIn, request: Request, response: Response, db: DB = Depends(get_db)):
    t = _take(db, body.token, ("reset", "invite"))
    if t is None:
        db.commit()
        raise HTTPException(400, "This link has expired or was already used. Ask for a new one.")
    p = db.get(Person, t.person_id)
    if not p.active and t.purpose == "reset":
        raise HTTPException(403, "This account is turned off")
    p.password_hash, p.email_verified_at, p.active = hash_password(body.password), utcnow(), True
    p.failed_logins, p.locked_until = 0, None
    db.execute(Session.__table__.delete().where(Session.person_id == p.id))
    audit(db, Principal(p), f"auth.{t.purpose}_completed", "person", p.id, ip=client_ip(request), company_id=p.company_id)
    db.commit()
    token, s = create_session(db, p, request)
    set_session_cookie(response, request, token)
    return {"ok": True, "csrf": s.csrf}


# ------------------------------------------------------------------ owner settings
PROVIDERS = ("anthropic", "openai", "google", "openrouter", "ollama", "simulated")


@router.get("/settings")
def get_settings(pr: Principal = Depends(require("owner"))):
    return {"settings": S.public_view(), "providers": {p: P.configured(p) for p in PROVIDERS}, "email": mailer.enabled()}


class SettingsIn(BaseModel):
    values: dict = {}
    clear: list[str] = []


@router.put("/settings")
def put_settings(body: SettingsIn, request: Request, pr: Principal = Depends(require("owner")), db: DB = Depends(get_db)):
    changes = {}
    for k, v in body.values.items():
        d = S.BY_KEY.get(k)
        if d is None:
            raise HTTPException(400, f"Unknown setting {k}")
        if d.kind == "secret" and (v is None or str(v).strip() == ""):
            continue  # blank secret = keep the stored one
        try:
            changes[k] = S.validate(k, v)
        except ValueError as e:
            raise HTTPException(422, str(e))
    if changes.get("signup_mode") == "verify" and not (
            (changes.get("smtp_host") or S.get("smtp_host")) and (changes.get("smtp_from") or S.get("smtp_from"))):
        raise HTTPException(422, "Set up Email first: 'confirm email' sign-up needs an SMTP host and From address")
    S.save(changes, pr.id)
    if body.clear:
        S.clear(body.clear)
    audit(db, pr, "settings.update", "settings", "", {"changed": sorted(changes), "cleared": sorted(body.clear),
                                                      "values": {k: v for k, v in changes.items() if S.BY_KEY[k].kind != "secret"}},
          ip=client_ip(request))
    db.commit()
    return {"ok": True, "changed": sorted(changes) + sorted(body.clear)}


class TestIn(BaseModel):
    target: str


@router.post("/settings/test")
async def test_settings(body: TestIn, pr: Principal = Depends(require("owner"))):
    if body.target in PROVIDERS:
        return await P.test(body.target)
    if body.target == "email":
        if not mailer.enabled():
            return {"ok": False, "detail": "Set an SMTP host and From address first"}
        import asyncio
        try:
            text, html = mailer.button_email("Email works", "This is a test message from your Kestrel server.",
                                             "Open Kestrel", S.get("public_url") or "https://kestrel.local")
            await asyncio.to_thread(mailer.send, pr.person.email, "Kestrel test email", text, html)
            return {"ok": True, "detail": f"sent to {pr.person.email}"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "detail": f"{type(e).__name__}: {e}"[:240]}
    raise HTTPException(400, "Unknown test target")


# ------------------------------------------------------------------ demo data switch (owner)
def load_demo(db: DB, owner: Person) -> dict:
    import os
    from .agents import scout
    from .seed import STRUGGLING, demo_present, harbor_missing, seed_demo
    only = STRUGGLING if harbor_missing(db) else None
    if demo_present(db) and not only:
        return {"loaded": False, "detail": "Demo data is already loaded"}
    preset = os.environ.get("KESTREL_DEMO_PASSWORD")
    os.environ["KESTREL_DEMO_PASSWORD"] = preset or secrets.token_urlsafe(10)
    try:
        creds = seed_demo(db, force=True, only=only)
    finally:
        if not preset:
            os.environ.pop("KESTREL_DEMO_PASSWORD", None)
    scout.run(db, owner.id)
    return {"loaded": True, "accounts": creds}


@router.post("/admin/demo")
def demo_on(request: Request, pr: Principal = Depends(require("owner")), db: DB = Depends(get_db)):
    r = load_demo(db, db.get(Person, pr.id))
    audit(db, pr, "demo.load", "demo", "", {"loaded": r["loaded"]}, ip=client_ip(request))
    db.commit()
    return r


@router.delete("/admin/demo")
def demo_off(request: Request, pr: Principal = Depends(require("owner")), db: DB = Depends(get_db)):
    from .seed import wipe_demo
    wipe_demo(db)
    audit(db, pr, "demo.wipe", "demo", "", ip=client_ip(request))
    db.commit()
    return {"ok": True}
