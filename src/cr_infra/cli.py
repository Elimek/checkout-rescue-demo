"""Checkout Rescue infra CLI — cr init|run|queue|ledger|audit|status|eval|test."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from datetime import datetime, timezone

from .config import (
    REPO_ROOT,
    db_path,
    drafts_dir,
    ingest_dir,
    load_config,
    payloads_dir,
    runs_dir,
)
from .pipeline import format_headline, run_pipeline
from .score import build_ledger, ledger_markdown
from .store import Store


def _cfg(args: argparse.Namespace) -> dict[str, Any]:
    path = getattr(args, "config", None)
    return load_config(Path(path) if path else None)


def _parse_now(value: str | None) -> datetime | None:
    """Parse an optional --now timestamp (ISO-8601, Z or offset)."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise SystemExit(f"invalid --now (use ISO-8601, e.g. 2026-11-10T08:00:00Z): {e}") from e
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _resolve_run_id(store: Store, run: str | None) -> str:
    if not run or run == "latest":
        rid = store.latest_run_id()
        if not rid:
            raise SystemExit("no runs yet — run `cr run --from-dir …` first")
        return rid
    return run



def _ensure_runtime(cfg: dict[str, Any]) -> None:
    for d in (
        Path(cfg["_repo_root"]) / "data",
        payloads_dir(cfg),
        drafts_dir(cfg),
        ingest_dir(cfg),
        runs_dir(cfg),
    ):
        d.mkdir(parents=True, exist_ok=True)
    Store(db_path(cfg)).close()


def cmd_init(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    _ensure_runtime(cfg)
    with Store(db_path(cfg)) as store:
        store.audit(action="init", detail={"db": str(db_path(cfg))})
    print(f"initialized db={db_path(cfg)}")
    print(f"payloads={payloads_dir(cfg)}")
    print(f"drafts={drafts_dir(cfg)}")
    print(f"ingest={ingest_dir(cfg)}")
    print(f"runs={runs_dir(cfg)}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    _ensure_runtime(cfg)
    from_dir = Path(args.from_dir)
    if not from_dir.exists():
        print(f"from-dir not found: {from_dir}", file=sys.stderr)
        return 2
    result = run_pipeline(from_dir=from_dir, cfg=cfg, now=_parse_now(getattr(args, "now", None)))
    print(format_headline(result["headline"]))
    return 0


def cmd_pull(args: argparse.Namespace) -> int:
    """Alias: ingest+score+enqueue (same as run for file sources)."""
    return cmd_run(args)


def cmd_score(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    with Store(db_path(cfg)) as store:
        rid = _resolve_run_id(store, args.run)
        run = store.get_run(rid)
        if not run:
            print(f"run not found: {rid}", file=sys.stderr)
            return 2
        totals = json.loads(run.get("totals_json") or "{}")
        print(json.dumps({"run_id": rid, "totals": totals}, indent=2))
        rdir = runs_dir(cfg) / rid
        if (rdir / "ledger.md").exists():
            print("---")
            print((rdir / "ledger.md").read_text(encoding="utf-8")[:2000])
    return 0


def cmd_enqueue(args: argparse.Namespace) -> int:
    """Re-enqueue recoverable checkouts from a prior run that somehow lack queue rows."""
    cfg = _cfg(args)
    enqueue_set = set(cfg.get("enqueue_decisions") or ["rescue_ready", "rescue_caution"])
    with Store(db_path(cfg)) as store:
        rid = _resolve_run_id(store, args.run)
        n = 0
        for row in store.checkouts_for_run(rid):
            if row["decision"] not in enqueue_set:
                continue
            if store.get_queue_item(row["checkout_id"]):
                continue
            report = json.loads(row.get("report_json") or "{}")
            draft_path = drafts_dir(cfg) / f"{row['checkout_id']}.txt"
            store.enqueue(
                checkout_id=row["checkout_id"],
                draft_path=str(draft_path) if draft_path.exists() else None,
                decision=row["decision"],
                face_usd=row.get("face_usd"),
                run_id=rid,
            )
            n += 1
        print(f"enqueued_new={n} run={rid} pending={store.queue_counts().get('pending_review', 0)}")
    return 0


def cmd_queue_list(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    with Store(db_path(cfg)) as store:
        rows = store.list_queue(status=args.status)
        if args.json:
            print(json.dumps(rows, indent=2, ensure_ascii=False))
            return 0
        print(f"queue count={len(rows)} status_filter={args.status or 'ALL'}")
        for r in rows:
            print(
                f"  {r['checkout_id']}  {r['status']:15}  "
                f"face={r.get('face_usd')}  decision={r.get('decision')}  "
                f"draft={r.get('draft_path') or '-'}"
            )
    return 0


def cmd_queue_mark(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    with Store(db_path(cfg)) as store:
        try:
            store.mark_queue(args.checkout_id, args.status, note=args.note)
        except (KeyError, ValueError) as e:
            print(str(e), file=sys.stderr)
            return 2
        item = store.get_queue_item(args.checkout_id)
        print(
            f"marked checkout={args.checkout_id} status={item['status']} note={item.get('note')}"
        )
    return 0


def cmd_ledger(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    with Store(db_path(cfg)) as store:
        rid = _resolve_run_id(store, args.run)
        rdir = runs_dir(cfg) / rid
        if args.format == "json":
            path = rdir / "ledger.json"
            if path.exists():
                print(path.read_text(encoding="utf-8"))
            else:
                # rebuild from checkouts for run
                reports = []
                for row in store.checkouts_for_run(rid):
                    if row.get("report_json"):
                        reports.append(json.loads(row["report_json"]))
                print(json.dumps(build_ledger(reports, cfg), indent=2, ensure_ascii=False))
        else:
            path = rdir / "ledger.md"
            if path.exists():
                print(path.read_text(encoding="utf-8"))
            else:
                reports = []
                for row in store.checkouts_for_run(rid):
                    if row.get("report_json"):
                        reports.append(json.loads(row["report_json"]))
                print(ledger_markdown(build_ledger(reports, cfg), cfg))
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    with Store(db_path(cfg)) as store:
        rows = store.list_audit(
            checkout_id=args.checkout, run_id=args.run, limit=args.limit
        )
        if args.json:
            print(json.dumps(rows, indent=2, ensure_ascii=False))
            return 0
        for r in rows:
            detail = r.get("detail_json") or "{}"
            print(
                f"{r['ts']}  #{r['id']}  {r['action']:20}  "
                f"checkout={r.get('checkout_id') or '-'}  run={r.get('run_id') or '-'}  {detail}"
            )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = _cfg(args)
    with Store(db_path(cfg)) as store:
        h = store.status_headline()
        if args.json:
            print(json.dumps(h, indent=2))
            return 0
        print(
            f"db={h['db']}\n"
            f"checkouts={h['checkouts']}  pending_review={h['pending_review']}  "
            f"pending_face_usd={h['pending_face_usd']}  "
            f"face_usd_all_recoverable={h['face_usd_all_recoverable']}\n"
            f"queue={h['queue']}  latest_run={h['latest_run_id']}"
        )
    return 0



def cmd_eval(args: argparse.Namespace) -> int:
    """Offline golden+redlines+schema+state+failure scorecard."""
    from .eval import run_eval

    return run_eval()


def cmd_test(args: argparse.Namespace) -> int:
    """unittest discover + eval scorecard (one-command gate)."""
    from .eval import run_test_gate

    return run_test_gate()


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="cr",
        description="Checkout Rescue infra — schedule→score→queue→audit (never auto-send)",
    )
    ap.add_argument("--config", help="Path to config JSON (default: config/default.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="Create data dirs + SQLite schema")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("run", help="pull+score+enqueue from a snapshot directory")
    p.add_argument("--from-dir", required=True, help="Dir with checkout-*.json")
    p.add_argument(
        "--now",
        default=None,
        help="Freeze the scorer clock (ISO-8601, e.g. 2026-11-10T08:00:00Z) so demo fixtures stay reproducible",
    )
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("pull", help="Same as run for file ingest (offline)")
    p.add_argument("--from-dir", required=True)
    p.add_argument("--now", default=None, help="Same as run --now")
    p.set_defaults(func=cmd_pull)

    p = sub.add_parser("score", help="Show scored totals for a run")
    p.add_argument("--run", default="latest")
    p.set_defaults(func=cmd_score)

    p = sub.add_parser("enqueue", help="Backfill queue rows for a run")
    p.add_argument("--run", default="latest")
    p.set_defaults(func=cmd_enqueue)

    pq = sub.add_parser("queue", help="Human review queue")
    qsub = pq.add_subparsers(dest="queue_cmd", required=True)
    pl = qsub.add_parser("list")
    pl.add_argument("--status", default=None)
    pl.add_argument("--json", action="store_true")
    pl.set_defaults(func=cmd_queue_list)
    pm = qsub.add_parser("mark")
    pm.add_argument("checkout_id")
    pm.add_argument(
        "--status",
        required=True,
        choices=["pending_review", "approved", "sent", "skipped", "expired"],
    )
    pm.add_argument("--note", default=None)
    pm.set_defaults(func=cmd_queue_mark)

    p = sub.add_parser("ledger", help="Print ledger for a run")
    p.add_argument("--run", default="latest")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.set_defaults(func=cmd_ledger)

    p = sub.add_parser("audit", help="Show audit trail")
    p.add_argument("--checkout", default=None)
    p.add_argument("--run", default=None)
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("status", help="Headline counts")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser(
        "eval",
        help="Offline harness scorecard (golden+redlines+schema+state+failure+audit)",
    )
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser(
        "test",
        help="One-command gate: unittest + eval (exit non-zero on any fail)",
    )
    p.set_defaults(func=cmd_test)

    return ap


def main(argv: list[str] | None = None) -> int:
    # Allow `python -m cr_infra.cli` and ensure package imports when run from bin/
    if str(REPO_ROOT / "src") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "src"))
    ap = build_parser()
    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
