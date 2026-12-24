# Codex OS Phase 1 Manual Testing

Run all commands from the repository root:

```powershell
cd "C:\Users\Hp Elitebook 1030 G7\Documents\Codex OS"
```

## 1. Windows setup

1. Install Python 3.12 or later for Windows.
2. Confirm the Python launcher is available:

   ```powershell
   py --version
   ```

3. Create the project virtual environment:

   ```powershell
   py -m venv .venv
   ```

4. Use the virtual environment directly if PowerShell activation is blocked:

   ```powershell
   .\.venv\Scripts\python.exe --version
   ```

   Activation is optional. All commands below that use `python` may instead use
   `.\.venv\Scripts\python.exe`.

## 2. Install dependencies

Install the application and development dependencies in editable mode:

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Optional dependency consistency check:

```powershell
uv pip check --python .venv\Scripts\python.exe
```

The project configuration installs PySide6, Pydantic, pydantic-settings,
SQLAlchemy, and pytest.

## 3. Launch the application

```powershell
.\.venv\Scripts\python.exe -m codex_os
```

Expected result:

- A window titled **Codex OS** opens.
- The window uses a dark graphite theme and has a minimum size of 760 x 520.
- The initial page shows **Your workspace, ready.**, the local-data statement,
  and cards for the local database and application log.
- Closing the window exits the process without an error.

The console entry-point command is also registered as `codex-os` after an
editable install:

```powershell
.\.venv\Scripts\codex-os.exe
```

## 4. Run automated tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Expected output is `5 passed` (with pytest timing displayed separately).
The suite currently verifies:

| Test | Expected result |
| --- | --- |
| Settings derive local paths | Database and log paths are derived inside the configured data directory. |
| Environment settings | `CODEX_OS_DATA_DIR` and `CODEX_OS_LOG_LEVEL` are read by Pydantic. |
| Windows default environment | `LOCALAPPDATA\CodexOS` is used when `CODEX_OS_DATA_DIR` is not set. |
| SQLite persistence | A database is created in a path containing spaces, a setting is saved, the engine is reopened, and the setting is read back. |
| Application lifecycle | The offscreen Qt window starts, creates the SQLite database and log file, logs startup and exit, and shuts down with code 0. |

Optional syntax and dependency checks:

```powershell
.\.venv\Scripts\python.exe -m compileall -q src tests
uv pip check --python .venv\Scripts\python.exe
```

## 5. Locate SQLite and logging output

With no custom data directory, the default is:

```text
%LOCALAPPDATA%\CodexOS\
```

- SQLite database: `%LOCALAPPDATA%\CodexOS\codex-os.sqlite3`
- Log file: `%LOCALAPPDATA%\CodexOS\logs\codex-os.log`

Open both locations in PowerShell:

```powershell
explorer "$env:LOCALAPPDATA\CodexOS"
```

Read the log:

```powershell
Get-Content "$env:LOCALAPPDATA\CodexOS\logs\codex-os.log" -Tail 50
```

Expected log entries include startup and exit messages:

```text
Starting Codex OS
Codex OS exited with code 0
```

The log file is created and written by `configure_logging()` in
`src/codex_os/logging_config.py`.

## 6. Test custom environment variables

Close the application before changing a custom data location.

Set variables for the current PowerShell session:

```powershell
$env:CODEX_OS_DATA_DIR = "C:\Users\$env:USERNAME\Documents\CodexOS Test"
$env:CODEX_OS_LOG_LEVEL = "DEBUG"
.\.venv\Scripts\python.exe -m codex_os
```

Expected result:

- The database appears at
  `C:\Users\<Windows user>\Documents\CodexOS Test\codex-os.sqlite3`.
- The log appears at
  `C:\Users\<Windows user>\Documents\CodexOS Test\logs\codex-os.log`.
- The log level is `DEBUG`.
- The two status cards show those custom paths.

Clear the variables to restore defaults:

```powershell
Remove-Item Env:CODEX_OS_DATA_DIR
Remove-Item Env:CODEX_OS_LOG_LEVEL
```

To test the default Windows location while no custom directory is set:

```powershell
Remove-Item Env:CODEX_OS_DATA_DIR -ErrorAction SilentlyContinue
$env:LOCALAPPDATA
.\.venv\Scripts\python.exe -m codex_os
```

Close the application and confirm
`$env:LOCALAPPDATA\CodexOS\codex-os.sqlite3` exists.

## 7. Expected overall results

Phase 1 passes manual verification when:

1. The editable installation completes without dependency conflicts.
2. The application window opens and closes normally.
3. The default or custom SQLite database is created.
4. Reopening the database does not prevent startup or corrupt existing storage.
5. The log file is created and contains startup and exit events.
6. `CODEX_OS_DATA_DIR`, `CODEX_OS_LOG_LEVEL`, and `LOCALAPPDATA` behave as
   documented above.
7. `pytest -q` reports 5 passed tests.

## 8. Common errors and solutions

| Error | Solution |
| --- | --- |
| `py is not recognized` | Install Python 3.12+ from python.org or the Microsoft Store, or use an installed interpreter directly with `.venv\Scripts\python.exe`. |
| `python` opens the Microsoft Store | Use the virtual environment executable explicitly: `.\.venv\Scripts\python.exe`. |
| PowerShell does not allow virtual-environment activation | Activation is not required. Run `.venv\Scripts\python.exe` directly. |
| `ModuleNotFoundError: No module named codex_os` | Run from the repository root and install editable dependencies with `python -m pip install -e ".[dev]"`. |
| `No module named pytest` | Install development dependencies with `python -m pip install -e ".[dev]"`. |
| `qt.qpa.plugin: could not load the xcb-cursor library` | This Linux-only message is not expected on Windows. Ensure the Windows virtual environment and PowerShell are used. |
| Database or log file is locked | Close other Codex OS instances, wait for shutdown, and retry. The file is a regular SQLite database or text log. |
| Invalid `CODEX_OS_LOG_LEVEL` | Use `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. |
| Custom environment variable has no effect | Start a new application process after setting the variable in the same PowerShell session. Check `Get-ChildItem Env:CODEX_OS_*`. |
| Installation reports incompatible or missing dependencies | Run `python -m pip install --upgrade pip`, then reinstall `python -m pip install -e ".[dev]"`. |
