# Codex OS

Codex OS is a local-first Windows desktop assistant. This initial foundation
provides the native application shell, validated configuration, local SQLite
storage, and file-based application logging.

## Requirements

- Windows 10 or later
- Python 3.12 or later

## Setup

From the project directory, create and activate a virtual environment, then
install the application and its test dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

If PowerShell blocks script activation, run the environment's Python directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m codex_os
```

## Run

```powershell
python -m codex_os
```

The application stores its database and logs under `%LOCALAPPDATA%\CodexOS`
by default. Set `CODEX_OS_DATA_DIR` to choose another data directory and
`CODEX_OS_LOG_LEVEL` to set the logging level.

Run the foundation tests with:

```powershell
python -m pytest
```

