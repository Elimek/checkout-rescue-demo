"""pull → score → upsert → enqueue (idempotent)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import draft as draft_mod
from . import score as score_mod
from .config import db_path, drafts_dir, load_config, payloads_dir, runs_dir
from .store import Store


def _utc_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"run_{stamp}_{uuid.uuid4().hex[:6]}"


def _unwrap_checkout(obj: dict[str, Any]) -> dict[str, Any]:
    if "data" in obj and isinstance(obj["data"], dict) and "node" in obj["data"]:
        return obj["data"]["node"]
    if "node" in obj and isinstance(obj["node"], dict):
        return obj["node"]
    return obj


def load_checkouts_from_dir(
    from_dir: Path, batch_cap: int | None = None
) -> tuple[list[tuple[Path, dict[str, Any]]], list[dict[str, Any]]]:
    """Load checkout-*.json snapshots. Returns (pairs, errors). Never raises on bad files."""
    from_dir = Path(from_dir)
    paths = sorted(from_dir.glob("checkout-*.json"))
    out: list[tuple[Path, dict[str, Any]]] = []
    errors: list[dict[str, Any]] = []
    if paths:
        for p in paths:
            try:
                raw = p.read_text(encoding="utf-8")
                obj = json.loads(raw)
                if not isinstance(obj, dict):
                    errors.append(
                        {
                            "path": str(p),
                            "error": f"JSON root must be object, got {type(obj).__name__}",
                        }
                    )
                    continue
                node = _unwrap_checkout(obj)
                if not isinstance(node, dict):
                    errors.append(
                        {
                            "path": str(p),
                            "error": f"checkout node must be object, got {type(node).__name__}",
                        }
                    )
                    continue
                out.append((p, node))
            except Exception as e:  # noqa: BLE001 — harness requires no-crash ingest
                errors.append({"path": str(p), "error": f"{type(e).__name__}: {e}"})
    else:
        batch = from_dir / "abandoned-checkouts-batch.json"
        if batch.exists():
            try:
                data = json.loads(batch.read_text(encoding="utf-8"))
                nodes = (
                    data.get("nodes")
                    or data.get("data", {}).get("abandonedCheckouts", {}).get("nodes")
                    or []
                )
                for i, node in enumerate(nodes):
                    if not isinstance(node, dict):
                        errors.append(
                            {
                                "path": str(batch),
                                "error": f"node[{i}] not object",
                            }
                        )
                        continue
                    out.append((batch, node))
            except Exception as e:  # noqa: BLE001
                errors.append({"path": str(batch), "error": f"{type(e).__name__}: {e}"})
    if batch_cap is not None:
        out = out[: int(batch_cap)]
    return out, errors


def copy_payload(
    payloads_root: Path, checkout_id: str, checkout: dict[str, Any]
) -> Path:
    payloads_root.mkdir(parents=True, exist_ok=True)
    dest = payloads_root / f"{checkout_id}.json"
    dest.write_text(
        json.dumps(checkout, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return dest


AUTO_SKIP_NOTES = {
    "skip_official_sent": "official mail already SENT — do not stack a follow-up",
    "skip_cooling": "still in official-email cooling window",
    "skip_recovered": "checkout recovered (completedAt / recovery_state)",
    "skip_no_contact": "no customer email — cannot follow up",
    "skip_unsellable": "unsellable or zero/missing total — not a follow-up candidate",
}

# Queue statuses that are still unsent and may be auto-downgraded to skipped
# when a re-ingest scores a non-enqueue decision (e.g. official mail SENT).
AUTO_SKIP_QUEUE_STATUSES = frozenset({"pending_review", "approved"})


def run_pipeline(
    *,
    from_dir: Path,
    cfg: dict[str, Any] | None = None,
    store: Store | None = None,
    now=None,
) -> dict[str, Any]:
    """Full offline run: pull dir → score → upsert → enqueue new/upgraded.

    On re-ingest, pending_review / approved (unsent) rows whose new decision is
    not enqueueable are auto-marked skipped (official SENT / cooling / recovered
    / other skip_*). Rows already marked sent are left untouched.
    """
    cfg = cfg or load_config()
    own_store = store is None
    store = store or Store(db_path(cfg))
    run_id = _utc_run_id()
    source = f"dir:{Path(from_dir).resolve()}"
    store.start_run(run_id, source)

    batch_cap = cfg.get("batch_cap")
    pairs, load_errors = load_checkouts_from_dir(Path(from_dir), batch_cap=batch_cap)
    enqueue_set = set(cfg.get("enqueue_decisions") or ["rescue_ready", "rescue_caution"])

    reports: list[dict[str, Any]] = []
    stats = {
        "ingested": 0,
        "ingest_errors": 0,
        "score_errors": 0,
        "new": 0,
        "updated": 0,
        "enqueued": 0,
        "queue_exists": 0,
        "queue_reopened": 0,
        "skipped_decision": 0,
        "upgraded_enqueue": 0,
        "queue_auto_skipped": 0,
    }

    for err in load_errors:
        stats["ingest_errors"] += 1
        store.audit(action="ingest_error", run_id=run_id, detail=err)

    pay_root = payloads_dir(cfg)
    dft_root = drafts_dir(cfg)

    for _src_path, checkout in pairs:
        stats["ingested"] += 1
        try:
            report = score_mod.score_checkout(checkout, cfg, now=now)
        except Exception as e:  # noqa: BLE001 — fuzz must not crash the run
            stats["score_errors"] += 1
            store.audit(
                action="score_error",
                run_id=run_id,
                detail={"path": str(_src_path), "error": f"{type(e).__name__}: {e}"},
            )
            continue

        cid = (report.get("checkout") or {}).get(
            "numeric_id"
        ) or score_mod.normalize_checkout_id(checkout)
        if not cid:
            cid = f"unknown_{stats['ingested']}"
        decision = report.get("decision") or "skip_unsellable"
        money = report.get("money") or {}
        face = float(money.get("face_value_amount") or 0)
        email_masked = (report.get("checkout") or {}).get("customer_email_masked")

        payload = copy_payload(pay_root, cid, checkout)
        draft_path = draft_mod.write_draft(dft_root, cid, report)

        prev = store.get_checkout(cid)
        prev_decision = prev.get("decision") if prev else None
        kind = store.upsert_checkout(
            checkout_id=cid,
            face_usd=face,
            decision=decision,
            email_masked=email_masked,
            payload_path=str(payload),
            status="scored",
            report_json=json.dumps(report, ensure_ascii=False),
            run_id=run_id,
        )
        stats["new" if kind == "new" else "updated"] += 1
        reports.append(report)

        if decision not in enqueue_set:
            stats["skipped_decision"] += 1
            q_existing = store.get_queue_item(cid)
            if q_existing and q_existing["status"] in AUTO_SKIP_QUEUE_STATUSES:
                note = AUTO_SKIP_NOTES.get(
                    decision, f"decision is {decision} — not a follow-up candidate"
                )
                store.mark_queue(
                    cid,
                    "skipped",
                    note=note,
                    run_id=run_id,
                    decision=decision,
                    face_usd=face,
                )
                store.audit(
                    action="queue_auto_skipped",
                    run_id=run_id,
                    checkout_id=cid,
                    detail={
                        "from": q_existing["status"],
                        "to": "skipped",
                        "decision": decision,
                        "note": note,
                    },
                )
                stats["queue_auto_skipped"] += 1
            continue

        upgraded = False
        if prev_decision and prev_decision != decision:
            if score_mod.decision_rank(cfg, decision) > score_mod.decision_rank(
                cfg, prev_decision
            ):
                upgraded = True

        q_existing = store.get_queue_item(cid)
        if q_existing is None:
            store.enqueue(
                checkout_id=cid,
                draft_path=str(draft_path) if draft_path else None,
                decision=decision,
                face_usd=face,
                run_id=run_id,
            )
            stats["enqueued"] += 1
            if upgraded:
                stats["upgraded_enqueue"] += 1
        else:
            action = store.enqueue(
                checkout_id=cid,
                draft_path=str(draft_path) if draft_path else None,
                decision=decision,
                face_usd=face,
                run_id=run_id,
                force_pending=upgraded,
            )
            if action == "reopened":
                stats["queue_reopened"] += 1
            else:
                stats["queue_exists"] += 1

    ledger = score_mod.build_ledger(reports, cfg)
    totals = {
        **stats,
        "checkouts_scored": ledger.get("checkouts_scored"),
        "rescue_ready_count": ledger.get("rescue_ready_count"),
        "rescue_caution_count": ledger.get("rescue_caution_count"),
        "skip_no_contact_count": ledger.get("skip_no_contact_count"),
        "skip_unsellable_count": ledger.get("skip_unsellable_count"),
        "skip_cooling_count": ledger.get("skip_cooling_count"),
        "skip_official_sent_count": ledger.get("skip_official_sent_count"),
        "skip_recovered_count": ledger.get("skip_recovered_count"),
        "official_miss_count": ledger.get("official_miss_count"),
        "official_monitor": ledger.get("official_monitor"),
        "drafts_ready_count": ledger.get("drafts_ready_count"),
        "total_face_usd": ledger.get("total_face_usd"),
        "conservative_recover_band_usd": ledger.get("conservative_recover_band_usd"),
    }
    store.finish_run(run_id, totals)

    rdir = runs_dir(cfg) / run_id
    rdir.mkdir(parents=True, exist_ok=True)
    (rdir / "ledger.json").write_text(
        json.dumps(ledger, indent=2, ensure_ascii=False) + "\n"
    )
    (rdir / "ledger.md").write_text(score_mod.ledger_markdown(ledger, cfg))
    (rdir / "totals.json").write_text(json.dumps(totals, indent=2) + "\n")
    (rdir / "reports.json").write_text(
        json.dumps(reports, indent=2, ensure_ascii=False) + "\n"
    )

    monitor = totals.get("official_monitor") or {}
    headline = {
        "run_id": run_id,
        "source": source,
        "checkouts_scored": totals["checkouts_scored"],
        "ready": totals["rescue_ready_count"],
        "caution": totals["rescue_caution_count"],
        "total_face_usd": totals["total_face_usd"],
        "enqueued": stats["enqueued"],
        "queue_exists": stats["queue_exists"],
        "queue_auto_skipped": stats["queue_auto_skipped"],
        "ingest_errors": stats["ingest_errors"],
        "pending_review": store.queue_counts().get("pending_review", 0),
        "cooling": monitor.get("cooling", totals.get("skip_cooling_count") or 0),
        "official_sent": monitor.get("official_sent", totals.get("skip_official_sent_count") or 0),
        "official_miss": monitor.get("official_miss", totals.get("official_miss_count") or 0),
        "recovered": monitor.get("recovered", totals.get("skip_recovered_count") or 0),
        "runs_dir": str(rdir),
    }

    if own_store:
        store.close()
    return {"run_id": run_id, "totals": totals, "ledger": ledger, "headline": headline}


def format_headline(h: dict[str, Any]) -> str:
    return (
        f"run={h['run_id']} scored={h['checkouts_scored']} "
        f"ready={h['ready']} caution={h['caution']} "
        f"face_usd={h['total_face_usd']} enqueued={h['enqueued']} "
        f"pending_review={h['pending_review']} (idempotent_exists={h['queue_exists']}) "
        f"cooling={h.get('cooling', 0)} official_sent={h.get('official_sent', 0)} "
        f"official_miss={h.get('official_miss', 0)} recovered={h.get('recovered', 0)} "
        f"auto_skipped={h.get('queue_auto_skipped', 0)}"
    )
