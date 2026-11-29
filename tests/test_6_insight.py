from sqlalchemy import select

from app.db import SessionLocal
from app.models import Build, Department, Person
from tests.conftest import login

ADMIN = ("admin@northwind.demo", "demo-password-123")


def _dept(name, company="Northwind Logistics"):
    from app.models import Company
    with SessionLocal() as db:
        return db.scalar(select(Department.id).join(Company).where(Company.name == company, Department.name == name))


def test_insight_series_and_profile(client):
    login(client, *ADMIN)
    did = _dept("Engineering")
    r = client.get(f"/api/departments/{did}/insight?days=30").json()
    assert len(r["series"]) == 30
    used = [s for s in r["series"] if s["box"]]
    assert used and all(s["box"][0] <= s["box"][2] <= s["box"][4] for s in used)
    assert any(s["projects"] for s in r["series"])
    p = r["profile"]
    assert p["headcount"] and p["projects"] and all(x["open"] for x in p["projects"])  # admins open everything
    assert any(x["visibility"] == "private" for x in p["projects"])


def test_day_detail_links_projects(client):
    login(client, *ADMIN)
    did = _dept("Engineering")
    s = client.get(f"/api/departments/{did}/insight?days=30").json()["series"]
    day = max((x for x in s if x["projects"]), key=lambda x: x["tokens"])
    d = client.get(f"/api/departments/{did}/day/{day['day']}").json()
    assert d["tokens"] == day["tokens"] and len(d["hours"]) == 24
    assert d["projects"] and d["projects"][0]["open"] and d["projects"][0]["id"]
    assert sum(x["share"] for x in d["by_task"]) >= 95
    assert d["verdict"] in ("productive", "mixed", "unclear", "quiet") and d["named"]


def test_private_projects_hidden_from_others(client):
    """A department head from another department sees private projects as 'a private …', with no link."""
    with SessionLocal() as db:
        eng = _dept("Engineering")
        priv = db.scalar(select(Build).where(Build.department_id == eng, Build.visibility == "private"))
        sup_head = db.scalar(select(Person).where(Person.email == "priya.reyes@northwind.demo"))
        eng_head = db.scalar(select(Person).where(Person.department_id == eng, Person.role == "dept_head"))
    from app.auth import Principal
    from app.insight import _project
    p_other = _project(Principal(sup_head), priv, {})
    assert not p_other["open"] and p_other["id"] is None and priv.name not in p_other["name"]
    assert _project(Principal(eng_head), priv, {})["open"]  # the department's own head sees it


def test_members_and_other_departments_blocked(client):
    login(client, "priya.reyes@northwind.demo", "demo-password-123")  # Customer Support head
    assert client.get(f"/api/departments/{_dept('Engineering')}/insight").status_code == 404
    assert client.get(f"/api/departments/{_dept('Customer Support')}/insight").status_code == 200


def test_usage_attributed_to_running_build(client):
    import asyncio
    from app.engine.runner import run_build
    from app.models import UsageEvent
    with SessionLocal() as db:
        b = db.scalar(select(Build).where(Build.name == "Release notes writer"))
        person = db.get(Person, b.owner_id)
        db.expunge(person)
        before = db.query(UsageEvent).filter(UsageEvent.build_id == b.id).count()
    r = asyncio.run(run_build(b.id, person, "PR 12: fix login timeout", "test"))
    assert r.status == "ok"
    with SessionLocal() as db:
        assert db.query(UsageEvent).filter(UsageEvent.build_id == b.id).count() > before
