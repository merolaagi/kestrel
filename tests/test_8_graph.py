import time

from app.engine import codegen, shelf
from app.engine.graphkit import convert
from tests.conftest import login
from tests.test_7_lab import ADMIN, _build, _wait


def _h(client):
    return login(client, *ADMIN)


def test_react_loop_runs_and_loops_back(client):
    h = _h(client)
    bid = _build(client, h, "Graph ReAct", shelf.get("lg_react")["graph"])
    r = _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Please calculate the average of 3, 5 and 10"}).json()["id"])
    assert r["status"] == "ok", r["error"]
    order = [c["node"] for c in r["checkpoints"]]
    assert order.count("brain") >= 2 and "t3" in order  # model → router → code executor → back to the model → answer
    assert order[-1] == "out" and "Based on run_python" in r["output"]
    assert all("state" in c for c in r["checkpoints"])


def test_reflection_and_budget(client):
    h = _h(client)
    g = shelf.get("lg_reflection")["graph"]
    g["nodes"][1]["config"]["system"] = ""  # the simulated model echoes; an empty instruction keeps drafts short
    bid = _build(client, h, "Graph reflection", g)
    r = _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "hi"}).json()["id"])
    assert r["status"] == "ok"
    assert [c["node"] for c in r["checkpoints"]].count("critic") >= 1


def test_tool_call_waits_for_approval_and_decline_returns_to_model(client):
    h = _h(client)
    bid = _build(client, h, "Graph approve", shelf.get("lg_approve")["graph"])
    rid = client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Call the API endpoint to update ticket 7"}).json()["id"]
    r = _wait(client, rid)
    assert r["status"] == "waiting" and r["waiting"]["node"] == "ok" and "http_request" in r["waiting"]["text"]
    client.post(f"/api/runs/{rid}/approve", headers=h, json={"approve": False, "note": "not today"})
    r = _wait(client, rid, until=("ok", "error"))
    assert r["status"] == "ok" and "declined" in r["output"].lower()
    rid = client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Call the API endpoint to update ticket 8"}).json()["id"]
    _wait(client, rid)
    client.post(f"/api/runs/{rid}/approve", headers=h, json={"approve": True})
    r = _wait(client, rid, until=("ok", "error"))
    assert r["status"] == "ok" and any(c["node"] == "write" for c in r["checkpoints"])


def test_fork_from_graph_checkpoint(client):
    h = _h(client)
    bid = _build(client, h, "Graph fork", shelf.get("lg_react")["graph"])
    r = _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "calculate 2+2"}).json()["id"])
    i = next(k for k, c in enumerate(r["checkpoints"]) if c["node"] == "guard")
    f = client.post(f"/api/runs/{r['id']}/fork", headers=h, json={"node": "guard", "index": i, "output": "calculate 6*7 please"}).json()
    r2 = _wait(client, f["id"])
    assert r2["status"] == "ok" and r2["checkpoints"][0]["node"] == "brain"


def test_validation_safety_and_export(client):
    h = _h(client)
    g = shelf.get("lg_approve")["graph"]
    g["edges"] = [e for e in g["edges"] if e["from"] != "ok"] + [{"from": "router", "to": "write"}]
    s = client.post("/api/lab/safety", headers=h, json={"graph": g}).json()
    assert s["blocking"] >= 1
    bad = {"mode": "graph", "nodes": [{"id": "in", "type": "input", "x": 0, "y": 0, "config": {}}, {"id": "g", "type": "guard", "x": 1, "y": 0, "config": {}},
                                      {"id": "g2", "type": "guard", "x": 2, "y": 0, "config": {}}, {"id": "out", "type": "output", "x": 3, "y": 0, "config": {}}],
           "edges": [{"from": "in", "to": "g"}, {"from": "g", "to": "g2"}, {"from": "g2", "to": "g"}]}
    errs = client.post("/api/builds", headers=h, json={"name": "loopy", "confirm_duplicate": True, "deviation_note": "x"}).json()
    r = client.put(f"/api/builds/{errs['id']}", headers=h, json={"graph": bad}).json()
    assert any("loop with no Model" in e for e in r["errors"])
    c = client.post("/api/lab/code", headers=h, json={"graph": shelf.get("lg_plan")["graph"], "target": "langgraph", "name": "Plan"}).json()
    compile(c["code"], c["filename"], "exec")
    assert "add_conditional_edges('crit'" in c["code"] and "add_edge('t1', 'exec')" in c["code"]


def test_convert_flow_to_graph(client):
    h = _h(client)
    r = client.post("/api/lab/convert", headers=h, json={"graph": shelf.get("planexec")["graph"]}).json()
    g = r["graph"]
    assert g["mode"] == "graph" and not r["problems"]
    assert any(e["from"] == "crit" and e.get("label") == "revise" and e["to"] == "exec" for e in g["edges"])
    assert any(e["from"] == "t1" and e["to"] == "exec" for e in g["edges"])
    bid = _build(client, h, "Converted", g)
    out = _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "search the latest news on solar panels"}).json()["id"])
    assert out["status"] == "ok", out["error"]


def test_owner_builds_inside_picked_company(client):
    from tests.conftest import login
    h = login(client, "owner@test.local", "owner-password-123")
    body = {"name": "Owner graph agent", "kind": "agent", "description": "Answers questions with tools in a loop", "template": "lg_react"}
    r = client.post("/api/builds", json=body, headers=h)
    assert r.status_code == 400 and "bottom of the sidebar" in r.json()["detail"]
    cid = client.get("/api/scope").json()["companies"][0]["id"]
    r = client.post("/api/builds", json=body, headers={**h, "x-kestrel-company": str(cid)})
    assert r.status_code == 200, r.text
    b = client.get(f"/api/builds/{r.json()['id']}").json()
    assert b["graph"]["mode"] == "graph"
