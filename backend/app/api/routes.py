from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.auth import (
    COOKIE_NAME,
    create_session_token,
    get_current_user,
    hash_password,
    verify_password,
)
from backend.app.db import get_db
from backend.app.core.config import get_settings
from backend.app.models import Activity, Conversation, Message, Task, User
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
    db.commit()
    db.refresh(user)
    response.set_cookie(
        COOKIE_NAME,
        create_session_token(user.id),
        httponly=True,
        secure=get_settings().cookie_secure,
        samesite="lax",
    )
    return user


@router.post("/auth/login", response_model=UserResponse)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is inactive")
    response.set_cookie(
        COOKIE_NAME,
        create_session_token(user.id),
        httponly=True,
        secure=get_settings().cookie_secure,
        samesite="lax",
    )
    return user


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, samesite="lax")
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
