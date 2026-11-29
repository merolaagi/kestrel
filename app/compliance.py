"""Compliance agent, inline part: scans every prompt (gateway and Studio) for sensitive data before it leaves.

Policy pii_mode per company: off | log (record only) | redact (replace before sending) | block (refuse the call).
Events record which kinds were found and what was done; the sensitive text itself is never stored."""
from __future__ import annotations

import re

from sqlalchemy import select

from .db import SessionLocal
from .models import ComplianceEvent, Person, Policy


def _luhn(num: str) -> bool:
    d = [int(c) for c in re.sub(r"\D", "", num)][::-1]
    if not 13 <= len(d) <= 19:
        return False
    s = sum(d[0::2]) + sum(sum(divmod(2 * x, 10)) for x in d[1::2])
    return s % 10 == 0


DETECTORS = [
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"), None),
    ("api_key", re.compile(r"\b(?:sk-(?:ant-|proj-|admin-)?[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36}|gh[ousr]_[A-Za-z0-9]{36}|"
                           r"xox[abposr]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|kst_[A-Za-z0-9_-]{30,})\b"), None),
    ("ssn", re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"), None),
    ("card", re.compile(r"\b(?:\d[ -]?){13,19}\b"), _luhn),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,3})?\b"), None),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), None),
    ("phone", re.compile(r"(?<![\w-])(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?![\w-])"), None),
]
LABEL = {"private_key": "[PRIVATE KEY]", "api_key": "[API KEY]", "ssn": "[SSN]", "card": "[CARD]", "iban": "[IBAN]",
         "email": "[EMAIL]", "phone": "[PHONE]"}


def scan(text: str) -> dict:
    found: dict = {}
    for kind, rx, check in DETECTORS:
        for m in rx.finditer(text or ""):
            if check is None or check(m.group(0)):
                found[kind] = found.get(kind, 0) + 1
    return found


def redact(text: str) -> str:
    for kind, rx, check in DETECTORS:
        text = rx.sub(lambda m: LABEL[kind] if (check is None or check(m.group(0))) else m.group(0), text or "")
    return text


class ComplianceBlocked(Exception):
    def __init__(self, kinds: dict):
        super().__init__("blocked")
        self.kinds = kinds
        self.message = ("Your message contains sensitive data (" + ", ".join(sorted(kinds)) +
                        "). Your company's policy blocks sending it to AI models. Remove it and try again.")


def mode_for(company_id: int | None) -> str:
    if not company_id:
        return "off"
    with SessionLocal() as db:
        pol = db.scalar(select(Policy).where(Policy.company_id == company_id))
        return pol.pii_mode if pol else "log"


def _texts(messages: list) -> list[tuple[int, str]]:
    out = []
    for i, m in enumerate(messages or []):
        if m.get("role") in ("user", "system", "tool") or m.get("role") is None:
            c = m.get("content")
            if isinstance(c, str):
                out.append((i, c))
            elif isinstance(c, list):
                out.append((i, " ".join(p.get("text", "") for p in c if isinstance(p, dict))))
    return out


def screen(person: Person | None, company_id: int | None, messages: list, platform: str, model: str,
           system: str = "") -> list:
    """Return the messages to send (redacted if the policy says so). Raises ComplianceBlocked when blocking."""
    cid = company_id or (person.company_id if person else None)
    mode = mode_for(cid)
    if mode == "off":
        return messages
    found: dict = {}
    for _, t in _texts(messages):
        for k, n in scan(t).items():
            found[k] = found.get(k, 0) + n
    for k, n in scan(system).items():
        found[k] = found.get(k, 0) + n
    if not found:
        return messages
    with SessionLocal() as db:
        db.add(ComplianceEvent(company_id=cid, department_id=person.department_id if person else None,
                               person_id=person.id if person else None, platform=platform, model=model, kinds=found,
                               action=mode))
        db.commit()
    if mode == "block":
        raise ComplianceBlocked(found)
    if mode == "redact":
        out = []
        for m in messages:
            m = dict(m)
            if isinstance(m.get("content"), str) and m.get("role") in ("user", "system", "tool", None):
                m["content"] = redact(m["content"])
            elif isinstance(m.get("content"), list):
                m["content"] = [dict(p, text=redact(p.get("text", ""))) if isinstance(p, dict) and "text" in p else p for p in m["content"]]
            out.append(m)
        return out
    return messages
