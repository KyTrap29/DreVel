from __future__ import annotations

import json
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

_PYDANTIC_META_KEY = "__pydantic_model__"
_PYDANTIC_QUALNAME_KEY = "__qualname__"
_PYDANTIC_DATA_KEY = "__data__"

ModelT = TypeVar("ModelT", bound=BaseModel)


class SQLiteTTLCache:
    """Lokálna SQLite TTL cache s JSON + Pydantic serializáciou a hookom na export."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.execute("PRAGMA journal_mode=DELETE;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS cache_entries (
                        cache_key TEXT PRIMARY KEY,
                        value_json TEXT NOT NULL,
                        expires_at REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_cache_expires_at
                    ON cache_entries (expires_at)
                    """
                )

    def get(self, key: str) -> Any | None:
        now = time.time()
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT value_json, expires_at FROM cache_entries WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return None

            value_json, expires_at = row
            if float(expires_at) <= now:
                with conn:
                    conn.execute("DELETE FROM cache_entries WHERE cache_key = ?", (key,))
                return None

        return self._deserialize(value_json)

    def set(self, key: str, value: Any, ttl_sec: int) -> None:
        if ttl_sec <= 0:
            raise ValueError("ttl_sec must be greater than 0")

        expires_at = time.time() + float(ttl_sec)
        serialized = self._serialize(value)

        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO cache_entries (cache_key, value_json, expires_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        value_json = excluded.value_json,
                        expires_at = excluded.expires_at
                    """,
                    (key, serialized, expires_at),
                )

    def export_snapshot(self, target_dir: Path) -> Path:
        """Vytvorí konzistentný snapshot SQLite súboru (vhodné pre export na Google Drive)."""
        target_path = Path(target_dir)
        target_path.mkdir(parents=True, exist_ok=True)
        snapshot_file = target_path / f"cache_snapshot_{int(time.time())}.sqlite"

        with closing(self._connect()) as src_conn:
            with src_conn:
                src_conn.execute(
                    "DELETE FROM cache_entries WHERE expires_at <= ?",
                    (time.time(),),
                )
            with closing(sqlite3.connect(snapshot_file, timeout=10.0)) as dst_conn:
                src_conn.backup(dst_conn)

        if not snapshot_file.exists():
            shutil.copy2(self.db_path, snapshot_file)
        return snapshot_file

    @staticmethod
    def _serialize(value: Any) -> str:
        if isinstance(value, BaseModel):
            envelope = {
                _PYDANTIC_META_KEY: True,
                _PYDANTIC_QUALNAME_KEY: f"{value.__class__.__module__}.{value.__class__.__qualname__}",
                _PYDANTIC_DATA_KEY: json.loads(value.model_dump_json()),
            }
            return json.dumps(envelope, ensure_ascii=False)

        try:
            return json.dumps(value, ensure_ascii=False)
        except TypeError as exc:
            raise TypeError(
                f"Unsupported cache value type {type(value).__name__}; "
                "use JSON-serializable data or a Pydantic BaseModel."
            ) from exc

    @staticmethod
    def _deserialize(raw_json: str) -> Any:
        data = json.loads(raw_json)
        if isinstance(data, dict) and data.get(_PYDANTIC_META_KEY):
            return data.get(_PYDANTIC_DATA_KEY)
        return data

    @staticmethod
    def restore_model(raw_dict: dict[str, Any], model_cls: type[ModelT]) -> ModelT:
        """Explicitná rekonštrukcia Pydantic modelu z načítaného slovníka."""
        return model_cls.model_validate(raw_dict)
