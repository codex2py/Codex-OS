import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session, sessionmaker

InputModel = TypeVar("InputModel", bound=BaseModel)


@dataclass
class ToolContext:
    user_id: str
    session_factory: sessionmaker[Session]
    cancellation: asyncio.Event


class ToolInputError(ValueError):
    pass


class ToolUnavailableError(RuntimeError):
    pass


class ToolDefinition(BaseModel, Generic[InputModel]):
    name: str
    description: str
    input_schema: type[InputModel]
    execution_function: Callable[
        [InputModel, ToolContext],
        Awaitable[dict[str, Any]],
    ] | None = None
    requires_confirmation: bool = False

    model_config = {"arbitrary_types_allowed": True}

    def openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name.replace(".", "_"),
                "description": self.description,
                "parameters": self.input_schema.model_json_schema(),
            },
        }

    async def execute(self, arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        if self.execution_function is None:
            raise ToolUnavailableError(f"Tool '{self.name}' has no execution function")
        try:
            payload = self.input_schema.model_validate(arguments)
        except ValidationError as error:
            raise ToolInputError(error.json()) from error
        if context.cancellation.is_set():
            raise asyncio.CancelledError
        return await self.execution_function(payload, context)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition[Any]] = {}
        self._aliases: dict[str, str] = {}

    def register(self, tool: ToolDefinition[Any]) -> None:
        alias = tool.name.replace(".", "_")
        if tool.name in self._tools or alias in self._aliases or alias in self._tools:
            raise ValueError(f"Tool '{tool.name}' is already registered")
        self._tools[tool.name] = tool
        self._aliases[alias] = tool.name

    def get(self, name: str) -> ToolDefinition[Any] | None:
        return self._tools.get(name) or self._tools.get(self._aliases.get(name, ""))

    def list_tools(self) -> list[ToolDefinition[Any]]:
        return list(self._tools.values())

    def openai_tools(self) -> list[dict[str, Any]]:
        return [tool.openai_schema() for tool in self._tools.values()]

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> dict[str, Any]:
        tool = self.get(name)
        if tool is None:
            raise ToolUnavailableError(f"Tool '{name}' is not registered")
        return await tool.execute(arguments, context)
