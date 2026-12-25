import asyncio
import json
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from openai import APIConnectionError, APIStatusError, AsyncOpenAI, RateLimitError
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import get_settings
from backend.app.models import (
    Activity,
    AgentExecution,
    ApprovalRequest,
    Conversation,
    ExecutionEvent,
    Message,
)
from backend.app.tools.operations import create_tool_registry
from backend.app.tools.registry import (
    ToolContext,
    ToolInputError,
    ToolRegistry,
    ToolUnavailableError,
)

logger = logging.getLogger(__name__)
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
TOKEN_EVENT_BATCH_SIZE = 8
TOKEN_EVENT_INTERVAL_SECONDS = 0.05
SYSTEM_PROMPT = (
    "You are Codex OS, a careful personal operations assistant. Use registered tools "
    "for real actions, never claim an action succeeded without a tool result, and "
    "never invent research. Do not execute code. The execution plan has been shown "
    "to the user. Keep the final response concise and report limitations."
)


class ExecutionPlan(BaseModel):
    title: str
    steps: list[str]


class AgentService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        registry: ToolRegistry | None = None,
        client_factory: Callable[..., Any] = AsyncOpenAI,
    ) -> None:
        self.session_factory = session_factory
        self.registry = registry or create_tool_registry()
        self.client_factory = client_factory

    def _event(self, execution_id: str, kind: str, data: dict[str, Any]) -> None:
        with self.session_factory() as db:
            db.add(ExecutionEvent(execution_id=execution_id, kind=kind, data=data))
            db.commit()

    def _status(
        self,
        execution_id: str,
        status: str,
        *,
        error: str | None = None,
        plan: list[dict[str, str]] | None = None,
    ) -> None:
        with self.session_factory() as db:
            execution = db.get(AgentExecution, execution_id)
            if execution is None:
                return
            execution.status = status
            if execution.started_at is None and status != "queued":
                execution.started_at = datetime.now(UTC)
            if status in TERMINAL_STATUSES:
                execution.finished_at = datetime.now(UTC)
            if error is not None:
                execution.error = error
            if plan is not None:
                execution.plan = plan
            db.add(
                ExecutionEvent(
                    execution_id=execution_id,
                    kind="status",
                    data={"status": status, **({"error": error} if error else {})},
                )
            )
            db.commit()

    def _usage(self, execution_id: str, usage: Any) -> None:
        if usage is None:
            return
        with self.session_factory() as db:
            execution = db.get(AgentExecution, execution_id)
            if execution is not None:
                execution.prompt_tokens += usage.prompt_tokens or 0
                execution.completion_tokens += usage.completion_tokens or 0
                db.commit()

    async def _history(self, execution_id: str) -> tuple[AgentExecution, list[dict[str, Any]]]:
        with self.session_factory() as db:
            execution = db.get(AgentExecution, execution_id)
            if execution is None:
                raise ValueError("Execution not found")
            conversation = db.get(Conversation, execution.conversation_id)
            if conversation is None or conversation.user_id != execution.user_id:
                raise ValueError("Conversation unavailable")
            rows = db.scalars(
                select(Message)
                .where(Message.conversation_id == execution.conversation_id)
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(30)
            ).all()
            history = [
                {"role": row.role, "content": row.content}
                for row in reversed(rows)
                if row.role in {"user", "assistant"}
            ]
            return execution, history

    async def _execute_tool_call(
        self,
        execution: AgentExecution,
        tool_call: dict[str, Any],
        context: ToolContext,
        cancel_event: asyncio.Event,
        client_messages: list[dict[str, Any]],
    ) -> dict[str, Any]:
        function = tool_call["function"]
        tool_name = function["name"]
        registered_tool = self.registry.get(tool_name)
        activity_name = registered_tool.name if registered_tool else tool_name
        try:
            arguments = json.loads(function["arguments"] or "{}")
            if not isinstance(arguments, dict):
                raise ValueError("Tool arguments must be a JSON object")
        except (json.JSONDecodeError, ValueError):
            self._event(
                execution.id,
                "tool_start",
                {
                    "tool_call_id": tool_call["id"],
                    "tool_name": activity_name,
                    "arguments": function["arguments"],
                },
            )
            result = {"error": "The model supplied malformed tool arguments"}
            client_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call["id"],
                    "content": json.dumps(result),
                }
            )
            self._event(
                execution.id,
                "tool_result",
                {
                    "tool_call_id": tool_call["id"],
                    "tool_name": tool_name,
                    "result": result,
                },
            )
            return result
        self._event(
            execution.id,
            "tool_start",
            {
                "tool_call_id": tool_call["id"],
                "tool_name": activity_name,
                "arguments": arguments,
            },
        )
        tool = self.registry.get(tool_name)
        if tool is None:
            result = {"error": f"Tool '{tool_name}' is not registered"}
            client_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call["id"],
                    "content": json.dumps(result),
                }
            )
            self._event(
                execution.id,
                "tool_result",
                {
                    "tool_call_id": tool_call["id"],
                    "tool_name": tool_name,
                    "result": result,
                },
            )
            return result
        if tool.requires_confirmation:
            approval_id = str(uuid.uuid4())
            with self.session_factory() as db:
                db.add(
                    ApprovalRequest(
                        id=approval_id,
                        execution_id=execution.id,
                        tool_call_id=tool_call["id"],
                        tool_name=tool_name,
                        arguments=arguments,
                    )
                )
                db.commit()
            self._status(execution.id, "awaiting_approval")
            self._event(
                execution.id,
                "approval_required",
                {
                    "approval_id": approval_id,
                    "tool_name": tool.name,
                    "arguments": arguments,
                },
            )
            while not cancel_event.is_set():
                with self.session_factory() as db:
                    approval = db.get(ApprovalRequest, approval_id)
                    decision = approval.status if approval else "denied"
                if decision != "pending":
                    if decision != "approved":
                        result = {"error": "The user denied this action"}
                        self._event(
                            execution.id,
                            "tool_result",
                            {
                                "tool_call_id": tool_call["id"],
                                "tool_name": tool.name,
                                "result": result,
                            },
                        )
                        client_messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tool_call["id"],
                                "content": json.dumps(result),
                            }
                        )
                        return result
                    break
                await asyncio.sleep(0.25)
        if cancel_event.is_set():
            raise asyncio.CancelledError
        try:
            result = await self.registry.execute(tool_name, arguments, context)
        except ToolInputError as error:
            result = {"error": f"Invalid arguments: {error}"}
        except ToolUnavailableError as error:
            result = {"error": str(error)}
        except (ValueError, RuntimeError) as error:
            result = {"error": str(error)}
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning("Tool %s failed with %s", tool_name, type(error).__name__)
            result = {"error": f"Tool execution failed ({type(error).__name__})"}
        self._event(
            execution.id,
            "tool_result",
            {"tool_call_id": tool_call["id"], "tool_name": tool.name, "result": result},
        )
        client_messages.append(
            {
                "role": "tool",
                "tool_call_id": tool_call["id"],
                "content": json.dumps(result, ensure_ascii=False, default=str),
            }
        )
        return result

    async def run(self, execution_id: str, cancel_event: asyncio.Event) -> None:
        client = None
        try:
            settings = get_settings()
            if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
                raise RuntimeError(
                    "OpenAI is not configured. Set CODEX_OS_OPENAI_API_KEY to enable the assistant."
                )
            execution, history = await self._history(execution_id)
            with self.session_factory() as db:
                db.add(
                    Activity(
                        user_id=execution.user_id,
                        kind="assistant",
                        summary="Started an AI assistant execution",
                    )
                )
                db.commit()
            client = self.client_factory(
                api_key=settings.openai_api_key.get_secret_value(),
                timeout=settings.agent_timeout_seconds,
            )
            self._status(execution_id, "planning")
            async with asyncio.timeout(settings.agent_timeout_seconds):
                plan_response = await client.chat.completions.create(
                    model=settings.openai_model,
                    messages=[{"role": "system", "content": SYSTEM_PROMPT}, *history],
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": "execution_plan",
                            "strict": True,
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "title": {"type": "string"},
                                    "steps": {"type": "array", "items": {"type": "string"}},
                                },
                                "required": ["title", "steps"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    max_completion_tokens=500,
                )
                self._usage(execution_id, plan_response.usage)
                plan = ExecutionPlan.model_validate_json(plan_response.choices[0].message.content)
                if not plan.steps or len(plan.steps) > 12:
                    raise ValueError("The model returned an invalid execution plan")
                plan_items = [{"description": step} for step in plan.steps]
                self._status(execution_id, "executing", plan=plan_items)
                self._event(
                    execution_id,
                    "plan",
                    {"title": plan.title, "steps": plan_items},
                )
                client_messages = [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    *history,
                    {
                        "role": "assistant",
                        "content": "Execution plan: " + json.dumps(plan.model_dump()),
                    },
                ]
                context = ToolContext(
                    user_id=execution.user_id,
                    session_factory=self.session_factory,
                    cancellation=cancel_event,
                )
                tool_count = 0
                final_text = ""
                for _turn in range(settings.agent_max_turns):
                    if cancel_event.is_set():
                        raise asyncio.CancelledError
                    stream = await client.chat.completions.create(
                        model=settings.openai_model,
                        messages=client_messages,
                        tools=self.registry.openai_tools(),
                        tool_choice="auto",
                        stream=True,
                        stream_options={"include_usage": True},
                        max_completion_tokens=settings.agent_max_output_tokens,
                    )
                    streamed_text: list[str] = []
                    pending_tokens: list[str] = []
                    last_token_event = asyncio.get_running_loop().time()
                    calls: dict[int, dict[str, Any]] = {}
                    usage = None
                    async for chunk in stream:
                        if cancel_event.is_set():
                            raise asyncio.CancelledError
                        if chunk.usage is not None:
                            usage = chunk.usage
                        if not chunk.choices:
                            continue
                        delta = chunk.choices[0].delta
                        if delta.content:
                            streamed_text.append(delta.content)
                            pending_tokens.append(delta.content)
                            now = asyncio.get_running_loop().time()
                            if (
                                len(pending_tokens) >= TOKEN_EVENT_BATCH_SIZE
                                or now - last_token_event >= TOKEN_EVENT_INTERVAL_SECONDS
                            ):
                                self._event(
                                    execution_id,
                                    "token",
                                    {"text": "".join(pending_tokens)},
                                )
                                pending_tokens.clear()
                                last_token_event = now
                        for tool_delta in delta.tool_calls or []:
                            call = calls.setdefault(
                                tool_delta.index,
                                {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                            )
                            if tool_delta.id:
                                call["id"] += tool_delta.id
                            if tool_delta.function and tool_delta.function.name:
                                call["function"]["name"] += tool_delta.function.name
                            if tool_delta.function and tool_delta.function.arguments:
                                call["function"]["arguments"] += tool_delta.function.arguments
                    if pending_tokens:
                        self._event(
                            execution_id,
                            "token",
                            {"text": "".join(pending_tokens)},
                        )
                    self._usage(execution_id, usage)
                    turn_text = "".join(streamed_text)
                    final_text = f"{final_text}{turn_text}"
                    ordered_calls = [calls[index] for index in sorted(calls)]
                    if not ordered_calls:
                        if not final_text.strip():
                            raise RuntimeError("The AI provider returned an empty response")
                        with self.session_factory() as db:
                            db.add(
                                Message(
                                    conversation_id=execution.conversation_id,
                                    role="assistant",
                                    content=final_text,
                                )
                            )
                            db.commit()
                        self._status(execution_id, "completed")
                        self._event(execution_id, "complete", {"response": final_text})
                        return
                    client_messages.append(
                        {
                            "role": "assistant",
                            "content": turn_text or None,
                            "tool_calls": ordered_calls,
                        }
                    )
                    for tool_call in ordered_calls:
                        tool_count += 1
                        if tool_count > settings.agent_max_tool_calls:
                            raise RuntimeError("Execution stopped after reaching the tool-call limit")
                        await self._execute_tool_call(
                            execution,
                            tool_call,
                            context,
                            cancel_event,
                            client_messages,
                        )
                raise RuntimeError("Execution stopped after reaching the model-turn limit")
        except asyncio.CancelledError:
            self._status(execution_id, "cancelled")
        except TimeoutError:
            self._status(execution_id, "failed", error="Execution timed out")
            self._event(execution_id, "execution_error", {"message": "Execution timed out"})
        except (RateLimitError, APIConnectionError, APIStatusError) as error:
            if isinstance(error, RateLimitError):
                detail = "The AI provider rate limit was reached"
            elif isinstance(error, APIConnectionError):
                detail = "The AI provider could not be reached"
            else:
                detail = f"The AI provider returned HTTP {error.status_code}"
            self._status(execution_id, "failed", error=detail)
            self._event(execution_id, "execution_error", {"message": detail})
        except Exception as error:
            if isinstance(error, RuntimeError) and str(error).startswith("OpenAI is not configured"):
                detail = str(error)
            elif isinstance(error, RuntimeError) and (
                "tool-call limit" in str(error) or "model-turn limit" in str(error)
            ):
                detail = str(error)
            else:
                detail = "The assistant could not complete this execution"
            logger.error("Agent execution failed with %s", type(error).__name__)
            self._status(execution_id, "failed", error=detail)
            self._event(execution_id, "execution_error", {"message": detail})
        finally:
            if client is not None:
                await client.close()


class AgentManager:
    def __init__(self, service: AgentService) -> None:
        self.service = service
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._cancellations: dict[str, asyncio.Event] = {}

    def recover_interrupted(self) -> None:
        with self.service.session_factory() as db:
            interrupted = db.scalars(
                select(AgentExecution).where(
                    AgentExecution.status.in_(
                        ["queued", "planning", "executing", "awaiting_approval"]
                    )
                )
            ).all()
            for execution in interrupted:
                execution.status = "failed"
                execution.error = "The server restarted before this execution finished"
                execution.finished_at = datetime.now(UTC)
                approvals = db.scalars(
                    select(ApprovalRequest).where(
                        ApprovalRequest.execution_id == execution.id,
                        ApprovalRequest.status == "pending",
                    )
                ).all()
                for approval in approvals:
                    approval.status = "denied"
                    approval.decided_at = datetime.now(UTC)
                db.add(
                    ExecutionEvent(
                        execution_id=execution.id,
                        kind="status",
                        data={"status": "failed", "error": execution.error},
                    )
                )
            db.commit()

    def start(self, execution_id: str) -> None:
        if execution_id in self._tasks:
            raise ValueError(f"Execution '{execution_id}' is already running")
        cancellation = asyncio.Event()
        self._cancellations[execution_id] = cancellation
        task = asyncio.create_task(
            self.service.run(execution_id, cancellation),
            name=f"agent-execution-{execution_id}",
        )
        self._tasks[execution_id] = task
        task.add_done_callback(lambda _task: self._forget(execution_id))

    def _forget(self, execution_id: str) -> None:
        self._tasks.pop(execution_id, None)
        self._cancellations.pop(execution_id, None)

    async def cancel(self, execution_id: str) -> None:
        cancellation = self._cancellations.get(execution_id)
        task = self._tasks.get(execution_id)
        if cancellation is None or task is None or task.done():
            return
        cancellation.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for cancellation in self._cancellations.values():
            cancellation.set()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._cancellations.clear()
