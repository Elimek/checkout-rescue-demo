"""SQLite state: runs, checkouts, queue, audit_events."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .state_machine import QUEUE_STATUSES, assert_queue_transition


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  source TEXT,
  totals_json TEXT
);

CREATE TABLE IF NOT EXISTS checkouts (
  checkout_id TEXT PRIMARY KEY,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  face_usd REAL,
  decision TEXT,
  email_masked TEXT,
  payload_path TEXT,
  status TEXT,
  report_json TEXT,
  last_run_id TEXT
);

CREATE TABLE IF NOT EXISTS queue (
  checkout_id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  draft_path TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  note TEXT,
  decision TEXT,
  face_usd REAL,
  FOREIGN KEY (checkout_id) REFERENCES checkouts(checkout_id)
);

CREATE TABLE IF NOT EXISTS audit_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  run_id TEXT,
  checkout_id TEXT,
  action TEXT NOT NULL,
  detail_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_queue_status ON queue(status);
CREATE INDEX IF NOT EXISTS idx_audit_checkout ON audit_events(checkout_id);
CREATE INDEX IF NOT EXISTS idx_audit_run ON audit_events(run_id);
CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, db: Path):
        self.db_path = Path(db)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    # --- runs ---
    def start_run(self, run_id: str, source: str) -> None:
        self._conn.execute(
            "INSERT INTO runs (run_id, started_at, source, totals_json) VALUES (?, ?, ?, ?)",
            (run_id, _utc_now(), source, json.dumps({})),
        )
        self._conn.commit()
        self.audit(action="run_started", run_id=run_id, detail={"source": source})

    def finish_run(self, run_id: str, totals: dict[str, Any]) -> None:
        self._conn.execute(
            "UPDATE runs SET finished_at = ?, totals_json = ? WHERE run_id = ?",
            (_utc_now(), json.dumps(totals), run_id),
        )
        self._conn.commit()
        self.audit(action="run_finished", run_id=run_id, detail=totals)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def latest_run_id(self) -> str | None:
        row = self._conn.execute(
            "SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        return row["run_id"] if row else None

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    # --- checkouts ---
    def get_checkout(self, checkout_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM checkouts WHERE checkout_id = ?", (checkout_id,)
        ).fetchone()
        return dict(row) if row else None

    def upsert_checkout(
        self,
        *,
        checkout_id: str,
        face_usd: float | None,
        decision: str,
        email_masked: str | None,
        payload_path: str | None,
        status: str,
        report_json: str,
        run_id: str,
    ) -> str:
        """Insert or update. Returns 'new' | 'updated'."""
        now = _utc_now()
        existing = self.get_checkout(checkout_id)
        if existing is None:
            self._conn.execute(
                """INSERT INTO checkouts
                   (checkout_id, first_seen_at, last_seen_at, face_usd, decision,
                    email_masked, payload_path, status, report_json, last_run_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    checkout_id,
                    now,
                    now,
                    face_usd,
                    decision,
                    email_masked,
                    payload_path,
                    status,
                    report_json,
                    run_id,
                ),
            )
            self._conn.commit()
            self.audit(
                action="checkout_new",
                run_id=run_id,
                checkout_id=checkout_id,
                detail={"decision": decision, "face_usd": face_usd},
            )
            return "new"
        self._conn.execute(
            """UPDATE checkouts SET last_seen_at = ?, face_usd = ?, decision = ?,
               email_masked = ?, payload_path = ?, status = ?, report_json = ?, last_run_id = ?
               WHERE checkout_id = ?""",
            (
                now,
                face_usd,
                decision,
                email_masked,
                payload_path,
                status,
                report_json,
                run_id,
                checkout_id,
            ),
        )
        self._conn.commit()
        self.audit(
            action="checkout_updated",
            run_id=run_id,
            checkout_id=checkout_id,
            detail={
                "decision": decision,
                "face_usd": face_usd,
                "prev_decision": existing.get("decision"),
            },
        )
        return "updated"

    def checkouts_for_run(self, run_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM checkouts WHERE last_run_id = ? ORDER BY face_usd DESC",
            (run_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def all_checkouts(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM checkouts ORDER BY last_seen_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    # --- queue ---
    def get_queue_item(self, checkout_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM queue WHERE checkout_id = ?", (checkout_id,)
        ).fetchone()
        return dict(row) if row else None

    def enqueue(
        self,
        *,
        checkout_id: str,
        draft_path: str | None,
        decision: str,
        face_usd: float | None,
        run_id: str | None = None,
        force_pending: bool = False,
    ) -> str:
        """
        Create pending_review row if absent.
        If exists: never duplicate. Optionally bump to pending_review on decision upgrade
        when force_pending and current status is skipped/expired (not sent/approved).
        Returns 'enqueued' | 'exists' | 'reopened'.
        """
        now = _utc_now()
        existing = self.get_queue_item(checkout_id)
        if existing is None:
            self._conn.execute(
                """INSERT INTO queue
                   (checkout_id, status, draft_path, created_at, updated_at, note, decision, face_usd)
                   VALUES (?, 'pending_review', ?, ?, ?, NULL, ?, ?)""",
                (checkout_id, draft_path, now, now, decision, face_usd),
            )
            self._conn.commit()
            self.audit(
                action="queue_enqueued",
                run_id=run_id,
                checkout_id=checkout_id,
                detail={"decision": decision, "face_usd": face_usd, "draft_path": draft_path},
            )
            return "enqueued"
        # update draft/decision metadata but keep status unless reopen
        new_status = existing["status"]
        action = "exists"
        if force_pending and existing["status"] in {"skipped", "expired"}:
            new_status = "pending_review"
            action = "reopened"
        self._conn.execute(
            """UPDATE queue SET draft_path = ?, updated_at = ?, decision = ?, face_usd = ?, status = ?
               WHERE checkout_id = ?""",
            (draft_path or existing["draft_path"], now, decision, face_usd, new_status, checkout_id),
        )
        self._conn.commit()
        self.audit(
            action=f"queue_{action}",
            run_id=run_id,
            checkout_id=checkout_id,
            detail={"status": new_status, "decision": decision},
        )
        return action

    def mark_queue(
        self,
        checkout_id: str,
        status: str,
        note: str | None = None,
        run_id: str | None = None,
        *,
        decision: str | None = None,
        face_usd: float | None = None,
    ) -> None:
        if status not in QUEUE_STATUSES:
            raise ValueError(f"invalid queue status: {status}")
        now = _utc_now()
        existing = self.get_queue_item(checkout_id)
        if existing is None:
            raise KeyError(f"checkout not in queue: {checkout_id}")
        assert_queue_transition(existing["status"], status)
        sets = ["status = ?", "updated_at = ?", "note = COALESCE(?, note)"]
        params: list[Any] = [status, now, note]
        if decision is not None:
            sets.append("decision = ?")
            params.append(decision)
        if face_usd is not None:
            sets.append("face_usd = ?")
            params.append(face_usd)
        params.append(checkout_id)
        self._conn.execute(
            f"UPDATE queue SET {', '.join(sets)} WHERE checkout_id = ?",
            params,
        )
        self._conn.commit()
        self.audit(
            action="queue_mark",
            run_id=run_id,
            checkout_id=checkout_id,
            detail={
                "from": existing["status"],
                "to": status,
                "note": note,
                "decision": decision if decision is not None else existing.get("decision"),
            },
        )

    def list_queue(self, status: str | None = None) -> list[dict[str, Any]]:
        if status:
            rows = self._conn.execute(
                "SELECT * FROM queue WHERE status = ? ORDER BY face_usd DESC, created_at ASC",
                (status,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM queue ORDER BY face_usd DESC, created_at ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def queue_counts(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT status, COUNT(*) AS n FROM queue GROUP BY status"
        ).fetchall()
        return {r["status"]: r["n"] for r in rows}

    # --- audit ---
    def audit(
        self,
        *,
        action: str,
        detail: dict[str, Any] | None = None,
        run_id: str | None = None,
        checkout_id: str | None = None,
    ) -> None:
        self._conn.execute(
            """INSERT INTO audit_events (ts, run_id, checkout_id, action, detail_json)
               VALUES (?, ?, ?, ?, ?)""",
            (_utc_now(), run_id, checkout_id, action, json.dumps(detail or {})),
        )
        self._conn.commit()

    def list_audit(
        self,
        *,
        checkout_id: str | None = None,
        run_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        q = "SELECT * FROM audit_events WHERE 1=1"
        params: list[Any] = []
        if checkout_id:
            q += " AND checkout_id = ?"
            params.append(checkout_id)
        if run_id:
            q += " AND run_id = ?"
            params.append(run_id)
        q += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = self._conn.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    def status_headline(self) -> dict[str, Any]:
        qc = self.queue_counts()
        n_checkouts = self._conn.execute("SELECT COUNT(*) AS n FROM checkouts").fetchone()["n"]
        face = self._conn.execute(
            "SELECT COALESCE(SUM(face_usd), 0) AS s FROM checkouts WHERE decision IN ('rescue_ready','rescue_caution')"
        ).fetchone()["s"]
        pending_face = self._conn.execute(
            "SELECT COALESCE(SUM(face_usd), 0) AS s FROM queue WHERE status = 'pending_review'"
        ).fetchone()["s"]
        latest = self.latest_run_id()
        return {
            "checkouts": n_checkouts,
            "queue": qc,
            "pending_review": qc.get("pending_review", 0),
            "face_usd_all_recoverable": round(float(face or 0), 2),
            "pending_face_usd": round(float(pending_face or 0), 2),
            "latest_run_id": latest,
            "db": str(self.db_path),
        }
