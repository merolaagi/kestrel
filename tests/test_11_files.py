import io
import time

from tests.conftest import login

ADMIN = ("admin@northwind.demo", "demo-password-123")
CSV = b"region,month,fuel_gallons,revenue\nNorth,2026-10,1200,4300.5\nSouth,2026-10,800,2900\nNorth,2026-11,1500,5400\n"


def _xlsx():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Stores"
    ws.append(["Store", "City", "Pumps"])
    ws.append(["#90877", "Berkeley", 8])
    ws.append(["#12001", "Oakland", 6])
    ws2 = wb.create_sheet("Prices")
    ws2.append(["Grade", "Price"])
    ws2.append(["Regular", 4.59])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_upload_extract_query_and_privacy(client):
    client.headers.update(login(client, *ADMIN))
    r = client.post("/api/files", files=[("files", ("sales.csv", CSV, "text/csv")), ("files", ("stores.xlsx", _xlsx(), "application/octet-stream")),
                                         ("files", ("old.xls", b"\xd0\xcf\x11\xe0" * 50, "application/vnd.ms-excel"))], data={"visibility": "team"})
    v = r.json()
    assert len(v["added"]) == 2 and "save it as .xlsx" in v["errors"][0]
    csvf, xl = v["added"]
    assert csvf["kind"] == "table" and csvf["sheets"][0]["rows"] == 3 and csvf["sheets"][0]["columns"][2] == "fuel_gallons"
    assert [s["name"] for s in xl["sheets"]] == ["Stores", "Prices"]
    q = client.post(f"/api/files/{csvf['id']}/query", json={"sql": "SELECT region, SUM(revenue) AS rev FROM sales GROUP BY region ORDER BY rev DESC"}).json()
    assert q["rows"][0][0] == "North" and abs(q["rows"][0][1] - 9700.5) < 0.01
    q = client.post(f"/api/files/{xl['id']}/query", json={"sql": "select store from stores where pumps > 6"}).json()
    assert q["rows"] == [["#90877"]]
    for bad in ("DELETE FROM sales", "SELECT 1; DROP TABLE sales", "UPDATE sales SET revenue=0"):
        assert client.post(f"/api/files/{csvf['id']}/query", json={"sql": bad}).status_code == 400
    one = client.get(f"/api/files/{xl['id']}").json()
    assert one["preview"][0]["rows"][0] == ["#90877", "Berkeley", "8"]
    assert client.get(f"/api/files/{csvf['id']}/download").content == CSV
    assert client.post("/api/files/link", json={"url": "http://127.0.0.1:8740/static/app.js"}).status_code == 400


def test_attach_to_chat_and_files_block(client):
    client.headers.update(login(client, *ADMIN))
    f = client.post("/api/files", files=[("files", ("q4-sales.csv", CSV, "text/csv"))]).json()["added"][0]
    c = client.post("/api/chats", json={"mode": "chat", "model": "kestrel-sim-large"}).json()
    r = client.post(f"/api/chats/{c['id']}/messages", json={"content": "What is in this file?", "files": [f["id"]], "model": "kestrel-sim-large"})
    assert r.status_code == 200
    msgs = client.get(f"/api/chats/{c['id']}").json()["messages"]
    assert msgs[0]["meta"]["files"][0]["name"] == "q4-sales.csv"
    assert client.post(f"/api/chats/{c['id']}/messages", json={"content": "x", "files": [999999]}).status_code == 404
    g = {"nodes": [{"id": "in", "type": "input", "x": 40, "y": 160, "config": {}},
                   {"id": "m", "type": "llm", "x": 300, "y": 160, "config": {"model": "kestrel-sim-large", "system": "You analyse spreadsheets.", "max_steps": 4}},
                   {"id": "f", "type": "files", "x": 300, "y": 320, "config": {"files": [f["id"]]}},
                   {"id": "out", "type": "output", "x": 580, "y": 160, "config": {}}],
         "edges": [{"from": "in", "to": "m"}, {"from": "f", "to": "m"}, {"from": "m", "to": "out"}]}
    b = client.post("/api/builds", json={"name": "Sales sheet analyst", "kind": "agent", "description": "Answers questions about the sales spreadsheet"}).json()
    cur = client.get(f"/api/builds/{b['id']}").json()
    assert client.put(f"/api/builds/{b['id']}", json={"graph": g, "base_version": cur["version"]}).status_code == 200
    rid = client.post(f"/api/builds/{b['id']}/run", json={"input": "Which region sold the most in the spreadsheet?"}).json()["id"]
    for _ in range(80):
        run = client.get(f"/api/runs/{rid}").json()
        if run["status"] not in ("running", "queued"):
            break
        time.sleep(0.1)
    out = " ".join(s.get("output") or "" for s in run["steps"] if s.get("tool") == "files_list")
    assert "q4-sales.csv" in out and "fuel_gallons" in out
    from app.engine import filetools
    from app.db import SessionLocal
    from app.models import Person
    with SessionLocal() as db:
        p = db.query(Person).filter(Person.email == ADMIN[0]).one()
        db.expunge(p)
    t = filetools.tools({"files": [f["id"]]}, p)
    import asyncio
    assert "North" in asyncio.run(t["table_query"][0]({"name": "q4-sales", "sql": "select region, sum(fuel_gallons) from data group by 1"})) \
        or "North" in asyncio.run(t["table_query"][0]({"name": "q4-sales", "sql": "select region, sum(fuel_gallons) from q4_sales group by 1"}))


def test_sources_listing_and_links(client):
    client.headers.update(login(client, *ADMIN))
    ps = client.get("/api/sources").json()
    assert {p["id"] for p in ps} == {"gdrive", "onedrive", "dropbox", "box"} and not any(p["configured"] for p in ps)
    assert client.get("/api/sources/gdrive/connect", follow_redirects=False).status_code == 400
    from app.sources import direct_link
    assert direct_link("https://docs.google.com/spreadsheets/d/AbC-1_x/edit#gid=0").endswith("/AbC-1_x/export?format=xlsx")
    assert direct_link("https://drive.google.com/file/d/XYZ/view?usp=sharing") == "https://drive.google.com/uc?export=download&id=XYZ"
    assert direct_link("https://www.dropbox.com/s/abc/f.csv?dl=0").endswith("dl=1")
