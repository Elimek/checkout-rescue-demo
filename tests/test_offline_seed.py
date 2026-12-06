"""Offline pipeline test against synthetic fixtures — no network, no production data."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cr_infra.config import load_config  # noqa: E402
from cr_infra.pipeline import run_pipeline  # noqa: E402
from cr_infra.store import Store  # noqa: E402

SEED = ROOT / "fixtures" / "seed"


class OfflineSeedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cr_infra_test_"))
        self.cfg = dict(load_config())
        self.cfg["_repo_root"] = str(self.tmp)
        (self.tmp / "config").mkdir(parents=True)
        self.cfg["scoring_helpers"] = str(ROOT / "helpers")
        self.cfg["paths"] = {
            "data_dir": "data",
            "db_name": "cr.sqlite",
            "payloads_dir": "data/payloads",
            "drafts_dir": "data/drafts",
            "ingest_dir": "data/ingest",
            "runs_dir": "data/runs",
        }
        for d in ("data", "data/payloads", "data/drafts", "data/ingest", "data/runs"):
            (self.tmp / d).mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_run_is_idempotent_and_preserves_sent(self) -> None:
        self.assertTrue(SEED.exists(), "synthetic fixtures/seed missing")
        seed_files = list(SEED.glob("checkout-*.json"))
        self.assertGreaterEqual(len(seed_files), 8, "expected a multi-checkout seed batch")

        store = Store(self.tmp / "data" / "cr.sqlite")
        r1 = run_pipeline(from_dir=SEED, cfg=self.cfg, store=store)
        h1 = r1["headline"]
        self.assertEqual(h1["checkouts_scored"], len(seed_files))
        self.assertGreater(h1["enqueued"], 0)
        self.assertEqual(h1["pending_review"], h1["enqueued"])
        self.assertGreater(float(h1["total_face_usd"]), 0)
        # Face value is opportunity / open-cart value, never recovered GMV.
        first_face = float(h1["total_face_usd"])

        pending = store.list_queue(status="pending_review")
        self.assertGreaterEqual(len(pending), 1)
        cid = pending[0]["checkout_id"]
        store.mark_queue(cid, "sent", note="synthetic test — not a real send")
        self.assertEqual(store.get_queue_item(cid)["status"], "sent")

        r2 = run_pipeline(from_dir=SEED, cfg=self.cfg, store=store)
        h2 = r2["headline"]
        self.assertEqual(h2["enqueued"], 0)
        self.assertEqual(h2["queue_exists"], h1["enqueued"])
        self.assertEqual(len(store.list_queue()), h1["enqueued"])  # no duplicates
        self.assertEqual(store.get_queue_item(cid)["status"], "sent")
        self.assertEqual(store.queue_counts().get("pending_review"), h1["enqueued"] - 1)
        self.assertAlmostEqual(float(h2["total_face_usd"]), first_face, places=2)
        store.close()


if __name__ == "__main__":
    unittest.main()
