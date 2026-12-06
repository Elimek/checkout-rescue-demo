"""Persist human-review drafts to disk (never send)."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def write_draft(drafts_root: Path, checkout_id: str, report: dict[str, Any]) -> Path | None:
    text = report.get("reply_draft")
    if not text:
        return None
    drafts_root.mkdir(parents=True, exist_ok=True)
    path = drafts_root / f"{checkout_id}.txt"
    body = text if text.endswith("\n") else text + "\n"
    path.write_text(body, encoding="utf-8")
    return path
