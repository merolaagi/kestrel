import re

import pytest
from sqlalchemy import select

from app import mailer
from app import settings_store as S
from app.db import SessionLocal
from app.models import AppSetting, Person
from tests.conftest import login

OWNER = ("owner@test.local", "owner-password-123")
OUTBOX = []


@pytest.fixture
def mail(monkeypatch):
    OUTBOX.clear()
    monkeypatch.setattr(mailer, "send", lambda to, subj, text, html=None: OUTBOX.append((to, subj, text)))
    S.save({"smtp_host": "smtp.test.local", "smtp_from": "kestrel@test.local"}, None)
    yield OUTBOX
    S.clear(["smtp_host", "smtp_from", "signup_mode"])


def _link(text):
    return re.search(r"https?://\S+", text).group(0)


def test_state_and_setup_guard(client):
    st = client.get("/api/auth/state").json()
    assert st["needs_setup"] is False and st["signup_mode"] == "open"
    r = client.post("/api/auth/setup", json={"name": "X Y", "email": "x@y.com", "password": "another-pass-99"})
    assert r.status_code == 409


def test_first_run_setup_creates_owner(client):
    with SessionLocal() as db:
        o = db.scalar(select(Person).where(Person.role == "owner"))
        o.role = "company_admin"
        db.commit()
    try:
        assert client.get("/api/auth/state").json()["needs_setup"] is True
        client.cookies.clear()
        r = client.post("/api/auth/setup", json={"name": "Manish", "email": "first@owner.test", "password": "first-owner-pass-1"})
        assert r.status_code == 200, r.text
        assert client.get("/api/me").json()["role"] == "owner"
    finally:
        with SessionLocal() as db:
            db.delete(db.scalar(select(Person).where(Person.email == "first@owner.test")))
            db.scalar(select(Person).where(Person.email == OWNER[0])).role = "owner"
            db.commit()


def test_open_signup_creates_company_admin(client):
    client.cookies.clear()
    r = client.post("/api/auth/signup", json={"name": "Nia Open", "email": "nia@open.test", "password": "nia-password-1", "company": "Open Co"})
    assert r.status_code == 200 and r.json()["status"] == "signed_in", r.text
    me = client.get("/api/me").json()
    assert me["role"] == "company_admin" and me["company"]["name"] == "Open Co"
    client.cookies.clear()
    r = client.post("/api/auth/signup", json={"name": "Nia Again", "email": "NIA@open.test", "password": "nia-password-1"})
    assert r.status_code == 409


def test_weak_password_rejected(client):
    r = client.post("/api/auth/signup", json={"name": "Weak", "email": "weak@x.test", "password": "1111111111"})
    assert r.status_code == 422


def test_closed_signup(client):
    S.save({"signup_mode": "closed"}, None)
    try:
        r = client.post("/api/auth/signup", json={"name": "Closed Out", "email": "c@closed.test", "password": "closed-pass-99"})
        assert r.status_code == 403
    finally:
        S.clear(["signup_mode"])


def test_verify_mode_needs_email_then_works(client, mail):
    h = login(client, *OWNER)
    S.clear(["smtp_host"])
    assert client.put("/api/settings", headers=h, json={"values": {"signup_mode": "verify"}}).status_code == 422
    S.save({"smtp_host": "smtp.test.local"}, None)
    assert client.put("/api/settings", headers=h, json={"values": {"signup_mode": "verify"}}).status_code == 200
    client.cookies.clear()
    r = client.post("/api/auth/signup", json={"name": "Vera Verify", "email": "vera@verify.test", "password": "vera-password-1"})
    assert r.json()["status"] == "check_email"
    assert client.post("/api/auth/login", json={"email": "vera@verify.test", "password": "vera-password-1"}).status_code == 403
    link = _link(mail[-1][2])
    assert "/api/auth/verify?token=" in link
    r = client.get(link.split("testserver")[-1], follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("#welcome")
    assert client.post("/api/auth/login", json={"email": "vera@verify.test", "password": "vera-password-1"}).status_code == 200
    r = client.get(link.split("testserver")[-1], follow_redirects=False)
    assert r.headers["location"].endswith("#link-expired")


def test_forgot_and_reset(client, mail):
    client.cookies.clear()
    assert client.post("/api/auth/forgot", json={"email": "nobody@nowhere.test"}).json() == {"ok": True, "email": True}
    assert not mail
    client.post("/api/auth/forgot", json={"email": "analyst@northwind.demo"})
    tok = _link(mail[-1][2]).split("#reset=")[1]
    assert client.post("/api/auth/reset", json={"token": tok, "password": "brand-new-pass-7"}).status_code == 200
    assert client.post("/api/auth/reset", json={"token": tok, "password": "brand-new-pass-8"}).status_code == 400
    login(client, "analyst@northwind.demo", "brand-new-pass-7")


def test_invite_and_claim(client, mail):
    h = login(client, "admin@northwind.demo", "demo-password-123")
    me = client.get("/api/me").json()
    r = client.post("/api/directory/people", headers=h, json={"name": "Ivy Invite", "email": "ivy@northwind.demo",
                                                               "company_id": me["company"]["id"]})
    assert r.json()["invited"] is True and "invited" in mail[-1][1].lower()
    client.cookies.clear()
    r = client.post("/api/auth/signup", json={"name": "Ivy Invite", "email": "ivy@northwind.demo", "password": "ivy-password-12"})
    assert r.json()["status"] == "check_email"
    client.get(_link(mail[-1][2]).split("testserver")[-1], follow_redirects=False)
    login(client, "ivy@northwind.demo", "ivy-password-12")


def test_settings_secrets_encrypted_and_masked(client):
    h = login(client, *OWNER)
    r = client.put("/api/settings", headers=h, json={"values": {"openrouter_api_key": "sk-or-v1-abcdefgh1234", "gateway_rpm": 77}})
    assert r.status_code == 200
    view = {x["key"]: x for x in client.get("/api/settings").json()["settings"]}
    assert view["openrouter_api_key"]["is_set"] and view["openrouter_api_key"]["hint"] == "…1234"
    assert "value" not in view["openrouter_api_key"]
    assert view["gateway_rpm"]["value"] == 77 and view["gateway_rpm"]["source"] == "app"
    with SessionLocal() as db:
        assert "abcdefgh" not in db.get(AppSetting, "openrouter_api_key").value
    assert S.get("openrouter_api_key") == "sk-or-v1-abcdefgh1234"
    assert client.get("/api/me").json()["providers"]["openrouter"] is True
    client.put("/api/settings", headers=h, json={"values": {"openrouter_api_key": ""}})
    assert S.get("openrouter_api_key") == "sk-or-v1-abcdefgh1234"
    client.put("/api/settings", headers=h, json={"clear": ["openrouter_api_key", "gateway_rpm"]})
    assert S.get("openrouter_api_key") == "" and S.get("gateway_rpm") == 120
    assert client.put("/api/settings", headers=h, json={"values": {"gateway_rpm": -5}}).status_code == 422
    assert client.put("/api/settings", headers=h, json={"values": {"ollama_url": "ftp://x"}}).status_code == 422


def test_settings_owner_only(client):
    h = login(client, "admin@northwind.demo", "demo-password-123")
    assert client.get("/api/settings").status_code == 403
    assert client.put("/api/settings", headers=h, json={"values": {"gateway_rpm": 5}}).status_code == 403


def test_simulated_toggle_blocks_gateway(client):
    h = login(client, *OWNER)
    client.put("/api/settings", headers=h, json={"values": {"allow_simulated": False}})
    hk = login(client, "admin@northwind.demo", "demo-password-123")
    key = client.post("/api/keys", headers=hk, json={"name": "t"}).json()["key"]
    client.cookies.clear()
    r = client.post("/v1/chat/completions", headers={"Authorization": f"Bearer {key}"},
                    json={"model": "kestrel-sim-small", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503
    S.clear(["allow_simulated"])


def test_demo_toggle(client):
    h = login(client, *OWNER)
    assert client.delete("/api/admin/demo", headers=h).status_code == 200
    assert client.get("/api/companies").json() == [] or all(c["name"] in ("Open Co",) or "company" in c["name"] for c in client.get("/api/companies").json())
    r = client.post("/api/admin/demo", headers=h).json()
    assert r["loaded"] and r["accounts"]
    assert len([c for c in client.get("/api/companies").json() if c["name"] == "Northwind Logistics"]) == 1


def test_change_email(client):
    h = login(client, *OWNER)
    assert client.post("/api/me/email", headers=h, json={"password": "wrong", "email": "new@owner.test"}).status_code == 400
    assert client.post("/api/me/email", headers=h, json={"password": OWNER[1], "email": "new@owner.test"}).status_code == 200
    login(client, "new@owner.test", OWNER[1])
    h = login(client, "new@owner.test", OWNER[1])
    client.post("/api/me/email", headers=h, json={"password": OWNER[1], "email": OWNER[0]})
