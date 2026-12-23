from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from agent_suite.contracts import (
    ApprovalRequest,
    BudgetEvaluation,
    ReviewAnalysisReport,
)
from agent_suite.orchestrator import OrchestratorTurnResult


def render_budget(console: Console, budget: BudgetEvaluation) -> None:
    table = Table(title="Rozpočtový súčet (povinný)", show_header=True)
    table.add_column("Položka")
    table.add_column("Detail")

    table.add_row(
        "Skupina",
        f"{budget.party.mode.value} ({budget.party.headcount} os.)",
    )
    table.add_row(
        "Prípoj na letisko",
        f"{budget.feeder_to_airport.mode.value} | {budget.feeder_to_airport.amount_eur} EUR",
    )
    table.add_row(
        "Hlavná doprava",
        f"{budget.main_transport.mode.value} | {budget.main_transport.amount_eur} EUR",
    )
    table.add_row("Ubytovanie spolu", f"{budget.lodging_total} EUR")
    table.add_row("Celkový súčet", f"{budget.computed_total_eur} EUR")
    table.add_row("Na osobu", f"{budget.per_person_eur} EUR")
    table.add_row("Odhad / fallback", "Áno" if budget.degraded_data else "Nie")
    console.print(table)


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

    if result.budget is not None:
        render_budget(console, result.budget)

    if result.review_report is not None:
        render_review_report(console, result.review_report)

    if result.approval_request is not None:
        render_approval_request(console, result.approval_request)

    for warning in result.warnings:
        console.print(f"[yellow]Upozornenie: {warning}[/yellow]")