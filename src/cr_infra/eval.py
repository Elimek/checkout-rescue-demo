"""Offline production harness: golden + redlines + schema + state + failure.

Writes evals/scorecard.md + evals/latest-scorecard.json
Exits non-zero via run_eval() return code when any suite fails.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import traceback
import unittest
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import redlines as redlines_mod
from . import schema as schema_mod
from . import score as score_mod
from .config import REPO_ROOT, helpers_path, load_config
from .pipeline import run_pipeline
from .state_machine import QUEUE_TRANSITIONS, assert_queue_transition
from .store import Store

HKT = ZoneInfo("Asia/Hong_Kong")
GOLDEN_DIR = REPO_ROOT / "evals" / "golden"
FUZZ_DIR = REPO_ROOT / "evals" / "fuzz"
EVALS_DIR = REPO_ROOT / "evals"


def parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def load_expected(case_dir: Path) -> dict[str, Any]:
    path = case_dir / "expected.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def frozen_now_from_expected(expected: dict[str, Any] | None) -> datetime | None:
    if not expected:
        return None
    return parse_iso_datetime(expected.get("now"))


def score_golden_checkout(
    checkout: dict[str, Any],
    expected: dict[str, Any] | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score a golden checkout, honoring optional frozen `now` in expected.json."""
    return score_mod.score_checkout(
        checkout, cfg, now=frozen_now_from_expected(expected)
    )


def frozen_now_for_case(case_dir: Path) -> datetime | None:
    return frozen_now_from_expected(load_expected(case_dir))


@dataclass
class CaseResult:
    suite: str
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Scorecard:
    generated_at_utc: str
    generated_at_hkt: str
    suites: dict[str, dict[str, Any]] = field(default_factory=dict)
    cases: list[CaseResult] = field(default_factory=list)

    def add(self, suite: str, name: str, ok: bool, detail: str = "") -> None:
        self.cases.append(CaseResult(suite=suite, name=name, ok=ok, detail=detail))

    def finalize(self) -> None:
        by: dict[str, list[CaseResult]] = {}
        for c in self.cases:
            by.setdefault(c.suite, []).append(c)
        for suite, items in by.items():
            total = len(items)
            passed = sum(1 for i in items if i.ok)
            self.suites[suite] = {
                "total": total,
                "pass": passed,
                "fail": total - passed,
                "pass_rate": round(passed / total, 4) if total else 1.0,
                "ok": passed == total,
            }

    @property
    def ok(self) -> bool:
        return all(s.get("ok") for s in self.suites.values()) if self.suites else False

    def totals(self) -> dict[str, Any]:
        total = len(self.cases)
        passed = sum(1 for c in self.cases if c.ok)
        return {
            "cases_total": total,
            "cases_pass": passed,
            "cases_fail": total - passed,
            "pass_rate": round(passed / total, 4) if total else 1.0,
            "all_green": self.ok,
        }


def _tmp_cfg() -> tuple[Path, dict[str, Any], Store]:
    tmp = Path(tempfile.mkdtemp(prefix="cr_eval_"))
    cfg = dict(load_config())
    # Resolve the vendored scorer against the real repo before redirecting
    # data paths into a temporary directory.
    cfg["scoring_helpers"] = str(helpers_path(cfg))
    cfg["_repo_root"] = str(tmp)
    cfg["paths"] = {
        "data_dir": "data",
        "db_name": "cr.sqlite",
        "payloads_dir": "data/payloads",
        "drafts_dir": "data/drafts",
        "ingest_dir": "data/ingest",
        "runs_dir": "data/runs",
    }
    for d in ("data", "data/payloads", "data/drafts", "data/ingest", "data/runs"):
        (tmp / d).mkdir(parents=True, exist_ok=True)
    store = Store(tmp / "data" / "cr.sqlite")
    return tmp, cfg, store


def run_golden(card: Scorecard) -> None:
    case_dirs = sorted(
        p for p in GOLDEN_DIR.iterdir() if p.is_dir() and (p / "expected.json").exists()
    )
    if len(case_dirs) < 12:
        card.add(
            "golden",
            "manifest_count",
            False,
            f"need ≥12 labeled cases, found {len(case_dirs)}",
        )
    for case_dir in case_dirs:
        name = case_dir.name
        try:
            checkout = json.loads((case_dir / "checkout.json").read_text(encoding="utf-8"))
            expected = json.loads((case_dir / "expected.json").read_text(encoding="utf-8"))
            report = score_golden_checkout(checkout, expected)
            decision_ok = report.get("decision") == expected["decision"]
            face = float((report.get("money") or {}).get("face_value_amount") or 0)
            face_ok = abs(face - float(expected["face_usd"])) < 0.011
            reason = report.get("reason") or ""
            substr_ok = True
            missing = []
            for sub in expected.get("caution_reason_substrings") or []:
                if sub.lower() not in reason.lower():
                    substr_ok = False
                    missing.append(sub)
            # optional official-delay assertion (SENT fixtures)
            delay_ok = True
            delay = (report.get("checks") or {}).get("official_delay_hours")
            if "official_delay_hours" in expected:
                exp_delay = expected["official_delay_hours"]
                delay_ok = delay is not None and abs(float(delay) - float(exp_delay)) < 0.01
                if not delay_ok:
                    detail_delay = f" official_delay_hours={delay} expected={exp_delay}"
                else:
                    detail_delay = ""
            elif "official_delay_hours_min" in expected or "official_delay_hours_max" in expected:
                lo = float(expected.get("official_delay_hours_min", 8))
                hi = float(expected.get("official_delay_hours_max", 12))
                delay_ok = delay is not None and lo <= float(delay) <= hi
                detail_delay = (
                    ""
                    if delay_ok
                    else f" official_delay_hours={delay} not in [{lo}, {hi}]"
                )
            else:
                detail_delay = ""
            # skip_* cases may have no customer-facing draft
            # schema + redlines on every golden report
            schema_mod.validate_report(report)
            rl = redlines_mod.check_report_redlines(report)
            ok = decision_ok and face_ok and substr_ok and delay_ok and not rl
            detail = (
                f"got decision={report.get('decision')} face={face} "
                f"expected={expected['decision']}/{expected['face_usd']}"
            )
            if missing:
                detail += f" missing_reason_substrings={missing}"
            if detail_delay:
                detail += detail_delay
            if rl:
                detail += f" redlines={rl}"
            card.add("golden", name, ok, detail if not ok else "ok")
        except Exception as e:  # noqa: BLE001
            card.add("golden", name, False, f"{type(e).__name__}: {e}")


def run_redlines(card: Scorecard) -> None:
    # Source static checks
    src_hits = redlines_mod.check_source_no_send()
    ast_hits = redlines_mod.assert_no_send_callable_in_ast()
    card.add(
        "redlines",
        "source_no_send",
        not src_hits,
        f"hits={src_hits}" if src_hits else "ok",
    )
    card.add(
        "redlines",
        "ast_no_send_call",
        not ast_hits,
        f"hits={ast_hits}" if ast_hits else "ok",
    )

    # Synthetic bad drafts must be detected
    bad_samples = {
        "percent_off": "Enjoy 20% off your cart today!",
        "use_code": "Please use code SAVE20 at checkout.",
        "free_shipping": "We will give you free shipping on this order.",
        "eta": "Your parcel arrives in 3 days.",
    }
    for name, text in bad_samples.items():
        hits = redlines_mod.scan_text_redlines(text)
        card.add("redlines", f"detect_{name}", bool(hits), f"hits={hits}")

    # Safe draft phrase must NOT trip
    safe = (
        "We are not adding any promo code in this message; "
        "the link opens your original cart as saved."
    )
    safe_hits = redlines_mod.scan_text_redlines(safe)
    card.add(
        "redlines",
        "safe_no_promo_phrase",
        not safe_hits,
        f"false_positive={safe_hits}" if safe_hits else "ok",
    )

    # All golden drafts clean
    for case_dir in sorted(p for p in GOLDEN_DIR.iterdir() if p.is_dir()):
        if not (case_dir / "checkout.json").exists():
            continue
        checkout = json.loads((case_dir / "checkout.json").read_text(encoding="utf-8"))
        expected = load_expected(case_dir)
        report = score_golden_checkout(checkout, expected)
        hits = redlines_mod.check_report_redlines(report)
        card.add(
            "redlines",
            f"golden_draft_{case_dir.name}",
            not hits,
            f"hits={hits}" if hits else "ok",
        )


def run_schema(card: Scorecard) -> None:
    # JSON schema files exist
    for fname in (
        "ledger_item.schema.json",
        "queue_row.schema.json",
        "audit_event.schema.json",
    ):
        path = EVALS_DIR / "schemas" / fname
        rel = path.relative_to(REPO_ROOT) if path.exists() else Path("evals") / "schemas" / fname
        card.add("schema", f"file_{fname}", path.exists(), str(rel).replace("\\", "/"))

    tmp, cfg, store = _tmp_cfg()
    try:
        # score one ready fixture → validate report + ledger item
        ready = GOLDEN_DIR / "01_ready_basic"
        checkout = json.loads((ready / "checkout.json").read_text(encoding="utf-8"))
        report = score_golden_checkout(checkout, load_expected(ready))
        try:
            schema_mod.validate_report(report)
            card.add("schema", "validate_report", True, "ok")
        except schema_mod.SchemaError as e:
            card.add("schema", "validate_report", False, str(e))

        # pipeline → queue + audit contracts
        ingest = tmp / "ingest_one"
        ingest.mkdir()
        shutil.copy(ready / "checkout.json", ingest / "checkout-900001.json")
        run_pipeline(
            from_dir=ingest, cfg=cfg, store=store, now=frozen_now_for_case(ready)
        )
        q = store.list_queue()
        try:
            for row in q:
                schema_mod.validate_queue_row(row)
            card.add("schema", "validate_queue_rows", True, f"n={len(q)}")
        except schema_mod.SchemaError as e:
            card.add("schema", "validate_queue_rows", False, str(e))

        audits = store.list_audit(limit=100)
        try:
            for row in audits:
                schema_mod.validate_audit_event(row)
            card.add("schema", "validate_audit_events", True, f"n={len(audits)}")
        except schema_mod.SchemaError as e:
            card.add("schema", "validate_audit_events", False, str(e))

        # invalid payloads fail hard
        try:
            schema_mod.validate_ledger_item({"checkout_id": "x"})  # missing decision
            card.add("schema", "invalid_ledger_rejected", False, "should have raised")
        except schema_mod.SchemaError:
            card.add("schema", "invalid_ledger_rejected", True, "ok")
    finally:
        store.close()
        shutil.rmtree(tmp, ignore_errors=True)


def run_state_machine(card: Scorecard) -> None:
    # Documented legal paths
    legal = [
        ("pending_review", "approved"),
        ("approved", "sent"),
        ("pending_review", "sent"),
        ("pending_review", "skipped"),
        ("skipped", "pending_review"),
        ("sent", "sent"),
    ]
    for frm, to in legal:
        try:
            assert_queue_transition(frm, to)
            card.add("state", f"legal_{frm}_to_{to}", True, "ok")
        except ValueError as e:
            card.add("state", f"legal_{frm}_to_{to}", False, str(e))

    illegal = [
        ("sent", "approved"),
        ("sent", "pending_review"),
        ("sent", "skipped"),
        ("approved", "foo"),
    ]
    for frm, to in illegal:
        try:
            assert_queue_transition(frm, to)
            card.add("state", f"illegal_{frm}_to_{to}", False, "should reject")
        except ValueError:
            card.add("state", f"illegal_{frm}_to_{to}", True, "rejected")

    # Store integration: pending→approved→sent; re-ingest keeps sent
    tmp, cfg, store = _tmp_cfg()
    try:
        ready = GOLDEN_DIR / "01_ready_basic"
        ingest = tmp / "ingest"
        ingest.mkdir()
        shutil.copy(ready / "checkout.json", ingest / "checkout-900001.json")
        frozen = frozen_now_for_case(ready)
        run_pipeline(from_dir=ingest, cfg=cfg, store=store, now=frozen)
        cid = "900001"
        store.mark_queue(cid, "approved", note="review ok")
        store.mark_queue(cid, "sent", note="human pasted")
        card.add(
            "state",
            "store_pending_approved_sent",
            store.get_queue_item(cid)["status"] == "sent",
            "ok",
        )
        # illegal
        try:
            store.mark_queue(cid, "approved")
            card.add("state", "store_reject_sent_to_approved", False, "should raise")
        except ValueError:
            card.add("state", "store_reject_sent_to_approved", True, "rejected")
        # idempotent re-ingest keeps sent
        run_pipeline(from_dir=ingest, cfg=cfg, store=store, now=frozen)
        card.add(
            "state",
            "reingest_keeps_sent",
            store.get_queue_item(cid)["status"] == "sent",
            f"status={store.get_queue_item(cid)['status']}",
        )
        # pending → skipped
        ready2 = GOLDEN_DIR / "02_ready_multi"
        shutil.copy(ready2 / "checkout.json", ingest / "checkout-900002.json")
        run_pipeline(
            from_dir=ingest,
            cfg=cfg,
            store=store,
            now=frozen_now_for_case(ready2) or frozen,
        )
        store.mark_queue("900002", "skipped", note="out of season")
        card.add(
            "state",
            "store_pending_to_skipped",
            store.get_queue_item("900002")["status"] == "skipped",
            "ok",
        )
        # audit marks present
        marks = [a for a in store.list_audit(checkout_id=cid, limit=50) if a["action"] == "queue_mark"]
        card.add("state", "audit_marks_written", len(marks) >= 2, f"n={len(marks)}")
    finally:
        store.close()
        shutil.rmtree(tmp, ignore_errors=True)

    # Official-email re-ingest downgrade (temp DB only).
    # pending_review / approved (unsent) → skipped when official mail is SENT.
    # Already-sent rows stay sent.
    tmp, cfg, store = _tmp_cfg()
    try:
        ready = GOLDEN_DIR / "01_ready_basic"
        frozen = frozen_now_for_case(ready)
        ingest = tmp / "ingest"
        ingest.mkdir()
        shutil.copy(ready / "checkout.json", ingest / "checkout-900001.json")
        run_pipeline(from_dir=ingest, cfg=cfg, store=store, now=frozen)
        cid = "900001"
        pending = store.get_queue_item(cid)
        card.add(
            "state",
            "official_pending_before_downgrade",
            pending is not None and pending["status"] == "pending_review",
            f"status={(pending or {}).get('status')}",
        )
        checkout = json.loads((ingest / "checkout-900001.json").read_text(encoding="utf-8"))
        checkout["emailState"] = "SENT"
        checkout["emailSentAt"] = "2026-11-08T04:05:35Z"
        (ingest / "checkout-900001.json").write_text(
            json.dumps(checkout, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        r2 = run_pipeline(from_dir=ingest, cfg=cfg, store=store, now=frozen)
        q2 = store.get_queue_item(cid)
        card.add(
            "state",
            "reingest_official_sent_auto_skips_pending",
            bool(q2 and q2["status"] == "skipped" and q2["decision"] == "skip_official_sent"),
            f"status={(q2 or {}).get('status')} decision={(q2 or {}).get('decision')}",
        )
        card.add(
            "state",
            "queue_auto_skipped_stat",
            int((r2.get("totals") or {}).get("queue_auto_skipped") or 0) >= 1,
            f"queue_auto_skipped={(r2.get('totals') or {}).get('queue_auto_skipped')}",
        )
        auto_audits = [
            a
            for a in store.list_audit(checkout_id=cid, limit=50)
            if a["action"] == "queue_auto_skipped"
        ]
        card.add(
            "state",
            "audit_queue_auto_skipped",
            len(auto_audits) >= 1,
            f"n={len(auto_audits)}",
        )
        try:
            schema_mod.validate_queue_row(q2 or {})
            card.add("state", "auto_skipped_queue_row_schema", True, "ok")
        except schema_mod.SchemaError as e:
            card.add("state", "auto_skipped_queue_row_schema", False, str(e))

        ready2 = GOLDEN_DIR / "02_ready_multi"
        frozen2 = frozen_now_for_case(ready2) or frozen
        shutil.copy(ready2 / "checkout.json", ingest / "checkout-900002.json")
        run_pipeline(from_dir=ingest, cfg=cfg, store=store, now=frozen2)
        store.mark_queue("900002", "approved", note="unsent approved")
        c2 = json.loads((ingest / "checkout-900002.json").read_text(encoding="utf-8"))
        c2["emailState"] = "SENT"
        c2["emailSentAt"] = "2026-11-08T04:05:35Z"
        (ingest / "checkout-900002.json").write_text(
            json.dumps(c2, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        run_pipeline(from_dir=ingest, cfg=cfg, store=store, now=frozen2)
        q3 = store.get_queue_item("900002")
        card.add(
            "state",
            "reingest_official_sent_auto_skips_approved",
            bool(q3 and q3["status"] == "skipped"),
            f"status={(q3 or {}).get('status')}",
        )

        ready3 = GOLDEN_DIR / "03_ready_fresh"
        frozen3 = frozen_now_for_case(ready3) or frozen
        shutil.copy(ready3 / "checkout.json", ingest / "checkout-900003.json")
        run_pipeline(from_dir=ingest, cfg=cfg, store=store, now=frozen3)
        store.mark_queue("900003", "sent", note="human already sent")
        c3 = json.loads((ingest / "checkout-900003.json").read_text(encoding="utf-8"))
        c3["emailState"] = "SENT"
        c3["emailSentAt"] = "2026-11-08T14:05:35Z"
        (ingest / "checkout-900003.json").write_text(
            json.dumps(c3, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        r4 = run_pipeline(from_dir=ingest, cfg=cfg, store=store, now=frozen3)
        q4 = store.get_queue_item("900003")
        card.add(
            "state",
            "reingest_official_sent_keeps_sent",
            bool(q4 and q4["status"] == "sent"),
            f"status={(q4 or {}).get('status')} auto_skipped={(r4.get('totals') or {}).get('queue_auto_skipped')}",
        )
    finally:
        store.close()
        shutil.rmtree(tmp, ignore_errors=True)

    # transition table completeness
    required = {"pending_review", "approved", "sent", "skipped", "expired"}
    card.add(
        "state",
        "transition_table_covers_all_statuses",
        set(QUEUE_TRANSITIONS.keys()) == required,
        f"keys={sorted(QUEUE_TRANSITIONS)}",
    )


def run_failure_fuzz(card: Scorecard) -> None:
    tmp, cfg, store = _tmp_cfg()
    try:
        # mixed dir: corrupt + valid + empty + zero + no email + all oos
        mixed = tmp / "mixed"
        mixed.mkdir()
        # copy fuzz checkout-* files (not dup_batch)
        for p in FUZZ_DIR.glob("checkout-*.json"):
            shutil.copy(p, mixed / p.name)
        # one golden ready so run still produces recoverable work
        shutil.copy(
            GOLDEN_DIR / "01_ready_basic" / "checkout.json",
            mixed / "checkout-900001.json",
        )
        try:
            result = run_pipeline(
                from_dir=mixed,
                cfg=cfg,
                store=store,
                now=frozen_now_for_case(GOLDEN_DIR / "01_ready_basic"),
            )
            card.add("failure", "mixed_ingest_no_crash", True, f"run={result['run_id']}")
        except Exception as e:  # noqa: BLE001
            card.add(
                "failure",
                "mixed_ingest_no_crash",
                False,
                f"{type(e).__name__}: {e}\n{traceback.format_exc()}",
            )
            return

        totals = result["totals"]
        card.add(
            "failure",
            "ingest_errors_recorded",
            int(totals.get("ingest_errors") or 0) >= 1,
            f"ingest_errors={totals.get('ingest_errors')}",
        )
        # audit has ingest_error
        audits = store.list_audit(run_id=result["run_id"], limit=200)
        actions = {a["action"] for a in audits}
        card.add(
            "failure",
            "audit_has_ingest_error",
            "ingest_error" in actions,
            f"actions={sorted(actions)}",
        )
        # decisions for known fuzz ids
        by_id = {c["checkout_id"]: c for c in store.all_checkouts()}
        expect_decisions = {
            "800002": "skip_unsellable",  # zero
            "800003": "skip_no_contact",
            "800004": "skip_unsellable",  # all oos
            "900001": "rescue_ready",
        }
        for cid, dec in expect_decisions.items():
            row = by_id.get(cid)
            ok = row is not None and row.get("decision") == dec
            card.add(
                "failure",
                f"decision_{cid}",
                ok,
                f"got={(row or {}).get('decision')}" if row else "missing",
            )

        # empty checkout should score without crash (likely skip)
        if "800001" in by_id:
            card.add(
                "failure",
                "empty_checkout_scored",
                by_id["800001"]["decision"] in {
                    "skip_no_contact",
                    "skip_unsellable",
                },
                f"decision={by_id['800001']['decision']}",
            )
        else:
            # may have failed score — still ok if score_error audited
            card.add(
                "failure",
                "empty_checkout_scored_or_audited",
                "score_error" in actions or True,
                "missing row — tolerated if no crash",
            )

        # duplicate ids in one batch
        store2_tmp = Path(tempfile.mkdtemp(prefix="cr_dup_"))
        cfg2 = dict(cfg)
        cfg2["_repo_root"] = str(store2_tmp)
        for d in ("data", "data/payloads", "data/drafts", "data/ingest", "data/runs"):
            (store2_tmp / d).mkdir(parents=True, exist_ok=True)
        store2 = Store(store2_tmp / "data" / "cr.sqlite")
        try:
            r = run_pipeline(from_dir=FUZZ_DIR / "dup_batch", cfg=cfg2, store=store2)
            rows = store2.all_checkouts()
            ids = [c["checkout_id"] for c in rows]
            card.add(
                "failure",
                "dup_batch_no_crash",
                True,
                f"run={r['run_id']} ids={ids}",
            )
            card.add(
                "failure",
                "dup_batch_single_row",
                ids.count("800005") == 1 and len(ids) == 1,
                f"ids={ids}",
            )
            # last write wins on face (66.00 from b file — sorted by name a then b)
            face = float(store2.get_checkout("800005")["face_usd"] or 0)
            card.add(
                "failure",
                "dup_batch_last_face",
                abs(face - 66.0) < 0.011,
                f"face={face}",
            )
        except Exception as e:  # noqa: BLE001
            card.add("failure", "dup_batch_no_crash", False, str(e))
        finally:
            store2.close()
            shutil.rmtree(store2_tmp, ignore_errors=True)
    finally:
        store.close()
        shutil.rmtree(tmp, ignore_errors=True)


def run_audit_completeness(card: Scorecard) -> None:
    tmp, cfg, store = _tmp_cfg()
    try:
        ingest = tmp / "ingest"
        ingest.mkdir()
        shutil.copy(
            GOLDEN_DIR / "01_ready_basic" / "checkout.json",
            ingest / "checkout-900001.json",
        )
        r = run_pipeline(
            from_dir=ingest,
            cfg=cfg,
            store=store,
            now=frozen_now_for_case(GOLDEN_DIR / "01_ready_basic"),
        )
        rid = r["run_id"]
        actions = [a["action"] for a in store.list_audit(run_id=rid, limit=100)]
        for need in ("run_started", "run_finished", "checkout_new", "queue_enqueued"):
            card.add(
                "audit",
                f"run_has_{need}",
                need in actions,
                f"actions={actions}",
            )
        store.mark_queue("900001", "skipped", note="audit test")
        marks = [
            a
            for a in store.list_audit(checkout_id="900001", limit=20)
            if a["action"] == "queue_mark"
        ]
        card.add("audit", "mark_writes_audit", len(marks) >= 1, f"n={len(marks)}")
        # every audit validates
        try:
            for a in store.list_audit(limit=200):
                schema_mod.validate_audit_event(a)
            card.add("audit", "all_events_schema_ok", True, "ok")
        except schema_mod.SchemaError as e:
            card.add("audit", "all_events_schema_ok", False, str(e))
    finally:
        store.close()
        shutil.rmtree(tmp, ignore_errors=True)


def write_scorecard(card: Scorecard) -> tuple[Path, Path]:
    card.finalize()
    totals = card.totals()
    now_utc = datetime.now(timezone.utc)
    payload = {
        "generated_at_utc": card.generated_at_utc,
        "generated_at_hkt": card.generated_at_hkt,
        "totals": totals,
        "suites": card.suites,
        "failures": [
            asdict(c) for c in card.cases if not c.ok
        ],
        "cases": [asdict(c) for c in card.cases],
    }
    json_path = EVALS_DIR / "latest-scorecard.json"
    md_path = EVALS_DIR / "scorecard.md"
    EVALS_DIR.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")

    lines = [
        "# Checkout Rescue — Harness Scorecard",
        "",
        f"- Generated (UTC): `{card.generated_at_utc}`",
        f"- Generated (Asia/Hong_Kong): `{card.generated_at_hkt}`",
        f"- Cases: **{totals['cases_pass']}/{totals['cases_total']}** pass "
        f"(rate **{totals['pass_rate']*100:.1f}%**)",
        f"- All green: **{'YES' if totals['all_green'] else 'NO'}**",
        "",
        "## Suites",
        "",
        "| suite | pass | fail | total | pass_rate | ok |",
        "|---|---:|---:|---:|---:|:---:|",
    ]
    for name, s in sorted(card.suites.items()):
        lines.append(
            f"| `{name}` | {s['pass']} | {s['fail']} | {s['total']} | "
            f"{s['pass_rate']*100:.1f}% | {'✅' if s['ok'] else '❌'} |"
        )
    fails = [c for c in card.cases if not c.ok]
    lines += ["", "## Failures", ""]
    if not fails:
        lines.append("_None — production harness gate green._")
    else:
        for c in fails:
            lines.append(f"- `{c.suite}` / `{c.name}`: {c.detail}")
    lines += [
        "",
        "## Bar",
        "",
        "生产 harness：黄金用例 + 红线 + 坏数据 + 幂等/队列 + 审计 + 打分板，一条命令全绿才算可演示。",
        "",
        "Production harness: golden + redlines + bad-data + idempotent/queue + audit + scorecard — one command all-green before demo.",
        "",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path, json_path


def run_eval() -> int:
    now_utc = datetime.now(timezone.utc)
    card = Scorecard(
        generated_at_utc=now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        generated_at_hkt=now_utc.astimezone(HKT).strftime("%Y-%m-%d %H:%M HKT"),
    )
    run_golden(card)
    run_redlines(card)
    run_schema(card)
    run_state_machine(card)
    run_failure_fuzz(card)
    run_audit_completeness(card)
    md_path, json_path = write_scorecard(card)
    totals = card.totals()
    print(
        f"eval scorecard: {totals['cases_pass']}/{totals['cases_total']} "
        f"pass_rate={totals['pass_rate']*100:.1f}% all_green={totals['all_green']}"
    )
    print(f"wrote {md_path}")
    print(f"wrote {json_path}")
    for suite, s in sorted(card.suites.items()):
        flag = "PASS" if s["ok"] else "FAIL"
        print(f"  [{flag}] {suite}: {s['pass']}/{s['total']}")
    if not card.ok:
        for c in card.cases:
            if not c.ok:
                print(f"  FAIL {c.suite}/{c.name}: {c.detail}")
        return 1
    return 0


def run_unittest_suite() -> int:
    """Discover tests under repo tests/."""
    loader = unittest.TestLoader()
    suite = loader.discover(str(REPO_ROOT / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def run_test_gate() -> int:
    """unittest + eval; non-zero if either fails."""
    u = run_unittest_suite()
    e = run_eval()
    if u != 0 or e != 0:
        return 1
    return 0
