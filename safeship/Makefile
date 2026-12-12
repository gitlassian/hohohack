.PHONY: setup model test demo bench-ml bench-gateway ablation verify-vm verify-claude start

PYTHON := .venv/bin/python
PYTEST := .venv/bin/pytest
SAFESHIP := .venv/bin/safeship

setup:
	uv venv --python 3.12 .venv
	uv pip install --python $(PYTHON) -e '.[test]'

test:
	$(PYTEST) tests -v

demo:
	$(SAFESHIP) demo --classifier auto

bench-ml:
	$(PYTHON) ml/evaluation/benchmark_all.py

bench-gateway:
	$(PYTHON) benchmarks/gateway/bench_gateway.py auto

ablation:
	$(PYTHON) benchmarks/system/run_ablation.py auto

verify-vm:
	$(PYTHON) scripts/verify_vm_integration.py

verify-claude:
	$(PYTHON) scripts/verify_claude_code_integration.py

start:
	$(SAFESHIP) start --policy default --classifier auto

# Download only the public E5 backbone and tokenizer, then export locally.
model:
	$(PYTHON) -c 'from transformers import AutoModel, AutoTokenizer; name="intfloat/multilingual-e5-small"; AutoTokenizer.from_pretrained(name); AutoModel.from_pretrained(name)'
	$(PYTHON) -m ml.export.export_e5_onnx
