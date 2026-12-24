from pydantic import BaseModel

from backend.app.tools.registry import ToolDefinition, ToolRegistry


class ExampleInput(BaseModel):
    value: str


def test_hosted_registry_discovers_validated_schema():
    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="example.inspect",
            description="Inspect a value.",
            input_schema=ExampleInput,
        )
    )

    tool = registry.get("example.inspect")

    assert tool is not None
    assert registry.openai_tools()[0]["function"]["name"] == "example.inspect"
    assert "value" in registry.openai_tools()[0]["function"]["parameters"]["properties"]


def test_duplicate_tool_names_are_rejected():
    registry = ToolRegistry()
    tool = ToolDefinition(
        name="example.inspect",
        description="Inspect a value.",
        input_schema=ExampleInput,
    )
    registry.register(tool)

    try:
        registry.register(tool)
        assert False, "Duplicate registration should fail"
    except ValueError as error:
        assert "already registered" in str(error)
