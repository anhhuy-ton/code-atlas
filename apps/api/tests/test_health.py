import pytest
from fastapi.testclient import TestClient

from app.api.routes import health
from app.main import app


async def ok(*_args: object) -> bool:
    return True


async def down(*_args: object) -> bool:
    return False


def test_health_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "check_db", ok)
    monkeypatch.setattr(health, "check_ollama", ok)

    res = TestClient(app).get("/health")

    assert res.status_code == 200
    assert res.json() == {"status": "ok", "db": "ok", "ollama": "ok"}


def test_health_ollama_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "check_db", ok)
    monkeypatch.setattr(health, "check_ollama", down)

    res = TestClient(app).get("/health")

    assert res.status_code == 503
    assert res.json()["ollama"] == "down"
