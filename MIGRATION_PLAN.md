# Codex OS Migration Status

## Legacy removal

The primary application no longer contains the PySide6 main window,
`codex_os.app` entry point, local desktop automation tools, Qt UI, or tests that
only validate the removed Windows desktop application.

The old package has been replaced by the hosted backend and shared React frontend.
Local desktop automation must remain an optional companion in future work.

## Reused concepts

The hosted tool registry adapts the reusable Pydantic schema and tool-discovery
patterns from the legacy engine. Permission and execution-result concepts remain
design requirements for future hosted tools.

## Current architecture

- React/TypeScript/Vite/PWA frontend.
- FastAPI/Pydantic/SQLAlchemy backend.
- SQLite for local development.
- PostgreSQL for production.
- Tauri 2 configuration for the same frontend.
- Account-owned data models.

## Not implemented

- OpenAI central agent and streaming execution.
- Gmail OAuth and email operations.
- Browser automation and research.
- Job and funding discovery.
- Social publishing integrations.
- Scheduling and background workers.
- CV/profile document management.
- Production deployment and managed PostgreSQL setup.

These features must not be presented as working until implementation and tests
confirm them.
