#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

echo "[1/4] Generating deterministic synthetic datasets..."
.venv/bin/python datasets/generate_dataset.py

echo "[2/4] Running Gateway latency benchmark (ONNX INT8)..."
.venv/bin/python benchmarks/gateway/bench_gateway.py onnx_int8

echo "[3/4] Running 5-layer Ablation Study (ONNX INT8)..."
.venv/bin/python benchmarks/system/run_ablation.py onnx_int8

echo "[4/4] Running all 12 ShopFast Demo Scenarios (ONNX INT8)..."
.venv/bin/safeship demo --classifier onnx_int8
