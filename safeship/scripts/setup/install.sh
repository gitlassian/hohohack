#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

echo "Setting up isolated SafeShip Python 3.12 environment..."
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[test]'

echo "Verifying installation..."
.venv/bin/pytest tests -q
echo "SafeShip setup complete. Run '.venv/bin/safeship start' to launch the gateway."
