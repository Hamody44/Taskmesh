"""Static frontend serving tests: same origin, API precedence, assets."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import app as main_app, mount_frontend


def _make_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        "<!doctype html><html lang='ar' dir='rtl'><title>workshop</title></html>",
        encoding="utf-8",
    )
    (dist / "assets" / "app.js").write_text("console.log('workshop');", encoding="utf-8")
    return dist


def test_mount_frontend_missing_dist_returns_false(tmp_path):
    assert mount_frontend(FastAPI(), tmp_path / "missing") is False


def test_spa_routes_served_from_same_origin(tmp_path):
    dist = _make_dist(tmp_path)
    spa = FastAPI()

    @spa.get("/api/health")
    def health():
        return {"status": "ok"}

    assert mount_frontend(spa, dist) is True
    client = TestClient(spa)

    root = client.get("/")
    assert root.status_code == 200
    assert "text/html" in root.headers["content-type"]
    assert "workshop" in root.text

    asset = client.get("/assets/app.js")
    assert asset.status_code == 200
    assert "javascript" in asset.headers["content-type"]


def test_api_routes_take_precedence_over_static_mount(tmp_path):
    dist = _make_dist(tmp_path)
    spa = FastAPI()

    @spa.get("/api/health")
    def health():
        return {"status": "ok"}

    mount_frontend(spa, dist)
    client = TestClient(spa)
    assert client.get("/api/health").json() == {"status": "ok"}
    # StaticFiles(html=True) serves the shell at "/" and real files under
    # /assets; the app has no client-side router, so unknown paths 404.


def test_real_app_serves_committed_dist_and_keeps_api_precedence():
    """The committed frontend/dist is served by the real app at '/'."""
    client = TestClient(main_app)
    root = client.get("/")
    assert root.status_code == 200
    assert "text/html" in root.headers["content-type"]
    assert client.get("/api/health").json() == {"status": "ok", "app": "workshop"}
    assert client.get("/oauth/drive/status").status_code == 200
