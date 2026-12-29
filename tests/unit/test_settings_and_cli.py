from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest
from rich.console import Console

from drevel.cli import run_doctor_command, run_setup_wizard
from drevel.core.config import load_app_config
from drevel.core.llm_router import LLMRouter, LLMRouterConfig, LLMRouterError
from drevel.core.settings_store import (
    SettingsStore,
    check_gemini,
    check_google_calendar,
    check_google_places,
    check_ollama,
    check_openai_compatible,
    check_serpapi,
    mask_secret,
    read_env_values,
    save_google_credentials_json,
    write_env_updates,
)


def test_mask_secret_and_env_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert mask_secret(None) == ""
    assert mask_secret("") == ""
    assert mask_secret("short") == "••••"
    assert mask_secret("AIzaSySuperSecretKey1234") == "••••1234"
    assert "SuperSecret" not in mask_secret("AIzaSySuperSecretKey1234")

    env_file = tmp_path / ".env"
    env_file.write_text("# comment preserved\nSERPAPI_API_KEY=old_serp\n", encoding="utf-8")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("SERPAPI_API_KEY", "old_serp")

    write_env_updates(
        env_file,
        {"GEMINI_API_KEY": "AIzaTestKey9999", "SERPAPI_API_KEY": ""},
        sync_os_environ=True,
    )
    text = env_file.read_text(encoding="utf-8")
    assert "# comment preserved" in text
    assert read_env_values(env_file)["GEMINI_API_KEY"] == "AIzaTestKey9999"
    assert read_env_values(env_file)["SERPAPI_API_KEY"] == ""
    assert os.environ.get("GEMINI_API_KEY") == "AIzaTestKey9999"
    assert "SERPAPI_API_KEY" not in os.environ
    if os.name == "posix":
        assert (env_file.stat().st_mode & 0o777) == 0o600


def test_load_app_config_overlays_sibling_user_toml(tmp_path: Path) -> None:
    default_toml = tmp_path / "default.toml"
    user_toml = tmp_path / "user.toml"
    default_toml.write_text(
        '[llm]\nprovider = "gemini"\nmodel = "gemini-flash-latest"\n\n[ui]\nlanguage = "sk"\n',
        encoding="utf-8",
    )
    user_toml.write_text(
        '[llm]\nprovider = "ollama"\nbase_url = "http://127.0.0.1:11434"\nmodel = "llama3.2:3b"\n\n[ui]\nlanguage = "en"\n',
        encoding="utf-8",
    )
    cfg = load_app_config(default_toml)
    assert cfg.llm.provider == "ollama"
    assert cfg.llm.model == "llama3.2:3b"
    assert cfg.ui.language == "en"


@pytest.mark.asyncio
async def test_gemini_primary_router_and_privacy_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gem-primary-secret")
    seen_paths: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        assert request.headers["x-goog-api-key"] == "gem-primary-secret"
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Ahoj z Gemini"}]}}]},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://generativelanguage.googleapis.com",
    ) as client:
        router = LLMRouter(
            config=LLMRouterConfig(
                provider="gemini",
                base_url="https://generativelanguage.googleapis.com",
                model="models/gemini-flash-latest",
                api_key_env="GEMINI_API_KEY",
                max_retries=0,
            ),
            client=client,
        )
        ok = await router.generate("Naplánuj výlet", use_cache=False)
        assert ok.used_fallback is False
        assert ok.content == "Ahoj z Gemini"
        assert seen_paths == ["/v1beta/models/gemini-flash-latest:generateContent"]

        # Privacy guard musí zablokovať cloud primary provider pri privacy_sensitive=True
        blocked = await router.generate(
            "Tajný kalendár", privacy_sensitive=True, allow_fallback=True, use_cache=False
        )
        assert blocked.used_fallback is True
        assert len(seen_paths) == 1

        with pytest.raises(LLMRouterError):
            await router.generate(
                "Tajný kalendár", privacy_sensitive=True, allow_fallback=False, use_cache=False
            )


@pytest.mark.asyncio
async def test_provider_checks_mocked() -> None:
    # Gemini
    async def gemini_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1beta/models"
        assert request.headers["x-goog-api-key"] == "gem-key"
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "models/gemini-pro-x", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-flash-latest", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
                ]
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(gemini_handler),
        base_url="https://generativelanguage.googleapis.com",
    ) as c:
        res = await check_gemini("gem-key", client=c)
        assert res.ok is True
        assert res.models == ["gemini-flash-latest", "gemini-pro-x"]

    # SerpApi (/account.json)
    async def serp_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/account.json"
        return httpx.Response(
            200, json={"plan_name": "Free Plan", "searches_per_month": 250, "plan_searches_left": 240}
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(serp_handler), base_url="https://serpapi.com"
    ) as c:
        res = await check_serpapi("serp-key", client=c)
        assert res.ok is True
        assert res.details["plan_searches_left"] == 240

    # Google Places (ID-only FieldMask)
    async def places_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Goog-FieldMask"] == "places.id"
        return httpx.Response(200, json={"places": [{"id": "ChIJ123"}]})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(places_handler), base_url="https://places.googleapis.com"
    ) as c:
        res = await check_google_places("places-key", client=c)
        assert res.ok is True

    # Ollama
    async def ollama_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [{"name": "llama3.2:3b"}]})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(ollama_handler), base_url="http://127.0.0.1:11434"
    ) as c:
        res = await check_ollama(client=c)
        assert res.ok is True
        assert res.models == ["llama3.2:3b"]

    # OpenAI-compatible
    async def oai_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer oai-key"
        return httpx.Response(200, json={"data": [{"id": "gpt-4o-mini"}]})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(oai_handler), base_url="https://api.openai.com/v1"
    ) as c:
        res = await check_openai_compatible("oai-key", client=c)
        assert res.ok is True
        assert "gpt-4o-mini" in res.models


def test_google_credentials_validation_and_calendar_check(tmp_path: Path) -> None:
    creds = tmp_path / "google_credentials.json"
    token = tmp_path / "google_token.json"

    with pytest.raises(ValueError):
        save_google_credentials_json(creds, "{bad json")
    with pytest.raises(ValueError):
        save_google_credentials_json(creds, '{"other": {}}')

    save_google_credentials_json(creds, '{"installed": {"client_id": "abc.apps.googleusercontent.com"}}')
    assert creds.exists()

    ics_res = check_google_calendar(creds, token, backend="ics")
    assert ics_res.ok is True

    missing_res = check_google_calendar(tmp_path / "none.json", token, backend="auto")
    assert missing_res.status == "not_configured"


@pytest.mark.asyncio
async def test_setup_wizard_and_doctor_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("GEMINI_API_KEY", "OPENAI_API_KEY", "SERPAPI_API_KEY", "GOOGLE_PLACES_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    base_cfg = tmp_path / "default.toml"
    base_cfg.write_text(
        f'[paths]\nruntime_dir = "{(tmp_path / "rt").as_posix()}"\n'
        f'[calendar]\ncredentials_path = "{(tmp_path / "rt" / "creds.json").as_posix()}"\n'
        f'token_path = "{(tmp_path / "rt" / "tok.json").as_posix()}"\n',
        encoding="utf-8",
    )
    store = SettingsStore(
        config_path=base_cfg,
        user_config_path=tmp_path / "user.toml",
        env_path=tmp_path / ".env",
    )

    async def fake_check_service(service: str, **kwargs):
        from drevel.core.settings_store import ServiceCheckResult

        if service == "gemini":
            return ServiceCheckResult(
                service="gemini",
                ok=True,
                status="ok",
                message="OK",
                models=["gemini-test-flash", "gemini-test-pro"],
            )
        return ServiceCheckResult(service=service, ok=False, status="not_configured", message="Not set")

    monkeypatch.setattr(store, "check_service", fake_check_service)

    inputs = iter([
        "2",  # English
        "1",  # Gemini
        "2",  # pick 2nd model: gemini-test-pro
        "3",  # calendar: ics
    ])
    secrets = iter([
        "AIzaSuperSecretWizardKey8888",  # Gemini
        "",  # SerpApi skip
        "",  # Places skip
    ])
    console = Console(record=True, width=120)
    state = await run_setup_wizard(
        store,
        console=console,
        input_fn=lambda _: next(inputs),
        secret_input_fn=lambda _: next(secrets),
    )

    assert state["llm"]["provider"] == "gemini"
    assert state["llm"]["model"] == "gemini-test-pro"
    assert state["ui"]["language"] == "en"
    assert state["calendar"]["backend"] == "ics"
    assert state["secrets"]["GEMINI_API_KEY"]["masked"] == "••••8888"
    assert "SuperSecretWizardKey" not in console.export_text()

    doc_console = Console(record=True, width=120)
    await run_doctor_command(store, console=doc_console, as_json=True)
    doc_out = doc_console.export_text()
    assert "SuperSecretWizardKey" not in doc_out
    parsed = json.loads(doc_out)
    assert parsed["config"]["secrets"]["GEMINI_API_KEY"]["masked"] == "••••8888"
