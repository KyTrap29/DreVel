# Contributing to DreVel

Thank you for your interest in contributing to **DreVel (Dream traVel)**!

## Development Setup

```bash
git clone https://github.com/KyTrap29/DreVel.git
cd DreVel

# Using uv (recommended)
uv venv -p 3.12
source .venv/bin/activate   # Windows: .venv\Scripts\activate
uv pip install -e ".[dev,web,gcal]"

# Or standard pip
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,web,gcal]"
```

## Running Tests

```bash
pytest -q
```

All tests must run **100% offline** using mocked HTTP transports (`httpx.MockTransport`) and temporary SQLite/ICS files — never require live API keys in CI.

## Guidelines

1. **Preserve the Privacy Boundary:** Never expose calendar event titles, locations, or descriptions outside `CalendarGuardianAgent` or into LLM prompts.
2. **Never commit secrets:** Personal keys belong in `~/.config/drevel/.env` (`%APPDATA%\DreVel\.env` on Windows), never in tracked files.
3. **Keep core dependency-light:** FastAPI/Uvicorn belong in the optional `[web]` extra and Google OAuth libraries in `[gcal]`.
4. **Type hints & strict Pydantic contracts:** Use `from __future__ import annotations`, `Decimal` for monetary math, and `ConfigDict(extra="forbid")` on contract schemas.
5. **Cross-platform support:** Use `pathlib.Path` and guard POSIX-only calls (like `os.chmod`) so Linux, macOS, and Windows all pass CI.
