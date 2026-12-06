"""Unittest wrappers around production harness suites (offline)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cr_infra.eval import (  # noqa: E402
    Scorecard,
    run_audit_completeness,
    run_failure_fuzz,
    run_golden,
    run_redlines,
    run_schema,
    run_state_machine,
)


def _card() -> Scorecard:
    return Scorecard(
        generated_at_utc="2026-11-08T00:00:00Z",
        generated_at_hkt="2026-11-08 08:00 HKT",
    )


class HarnessSuitesTest(unittest.TestCase):
    def _assert_suite(self, runner, suite_name: str) -> None:
        card = _card()
        runner(card)
        fails = [c for c in card.cases if c.suite == suite_name and not c.ok]
        if fails:
            msg = "\n".join(f"{c.name}: {c.detail}" for c in fails)
            self.fail(f"{suite_name} failures:\n{msg}")

    def test_golden(self) -> None:
        self._assert_suite(run_golden, "golden")

    def test_redlines(self) -> None:
        self._assert_suite(run_redlines, "redlines")

    def test_schema(self) -> None:
        self._assert_suite(run_schema, "schema")

    def test_state_machine(self) -> None:
        self._assert_suite(run_state_machine, "state")

    def test_failure_fuzz(self) -> None:
        self._assert_suite(run_failure_fuzz, "failure")

    def test_audit(self) -> None:
        self._assert_suite(run_audit_completeness, "audit")


if __name__ == "__main__":
    unittest.main()
