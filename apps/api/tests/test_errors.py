import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.errors import NotFoundError, register_exception_handlers


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/repos/{repo_id}")
    async def get_repo(repo_id: int) -> dict[str, int]:
        if repo_id == 42:
            raise NotFoundError("No repo with id 42")
        return {"id": repo_id}

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internals")

    return TestClient(app, raise_server_exceptions=False)


def test_app_error(client: TestClient) -> None:
    res = client.get("/repos/42")

    assert res.status_code == 404
    assert res.headers["content-type"] == "application/problem+json"
    assert res.json() == {
        "type": "not_found",
        "title": "Not found",
        "status": 404,
        "detail": "No repo with id 42",
    }


def test_unknown_route(client: TestClient) -> None:
    res = client.get("/nope")

    assert res.status_code == 404
    assert res.json() == {"type": "not_found", "title": "Not Found", "status": 404}


def test_validation_error(client: TestClient) -> None:
    res = client.get("/repos/abc")

    assert res.status_code == 422
    body = res.json()
    assert body["type"] == "validation_error"
    assert body["errors"][0]["loc"] == ["path", "repo_id"]


def test_unhandled_error_hides_details(client: TestClient) -> None:
    res = client.get("/boom")

    assert res.status_code == 500
    assert res.json()["type"] == "internal_error"
    assert "secret" not in res.text
