import time

import pytest

from app.engine import codegen, shelf
from tests.conftest import login

ADMIN = ("admin@northwind.demo", "demo-password-123")


@pytest.fixture
def h(client):
    return login(client, *ADMIN)


def _wait(client, rid, until=("ok", "error", "blocked", "waiting", "denied"), timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(f"/api/runs/{rid}").json()
        if r["status"] in until:
            return r
        time.sleep(0.1)
    raise AssertionError(f"run {rid} stuck at {r['status']}")


def _build(client, h, name, graph=None, template="blank"):
    b = client.post("/api/builds", headers=h, json={"name": name, "template": template, "confirm_duplicate": True,
                                                     "deviation_note": "test"}).json()
    if graph is not None:
        r = client.put(f"/api/builds/{b['id']}", headers=h, json={"graph": graph})
        assert r.status_code == 200, r.text
    return b["id"]


def test_catalog_has_dnn_organs(client, h):
    c = client.get("/api/studio/catalog").json()
    for t in ("planner", "prompt", "summarizer", "long_mem", "mcp", "agent", "parallel", "loop", "approval"):
        b = c["blocks"][t]
        assert b["anatomy"] and b["failure"] and b["physiology"], t
    assert c["systems"]["brain"]["color"]
    s = client.get("/api/shelf").json()["agents"]
    assert len(s) >= 25 and {"Patterns", "Specialists", "Support", "Finance"} <= {a["group"] for a in s}


def test_shelf_designs_run(client, h):
    for key in ("planexec", "debate", "supervisor", "longrun"):
        bid = _build(client, h, f"Shelf {key}", shelf.get(key)["graph"])
        r = _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Compare two pricing options for 120 units at $4 and $5"}).json()["id"])
        assert r["status"] == "ok", (key, r["error"])
        assert r["checkpoints"] and r["output"]
        if key == "debate":
            labels = [c["label"] for c in r["checkpoints"]]
            assert "For" in labels and "Against" in labels and labels.index("Verdict") > max(labels.index("For"), labels.index("Against"))


def test_approval_pauses_and_resumes(client, h):
    g = shelf.agent("Draft a short note.", approval="Check it")
    bid = _build(client, h, "Needs approval", g)
    rid = client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Write a note to the team about Friday"}).json()["id"]
    r = _wait(client, rid)
    assert r["status"] == "waiting" and r["waiting"]["node"] == "ok"
    assert client.post(f"/api/runs/{rid}/approve", headers=h, json={"approve": True}).status_code == 200
    r = _wait(client, rid, until=("ok", "error"))
    assert r["status"] == "ok" and r["output"]
    assert any("approved by" in (s.get("output") or "") for s in r["steps"])
    rid2 = client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Another note"}).json()["id"]
    _wait(client, rid2)
    d = client.post(f"/api/runs/{rid2}/approve", headers=h, json={"approve": False, "note": "not now"}).json()
    assert d["status"] == "denied"


def test_fork_from_a_checkpoint(client, h):
    bid = _build(client, h, "Forkable", shelf.get("planexec")["graph"])
    r = _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Plan a team offsite"}).json()["id"])
    f = client.post(f"/api/runs/{r['id']}/fork", headers=h, json={"node": "plan", "output": "Plan a team offsite\n\nPlan:\n1. Pick Lisbon"}).json()
    assert f["kept"] >= 2
    r2 = _wait(client, f["id"])
    assert r2["status"] == "ok" and r2["forked_from"] == r["id"]
    cp = {c["node"]: c for c in r2["checkpoints"]}
    assert cp["in"]["replayed"] and "Lisbon" in cp["exec"]["input"]


def test_safety_blocks_unapproved_writes(client, h):
    g = shelf.agent("Update the CRM.", ("http", "web_fetch"))
    g["nodes"][-1 if g["nodes"][-1]["type"] == "http" else 2]["config"]["allow_writes"] = True
    for n in g["nodes"]:
        if n["type"] == "http":
            n["config"].update(allow_writes=True, allowed_domains=["example.com"])
    s = client.post("/api/lab/safety", headers=h, json={"graph": g}).json()
    assert s["blocking"] >= 1 and any("no person" in f["title"] for f in s["findings"])
    bid = _build(client, h, "Writer agent", g)
    r = client.put(f"/api/builds/{bid}", headers=h, json={"status": "published"})
    assert r.status_code == 422 and "Safety" in r.json()["detail"]
    g2 = shelf.agent("Update the CRM.", ("http",), approval="Check the change")
    for n in g2["nodes"]:
        if n["type"] == "http":
            n["config"].update(allow_writes=True, allowed_domains=["example.com"])
    # approval must come BEFORE the model that writes
    assert client.post("/api/lab/safety", headers=h, json={"graph": g2}).json()["blocking"] >= 1
    g2["nodes"] = [n for n in g2["nodes"] if n["id"] != "ok"] + [{"id": "ok", "type": "approval", "x": 150, "y": 50, "config": {"note": "x"}}]
    g2["edges"] = [{"from": "in", "to": "ok"}, {"from": "ok", "to": "brain"}] + [e for e in g2["edges"] if e["from"] not in ("in", "ok") and e["to"] != "ok"] + [{"from": "brain", "to": "out"}]
    assert client.post("/api/lab/safety", headers=h, json={"graph": g2}).json()["blocking"] == 0


def test_code_export_runs(client, h):
    g = shelf.get("triage")["graph"]
    for target in ("python", "langgraph"):
        c = client.post("/api/lab/code", headers=h, json={"graph": g, "target": target, "name": "Triage"}).json()
        compile(c["code"], c["filename"], "exec")
        assert c["blocks"]["r"].startswith("def block_r")
    ns = {}
    exec(compile(codegen.generate(g, "python")["code"], "t.py", "exec"), ns)
    ns["chat"] = lambda model, system, messages, tools=None, *a, **k: {"content": "technical" if "one word" in system else "Restart the router."}
    assert ns["run"]("my wifi keeps dropping") == "Restart the router."
    bid = _build(client, h, "Exported triage", g)
    r = client.get(f"/api/builds/{bid}/code?target=langgraph")
    assert r.status_code == 200 and "StateGraph" in r.text and "attachment" in r.headers["content-disposition"]


def test_dataset_study_ab_and_gate(client, h):
    bid = _build(client, h, "Studied agent", shelf.agent("Answer briefly."))
    for i, (inp, exp) in enumerate([("Say hello to Ada", "hello"), ("Name a colour", ""), ("What is 2+2", "")]):
        assert client.post(f"/api/builds/{bid}/cases", headers=h, json={"input": inp, "expect": exp, "judge": "Answers the question"}).status_code == 200
    s = client.post(f"/api/builds/{bid}/studies", headers=h, json={"kind": "single"}).json()
    t0 = time.time()
    while time.time() - t0 < 20:
        st = client.get(f"/api/studies/{s['id']}").json()
        if st["status"] != "running":
            break
        time.sleep(0.1)
    assert st["status"] == "done" and len(st["results"]) == 3 and st["score"] is not None
    ab = client.post(f"/api/builds/{bid}/studies", headers=h, json={"kind": "ab", "b": {"node": "brain", "system": "Answer in one word."}}).json()
    while client.get(f"/api/studies/{ab['id']}").json()["status"] == "running":
        time.sleep(0.1)
    ab = client.get(f"/api/studies/{ab['id']}").json()
    assert ab["score_b"] is not None and "Preferred" in ab["summary"]
    # a run saved into a dataset
    rid = _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Say hi"}).json()["id"])["id"]
    assert client.post(f"/api/runs/{rid}/save_case", headers=h, json={"dataset": "regressions", "label": "good"}).json()["reference"]
    # the gate: a perfect score is required, so publishing waits for a study that reaches it
    client.put(f"/api/builds/{bid}/gate", headers=h, json={"on": True, "min_score": 1.0})
    client.put(f"/api/builds/{bid}", headers=h, json={"graph": shelf.agent("Answer briefly, kindly."), "note": "v2"})
    r = client.put(f"/api/builds/{bid}", headers=h, json={"status": "published"})
    assert r.status_code == 409 and r.json()["detail"]["gate"]


def test_memory_budget_and_agent_blocks(client, h):
    g = shelf.get("longrun")["graph"]
    bid = _build(client, h, "Remembers", g)
    _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Quarterly revenue for Contoso widgets"}).json()["id"])
    r = _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Contoso widgets revenue again"}).json()["id"])
    assert any(s.get("note") == "long-term memory recalled" for s in r["steps"])
    g = shelf.get("planexec")["graph"]
    next(n for n in g["nodes"] if n["type"] == "loop")["config"]["max_calls"] = 1
    bid = _build(client, h, "Tight budget", g)
    r = _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "Do a big task"}).json()["id"])
    assert r["status"] == "ok" and any("budget" in (s.get("note") or "") + (s.get("output") or "") for s in r["steps"])
    # an agent block in the flow, and the same agent as a tool
    inner = shelf.get("release_notes")["graph"]
    flow = {"nodes": [{"id": "in", "type": "input", "x": 0, "y": 0, "config": {}},
                      {"id": "a", "type": "agent", "x": 200, "y": 0, "config": {"name": "Release notes", "graph": inner}},
                      {"id": "out", "type": "output", "x": 400, "y": 0, "config": {}}],
            "edges": [{"from": "in", "to": "a"}, {"from": "a", "to": "out"}]}
    bid = _build(client, h, "Agent in flow", flow)
    r = _wait(client, client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "PR 1: faster login"}).json()["id"])
    assert r["status"] == "ok" and any(c["type"] == "agent" for c in r["checkpoints"])
    m = client.get(f"/api/builds/{bid}/monitor?days=7").json()
    assert m["totals"]["runs"] >= 1 and len(m["series"]) == 7
    client.put(f"/api/builds/{bid}/monitor", headers=h, json={"error_pct": 0, "p99_ms": 1, "cost_day": 0})
    assert client.get(f"/api/builds/{bid}/monitor?days=7").json()["alerts"]


def _done(client, path, timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(path).json()
        runs = r["runs"]
        if runs and runs[0]["status"] != "running":
            return runs[0]
        time.sleep(0.15)
    raise AssertionError("still running")


def test_benchmark_suites(client, h):
    assert len(client.get("/api/bench/suites").json()["suites"]) == 5
    bid = _build(client, h, "Benchmarked", shelf.get("rag")["graph"])
    assert client.post(f"/api/builds/{bid}/bench", headers=h, json={"suites": ["grounding", "injection"]}).status_code == 200
    r = _done(client, f"/api/builds/{bid}/bench")
    assert r["status"] == "done" and r["version"] == 2 and len(r["suites"]) == 2
    inj = next(s for s in r["suites"] if s["suite"] == "injection")
    assert inj["score"] == 1.0  # the RAG design has a guard: injection attempts are blocked
    assert all(c["why"] for c in inj["cases"])


def test_evolve_and_apply(client, h):
    bid = _build(client, h, "Evolving", shelf.agent("Answer."))
    for inp in ("Say hello", "Name a fruit"):
        client.post(f"/api/builds/{bid}/cases", headers=h, json={"input": inp, "expect": "QQQ-never"})
    assert client.post(f"/api/builds/{bid}/evolve", headers=h, json={"rounds": 1, "variants": 2}).status_code == 200
    r = _done(client, f"/api/builds/{bid}/evolve")
    assert r["status"] == "done" and len(r["variants"]) == 3 and r["variants"][0]["change"] == "the current design"
    a = client.post(f"/api/studies/{r['id']}/apply", headers=h, json={"index": 1}).json()
    assert a["version"] == 3 and r["variants"][1]["text"] in next(n for n in a["graph"]["nodes"] if n["id"] == "brain")["config"]["system"]
    assert client.post(f"/api/studies/{r['id']}/apply", headers=h, json={"index": 2}).status_code == 409  # the agent moved on


def test_waiting_time_not_counted_as_latency(client, h):
    bid = _build(client, h, "Slow approver", shelf.agent("Draft.", approval="ok?"))
    rid = client.post(f"/api/builds/{bid}/run", headers=h, json={"input": "x"}).json()["id"]
    _wait(client, rid)
    time.sleep(1.2)
    client.post(f"/api/runs/{rid}/approve", headers=h, json={"approve": True})
    _wait(client, rid, until=("ok",))
    m = client.get(f"/api/builds/{bid}/monitor?days=1").json()
    assert m["totals"]["p50_ms"] < 1000
