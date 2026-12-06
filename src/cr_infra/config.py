"""Load Checkout Rescue infra config."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_JSON = REPO_ROOT / "config" / "default.json"
DEFAULT_YAML = REPO_ROOT / "config" / "default.yaml"


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Load JSON config. If a .yaml path is passed, prefer sibling .json with same stem."""
    if path is None:
        cfg_path = DEFAULT_JSON
    else:
        cfg_path = Path(path)
        if cfg_path.suffix.lower() in {".yaml", ".yml"}:
            sibling = cfg_path.with_suffix(".json")
            if sibling.exists():
                cfg_path = sibling
            else:
                raise FileNotFoundError(
                    f"YAML given ({cfg_path}) but no sibling JSON ({sibling}). "
                    "Ship config/default.json alongside the YAML ops mirror."
                )
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    data["_config_path"] = str(cfg_path)
    data["_repo_root"] = str(REPO_ROOT)
    data["_yaml_mirror"] = str(DEFAULT_YAML)
    return data


def resolve_path(cfg: dict[str, Any], *parts: str) -> Path:
    return Path(cfg["_repo_root"]).joinpath(*parts).resolve()


def db_path(cfg: dict[str, Any]) -> Path:
    paths = cfg.get("paths") or {}
    return resolve_path(cfg, paths.get("data_dir", "data"), paths.get("db_name", "cr.sqlite"))


def payloads_dir(cfg: dict[str, Any]) -> Path:
    paths = cfg.get("paths") or {}
    return resolve_path(cfg, paths.get("payloads_dir", "data/payloads"))


def drafts_dir(cfg: dict[str, Any]) -> Path:
    paths = cfg.get("paths") or {}
    return resolve_path(cfg, paths.get("drafts_dir", "data/drafts"))


def ingest_dir(cfg: dict[str, Any]) -> Path:
    paths = cfg.get("paths") or {}
    return resolve_path(cfg, paths.get("ingest_dir", "data/ingest"))


def runs_dir(cfg: dict[str, Any]) -> Path:
    paths = cfg.get("paths") or {}
    return resolve_path(cfg, paths.get("runs_dir", "data/runs"))


def helpers_path(cfg: dict[str, Any]) -> Path:
    raw = (
        cfg.get("scoring_helpers")
        or cfg.get("story_agent_helpers")
        or "helpers"
    )
    p = Path(raw)
    if not p.is_absolute():
        p = (Path(cfg["_repo_root"]) / p).resolve()
    return p
