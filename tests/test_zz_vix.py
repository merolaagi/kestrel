"""vix mode (2.13): the bridge, sync, usage, adopt, headless, the signed entry link, the private-address exception."""
import os

import pytest

from app import vixmode
from app.engine import tools

SECRET = "s" * 40


@pytest.fixture()
def vix(monkeypatch):
    monkeypatch.setenv("KESTREL_MODE", "vix")
    monkeypatch.setattr(vixmode, "SECRET", SECRET)
    monkeypatch.setattr(vixmode, "VIX_URL", "http://127.0.0.1:47540")
    monkeypatch.setattr(vixmode, "VIX_MCP_URL", "http://127.0.0.1:47541/mcp")
    vixmode._mode[1] = 0.0
    yield
    vixmode._mode[1] = 0.0


def B(email=""):
    h = {"x-vix-bridge": SECRET}
    if email:
        h["x-vix-as"] = email
    return h


def test_off_by_default(client):
    assert client.get("/api/vix/state").json() == {"on": False}
    assert client.post("/api/vix/sync", json={}, headers={"x-vix-bridge": SECRET}).status_code == 404


def test_bridge_flow(client, vix):
    c = client
    c.cookies.clear()
    assert c.post("/api/vix/sync", json={}, headers={"x-vix-bridge": "wrong" * 10}).status_code == 404
    r = c.post("/api/vix/sync", headers=B(), json={
        "founder": {"name": "Founder", "email": "founder@vix.local"},
        "departments": [{"name": "Network Operations", "kind": "operations", "budget_usd": 50},
                        {"name": "Finance", "kind": "finance"}],
        "staff": [{"name": "Asha (sim)", "email": "asha@staff.vix.local", "dept": "Network Operations", "title": "NOC engineer"}],
        "agents": [{"name": "Sentinel", "email": "sentinel@agents.vix.local", "dept": "Network Operations", "title": "agent"},
                   {"name": "Ledger", "email": "ledger@agents.vix.local", "dept": "Finance", "title": "agent"}],
        "outcomes": [{"key": "noc-2026-11", "dept": "Network Operations", "kind": "hours_saved", "quantity": 12, "value_usd": 720}],
        "mode": "hybrid"})
    assert r.status_code == 200, r.text
    assert r.json()["staff"] == 1 and r.json()["agents"] == 2
    again = c.post("/api/vix/sync", headers=B(), json={"outcomes": [{"key": "noc-2026-11", "dept": "Network Operations", "kind": "hours_saved"}]})
    assert "outcomes" not in again.json()
    # the bridge acts as a named person, with no cookie and no CSRF token
    me = c.get("/api/me", headers=B("asha@staff.vix.local")).json()
    assert me["name"] == "Asha (sim)" and me["company"]["name"] == "vix"
    b = c.post("/api/builds", headers=B("asha@staff.vix.local"),
               json={"name": "Change window checker", "description": "checks change windows for conflicts",
                     "instructions": "Check the change window", "model": "kestrel-sim-small"})
    assert b.status_code == 200, b.text
    bid = b.json()["id"]
    ab = c.post("/api/builds", headers=B("sentinel@agents.vix.local"),
                json={"name": "Fibre cut triage", "description": "triages fibre cuts", "instructions": "triage", "model": "kestrel-sim-small"})
    assert ab.status_code == 200, ab.text
    run = c.post(f"/api/builds/{bid}/run", headers=B("asha@staff.vix.local"), json={"input": "Tonight 22:00 to 23:00, core router"})
    assert run.status_code == 200
    # vix's own agents' usage
    u = c.post("/api/vix/usage", headers=B(), json={"rows": [
        {"id": 1, "ts": 1764300000, "agent_email": "sentinel@agents.vix.local", "provider": "ollama", "model": "qwen3:14b",
         "in_tokens": 900, "out_tokens": 120, "cost_usd": 0, "task": "analysis"},
        {"id": 2, "ts": 1764300100, "dept": "Finance", "provider": "anthropic", "model": "claude-x", "in_tokens": 10, "out_tokens": 5,
         "cost_usd": 0.01, "ok": False, "error": "boom"}]})
    assert u.json() == {"added": 2, "skipped": 0}
    assert c.post("/api/vix/usage", headers=B(), json={"rows": [{"id": 1, "ts": 1764300000}]}).json()["skipped"] == 1
    s = c.get("/api/vix/summary?days=3650", headers=B()).json()
    assert s["builds"]["staff"]["builds"] == 1 and s["builds"]["agent"]["made_by_agents"] == 1
    assert s["usage"]["vix agents (outside Kestrel)"]["calls"] == 2
    # a real person signs up and joins vix as a member
    c.cookies.clear()
    r = c.post("/api/auth/signup", json={"name": "Real Person", "email": "real@example.com", "password": "Real-password-123"})
    assert r.status_code == 200, r.text
    me2 = c.get("/api/me").json()
    assert me2["company"]["name"] == "vix" and me2["role"] == "member"
    # headless: adopt people's builds, people's sessions end, the founder's entry link still works
    ad = c.post("/api/vix/adopt", headers=B(), json={"human_built": True, "note": "vix went headless"}).json()
    assert [a["to"] for a in ad["adopted"]] == ["Sentinel"]
    m = c.post("/api/vix/mode", headers=B(), json={"mode": "headless"}).json()
    assert m["mode"] == "headless" and m["sessions_ended"] >= 1
    assert c.get("/api/me").status_code == 401
    c.cookies.clear()
    assert c.post("/api/auth/login", json={"email": "real@example.com", "password": "Real-password-123"}).status_code == 403
    assert c.get("/api/auth/state").json()["signup_mode"] == "closed"
    s2 = c.get("/api/vix/summary?days=3650", headers=B()).json()
    assert s2["mode"] == "headless" and s2["builds"]["agent"]["adopted"] == 1 and "staff" not in s2["builds"]
    t = vixmode.enter_token("@owner")
    r = c.get("/auth/vix?t=" + t, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/" and "kestrel_session" in r.headers.get("set-cookie", "")
    assert c.get("/api/me").json()["role"] == "owner"
    assert c.get("/auth/vix?t=" + vixmode.enter_token("asha@staff.vix.local"), follow_redirects=False).headers["location"] == "/#link-expired"
    assert c.get("/auth/vix?t=bogus", follow_redirects=False).headers["location"] == "/#link-expired"
    c.post("/api/vix/mode", headers=B(), json={"mode": "hybrid"})
    c.cookies.clear()


def test_private_exception_and_shelf(vix):
    tools._check_host("http://127.0.0.1:47541/mcp")
    with pytest.raises(tools.Refused):
        tools._check_host("http://127.0.0.1:8740/api")
    with pytest.raises(tools.Refused):
        tools._check_host("http://127.0.0.1:47541/mcpx")
    from app.engine.shelf import _n, agent
    es = vixmode.shelf_entries(agent, _n)
    assert {e[0] for e in es} == {"vix_analyst", "vix_viz", "vix_toolsmith", "vix_connector"}
    g = es[1][4]()
    m = [n for n in g["nodes"] if n["type"] == "mcp"][0]
    assert m["config"]["url"] == "http://127.0.0.1:47541/mcp" and "wb_author" in m["config"]["tools"]
    from app.engine.runner import validate
    assert not [e for e in validate(g) if "error" in str(e).lower() and "MCP" in str(e)]
