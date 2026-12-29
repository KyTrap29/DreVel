from __future__ import annotations

import asyncio
import json
import os
import tempfile
import tomllib
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from drevel.core.config import AppConfig, _deep_merge_dicts, load_app_config
from drevel.core.env import load_dotenv_file
from drevel.core.user_paths import (
    default_user_toml_path,
    ensure_private_dir,
    get_user_config_dir,
    redact_secrets_in_text,
    resolve_env_read_paths,
    resolve_env_write_path,
    resolve_google_oauth_read_paths,
    resolve_google_oauth_write_paths,
)

KNOWN_SECRET_KEYS: tuple[str, ...] = (
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "SERPAPI_API_KEY",
    "GOOGLE_PLACES_API_KEY",
)

PROVIDER_DEFAULT_BASE_URLS: dict[str, str] = {
    "gemini": "https://generativelanguage.googleapis.com",
    "ollama": "http://127.0.0.1:11434",
    "openai_compatible": "https://api.openai.com/v1",
}

PROVIDER_DEFAULT_KEY_ENVS: dict[str, str | None] = {
    "gemini": "GEMINI_API_KEY",
    "ollama": None,
    "openai_compatible": "OPENAI_API_KEY",
}


class ServiceCheckResult(BaseModel):
    """Výsledok overenia pripojenia alebo API kľúča (nikdy neobsahuje tajné hodnoty)."""

    service: str
    ok: bool
    status: Literal[
        "ok",
        "not_configured",
        "needs_oauth",
        "missing_dependency",
        "error",
    ]
    message: str
    models: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


def mask_secret(value: str | None) -> str:
    """Zamaskuje tajný kľúč tak, aby bol bezpečný pre UI/log (nikdy nevráti celý kľúč)."""
    if not value:
        return ""
    cleaned = value.strip()
    if not cleaned:
        return ""
    if len(cleaned) >= 8:
        return f"••••{cleaned[-4:]}"
    return "••••"


def _atomic_write_text(path: Path, content: str, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        if mode is not None and os.name == "posix":
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def read_env_values(env_path: str | Path = ".env") -> dict[str, str]:
    """Načíta kľúče a hodnoty z `.env` súboru bez zmeny `os.environ`."""
    path = Path(env_path)
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, raw_val = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        val = raw_val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
            val = val[1:-1]
        values[key] = val
    return values


def _format_env_value(value: str) -> str:
    if not value:
        return ""
    needs_quotes = any(ch in value for ch in (" ", "\t", "#", '"', "'"))
    if needs_quotes:
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def write_env_updates(
    env_path: str | Path,
    updates: dict[str, str | None],
    *,
    sync_os_environ: bool = True,
) -> Path:
    """Bezpečne aktualizuje vybrané premenné v `.env` pri zachovaní komentárov a ostatných riadkov."""
    path = Path(env_path)
    existing_lines = (
        path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    )
    remaining = dict(updates)
    new_lines: list[str] = []

    for raw_line in existing_lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(raw_line)
            continue
        check_line = (
            stripped[len("export "):].strip()
            if stripped.startswith("export ")
            else stripped
        )
        key = check_line.split("=", 1)[0].strip()
        if key in remaining:
            val = remaining.pop(key)
            formatted = _format_env_value((val or "").strip())
            new_lines.append(f"{key}={formatted}")
        else:
            new_lines.append(raw_line)

    if remaining:
        if new_lines and new_lines[-1].strip():
            new_lines.append("")
        for key, val in remaining.items():
            formatted = _format_env_value((val or "").strip())
            new_lines.append(f"{key}={formatted}")

    content = "\n".join(new_lines) + "\n"
    _atomic_write_text(path, content, mode=0o600)

    if sync_os_environ:
        for key, val in updates.items():
            cleaned = (val or "").strip()
            if cleaned:
                os.environ[key] = cleaned
            else:
                os.environ.pop(key, None)

    return path


def _toml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return repr(val)
    if isinstance(val, Decimal):
        return json.dumps(str(val))
    if isinstance(val, Path):
        return json.dumps(val.as_posix())
    if isinstance(val, str):
        return json.dumps(val, ensure_ascii=False)
    if isinstance(val, (list, tuple)):
        inner = ", ".join(_toml_value(item) for item in val)
        return f"[{inner}]"
    raise TypeError(f"Unsupported TOML value type: {type(val).__name__}")


def serialize_toml(data: dict[str, Any]) -> str:
    """Serializuje vnorený slovník do platného TOML bez externých závislostí."""
    lines: list[str] = []

    def _emit_table(prefix: list[str], table: dict[str, Any]) -> None:
        scalars: list[tuple[str, Any]] = []
        subtables: list[tuple[str, dict[str, Any]]] = []
        for k, v in table.items():
            if v is None:
                continue
            if isinstance(v, dict):
                subtables.append((k, v))
            else:
                scalars.append((k, v))

        if prefix and scalars:
            if lines:
                lines.append("")
            lines.append(f"[{'.'.join(prefix)}]")
        for k, v in scalars:
            lines.append(f"{k} = {_toml_value(v)}")
        for k, sub in subtables:
            _emit_table([*prefix, k], sub)

    _emit_table([], data)
    return "\n".join(lines) + ("\n" if lines else "")


def read_user_config_dict(user_config_path: str | Path) -> dict[str, Any]:
    path = Path(user_config_path)
    if not path.exists():
        return {}
    return tomllib.loads(path.read_text(encoding="utf-8"))


def save_google_credentials_json(credentials_path: str | Path, raw_json: str) -> Path:
    """Overí a bezpečne uloží Google OAuth Desktop credentials JSON."""
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Neplatný JSON pre Google OAuth credentials: {exc}") from exc
    if not isinstance(parsed, dict) or not (
        isinstance(parsed.get("installed"), dict) or isinstance(parsed.get("web"), dict)
    ):
        raise ValueError(
            "JSON musí obsahovať sekciu 'installed' alebo 'web' (OAuth Desktop client z Google Cloud Console)."
        )
    section = parsed.get("installed") or parsed.get("web") or {}
    if not section.get("client_id"):
        raise ValueError("Chýba pole 'client_id' v Google OAuth credentials JSON.")
    dest = Path(credentials_path)
    _atomic_write_text(dest, json.dumps(parsed, indent=2) + "\n", mode=0o600)
    return dest


# --- Async provider & key checks ---


async def check_gemini(
    api_key: str | None,
    base_url: str = PROVIDER_DEFAULT_BASE_URLS["gemini"],
    *,
    client: httpx.AsyncClient | None = None,
) -> ServiceCheckResult:
    if not api_key or not api_key.strip():
        return ServiceCheckResult(
            service="gemini",
            ok=False,
            status="not_configured",
            message="GEMINI_API_KEY nie je nastavený.",
        )

    owns_client = client is None
    http = client or httpx.AsyncClient(
        base_url=base_url.rstrip("/"),
        timeout=httpx.Timeout(15.0),
    )
    try:
        resp = await http.get(
            "/v1beta/models",
            headers={"x-goog-api-key": api_key.strip()},
        )
        if resp.status_code in (400, 401, 403):
            return ServiceCheckResult(
                service="gemini",
                ok=False,
                status="error",
                message=f"Neplatný alebo zamietnutý Gemini API kľúč (HTTP {resp.status_code}).",
            )
        resp.raise_for_status()
        payload = resp.json()
        raw_models = payload.get("models") or []
        models: list[str] = []
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            name = str(item.get("name") or "").removeprefix("models/").strip()
            if name and "gemini" in name.lower():
                models.append(name)

        # Uprednostni flash modely na začiatku zoznamu pre jednoduchší výber
        models.sort(key=lambda m: (0 if "flash" in m else 1, m))
        return ServiceCheckResult(
            service="gemini",
            ok=True,
            status="ok",
            message=f"Gemini API pripojené ({len(models)} dostupných modelov).",
            models=models,
            details={"model_count": len(models)},
        )
    except Exception as exc:
        return ServiceCheckResult(
            service="gemini",
            ok=False,
            status="error",
            message=f"Chyba pripojenia na Gemini API: {redact_secrets_in_text(str(exc))}",
        )
    finally:
        if owns_client:
            await http.aclose()


async def check_openai_compatible(
    api_key: str | None,
    base_url: str = PROVIDER_DEFAULT_BASE_URLS["openai_compatible"],
    *,
    client: httpx.AsyncClient | None = None,
) -> ServiceCheckResult:
    if not api_key or not api_key.strip():
        return ServiceCheckResult(
            service="openai_compatible",
            ok=False,
            status="not_configured",
            message="OPENAI_API_KEY nie je nastavený.",
        )

    owns_client = client is None
    http = client or httpx.AsyncClient(
        base_url=base_url.rstrip("/"),
        timeout=httpx.Timeout(15.0),
    )
    try:
        resp = await http.get(
            "/models",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
        )
        if resp.status_code in (401, 403):
            return ServiceCheckResult(
                service="openai_compatible",
                ok=False,
                status="error",
                message=f"Neplatný API kľúč (HTTP {resp.status_code}).",
            )
        resp.raise_for_status()
        data = resp.json().get("data") or []
        models = sorted(
            str(m.get("id")) for m in data if isinstance(m, dict) and m.get("id")
        )
        return ServiceCheckResult(
            service="openai_compatible",
            ok=True,
            status="ok",
            message=f"OpenAI-compatible endpoint dostupný ({len(models)} modelov).",
            models=models[:50],
            details={"model_count": len(models)},
        )
    except Exception as exc:
        return ServiceCheckResult(
            service="openai_compatible",
            ok=False,
            status="error",
            message=f"Chyba pripojenia na OpenAI-compatible API: {redact_secrets_in_text(str(exc))}",
        )
    finally:
        if owns_client:
            await http.aclose()


async def check_ollama(
    base_url: str = PROVIDER_DEFAULT_BASE_URLS["ollama"],
    *,
    client: httpx.AsyncClient | None = None,
) -> ServiceCheckResult:
    owns_client = client is None
    http = client or httpx.AsyncClient(
        base_url=base_url.rstrip("/"),
        timeout=httpx.Timeout(5.0),
    )
    try:
        resp = await http.get("/api/tags")
        resp.raise_for_status()
        raw_models = resp.json().get("models") or []
        models = [
            str(m.get("name"))
            for m in raw_models
            if isinstance(m, dict) and m.get("name")
        ]
        return ServiceCheckResult(
            service="ollama",
            ok=True,
            status="ok",
            message=f"Ollama beží ({len(models)} lokálnych modelov).",
            models=models,
            details={"model_count": len(models)},
        )
    except Exception as exc:
        return ServiceCheckResult(
            service="ollama",
            ok=False,
            status="error",
            message=f"Lokálna Ollama nie je dostupná na {base_url}: {redact_secrets_in_text(str(exc))}",
        )
    finally:
        if owns_client:
            await http.aclose()


async def check_serpapi(
    api_key: str | None,
    base_url: str = "https://serpapi.com",
    *,
    client: httpx.AsyncClient | None = None,
) -> ServiceCheckResult:
    """Overí SerpApi kľúč cez bezplatný `/account.json` endpoint (nemíňa kvótu vyhľadávaní)."""
    if not api_key or not api_key.strip():
        return ServiceCheckResult(
            service="serpapi",
            ok=False,
            status="not_configured",
            message="SERPAPI_API_KEY nie je nastavený (používa sa offline katalóg).",
        )

    owns_client = client is None
    http = client or httpx.AsyncClient(
        base_url=base_url.rstrip("/"),
        timeout=httpx.Timeout(15.0),
    )
    try:
        resp = await http.get("/account.json", params={"api_key": api_key.strip()})
        if resp.status_code in (401, 403):
            return ServiceCheckResult(
                service="serpapi",
                ok=False,
                status="error",
                message=f"Neplatný SerpApi kľúč (HTTP {resp.status_code}).",
            )
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            return ServiceCheckResult(
                service="serpapi",
                ok=False,
                status="error",
                message=f"SerpApi chyba: {data['error']}",
            )
        left = data.get("plan_searches_left")
        plan = data.get("plan_name", "unknown")
        details = {
            "plan_name": plan,
            "searches_per_month": data.get("searches_per_month"),
            "plan_searches_left": left,
        }
        return ServiceCheckResult(
            service="serpapi",
            ok=True,
            status="ok",
            message=f"SerpApi pripojené (plán: {plan}, zostáva vyhľadávaní: {left}).",
            details=details,
        )
    except Exception as exc:
        return ServiceCheckResult(
            service="serpapi",
            ok=False,
            status="error",
            message=f"Chyba pripojenia na SerpApi: {redact_secrets_in_text(str(exc))}",
        )
    finally:
        if owns_client:
            await http.aclose()


async def check_google_places(
    api_key: str | None,
    *,
    client: httpx.AsyncClient | None = None,
) -> ServiceCheckResult:
    """Overí Google Places API (New) minimálnym ID-only dopytom (FieldMask: places.id)."""
    if not api_key or not api_key.strip():
        return ServiceCheckResult(
            service="google_places",
            ok=False,
            status="not_configured",
            message="GOOGLE_PLACES_API_KEY nie je nastavený (recenzie z Google Places vypnuté).",
        )

    owns_client = client is None
    http = client or httpx.AsyncClient(
        base_url="https://places.googleapis.com",
        timeout=httpx.Timeout(15.0),
    )
    try:
        resp = await http.post(
            "/v1/places:searchText",
            headers={
                "X-Goog-Api-Key": api_key.strip(),
                "X-Goog-FieldMask": "places.id",
            },
            json={"textQuery": "Hotel Rome", "maxResultCount": 1},
        )
        if resp.status_code in (400, 401, 403):
            detail = ""
            try:
                detail = str((resp.json().get("error") or {}).get("message") or "")
            except Exception:
                pass
            return ServiceCheckResult(
                service="google_places",
                ok=False,
                status="error",
                message=f"Google Places API zamietlo kľúč (HTTP {resp.status_code}): {detail or 'skontroluj kľúč a zapnuté Places API (New)'}.",
            )
        resp.raise_for_status()
        places = resp.json().get("places") or []
        return ServiceCheckResult(
            service="google_places",
            ok=True,
            status="ok",
            message="Google Places API (New) je aktívne a kľúč funguje.",
            details={"sample_hits": len(places)},
        )
    except Exception as exc:
        return ServiceCheckResult(
            service="google_places",
            ok=False,
            status="error",
            message=f"Chyba pripojenia na Google Places API: {redact_secrets_in_text(str(exc))}",
        )
    finally:
        if owns_client:
            await http.aclose()


def check_google_calendar(
    credentials_path: Path,
    token_path: Path,
    calendar_id: str = "primary",
    *,
    backend: str = "auto",
) -> ServiceCheckResult:
    """Neinteraktívne overí stav Google Calendar integrácie (nikdy neotvára prehliadač)."""
    if backend == "ics":
        return ServiceCheckResult(
            service="google_calendar",
            ok=True,
            status="ok",
            message="Používa sa lokálny .ics kalendár (Google Calendar vypnutý).",
            details={"backend": "ics"},
        )

    has_creds = credentials_path.exists() and credentials_path.stat().st_size > 0
    has_token = token_path.exists() and token_path.stat().st_size > 0

    if not has_creds and not has_token:
        return ServiceCheckResult(
            service="google_calendar",
            ok=False,
            status="not_configured",
            message=(
                f"Chýba {credentials_path.as_posix()} (použije sa lokálny .ics fallback)."
            ),
            details={"has_credentials": False, "has_token": False},
        )

    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError:
        return ServiceCheckResult(
            service="google_calendar",
            ok=False,
            status="missing_dependency",
            message="Chýbajú balíky [gcal]. Nainštaluj ich cez: pip install -e '.[gcal]'",
            details={"has_credentials": has_creds, "has_token": has_token},
        )

    if not has_token:
        return ServiceCheckResult(
            service="google_calendar",
            ok=False,
            status="needs_oauth",
            message="Credentials sú nahraté, ale chýba OAuth prihlásenie (spusti pripojenie v Setup alebo Nastaveniach).",
            details={"has_credentials": has_creds, "has_token": False},
        )

    try:
        from drevel.data.google_calendar import DEFAULT_GCAL_SCOPES

        creds = Credentials.from_authorized_user_file(
            str(token_path), list(DEFAULT_GCAL_SCOPES)
        )
        if not creds.valid:
            if creds.expired and creds.refresh_token:
                creds.refresh(Request())
                token_path.write_text(creds.to_json(), encoding="utf-8")
            else:
                return ServiceCheckResult(
                    service="google_calendar",
                    ok=False,
                    status="needs_oauth",
                    message="Google OAuth token vypršal; je potrebné opätovné prihlásenie.",
                    details={"has_credentials": has_creds, "has_token": True},
                )
        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        cal = service.calendars().get(calendarId=calendar_id).execute()
        tz = cal.get("timeZone", "UTC")
        return ServiceCheckResult(
            service="google_calendar",
            ok=True,
            status="ok",
            message=f"Google Calendar pripojený (kalendár: {calendar_id}, zóna: {tz}).",
            details={
                "has_credentials": has_creds,
                "has_token": True,
                "calendar_id": calendar_id,
                "time_zone": tz,
            },
        )
    except Exception as exc:
        return ServiceCheckResult(
            service="google_calendar",
            ok=False,
            status="error",
            message=f"Overenie Google Calendar zlyhalo: {redact_secrets_in_text(str(exc))}",
            details={"has_credentials": has_creds, "has_token": has_token},
        )


def run_google_calendar_oauth(
    credentials_path: Path,
    token_path: Path,
    calendar_id: str = "primary",
) -> ServiceCheckResult:
    """Spustí interaktívny OAuth 2.0 flow v lokálnom prehliadači a uloží token."""
    if not credentials_path.exists() or credentials_path.stat().st_size == 0:
        return ServiceCheckResult(
            service="google_calendar",
            ok=False,
            status="not_configured",
            message=f"Najprv nahraj OAuth súbor do {credentials_path.as_posix()}.",
        )
    try:
        from drevel.data.google_calendar import GoogleCalendarStorage

        storage = GoogleCalendarStorage(
            calendar_id=calendar_id,
            credentials_path=credentials_path,
            token_path=token_path,
            interactive_auth=True,
        )
        storage.authenticate(interactive=True)
        if token_path.exists() and os.name == "posix":
            os.chmod(token_path, 0o600)
        return check_google_calendar(credentials_path, token_path, calendar_id)
    except ImportError:
        return ServiceCheckResult(
            service="google_calendar",
            ok=False,
            status="missing_dependency",
            message="Chýbajú balíky [gcal]. Nainštaluj ich cez: pip install -e '.[gcal]'",
        )
    except Exception as exc:
        return ServiceCheckResult(
            service="google_calendar",
            ok=False,
            status="error",
            message=f"Google OAuth prihlásenie zlyhalo: {redact_secrets_in_text(str(exc))}",
        )


class SettingsStore:
    """Jednotná vrstva pre lokálne ukladanie kľúčov a nastavení v používateľskom profile OS.

    Predvolene ukladá tajné kľúče aj `user.toml` do `~/.config/drevel/` (Linux/macOS)
    alebo `%APPDATA%\\DreVel\\` (Windows) mimo git repozitára, s fallbackom na lokálny `.env`.
    """

    def __init__(
        self,
        *,
        config_path: str | Path = "config/default.toml",
        user_config_path: str | Path | None = None,
        env_path: str | Path | None = None,
    ) -> None:
        self.config_path = Path(config_path)
        self._explicit_env_path = Path(env_path) if env_path is not None else None
        if user_config_path is not None:
            self.user_config_path = Path(user_config_path)
        elif self.config_path == Path("config/default.toml"):
            self.user_config_path = default_user_toml_path()
        else:
            self.user_config_path = self.config_path.with_name("user.toml")

    @property
    def env_path(self) -> Path:
        return resolve_env_write_path(self._explicit_env_path)

    def _env_read_paths(self) -> list[Path]:
        return resolve_env_read_paths(self._explicit_env_path)

    def load_config(self) -> AppConfig:
        for path in self._env_read_paths():
            load_dotenv_file(path)
        return load_app_config(self.config_path, user_path=self.user_config_path)

    def _resolve_secret(self, env_key: str) -> str | None:
        if os.environ.get(env_key):
            return os.environ[env_key]
        for path in self._env_read_paths():
            val = read_env_values(path).get(env_key)
            if val:
                return val
        return None

    def google_oauth_paths(self, *, for_write: bool = False) -> tuple[Path, Path]:
        cfg = self.load_config()
        if for_write:
            return resolve_google_oauth_write_paths(
                cfg.calendar.credentials_path,
                cfg.calendar.token_path,
            )
        return resolve_google_oauth_read_paths(
            cfg.calendar.credentials_path,
            cfg.calendar.token_path,
        )

    def get_redacted_state(self) -> dict[str, Any]:
        """Vráti kompletný stav nastavení s maskovanými kľúčmi (bezpečné pre Web UI / CLI)."""
        cfg = self.load_config()
        secrets_status: dict[str, dict[str, Any]] = {}
        for key in KNOWN_SECRET_KEYS:
            val = self._resolve_secret(key)
            secrets_status[key] = {
                "is_set": bool(val),
                "masked": mask_secret(val),
            }

        creds_path, token_path = self.google_oauth_paths(for_write=False)
        creds_exists = creds_path.exists() and creds_path.stat().st_size > 0
        token_exists = token_path.exists() and token_path.stat().st_size > 0
        return {
            "storage_dir": get_user_config_dir().as_posix(),
            "llm": {
                "provider": cfg.llm.provider,
                "base_url": cfg.llm.base_url,
                "model": cfg.llm.model,
                "api_key_env": cfg.llm.api_key_env,
                "temperature": cfg.llm.temperature,
                "timeout_sec": cfg.llm.timeout_sec,
                "cloud": {
                    "enabled": cfg.llm.cloud.enabled,
                    "provider": cfg.llm.cloud.provider,
                    "base_url": cfg.llm.cloud.base_url,
                    "model": cfg.llm.cloud.model,
                    "api_key_env": cfg.llm.cloud.api_key_env,
                },
            },
            "calendar": {
                "backend": cfg.calendar.backend,
                "calendar_id": cfg.calendar.calendar_id,
                "credentials_path": creds_path.as_posix(),
                "token_path": token_path.as_posix(),
                "has_credentials": creds_exists,
                "has_token": token_exists,
                "free_window_horizon_days": cfg.calendar.free_window_horizon_days,
            },
            "budget": {
                "vo_t_eur_per_hour": str(cfg.budget.vo_t_eur_per_hour),
                "enable_group_discounts": cfg.budget.enable_group_discounts,
            },
            "ui": {
                "language": cfg.ui.language,
                "default_thread_id": cfg.ui.default_thread_id,
                "repo_url": cfg.ui.repo_url,
            },
            "secrets": secrets_status,
        }

    def save_settings(
        self,
        *,
        config_updates: dict[str, Any] | None = None,
        secret_updates: dict[str, str | None] | None = None,
    ) -> AppConfig:
        """Uloží tajné kľúče do používateľského `.env` (0600) a netajné voľby do `user.toml`."""
        if secret_updates:
            filtered = {
                k: v for k, v in secret_updates.items() if k in KNOWN_SECRET_KEYS
            }
            if filtered:
                target_env = self.env_path
                ensure_private_dir(target_env.parent)
                write_env_updates(target_env, filtered, sync_os_environ=True)

        if config_updates:
            current_user = read_user_config_dict(self.user_config_path)
            merged_user = _deep_merge_dicts(current_user, config_updates)

            base_raw = (
                tomllib.loads(self.config_path.read_text(encoding="utf-8"))
                if self.config_path.exists()
                else {}
            )
            AppConfig.model_validate(_deep_merge_dicts(base_raw, merged_user))
            ensure_private_dir(self.user_config_path.parent)
            _atomic_write_text(self.user_config_path, serialize_toml(merged_user), mode=0o600)

        return self.load_config()

    async def check_service(
        self,
        service: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> ServiceCheckResult:
        cfg = self.load_config()
        svc = service.strip().lower()

        if svc == "gemini":
            key = api_key if api_key is not None else self._resolve_secret("GEMINI_API_KEY")
            url = base_url or (
                cfg.llm.base_url
                if cfg.llm.provider == "gemini"
                else PROVIDER_DEFAULT_BASE_URLS["gemini"]
            )
            return await check_gemini(key, url, client=client)

        if svc == "openai_compatible":
            key = api_key if api_key is not None else self._resolve_secret("OPENAI_API_KEY")
            url = base_url or (
                cfg.llm.base_url
                if cfg.llm.provider == "openai_compatible"
                else cfg.llm.cloud.base_url
            )
            return await check_openai_compatible(key, url, client=client)

        if svc == "ollama":
            url = base_url or (
                cfg.llm.base_url
                if cfg.llm.provider == "ollama"
                else PROVIDER_DEFAULT_BASE_URLS["ollama"]
            )
            return await check_ollama(url, client=client)

        if svc == "serpapi":
            key = (
                api_key
                if api_key is not None
                else self._resolve_secret(cfg.search.serpapi_api_key_env)
            )
            return await check_serpapi(key, cfg.search.serpapi_base_url, client=client)

        if svc == "google_places":
            key = (
                api_key
                if api_key is not None
                else self._resolve_secret(cfg.search.google_places_api_key_env)
            )
            return await check_google_places(key, client=client)

        if svc == "google_calendar":
            creds_path, token_path = self.google_oauth_paths(for_write=False)
            return await asyncio.to_thread(
                check_google_calendar,
                creds_path,
                token_path,
                cfg.calendar.calendar_id,
                backend=cfg.calendar.backend,
            )

        return ServiceCheckResult(
            service=svc,
            ok=False,
            status="error",
            message=f"Neznáma služba: {service}",
        )

    async def run_doctor(self) -> list[ServiceCheckResult]:
        cfg = self.load_config()
        primary = cfg.llm.provider
        services = [primary, "serpapi", "google_places", "google_calendar"]
        if cfg.llm.cloud.enabled and cfg.llm.cloud.provider not in services:
            services.insert(1, cfg.llm.cloud.provider)
        results = await asyncio.gather(
            *(self.check_service(svc) for svc in services)
        )
        return list(results)
