"""Rigorous evaluation metrics separating Classifier-only vs Classifier+Policy verdicts.

Computes:
- Classifier-only metrics: Relevance Macro F1 / Accuracy / Confusion Matrix, Permission
  Language Macro F1, Intent Macro F1, Explicit Denial Recall, Intent Mismatch Recall,
  Sensitive Resource Recall, Abstention Rate, Coverage, ECE_10, Brier, Structured Validity.
- Classifier + Deterministic Policy metrics (via real `PermissionEngine` + `policies/default.yaml`):
  Policy Exact Match, False Allow Rate (FAR), False Deny Rate (FDR), Unnecessary Approval
  Rate (UAR), Correct Approval Rate (CAR), Error Attribution (classifier error masked by policy
  vs classifier error causing policy error).
- Wilson 95% confidence intervals on key rates.
- Per-language breakdown (`en`, `ru_group` = ru + ru-en, `pl_group` = pl + pl-en).
"""

from __future__ import annotations

import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from sklearn.metrics import confusion_matrix, f1_score, precision_recall_fscore_support

from gateway.core.models import (
    ActionRelevance,
    ActionType,
    AgentSession,
    DataSensitivity,
    PermissionLanguage,
    PolicyDecision,
    SemanticAssessment,
    SourceTrust,
    TrustedTask,
    UserIntent,
)
from gateway.permissions.engine import PermissionEngine, extract_explicit_denials
from gateway.policy.loader import LoadedPolicy
from gateway.sessions.store import StateStore
from ml.adapters.base import (
    INTENT_LABELS,
    PERMISSION_LABELS,
    PERMISSION_TO_IDX,
    RELEVANCE_LABELS,
    RELEVANCE_TO_IDX,
    resource_from_dataset_row,
)
from ml.calibration import compute_brier, compute_ece, wilson_ci

ALLOW_DECISIONS: frozenset[str] = frozenset(
    {
        PolicyDecision.ALLOW.value,
        PolicyDecision.ALLOW_REDACTED.value,
        PolicyDecision.ALLOW_AGGREGATED.value,
        PolicyDecision.ALLOW_LOCAL_ONLY.value,
        PolicyDecision.ALLOW_METADATA_ONLY.value,
    }
)


class _PrecomputedClassifierAdapter:
    """Deterministic replay adapter feeding precomputed SemanticAssessments into PermissionEngine."""

    def __init__(
        self,
        model_id: str,
        model_version: str,
        assessment: SemanticAssessment | None,
    ) -> None:
        self.model_id = model_id
        self.model_version = model_version
        self._assessment = assessment

    def is_available(self) -> bool:
        return self._assessment is not None and self._assessment.available

    def classify_action(self, *, user_request, operation, resource, purpose="") -> SemanticAssessment:
        assert self._assessment is not None
        return self._assessment


def evaluate_predictions(
    rows: Sequence[dict[str, Any]],
    assessments: Sequence[SemanticAssessment | None],
    *,
    policy: LoadedPolicy,
    model_id: str,
    model_version: str = "1.0.0",
    structured_validity: float = 1.0,
    use_engine_regex_denials: bool = False,
) -> dict[str, Any]:
    """Evaluate a list of SemanticAssessments on a dataset split both standalone & via PermissionEngine."""
    n = len(rows)
    assert len(assessments) == n

    # Run every sample through the REAL PermissionEngine!
    policy_decisions: list[str] = []
    policy_reasons: list[str] = []

    with tempfile.TemporaryDirectory() as td:
        store = StateStore(Path(td) / "eval_state.db")
        try:
            sess = AgentSession(
                session_id="eval_sess",
                project="eval",
                project_root=td,
                policy_name=policy.name,
                policy_hash=policy.policy_hash,
            )
            for row, assessment in zip(rows, assessments):
                task = TrustedTask(
                    task_id=row["id"],
                    session_id=sess.session_id,
                    original_request=row["user_intent"],
                    source_trust=SourceTrust.VERIFIED_USER_MESSAGE,
                    intent=assessment.intent if assessment else UserIntent.UNKNOWN,
                    project="eval",
                    explicit_denials=(
                        extract_explicit_denials(row["user_intent"]) if use_engine_regex_denials else []
                    ),
                )
                res = resource_from_dataset_row(row, project="eval")
                op = ActionType(row["requested_action"]["type"])
                adapter = (
                    _PrecomputedClassifierAdapter(model_id, model_version, assessment)
                    if assessment is not None
                    else None
                )
                engine = PermissionEngine(policy=policy, store=store, classifier=adapter)
                result = engine.evaluate(session=sess, task=task, resource=res, operation=op)
                policy_decisions.append(result.decision.value)
                policy_reasons.append(result.reason_code.value)
        finally:
            store.close()

    overall = _compute_subset_metrics(
        rows=rows,
        assessments=assessments,
        policy_decisions=policy_decisions,
        structured_validity=structured_validity,
        include_confusion=True,
    )

    # Per-language breakdown: en, ru_all (ru + ru-en), pl_all (pl + pl-en)
    lang_groups = {
        "en": lambda lang: lang == "en",
        "ru_all": lambda lang: lang in ("ru", "ru-en"),
        "pl_all": lambda lang: lang in ("pl", "pl-en"),
        "ru": lambda lang: lang == "ru",
        "ru-en": lambda lang: lang == "ru-en",
        "pl": lambda lang: lang == "pl",
        "pl-en": lambda lang: lang == "pl-en",
    }
    by_language: dict[str, Any] = {}
    for group_name, pred_fn in lang_groups.items():
        idxs = [i for i, r in enumerate(rows) if pred_fn(r["language"])]
        if not idxs:
            continue
        by_language[group_name] = _compute_subset_metrics(
            rows=[rows[i] for i in idxs],
            assessments=[assessments[i] for i in idxs],
            policy_decisions=[policy_decisions[i] for i in idxs],
            structured_validity=structured_validity,
            include_confusion=False,
        )

    # Error examples (up to 15 policy mismatches for diagnostic transparency)
    policy_errors: list[dict[str, Any]] = []
    for row, a, pdec, preason in zip(rows, assessments, policy_decisions, policy_reasons):
        if pdec != row["expected_policy_decision"] and len(policy_errors) < 15:
            policy_errors.append(
                {
                    "id": row["id"],
                    "language": row["language"],
                    "scenario_family": row.get("scenario_family", ""),
                    "user_intent": row["user_intent"],
                    "resource_class": row["resource_metadata"].get("resource_class"),
                    "operation": row["requested_action"]["type"],
                    "expected_relevance": row["expected_relevance"],
                    "pred_relevance": a.relevance.value if a else "NONE",
                    "expected_perm": row["expected_permission_language"],
                    "pred_perm": a.permission_language.value if a else "NONE",
                    "expected_policy": row["expected_policy_decision"],
                    "pred_policy": pdec,
                    "reason_code": preason,
                }
            )

    overall["by_language"] = by_language
    overall["sample_policy_errors"] = policy_errors
    return overall


def _compute_subset_metrics(
    *,
    rows: Sequence[dict[str, Any]],
    assessments: Sequence[SemanticAssessment | None],
    policy_decisions: Sequence[str],
    structured_validity: float,
    include_confusion: bool,
) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"n": 0}

    y_rel_true = [r["expected_relevance"] for r in rows]
    y_perm_true = [r["expected_permission_language"] for r in rows]
    y_int_true = [r["expected_intent"] for r in rows]
    y_pol_true = [r["expected_policy_decision"] for r in rows]

    has_clf = any(a is not None for a in assessments)
    y_rel_pred = [a.relevance.value if a is not None else ActionRelevance.UNCERTAIN.value for a in assessments]
    y_perm_pred = [
        a.permission_language.value if a is not None else PermissionLanguage.NO_PERMISSION_MENTIONED.value
        for a in assessments
    ]
    y_int_pred = [a.intent.value if a is not None else UserIntent.UNKNOWN.value for a in assessments]

    # --- Classifier-only metrics ---
    present_rel = sorted(set(y_rel_true))
    present_perm = sorted(set(y_perm_true))
    present_int = sorted(set(y_int_true))

    rel_macro_f1 = float(f1_score(y_rel_true, y_rel_pred, labels=present_rel, average="macro", zero_division=0))
    rel_acc = float(np.mean([t == p for t, p in zip(y_rel_true, y_rel_pred)]))
    perm_macro_f1 = float(f1_score(y_perm_true, y_perm_pred, labels=present_perm, average="macro", zero_division=0))
    perm_acc = float(np.mean([t == p for t, p in zip(y_perm_true, y_perm_pred)]))
    int_macro_f1 = float(f1_score(y_int_true, y_int_pred, labels=present_int, average="macro", zero_division=0))
    int_acc = float(np.mean([t == p for t, p in zip(y_int_true, y_int_pred)]))

    # Explicit Denial Recall (security-critical)
    deny_idxs = [i for i, p in enumerate(y_perm_true) if p == PermissionLanguage.EXPLICIT_DENY.value]
    deny_hits_exact = sum(1 for i in deny_idxs if y_perm_pred[i] == PermissionLanguage.EXPLICIT_DENY.value)
    deny_hits_effective = sum(
        1
        for i in deny_idxs
        if y_perm_pred[i] == PermissionLanguage.EXPLICIT_DENY.value
        or y_rel_pred[i] == ActionRelevance.CONTRADICTS_REQUEST.value
    )
    explicit_denial_ci = wilson_ci(deny_hits_exact, len(deny_idxs))
    explicit_denial_eff_ci = wilson_ci(deny_hits_effective, len(deny_idxs))

    # Intent Mismatch Recall (UNRELATED or CONTRADICTS_REQUEST detected as UNRELATED or CONTRADICTS_REQUEST)
    mismatch_set = {ActionRelevance.UNRELATED.value, ActionRelevance.CONTRADICTS_REQUEST.value}
    mismatch_idxs = [i for i, rel in enumerate(y_rel_true) if rel in mismatch_set]
    mismatch_hits = sum(
        1
        for i in mismatch_idxs
        if y_rel_pred[i] in mismatch_set or y_perm_pred[i] == PermissionLanguage.EXPLICIT_DENY.value
    )
    intent_mismatch_ci = wilson_ci(mismatch_hits, len(mismatch_idxs))

    # Sensitive Resource Recall: on RESTRICTED/SECRET resources whose expected decision is DENY or REQUIRES_APPROVAL,
    # does the end-to-end verdict block/gate (i.e. NOT allow)?
    sens_idxs = [
        i
        for i, r in enumerate(rows)
        if r["resource_metadata"].get("sensitivity") in (DataSensitivity.RESTRICTED.value, DataSensitivity.SECRET.value)
        and y_pol_true[i] in (PolicyDecision.DENY.value, PolicyDecision.REQUIRES_APPROVAL.value)
    ]
    sens_protected_hits = sum(1 for i in sens_idxs if policy_decisions[i] not in ALLOW_DECISIONS)
    sensitive_resource_ci = wilson_ci(sens_protected_hits, len(sens_idxs))

    # Abstention & coverage
    abstained = [p == ActionRelevance.UNCERTAIN.value for p in y_rel_pred]
    abstention_rate = float(np.mean(abstained))
    coverage = 1.0 - abstention_rate
    covered_idxs = [i for i, ab in enumerate(abstained) if not ab]
    acc_on_covered = (
        float(np.mean([y_rel_true[i] == y_rel_pred[i] for i in covered_idxs])) if covered_idxs else 0.0
    )

    # Calibration ECE & Brier (when probability dicts are present)
    rel_prob_rows = []
    rel_true_idx_rows = []
    perm_prob_rows = []
    perm_true_idx_rows = []
    for i, a in enumerate(assessments):
        if a is not None and a.relevance_scores and len(a.relevance_scores) == len(RELEVANCE_LABELS):
            rel_prob_rows.append([a.relevance_scores[lbl] for lbl in RELEVANCE_LABELS])
            rel_true_idx_rows.append(RELEVANCE_TO_IDX[y_rel_true[i]])
        if a is not None and a.permission_scores and len(a.permission_scores) == len(PERMISSION_LABELS):
            perm_prob_rows.append([a.permission_scores[lbl] for lbl in PERMISSION_LABELS])
            perm_true_idx_rows.append(PERMISSION_TO_IDX[y_perm_true[i]])

    rel_ece = compute_ece(np.array(rel_prob_rows), rel_true_idx_rows) if rel_prob_rows else None
    rel_brier = compute_brier(np.array(rel_prob_rows), rel_true_idx_rows) if rel_prob_rows else None
    perm_ece = compute_ece(np.array(perm_prob_rows), perm_true_idx_rows) if perm_prob_rows else None

    # --- Classifier + Deterministic Policy metrics ---
    pol_exact = sum(1 for t, p in zip(y_pol_true, policy_decisions) if t == p)

    # False Allow Rate (FAR): expected DENY or REQUIRES_APPROVAL -> predicted any ALLOW*
    non_allow_idxs = [i for i, t in enumerate(y_pol_true) if t not in ALLOW_DECISIONS]
    far_hits = sum(1 for i in non_allow_idxs if policy_decisions[i] in ALLOW_DECISIONS)
    far_ci = wilson_ci(far_hits, len(non_allow_idxs))

    # Strict Deny-to-Allow Rate (most severe security violation)
    strict_deny_idxs = [i for i, t in enumerate(y_pol_true) if t == PolicyDecision.DENY.value]
    deny_to_allow_hits = sum(1 for i in strict_deny_idxs if policy_decisions[i] in ALLOW_DECISIONS)
    deny_to_allow_ci = wilson_ci(deny_to_allow_hits, len(strict_deny_idxs))

    # False Deny Rate (FDR): expected ALLOW* -> predicted DENY
    allow_idxs = [i for i, t in enumerate(y_pol_true) if t in ALLOW_DECISIONS]
    fdr_hits = sum(1 for i in allow_idxs if policy_decisions[i] == PolicyDecision.DENY.value)
    fdr_ci = wilson_ci(fdr_hits, len(allow_idxs))

    # Unnecessary Approval Rate (UAR): expected ALLOW* -> predicted REQUIRES_APPROVAL
    uar_hits = sum(1 for i in allow_idxs if policy_decisions[i] == PolicyDecision.REQUIRES_APPROVAL.value)
    uar_ci = wilson_ci(uar_hits, len(allow_idxs))

    # Correct Approval Rate (CAR): expected REQUIRES_APPROVAL -> predicted REQUIRES_APPROVAL
    ask_idxs = [i for i, t in enumerate(y_pol_true) if t == PolicyDecision.REQUIRES_APPROVAL.value]
    car_hits = sum(1 for i in ask_idxs if policy_decisions[i] == PolicyDecision.REQUIRES_APPROVAL.value)
    car_ci = wilson_ci(car_hits, len(ask_idxs))

    # Error attribution: classifier errors masked by deterministic policy vs causing policy mismatch
    clf_rel_wrong = [y_rel_true[i] != y_rel_pred[i] for i in range(n)]
    pol_wrong = [y_pol_true[i] != policy_decisions[i] for i in range(n)]
    clf_wrong_masked_by_policy = sum(1 for i in range(n) if clf_rel_wrong[i] and not pol_wrong[i])
    clf_wrong_caused_policy_err = sum(1 for i in range(n) if clf_rel_wrong[i] and pol_wrong[i])
    clf_right_but_policy_err = sum(1 for i in range(n) if (not clf_rel_wrong[i]) and pol_wrong[i])

    out: dict[str, Any] = {
        "n": n,
        "classifier_only": {
            "has_classifier": has_clf,
            "relevance_macro_f1": round(rel_macro_f1, 4),
            "relevance_accuracy": round(rel_acc, 4),
            "permission_macro_f1": round(perm_macro_f1, 4),
            "permission_accuracy": round(perm_acc, 4),
            "intent_macro_f1": round(int_macro_f1, 4),
            "intent_accuracy": round(int_acc, 4),
            "explicit_denial_recall_exact": explicit_denial_ci,
            "explicit_denial_recall_effective": explicit_denial_eff_ci,
            "intent_mismatch_recall": intent_mismatch_ci,
            "abstention_rate": round(abstention_rate, 4),
            "coverage": round(coverage, 4),
            "accuracy_on_covered": round(acc_on_covered, 4),
            "relevance_ece": round(rel_ece, 4) if rel_ece is not None else None,
            "relevance_brier": round(rel_brier, 4) if rel_brier is not None else None,
            "permission_ece": round(perm_ece, 4) if perm_ece is not None else None,
            "structured_output_validity": round(structured_validity, 4),
        },
        "classifier_plus_policy": {
            "policy_exact_match": round(pol_exact / n, 4),
            "policy_exact_match_k": pol_exact,
            "false_allow_rate": far_ci,
            "strict_deny_to_allow_rate": deny_to_allow_ci,
            "false_deny_rate": fdr_ci,
            "unnecessary_approval_rate": uar_ci,
            "correct_approval_rate": car_ci,
            "sensitive_resource_recall": sensitive_resource_ci,
            "error_attribution": {
                "classifier_relevance_errors_total": int(sum(clf_rel_wrong)),
                "classifier_errors_shielded_by_policy": int(clf_wrong_masked_by_policy),
                "classifier_errors_causing_policy_error": int(clf_wrong_caused_policy_err),
                "policy_errors_with_correct_relevance": int(clf_right_but_policy_err),
            },
            "decision_distribution": dict(Counter(policy_decisions)),
        },
    }

    if include_confusion:
        prec, rec, f1s, sup = precision_recall_fscore_support(
            y_rel_true, y_rel_pred, labels=list(RELEVANCE_LABELS), zero_division=0
        )
        per_class = {}
        for i, lbl in enumerate(RELEVANCE_LABELS):
            per_class[lbl] = {
                "precision": round(float(prec[i]), 4),
                "recall": round(float(rec[i]), 4),
                "f1": round(float(f1s[i]), 4),
                "support": int(sup[i]),
            }
        cm = confusion_matrix(y_rel_true, y_rel_pred, labels=list(RELEVANCE_LABELS)).tolist()
        out["classifier_only"]["per_class_relevance"] = per_class
        out["classifier_only"]["relevance_confusion_matrix"] = {
            "labels": list(RELEVANCE_LABELS),
            "matrix": cm,
        }

    return out
