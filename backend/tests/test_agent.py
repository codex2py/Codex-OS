import asyncio
import json
import os
import uuid
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

os.environ["CODEX_OS_DATABASE_URL"] = "sqlite:///:memory:"
os.environ["CODEX_OS_JWT_SECRET"] = "agent-test-signing-key-32-bytes-long"

from backend.app import agent
from backend.app.agent import AgentService
from backend.app.core.config import Settings
from backend.app.db import Base, SessionLocal, engine
from backend.app.models import (
    AgentExecution,
    ApprovalRequest,
    Conversation,
    ExecutionEvent,
    Message,
    Task,
    User,
)
from backend.app.tools.registry import ToolDefinition, ToolRegistry

Base.metadata.create_all(engine)


def _chunk(*, content=None, calls=None, usage=None, choices=True):
    delta = SimpleNamespace(content=content, tool_calls=calls or [])
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=delta)] if choices else [],
        usage=usage,
    )


class FakeStream:
    def __init__(self, chunks):
        self.chunks = chunks

    def __aiter__(self):
        self._iterator = iter(self.chunks)
        return self

    async def __anext__(self):
        try:
            return next(self._iterator)
        except StopIteration:
            raise StopAsyncIteration


class FakeCompletions:
    def __init__(self, stream_responses):
        self.stream_responses = iter(stream_responses)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if not kwargs.get("stream"):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {"title": "Add tasks", "steps": ["Create both requested tasks"]}
                            )
                        )
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=12, completion_tokens=5),
            )
        return next(self.stream_responses)


class FakeClient:
    def __init__(self, stream_responses):
        self.chat = SimpleNamespace(
            completions=FakeCompletions(stream_responses),
        )
        self.closed = False

    async def close(self):
        self.closed = True


def _seed_execution(prompt="Create two tasks"):
    execution_id = str(uuid.uuid4())
    with SessionLocal() as db:
        user = User(
            email=f"{execution_id}@example.test",
            password_hash="not-used",
        )
        db.add(user)
        db.flush()
        conversation = Conversation(user_id=user.id)
        db.add(conversation)
        db.flush()
        execution = AgentExecution(
            id=execution_id,
            user_id=user.id,
            conversation_id=conversation.id,
            prompt=prompt,
            status="queued",
        )
        db.add(execution)
        db.add(Message(conversation_id=conversation.id, role="user", content=prompt))
        db.commit()
        return execution_id, user.id, conversation.id


def _tool_call(index, call_id, name, arguments):
    return SimpleNamespace(
        index=index,
        id=call_id,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def _settings():
    return Settings(
        _env_file=None,
        environment="test",
        jwt_secret="test-key",
        openai_api_key="mock-api-key",
    )


@pytest.mark.anyio
async def test_agent_plans_executes_multiple_registered_tools_and_streams_result(monkeypatch):
    execution_id, user_id, _conversation_id = _seed_execution()
    tool_chunks = [
        _chunk(
            calls=[
                _tool_call(0, "call-first", "tasks_create", '{"title":"First action"}'),
                _tool_call(1, "call-second", "tasks_create", '{"title":"Second action"}'),
            ]
        ),
        _chunk(choices=False, usage=SimpleNamespace(prompt_tokens=14, completion_tokens=8)),
    ]
    answer_chunks = [
        _chunk(content="Created both tasks."),
        _chunk(choices=False, usage=SimpleNamespace(prompt_tokens=9, completion_tokens=4)),
    ]
    client = FakeClient([FakeStream(tool_chunks), FakeStream(answer_chunks)])
    monkeypatch.setattr(agent, "get_settings", _settings)
    service = AgentService(
        SessionLocal,
        client_factory=lambda **_kwargs: client,
    )
    cancel = asyncio.Event()

    await service.run(execution_id, cancel)

    with SessionLocal() as db:
        execution = db.get(AgentExecution, execution_id)
        tasks = db.query(Task).filter_by(user_id=user_id).all()
        events = db.query(ExecutionEvent).filter_by(execution_id=execution_id).all()
        assistant = db.query(Message).filter_by(
            conversation_id=execution.conversation_id,
            role="assistant",
        ).one()
        assert execution.status == "completed"
        assert [task.title for task in tasks] == ["First action", "Second action"]
        assert execution.plan == [{"description": "Create both requested tasks"}]
        assert execution.prompt_tokens == 35
        assert execution.completion_tokens == 17
        assert assistant.content == "Created both tasks."
        assert any(event.kind == "plan" for event in events)
        assert "".join(
            event.data["text"] for event in events if event.kind == "token"
        ) == "Created both tasks."
        assert sum(event.kind == "tool_start" for event in events) == 2
        assert sum(event.kind == "tool_result" for event in events) == 2
    assert client.closed
    assert len([call for call in client.chat.completions.calls if call.get("stream")]) == 2


@pytest.mark.anyio
async def test_agent_without_credentials_fails_persistently_without_fake_response(monkeypatch):
    execution_id, _user_id, _conversation_id = _seed_execution()
    settings = Settings(_env_file=None, environment="test", jwt_secret="test-key")
    monkeypatch.setattr(agent, "get_settings", lambda: settings)
    service = AgentService(SessionLocal, client_factory=lambda **_kwargs: pytest.fail("must not call"))

    await service.run(execution_id, asyncio.Event())

    with SessionLocal() as db:
        execution = db.get(AgentExecution, execution_id)
        assert execution.status == "failed"
        assert "CODEX_OS_OPENAI_API_KEY" in execution.error
        assert db.query(Message).filter_by(
            conversation_id=execution.conversation_id,
            role="assistant",
        ).count() == 0


@pytest.mark.anyio
async def test_agent_cancellation_is_persisted(monkeypatch):
    execution_id, _user_id, _conversation_id = _seed_execution()
    entered = asyncio.Event()

    class WaitingCompletions:
        async def create(self, **_kwargs):
            entered.set()
            await asyncio.Event().wait()

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=WaitingCompletions()),
        close=lambda: asyncio.sleep(0),
    )
    monkeypatch.setattr(agent, "get_settings", _settings)
    service = AgentService(SessionLocal, client_factory=lambda **_kwargs: client)
    task = asyncio.create_task(service.run(execution_id, asyncio.Event()))
    await entered.wait()
    task.cancel()
    await task

    with SessionLocal() as db:
        execution = db.get(AgentExecution, execution_id)
        assert execution.status == "cancelled"
        assert execution.finished_at is not None


@pytest.mark.anyio
async def test_consequential_tool_waits_for_persisted_user_approval(monkeypatch):
    execution_id, _user_id, _conversation_id = _seed_execution("Send this externally")
    invoked = []

    class ApprovalInput(BaseModel):
        destination: str

    async def send_external(payload, _context):
        invoked.append(payload.destination)
        return {"sent": True}

    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="external.send",
            description="Send an externally visible message.",
            input_schema=ApprovalInput,
            execution_function=send_external,
            requires_confirmation=True,
        )
    )
    streams = [
        FakeStream(
            [
                _chunk(
                    calls=[
                        _tool_call(
                            0,
                            "approval-call",
                            "external_send",
                            '{"destination":"customer@example.test"}',
                        )
                    ]
                ),
                _chunk(choices=False),
            ]
        ),
        FakeStream(
            [
                _chunk(content="The action was approved and completed."),
                _chunk(choices=False),
            ]
        ),
    ]
    client = FakeClient(streams)
    monkeypatch.setattr(agent, "get_settings", _settings)
    service = AgentService(
        SessionLocal,
        registry=registry,
        client_factory=lambda **_kwargs: client,
    )
    task = asyncio.create_task(service.run(execution_id, asyncio.Event()))
    approval = None
    for _ in range(100):
        with SessionLocal() as db:
            approval = db.query(ApprovalRequest).filter_by(execution_id=execution_id).first()
        if approval is not None:
            break
        await asyncio.sleep(0.01)
    assert approval is not None
    assert invoked == []
    with SessionLocal() as db:
        stored_approval = db.get(ApprovalRequest, approval.id)
        stored_approval.status = "approved"
        db.commit()
    await task

    with SessionLocal() as db:
        execution = db.get(AgentExecution, execution_id)
        assert execution.status == "completed"
        assert db.get(ApprovalRequest, approval.id).status == "approved"
    assert invoked == ["customer@example.test"]


@pytest.mark.anyio
async def test_agent_timeout_is_reported_and_persisted(monkeypatch):
    execution_id, _user_id, _conversation_id = _seed_execution()
    settings = Settings(
        _env_file=None,
        environment="test",
        jwt_secret="test-key",
        openai_api_key="mock-api-key",
        agent_timeout_seconds=1,
    )
    monkeypatch.setattr(agent, "get_settings", lambda: settings)

    class SlowCompletions:
        async def create(self, **_kwargs):
            await asyncio.sleep(2)

    class SlowClient:
        chat = SimpleNamespace(completions=SlowCompletions())

        async def close(self):
            return None

    service = AgentService(SessionLocal, client_factory=lambda **_kwargs: SlowClient())
    await service.run(execution_id, asyncio.Event())

    with SessionLocal() as db:
        execution = db.get(AgentExecution, execution_id)
        assert execution.status == "failed"
        assert execution.error == "Execution timed out"
