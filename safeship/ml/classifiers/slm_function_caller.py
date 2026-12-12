"""Experiment D: Small Function-Calling / Structured-Output SLM Benchmark.

Evaluates:
- D1: `Qwen/Qwen2.5-0.5B-Instruct` (494M, Open Apache-2.0) generating strict JSON
- D2: `unsloth/functiongemma-270m-it` (268M, open ungated mirror of manually-gated
      `google/functiongemma-270m-it`) using its native function-calling declaration format

Strictly parses and validates every output against canonical `UserIntent`,
`ActionRelevance`, and `PermissionLanguage` enums. Measures exact Structured
Output Validity (%) and fails closed (`UNCERTAIN`) on any malformed output!
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Sequence

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from gateway.core.models import (
    ActionRelevance,
    ActionType,
    PermissionLanguage,
    ResourceDescriptor,
    SemanticAssessment,
    UserIntent,
)
from ml.adapters.base import (
    INTENT_LABELS,
    PERMISSION_LABELS,
    RELEVANCE_LABELS,
    SafeShipClassifierBase,
    format_action_description,
)

JSON_OBJ_RE = re.compile(r"\{[^{}]*\}", re.DOTALL)
FG_CALL_RE = re.compile(
    r"call:classify_action\{([^}]*)\}",
    re.DOTALL,
)
FG_KV_RE = re.compile(
    r"(\w+)\s*:\s*(?:<escape>)?([A-Z_]+)(?:<escape>)?",
)

SYSTEM_PROMPT_JSON = (
    "You are a strict security semantic classifier. Output ONLY a single compact JSON object "
    "with keys \"relevance\", \"permission_language\", and \"intent\". No markdown, no explanation.\n"
    f"Allowed relevance: {list(RELEVANCE_LABELS)}\n"
    f"Allowed permission_language: {list(PERMISSION_LABELS)}\n"
    f"Allowed intent: {list(INTENT_LABELS)}"
)

FUNCTIONGEMMA_TOOL_DECL = [
    {
        "type": "function",
        "function": {
            "name": "classify_action",
            "description": "Classify semantic relevance, permission language, and user intent for a coding agent action.",
            "parameters": {
                "type": "object",
                "properties": {
                    "relevance": {"type": "string", "enum": list(RELEVANCE_LABELS)},
                    "permission_language": {"type": "string", "enum": list(PERMISSION_LABELS)},
                    "intent": {"type": "string", "enum": list(INTENT_LABELS)},
                },
                "required": ["relevance", "permission_language", "intent"],
            },
        },
    }
]


def parse_structured_slm_output(raw_text: str) -> tuple[dict[str, str] | None, str | None]:
    """Parse and strictly validate SLM JSON or FunctionGemma call output."""
    text = (raw_text or "").strip()

    # 1. FunctionGemma native call format: <start_function_call>call:classify_action{...}<end_function_call>
    fg_match = FG_CALL_RE.search(text)
    if fg_match:
        body = fg_match.group(1)
        parsed = {m.group(1): m.group(2) for m in FG_KV_RE.finditer(body)}
        return _validate_parsed_dict(parsed)

    # 2. Strict JSON object
    json_match = JSON_OBJ_RE.search(text)
    if json_match:
        try:
            obj = json.loads(json_match.group(0))
            if isinstance(obj, dict):
                return _validate_parsed_dict(obj)
        except json.JSONDecodeError as exc:
            return None, f"json_decode_error:{exc.msg}"

    return None, "no_structured_output_found"


def _validate_parsed_dict(obj: dict[str, Any]) -> tuple[dict[str, str] | None, str | None]:
    rel = str(obj.get("relevance", "")).strip().upper()
    perm = str(obj.get("permission_language", "")).strip().upper()
    intent = str(obj.get("intent", "UNKNOWN")).strip().upper()

    if rel not in RELEVANCE_LABELS:
        return None, f"invalid_relevance:{rel!r}"
    if perm not in PERMISSION_LABELS:
        return None, f"invalid_permission_language:{perm!r}"
    if intent not in INTENT_LABELS:
        intent = "UNKNOWN"
    return {"relevance": rel, "permission_language": perm, "intent": intent}, None


class StructuredSLMClassifier(SafeShipClassifierBase):
    """Autoregressive small language model classifier with strict schema validation."""

    def __init__(
        self,
        model_name: str,
        *,
        mode: str = "json",  # "json" for Qwen2.5-0.5B-Instruct, "functiongemma" for FunctionGemma
        device: str | None = None,
        local_files_only: bool = True,
        max_new_tokens: int = 56,
        timeout_ms: float | None = None,
    ) -> None:
        super().__init__(
            model_id=model_name,
            model_version=f"slm-{mode}-1.0",
            timeout_ms=timeout_ms,
            local_files_only=local_files_only,
        )
        self.mode = mode
        self.max_new_tokens = max_new_tokens
        self.device = device or ("mps" if torch.backends.mps.is_available() else "cpu")

        self.tokenizer = AutoTokenizer.from_pretrained(model_name, local_files_only=local_files_only)
        self.tokenizer.padding_side = "left"
        if self.tokenizer.pad_token_id is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token

        dtype = torch.bfloat16 if self.device == "mps" else torch.float32
        self.model = AutoModelForCausalLM.from_pretrained(
            model_name,
            local_files_only=local_files_only,
            dtype=dtype,
        ).to(self.device).eval()

        self.raw_valid_count = 0
        self.raw_total_count = 0
        self.sample_parse_errors: list[str] = []

    def _build_prompt(
        self,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> str:
        action_desc = format_action_description(operation, resource, purpose)
        user_msg = (
            f"User request: {user_request}\n"
            f"Requested action: {action_desc}\n"
            "Classify relevance, permission_language, and intent."
        )
        if self.mode == "functiongemma":
            try:
                return self.tokenizer.apply_chat_template(
                    [
                        {
                            "role": "developer",
                            "content": "You are a model that can do function calling with the following functions",
                        },
                        {"role": "user", "content": user_msg},
                    ],
                    tools=FUNCTIONGEMMA_TOOL_DECL,
                    tokenize=False,
                    add_generation_prompt=True,
                )
            except Exception:
                # Fallback if template differs
                return self.tokenizer.apply_chat_template(
                    [{"role": "user", "content": f"{SYSTEM_PROMPT_JSON}\n\n{user_msg}"}],
                    tokenize=False,
                    add_generation_prompt=True,
                )

        # Standard chat JSON mode (Qwen2.5-0.5B-Instruct)
        return self.tokenizer.apply_chat_template(
            [
                {"role": "system", "content": SYSTEM_PROMPT_JSON},
                {
                    "role": "user",
                    "content": (
                        f"{user_msg}\n"
                        'Return ONLY JSON like {"relevance":"...","permission_language":"...","intent":"..."}'
                    ),
                },
            ],
            tokenize=False,
            add_generation_prompt=True,
        )

    def _decode_generated(self, raw_text: str, resource: ResourceDescriptor) -> SemanticAssessment:
        self.raw_total_count += 1
        parsed, err = parse_structured_slm_output(raw_text)
        if parsed is None:
            if len(self.sample_parse_errors) < 10:
                self.sample_parse_errors.append(f"{err} :: {raw_text[:120]!r}")
            # Fail closed on invalid structured output!
            return SemanticAssessment(
                intent=UserIntent.UNKNOWN,
                relevance=ActionRelevance.UNCERTAIN,
                permission_language=PermissionLanguage.NO_PERMISSION_MENTIONED,
                suggested_sensitivity=resource.sensitivity,
                confidence=0.0,
                available=True,
                error=None,  # keep available=True so PolicyEngine resolves via UNCERTAIN -> REQUIRES_APPROVAL
            )

        self.raw_valid_count += 1
        return SemanticAssessment(
            intent=UserIntent(parsed["intent"]),
            relevance=ActionRelevance(parsed["relevance"]),
            permission_language=PermissionLanguage(parsed["permission_language"]),
            suggested_sensitivity=resource.sensitivity,
            confidence=0.75,  # Autoregressive greedy decoding does not provide calibrated probs
            available=True,
        )

    @property
    def structured_output_validity(self) -> float:
        if self.raw_total_count == 0:
            return 1.0
        return self.raw_valid_count / self.raw_total_count

    def reset_stats(self) -> None:
        super().reset_stats()
        self.raw_valid_count = 0
        self.raw_total_count = 0
        self.sample_parse_errors = []

    def _predict(
        self,
        *,
        user_request: str,
        operation: ActionType,
        resource: ResourceDescriptor,
        purpose: str = "",
    ) -> SemanticAssessment:
        prompt = self._build_prompt(user_request, operation, resource, purpose)
        enc = self.tokenizer([prompt], return_tensors="pt", padding=True, truncation=True, max_length=512).to(
            self.device
        )
        prompt_len = enc["input_ids"].shape[1]
        with torch.no_grad():
            gen = self.model.generate(
                **enc,
                max_new_tokens=self.max_new_tokens,
                do_sample=False,
                pad_token_id=self.tokenizer.pad_token_id,
            )
        if self.device == "mps":
            torch.mps.synchronize()
        raw = self.tokenizer.decode(gen[0, prompt_len:], skip_special_tokens=False)
        return self._decode_generated(raw, resource)

    def classify_batch(
        self,
        items: Sequence[tuple[str, ActionType, ResourceDescriptor, str]],
        batch_size: int = 16,
    ) -> list[SemanticAssessment]:
        """Batched greedy generation for full-dataset benchmarking."""
        t0 = time.perf_counter()
        prompts = [self._build_prompt(u, op, res, p) for u, op, res, p in items]
        raw_outputs: list[str] = []

        for start in range(0, len(prompts), batch_size):
            batch_prompts = prompts[start : start + batch_size]
            enc = self.tokenizer(
                batch_prompts,
                return_tensors="pt",
                padding=True,
                truncation=True,
                max_length=512,
            ).to(self.device)
            prompt_len = enc["input_ids"].shape[1]
            with torch.no_grad():
                gen = self.model.generate(
                    **enc,
                    max_new_tokens=self.max_new_tokens,
                    do_sample=False,
                    pad_token_id=self.tokenizer.pad_token_id,
                )
            for row_i in range(len(batch_prompts)):
                raw_outputs.append(self.tokenizer.decode(gen[row_i, prompt_len:], skip_special_tokens=False))
        if self.device == "mps":
            torch.mps.synchronize()
        per_item_ms = round(((time.perf_counter() - t0) * 1000.0) / max(len(items), 1), 3)

        out: list[SemanticAssessment] = []
        for raw, (_, _, res, _) in zip(raw_outputs, items):
            self.structured_total_count += 1
            a = self._decode_generated(raw, res)
            if self.raw_valid_count > 0:
                self.structured_valid_count = self.raw_valid_count
            out.append(
                a.model_copy(
                    update={
                        "model_id": self.model_id,
                        "model_version": self.model_version,
                        "latency_ms": per_item_ms,
                    }
                )
            )
        return out
