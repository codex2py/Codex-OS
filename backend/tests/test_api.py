import os
os.environ["CODEX_OS_DATABASE_URL"] = "sqlite:///:memory:"
os.environ["CODEX_OS_JWT_SECRET"] = "test-only-secret-not-for-production"

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.db import engine


client = TestClient(app)


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_registration_login_dashboard_and_logout():
    register = client.post(
        "/api/auth/register",
        json={
            "email": "milestone@example.com",
            "password": "long-test-password",
            "display_name": "Milestone",
        },
    )
    assert register.status_code == 201
    assert client.cookies

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "milestone@example.com"

    dashboard = client.get("/api/dashboard")
    assert dashboard.status_code == 200
    assert dashboard.json()["display_name"] == "Milestone"
    assert dashboard.json()["active_tasks"] == 0
    assert dashboard.json()["recent_activity"] == []

    logout = client.post("/api/auth/logout")
    assert logout.status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_conversation_is_account_scoped():
    client.post(
        "/api/auth/register",
        json={"email": "conversation@example.com", "password": "long-test-password"},
    )
    conversation = client.post(
        "/api/conversations",
        json={"title": "Migration test"},
    )
    assert conversation.status_code == 201
    conversation_id = conversation.json()["id"]

    messages = client.post(
        f"/api/conversations/{conversation_id}/messages",
        json={"content": "Save this message"},
    )
    assert messages.status_code == 200
    assert [item["role"] for item in messages.json()] == ["user", "assistant"]

    listed = client.get("/api/conversations")
    assert listed.status_code == 200
    assert any(item["id"] == conversation_id for item in listed.json())


def test_anonymous_requests_are_rejected():
    client.cookies.clear()
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/dashboard").status_code == 401


def pytest_sessionfinish(session, exitstatus):
    engine.dispose()
