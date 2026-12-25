import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import jwt
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.auth import (
    COOKIE_NAME,
    CSRF_COOKIE_NAME,
    DUMMY_PASSWORD_HASH,
    create_session_token,
    get_current_user,
    hash_password,
    is_login_limited,
    record_login_attempt,
    verify_password,
)
from backend.app.core.config import get_settings
from backend.app.db import SessionLocal, get_db
from backend.app.models import (
    Activity,
    AgentExecution,
    ApprovalRequest,
    Conversation,
    ExecutionEvent,
    Message,
    Task,
    User,
    UserSession,
)
from backend.app.schemas import (
    ApprovalDecision,
    ConversationCreate,
    ConversationResponse,
    ExecutionCreate,
    ExecutionResponse,
    LoginRequest,
    MessageCreate,
    MessageResponse,
    TaskCreate,
    TaskResponse,
    UserCreate,
    UserResponse,
)

router = APIRouter()


def _set_session_cookies(response: Response, token: str) -> None:
    settings = get_settings()
    secure = settings.secure_cookies
    max_age = settings.jwt_expire_minutes * 60
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite="strict",
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE_NAME,
        secrets.token_urlsafe(32),
        max_age=max_age,
        httponly=False,
        secure=secure,
        samesite="strict",
        path="/",
    )


@router.post("/auth/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(payload: UserCreate, response: Response, db: Session = Depends(get_db)):
    existing = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered")
    user = User(
        email=str(payload.email).lower(),
        password_hash=hash_password(payload.password),
        display_name=payload.display_name,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered")
    db.refresh(user)
    _set_session_cookies(response, create_session_token(user.id, db))
    return user


@router.post("/auth/login", response_model=UserResponse)
def login(
    payload: LoginRequest,
    response: Response,
    request: Request,
    db: Session = Depends(get_db),
):
    client_host = request.client.host if request.client else "unknown"
    email = str(payload.email).lower()
    if is_login_limited(db, client_host, email):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many login attempts")
    user = db.scalar(select(User).where(User.email == email))
    password_matches = verify_password(
        payload.password,
        user.password_hash if user is not None else DUMMY_PASSWORD_HASH,
    )
    succeeded = user is not None and password_matches and user.is_active
    record_login_attempt(db, client_host, email, succeeded)
    if user is None or not password_matches:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is inactive")
    _set_session_cookies(response, create_session_token(user.id, db))
    return user


@router.post("/auth/logout")
def logout(
    response: Response,
    codex_session: str | None = Cookie(default=None, alias=COOKIE_NAME),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if codex_session:
        try:
            token_payload = jwt.decode(
                codex_session,
                get_settings().signing_secret,
                algorithms=["HS256"],
            )
            session_id = token_payload.get("jti")
            session_record = db.get(UserSession, session_id)
            if session_record is not None and session_record.user_id == user.id:
                session_record.revoked_at = datetime.now(UTC)
                db.commit()
        except jwt.PyJWTError:
            db.rollback()
    response.delete_cookie(COOKIE_NAME, samesite="strict", path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, samesite="strict", path="/")
    return {"success": True}


@router.get("/auth/me", response_model=UserResponse)
def me(user: User = Depends(get_current_user)):
    return user


@router.get("/dashboard")
def dashboard(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    active_tasks = db.scalar(
        select(func.count(Task.id)).where(
            Task.user_id == user.id,
            Task.status != "completed",
        )
    ) or 0
    recent_activity = db.scalars(
        select(Activity).where(Activity.user_id == user.id).order_by(Activity.created_at.desc()).limit(5)
    ).all()
    upcoming = db.scalars(
        select(Task).where(Task.user_id == user.id, Task.status != "completed").order_by(Task.created_at).limit(5)
    ).all()
    conversations = db.scalar(select(func.count(Conversation.id)).where(Conversation.user_id == user.id)) or 0
    return {
        "display_name": user.display_name or user.email.split("@")[0],
        "active_tasks": active_tasks,
        "conversation_count": conversations,
        "recent_activity": [
            {"id": item.id, "kind": item.kind, "summary": item.summary, "created_at": item.created_at}
            for item in recent_activity
        ],
        "upcoming_tasks": [
            {"id": item.id, "title": item.title, "status": item.status, "created_at": item.created_at}
            for item in upcoming
        ],
    }


@router.get("/conversations", response_model=list[ConversationResponse])
def list_conversations(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.scalars(
        select(Conversation).where(Conversation.user_id == user.id).order_by(Conversation.updated_at.desc())
    ).all()


@router.post("/conversations", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED)
def create_conversation(
    payload: ConversationCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conversation = Conversation(user_id=user.id, title=payload.title)
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return conversation


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageResponse])
def get_messages(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conversation = db.scalar(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id)
    )
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return db.scalars(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
    ).all()


@router.post("/conversations/{conversation_id}/messages", response_model=list[MessageResponse])
def add_message(
    conversation_id: str,
    payload: MessageCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conversation = db.scalar(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id)
    )
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    db.add(Message(conversation_id=conversation.id, role="user", content=payload.content))
    conversation.updated_at = datetime.now(UTC)
    db.add(Activity(
        user_id=user.id,
        kind="conversation",
        summary="Added a message to a conversation",
    ))
    db.commit()
    return db.scalars(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
    ).all()


@router.get("/tasks", response_model=list[TaskResponse])
def list_tasks(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.scalars(
        select(Task).where(Task.user_id == user.id).order_by(Task.created_at.desc())
    ).all()


@router.post("/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(
    payload: TaskCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    task = Task(user_id=user.id, title=payload.title)
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


@router.post(
    "/conversations/{conversation_id}/executions",
    response_model=ExecutionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_execution(
    conversation_id: str,
    payload: ExecutionCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conversation = db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user.id,
        )
    )
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    active_runs = db.scalar(
        select(func.count(AgentExecution.id)).where(
            AgentExecution.user_id == user.id,
            AgentExecution.status.in_(
                ["queued", "planning", "executing", "awaiting_approval"]
            ),
        )
    ) or 0
    if active_runs >= 2:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="This account already has two active assistant executions",
        )
    execution = AgentExecution(
        user_id=user.id,
        conversation_id=conversation.id,
        prompt=payload.prompt,
        status="queued",
    )
    db.add(execution)
    db.add(Message(conversation_id=conversation.id, role="user", content=payload.prompt))
    if conversation.title == "New conversation":
        conversation.title = payload.prompt[:80]
    conversation.updated_at = datetime.now(UTC)
    db.flush()
    db.add(
        ExecutionEvent(
            execution_id=execution.id,
            kind="status",
            data={"status": "queued"},
        )
    )
    db.commit()
    db.refresh(execution)
    request.app.state.agent_manager.start(execution.id)
    return execution


def _owned_execution(db: Session, execution_id: str, user_id: str) -> AgentExecution:
    execution = db.scalar(
        select(AgentExecution).where(
            AgentExecution.id == execution_id,
            AgentExecution.user_id == user_id,
        )
    )
    if execution is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution not found")
    return execution


@router.get("/executions/{execution_id}", response_model=ExecutionResponse)
def get_execution(
    execution_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _owned_execution(db, execution_id, user.id)


@router.get(
    "/conversations/{conversation_id}/executions",
    response_model=list[ExecutionResponse],
)
def list_executions(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conversation = db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user.id,
        )
    )
    if conversation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return db.scalars(
        select(AgentExecution)
        .where(AgentExecution.conversation_id == conversation.id)
        .order_by(AgentExecution.created_at.desc())
        .limit(25)
    ).all()


@router.get("/executions/{execution_id}/events")
async def execution_events(
    execution_id: str,
    request: Request,
    after: int = 0,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _owned_execution(db, execution_id, user.id)
    if after == 0:
        try:
            after = int(request.headers.get("last-event-id", "0"))
        except ValueError:
            after = 0

    async def stream() -> AsyncIterator[str]:
        cursor = max(after, 0)
        last_heartbeat = asyncio.get_running_loop().time()
        while not await request.is_disconnected():
            with SessionLocal() as event_db:
                events = event_db.scalars(
                    select(ExecutionEvent)
                    .where(
                        ExecutionEvent.execution_id == execution_id,
                        ExecutionEvent.id > cursor,
                    )
                    .order_by(ExecutionEvent.id)
                    .limit(100)
                ).all()
                execution = event_db.get(AgentExecution, execution_id)
                current_status = execution.status if execution else "failed"
            for event in events:
                cursor = event.id
                yield (
                    f"id: {event.id}\nevent: {event.kind}\ndata: "
                    f"{json.dumps(event.data, ensure_ascii=False, default=str)}\n\n"
                )
            if current_status in {"completed", "failed", "cancelled"} and not events:
                break
            now = asyncio.get_running_loop().time()
            if now - last_heartbeat >= 15:
                yield ": keep-alive\n\n"
                last_heartbeat = now
            await asyncio.sleep(0.35)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/executions/{execution_id}/cancel", response_model=ExecutionResponse)
async def cancel_execution(
    execution_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    execution = _owned_execution(db, execution_id, user.id)
    if execution.status in {"completed", "failed", "cancelled"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Execution is already finished")
    await request.app.state.agent_manager.cancel(execution_id)
    db.refresh(execution)
    return execution


@router.post("/executions/{execution_id}/approvals/{approval_id}")
def decide_approval(
    execution_id: str,
    approval_id: str,
    payload: ApprovalDecision,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    execution = _owned_execution(db, execution_id, user.id)
    if execution.status != "awaiting_approval":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Execution is not awaiting approval")
    approval = db.scalar(
        select(ApprovalRequest).where(
            ApprovalRequest.id == approval_id,
            ApprovalRequest.execution_id == execution.id,
            ApprovalRequest.status == "pending",
        )
    )
    if approval is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    approval.status = payload.decision
    approval.decided_at = datetime.now(UTC)
    db.add(
        ExecutionEvent(
            execution_id=execution.id,
            kind="approval_decided",
            data={"approval_id": approval.id, "decision": payload.decision},
        )
    )
    db.commit()
    return {"id": approval.id, "status": approval.status}
