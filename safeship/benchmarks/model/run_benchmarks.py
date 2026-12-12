"""Reproducible benchmark runner entrypoint for SafeShip ML models."""

from __future__ import annotations

import argparse

from ml.evaluation.benchmark_all import run_all_benchmarks


def main() -> None:
    parser = argparse.ArgumentParser(description="Run SafeShip ML Model Benchmarks (Experiments A–G)")
    parser.add_argument("--output", default="research/model_results.json")
    parser.add_argument("--policy", default="policies/default.yaml")
    parser.add_argument("--test-path", default="datasets/test.jsonl")
    parser.add_argument("--challenge-path", default="datasets/challenge.jsonl")
    args = parser.parse_args()
    run_all_benchmarks(
        output_path=args.output,
        policy_path=args.policy,
        test_path=args.test_path,
        challenge_path=args.challenge_path,
    )


if __name__ == "__main__":
    main()
