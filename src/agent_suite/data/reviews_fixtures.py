from __future__ import annotations

import json
from pathlib import Path

from agent_suite.contracts.reviews import ReviewItem


def load_review_fixtures(fixtures_path: Path) -> list[ReviewItem]:
    """Načíta offline recenzie ako validované `ReviewItem` objekty."""
    if not fixtures_path.exists():
        return []
    raw = json.loads(fixtures_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        return []
    return [ReviewItem.model_validate(item) for item in raw]