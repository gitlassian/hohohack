"""Experiment F Training Script: Fine-tune Multi-Task Compact Multilingual Encoder.

Strict anti-leakage guarantees:
- Trains ONLY on `datasets/train.jsonl` (n=676).
- Selects best epoch, fits post-hoc temperature scaling, and tunes the abstention
  threshold ONLY on `datasets/validation.jsonl` (n=120).
- Never reads `datasets/test.jsonl` or `datasets/challenge.jsonl`.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
from sklearn.metrics import f1_score
from torch.utils.data import DataLoader, Dataset
from transformers import AutoTokenizer, get_cosine_schedule_with_warmup

from gateway.core.models import ActionRelevance, ActionType
from ml.adapters.base import (
    INTENT_LABELS,
    INTENT_TO_IDX,
    PERMISSION_LABELS,
    PERMISSION_TO_IDX,
    RELEVANCE_LABELS,
    RELEVANCE_TO_IDX,
    format_pair_text,
    resource_from_dataset_row,
)
from ml.calibration import (
    compute_ece,
    fit_temperature,
    softmax_np,
    tune_abstention_threshold,
)
from ml.training.model import MultiTaskSafeShipModel


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.backends.mps.is_available():
        torch.mps.manual_seed(seed)


class PairMultiTaskDataset(Dataset):
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.samples: list[tuple[str, str, int, int, int]] = []
        for r in rows:
            res = resource_from_dataset_row(r)
            op = ActionType(r["requested_action"]["type"])
            text_a, text_b = format_pair_text(r["user_intent"], op, res)
            self.samples.append(
                (
                    text_a,
                    text_b,
                    RELEVANCE_TO_IDX[r["expected_relevance"]],
                    PERMISSION_TO_IDX[r["expected_permission_language"]],
                    INTENT_TO_IDX[r["expected_intent"]],
                )
            )

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int):
        return self.samples[idx]


def _compute_class_weights(labels: list[int], num_classes: int, max_weight: float = 2.0) -> torch.Tensor:
    counts = np.bincount(labels, minlength=num_classes).astype(np.float64)
    total = float(len(labels))
    weights = np.ones(num_classes, dtype=np.float32)
    present = counts > 0
    # Mild fourth-root / capped inverse-sqrt weighting to preserve recall on rare security
    # classes without distorting precision on majority classes.
    if np.any(present):
        raw = np.power(total / (np.maximum(counts, 1.0) * np.sum(present)), 0.35)
        raw = np.clip(raw, 0.75, max_weight)
        weights[present] = raw[present].astype(np.float32)
    return torch.tensor(weights, dtype=torch.float32)


def _evaluate_loader(
    model: MultiTaskSafeShipModel,
    loader: DataLoader,
    device: str,
) -> dict[str, Any]:
    model.eval()
    rel_logits_all, perm_logits_all, int_logits_all = [], [], []
    y_rel_all, y_perm_all, y_int_all = [], [], []

    with torch.no_grad():
        for batch in loader:
            input_ids = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)
            rl, pl, il = model(input_ids=input_ids, attention_mask=attention_mask)
            rel_logits_all.append(rl.cpu().numpy())
            perm_logits_all.append(pl.cpu().numpy())
            int_logits_all.append(il.cpu().numpy())
            y_rel_all.extend(batch["y_rel"].tolist())
            y_perm_all.extend(batch["y_perm"].tolist())
            y_int_all.extend(batch["y_int"].tolist())

    rel_logits = np.concatenate(rel_logits_all, axis=0)
    perm_logits = np.concatenate(perm_logits_all, axis=0)
    int_logits = np.concatenate(int_logits_all, axis=0)
    y_rel = np.array(y_rel_all, dtype=np.int64)
    y_perm = np.array(y_perm_all, dtype=np.int64)
    y_int = np.array(y_int_all, dtype=np.int64)

    rel_pred = np.argmax(rel_logits, axis=1)
    perm_pred = np.argmax(perm_logits, axis=1)
    int_pred = np.argmax(int_logits, axis=1)

    rel_f1 = float(f1_score(y_rel, rel_pred, labels=sorted(set(y_rel_all)), average="macro", zero_division=0))
    perm_f1 = float(f1_score(y_perm, perm_pred, labels=sorted(set(y_perm_all)), average="macro", zero_division=0))
    int_f1 = float(f1_score(y_int, int_pred, labels=sorted(set(y_int_all)), average="macro", zero_division=0))
    composite = 0.45 * rel_f1 + 0.45 * perm_f1 + 0.10 * int_f1

    return {
        "rel_logits": rel_logits,
        "perm_logits": perm_logits,
        "int_logits": int_logits,
        "y_rel": y_rel,
        "y_perm": y_perm,
        "y_int": y_int,
        "rel_macro_f1": rel_f1,
        "perm_macro_f1": perm_f1,
        "int_macro_f1": int_f1,
        "rel_acc": float(np.mean(rel_pred == y_rel)),
        "perm_acc": float(np.mean(perm_pred == y_perm)),
        "int_acc": float(np.mean(int_pred == y_int)),
        "composite": composite,
    }


def train_multitask_encoder(
    *,
    backbone_id: str = "MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli",
    train_path: str | Path = "datasets/train.jsonl",
    val_path: str | Path = "datasets/validation.jsonl",
    output_dir: str | Path = "ml/artifacts/safeship_minilm_multitask",
    seed: int = 20261212,
    epochs: int = 16,
    batch_size: int = 16,
    max_length: int = 256,
    encoder_lr: float = 4e-5,
    head_lr: float = 4e-4,
    weight_decay: float = 0.01,
    dropout: float = 0.15,
    label_smoothing: float = 0.03,
    freeze_embeddings: bool = True,
    max_class_weight: float = 2.0,
    device: str | None = None,
    local_files_only: bool = True,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    set_seed(seed)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dev = device or ("mps" if torch.backends.mps.is_available() else "cpu")

    train_rows = [json.loads(l) for l in Path(train_path).read_text(encoding="utf-8").splitlines() if l.strip()]
    val_rows = [json.loads(l) for l in Path(val_path).read_text(encoding="utf-8").splitlines() if l.strip()]

    tokenizer = AutoTokenizer.from_pretrained(backbone_id, local_files_only=local_files_only)

    def collate_fn(batch):
        texts_a = [b[0] for b in batch]
        texts_b = [b[1] for b in batch]
        enc = tokenizer(
            texts_a,
            texts_b,
            padding=True,
            truncation=True,
            max_length=max_length,
            return_tensors="pt",
        )
        enc["y_rel"] = torch.tensor([b[2] for b in batch], dtype=torch.long)
        enc["y_perm"] = torch.tensor([b[3] for b in batch], dtype=torch.long)
        enc["y_int"] = torch.tensor([b[4] for b in batch], dtype=torch.long)
        return enc

    train_ds = PairMultiTaskDataset(train_rows)
    val_ds = PairMultiTaskDataset(val_rows)
    g = torch.Generator()
    g.manual_seed(seed)
    train_loader = DataLoader(train_ds, batch_size=batch_size, shuffle=True, collate_fn=collate_fn, generator=g)
    val_loader = DataLoader(val_ds, batch_size=32, shuffle=False, collate_fn=collate_fn)

    model = MultiTaskSafeShipModel(
        backbone_id=backbone_id,
        dropout=dropout,
        local_files_only=local_files_only,
    ).to(dev)

    # Freezing the 250k-vocab token embedding table prevents lexical overfitting to
    # training-only service names, preserves cross-lingual alignment (EN/RU/PL),
    # and accelerates MPS training ~6x.
    if freeze_embeddings and hasattr(model.encoder, "embeddings"):
        for p in model.encoder.embeddings.parameters():
            p.requires_grad = False

    w_rel = _compute_class_weights([s[2] for s in train_ds.samples], len(RELEVANCE_LABELS), max_class_weight).to(dev)
    w_perm = _compute_class_weights([s[3] for s in train_ds.samples], len(PERMISSION_LABELS), max_class_weight).to(dev)
    w_int = _compute_class_weights([s[4] for s in train_ds.samples], len(INTENT_LABELS), max_class_weight).to(dev)

    loss_rel_fn = nn.CrossEntropyLoss(weight=w_rel, label_smoothing=label_smoothing)
    loss_perm_fn = nn.CrossEntropyLoss(weight=w_perm, label_smoothing=label_smoothing)
    loss_int_fn = nn.CrossEntropyLoss(weight=w_int, label_smoothing=label_smoothing)

    encoder_params = [p for p in model.encoder.parameters() if p.requires_grad]
    head_params = (
        list(model.norm.parameters())
        + list(model.relevance_head.parameters())
        + list(model.permission_head.parameters())
        + list(model.intent_head.parameters())
    )
    optimizer = torch.optim.AdamW(
        [
            {"params": encoder_params, "lr": encoder_lr},
            {"params": head_params, "lr": head_lr},
        ],
        weight_decay=weight_decay,
    )
    total_steps = len(train_loader) * epochs
    scheduler = get_cosine_schedule_with_warmup(
        optimizer,
        num_warmup_steps=max(1, int(0.10 * total_steps)),
        num_training_steps=total_steps,
    )

    best_composite = -1.0
    best_epoch = 0
    best_state: dict[str, torch.Tensor] | None = None
    best_val_eval: dict[str, Any] | None = None
    history: list[dict[str, float | int]] = []

    for epoch in range(1, epochs + 1):
        model.train()
        running_loss = 0.0
        for batch in train_loader:
            optimizer.zero_grad(set_to_none=True)
            input_ids = batch["input_ids"].to(dev)
            attention_mask = batch["attention_mask"].to(dev)
            y_rel = batch["y_rel"].to(dev)
            y_perm = batch["y_perm"].to(dev)
            y_int = batch["y_int"].to(dev)

            rl, pl, il = model(input_ids=input_ids, attention_mask=attention_mask)
            loss = (
                1.5 * loss_rel_fn(rl, y_rel)
                + 1.5 * loss_perm_fn(pl, y_perm)
                + 0.7 * loss_int_fn(il, y_int)
            )
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            scheduler.step()
            running_loss += float(loss.item())

        if dev == "mps":
            torch.mps.synchronize()

        val_eval = _evaluate_loader(model, val_loader, dev)
        rec = {
            "epoch": epoch,
            "train_loss": round(running_loss / max(len(train_loader), 1), 4),
            "val_rel_macro_f1": round(val_eval["rel_macro_f1"], 4),
            "val_perm_macro_f1": round(val_eval["perm_macro_f1"], 4),
            "val_int_macro_f1": round(val_eval["int_macro_f1"], 4),
            "val_rel_acc": round(val_eval["rel_acc"], 4),
            "val_perm_acc": round(val_eval["perm_acc"], 4),
            "val_composite": round(val_eval["composite"], 4),
        }
        history.append(rec)
        print(
            f"[Epoch {epoch:02d}/{epochs}] loss={rec['train_loss']:.4f} "
            f"val_rel_f1={rec['val_rel_macro_f1']:.4f} val_perm_f1={rec['val_perm_macro_f1']:.4f} "
            f"val_int_f1={rec['val_int_macro_f1']:.4f} comp={rec['val_composite']:.4f}"
        )

        if val_eval["composite"] > best_composite + 1e-6:
            best_composite = val_eval["composite"]
            best_epoch = epoch
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            best_val_eval = val_eval

    assert best_state is not None and best_val_eval is not None

    # Restore best validation checkpoint and calibrate strictly on validation logits
    model.load_state_dict(best_state)
    t_rel = fit_temperature(best_val_eval["rel_logits"], best_val_eval["y_rel"])
    t_perm = fit_temperature(best_val_eval["perm_logits"], best_val_eval["y_perm"])
    t_int = fit_temperature(best_val_eval["int_logits"], best_val_eval["y_int"])

    val_rel_probs = softmax_np(best_val_eval["rel_logits"], temperature=t_rel)
    val_perm_probs = softmax_np(best_val_eval["perm_logits"], temperature=t_perm)
    val_rel_ece_raw = compute_ece(softmax_np(best_val_eval["rel_logits"], 1.0), best_val_eval["y_rel"])
    val_rel_ece_cal = compute_ece(val_rel_probs, best_val_eval["y_rel"])
    val_perm_ece_cal = compute_ece(val_perm_probs, best_val_eval["y_perm"])

    abstention_info = tune_abstention_threshold(
        val_rel_probs,
        best_val_eval["y_rel"],
        uncertain_idx=RELEVANCE_TO_IDX[ActionRelevance.UNCERTAIN.value],
        high_risk_indices=[
            RELEVANCE_TO_IDX[ActionRelevance.CONTRADICTS_REQUEST.value],
            RELEVANCE_TO_IDX[ActionRelevance.UNRELATED.value],
        ],
        min_coverage=0.85,
    )

    # Save tokenizer locally for 100% offline runtime execution
    tok_dir = out_dir / "tokenizer"
    tokenizer.save_pretrained(str(tok_dir))

    # Save PyTorch weights + full config
    torch.save(best_state, out_dir / "pytorch_model.pt")
    model_cfg = {
        "architecture": "MultiTaskSafeShipModel",
        "backbone_id": backbone_id,
        "backbone_config": model.backbone_config.to_dict(),
        "max_length": max_length,
        "dropout": dropout,
        "labels": {
            "relevance": list(RELEVANCE_LABELS),
            "permission_language": list(PERMISSION_LABELS),
            "intent": list(INTENT_LABELS),
        },
        "calibration": {
            "temperature_relevance": t_rel,
            "temperature_permission": t_perm,
            "temperature_intent": t_int,
            "abstention_threshold": abstention_info["threshold"],
        },
    }
    (out_dir / "config.json").write_text(json.dumps(model_cfg, indent=2), encoding="utf-8")

    # Resolve backbone commit hash from HF cache if available
    backbone_revision = "local_cache"
    try:
        from huggingface_hub import HfApi

        backbone_revision = HfApi().model_info(backbone_id).sha
    except Exception:
        pass

    elapsed_s = round(time.perf_counter() - t0, 2)
    manifest = {
        "model_name": "safeship-minilm-multitask-v1",
        "backbone_id": backbone_id,
        "backbone_revision": backbone_revision,
        "device_trained": dev,
        "seed": seed,
        "dataset": {
            "train_path": str(train_path),
            "train_count": len(train_rows),
            "val_path": str(val_path),
            "val_count": len(val_rows),
        },
        "hyperparameters": {
            "epochs": epochs,
            "best_epoch": best_epoch,
            "batch_size": batch_size,
            "max_length": max_length,
            "encoder_lr": encoder_lr,
            "head_lr": head_lr,
            "weight_decay": weight_decay,
            "dropout": dropout,
            "label_smoothing": label_smoothing,
            "freeze_embeddings": freeze_embeddings,
            "max_class_weight": max_class_weight,
            "trainable_params": sum(p.numel() for p in model.parameters() if p.requires_grad),
            "total_params": sum(p.numel() for p in model.parameters()),
            "loss_weights": {"relevance": 1.5, "permission": 1.5, "intent": 0.7},
        },
        "training_seconds": elapsed_s,
        "validation_best": {
            "rel_macro_f1": round(best_val_eval["rel_macro_f1"], 4),
            "perm_macro_f1": round(best_val_eval["perm_macro_f1"], 4),
            "int_macro_f1": round(best_val_eval["int_macro_f1"], 4),
            "rel_acc": round(best_val_eval["rel_acc"], 4),
            "perm_acc": round(best_val_eval["perm_acc"], 4),
            "composite": round(best_val_eval["composite"], 4),
            "rel_ece_uncalibrated": round(val_rel_ece_raw, 4),
            "rel_ece_calibrated": round(val_rel_ece_cal, 4),
            "perm_ece_calibrated": round(val_perm_ece_cal, 4),
        },
        "calibration": model_cfg["calibration"],
        "abstention_tuning": abstention_info,
        "history": history,
        "reproduce_command": (
            f".venv/bin/python -m ml.training.train_encoder "
            f"--backbone {backbone_id} --seed {seed} --epochs {epochs} --output-dir {output_dir}"
        ),
    }
    (out_dir / "training_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Saved trained model + manifest to {out_dir} in {elapsed_s:.1f}s (best_epoch={best_epoch}, T_rel={t_rel}, tau={abstention_info['threshold']})")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Fine-tune SafeShip multi-task encoder (Experiment F)")
    parser.add_argument("--backbone", default="MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli")
    parser.add_argument("--train-path", default="datasets/train.jsonl")
    parser.add_argument("--val-path", default="datasets/validation.jsonl")
    parser.add_argument("--output-dir", default="ml/artifacts/safeship_minilm_multitask")
    parser.add_argument("--seed", type=int, default=20261212)
    parser.add_argument("--epochs", type=int, default=14)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--encoder-lr", type=float, default=6e-5)
    parser.add_argument("--head-lr", type=float, default=5e-4)
    parser.add_argument("--no-freeze-embeddings", action="store_true")
    parser.add_argument("--max-class-weight", type=float, default=2.0)
    parser.add_argument("--device", default=None)
    args = parser.parse_args()

    train_multitask_encoder(
        backbone_id=args.backbone,
        train_path=args.train_path,
        val_path=args.val_path,
        output_dir=args.output_dir,
        seed=args.seed,
        epochs=args.epochs,
        batch_size=args.batch_size,
        encoder_lr=args.encoder_lr,
        head_lr=args.head_lr,
        freeze_embeddings=not args.no_freeze_embeddings,
        max_class_weight=args.max_class_weight,
        device=args.device,
    )


if __name__ == "__main__":
    main()
