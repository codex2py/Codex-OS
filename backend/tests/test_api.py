import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta
from threading import Event

os.environ["CODEX_OS_DATABASE_URL"] = "sqlite:///:memory:"
os.environ["CODEX_OS_JWT_SECRET"] = "test-only-secret-for-production-unit-tests"

import jwt
import pytest
from fastapi.testclient import TestClient

from backend.app import agent as agent_module
from backend.app import main as main_module
from backend.app.agent import AgentManager, AgentService
from backend.app.auth import COOKIE_NAME, CSRF_COOKIE_NAME
from backend.app.core.config import Settings, get_settings
from backend.app.db import Base, SessionLocal, engine
from backend.app.main import app
from backend.app.models import AgentExecution, ApprovalRequest, Conversation, UserSession

Base.metadata.create_all(engine)
client = TestClient(app)


@pytest.fixture(autouse=True)
def clear_cookies():
    client.cookies.clear()


def csrf_headers():
    return {"X-CSRF-Token": client.cookies.get(CSRF_COOKIE_NAME, "")}


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_application_lifespan_checks_database_connectivity():
    with TestClient(app) as startup_client:
        assert startup_client.get("/health").status_code == 200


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

    logout = client.post("/api/auth/logout", headers=csrf_headers())
    assert logout.status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    login = client.post(
        "/api/auth/login",
        json={"email": "milestone@example.com", "password": "long-test-password"},
    )
    assert login.status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_conversation_is_account_scoped():
    client.post(
        "/api/auth/register",
        json={"email": "conversation@example.com", "password": "long-test-password"},
    )
    conversation = client.post(
        "/api/conversations",
        json={"title": "Migration test"},
        headers=csrf_headers(),
    )
    assert conversation.status_code == 201
    conversation_id = conversation.json()["id"]

    messages = client.post(
        f"/api/conversations/{conversation_id}/messages",
        json={"content": "Save this message"},
        headers=csrf_headers(),
    )
    assert messages.status_code == 200
    assert [item["role"] for item in messages.json()] == ["user"]
    assert "not configured" not in messages.json()[0]["content"]

    listed = client.get("/api/conversations")
    assert listed.status_code == 200
    assert any(item["id"] == conversation_id for item in listed.json())


def test_anonymous_requests_are_rejected():
    client.cookies.clear()
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/dashboard").status_code == 401


def test_logout_revokes_database_session_and_secure_cookie_attributes():
    client.cookies.clear()
    response = client.post(
        "/api/auth/register",
        json={"email": "session@example.com", "password": "long-test-password"},
    )
    assert response.status_code == 201
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie
    assert "Secure" not in cookie
    token = client.cookies.get(COOKIE_NAME)
    logout = client.post("/api/auth/logout", headers=csrf_headers())
    assert logout.status_code == 200
    client.cookies.set(COOKIE_NAME, token)
    assert client.get("/api/auth/me").status_code == 401


def test_database_session_expiration_is_enforced():
    client.cookies.clear()
    registration = client.post(
        "/api/auth/register",
        json={"email": "expired@example.com", "password": "long-test-password"},
    )
    session_id = str(uuid.uuid4())
    with SessionLocal() as db:
        db.add(
            UserSession(
                id=session_id,
                user_id=registration.json()["id"],
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
        )
        db.commit()
    token = jwt.encode(
        {
            "sub": registration.json()["id"],
            "jti": session_id,
            "exp": datetime.now(UTC) + timedelta(minutes=10),
        },
        get_settings().signing_secret,
        algorithm="HS256",
    )
    client.cookies.set(COOKIE_NAME, token)
    response = client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json()["detail"] == "Session has expired"


def test_conversation_data_is_isolated_between_accounts():
    client.cookies.clear()
    client.post(
        "/api/auth/register",
        json={"email": "owner@example.com", "password": "long-test-password"},
    )
    conversation = client.post(
        "/api/conversations",
        json={"title": "Private"},
        headers=csrf_headers(),
    ).json()
    client.cookies.clear()
    client.post(
        "/api/auth/register",
        json={"email": "other@example.com", "password": "long-test-password"},
    )
    response = client.get(f"/api/conversations/{conversation['id']}/messages")
    assert response.status_code == 404


def test_csrf_and_origin_protection():
    client.cookies.clear()
    client.post(
        "/api/auth/register",
        json={"email": "csrf@example.com", "password": "long-test-password"},
    )
    conversation = client.post(
        "/api/conversations",
        json={"title": "CSRF"},
        headers=csrf_headers(),
    ).json()
    missing_csrf = client.post(
        f"/api/conversations/{conversation['id']}/messages",
        json={"content": "blocked"},
    )
    bad_origin = client.post(
        f"/api/conversations/{conversation['id']}/messages",
        json={"content": "blocked"},
        headers={"Origin": "https://evil.example", **csrf_headers()},
    )
    assert missing_csrf.status_code == 403
    assert bad_origin.status_code == 403


def test_production_rejects_mutating_requests_without_origin(monkeypatch):
    monkeypatch.setattr(main_module.settings, "environment", "production")
    response = client.post(
        "/api/auth/register",
        json={"email": "no-origin@example.com", "password": "long-test-password"},
    )
    assert response.status_code == 403


def test_login_rate_limit():
    client.cookies.clear()
    for attempt in range(5):
        response = client.post(
            "/api/auth/login",
            json={
                "email": f"no-account-{attempt}@example.com",
                "password": "incorrect-password",
            },
        )
        assert response.status_code == 401
    limited = client.post(
        "/api/auth/login",
        json={"email": "different-account@example.com", "password": "incorrect-password"},
    )
    assert limited.status_code == 429


def test_execution_api_streams_failure_and_enforces_account_isolation(monkeypatch):
    monkeypatch.setattr(
        agent_module,
        "get_settings",
        lambda: Settings(_env_file=None, environment="test", jwt_secret="test-key"),
    )
    with TestClient(app) as api_client:
        api_client.post(
            "/api/auth/register",
            json={"email": "execution-owner@example.com", "password": "long-test-password"},
        )
        conversation = api_client.post(
            "/api/conversations",
            json={"title": "Existing conversation"},
            headers={"X-CSRF-Token": api_client.cookies.get(CSRF_COOKIE_NAME, "")},
        ).json()
        with SessionLocal() as db:
            previous_updated_at = db.get(Conversation, conversation["id"]).updated_at
        created = api_client.post(
            f"/api/conversations/{conversation['id']}/executions",
            json={"prompt": "Research this topic"},
            headers={"X-CSRF-Token": api_client.cookies.get(CSRF_COOKIE_NAME, "")},
        )
        assert created.status_code == 202
        with SessionLocal() as db:
            assert db.get(Conversation, conversation["id"]).updated_at > previous_updated_at
        execution_id = created.json()["id"]
        stream = api_client.get(f"/api/executions/{execution_id}/events")
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        assert "event: status" in stream.text
        assert "event: execution_error" in stream.text
        assert "CODEX_OS_OPENAI_API_KEY" in stream.text
        status_response = api_client.get(f"/api/executions/{execution_id}")
        assert status_response.json()["status"] == "failed"
        assert len(
            api_client.get(
                f"/api/conversations/{conversation['id']}/executions"
            ).json()
        ) == 1

        api_client.cookies.clear()
        api_client.post(
            "/api/auth/register",
            json={"email": "execution-other@example.com", "password": "long-test-password"},
        )
        assert api_client.get(f"/api/executions/{execution_id}").status_code == 404
        assert (
            api_client.get(
                f"/api/executions/{execution_id}/events"
            ).status_code
            == 404
        )
        assert (
            api_client.get(
                f"/api/conversations/{conversation['id']}/executions"
            ).status_code
            == 404
        )


def test_execution_cancel_endpoint_stops_inflight_provider_call(monkeypatch):
    entered_provider = Event()

    class WaitingCompletions:
        async def create(self, **_kwargs):
            entered_provider.set()
            await asyncio.Event().wait()

    class FakeClient:
        chat = type("Chat", (), {"completions": WaitingCompletions()})()

        async def close(self):
            return None

    monkeypatch.setattr(
        agent_module,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            environment="test",
            jwt_secret="test-key",
            openai_api_key="mock-api-key",
        ),
    )
    app.state.agent_manager = AgentManager(
        AgentService(SessionLocal, client_factory=lambda **_kwargs: FakeClient())
    )
    with TestClient(app) as api_client:
        api_client.post(
            "/api/auth/register",
            json={"email": "execution-cancel@example.com", "password": "long-test-password"},
        )
        conversation = api_client.post(
            "/api/conversations",
            json={"title": "Cancel"},
            headers={"X-CSRF-Token": api_client.cookies.get(CSRF_COOKIE_NAME, "")},
        ).json()
        execution = api_client.post(
            f"/api/conversations/{conversation['id']}/executions",
            json={"prompt": "A request that will be cancelled"},
            headers={"X-CSRF-Token": api_client.cookies.get(CSRF_COOKIE_NAME, "")},
        ).json()
        assert entered_provider.wait(timeout=5)
        response = api_client.post(
            f"/api/executions/{execution['id']}/cancel",
            headers={"X-CSRF-Token": api_client.cookies.get(CSRF_COOKIE_NAME, "")},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "cancelled"


def test_approval_endpoint_requires_execution_owner_and_persists_decision():
    with TestClient(app) as api_client:
        owner = api_client.post(
            "/api/auth/register",
            json={"email": "approval-owner@example.com", "password": "long-test-password"},
        ).json()
        with SessionLocal() as db:
            conversation = Conversation(user_id=owner["id"], title="Approval")
            db.add(conversation)
            db.flush()
            execution = AgentExecution(
                user_id=owner["id"],
                conversation_id=conversation.id,
                prompt="Send a message",
                status="awaiting_approval",
            )
            db.add(execution)
            db.flush()
            approval = ApprovalRequest(
                execution_id=execution.id,
                tool_call_id="external-call",
                tool_name="external.send",
                arguments={"recipient": "person@example.test"},
            )
            db.add(approval)
            db.commit()
            execution_id, approval_id, conversation_id = (
                execution.id,
                approval.id,
                conversation.id,
            )
        decision = api_client.post(
            f"/api/executions/{execution_id}/approvals/{approval_id}",
            json={"decision": "denied"},
            headers={"X-CSRF-Token": api_client.cookies.get(CSRF_COOKIE_NAME, "")},
        )
        assert decision.status_code == 200
        assert decision.json()["status"] == "denied"

        api_client.cookies.clear()
        api_client.post(
            "/api/auth/register",
            json={"email": "approval-other@example.com", "password": "long-test-password"},
        )
        forbidden = api_client.post(
            f"/api/executions/{execution_id}/approvals/{approval_id}",
            json={"decision": "approved"},
            headers={"X-CSRF-Token": api_client.cookies.get(CSRF_COOKIE_NAME, "")},
        )
        assert forbidden.status_code == 404
        assert (
            api_client.get(
                f"/api/conversations/{conversation_id}/executions"
            ).status_code
            == 404
        )


def pytest_sessionfinish(session, exitstatus):
    engine.dispose()
