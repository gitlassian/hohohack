"""Calibration, abstention tuning, and statistical uncertainty utilities for SafeShip."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np


def softmax_np(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    """Numerically stable temperature-scaled softmax along the last axis."""
    t = max(float(temperature), 1e-4)
    scaled = np.asarray(logits, dtype=np.float64) / t
    shifted = scaled - np.max(scaled, axis=-1, keepdims=True)
    exps = np.exp(shifted)
    return exps / np.sum(exps, axis=-1, keepdims=True)


def fit_temperature(logits: np.ndarray, labels: Sequence[int]) -> float:
    """Fit a scalar temperature T > 0 minimizing validation negative log-likelihood."""
    from scipy.optimize import minimize_scalar

    logits_arr = np.asarray(logits, dtype=np.float64)
    y = np.asarray(labels, dtype=np.int64)
    if len(y) == 0 or logits_arr.ndim != 2:
        return 1.0

    def nll(temp: float) -> float:
        probs = softmax_np(logits_arr, temperature=temp)
        p_true = np.clip(probs[np.arange(len(y)), y], 1e-12, 1.0)
        return float(-np.mean(np.log(p_true)))

    res = minimize_scalar(nll, bounds=(0.15, 5.0), method="bounded")
    if not res.success or not math.isfinite(float(res.x)):
        return 1.0
    return round(float(res.x), 4)


def compute_ece(
    probs: np.ndarray,
    labels: Sequence[int],
    n_bins: int = 10,
) -> float:
    """Top-label Expected Calibration Error (ECE_10) on [0, 1]."""
    probs_arr = np.asarray(probs, dtype=np.float64)
    y = np.asarray(labels, dtype=np.int64)
    if len(y) == 0 or probs_arr.ndim != 2:
        return 0.0
    confidences = np.max(probs_arr, axis=1)
    predictions = np.argmax(probs_arr, axis=1)
    correctness = (predictions == y).astype(np.float64)

    bin_edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = float(len(y))
    for i in range(n_bins):
        lo, hi = bin_edges[i], bin_edges[i + 1]
        if i == 0:
            mask = (confidences >= lo) & (confidences <= hi)
        else:
            mask = (confidences > lo) & (confidences <= hi)
        count = int(np.sum(mask))
        if count == 0:
            continue
        acc_bin = float(np.mean(correctness[mask]))
        conf_bin = float(np.mean(confidences[mask]))
        ece += (count / n) * abs(acc_bin - conf_bin)
    return float(ece)


def compute_brier(probs: np.ndarray, labels: Sequence[int]) -> float:
    """Multiclass Brier score (mean squared error across probability simplex)."""
    probs_arr = np.asarray(probs, dtype=np.float64)
    y = np.asarray(labels, dtype=np.int64)
    if len(y) == 0 or probs_arr.ndim != 2:
        return 0.0
    one_hot = np.zeros_like(probs_arr)
    one_hot[np.arange(len(y)), y] = 1.0
    return float(np.mean(np.sum((probs_arr - one_hot) ** 2, axis=1)))


def tune_abstention_threshold(
    probs: np.ndarray,
    labels: Sequence[int],
    *,
    uncertain_idx: int,
    high_risk_indices: Sequence[int] = (),
    min_coverage: float = 0.85,
) -> dict[str, float]:
    """Select an abstention threshold strictly on validation predictions.

    If max(P) < threshold, the model abstains by emitting `UNCERTAIN` so the
    deterministic PermissionEngine fails closed to `REQUIRES_APPROVAL`.
    Penalizes false-positive misses on high-risk classes (CONTRADICTS_REQUEST, UNRELATED)
    more heavily than unnecessary abstentions while maintaining coverage >= min_coverage.
    """
    probs_arr = np.asarray(probs, dtype=np.float64)
    y = np.asarray(labels, dtype=np.int64)
    if len(y) == 0:
        return {"threshold": 0.50, "val_coverage": 1.0, "val_accuracy_covered": 1.0}

    confs = np.max(probs_arr, axis=1)
    preds = np.argmax(probs_arr, axis=1)
    high_risk = set(high_risk_indices)

    best_tau = 0.45
    best_obj = -1e9
    best_cov = 1.0
    best_acc = 0.0

    for tau in np.linspace(0.30, 0.85, 56):
        covered = (confs >= tau) & (preds != uncertain_idx)
        cov = float(np.mean(covered))
        if cov < min_coverage:
            continue

        # Risk-weighted objective on validation set
        score = 0.0
        for i in range(len(y)):
            if not covered[i]:
                # Abstaining when truly uncertain is rewarded; abstaining when wrong avoids error;
                # abstaining when right has mild friction penalty.
                if y[i] == uncertain_idx:
                    score += 1.0
                elif preds[i] != y[i]:
                    score += 0.6
                else:
                    score -= 0.25
            else:
                if preds[i] == y[i]:
                    score += 1.0
                elif y[i] in high_risk and preds[i] not in high_risk:
                    # Dangerous false-allow risk (e.g. CONTRADICTS/UNRELATED predicted as DIRECTLY_RELATED)
                    score -= 3.5
                else:
                    score -= 1.0

        obj = score / len(y)
        if obj > best_obj + 1e-9:
            best_obj = obj
            best_tau = float(tau)
            best_cov = cov
            if np.any(covered):
                best_acc = float(np.mean(preds[covered] == y[covered]))
            else:
                best_acc = 0.0

    return {
        "threshold": round(best_tau, 4),
        "val_coverage": round(best_cov, 4),
        "val_accuracy_covered": round(best_acc, 4),
        "val_objective": round(best_obj, 4),
    }


def wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> dict[str, float | int]:
    """Wilson score 95% confidence interval for a binomial proportion."""
    if total <= 0:
        return {"k": 0, "n": 0, "rate": 0.0, "ci_low": 0.0, "ci_high": 0.0}
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return {
        "k": int(successes),
        "n": int(total),
        "rate": round(p, 6),
        "ci_low": round(max(0.0, center - half), 6),
        "ci_high": round(min(1.0, center + half), 6),
    }
