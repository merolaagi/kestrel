"""Sessions, the signed-in principal, and tenancy scoping. Every data route goes through Principal."""
from __future__ import annotations

import hmac
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from . import settings_store as S
from .db import get_db
from .models import AuditLog, Department, Person, Session, utcnow
from .security import new_session_token, token_hash
import secrets

COOKIE = "kestrel_session"
CSRF_HEADER = "x-csrf-token"


@dataclass
class Principal:
    person: Person
    session: Session | None = None
    scope_company: int | None = None  # owners: the company picked in the scope bar (x-kestrel-company)
    bridged: bool = False  # vix mode: a server-to-server call from vix (no cookie, so no CSRF)

    @property
    def id(self) -> int:
        return self.person.id

    @property
    def role(self) -> str:
        return self.person.role

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"

    def company_filter(self) -> int | None:
        """None means every company (owner). Otherwise the one company this person belongs to."""
        return None if self.is_owner else self.person.company_id

    def dept_filter(self) -> int | None:
        """A department restriction for dept_head and member roles."""
        if self.role in ("dept_head", "member"):
            return self.person.department_id
        return None

    def person_filter(self) -> int | None:
        return self.person.id if self.role == "member" else None

    def can_see_company(self, company_id: int | None) -> bool:
        return self.is_owner or (company_id is not None and company_id == self.person.company_id)

    def can_see_dept(self, dept: Department | None) -> bool:
        if dept is None:
            return False
        if not self.can_see_company(dept.company_id):
            return False
        d = self.dept_filter()
        return d is None or d == dept.id

    def can_manage_dept(self, dept: Department) -> bool:
        if self.is_owner:
            return True
        if self.role == "company_admin":
            return dept.company_id == self.person.company_id
        if self.role == "dept_head":
            return dept.id == self.person.department_id
        return False

    def can_name_individuals(self, dept: Department | None = None) -> bool:
        if self.role in ("owner", "company_admin"):
            return dept is None or self.can_see_company(dept.company_id)
        if self.role == "dept_head":
            return dept is not None and dept.id == self.person.department_id
        return False


def client_ip(request: Request) -> str:
    return (request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (request.client.host if request.client else ""))


def create_session(db: DB, person: Person, request: Request) -> tuple[str, Session]:
    token = new_session_token()
    s = Session(token_hash=token_hash(token), csrf=secrets.token_urlsafe(24), person_id=person.id,
                expires_at=utcnow() + timedelta(hours=int(S.get("session_hours"))), ip=client_ip(request),
                user_agent=(request.headers.get("user-agent") or "")[:300])
    db.add(s)
    person.last_login_at = utcnow()
    db.commit()
    return token, s


def _load(request: Request, db: DB) -> Principal | None:
    from . import vixmode
    if vixmode.enabled() and request.headers.get("x-vix-bridge"):
        bp = vixmode.bridge_person(request, db)
        return Principal(person=bp, bridged=True) if bp is not None else None
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    s = db.scalar(select(Session).where(Session.token_hash == token_hash(token)))
    if not s or s.expires_at < utcnow():
        return None
    p = db.get(Person, s.person_id)
    if not p or not p.active or vixmode.blocked_session(p):
        return None
    return Principal(person=p, session=s)


def current(request: Request, db: DB = Depends(get_db)) -> Principal:
    pr = _load(request, db)
    if pr is None:
        raise HTTPException(401, "Sign in required")
    if request.method not in ("GET", "HEAD", "OPTIONS") and not pr.bridged:
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not hmac.compare_digest(sent, pr.session.csrf):
            raise HTTPException(403, "CSRF token missing or invalid")
    _scope(request, db, pr)
    return pr


def _scope(request: Request, db, pr: Principal) -> None:
    """An owner belongs to no company; the company picked in the scope bar is where their builds live."""
    raw = request.headers.get("x-kestrel-company", "")
    if pr.is_owner and raw.isdigit():
        from .models import Company
        if db.get(Company, int(raw)) is not None:
            pr.scope_company = int(raw)
    from . import vixmode
    if pr.is_owner and pr.scope_company is None and vixmode.enabled():
        pr.scope_company = vixmode.company_id()


def optional(request: Request, db: DB = Depends(get_db)) -> Principal | None:
    pr = _load(request, db)
    if pr is not None:
        _scope(request, db, pr)
    return pr


def require(*roles: str):
    def dep(pr: Principal = Depends(current)) -> Principal:
        if pr.role not in roles:
            raise HTTPException(403, "Your role cannot do this")
        return pr
    return dep


def audit(db: DB, pr: Principal | None, action: str, target_type: str = "", target_id: str | int = "",
          detail: dict | None = None, ip: str = "", company_id: int | None = None) -> None:
    db.add(AuditLog(actor_id=pr.id if pr else None, action=action, target_type=target_type,
                    target_id=str(target_id), detail=detail or {}, ip=ip,
                    company_id=company_id if company_id is not None else (pr.person.company_id if pr else None)))


def is_https(request: Request) -> bool:
    """True when the browser reached us over HTTPS (directly, or via Cloudflare Tunnel's X-Forwarded-Proto)."""
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


def set_session_cookie(response, request: Request, token: str) -> None:
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=is_https(request),
                        max_age=int(S.get("session_hours")) * 3600, path="/")
