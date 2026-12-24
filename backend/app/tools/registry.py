from collections.abc import Callable
from typing import Any, Generic, TypeVar

from pydantic import BaseModel

InputModel = TypeVar("InputModel", bound=BaseModel)


class ToolDefinition(BaseModel, Generic[InputModel]):
    name: str
    description: str
    input_schema: type[InputModel]
    execution_function: Callable[[InputModel], dict[str, Any]] | None = None
    requires_confirmation: bool = False

    model_config = {"arbitrary_types_allowed": True}

    def openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema.model_json_schema(),
            },
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition[Any]] = {}

    def register(self, tool: ToolDefinition[Any]) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool '{tool.name}' is already registered")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition[Any] | None:
        return self._tools.get(name)

    def list_tools(self) -> list[ToolDefinition[Any]]:
        return list(self._tools.values())

    def openai_tools(self) -> list[dict[str, Any]]:
        return [tool.openai_schema() for tool in self._tools.values()]
