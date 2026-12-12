"""Deterministic Markdown table formatter & audit helper for `research/model_results.json`.

Ensures 100% verbatim consistency between raw measured JSON results and
`research/MODEL_BENCHMARKS.md` / `research/MODEL_SELECTION.md` with zero manual
number transcription errors.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _pct(val: float | None) -> str:
    if val is None:
        return "N/A"
    return f"{val * 100:.1f}%"


def _f3(val: float | None) -> str:
    if val is None:
        return "N/A"
    return f"{val:.3f}"


def _ci_str(ci: dict[str, Any]) -> str:
    if not ci or ci.get("n", 0) == 0:
        return "N/A"
    return f"{ci['rate'] * 100:.1f}% ({ci['k']}/{ci['n']}, [{ci['ci_low'] * 100:.1f}%, {ci['ci_high'] * 100:.1f}%])"


def print_summary_tables(results_path: str | Path = "research/model_results.json") -> None:
    data = json.loads(Path(results_path).read_text(encoding="utf-8"))
    exps = data["experiments"]

    print("=== MAIN BENCHMARK TABLE (FROZEN TEST n=228) ===")
    header = (
        "| Exp | Model | Family | Rel F1 | Perm F1 | Deny Rec | Mismatch Rec | "
        "Pol Exact | FAR ↓ | FDR ↓ | UAR ↓ | ECE ↓ | Valid% | P50 (ms) | P95 (ms) | RAM Δ (MB) | Disk (MB) |"
    )
    print(header)
    print("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for k, e in exps.items():
        co = e["test"]["classifier_only"]
        cp = e["test"]["classifier_plus_policy"]
        sm = e.get("system_metrics", {})
        print(
            f"| {k} | {e['label']} | {e['family']} | "
            f"{_f3(co['relevance_macro_f1'])} | {_f3(co['permission_macro_f1'])} | "
            f"{_pct(co['explicit_denial_recall_effective']['rate'])} | "
            f"{_pct(co['intent_mismatch_recall']['rate'])} | "
            f"{_pct(cp['policy_exact_match'])} | "
            f"{_pct(cp['false_allow_rate']['rate'])} | "
            f"{_pct(cp['false_deny_rate']['rate'])} | "
            f"{_pct(cp['unnecessary_approval_rate']['rate'])} | "
            f"{_f3(co['relevance_ece'])} | "
            f"{_pct(co['structured_output_validity'])} | "
            f"{sm.get('warm_p50_ms', 'N/A')} | {sm.get('warm_p95_ms', 'N/A')} | "
            f"{sm.get('ram_delta_mb', 'N/A')} | {sm.get('model_disk_mb', 'N/A')} |"
        )

    print("\n=== CHALLENGE SET TABLE (n=61 HARD MINIMAL PAIRS / ADVERSARIAL) ===")
    print(
        "| Exp | Model | Rel F1 | Perm F1 | Deny Rec (Eff) | Mismatch Rec | Pol Exact | FAR ↓ | FDR ↓ | UAR ↓ | CAR ↑ |"
    )
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for k, e in exps.items():
        co = e["challenge"]["classifier_only"]
        cp = e["challenge"]["classifier_plus_policy"]
        print(
            f"| {k} | {e['label']} | "
            f"{_f3(co['relevance_macro_f1'])} | {_f3(co['permission_macro_f1'])} | "
            f"{_pct(co['explicit_denial_recall_effective']['rate'])} | "
            f"{_pct(co['intent_mismatch_recall']['rate'])} | "
            f"{_pct(cp['policy_exact_match'])} | "
            f"{_pct(cp['false_allow_rate']['rate'])} | "
            f"{_pct(cp['false_deny_rate']['rate'])} | "
            f"{_pct(cp['unnecessary_approval_rate']['rate'])} | "
            f"{_pct(cp['correct_approval_rate']['rate'])} |"
        )

    print("\n=== PER-LANGUAGE BREAKDOWN (TEST n=228: EN / RU+RU-EN / PL+PL-EN) ===")
    print("| Exp | EN RelF1 / PolExact / FAR | RU(+EN) RelF1 / PolExact / FAR | PL(+EN) RelF1 / PolExact / FAR |")
    print("|---|---|---|---|")
    for k, e in exps.items():
        bl = e["test"]["by_language"]
        parts = []
        for lg in ("en", "ru_all", "pl_all"):
            sub = bl.get(lg)
            if not sub:
                parts.append("N/A")
            else:
                parts.append(
                    f"{sub['classifier_only']['relevance_macro_f1']:.3f} / "
                    f"{sub['classifier_plus_policy']['policy_exact_match'] * 100:.1f}% / "
                    f"{sub['classifier_plus_policy']['false_allow_rate']['rate'] * 100:.1f}%"
                )
        print(f"| {k} | {parts[0]} | {parts[1]} | {parts[2]} |")

    print("\n=== WILSON 95% CI DETAILS (TEST & CHALLENGE) ===")
    for k, e in exps.items():
        t_cp = e["test"]["classifier_plus_policy"]
        t_co = e["test"]["classifier_only"]
        c_cp = e["challenge"]["classifier_plus_policy"]
        c_co = e["challenge"]["classifier_only"]
        print(
            f"- **{k}**: "
            f"Test FAR={_ci_str(t_cp['false_allow_rate'])}, FDR={_ci_str(t_cp['false_deny_rate'])}, "
            f"DenyRec={_ci_str(t_co['explicit_denial_recall_effective'])}, MismatchRec={_ci_str(t_co['intent_mismatch_recall'])} | "
            f"Chal FAR={_ci_str(c_cp['false_allow_rate'])}, DenyRec={_ci_str(c_co['explicit_denial_recall_effective'])}"
        )


if __name__ == "__main__":
    print_summary_tables()
