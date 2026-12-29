from __future__ import annotations

import os
import re
from pathlib import Path

_DEFAULT_GCAL_CREDS_REL = Path("data/runtime/google_credentials.json")
_DEFAULT_GCAL_TOKEN_REL = Path("data/runtime/google_token.json")

_URL_SECRET_PARAM_RE = re.compile(
    r"([?&](?:api_key|key|token|access_token|secret)=)[^&\s'\"]+",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
_SECRET_ENV_NAMES: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "SERPAPI_API_KEY",
    "GOOGLE_PLACES_API_KEY",
)


def get_user_config_dir() -> Path:
    """Vráti lokálny používateľský priečinok mimo repozitára (Linux/macOS/Windows).

    - Ak je nastavená premenná `DREVEL_HOME`, použije sa táto cesta.
    - Windows: `%APPDATA%\\DreVel`
    - Linux / macOS: `$XDG_CONFIG_HOME/drevel` alebo `~/.config/drevel`
    """
    override = os.environ.get("DREVEL_HOME")
    if override and override.strip():
        return Path(override.strip()).expanduser()

    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
        return base / "DreVel"

    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
    return base / "drevel"


def ensure_private_dir(path: Path) -> Path:
    """Vytvorí priečinok a na POSIX systémoch nastaví práva 0700 (len vlastník)."""
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def set_private_file_permissions(path: Path) -> None:
    """Na POSIX systémoch nastaví práva súboru na 0600 (čítanie/zápis len pre vlastníka)."""
    if os.name == "posix" and path.exists():
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def default_user_env_path() -> Path:
    return get_user_config_dir() / ".env"


def default_user_toml_path() -> Path:
    return get_user_config_dir() / "user.toml"


def resolve_env_read_paths(explicit_env: str | Path | None = None) -> list[Path]:
    """Vráti poradie `.env` súborov na čítanie (používateľský profil má prioritu, lokálny `.env` je fallback)."""
    if explicit_env is not None:
        return [Path(explicit_env)]
    return [default_user_env_path(), Path(".env")]


def resolve_env_write_path(explicit_env: str | Path | None = None) -> Path:
    """Vráti cieľový `.env` súbor pre zápis (predvolene používateľský profil OS mimo repozitára)."""
    if explicit_env is not None:
        return Path(explicit_env)
    ensure_private_dir(get_user_config_dir())
    return default_user_env_path()


def resolve_google_oauth_read_paths(
    cfg_creds: Path,
    cfg_token: Path,
) -> tuple[Path, Path]:
    """Pre predvolené cesty preferuje používateľský profil OS s fallbackom na lokálne `data/runtime/`."""
    creds = Path(cfg_creds)
    token = Path(cfg_token)
    user_dir = get_user_config_dir()

    if creds == _DEFAULT_GCAL_CREDS_REL:
        user_creds = user_dir / "google_credentials.json"
        if user_creds.exists() or not creds.exists():
            creds = user_creds

    if token == _DEFAULT_GCAL_TOKEN_REL:
        user_token = user_dir / "google_token.json"
        if user_token.exists() or not token.exists():
            token = user_token

    return creds, token


def resolve_google_oauth_write_paths(
    cfg_creds: Path,
    cfg_token: Path,
) -> tuple[Path, Path]:
    """Nové Google OAuth credentials/tokeny sa predvolene ukladajú do používateľského profilu OS."""
    creds = Path(cfg_creds)
    token = Path(cfg_token)
    if creds == _DEFAULT_GCAL_CREDS_REL or token == _DEFAULT_GCAL_TOKEN_REL:
        user_dir = ensure_private_dir(get_user_config_dir())
        if creds == _DEFAULT_GCAL_CREDS_REL:
            creds = user_dir / "google_credentials.json"
        if token == _DEFAULT_GCAL_TOKEN_REL:
            token = user_dir / "google_token.json"
    return creds, token


def redact_secrets_in_text(text: str) -> str:
    """Odstráni tajné API kľúče z chybových hlášok a logov (vrátane URL parametrov `?api_key=...`)."""
    redacted = _URL_SECRET_PARAM_RE.sub(r"\1[REDACTED]", text)
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", redacted)
    for env_name in _SECRET_ENV_NAMES:
        val = os.environ.get(env_name)
        if val and len(val) >= 6:
            redacted = redacted.replace(val, "[REDACTED]")
    return redacted
