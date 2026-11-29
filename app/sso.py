"""Single sign-on with OpenID Connect, per company: Okta, Microsoft Entra ID (Azure AD), Google Workspace, Auth0,
Keycloak, OneLogin and any other OIDC provider. Authorization-code flow with PKCE, state and nonce; the ID token
is verified against the provider's published keys (issuer, audience, expiry, nonce) before anyone is signed in.

Flow: the sign-in page asks for a work email -> /api/auth/sso/start finds the company by email domain ->
provider -> /api/auth/sso/callback -> session. People are matched by email; with auto-provisioning on,
someone new from an allowed domain gets an account with the company's default role."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from . import settings_store as S
from .auth import Principal, audit, client_ip, create_session, current, set_session_cookie
from .config import settings as boot
from .db import get_db
from .models import Company, Person, SSOConfig, utcnow

router = APIRouter(prefix="/api")
STATE_COOKIE = "kestrel_sso"
_disc: dict = {}
_KEY = hashlib.sha256(("kestrel-sso:" + boot.secret_key).encode()).digest()


async def discover(issuer: str) -> dict:
    issuer = issuer.rstrip("/")
    hit = _disc.get(issuer)
    if hit and hit[0] > time.time():
        return hit[1]
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(issuer + "/.well-known/openid-configuration")
    if r.status_code != 200:
        raise HTTPException(502, f"Could not read the provider's OpenID configuration (HTTP {r.status_code})")
    d = r.json()
    _disc[issuer] = (time.time() + 3600, d)
    return d


async def exchange(token_endpoint: str, data: dict) -> dict:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(token_endpoint, data=data, headers={"accept": "application/json"})
    j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200 or "id_token" not in j:
        raise HTTPException(401, f"Sign-in failed at the provider: {j.get('error_description') or j.get('error') or r.status_code}")
    return j


async def jwks(uri: str):
    import jwt
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(uri)
    return jwt.PyJWKSet.from_dict(r.json())


def _sign(payload: dict) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
    sig = hmac.new(_KEY, raw.encode(), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def _unsign(tok: str) -> dict | None:
    try:
        raw, sig = tok.rsplit(".", 1)
        if not hmac.compare_digest(hmac.new(_KEY, raw.encode(), hashlib.sha256).hexdigest(), sig):
            return None
        d = json.loads(base64.urlsafe_b64decode(raw.encode()))
        return d if d.get("exp", 0) > time.time() else None
    except (ValueError, TypeError):
        return None


def _base(request: Request) -> str:
    return (S.get("public_url") or str(request.base_url)).rstrip("/")


def config_for_email(db: DB, email: str) -> SSOConfig | None:
    dom = email.strip().lower().rsplit("@", 1)[-1]
    for cfg in db.scalars(select(SSOConfig).where(SSOConfig.enabled.is_(True))):
        if dom in [d.lower() for d in cfg.domains or []]:
            return cfg
    return None


@router.get("/auth/sso/check")
def sso_check(email: str, db: DB = Depends(get_db)):
    cfg = config_for_email(db, email)
    return {"sso": bool(cfg), "enforced": bool(cfg and cfg.enforce)}


@router.get("/auth/sso/start")
async def sso_start(email: str, request: Request, db: DB = Depends(get_db)):
    cfg = config_for_email(db, email)
    if cfg is None:
        raise HTTPException(404, "Single sign-on is not set up for that email domain")
    d = await discover(cfg.issuer)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    url = d["authorization_endpoint"] + "?" + urlencode({
        "response_type": "code", "client_id": cfg.client_id, "redirect_uri": _base(request) + "/api/auth/sso/callback",
        "scope": "openid email profile", "state": state, "nonce": nonce, "code_challenge": challenge,
        "code_challenge_method": "S256", "login_hint": email})
    resp = RedirectResponse(url, status_code=303)
    resp.set_cookie(STATE_COOKIE, _sign({"s": state, "n": nonce, "v": verifier, "c": cfg.company_id, "exp": time.time() + 600}),
                    httponly=True, samesite="lax", secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https",
                    max_age=600, path="/api/auth/sso")
    return resp


@router.get("/auth/sso/callback")
async def sso_callback(request: Request, code: str = "", state: str = "", error: str = "", db: DB = Depends(get_db)):
    import jwt
    st = _unsign(request.cookies.get(STATE_COOKIE, ""))
    if error or not st or not code or not hmac.compare_digest(st["s"], state):
        return RedirectResponse("/#sso-failed", status_code=303)
    cfg = db.scalar(select(SSOConfig).where(SSOConfig.company_id == st["c"], SSOConfig.enabled.is_(True)))
    if cfg is None:
        return RedirectResponse("/#sso-failed", status_code=303)
    d = await discover(cfg.issuer)
    tok = await exchange(d["token_endpoint"], {"grant_type": "authorization_code", "code": code, "client_id": cfg.client_id,
                                               "client_secret": S.unseal(cfg.client_secret), "code_verifier": st["v"],
                                               "redirect_uri": _base(request) + "/api/auth/sso/callback"})
    try:
        keyset = await jwks(d["jwks_uri"])
        kid = jwt.get_unverified_header(tok["id_token"]).get("kid")
        key = next((k for k in keyset.keys if k.key_id == kid), None) or keyset.keys[0]
        claims = jwt.decode(tok["id_token"], key.key, algorithms=["RS256", "ES256", "PS256"], audience=cfg.client_id,
                            issuer=d.get("issuer", cfg.issuer), leeway=120)
    except Exception:  # noqa: BLE001
        return RedirectResponse("/#sso-failed", status_code=303)
    if not hmac.compare_digest(claims.get("nonce", ""), st["n"]):
        return RedirectResponse("/#sso-failed", status_code=303)
    email = (claims.get("email") or claims.get("preferred_username") or claims.get("upn") or "").lower()
    if claims.get("email_verified") is False or "@" not in email or email.rsplit("@", 1)[-1] not in [x.lower() for x in cfg.domains or []]:
        return RedirectResponse("/#sso-failed", status_code=303)
    p = db.scalar(select(Person).where(func.lower(Person.email) == email))
    if p is None:
        if not cfg.auto_provision:
            return RedirectResponse("/#sso-no-account", status_code=303)
        p = Person(company_id=cfg.company_id, name=claims.get("name") or email.split("@")[0], email=email,
                   role=cfg.default_role, signup_source="sso", email_verified_at=utcnow())
        db.add(p)
        db.flush()
        audit(db, Principal(p), "auth.sso_provisioned", "person", p.id, ip=client_ip(request), company_id=cfg.company_id)
    elif p.company_id != cfg.company_id and p.role != "owner" or not p.active:
        return RedirectResponse("/#sso-failed", status_code=303)
    db.commit()
    token, _ = create_session(db, p, request)
    audit(db, Principal(p), "auth.sso_login", "person", p.id, ip=client_ip(request), company_id=p.company_id)
    db.commit()
    resp = RedirectResponse("/#engine", status_code=303)
    set_session_cookie(resp, request, token)
    resp.delete_cookie(STATE_COOKIE, path="/api/auth/sso")
    return resp


# ------------------------------------------------------------------ admin configuration
class SSOIn(BaseModel):
    issuer: str = Field(min_length=8, max_length=300, pattern=r"^https://")
    client_id: str = Field(min_length=2, max_length=300)
    client_secret: str | None = Field(None, max_length=2000)
    domains: list[str] = Field(min_length=1)
    auto_provision: bool = True
    default_role: str = Field("member", pattern="^(member|analyst)$")
    enforce: bool = False
    enabled: bool = True


@router.get("/sso")
def get_sso(request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role not in ("owner", "company_admin") or not pr.person.company_id:
        raise HTTPException(403, "Company admins only")
    cfg = db.scalar(select(SSOConfig).where(SSOConfig.company_id == pr.person.company_id))
    out = {"redirect_uri": _base(request) + "/api/auth/sso/callback", "configured": cfg is not None}
    if cfg:
        out.update({"issuer": cfg.issuer, "client_id": cfg.client_id, "secret_set": bool(cfg.client_secret), "domains": cfg.domains,
                    "auto_provision": cfg.auto_provision, "default_role": cfg.default_role, "enforce": cfg.enforce, "enabled": cfg.enabled})
    return out


@router.put("/sso")
async def put_sso(body: SSOIn, request: Request, pr: Principal = Depends(current), db: DB = Depends(get_db)):
    if pr.role not in ("owner", "company_admin") or not pr.person.company_id:
        raise HTTPException(403, "Company admins only")
    cid = pr.person.company_id
    doms = sorted({d.strip().lower().lstrip("@") for d in body.domains if d.strip()})
    for other in db.scalars(select(SSOConfig).where(SSOConfig.company_id != cid)):
        if set(doms) & {x.lower() for x in other.domains or []}:
            raise HTTPException(409, "One of those domains already uses another company's SSO")
    await discover(body.issuer)  # fail early on a wrong issuer URL
    cfg = db.scalar(select(SSOConfig).where(SSOConfig.company_id == cid))
    if cfg is None:
        if not body.client_secret:
            raise HTTPException(422, "Client secret is required the first time")
        cfg = SSOConfig(company_id=cid, issuer=body.issuer, client_id=body.client_id)
        db.add(cfg)
    cfg.issuer, cfg.client_id, cfg.domains = body.issuer.rstrip("/"), body.client_id, doms
    if body.client_secret:
        cfg.client_secret = S.seal(body.client_secret)
    cfg.auto_provision, cfg.default_role, cfg.enforce, cfg.enabled = body.auto_provision, body.default_role, body.enforce, body.enabled
    audit(db, pr, "sso.update", "company", cid, {"issuer": cfg.issuer, "domains": doms, "enforce": cfg.enforce}, ip=client_ip(request),
          company_id=cid)
    db.commit()
    return {"ok": True}


def password_login_blocked(db: DB, person: Person) -> bool:
    if person.role == "owner":
        return False  # the owner can always get in with a password (and 2FA), even if SSO breaks
    cfg = config_for_email(db, person.email)
    return bool(cfg and cfg.enforce and cfg.company_id == person.company_id)
