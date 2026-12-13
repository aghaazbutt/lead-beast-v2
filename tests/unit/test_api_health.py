"""Smoke test: FastAPI app boots and /health responds."""

from __future__ import annotations

from fastapi.testclient import TestClient

from leadbeast.api.main import app


def test_health_returns_ok():
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert "time" in body
    assert body["model_client"] in ("groq", "ollama", "gemini")


def test_home_renders():
    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 200
    assert "LeadBeast" in r.text


def test_sidebar_links_render():
    client = TestClient(app)
    r = client.get("/opportunities")
    assert r.status_code == 200
    for label in (
        "Campaign Studio", "All campaigns", "Skill profiles", "Import CSV",
        "Opportunities", "Business 360", "Map targeting",
        "Dialer Board", "Visibility reports", "Clients",
        "Market and learning",
        "Panic Alerts",
        "Sources and health", "Research tasks",
    ):
        assert label in r.text, f"missing nav label: {label}"
