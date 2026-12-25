import asyncio
import os
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ["CODEX_OS_DATABASE_URL"] = "sqlite:///:memory:"
os.environ["CODEX_OS_JWT_SECRET"] = "operations-test-signing-key-32-bytes"

from backend.app.db import Base
from backend.app.models import Task, User
from backend.app.tools import operations
from backend.app.tools.operations import (
    BrowserSearchInput,
    BrowserURLInput,
    TaskUpdateInput,
    _validate_public_url,
    create_tool_registry,
)
from backend.app.tools.registry import ToolContext, ToolInputError, ToolUnavailableError


@pytest.fixture
def tool_context():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        first_user = User(email="first@example.test", password_hash="unused")
        second_user = User(email="second@example.test", password_hash="unused")
        db.add_all([first_user, second_user])
        db.commit()
        first_id, second_id = first_user.id, second_user.id
    yield (
        ToolContext(first_id, factory, asyncio.Event()),
        ToolContext(second_id, factory, asyncio.Event()),
        factory,
    )
    engine.dispose()


@pytest.mark.anyio
async def test_tasks_are_validated_persisted_and_account_scoped(tool_context):
    owner, other, factory = tool_context
    registry = create_tool_registry()
    created = await registry.execute("tasks.create", {"title": "Review proposal"}, owner)
    task_id = created["id"]
    assert created["status"] == "pending"
    assert (await registry.execute("tasks.list", {}, owner))["tasks"][0]["id"] == task_id
    assert (await registry.execute("tasks.list", {}, other))["tasks"] == []
    assert await registry.execute(
        "tasks.update",
        {"task_id": task_id, "title": "Review updated proposal", "status": "in_progress"},
        other,
    ) == {"error": "Task not found"}
    updated = await registry.execute(
        "tasks.update",
        {"task_id": task_id, "title": "Review updated proposal", "status": "in_progress"},
        owner,
    )
    assert updated["title"] == "Review updated proposal"
    completed = await registry.execute("tasks.complete", {"task_id": task_id}, owner)
    assert completed["status"] == "completed"
    with factory() as db:
        assert db.get(Task, task_id).status == "completed"


@pytest.mark.anyio
async def test_tool_registry_rejects_unknown_or_invalid_calls(tool_context):
    owner, _other, _factory = tool_context
    registry = create_tool_registry()
    with pytest.raises(ToolInputError):
        await registry.execute("tasks.create", {"title": "", "unexpected": True}, owner)
    with pytest.raises(ToolUnavailableError, match="not registered"):
        await registry.execute("shell.run", {"command": "whoami"}, owner)
    with pytest.raises(ValueError, match="At least one"):
        TaskUpdateInput(task_id="task-id")
    with pytest.raises(ValueError, match="must not be blank"):
        await registry.execute("tasks.create", {"title": "   "}, owner)
    with pytest.raises(ValueError, match="must not be blank"):
        TaskUpdateInput(task_id="task-id", title="   ")
    with pytest.raises(ValueError, match="at least two non-whitespace"):
        BrowserSearchInput(query="   ")


@pytest.mark.anyio
async def test_browser_search_reports_missing_provider_credentials(monkeypatch):
    monkeypatch.setattr(
        operations,
        "get_settings",
        lambda: SimpleNamespace(tavily_api_key=None),
    )
    context = ToolContext("user-id", None, asyncio.Event())
    with pytest.raises(ToolUnavailableError, match="CODEX_OS_TAVILY_API_KEY"):
        await operations.browser_search(BrowserSearchInput(query="weather in London"), context)


@pytest.mark.anyio
async def test_browser_search_uses_configured_provider(monkeypatch):
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "results": [
                    {"title": "Result", "url": "https://example.org", "content": "Useful snippet"}
                ]
            }

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, *, json):
            assert url == "https://api.tavily.com/search"
            assert json["query"] == "release notes"
            return Response()

    monkeypatch.setattr(
        operations,
        "get_settings",
        lambda: SimpleNamespace(tavily_api_key=SecretStr("provider-test-key")),
    )
    monkeypatch.setattr(operations.httpx, "AsyncClient", lambda **_kwargs: Client())
    result = await operations.browser_search(
        BrowserSearchInput(query="release notes"),
        ToolContext("user-id", None, asyncio.Event()),
    )
    assert result["results"] == [
        {"title": "Result", "url": "https://example.org", "snippet": "Useful snippet"}
    ]


@pytest.mark.anyio
async def test_public_url_guard_rejects_local_and_private_addresses(monkeypatch):
    with pytest.raises(ValueError, match="Private and local"):
        await _validate_public_url("http://127.0.0.1/admin")
    with pytest.raises(ValueError, match="Private and local"):
        await _validate_public_url("http://localhost:8000/health")
    with pytest.raises(ValueError, match="standard HTTP and HTTPS ports"):
        await _validate_public_url("https://example.org:8443/")
    monkeypatch.setattr(
        operations.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (None, None, None, None, ("10.0.0.8", 443)),
        ],
    )
    with pytest.raises(ValueError, match="Private and local"):
        await _validate_public_url("https://internal.example")


@pytest.mark.anyio
async def test_browser_open_uses_playwright_and_extracts_visible_text(monkeypatch):
    class Page:
        url = "https://public.example/page"

        async def route(self, _pattern, handler):
            await handler(
                SimpleNamespace(
                    request=SimpleNamespace(url=self.url),
                    continue_=self._continue,
                    abort=self._abort,
                )
            )

        async def _continue(self):
            return None

        async def _abort(self, *_args):
            raise AssertionError("Public subresource should not be blocked")

        async def goto(self, _url, **_kwargs):
            return None

        async def title(self):
            return "Public page"

        def locator(self, _selector):
            return SimpleNamespace(inner_text=self._inner_text)

        async def _inner_text(self, **_kwargs):
            return "Visible page content"

    class Browser:
        async def new_page(self):
            return Page()

        async def close(self):
            return None

    @asynccontextmanager
    async def fake_playwright():
        yield SimpleNamespace(chromium=SimpleNamespace(launch=lambda **_kwargs: _launch()))

    async def _launch():
        return Browser()

    monkeypatch.setattr(operations, "_validate_public_url", lambda _url: _allow_public_url())

    async def _allow_public_url():
        return "https://public.example/page"

    monkeypatch.setattr(operations, "async_playwright", fake_playwright)
    result = await operations.browser_open(
        BrowserURLInput(url="https://public.example/page"),
        ToolContext("user-id", None, asyncio.Event()),
    )
    assert result == {
        "url": "https://public.example/page",
        "title": "Public page",
        "text": "Visible page content",
        "truncated": False,
    }
