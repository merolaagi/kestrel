import base64
import threading
import time

from tests.conftest import login

ADMIN = ("admin@northwind.demo", "demo-password-123")
GRAPH = {"nodes": [{"id": "in", "type": "input", "x": 40, "y": 160, "config": {}},
                   {"id": "brain", "type": "llm", "x": 300, "y": 160, "config": {"model": "kestrel-sim-large", "system": "You test web pages.", "max_steps": 4}},
                   {"id": "b", "type": "browser", "x": 300, "y": 320, "config": {"allowed_domains": ["127.0.0.1"], "mode": "act"}},
                   {"id": "out", "type": "output", "x": 580, "y": 160, "config": {}}],
         "edges": [{"from": "in", "to": "brain"}, {"from": "b", "to": "brain"}, {"from": "brain", "to": "out"}]}


def _agent(client, name="Page tester", desc="Opens a staging page and checks it"):
    b = client.post("/api/builds", json={"name": name, "kind": "agent", "description": desc}).json()
    cur = client.get(f"/api/builds/{b['id']}").json()
    r = client.put(f"/api/builds/{b['id']}", json={"graph": GRAPH, "base_version": cur["version"]})
    assert r.status_code == 200, r.text
    return b["id"]


def _wait(client, rid):
    for _ in range(100):
        r = client.get(f"/api/runs/{rid}").json()
        if r["status"] not in ("running", "queued"):
            return r
        time.sleep(0.1)
    return r


def test_allowed_sites():
    from app.engine.browser import allowed
    assert allowed("https://example.com/x", []) is None
    assert "private network" in allowed("http://localhost:3000", [])
    assert allowed("http://localhost:3000/", ["localhost"]) is None
    assert "not one of" in allowed("https://evil.com", ["staging.acme.com"])
    assert allowed("https://app.staging.acme.com", ["staging.acme.com"]) is None
    assert "http and https" in allowed("file:///etc/passwd", [])


def test_browser_needs_the_desktop(client):
    client.headers.update(login(client, *ADMIN))
    assert client.get("/api/desktop/status").json()["online"] is False
    bid = _agent(client)
    rid = client.post(f"/api/builds/{bid}/run", json={"input": "Open http://127.0.0.1:8750/form.html"}).json()["id"]
    r = _wait(client, rid)
    out = " ".join(s.get("output") or "" for s in r["steps"] if s.get("tool"))
    assert "Kestrel Desktop is not open" in out
    s = client.post("/api/lab/safety", json={"graph": GRAPH}).json()
    assert s["blocking"]


def test_browser_step_through_the_desktop(client):
    client.headers.update(login(client, *ADMIN))
    bid = _agent(client, "Checkout smoke test", "Walks through the checkout on the staging shop")
    seen = {}

    def desktop():
        for _ in range(100):
            v = client.get("/api/desktop/next?name=test-mac&version=2.8.0&platform=darwin-arm64&wait=false").json()
            for j in v["jobs"]:
                if j["kind"] == "op":
                    seen["job"] = j
                    img = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0fake-jpeg").decode()
                    client.post("/api/desktop/result", json={"id": j["id"], "ok": True, "title": "Acme sign up", "url": j["args"]["url"],
                                                             "text": "Join the Acme beta\n[1] text field \"Your name\"", "image": img})
                    return
            time.sleep(0.05)
    client.get("/api/desktop/next?wait=false")
    t = threading.Thread(target=desktop)
    t.start()
    rid = client.post(f"/api/builds/{bid}/run", json={"input": "Open http://127.0.0.1:8750/form.html and check the form"}).json()["id"]
    t.join(15)
    r = _wait(client, rid)
    assert seen["job"]["op"] == "browser_open" and seen["job"]["args"]["url"] == "http://127.0.0.1:8750/form.html"
    out = " ".join(s.get("output") or "" for s in r["steps"] if s.get("tool"))
    assert "Join the Acme beta" in out and "[screenshot: /api/desktop/shots/" in out
    shot = out.split("[screenshot: ")[1].split("]")[0]
    assert client.get(shot).status_code == 200
    assert client.get("/api/desktop/status").json()["name"] == "test-mac"
    assert client.post("/api/desktop/result", json={"id": "nope", "text": ""}).status_code == 404


def test_export_has_a_browser_tool(client):
    client.headers.update(login(client, *ADMIN))
    r = client.post("/api/lab/code", json={"graph": GRAPH, "target": "python"}).json()
    code = r.get("code") or "".join(f.get("content", "") for f in r.get("files", []))
    assert "def browser(action" in code and "playwright" in code
