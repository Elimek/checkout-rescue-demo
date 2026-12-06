"""Wrap vendored rescue scoring (single source of truth in helpers/rescue.py)."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import helpers_path, load_config


def _ensure_helpers(cfg: dict[str, Any] | None = None):
    cfg = cfg or load_config()
    hp = helpers_path(cfg)
    if not hp.exists():
        raise FileNotFoundError(
            f"Scoring helpers not found at {hp}. "
            "Keep helpers/rescue.py in this repository."
        )
    s = str(hp)
    if s not in sys.path:
        sys.path.insert(0, s)
    import rescue  # type: ignore  # noqa: WPS433

    return rescue


def score_checkout(
    checkout: dict[str, Any],
    cfg: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    rescue = _ensure_helpers(cfg)
    kwargs: dict[str, Any] = {}
    if now is not None:
        kwargs["now"] = now
    if cfg and cfg.get("official_cooling_hours") is not None:
        kwargs["official_cooling_hours"] = cfg["official_cooling_hours"]
    return rescue.score_checkout(checkout, **kwargs)


def build_ledger(reports: list[dict[str, Any]], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    rescue = _ensure_helpers(cfg)
    return rescue.build_ledger(reports)


def ledger_markdown(ledger: dict[str, Any], cfg: dict[str, Any] | None = None) -> str:
    rescue = _ensure_helpers(cfg)
    return rescue.ledger_markdown(ledger)


def decision_rank(cfg: dict[str, Any], decision: str) -> int:
    ranks = cfg.get("decision_rank") or {}
    return int(ranks.get(decision, -1))


def normalize_checkout_id(checkout: dict[str, Any] | str) -> str:
    if isinstance(checkout, str):
        raw = checkout
    else:
        raw = checkout.get("id") or checkout.get("name") or ""
    s = str(raw)
    if "/" in s:
        s = s.rsplit("/", 1)[-1]
    return s.lstrip("#")
