"""Train calibrated embedding probes for Experiment B (`multilingual-e5-small`) and B-EN (`all-MiniLM-L6-v2`)."""

from __future__ import annotations

import argparse
import json

from ml.classifiers.embedding_probe import train_embedding_probe


def main() -> None:
    parser = argparse.ArgumentParser(description="Train SafeShip calibrated embedding probes (Exp B & B-EN)")
    parser.add_argument("--train-path", default="datasets/train.jsonl")
    parser.add_argument("--val-path", default="datasets/validation.jsonl")
    parser.add_argument("--seed", type=int, default=20261212)
    args = parser.parse_args()

    print("=== Training Experiment B: intfloat/multilingual-e5-small probe ===")
    m_e5 = train_embedding_probe(
        backbone_id="intfloat/multilingual-e5-small",
        train_path=args.train_path,
        val_path=args.val_path,
        output_dir="ml/artifacts/e5_small_probe",
        seed=args.seed,
        local_files_only=True,
    )
    print(json.dumps(m_e5["heads"], indent=2))
    print("Abstention:", m_e5["abstention"])

    print("\n=== Training Experiment B-EN: sentence-transformers/all-MiniLM-L6-v2 probe ===")
    m_en = train_embedding_probe(
        backbone_id="sentence-transformers/all-MiniLM-L6-v2",
        train_path=args.train_path,
        val_path=args.val_path,
        output_dir="ml/artifacts/minilm_en_probe",
        seed=args.seed,
        local_files_only=True,
    )
    print(json.dumps(m_en["heads"], indent=2))
    print("Abstention:", m_en["abstention"])


if __name__ == "__main__":
    main()
