"""End-to-end test verifying all 12 ShopFast demonstration scenarios pass."""

from __future__ import annotations

from scripts.run_demo.run_all_demos import run_all_demos


def test_all_12_shopfast_demo_scenarios_pass() -> None:
    results = run_all_demos(classifier_mode="auto")
    assert len(results) == 12
    failed = [r for r in results if not r["passed"]]
    assert not failed, f"Failed demo scenarios: {failed}"
