import hashlib
import hmac
import json
import time

import pytest
from sqlalchemy import select

from app import settings_store as S
from app.academy import LESSONS
from app.db import SessionLocal
from app.models import Build, Channel, Company, Person, Post, Task
from tests.conftest import login

HP_ADMIN = ("admin@harbor.demo", "demo-password-123")


@pytest.fixture
def hp(client):
    return login(client, *HP_ADMIN)


def _channel(client, name):
    return next(c for c in client.get("/api/channels").json()["channels"] if c["name"] == name)


def _wait_posts(client, ch_id, thread, n, timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        posts = client.get(f"/api/channels/{ch_id}/posts", params={"thread": thread}).json()["posts"]
        if len(posts) >= n:
            return posts
        time.sleep(0.1)
    raise AssertionError(f"expected {n} posts, got {len(posts)}")


def test_struggling_company_seeded(client, hp):
    names = {c["name"] for c in client.get("/api/channels").json()["channels"]}
    assert {"ai-command", "ai-rollout", "ai-ideas", "ai-risk", "support-ai"} <= names
    cmd = _channel(client, "ai-command")
    posts = client.get(f"/api/channels/{cmd['id']}/posts").json()["posts"]
    assert any(p["brief"] for p in posts)
    first = next(p for p in posts if p["author_type"] == "person")
    thread = client.get(f"/api/channels/{cmd['id']}/posts", params={"thread": first["id"]}).json()["posts"]
    authors = {p["author"] for p in thread}
    assert "Adoption" in authors and "Conductor" in authors  # routed, then handed off
    assert any(p["author"] in ("Coach", "Delivery") for p in thread)
    assert max(p["depth"] for p in thread) <= 3
    ideas = client.get(f"/api/channels/{_channel(client, 'ai-ideas')['id']}/posts").json()["posts"]
    t = client.get(f"/api/channels/{_channel(client, 'ai-ideas')['id']}/posts", params={"thread": ideas[0]["id"]}).json()["posts"]
    assert any("looks like" in p["text"] and "Customer reply drafter" in p["text"] for p in t)  # Intake spotted the duplicate
    sync = client.get("/api/sync").json()
    assert sync["company"] == "Harbor & Pine" and sync["tasks"] and sync["brief"]
    assert "Adoption" in sync["brief_now"]


def test_post_routes_to_crew_and_agent(client, hp):
    rollout = _channel(client, "ai-rollout")
    r = client.post(f"/api/channels/{rollout['id']}/posts", headers=hp, json={"text": "How do I learn to write a good prompt?"})
    assert r.status_code == 200
    posts = _wait_posts(client, rollout["id"], r.json()["id"], 3)
    assert any(p["author"] == "Tutor" for p in posts)
    # mention a company agent by name
    r = client.post(f"/api/channels/{rollout['id']}/posts", headers=hp,
                    json={"text": "@[Customer reply drafter] where is order 1042?"})
    posts = _wait_posts(client, rollout["id"], r.json()["id"], 2)
    assert any(p["author_type"] == "build" for p in posts)
    m = client.get(f"/api/channels/{rollout['id']}/mentionable").json()["items"]
    assert any(i["insert"] == "@Conductor" for i in m) and any(i["insert"] == "@[Customer reply drafter]" for i in m)


def test_channel_admin_and_tasks(client, hp):
    r = client.post("/api/channels", headers=hp, json={"name": "Returns Bot", "topic": "returns", "crew": ["intake", "nobody"]})
    assert r.status_code == 200 and r.json()["name"] == "returns-bot"
    assert client.post("/api/channels", headers=hp, json={"name": "returns-bot"}).status_code == 409
    cid = r.json()["id"]
    assert client.patch(f"/api/channels/{cid}", headers=hp, json={"slack_channel_id": "bad"}).status_code == 400
    assert client.patch(f"/api/channels/{cid}", headers=hp, json={"slack_channel_id": "C0HARBOR1", "auto_route": False}).status_code == 200
    t = client.post("/api/tasks", headers=hp, json={"title": "Agent that drafts replies to customer emails about returns", "kind": "idea"}).json()
    assert t["similar"]  # Echo checks the Sync board too
    r = client.patch(f"/api/tasks/{t['id']}", headers=hp, json={"status": "blocked"})
    assert r.status_code == 200
    feed = client.get("/api/activity").json()["items"]
    assert any("blocked" in a["text"] for a in feed)
    crew = client.get("/api/crew").json()["crew"]
    assert len(crew) == 14 and {c["group"] for c in crew} >= {"Coordination", "Adoption & value", "Delivery & quality", "Operations & audit"}


def test_presence_and_save_conflict(client, hp):
    with SessionLocal() as db:
        bid = db.scalar(select(Build.id).where(Build.name == "Customer reply drafter"))
        v = db.get(Build, bid).version
        g = db.get(Build, bid).graph
    assert client.post("/api/presence", headers=hp, json={"page": "builder", "build_id": bid, "editing": True}).status_code == 200
    assert client.get("/api/sync").json()["online"]
    assert client.put(f"/api/builds/{bid}", headers=hp, json={"graph": g, "base_version": v}).status_code == 200
    r = client.put(f"/api/builds/{bid}", headers=hp, json={"graph": g, "base_version": v})
    assert r.status_code == 409 and r.json()["detail"]["conflict"] and r.json()["detail"]["by"] == "Harbor Admin"


def test_academy_certificate_and_coach(client, hp):
    ov = client.get("/api/academy").json()
    assert {t["key"] for t in ov["tracks"]} == {"foundations", "builders", "managers", "admins"} and ov["next"]
    les = client.get("/api/academy/lessons/f3").json()
    assert "answer" not in json.dumps(les["quiz"])
    bad = client.post("/api/academy/lessons/f3/submit", headers=hp, json={"answers": [0, 0, 0]}).json()
    assert not bad["passed"] and bad["results"][0]["why"]
    # f1 needs real usage, f2 a conversation: do them for real
    client.post("/api/chats", headers=hp, json={"mode": "chat"})
    chat = client.get("/api/chats").json()[0]
    client.post(f"/api/chats/{chat['id']}/messages", headers=hp, json={"content": "Summarise our returns policy in three bullets"})
    for lid in ("f1", "f2", "f3"):
        ans = [c for _, _, c, _ in LESSONS[lid].quiz]
        r = client.post(f"/api/academy/lessons/{lid}/submit", headers=hp, json={"answers": ans}).json()
        assert r["passed"], (lid, r)
    assert r["certificate"] == {"track": "AI foundations", "level": 1}
    with SessionLocal() as db:
        assert db.scalar(select(Post).where(Post.crew_key == "coach", Post.text.like("%AI foundations%")))
    team = client.get("/api/academy/team").json()["departments"]
    assert team and "not_started" in team[0]


def test_tutor_mode(client, hp):
    c = client.post("/api/chats", headers=hp, json={"mode": "tutor"}).json()
    r = client.post(f"/api/chats/{c['id']}/messages", headers=hp, json={"content": "Can I paste customer personal data into a prompt?"}).json()
    assert "Using AI safely" in r["content"] and r["meta"]["tutor"]


def _sig(body: bytes, ts: str):
    return "v0=" + hmac.new(b"slack-secret", f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()


def test_slack_bridge_both_ways(client, hp, monkeypatch):
    from app.integrations import routes
    S.save({"slack_signing_secret": "slack-secret", "slack_bot_token": "xoxb-test"}, None)
    client.put("/api/integrations", headers=hp, json={"slack_team_id": "THARBOR"})
    risk = _channel(client, "ai-risk")
    client.patch(f"/api/channels/{risk['id']}", headers=hp, json={"slack_channel_id": "C0RISK001"})
    sent = []

    async def fake_api(method, **data):
        sent.append((method, data))
        return {"ok": True, "ts": f"17000.{len(sent)}"}

    async def fake_email(uid):
        return "admin@harbor.demo"
    monkeypatch.setattr(routes, "_slack_api", fake_api)
    monkeypatch.setattr(routes, "_slack_email", fake_email)
    ts = str(int(time.time()))
    ev = json.dumps({"type": "event_callback", "event_id": "EvBridge1", "team_id": "THARBOR",
                     "event": {"type": "message", "channel_type": "channel", "channel": "C0RISK001", "user": "U1",
                               "text": "Someone pasted a card number into a prompt, what now?", "ts": "1700.1"}}).encode()
    r = client.post("/integrations/slack/events", content=ev, headers={"x-slack-request-timestamp": ts, "x-slack-signature": _sig(ev, ts)})
    assert r.status_code == 200
    t0 = time.time()
    while time.time() - t0 < 10 and not any(m == "chat.postMessage" and "Compliance" in d.get("username", "") for m, d in sent):
        time.sleep(0.1)
    assert any(m == "chat.postMessage" and "Compliance" in d["username"] and d.get("thread_ts") == "1700.1" for m, d in sent)
    with SessionLocal() as db:
        p = db.scalar(select(Post).where(Post.source == "slack", Post.external_id == "1700.1"))
        assert p is not None and p.person_id is not None
    # a Kestrel post in the bridged channel goes out to Slack
    sent.clear()
    client.post(f"/api/channels/{risk['id']}/posts", headers=hp, json={"text": "@Lookout which tools are people using?"})
    t0 = time.time()
    while time.time() - t0 < 10 and len([1 for m, _ in sent if m == "chat.postMessage"]) < 2:
        time.sleep(0.1)
    users = [d["username"] for m, d in sent if m == "chat.postMessage"]
    assert any("Harbor Admin" in u for u in users) and any("Lookout" in u for u in users)


def test_isolation(client):
    h = login(client, "admin@northwind.demo", "demo-password-123")
    mine = {c["id"] for c in client.get("/api/channels").json()["channels"]}
    with SessionLocal() as db:
        hp_ch = db.scalar(select(Channel).join(Company).where(Company.name == "Harbor & Pine", Channel.name == "ai-ideas"))
    assert hp_ch.id not in mine
    assert client.get(f"/api/channels/{hp_ch.id}/posts").status_code == 404
    assert client.post(f"/api/channels/{hp_ch.id}/posts", headers=h, json={"text": "hi"}).status_code == 404


def test_demo_upgrade_adds_harbor(client):
    """An install whose demo fleet predates 2.2 gets Harbor & Pine from Settings → Load demo."""
    from app.accounts import load_demo
    with SessionLocal() as db:
        db.delete(db.scalar(select(Company).where(Company.name == "Harbor & Pine")))
        db.commit()
        owner = db.scalar(select(Person).where(Person.role == "owner"))
        r = load_demo(db, owner)
        db.commit()
        assert r["loaded"] and any("harbor.demo" in a for a in r["accounts"])
        hp = db.scalar(select(Company).where(Company.name == "Harbor & Pine"))
        assert db.scalar(select(Channel).where(Channel.company_id == hp.id, Channel.name == "ai-command"))
        assert load_demo(db, owner)["loaded"] is False


def test_new_company_gets_channels(client):
    h = login(client, "admin@northwind.demo", "demo-password-123")
    chs = client.get("/api/channels").json()["channels"]
    names = {c["name"] for c in chs}
    assert {"ai-command", "ai-rollout", "ai-ideas", "ai-risk", "engineering-ai"} <= names
    cmd = next(c for c in chs if c["kind"] == "command")
    posts = client.get(f"/api/channels/{cmd['id']}/posts").json()["posts"]
    assert any(p["text"].startswith("Welcome.") for p in posts) and any(p["brief"] for p in posts)
    assert len(client.get("/api/channels").json()["channels"]) == len(chs)


def test_static_is_versioned(client):
    html = client.get("/").text
    assert "/static/collab.js?v=" in html and client.get("/static/collab.js").headers["cache-control"] == "no-cache"
