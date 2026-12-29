from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from drevel.contracts import (
    ApprovalRequest,
    BudgetEvaluation,
    FreeWindow,
    LodgingOption,
    ReviewAnalysisReport,
    SourceCitation,
)
from drevel.orchestrator import OrchestratorTurnResult


def render_budget(console: Console, budget: BudgetEvaluation) -> None:
    table = Table(title="Rozpočtový súčet (povinný)", show_header=True)
    table.add_column("Položka")
    table.add_column("Detail")

    feeder_prov = f" ({budget.feeder_to_airport.provider})" if budget.feeder_to_airport.provider else ""
    main_prov = f" ({budget.main_transport.provider})" if budget.main_transport.provider else ""

    table.add_row(
        "Skupina",
        f"{budget.party.mode.value} ({budget.party.headcount} os.)",
    )
    table.add_row(
        "Prípoj na letisko",
        f"{budget.feeder_to_airport.mode.value}{feeder_prov} | {budget.feeder_to_airport.amount_eur} EUR",
    )
    table.add_row(
        "Hlavná doprava",
        f"{budget.main_transport.mode.value}{main_prov} | {budget.main_transport.amount_eur} EUR",
    )
    table.add_row("Ubytovanie spolu", f"{budget.lodging_total} EUR")
    if budget.discount_eur > 0:
        table.add_row("Skupinová zľava", f"-{budget.discount_eur} EUR")
    table.add_row("Celkový súčet", f"{budget.computed_total_eur} EUR")
    table.add_row("Na osobu", f"{budget.per_person_eur} EUR")
    table.add_row("Odhad / fallback", "Áno" if budget.degraded_data else "Nie")
    console.print(table)


def render_sources(console: Console, sources: list[SourceCitation]) -> None:
    if not sources:
        return
    table = Table(title="Overené zdroje (bez podozrivých domén)", show_header=True)
    table.add_column("Kategória")
    table.add_column("Poskytovateľ")
    table.add_column("Režim")
    table.add_column("Overená URL")
    for src in sources:
        mode_label = (
            "live API"
            if src.data_mode == "live_api"
            else "katalóg" if src.data_mode == "offline_catalog" else "fallback"
        )
        table.add_row(src.category, src.provider, mode_label, src.url)
    console.print(table)


def render_lodging_options(console: Console, options: list[LodgingOption]) -> None:
    if not options:
        return
    table = Table(title="Možnosti ubytovania (výber z 3 · min. 1 bez dealbreakera)", show_header=True)
    table.add_column("#")
    table.add_column("Hotel")
    table.add_column("Cena spolu")
    table.add_column("Stav recenzií")
    table.add_column("Výber")
    for idx, opt in enumerate(options, start=1):
        status = (
            "[red]DEALBREAKER (na tvoje rozhodnutie)[/red]"
            if opt.has_dealbreaker
            else "[green]Bez dealbreakera[/green]"
        )
        sel = "[bold cyan]✓ Vybrané[/bold cyan]" if opt.is_selected else ""
        table.add_row(str(idx), opt.hotel_name, f"{opt.total_eur} EUR", status, sel)
    console.print(table)
    console.print("[dim]Tip: pre zmenu hotela napíš napr. 'ubytovanie 2'.[/dim]")


def render_free_windows(console: Console, windows: list[FreeWindow]) -> None:
    if not windows:
        return
    lines = [
        f"  - {w.start_date.isoformat()} -> {w.end_date.isoformat()}"
        for w in windows
    ]
    console.print(
        Panel(
            "\n".join(lines),
            title="Voľné termíny v kalendári (bez PII)",
            border_style="blue",
        )
    )


def render_review_report(console: Console, report: ReviewAnalysisReport) -> None:
    header = f"Recenzie: {report.target_name}"
    if report.has_hard_fail:
        header += " [HARD-FAIL DEALBREAKER]"

    lines: list[str] = []
    if report.freshness_note:
        lines.append(f"Čerstvosť: {report.freshness_note}")
    if report.seasonality_note:
        lines.append(f"Sezónnosť: {report.seasonality_note}")

    if report.dealbreakers:
        lines.append("Dealbreakery:")
        for item in report.dealbreakers:
            date_part = f" ({item.review_date})" if item.review_date else ""
            lines.append(f"  - [{item.category.value}]{date_part}: {item.evidence_excerpt}")

    lines.append(f"Plusy ({len(report.pros)}): " + (", ".join(report.pros) or "—"))
    lines.append(f"Mínusy ({len(report.cons)}): " + (", ".join(report.cons) or "—"))
    if report.attributions:
        lines.append("Zdroje / atribúcia: " + " | ".join(report.attributions))

    console.print(Panel("\n".join(lines), title=header, border_style="red" if report.has_hard_fail else "cyan"))


def render_approval_request(console: Console, req: ApprovalRequest) -> None:
    # Prísna Privacy Boundary: zobrazujeme iba dátum akcie, prioritu, dôvod a navrhované časy.
    body = (
        f"Dátum dotknutej akcie: {req.event_date}\n"
        f"Priorita: {req.priority.value}\n"
        f"Dôvod: {req.reason}\n"
        f"Navrhovaný nový čas: {req.proposed_new_start or '—'} -> {req.proposed_new_end or '—'}\n"
        f"ID akcie: {req.action_id}"
    )
    console.print(
        Panel(
            body,
            title="Vyžaduje sa schválenie (o validite presunu rozhodujete vy)",
            border_style="yellow",
        )
    )


def render_turn_result(console: Console, result: OrchestratorTurnResult) -> None:
    console.print(Panel(result.reply, title=f"Stav: {result.status}", border_style="green"))

    if result.free_busy is not None:
        fb = result.free_busy
        prio = fb.highest_conflict_priority.value if fb.highest_conflict_priority else "žiadna"
        console.print(
            f"[dim]Kalendár (free/busy, bez PII): obsadené={fb.is_busy}, "
            f"kolízie={fb.conflict_count}, najvyššia priorita={prio}[/dim]"
        )

    if result.action_date is not None:
        console.print(f"[dim]Dátum akcie: {result.action_date}[/dim]")

    if result.safety_status and result.safety_status.get("level"):
        level = str(result.safety_status.get("level"))
        summary = str(result.safety_status.get("summary") or "")
        dest = str(result.safety_status.get("destination") or "")
        safety_text = f"{dest}: úroveň [bold]{level}[/bold]" + (f" — {summary}" if summary else "")
        border = "green" if level.lower() in {"low", "normal", "safe"} else "yellow"
        console.print(Panel(safety_text, title="Bezpečnosť destinácie", border_style=border))

    if result.lodging_options:
        render_lodging_options(console, result.lodging_options)

    if result.budget is not None:
        render_budget(console, result.budget)

    if result.checked_sources:
        render_sources(console, result.checked_sources)

    if result.free_windows:
        render_free_windows(console, result.free_windows)

    if result.review_report is not None:
        render_review_report(console, result.review_report)

    if result.approval_request is not None:
        render_approval_request(console, result.approval_request)

    for warning in result.warnings:
        console.print(f"[yellow]Upozornenie: {warning}[/yellow]")
