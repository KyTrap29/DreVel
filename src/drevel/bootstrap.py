from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from drevel.agents.calendar_guardian import ApprovalStore, CalendarGuardianAgent
from drevel.agents.review_analyst import ReviewAnalystAgent
from drevel.agents.travel_planner import BudgetPolicyConfig, TravelPlannerAgent
from drevel.core import (
    AppConfig,
    LLMRouter,
    LLMRouterConfig,
    SQLiteTTLCache,
    load_app_config,
    load_dotenv_file,
)
from drevel.core.user_paths import (
    resolve_env_read_paths,
    resolve_google_oauth_read_paths,
    set_private_file_permissions,
)
from drevel.data import (
    AirportIndex,
    CalendarStorage,
    CompositeTravelSearchConnector,
    GoogleCalendarStorage,
    IcsCalendarStorage,
    OfflineAdvisoryConnector,
    OfflineRoutingConnector,
    ProductReviewSearchConnector,
    SourceTrustPolicy,
)
from drevel.orchestrator import SuiteOrchestrator


@dataclass
class SuiteBundle:
    """Zložený runtime kontajner všetkých modulov aplikácie."""

    config: AppConfig
    cache: SQLiteTTLCache
    llm_router: LLMRouter
    calendar_storage: CalendarStorage
    routing_connector: OfflineRoutingConnector
    advisory_connector: OfflineAdvisoryConnector
    travel_search: CompositeTravelSearchConnector
    product_review_search: ProductReviewSearchConnector
    approval_store: ApprovalStore
    review_analyst: ReviewAnalystAgent
    calendar_guardian: CalendarGuardianAgent
    travel_planner: TravelPlannerAgent
    orchestrator: SuiteOrchestrator


def build_suite(
    config_path: str | Path = "config/default.toml",
    *,
    env_path: str | Path | None = None,
) -> SuiteBundle:
    """Poskladá všetky reálne moduly (offline + voliteľný Google Calendar + live search API)."""
    for env_candidate in resolve_env_read_paths(env_path):
        load_dotenv_file(env_candidate)
    cfg = load_app_config(config_path)

    cfg.paths.runtime_dir.mkdir(parents=True, exist_ok=True)
    cfg.paths.calendar_ics.parent.mkdir(parents=True, exist_ok=True)
    if not cfg.paths.calendar_ics.exists():
        cfg.paths.calendar_ics.write_text(
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//DreVel//EN\r\nEND:VCALENDAR\r\n",
            encoding="utf-8",
        )

    cache = SQLiteTTLCache(cfg.paths.cache_db)
    set_private_file_permissions(cfg.paths.cache_db)

    cloud_fallback: LLMRouterConfig | None = None
    if cfg.llm.cloud.enabled:
        cloud_fallback = LLMRouterConfig(
            provider=cfg.llm.cloud.provider,
            base_url=cfg.llm.cloud.base_url,
            model=cfg.llm.cloud.model,
            api_key_env=cfg.llm.cloud.api_key_env,
            timeout_sec=cfg.llm.cloud.timeout_sec,
            max_retries=cfg.llm.cloud.max_retries,
        )

    router_config = LLMRouterConfig(
        provider=cfg.llm.provider,
        base_url=cfg.llm.base_url,
        model=cfg.llm.model,
        api_key_env=cfg.llm.api_key_env,
        timeout_sec=cfg.llm.timeout_sec,
        max_retries=cfg.llm.max_retries,
        retry_backoff_sec=cfg.llm.retry_backoff_sec,
        num_ctx=cfg.llm.num_ctx,
        temperature=cfg.llm.temperature,
        cloud_fallback=cloud_fallback,
    )
    llm_router = LLMRouter(
        config=router_config,
        cache=cache,
        cache_ttl_sec=cfg.llm.cache_ttl_sec,
    )

    ics_storage = IcsCalendarStorage(cfg.paths.calendar_ics)
    creds_path, token_path = resolve_google_oauth_read_paths(
        cfg.calendar.credentials_path,
        cfg.calendar.token_path,
    )
    use_google = cfg.calendar.backend == "google" or (
        cfg.calendar.backend == "auto" and creds_path.exists()
    )
    calendar_storage: CalendarStorage
    if use_google:
        calendar_storage = GoogleCalendarStorage(
            calendar_id=cfg.calendar.calendar_id,
            fallback=ics_storage,
            credentials_path=creds_path,
            token_path=token_path,
        )
    else:
        calendar_storage = ics_storage

    routing_connector = OfflineRoutingConnector(cfg.paths.routing_fixtures, cache=cache)
    advisory_connector = OfflineAdvisoryConnector(cfg.paths.advisory_fixtures, cache=cache)
    trust_policy = SourceTrustPolicy(cfg.search.trusted_domains)
    airport_index = AirportIndex.from_csv(cfg.paths.airports_dataset)
    travel_search = CompositeTravelSearchConnector(
        routing_fixtures_path=cfg.paths.routing_fixtures,
        flight_catalog_path=cfg.paths.flight_catalog,
        lodging_catalog_path=cfg.paths.lodging_catalog,
        reviews_fixtures_path=cfg.paths.reviews_fixtures,
        trust_policy=trust_policy,
        cache=cache,
        serpapi_api_key_env=cfg.search.serpapi_api_key_env,
        serpapi_base_url=cfg.search.serpapi_base_url,
        max_live_hubs=cfg.search.max_live_hubs,
        google_places_api_key_env=cfg.search.google_places_api_key_env,
        live_osrm_enabled=cfg.search.live_osrm_enabled,
        airport_index=airport_index,
    )
    approval_store = ApprovalStore(
        db_path=cfg.paths.approvals_db,
        ttl_minutes=cfg.approvals.ttl_minutes,
    )
    set_private_file_permissions(cfg.paths.approvals_db)

    review_analyst = ReviewAnalystAgent(llm_router=llm_router)
    gemini_model = (
        cfg.llm.model
        if cfg.llm.provider == "gemini"
        else (
            cfg.llm.cloud.model
            if cfg.llm.cloud.provider == "gemini"
            else "gemini-flash-latest"
        )
    )
    gemini_base = (
        cfg.llm.base_url
        if cfg.llm.provider == "gemini"
        else "https://generativelanguage.googleapis.com"
    )
    product_review_search = ProductReviewSearchConnector(
        review_analyst=review_analyst,
        cache=cache,
        gemini_base_url=gemini_base,
        gemini_model=gemini_model,
        serpapi_api_key_env=cfg.search.serpapi_api_key_env,
        serpapi_base_url=cfg.search.serpapi_base_url,
    )
    calendar_guardian = CalendarGuardianAgent(
        storage=calendar_storage,
        approval_store=approval_store,
        routing_connector=routing_connector,
        default_same_day_eta_minutes=cfg.approvals.default_same_day_eta_minutes,
    )
    travel_planner = TravelPlannerAgent(
        llm_router=llm_router,
        routing_connector=routing_connector,
        advisory_connector=advisory_connector,
        calendar_guardian=calendar_guardian,
        review_analyst=review_analyst,
        budget_policy=BudgetPolicyConfig(
            vo_t_eur_per_hour=cfg.budget.vo_t_eur_per_hour,
            enable_group_discounts=cfg.budget.enable_group_discounts,
        ),
        travel_search=travel_search,
        free_window_horizon_days=cfg.calendar.free_window_horizon_days,
    )

    orchestrator = SuiteOrchestrator(
        travel_planner=travel_planner,
        review_analyst=review_analyst,
        calendar_guardian=calendar_guardian,
        checkpoint_db_path=cfg.paths.checkpoints_db,
        free_window_horizon_days=cfg.calendar.free_window_horizon_days,
    )
    set_private_file_permissions(cfg.paths.checkpoints_db)

    return SuiteBundle(
        config=cfg,
        cache=cache,
        llm_router=llm_router,
        calendar_storage=calendar_storage,
        routing_connector=routing_connector,
        advisory_connector=advisory_connector,
        travel_search=travel_search,
        product_review_search=product_review_search,
        approval_store=approval_store,
        review_analyst=review_analyst,
        calendar_guardian=calendar_guardian,
        travel_planner=travel_planner,
        orchestrator=orchestrator,
    )


def main() -> None:
    from drevel.cli import main as cli_main

    cli_main()
