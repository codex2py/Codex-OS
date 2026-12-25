import secrets
from datetime import UTC, datetime

import jwt
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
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
from backend.app.db import get_db
from backend.app.models import Activity, Conversation, Message, Task, User, UserSession
from backend.app.schemas import (
    ConversationCreate,
    ConversationResponse,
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
    db.add(Message(
        conversation_id=conversation.id,
        role="assistant",
        content="The AI execution provider is not configured yet. Your message was saved.",
    ))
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
