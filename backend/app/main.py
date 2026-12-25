import hmac
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.app.agent import AgentManager, AgentService
from backend.app.api.routes import router
from backend.app.auth import COOKIE_NAME, CSRF_COOKIE_NAME
from backend.app.core.config import get_settings
from backend.app.db import SessionLocal, engine

settings = get_settings()


@asynccontextmanager
async def lifespan(application: FastAPI):
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    application.state.agent_manager.recover_interrupted()
    try:
        yield
    finally:
        await application.state.agent_manager.shutdown()


app = FastAPI(
    title="Codex OS API",
    version="0.1.0",
    lifespan=lifespan,
)
app.state.agent_manager = AgentManager(AgentService(SessionLocal))
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)
app.include_router(router, prefix="/api")


@app.middleware("http")
async def protect_cookie_authenticated_requests(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin and origin not in settings.cors_origin_list:
            return JSONResponse(status_code=403, content={"detail": "Origin not allowed"})
        if settings.environment == "production" and not origin:
            return JSONResponse(status_code=403, content={"detail": "Origin header required"})
        if request.cookies.get(COOKIE_NAME) and request.url.path not in {
            "/api/auth/login",
            "/api/auth/register",
        }:
            cookie_token = request.cookies.get(CSRF_COOKIE_NAME, "")
            header_token = request.headers.get("x-csrf-token", "")
            if not cookie_token or not hmac.compare_digest(cookie_token, header_token):
                return JSONResponse(status_code=403, content={"detail": "CSRF validation failed"})
    return await call_next(request)


@app.get("/health")
def health():
    return {"status": "ok"}
