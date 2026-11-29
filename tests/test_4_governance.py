import asyncio
import json
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app import connectors as CN
from app import sso, totp
from app.db import SessionLocal
from app.models import ComplianceEvent, Person, Policy, UsageEvent, utcnow
from tests.conftest import login

ADMIN = ("admin@northwind.demo", "demo-password-123")
OWNER = ("owner@test.local", "owner-password-123")


@pytest.fixture
def admin(client):
    return login(client, *ADMIN)


def _key(client, h):
    return client.post("/api/keys", headers=h, json={"name": "gov"}).json()["key"]


def _call(client, key, content, model="kestrel-sim-large", task="chat"):
    return client.post("/v1/chat/completions", headers={"Authorization": f"Bearer {key}", "X-Kestrel-Task": task},
                       json={"model": model, "messages": [{"role": "user", "content": content}]})


def test_compliance_block_redact_log(client, admin):
    me = client.get("/api/me").json()
    cid = me["company"]["id"]
    key = _key(client, admin)
    client.put(f"/api/policies/{cid}", headers=admin, json={"pii_mode": "block"})
    client.cookies.clear()
    r = _call(client, key, "charge card 4111 1111 1111 1111 please")
    assert r.status_code == 400 and r.json()["error"]["code"] == "compliance_blocked"
    assert _call(client, key, "order 1234 5678 9012 3456 arrived").status_code == 200  # fails Luhn: not a card
    admin = login(client, *ADMIN)
    client.put(f"/api/policies/{cid}", headers=admin, json={"pii_mode": "redact"})
    client.cookies.clear()
    r = _call(client, key, "email jane@acme.com about SSN 123-45-6789")
    assert r.status_code == 200 and "jane@acme.com" not in r.json()["choices"][0]["message"]["content"]
    assert "[EMAIL]" in r.json()["choices"][0]["message"]["content"]
    admin = login(client, *ADMIN)
    v = client.get("/api/compliance").json()
    assert v["by_action"].get("block") and v["by_action"].get("redact") and v["kinds"].get("ssn")
    client.put(f"/api/policies/{cid}", headers=admin, json={"pii_mode": "log"})


def test_finops_auto_route_and_savings(client, admin):
    cid = client.get("/api/me").json()["company"]["id"]
    key = _key(client, admin)
    client.put(f"/api/policies/{cid}", headers=admin, json={"auto_route": True})
    client.cookies.clear()
    r = _call(client, key, "summarize this long note " * 50, task="summarize")
    assert r.status_code == 200 and r.headers.get("x-kestrel-routed-from") == "kestrel-sim-large"
    assert r.json()["model"] == "kestrel-sim-small"
    r2 = _call(client, key, "write code", task="coding")
    assert "x-kestrel-routed-from" not in r2.headers
    admin = login(client, *ADMIN)
    f = client.get("/api/finops").json()
    assert f["auto_route"] and f["saved_usd"] >= 0 and any(x["from"] == "kestrel-sim-large" for x in f["routes"])
    client.put(f"/api/policies/{cid}", headers=admin, json={"auto_route": False})


def test_finops_agent_proposes_routing(client, admin):
    me = client.get("/api/me").json()
    with SessionLocal() as db:
        p = db.scalar(select(Person).where(Person.email == ADMIN[0]))
        for i in range(5):
            db.add(UsageEvent(company_id=p.company_id, department_id=None, person_id=p.id, platform="gateway", provider="simulated",
                              model="kestrel-sim-large", task_type="summarize", input_tokens=2_000_000, output_tokens=500_000,
                              cost_usd=13.5, ts=utcnow() - timedelta(days=i), source="gateway"))
        db.commit()
    h = login(client, *OWNER)
    out = client.post("/api/agents/sweep", headers=h).json()
    assert set(out) == {"scout", "finops", "compliance", "lookout"}
    h = login(client, *ADMIN)
    f = [x for x in client.get("/api/findings").json() if x["kind"] == "finops_routing" and x["company_id"] == me["company"]["id"]]
    assert f and f[0]["action"]["type"] == "enable_auto_route"
    r = client.post(f"/api/findings/{f[0]['id']}/decide", headers=h, json={"decision": "approve"})
    assert r.json()["status"] == "applied"
    assert client.get(f"/api/policies/{me['company']['id']}").json()["auto_route"] is True
    client.put(f"/api/policies/{me['company']['id']}", headers=h, json={"auto_route": False})


PIHOLE = """Nov 27 10:01:02 dnsmasq[123]: query[A] chatgpt.com from 192.168.1.20
Nov 27 10:01:05 dnsmasq[123]: query[A] chatgpt.com from 192.168.1.21
Nov 27 10:02:00 dnsmasq[123]: query[A] www.google.com from 192.168.1.20
Nov 27 10:03:00 dnsmasq[123]: query[AAAA] chat.deepseek.com from 192.168.1.22
"""


def test_shadow_ai_upload_push_lookout(client, admin):
    r = client.post("/api/shadow/upload", headers=admin, files={"file": ("pihole.log", PIHOLE, "text/plain")}).json()
    assert r["lines_matched"] == 3 and set(r["tools"]) == {"ChatGPT", "DeepSeek"}
    csv = "timestamp,user,domain\n2026-11-27T11:00:00,ava@northwind.demo,claude.ai\n2026-11-27T11:05:00,bob@northwind.demo,https://claude.ai/chat\n"
    client.post("/api/shadow/upload", headers=admin, files={"file": ("proxy.csv", csv, "text/csv")})
    tok = client.post("/api/shadow/tokens", headers=admin).json()["token"]
    client.cookies.clear()
    lines = "\n".join(json.dumps({"ts": time.time(), "client": f"10.0.0.{i}", "domain": "chatgpt.com"}) for i in range(3))
    assert client.post("/ingest/shadow", content=lines, headers={"x-kestrel-ingest-token": tok}).json()["lines_matched"] == 3
    assert client.post("/ingest/shadow", content=lines, headers={"x-kestrel-ingest-token": "ksi_bad"}).status_code == 401
    admin = login(client, *ADMIN)
    v = client.get("/api/shadow").json()
    chat = next(t for t in v["tools"] if t["tool"] == "ChatGPT")
    assert chat["clients"] == 5 and chat["status"] == "unreviewed"
    h = login(client, *OWNER)
    client.post("/api/agents/sweep", headers=h)
    h = login(client, *ADMIN)
    f = [x for x in client.get("/api/findings").json() if x["kind"] == "shadow_ai" and "ChatGPT" in x["title"]]
    assert f
    client.post(f"/api/findings/{f[0]['id']}/decide", headers=h, json={"decision": "approve"})
    assert next(t for t in client.get("/api/shadow").json()["tools"] if t["tool"] == "ChatGPT")["status"] == "sanctioned"


def test_connector_sync_idempotent(client, admin, monkeypatch):
    day = (utcnow() - timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)

    async def fake(key, start):
        return ([{"day": day, "model": "gpt-5-2026-08-01", "input": 100000, "output": 20000, "requests": 4,
                  "ids": ["proj_1", "user_9"], "email": "admin@northwind.demo"},
                 {"day": day, "model": "gpt-5-mini", "input": 50000, "output": 1000, "requests": 2, "ids": ["proj_2"], "email": ""}],
                {"users": {"user_9": "admin@northwind.demo"}})

    monkeypatch.setitem(CN.FETCH, "openai", fake)
    r = client.post("/api/connectors", headers=admin, json={"vendor": "openai", "admin_key": "sk-admin-test-123456"}).json()
    assert r["status"].startswith("ok: 2")
    cs = client.get("/api/connectors").json()
    assert cs[0]["rows"] == 2 and "proj_2" in cs[0]["discovered"]["ids"]
    assert client.post(f"/api/connectors/{r['id']}/sync", headers=admin).json()["status"].startswith("ok")
    assert client.get("/api/connectors").json()[0]["rows"] == 2  # re-sync replaced, not duplicated
    with SessionLocal() as db:
        rows = list(db.scalars(select(UsageEvent).where(UsageEvent.source == "connector")))
        assert any(r.model == "gpt-5" and r.cost_usd > 0 for r in rows)  # dated name priced via catalog
    d = client.get("/api/departments").json()[0]
    assert client.put(f"/api/connectors/{r['id']}", headers=admin, json={"key_map": {"proj_2": d["id"]}}).status_code == 200
    client.post(f"/api/connectors/{r['id']}/sync", headers=admin)
    with SessionLocal() as db:
        assert any(r.department_id == d["id"] and r.model == "gpt-5-mini" for r in db.scalars(select(UsageEvent).where(UsageEvent.source == "connector")))


def test_two_factor(client):
    h = login(client, "analyst@northwind.demo", "demo-password-123")
    s = client.post("/api/me/2fa/setup", headers=h).json()
    secret = s["secret"].replace(" ", "")
    assert s["uri"].startswith("otpauth://totp/Kestrel:")
    assert client.post("/api/me/2fa/enable", headers=h, json={"code": "000000"}).status_code == 400
    r = client.post("/api/me/2fa/enable", headers=h, json={"code": totp.now_code(secret)}).json()
    codes = r["recovery_codes"]
    assert len(codes) == 10
    client.cookies.clear()
    r = client.post("/api/auth/login", json={"email": "analyst@northwind.demo", "password": "demo-password-123"})
    assert r.status_code == 401 and r.json()["detail"]["needs_2fa"]
    r = client.post("/api/auth/login", json={"email": "analyst@northwind.demo", "password": "demo-password-123", "code": totp.now_code(secret)})
    assert r.status_code == 401  # same time step: replay refused
    r = client.post("/api/auth/login", json={"email": "analyst@northwind.demo", "password": "demo-password-123", "code": codes[0]})
    assert r.status_code == 200
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"email": "analyst@northwind.demo", "password": "demo-password-123", "code": codes[0]}).status_code == 401
    with SessionLocal() as db:
        p = db.scalar(select(Person).where(Person.email == "analyst@northwind.demo"))
        p.totp_enabled, p.failed_logins, p.locked_until = False, 0, None
        db.commit()


def test_require_2fa_flag(client, admin):
    cid = client.get("/api/me").json()["company"]["id"]
    client.put(f"/api/policies/{cid}", headers=admin, json={"require_2fa": True})
    assert client.get("/api/me").json()["must_enroll_2fa"] is True
    client.put(f"/api/policies/{cid}", headers=admin, json={"require_2fa": False})


def test_oidc_sso(client, admin, monkeypatch):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="k1", use="sig", alg="RS256")
    ISS = "https://idp.example.com"
    state = {}

    async def fake_discover(issuer):
        return {"issuer": ISS, "authorization_endpoint": ISS + "/authorize", "token_endpoint": ISS + "/token", "jwks_uri": ISS + "/jwks"}

    async def fake_exchange(url, data):
        assert data["code"] == "good-code" and data["code_verifier"]
        claims = {"iss": ISS, "aud": "kestrel-client", "sub": "u1", "email": state["email"], "email_verified": True,
                  "name": "Sso Person", "nonce": state["nonce"], "iat": int(time.time()), "exp": int(time.time()) + 300}
        return {"id_token": jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})}

    async def fake_jwks(uri):
        return jwt.PyJWKSet.from_dict({"keys": [jwk]})

    monkeypatch.setattr(sso, "discover", fake_discover)
    monkeypatch.setattr(sso, "exchange", fake_exchange)
    monkeypatch.setattr(sso, "jwks", fake_jwks)
    r = client.put("/api/sso", headers=admin, json={"issuer": ISS, "client_id": "kestrel-client", "client_secret": "s3cret",
                                                     "domains": ["northwind.demo"], "auto_provision": True})
    assert r.status_code == 200, r.text
    assert client.get("/api/auth/sso/check?email=x@northwind.demo").json()["sso"] is True
    client.cookies.clear()
    for email, expect_role in (("sso.new@northwind.demo", "member"), ("admin@northwind.demo", "company_admin")):
        client.cookies.clear()
        r = client.get(f"/api/auth/sso/start?email={email}", follow_redirects=False)
        q = parse_qs(urlparse(r.headers["location"]).query)
        assert q["code_challenge_method"] == ["S256"]
        state.update(email=email, nonce=q["nonce"][0])
        r = client.get(f"/api/auth/sso/callback?code=good-code&state={q['state'][0]}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("#engine"), r.headers["location"]
        me = client.get("/api/me").json()
        assert me["email"] == email and me["role"] == expect_role
    client.cookies.clear()
    r = client.get("/api/auth/sso/start?email=admin@northwind.demo", follow_redirects=False)
    assert "sso-failed" in client.get("/api/auth/sso/callback?code=good-code&state=WRONG", follow_redirects=False).headers["location"]
    admin = login(client, *ADMIN)
    client.put("/api/sso", headers=admin, json={"issuer": ISS, "client_id": "kestrel-client", "domains": ["northwind.demo"], "enforce": True})
    client.cookies.clear()
    r = client.post("/api/auth/login", json={"email": "analyst@northwind.demo", "password": "demo-password-123"})
    assert r.status_code == 403 and r.json()["detail"]["sso"]
    with SessionLocal() as db:
        from app.models import SSOConfig
        db.delete(db.scalar(select(SSOConfig)))
        db.commit()


def test_redis_backend_logic():
    from app.ratelimit import Redis

    class Pipe:
        def __init__(self, store, key=None):
            self.store, self.key = store, None

        def incr(self, k):
            self.key = k
            self.store[k] = self.store.get(k, 0) + 1

        def expire(self, k, t):
            pass

        def execute(self):
            return [self.store[self.key], True]

    class Fake:
        def __init__(self):
            self.store = {}

        def pipeline(self):
            return Pipe(self.store)

    rl = Redis(Fake())
    assert all(rl.hit("k", 3, 60)[0] for _ in range(3))
    ok, retry = rl.hit("k", 3, 60)
    assert not ok and retry > 0
