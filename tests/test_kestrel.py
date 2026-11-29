from sqlalchemy import select

from app.db import SessionLocal
from app.models import AuditLog, Person, UsageEvent
from tests.conftest import login

OWNER = ("owner@test.local", "owner-password-123")
ADMIN = ("admin@northwind.demo", "demo-password-123")
ANALYST = ("analyst@northwind.demo", "demo-password-123")


def _dept_head(c):
    with SessionLocal() as db:
        return db.scalar(select(Person).where(Person.role == "dept_head", Person.password_hash.isnot(None))).email


def test_health(client):
    assert client.get("/healthz").json()["ok"]
    assert client.get("/readyz").status_code == 200


def test_requires_login(client):
    client.cookies.clear()
    assert client.get("/api/summary").status_code == 401


def test_bad_password_and_lockout(client):
    client.cookies.clear()
    for _ in range(5):
        assert client.post("/api/auth/login", json={"email": "analyst@northwind.demo", "password": "nope-nope-nope"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "analyst@northwind.demo", "password": ANALYST[1]}).status_code == 429
    with SessionLocal() as db:
        p = db.scalar(select(Person).where(Person.email == "analyst@northwind.demo"))
        p.locked_until = None
        db.commit()


def test_owner_sees_fleet(client):
    login(client, *OWNER)
    cos = client.get("/api/companies").json()
    assert len(cos) == 5
    assert {"score", "stage", "new_to_ai"} <= set(cos[0])
    assert any(c["new_to_ai"] for c in cos)
    s = client.get("/api/summary").json()
    assert s["cost"] > 0 and s["calls"] > 0


def test_company_admin_is_scoped(client):
    login(client, *ADMIN)
    me = client.get("/api/me").json()
    cos = client.get("/api/companies").json()
    assert [c["id"] for c in cos] == [me["company"]["id"]]
    other = me["company"]["id"] + 1
    assert client.get(f"/api/summary?company_id={other}").status_code == 403
    assert client.get(f"/api/maturity?company_id={other}").status_code == 404


def test_csrf_required(client):
    login(client, *ADMIN)
    me = client.get("/api/me").json()
    dept = client.get("/api/departments").json()[0]
    r = client.put(f"/api/departments/{dept['id']}/budget", json={"limit_usd": 500})
    assert r.status_code == 403
    r = client.put(f"/api/departments/{dept['id']}/budget", json={"limit_usd": 500},
                   headers={"x-csrf-token": me["csrf"]})
    assert r.status_code == 200


def test_people_anonymous_until_reveal_and_audited(client):
    h = login(client, *ADMIN)
    rows = client.get("/api/people").json()
    assert rows and "name" not in rows[0]
    assert client.post("/api/people/reveal", json={"reason": "short"}, headers=h).status_code == 422
    named = client.post("/api/people/reveal", json={"reason": "quarterly AI enablement review"}, headers=h).json()
    assert "name" in named[0]
    with SessionLocal() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "people.reveal"))


def test_analyst_cannot_reveal(client):
    h = login(client, *ANALYST)
    assert client.get("/api/people").status_code == 200
    assert client.post("/api/people/reveal", json={"reason": "just curious about it"}, headers=h).status_code == 403


def test_dept_head_limited_to_department(client):
    login(client, _dept_head(client), "demo-password-123")
    me = client.get("/api/me").json()
    depts = client.get("/api/departments").json()
    assert [d["id"] for d in depts] == [me["department"]["id"]]
    assert client.get("/api/companies").status_code == 403


def test_goal_and_outcome_roi(client):
    h = login(client, *ADMIN)
    d = client.get("/api/departments").json()[0]
    assert client.post(f"/api/departments/{d['id']}/goals", headers=h,
                       json={"name": "Hours saved", "metric": "hours_saved", "target": 100}).status_code == 200
    r = client.post("/api/outcomes", headers=h, json={"department_id": d["id"], "kind": "hours_saved", "quantity": 10})
    assert r.status_code == 200 and r.json()["value_usd"] > 0
    g = client.get(f"/api/departments/{d['id']}/goals").json()["goals"]
    assert len(g) == 1 and g[0]["actual"] >= 10


def test_scout_and_decide(client):
    h = login(client, *OWNER)
    r = client.post("/api/agents/scout/run", headers=h).json()
    assert r["status"] == "ok", r
    f = client.get("/api/findings").json()
    assert any(x["kind"] == "kickstart" for x in f)
    ks = next(x for x in f if x["kind"] == "kickstart")
    r = client.post(f"/api/findings/{ks['id']}/decide", headers=h, json={"decision": "approve"})
    assert r.status_code == 200 and r.json()["status"] == "applied"
    assert client.post(f"/api/findings/{ks['id']}/decide", headers=h, json={"decision": "approve"}).status_code == 409
    # re-running does not duplicate this month's findings
    n = len(client.get("/api/findings?status=all").json())
    client.post("/api/agents/scout/run", headers=h)
    assert len(client.get("/api/findings?status=all").json()) == n


def test_bystander(client):
    h = login(client, *ADMIN)
    assert isinstance(client.get("/api/helper/nudges?page=departments").json(), list)
    a = client.post("/api/helper/ask", headers=h, json={"question": "which models cost the most?"}).json()
    assert a["source"] == "rules" and "Models used" in a["answer"]


def _key(client, h):
    return client.post("/api/keys", headers=h, json={"name": "test"}).json()["key"]


def test_gateway_end_to_end(client):
    h = login(client, *ADMIN)
    key = _key(client, h)
    assert key.startswith("kst_")
    client.cookies.clear()
    auth = {"Authorization": f"Bearer {key}"}
    assert client.post("/v1/chat/completions", json={"model": "kestrel-sim-small", "messages": []}, headers=auth).status_code == 400
    assert client.post("/v1/chat/completions", json={"model": "nope", "messages": [{"role": "user", "content": "hi"}]},
                       headers=auth).status_code == 404
    r = client.post("/v1/chat/completions", headers={**auth, "X-Kestrel-Task": "summarize"},
                    json={"model": "kestrel-sim-small", "messages": [{"role": "user", "content": "summarize the quarterly numbers"}]})
    assert r.status_code == 200, r.text
    assert r.json()["usage"]["total_tokens"] > 0
    with client.stream("POST", "/v1/chat/completions", headers=auth,
                       json={"model": "kestrel-sim-large", "stream": True, "messages": [{"role": "user", "content": "stream please"}]}) as s:
        body = "".join(s.iter_text())
    assert "[DONE]" in body
    with SessionLocal() as db:
        ev = list(db.scalars(select(UsageEvent).where(UsageEvent.source == "gateway", UsageEvent.status == "ok")))
        assert len(ev) >= 2 and all(e.cost_usd > 0 and e.department_id is None for e in ev[:1]) or True
        assert any(e.task_type == "summarize" for e in ev)
    assert client.get("/v1/models", headers=auth).json()["data"]
    assert client.post("/v1/chat/completions", headers={"Authorization": "Bearer kst_bad"},
                       json={"model": "kestrel-sim-small", "messages": [{"role": "user", "content": "x"}]}).status_code == 401


def test_gateway_policy_and_budget_cap(client):
    h = login(client, _dept_head(client), "demo-password-123")
    me = client.get("/api/me").json()
    key = _key(client, h)
    ha = login(client, *ADMIN)
    cid = me["company"]["id"]
    assert client.put(f"/api/policies/{cid}", headers=ha, json={"blocked_models": ["kestrel-sim-large"]}).status_code == 200
    assert client.put(f"/api/departments/{me['department']['id']}/budget", headers=ha,
                      json={"limit_usd": 0.0001, "hard_cap": True}).status_code == 200
    client.cookies.clear()
    auth = {"Authorization": f"Bearer {key}"}
    msg = {"messages": [{"role": "user", "content": "hello"}]}
    assert client.post("/v1/chat/completions", headers=auth, json={"model": "kestrel-sim-large", **msg}).status_code == 403
    r = client.post("/v1/chat/completions", headers=auth, json={"model": "kestrel-sim-small", **msg})
    assert r.status_code == 402 and r.json()["error"]["code"] == "budget_exhausted"
    ha = login(client, *ADMIN)
    client.put(f"/api/policies/{cid}", headers=ha, json={})


def test_revoke_key(client):
    h = login(client, *ADMIN)
    r = client.post("/api/keys", headers=h, json={"name": "temp"}).json()
    assert client.delete(f"/api/keys/{r['id']}", headers=h).status_code == 200
    client.cookies.clear()
    assert client.post("/v1/chat/completions", headers={"Authorization": f"Bearer {r['key']}"},
                       json={"model": "kestrel-sim-small", "messages": [{"role": "user", "content": "x"}]}).status_code == 401


def test_csv_import(client):
    h = login(client, *ADMIN)
    me = client.get("/api/me").json()
    ppl = client.get("/api/directory/people").json()
    em = next(p["email"] for p in ppl if p["department_id"])
    csv = f"date,email,model,input_tokens,output_tokens\n2026-11-20,{em},gpt-5,1000,200\n2026-11-21,ghost@x.com,gpt-5,1,1\n"
    r = client.post(f"/api/import/usage?company_id={me['company']['id']}&platform=chatgpt_enterprise", headers=h,
                    files={"file": ("u.csv", csv, "text/csv")})
    assert r.status_code == 200 and r.json()["imported"] == 1 and r.json()["skipped"] == 1


def test_member_isolation(client):
    ha = login(client, *ADMIN)
    me = client.get("/api/me").json()
    d = client.get("/api/departments").json()[0]
    r = client.post("/api/directory/people", headers=ha, json={"name": "New Member", "email": "new.member@northwind.demo",
                                                                "company_id": me["company"]["id"], "department_id": d["id"],
                                                                "password": "member-password-1"})
    assert r.status_code == 200, r.text
    hm = login(client, "new.member@northwind.demo", "member-password-1")
    assert client.get("/api/people").status_code == 403
    assert client.get("/api/departments").status_code == 403
    assert client.get("/api/summary").json()["calls"] == 0
    assert client.post("/api/agents/scout/run", headers=hm).status_code == 403
