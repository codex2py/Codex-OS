# Codex OS

Codex OS is a multi-platform personal AI operations platform. The primary
product is a responsive web application backed by FastAPI and a shared account
database.

## Current implementation

- React, TypeScript, Vite and plain CSS frontend.
- FastAPI backend with account registration, login, logout and session APIs.
- SQLAlchemy models with SQLite development support and PostgreSQL-ready configuration.
- Account-owned conversations, messages, tasks and activity.
- Responsive Overview and AI Assistant workspaces.
- PWA manifest and service-worker shell.
- Minimal Tauri 2 configuration for a future shared Windows shell.
- Hosted tool-registry infrastructure for future central AI agent execution.

The assistant UI stores real account messages. It does not claim live AI
reasoning or tool execution until an AI provider and central agent are implemented.
Gmail, browser research, job, funding and social integrations are not implemented.

## Requirements

- Windows 10 or later for Tauri packaging.
- Python 3.12 or later.
- Node.js 20 or later.
- Rust and the Tauri prerequisites only for desktop packaging.

## Python setup

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Copy `.env.example` to `.env` for local development. The default local database
is SQLite. Production requires PostgreSQL, `CODEX_OS_ENVIRONMENT=production`, a
random `CODEX_OS_JWT_SECRET` of at least 32 characters, and
`CODEX_OS_COOKIE_SECURE=true`. Set `CODEX_OS_CORS_ORIGINS` to the deployed
HTTPS frontend origin(s). Never commit `.env`. Development uses an ephemeral
signing secret, so sessions are invalidated when the backend restarts.

Initialize or update the database schema after setup and whenever migrations
change:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

The API checks database connectivity at startup but does not create or modify
tables automatically.

## Run backend

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000
```

Health endpoint:

```text
http://127.0.0.1:8000/health
```

API documentation:

```text
http://127.0.0.1:8000/docs
```

## Run frontend

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check .
cd frontend
npm test
npm run build
npm audit
```

## Tauri desktop

The Tauri 2 configuration and Rust launcher exist in `src-tauri/`, but Rust is
not required for web development. Desktop packaging is not complete until Rust
and platform prerequisites are installed and `npm run tauri build` is verified
on Windows.

## Repository structure

- `backend/`: FastAPI application, account models and hosted APIs.
- `frontend/`: shared React web/PWA application.
- `src-tauri/`: Tauri 2 Windows shell configuration.
- `MIGRATION_PLAN.md`: legacy removal and implementation status.
