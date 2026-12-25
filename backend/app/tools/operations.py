import asyncio
import ipaddress
import socket
from typing import Literal
from urllib.parse import urlsplit

import httpx
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select

from backend.app.core.config import get_settings
from backend.app.models import Task
from backend.app.tools.registry import (
    ToolContext,
    ToolDefinition,
    ToolRegistry,
    ToolUnavailableError,
)


class TaskCreateInput(BaseModel):
    model_config = {"extra": "forbid"}
    title: str = Field(min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        title = value.strip()
        if not title:
            raise ValueError("Title must not be blank")
        return title


class TaskListInput(BaseModel):
    model_config = {"extra": "forbid"}
    status: Literal["pending", "in_progress", "completed", "cancelled"] | None = None
    limit: int = Field(default=50, ge=1, le=100)


class TaskUpdateInput(BaseModel):
    model_config = {"extra": "forbid"}
    task_id: str
    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal["pending", "in_progress", "cancelled"] | None = None

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        title = value.strip()
        if not title:
            raise ValueError("Title must not be blank")
        return title

    @model_validator(mode="after")
    def require_change(self) -> "TaskUpdateInput":
        if self.title is None and self.status is None:
            raise ValueError("At least one of title or status is required")
        return self


class TaskCompleteInput(BaseModel):
    model_config = {"extra": "forbid"}
    task_id: str


class BrowserSearchInput(BaseModel):
    model_config = {"extra": "forbid"}
    query: str = Field(min_length=2, max_length=500)
    limit: int = Field(default=5, ge=1, le=10)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        query = value.strip()
        if len(query) < 2:
            raise ValueError("Search query must contain at least two non-whitespace characters")
        return query


class BrowserURLInput(BaseModel):
    model_config = {"extra": "forbid"}
    url: str = Field(min_length=8, max_length=2048)


def _task_data(task: Task) -> dict:
    return {
        "id": task.id,
        "title": task.title,
        "status": task.status,
        "created_at": task.created_at.isoformat(),
        "updated_at": task.updated_at.isoformat(),
    }


async def create_task(payload: TaskCreateInput, context: ToolContext) -> dict:
    with context.session_factory() as db:
        task = Task(user_id=context.user_id, title=payload.title)
        db.add(task)
        db.commit()
        db.refresh(task)
        return _task_data(task)


async def list_tasks(payload: TaskListInput, context: ToolContext) -> dict:
    with context.session_factory() as db:
        query = select(Task).where(Task.user_id == context.user_id)
        if payload.status is not None:
            query = query.where(Task.status == payload.status)
        tasks = db.scalars(query.order_by(Task.created_at.desc()).limit(payload.limit)).all()
        return {"tasks": [_task_data(task) for task in tasks]}


async def update_task(payload: TaskUpdateInput, context: ToolContext) -> dict:
    with context.session_factory() as db:
        task = db.scalar(
            select(Task).where(Task.id == payload.task_id, Task.user_id == context.user_id)
        )
        if task is None:
            return {"error": "Task not found"}
        if payload.title is not None:
            task.title = payload.title
        if payload.status is not None:
            task.status = payload.status
        db.commit()
        db.refresh(task)
        return _task_data(task)


async def complete_task(payload: TaskCompleteInput, context: ToolContext) -> dict:
    with context.session_factory() as db:
        task = db.scalar(
            select(Task).where(Task.id == payload.task_id, Task.user_id == context.user_id)
        )
        if task is None:
            return {"error": "Task not found"}
        task.status = "completed"
        db.commit()
        db.refresh(task)
        return _task_data(task)


async def browser_search(payload: BrowserSearchInput, context: ToolContext) -> dict:
    settings = get_settings()
    if settings.tavily_api_key is None or not settings.tavily_api_key.get_secret_value():
        raise ToolUnavailableError(
            "browser.search is not configured: set CODEX_OS_TAVILY_API_KEY to enable web search"
        )
    if context.cancellation.is_set():
        raise asyncio.CancelledError
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": settings.tavily_api_key.get_secret_value(),
                    "query": payload.query,
                    "max_results": payload.limit,
                    "search_depth": "basic",
                },
            )
            response.raise_for_status()
    except httpx.TimeoutException as error:
        raise RuntimeError("Search provider timed out") from error
    except httpx.HTTPStatusError as error:
        raise RuntimeError(f"Search provider returned HTTP {error.response.status_code}") from error
    except httpx.RequestError as error:
        raise RuntimeError("Search provider could not be reached") from error
    data = response.json()
    results = [
        {
            "title": result.get("title", ""),
            "url": result.get("url", ""),
            "snippet": result.get("content", ""),
        }
        for result in data.get("results", [])[: payload.limit]
    ]
    return {"query": payload.query, "results": results}


async def _validate_public_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only public HTTP and HTTPS URLs are allowed")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing credentials are not allowed")
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost"):
        raise ValueError("Private and local network addresses are not allowed")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError("Private and local network addresses are not allowed")
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("The requested URL has an invalid port") from error
    if port not in {None, 80, 443}:
        raise ValueError("Only standard HTTP and HTTPS ports are allowed")
    if address is not None:
        addresses = {address}
    else:
        try:
            records = await asyncio.wait_for(
                asyncio.to_thread(socket.getaddrinfo, host, None, type=socket.SOCK_STREAM),
                timeout=4,
            )
        except (OSError, TimeoutError) as error:
            raise ValueError("The requested host could not be resolved") from error
        addresses = {ipaddress.ip_address(record[4][0]) for record in records}
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Private and local network addresses are not allowed")
    return url


async def _extract_page(payload: BrowserURLInput, context: ToolContext) -> dict:
    url = await _validate_public_url(payload.url)
    if context.cancellation.is_set():
        raise asyncio.CancelledError
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            try:
                page = await browser.new_page()

                async def guard_request(route) -> None:
                    try:
                        await _validate_public_url(route.request.url)
                    except ValueError:
                        await route.abort("blockedbyclient")
                    else:
                        await route.continue_()

                await page.route("**/*", guard_request)
                await page.goto(url, wait_until="domcontentloaded", timeout=20000)
                title = await page.title()
                text = await page.locator("body").inner_text(timeout=10000)
                return {
                    "url": page.url,
                    "title": title[:500],
                    "text": text[:12000],
                    "truncated": len(text) > 12000,
                }
            finally:
                await browser.close()
    except PlaywrightError as error:
        raise RuntimeError("Browser navigation or extraction failed") from error


async def browser_open(payload: BrowserURLInput, context: ToolContext) -> dict:
    return await _extract_page(payload, context)


async def browser_extract(payload: BrowserURLInput, context: ToolContext) -> dict:
    return await _extract_page(payload, context)


def create_tool_registry() -> ToolRegistry:
    registry = ToolRegistry()
    definitions = [
        ("tasks.create", "Create a task in the current user's task list.", TaskCreateInput, create_task),
        ("tasks.list", "List tasks belonging to the current user.", TaskListInput, list_tasks),
        ("tasks.update", "Update a task owned by the current user.", TaskUpdateInput, update_task),
        ("tasks.complete", "Mark a task owned by the current user complete.", TaskCompleteInput, complete_task),
        ("browser.search", "Search the public web using the configured Tavily provider.", BrowserSearchInput, browser_search),
        ("browser.open", "Open a public web page and return its visible text.", BrowserURLInput, browser_open),
        ("browser.extract", "Extract the title and visible text from a public web page.", BrowserURLInput, browser_extract),
    ]
    for name, description, input_schema, function in definitions:
        registry.register(
            ToolDefinition(
                name=name,
                description=description,
                input_schema=input_schema,
                execution_function=function,
            )
        )
    return registry
