"""End-to-end FastAPI TestClient verification."""

from fastapi.testclient import TestClient

from app.api import create_app


def test_api_end_to_end(tmp_path):
    db_path = tmp_path / "api_test.db"
    sim_d = tmp_path / "SIM_D"
    (sim_d / "Donghua" / "Cang Yuan Tu - شکارچی شیطان").mkdir(parents=True)
    (sim_d / "Donghua" / "Cang Yuan Tu - شکارچی شیطان" / "S01E01.1080p.mkv").write_bytes(b"DATA" * 300)

    app = create_app(db_path=db_path)
    client = TestClient(app)

    # Health & UI HTML served
    assert client.get("/api/health").status_code == 200
    html = client.get("/")
    assert html.status_code == 200
    assert "مدیریت هوشمند آرشیو رسانه‌ای" in html.text

    # Parse test endpoint
    p = client.post("/api/parse-test", json={"name": "Azure Legacy[2026][S3E03][069].[1080p].mkv"})
    assert p.status_code == 200
    pdata = p.json()
    assert pdata["title_en"] == "Azure Legacy"
    assert pdata["year"] == 2026
    assert pdata["season"] == 3
    assert pdata["episode"] == 3
    assert pdata["abs_episode"] == 69
    assert pdata["quality"] == "1080p"

    # Register & scan custom drive via API
    r_add = client.post("/api/drives/custom", json={"path": str(sim_d), "label": "D:", "select": True})
    assert r_add.status_code == 200
    did = r_add.json()["drive"]["id"]

    # Sync scan through ctx to avoid race in unit test
    app.state.ctx.scanner.scan_drive_sync(did, "full")

    # Search via Persian name
    r_search = client.get("/api/search", params={"q": "شکارچی شیطان"})
    assert r_search.status_code == 200
    sdata = r_search.json()
    assert sdata["total_results"] >= 1
    assert "Cang Yuan Tu" in sdata["results"][0]["title_en"]

    # Dashboard, aliases, episodes, telegram endpoints respond cleanly
    assert client.get("/api/dashboard").status_code == 200
    assert client.get("/api/aliases").status_code == 200
    assert client.get("/api/episodes/overview").status_code == 200
    assert client.get("/api/telegram/status").status_code == 200
