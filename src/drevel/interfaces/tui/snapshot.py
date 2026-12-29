from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3


@dataclass(frozen=True)
class SnapshotExportResult:
    """Výsledok bezpečného exportu SQLite checkpoint snapshotu."""

    snapshot_path: Path
    manifest_path: Path
    sha256: str
    size_bytes: int
    exported_at_utc: str


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def export_checkpoint_snapshot(
    checkpoint_db_path: str | Path,
    target_dir: str | Path,
    *,
    thread_id: str,
    prefix: str = "orchestrator_snapshot",
    include_wal_check: bool = True,
) -> SnapshotExportResult:
    """Vytvorí konzistentnú kópiu SQLite checkpointu cez backup API + manifest."""
    source_path = Path(checkpoint_db_path)
    if not source_path.exists():
        raise FileNotFoundError(f"Checkpoint DB neexistuje: {source_path}")

    dest_dir = Path(target_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    safe_thread = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in thread_id)

    snapshot_path = dest_dir / f"{prefix}_{safe_thread}_{stamp}.sqlite"
    manifest_path = dest_dir / f"{prefix}_{safe_thread}_{stamp}.manifest.json"

    src_conn = sqlite3.connect(str(source_path))
    dst_conn = sqlite3.connect(str(snapshot_path))
    try:
        if include_wal_check:
            # Krátky checkpoint, aby sa backup správal čisto aj pri WAL režime.
            src_conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    sha256 = _sha256_file(snapshot_path)
    size_bytes = snapshot_path.stat().st_size
    exported_at_utc = now.isoformat()

    manifest = {
        "schema_version": 1,
        "thread_id": thread_id,
        "source_file": source_path.name,
        "snapshot_file": snapshot_path.name,
        "exported_at_utc": exported_at_utc,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "privacy_note": "Obsahuje iba orchestrátorové checkpointy; žiadne externé zdieľanie PII.",
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return SnapshotExportResult(
        snapshot_path=snapshot_path,
        manifest_path=manifest_path,
        sha256=sha256,
        size_bytes=size_bytes,
        exported_at_utc=exported_at_utc,
    )
