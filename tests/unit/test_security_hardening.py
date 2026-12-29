from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from drevel.agents.calendar_guardian import ApprovalStore, CalendarGuardianAgent
from drevel.agents.review_analyst import ReviewAnalystAgent
from drevel.agents.travel_planner import TravelPlannerAgent
from drevel.core.llm_router import LLMResult
from drevel.core.settings_store import SettingsStore
from drevel.core.user_paths import (
    get_user_config_dir,
    redact_secrets_in_text,
)
from drevel.data import IcsCalendarStorage
from drevel.data.product_reviews import is_safe_public_http_url
from drevel.interfaces.web import create_web_app
from drevel.orchestrator import SuiteOrchestrator


class _DummyRouter:
    async def generate(self, prompt, schema=None, *, allow_fallback=True, fallback_factory=None, **kwargs):
        return LLMResult(
            content="{}",
            model="offline",
            used_fallback=True,
            parsed=fallback_factory() if fallback_factory else None,
        )


def test_ssrf_blocks_private_loopback_and_credential_urls() -> None:
    blocked = [
        "http://127.0.0.1:8765/api/settings",
        "http://localhost:8765/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/admin",
        "http://192.168.1.1/",
        "http://[::1]:8000/",
        "http://user:pass@example.com/product",
        "file:///etc/passwd",
        "ftp://example.com/item",
        "http://printer.local/status",
    ]
    for url in blocked:
        assert is_safe_public_http_url(url, resolve_dns=False) is False, f"Should block {url}"

    assert is_safe_public_http_url("https://www.alza.sk/sony-wh-1000xm5", resolve_dns=False) is True
    assert is_safe_public_http_url("https://1.1.1.1/", resolve_dns=False) is True


def test_secret_redaction_scrubs_query_params_bearer_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SERPAPI_API_KEY", "super_secret_serp_98765")
    msg = (
        "Client error '401 Unauthorized' for url "
        "'https://serpapi.com/search.json?engine=google&api_key=super_secret_serp_98765&q=rome' "
        "Header Authorization: Bearer tok_abc123456"
    )
    redacted = redact_secrets_in_text(msg)
    assert "super_secret_serp_98765" not in redacted
    assert "tok_abc123456" not in redacted
    assert "api_key=[REDACTED]" in redacted
    assert "Bearer [REDACTED]" in redacted


def test_user_profile_storage_outside_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile_dir = tmp_path / "drevel_profile"
    monkeypatch.setenv("DREVEL_HOME", str(profile_dir))
    assert get_user_config_dir() == profile_dir

    store = SettingsStore(config_path="config/default.toml")
    store.save_settings(
        config_updates={"ui": {"language": "en"}},
        secret_updates={"GEMINI_API_KEY": "AIzaProfileSecret5555"},
    )
    assert (profile_dir / ".env").exists()
    assert (profile_dir / "user.toml").exists()
    if os.name == "posix":
        assert ((profile_dir / ".env").stat().st_mode & 0o777) == 0o600
        assert ((profile_dir / "user.toml").stat().st_mode & 0o777) == 0o600


def test_web_security_middleware_csrf_dns_rebinding_headers_and_footer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DREVEL_HOME", str(tmp_path / "profile"))
    ics_path = tmp_path / "cal.ics"
    ics_path.write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", encoding="utf-8")
    cg = CalendarGuardianAgent(IcsCalendarStorage(ics_path), ApprovalStore(tmp_path / "appr.sqlite"))
    ra = ReviewAnalystAgent(_DummyRouter())  # type: ignore[arg-type]
    tp = TravelPlannerAgent(calendar_guardian=cg, review_analyst=ra)
    orch = SuiteOrchestrator(
        travel_planner=tp,
        review_analyst=ra,
        calendar_guardian=cg,
        checkpoint_db_path=tmp_path / "cp.sqlite",
    )
    store = SettingsStore(
        config_path="config/default.toml",
        user_config_path=tmp_path / "profile" / "user.toml",
        env_path=tmp_path / "profile" / ".env",
    )
    app = create_web_app(orch, review_analyst=ra, settings_store=store)
    client = TestClient(app)

    # 1. GET / returns sticky header, DreVel brand, GitHub footer link, MIT license, and security headers
    home = client.get("/")
    assert home.status_code == 200
    assert "DreVel" in home.text
    assert "position: sticky" in home.text
    assert "https://github.com/KyTrap29/DreVel" in home.text
    assert "MIT License" in home.text
    assert home.headers["x-frame-options"] == "DENY"
    assert home.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in home.headers["content-security-policy"]

    match = re.search(r'<meta name="drevel-csrf" content="([^"]+)"', home.text)
    assert match is not None
    csrf_token = match.group(1)

    # 2. DNS rebinding protection: invalid Host header rejected
    bad_host = client.get("/api/settings", headers={"Host": "evil.attacker.com:8765"})
    assert bad_host.status_code == 403

    # 3. Cross-site POST rejected
    cross_site = client.post(
        "/api/reset",
        json={"thread_id": "x"},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert cross_site.status_code == 403

    # 4. Cross-origin POST rejected
    cross_origin = client.post(
        "/api/reset",
        json={"thread_id": "x"},
        headers={"Origin": "https://evil.example"},
    )
    assert cross_origin.status_code == 403

    # 5. Loopback Origin without valid CSRF token rejected
    missing_csrf = client.post(
        "/api/reset",
        json={"thread_id": "x"},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert missing_csrf.status_code == 403

    # 6. Loopback Origin WITH valid CSRF token accepted
    valid_csrf = client.post(
        "/api/reset",
        json={"thread_id": "x"},
        headers={
            "Origin": "http://127.0.0.1:8765",
            "X-DreVel-CSRF": csrf_token,
        },
    )
    assert valid_csrf.status_code == 200
