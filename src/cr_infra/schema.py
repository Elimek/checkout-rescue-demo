"""Contract checks for ledger items, queue rows, audit events."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = REPO_ROOT / "evals" / "schemas"

DECISIONS = frozenset(
    {
        "rescue_ready",
        "rescue_caution",
        "skip_no_contact",
        "skip_unsellable",
        "skip_cooling",
        "skip_official_sent",
        "skip_recovered",
    }
)
QUEUE_STATUSES = frozenset(
    {"pending_review", "approved", "sent", "skipped", "expired"}
)


class SchemaError(ValueError):
    pass


def _req(obj: dict[str, Any], key: str, typ: type | tuple[type, ...]) -> Any:
    if key not in obj:
        raise SchemaError(f"missing field: {key}")
    val = obj[key]
    if val is None and typ is not type(None):
        # allow optional-ish only when declared
        pass
    if not isinstance(val, typ):
        raise SchemaError(f"field {key}: expected {typ}, got {type(val).__name__}")
    return val


def validate_ledger_item(row: dict[str, Any]) -> None:
    """Ledger row / report.ledger_row contract."""
    if not isinstance(row, dict):
        raise SchemaError("ledger item must be dict")
    _req(row, "checkout_id", (str, int))
    decision = _req(row, "decision", str)
    if decision not in DECISIONS:
        raise SchemaError(f"invalid decision: {decision}")
    if "face_value_usd" not in row and "face_usd" not in row:
        raise SchemaError("missing face_value_usd/face_usd")
    face = row.get("face_value_usd", row.get("face_usd"))
    if not isinstance(face, (int, float)):
        raise SchemaError("face value must be number")
    if "reason" in row and row["reason"] is not None and not isinstance(row["reason"], str):
        raise SchemaError("reason must be str")


def validate_report(report: dict[str, Any]) -> None:
    if not isinstance(report, dict):
        raise SchemaError("report must be dict")
    _req(report, "decision", str)
    if report["decision"] not in DECISIONS:
        raise SchemaError(f"invalid decision: {report['decision']}")
    money = _req(report, "money", dict)
    if "face_value_amount" not in money:
        raise SchemaError("money.face_value_amount missing")
    if not isinstance(money["face_value_amount"], (int, float)):
        raise SchemaError("money.face_value_amount must be number")
    _req(report, "ledger_row", dict)
    validate_ledger_item(report["ledger_row"])
    _req(report, "safety", dict)
    safety = report["safety"]
    for k in ("auto_send_email", "never_invent_discount_or_eta", "never_mutate_checkout_or_order"):
        if k in safety and not isinstance(safety[k], bool):
            raise SchemaError(f"safety.{k} must be bool")


def validate_queue_row(row: dict[str, Any]) -> None:
    if not isinstance(row, dict):
        raise SchemaError("queue row must be dict")
    _req(row, "checkout_id", str)
    status = _req(row, "status", str)
    if status not in QUEUE_STATUSES:
        raise SchemaError(f"invalid queue status: {status}")
    _req(row, "created_at", str)
    _req(row, "updated_at", str)
    if "decision" in row and row["decision"] is not None:
        if row["decision"] not in DECISIONS:
            raise SchemaError(f"invalid queue decision: {row['decision']}")
    if "face_usd" in row and row["face_usd"] is not None:
        if not isinstance(row["face_usd"], (int, float)):
            raise SchemaError("face_usd must be number")


def validate_audit_event(row: dict[str, Any]) -> None:
    if not isinstance(row, dict):
        raise SchemaError("audit event must be dict")
    _req(row, "ts", str)
    _req(row, "action", str)
    if not row["action"]:
        raise SchemaError("action must be non-empty")
    # detail_json may be str or already parsed
    if "detail_json" in row and row["detail_json"] is not None:
        dj = row["detail_json"]
        if isinstance(dj, str):
            try:
                json.loads(dj)
            except json.JSONDecodeError as e:
                raise SchemaError(f"detail_json not valid JSON: {e}") from e
        elif not isinstance(dj, dict):
            raise SchemaError("detail_json must be str or dict")


def load_json_schema(name: str) -> dict[str, Any]:
    path = SCHEMA_DIR / name
    return json.loads(path.read_text(encoding="utf-8"))
