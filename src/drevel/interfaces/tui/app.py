from __future__ import annotations

import asyncio
import re
from pathlib import Path
from collections.abc import Callable

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import WordCompleter
from rich.console import Console

from drevel.interfaces.tui.renderer import render_turn_result
from drevel.interfaces.tui.snapshot import export_checkpoint_snapshot
from drevel.orchestrator import OrchestratorTurnResult, SuiteOrchestrator

PromptInputFn = Callable[[str], str]
ConfirmApprovalFn = Callable[[str], str]


def _default_sync_prompt(session: PromptSession[str], text: str) -> str:
    return session.prompt(text).strip()


async def _prompt_yes_no(
    console: Console,
    question: str,
    confirm_fn: ConfirmApprovalFn | None,
) -> bool:
    """Jednoduchý výber Áno/Nie bez pamätania príkazov."""
    while True:
        if confirm_fn is not None:
            raw = confirm_fn(question).strip().lower()
        else:
            raw = (await asyncio.to_thread(input, question)).strip().lower()

        if raw in {"1", "a", "ano", "áno", "y", "yes"}:
            return True
        if raw in {"2", "n", "nie", "no"}:
            return False
        console.print("[yellow]Vyberte 1 (Áno) alebo 2 (Nie).[/yellow]")


async def _prompt_approval_choice(
    console: Console,
    event_date: str,
    confirm_fn: ConfirmApprovalFn | None,
) -> bool:
    question = (
        f"Schváliť navrhovaný presun udalosti dňa {event_date}? "
        "[1 = Áno / 2 = Nie]: "
    )
    return await _prompt_yes_no(console, question, confirm_fn)


async def _prompt_menu_action(
    console: Console,
    orchestrator: SuiteOrchestrator,
    thread_id: str,
    prompt_fn: PromptInputFn | None,
) -> bool:
    """Vráti False, ak používateľ zvolí ukončenie."""
    console.print(
        "\nVoľby: [bold]1[/bold] Pokračovať v rozhovore | "
        "[bold]2[/bold] Exportovať snapshot (napr. do Google Drive) | "
        "[bold]3[/bold] Ukončiť"
    )
    if prompt_fn is not None:
        choice = prompt_fn("Voľba [1/2/3]: ").strip()
    else:
        choice = (await asyncio.to_thread(input, "Voľba [1/2/3]: ")).strip()

    if choice == "3":
        return False

    if choice == "2":
        if prompt_fn is not None:
            target_dir = prompt_fn("Cieľový priečinok pre snapshot: ").strip()
        else:
            target_dir = (
                await asyncio.to_thread(input, "Cieľový priečinok pre snapshot: ")
            ).strip()

        if not target_dir:
            console.print("[yellow]Cieľový priečinok nebol zadaný.[/yellow]")
            return True

        try:
            res = await asyncio.to_thread(
                export_checkpoint_snapshot,
                orchestrator.checkpoint_db_path,
                Path(target_dir),
                thread_id=thread_id,
            )
            console.print(
                f"[green]Snapshot uložený:[/green] {res.snapshot_path}\n"
                f"[dim]Manifest: {res.manifest_path} (SHA-256: {res.sha256[:12]}...)[/dim]"
            )
        except Exception as exc:
            console.print(f"[red]Export zlyhal:[/red] {exc}")
        return True

    return True


async def run_tui(
    orchestrator: SuiteOrchestrator,
    thread_id: str,
    *,
    console: Console | None = None,
    input_fn: PromptInputFn | None = None,
    confirm_fn: ConfirmApprovalFn | None = None,
    max_turns: int | None = None,
) -> None:
    """Spustí konverzačné TUI bez CLI syntaxe nad SuiteOrchestrator."""
    active_console = console or Console()
    completer = WordCompleter(
        ["pomoc", "nová cesta", "exportovať zálohu", "ukončiť"],
        ignore_case=True,
    )
    session: PromptSession[str] | None = None
    if input_fn is None:
        session = PromptSession(completer=completer)

    active_console.print(
        "[bold cyan]DreVel (Dream traVel) TUI[/bold cyan] "
        f"(vlákno: {thread_id}). Napíšte požiadavku prirodzene, 'nová cesta' pre reset, alebo 'ukončiť'."
    )

    turns = 0
    while True:
        if max_turns is not None and turns >= max_turns:
            break

        if input_fn is not None:
            message = input_fn("\nVy > ").strip()
        else:
            assert session is not None
            message = (
                await asyncio.to_thread(_default_sync_prompt, session, "\nVy > ")
            ).strip()

        if not message:
            continue

        normalized = message.lower()
        if normalized in {"ukončiť", "ukoncit", "koniec", "exit", "quit"}:
            active_console.print("Ukončujem TUI.")
            break

        if normalized in {"nová cesta", "nova cesta", "reset", "odznova", "nový výlet", "novy vylet"}:
            reset_fn = getattr(orchestrator, "reset_thread", None)
            if callable(reset_fn):
                reset_fn(thread_id)
            active_console.print("[green]Predchádzajúci kontext bol vymazaný. Začíname novú cestu.[/green]")
            continue

        if normalized in {"menu", "pomoc", "help"}:
            should_continue = await _prompt_menu_action(
                active_console, orchestrator, thread_id, input_fn
            )
            if not should_continue:
                break
            continue

        if "export" in normalized and (
            "drive" in normalized
            or "záloh" in normalized
            or "zaloh" in normalized
            or "snapshot" in normalized
        ):
            should_continue = await _prompt_menu_action(
                active_console, orchestrator, thread_id, input_fn
            )
            if not should_continue:
                break
            continue

        lodging_pick = re.fullmatch(r"(?:ubytovanie|hotel|mo[zž]nos[tť])\s+([1-3])", normalized)
        if lodging_pick:
            select_fn = getattr(orchestrator, "select_lodging_option", None)
            if callable(select_fn):
                try:
                    sel_res = await select_fn(thread_id, f"opt-{lodging_pick.group(1)}")
                    render_turn_result(active_console, sel_res)
                except ValueError as exc:
                    active_console.print(f"[yellow]{exc}[/yellow]")
                continue

        result: OrchestratorTurnResult = await orchestrator.handle_message(
            thread_id,
            message,
        )
        turns += 1
        render_turn_result(active_console, result)

        # Interaktívne schvaľovanie presunu pri kolízii
        while result.status == "awaiting_approval" and result.approval_request is not None:
            req = result.approval_request
            approved = await _prompt_approval_choice(
                active_console,
                event_date=str(req.event_date),
                confirm_fn=confirm_fn,
            )
            result = await orchestrator.resume_approval(
                thread_id,
                req.action_id,
                approved,
            )
            render_turn_result(active_console, result)

        # Ponuka zápisu nového nekolidujúceho výletu do kalendára
        proposed_write = result.metadata.get("proposed_calendar_write")
        confirm_write_fn = getattr(orchestrator, "confirm_new_calendar_event", None)
        if (
            result.status == "completed"
            and result.free_busy is not None
            and not result.free_busy.is_busy
            and proposed_write is not None
            and callable(confirm_write_fn)
        ):
            should_write = await _prompt_yes_no(
                active_console,
                "Termín je v kalendári voľný. Zapísať výlet do kalendára? [1 = Áno / 2 = Nie]: ",
                confirm_fn,
            )
            if should_write:
                write_result = await confirm_write_fn(thread_id, proposed_write)
                render_turn_result(active_console, write_result)
