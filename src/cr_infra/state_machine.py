"""Queue status state machine for Checkout Rescue.

Legal transitions (human-driven; agent never auto-sends):

  pending_review → approved | sent | skipped | expired
  approved       → sent | skipped | pending_review | expired
  sent           → (terminal; same-status no-op only)
  skipped        → pending_review | expired
  expired        → pending_review

Same-status marks are allowed (idempotent no-op).
Illegal transitions raise ValueError.
"""
from __future__ import annotations

QUEUE_STATUSES = frozenset(
    {"pending_review", "approved", "sent", "skipped", "expired"}
)

# from → allowed to
QUEUE_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending_review": frozenset({"approved", "sent", "skipped", "expired", "pending_review"}),
    "approved": frozenset({"sent", "skipped", "pending_review", "expired", "approved"}),
    "sent": frozenset({"sent"}),  # terminal
    "skipped": frozenset({"pending_review", "expired", "skipped"}),
    "expired": frozenset({"pending_review", "expired"}),
}


def assert_queue_transition(from_status: str, to_status: str) -> None:
    if to_status not in QUEUE_STATUSES:
        raise ValueError(f"invalid queue status: {to_status}")
    if from_status not in QUEUE_STATUSES:
        raise ValueError(f"invalid current queue status: {from_status}")
    allowed = QUEUE_TRANSITIONS.get(from_status, frozenset())
    if to_status not in allowed:
        raise ValueError(
            f"illegal queue transition: {from_status} → {to_status} "
            f"(allowed: {sorted(allowed - {from_status}) or 'none — terminal'})"
        )
