from __future__ import annotations

import tomllib
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from drevel.core.user_paths import default_user_toml_path
from drevel.data.trust import DEFAULT_TRUSTED_DOMAINS as _TRUST_DEFAULT_DOMAINS

DEFAULT_TRUSTED_DOMAINS: list[str] = list(_TRUST_DEFAULT_DOMAINS)


class PathsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fixtures_dir: Path = Path("data/fixtures")
    runtime_dir: Path = Path("data/runtime")
    calendar_ics: Path = Path("data/fixtures/demo_calendar.ics")
    routing_fixtures: Path = Path("data/fixtures/routing_fixtures.json")
    advisory_fixtures: Path = Path("data/fixtures/advisory_fixtures.json")
    reviews_fixtures: Path = Path("data/fixtures/reviews_fixtures.json")
    flight_catalog: Path = Path("data/fixtures/flight_catalog.json")
    lodging_catalog: Path = Path("data/fixtures/lodging_catalog.json")
    airports_dataset: Path = Path("data/fixtures/airports.csv")
    approvals_db: Path = Path("data/runtime/approvals.sqlite")
    checkpoints_db: Path = Path("data/runtime/orchestrator_checkpoints.sqlite")
    cache_db: Path = Path("data/runtime/cache.sqlite")


class CloudLLMSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    provider: Literal["openai_compatible", "gemini"] = "openai_compatible"
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    api_key_env: str = "OPENAI_API_KEY"
    timeout_sec: float = Field(default=30.0, gt=0)
    max_retries: int = Field(default=1, ge=0)


class LLMSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["ollama", "openai_compatible", "gemini"] = "gemini"
    base_url: str = "https://generativelanguage.googleapis.com"
    model: str = "gemini-flash-latest"
    api_key_env: str | None = "GEMINI_API_KEY"
    timeout_sec: float = Field(default=30.0, gt=0)
    max_retries: int = Field(default=2, ge=0)
    retry_backoff_sec: float = Field(default=0.5, ge=0)
    num_ctx: int = Field(default=4096, ge=256)
    temperature: float = Field(default=0.1, ge=0, le=2)
    cache_ttl_sec: int = Field(default=3600, gt=0)
    cloud: CloudLLMSettings = Field(default_factory=CloudLLMSettings)


class ApprovalsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ttl_minutes: int = Field(default=30, gt=0)
    default_same_day_eta_minutes: int = Field(default=90, ge=0)


class BudgetSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vo_t_eur_per_hour: Decimal = Field(default=Decimal("12.00"), ge=0)
    enable_group_discounts: bool = True


class CalendarSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    backend: Literal["auto", "google", "ics"] = "auto"
    calendar_id: str = "primary"
    credentials_path: Path = Path("data/runtime/google_credentials.json")
    token_path: Path = Path("data/runtime/google_token.json")
    free_window_horizon_days: int = Field(default=30, ge=1, le=365)


class SearchSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    serpapi_api_key_env: str = "SERPAPI_API_KEY"
    serpapi_base_url: str = "https://serpapi.com"
    max_live_hubs: int = Field(default=2, ge=1, le=5)
    google_places_api_key_env: str = "GOOGLE_PLACES_API_KEY"
    live_osrm_enabled: bool = False
    trusted_domains: list[str] = Field(default_factory=lambda: list(DEFAULT_TRUSTED_DOMAINS))


class WebSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    title: str = "DreVel — Dream traVel (Local UI)"


class UISettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Literal["sk", "en"] = "sk"
    default_thread_id: str = "default"
    repo_url: str = "https://github.com/KyTrap29/DreVel"


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paths: PathsConfig = Field(default_factory=PathsConfig)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    approvals: ApprovalsSettings = Field(default_factory=ApprovalsSettings)
    budget: BudgetSettings = Field(default_factory=BudgetSettings)
    calendar: CalendarSettings = Field(default_factory=CalendarSettings)
    search: SearchSettings = Field(default_factory=SearchSettings)
    web: WebSettings = Field(default_factory=WebSettings)
    ui: UISettings = Field(default_factory=UISettings)


def _deep_merge_dicts(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = dict(base)
    for key, value in override.items():
        if (
            key in merged
            and isinstance(merged[key], dict)
            and isinstance(value, dict)
        ):
            merged[key] = _deep_merge_dicts(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_app_config(
    path: str | Path = "config/default.toml",
    *,
    user_path: str | Path | None = None,
) -> AppConfig:
    """Načíta TOML konfiguráciu a voliteľne ju prekryje osobným `user.toml`.

    Ak `user_path` nie je zadaný a `path` ukazuje na `default.toml`, automaticky
    sa použije súrodenecký `user.toml` (ak existuje).
    """
    cfg_path = Path(path)
    raw: dict[str, Any] = {}
    if cfg_path.exists():
        raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))

    overlay_paths: list[Path] = []
    if user_path is not None:
        overlay_paths.append(Path(user_path))
    elif cfg_path.name == "default.toml":
        sibling = cfg_path.with_name("user.toml")
        if sibling.exists():
            overlay_paths.append(sibling)
        # Pri štandardnom `config/default.toml` (nie v izolovaných tmp_path testoch) načítaj aj profil OS
        if cfg_path == Path("config/default.toml"):
            profile_toml = default_user_toml_path()
            if profile_toml.exists() and profile_toml.resolve() != sibling.resolve():
                overlay_paths.append(profile_toml)

    for overlay in overlay_paths:
        if overlay.exists():
            user_raw = tomllib.loads(overlay.read_text(encoding="utf-8"))
            raw = _deep_merge_dicts(raw, user_raw)

    if not raw:
        return AppConfig()
    return AppConfig.model_validate(raw)
