from tests.conftest import login

ADMIN = ("admin@northwind.demo", "demo-password-123")


def test_drill_slices_and_narrowing(client):
    login(client, *ADMIN)
    m = client.get("/api/breakdown?by=model").json()[0]["key"]
    v = client.get(f"/api/drill?dim=model&key={m}").json()
    assert v["title"] == m and v["kpis"]["calls"] > 0 and v["recent"]
    assert "department" in v["splits"] and "model" not in v["splits"]
    assert all(r["label"].startswith("Person ") and not r["open"] for r in v["splits"].get("person", []))
    d = v["splits"]["department"][0]
    n = client.get(f"/api/drill?dim=department&key={d['key']}&within=model:{m}").json()
    assert n["kpis"]["calls"] <= v["kpis"]["calls"] and "model" not in n["splits"]
    day = v["recent"][0]["ts"][:10]
    h = client.get(f"/api/drill?dim=day&key={day}&within=model:{m}").json()
    assert h["trend"]["unit"] == "hour" and len(h["trend"]["x"]) == 24
    assert client.get("/api/drill?dim=all&key=").json()["kpis"]["calls"] >= v["kpis"]["calls"]


def test_drill_privacy(client):
    login(client, *ADMIN)
    people = client.get("/api/directory/people").json()
    pid = next(p["id"] for p in people if p["role"] == "member")
    assert client.get(f"/api/drill?dim=person&key={pid}").status_code == 403
    r = client.get(f"/api/drill?dim=person&key={pid}&names=true&reason=budget+review")
    assert r.status_code == 200
    audit = client.get("/api/audit").json()
    assert any(a["action"] == "drill.person" and a["detail"].get("reason") == "budget review" for a in audit)
    other = client.get("/api/drill?dim=company&key=999999")
    assert other.status_code == 404
    assert client.get("/api/drill?dim=bogus&key=1").status_code == 400


def test_owner_scope_header_for_governance(client):
    h = login(client, "owner@test.local", "owner-password-123")
    assert client.get("/api/shadow/tokens").status_code == 400
    cid = client.get("/api/scope").json()["companies"][0]["id"]
    assert client.get("/api/shadow/tokens", headers={"x-kestrel-company": str(cid)}).status_code == 200
    v = client.get("/api/shadow", headers={"x-kestrel-company": str(cid)}).json()
    assert "daily" in v and all("tools" in d for d in v["daily"])
