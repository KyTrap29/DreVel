from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from drevel.contracts import ApprovalRequest


class ApprovalError(Exception):
    """Základná chyba pri správe schválení."""


class ApprovalNotFoundError(ApprovalError):
    """Žiadosť o schválenie neexistuje."""


class ApprovalExpiredError(ApprovalError):
    """Platnosť tokenu vypršala."""


class ApprovalAlreadyUsedError(ApprovalError):
    """Token už bol použitý."""


class ApprovalInvalidTokenError(ApprovalError):
    """Neplatný token."""


@dataclass(frozen=True)
class StoredApproval:
    action_id: str
    request: ApprovalRequest
    token_hash: str
    expires_at: datetime
    status: str
    window_start: datetime
    window_end: datetime
    conflict_count: int
    highest_priority: str | None
    conflict_event_id: str | None = None
    operation: str = "reschedule_conflict"
    event_summary: str | None = None


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class ApprovalStore:
    """Samostatné SQLite úložisko čakajúcich ApprovalRequest (mimo CalendarStorage)."""

    def __init__(self, db_path: str | Path, ttl_minutes: int = 30) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.ttl_minutes = ttl_minutes
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=DELETE;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS pending_approvals (
                        action_id TEXT PRIMARY KEY,
                        token_hash TEXT NOT NULL,
                        status TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        used_at TEXT,
                        request_json TEXT NOT NULL,
                        window_start TEXT NOT NULL,
                        window_end TEXT NOT NULL,
                        conflict_count INTEGER NOT NULL,
                        highest_priority TEXT,
                        conflict_event_id TEXT,
                        operation TEXT NOT NULL DEFAULT 'reschedule_conflict',
                        event_summary TEXT
                    )
                    """
                )
                cols = {
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(pending_approvals)").fetchall()
                }
                if "conflict_event_id" not in cols:
                    conn.execute(
                        "ALTER TABLE pending_approvals ADD COLUMN conflict_event_id TEXT"
                    )
                if "operation" not in cols:
                    conn.execute(
                        "ALTER TABLE pending_approvals ADD COLUMN operation TEXT NOT NULL DEFAULT 'reschedule_conflict'"
                    )
                if "event_summary" not in cols:
                    conn.execute(
                        "ALTER TABLE pending_approvals ADD COLUMN event_summary TEXT"
                    )

    def create_approval(
        self,
        request: ApprovalRequest,
        *,
        window_start: datetime,
        window_end: datetime,
        conflict_count: int,
        highest_priority: str | None,
        conflict_event_id: str | None = None,
        operation: str = "reschedule_conflict",
        event_summary: str | None = None,
    ) -> str:
        """Vygeneruje jednorazový token, uloží jeho SHA-256 hash a vráti raw token."""
        raw_token = secrets.token_urlsafe(32)
        token_hash = hash_token(raw_token)
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(minutes=self.ttl_minutes)

        payload = request.model_dump(mode="json")

        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO pending_approvals (
                        action_id, token_hash, status, expires_at, created_at,
                        request_json, window_start, window_end, conflict_count,
                        highest_priority, conflict_event_id, operation, event_summary
                    ) VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        request.action_id,
                        token_hash,
                        expires_at.isoformat(),
                        now.isoformat(),
                        json.dumps(payload, ensure_ascii=False),
                        window_start.isoformat(),
                        window_end.isoformat(),
                        conflict_count,
                        highest_priority,
                        conflict_event_id,
                        operation,
                        event_summary if operation == "create_event" else None,
                    ),
                )

        return raw_token

    def get_approval(self, action_id: str) -> StoredApproval:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM pending_approvals WHERE action_id = ?",
                (action_id,),
            ).fetchone()

        if row is None:
            raise ApprovalNotFoundError(f"Neznáme action_id: {action_id}")

        req = ApprovalRequest.model_validate(json.loads(row["request_json"]))
        keys = set(row.keys())
        return StoredApproval(
            action_id=row["action_id"],
            request=req,
            token_hash=row["token_hash"],
            expires_at=datetime.fromisoformat(row["expires_at"]),
            status=row["status"],
            window_start=datetime.fromisoformat(row["window_start"]),
            window_end=datetime.fromisoformat(row["window_end"]),
            conflict_count=row["conflict_count"],
            highest_priority=row["highest_priority"],
            conflict_event_id=row["conflict_event_id"],
            operation=row["operation"] if "operation" in keys else "reschedule_conflict",
            event_summary=row["event_summary"] if "event_summary" in keys else None,
        )

    def consume_approval(self, action_id: str, approval_token: str) -> StoredApproval:
        """Overí token cez hmac.compare_digest, skontroluje expiráciu a označí ako used."""
        now = datetime.now(timezone.utc)
        candidate_hash = hash_token(approval_token)

        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM pending_approvals WHERE action_id = ?",
                (action_id,),
            ).fetchone()

            if row is None:
                conn.rollback()
                raise ApprovalNotFoundError(f"Neznáme action_id: {action_id}")

            expires_at = datetime.fromisoformat(row["expires_at"])
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)

            if row["status"] == "used":
                conn.rollback()
                raise ApprovalAlreadyUsedError("Žiadosť o schválenie už bola použitá.")

            if now >= expires_at or row["status"] == "expired":
                conn.execute(
                    "UPDATE pending_approvals SET status = 'expired' WHERE action_id = ?",
                    (action_id,),
                )
                conn.commit()
                raise ApprovalExpiredError("Platnosť schvaľovacieho tokenu vypršala.")

            if not hmac.compare_digest(row["token_hash"], candidate_hash):
                conn.rollback()
                raise ApprovalInvalidTokenError("Neplatný schvaľovací token.")

            conn.execute(
                """
                UPDATE pending_approvals
                SET status = 'used', used_at = ?
                WHERE action_id = ? AND status = 'pending'
                """,
                (now.isoformat(), action_id),
            )
            conn.commit()

        req = ApprovalRequest.model_validate(json.loads(row["request_json"]))
        keys = set(row.keys())
        return StoredApproval(
            action_id=row["action_id"],
            request=req,
            token_hash=row["token_hash"],
            expires_at=expires_at,
            status="used",
            window_start=datetime.fromisoformat(row["window_start"]),
            window_end=datetime.fromisoformat(row["window_end"]),
            conflict_count=row["conflict_count"],
            highest_priority=row["highest_priority"],
            conflict_event_id=row["conflict_event_id"],
            operation=row["operation"] if "operation" in keys else "reschedule_conflict",
            event_summary=row["event_summary"] if "event_summary" in keys else None,
        )
