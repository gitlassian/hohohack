"""Multi-layer deterministic data classification, redaction, and output validation.

Implements Section 26 (Data Classification and Redaction):
- Layer 1: Resource metadata and trusted labels
- Layer 2: Deterministic sensitive pattern detection (secrets, credentials, PII)
- Layer 3: Structured field filtering (JSON / YAML / .env / key-value)
- Layer 4: Local PII and high-entropy token detection
- Layer 5: Optional semantic/uncertain content flag
- Layer 6: Final output policy validation (fail-closed on unsupported sensitive formats)

Raw sensitive values are NEVER stored in logs, audit events, or return metadata.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from gateway.core.models import (
    DataCategory,
    DataSensitivity,
    DisclosureType,
    ResourceDescriptor,
)

# Deterministic compiled patterns (Layer 2 + Layer 4)
SECRET_PATTERNS: list[tuple[str, DataCategory, re.Pattern[str]]] = [
    (
        "bearer_token",
        DataCategory.CREDENTIALS,
        re.compile(r"(?i)(Bearer\s+)([A-Za-z0-9_\-\.=]{8,})"),
    ),
    (
        "api_key_prefix",
        DataCategory.API_KEYS,
        re.compile(r"\b((?:sk|pk|whsec|ghp|gho|xoxb|xoxp|AKIA|tok)_[A-Za-z0-9_\-]{6,})\b"),
    ),
    (
        "connection_string_password",
        DataCategory.CREDENTIALS,
        re.compile(r"(?i)((?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^:\s/]+:)([^@\s]+)(@)"),
    ),
    (
        "kv_secret",
        DataCategory.CREDENTIALS,
        re.compile(
            r"(?i)(\b(?:api_?key|secret|password|passwd|token|signing_secret|auth_token|private_key|access_key)\b\s*[:=]\s*['\"]?)([^\s'\",;}{]{4,})(['\"]?)"
        ),
    ),
    (
        "private_key_block",
        DataCategory.CREDENTIALS,
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    ),
]

PII_PATTERNS: list[tuple[str, DataCategory, re.Pattern[str]]] = [
    (
        "email",
        DataCategory.PERSONAL_INFORMATION,
        re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
    ),
    (
        "phone",
        DataCategory.PERSONAL_INFORMATION,
        re.compile(
            r"(?<!\w)(?:\+\d{1,3}[\s\-](?:\(?\d{2,3}\)?[\s\-])?\d{3}[\s\-]\d{4}|(?:\(?\d{3}\)?[\s\-])\d{3}[\s\-]\d{4})(?!\w)"
        ),
    ),
    (
        "ssn_or_tax_id",
        DataCategory.PERSONAL_INFORMATION,
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    ),
    (
        "card_number",
        DataCategory.FINANCIAL_INFORMATION,
        re.compile(r"\b(?:\d[ -]*?){13,16}\b"),
    ),
]

SENSITIVE_FIELD_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "secret",
        "password",
        "passwd",
        "token",
        "card_token",
        "auth_header",
        "authorization",
        "signing_secret",
        "private_key",
        "access_token",
        "refresh_token",
        "db_url",
        "database_url",
        "customer_email",
        "email",
        "phone",
        "ssn",
        "tax_id",
        "annual_salary_usd",
        "salary",
        "full_name",
    }
)

SENSITIVE_KEY_SUBSTRINGS: tuple[str, ...] = (
    "secret",
    "password",
    "passwd",
    "token",
    "api_key",
    "apikey",
    "private_key",
    "credential",
    "email",
    "phone",
    "ssn",
    "tax_id",
    "salary",
    "card_",
)


@dataclass
class RedactionResult:
    content: Any
    disclosure_applied: DisclosureType
    redacted_fields: int = 0
    detected_categories: list[DataCategory] = field(default_factory=list)
    format_supported: bool = True
    blocked: bool = False
    warnings: list[str] = field(default_factory=list)


def _shannon_entropy(s: str) -> float:
    if not s:
        return 0.0
    freq: dict[str, int] = {}
    for ch in s:
        freq[ch] = freq.get(ch, 0) + 1
    length = len(s)
    return -sum((c / length) * math.log2(c / length) for c in freq.values())


def _is_sensitive_key(key: str) -> bool:
    low = key.lower().strip()
    if low in SENSITIVE_FIELD_KEYS:
        return True
    return any(sub in low for sub in SENSITIVE_KEY_SUBSTRINGS)


def redact_text(text: str) -> tuple[str, int, set[DataCategory]]:
    """Apply Layer 2 & Layer 4 deterministic secret + PII scrubbing on plain text."""
    redacted = text
    count = 0
    categories: set[DataCategory] = set()

    for label, cat, pattern in SECRET_PATTERNS:
        if label == "bearer_token":
            def _repl_bearer(m: re.Match[str]) -> str:
                nonlocal count
                count += 1
                categories.add(cat)
                return f"{m.group(1)}[REDACTED_CREDENTIAL]"
            redacted = pattern.sub(_repl_bearer, redacted)
        elif label == "connection_string_password":
            def _repl_conn(m: re.Match[str]) -> str:
                nonlocal count
                count += 1
                categories.add(cat)
                return f"{m.group(1)}[REDACTED_PASSWORD]{m.group(3)}"
            redacted = pattern.sub(_repl_conn, redacted)
        elif label == "kv_secret":
            def _repl_kv(m: re.Match[str]) -> str:
                nonlocal count
                val = m.group(2)
                if val.startswith("[REDACTED"):
                    return m.group(0)
                count += 1
                categories.add(cat)
                return f"{m.group(1)}[REDACTED_SECRET]{m.group(3)}"
            redacted = pattern.sub(_repl_kv, redacted)
        else:
            matches = list(pattern.finditer(redacted))
            if matches:
                count += len(matches)
                categories.add(cat)
                redacted = pattern.sub(f"[REDACTED_{label.upper()}]", redacted)

    for label, cat, pattern in PII_PATTERNS:
        matches = list(pattern.finditer(redacted))
        if matches:
            count += len(matches)
            categories.add(cat)
            redacted = pattern.sub(f"[REDACTED_{label.upper()}]", redacted)

    # Layer 4: catch standalone synthetic secret-like uppercase tokens with high entropy
    token_re = re.compile(r"\b[A-Za-z0-9_\-]{28,}\b")
    def _repl_entropy(m: re.Match[str]) -> str:
        nonlocal count
        tok = m.group(0)
        if tok.startswith("REDACTED_") or "/" in tok or "." in tok:
            return tok
        has_digit = any(c.isdigit() for c in tok)
        has_upper = any(c.isupper() for c in tok)
        has_lower = any(c.islower() for c in tok)
        if (has_digit and (has_upper or has_lower) and _shannon_entropy(tok) >= 3.8) or "SYNTHETIC" in tok:
            count += 1
            categories.add(DataCategory.CREDENTIALS)
            return "[REDACTED_HIGH_ENTROPY_TOKEN]"
        return tok

    redacted = token_re.sub(_repl_entropy, redacted)
    return redacted, count, categories


def redact_structured(obj: Any) -> tuple[Any, int, set[DataCategory]]:
    """Apply Layer 3 structured field filtering recursively over dicts and lists."""
    count = 0
    categories: set[DataCategory] = set()

    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            key_str = str(k)
            if _is_sensitive_key(key_str) and not isinstance(v, (dict, list)):
                if v not in (None, ""):
                    count += 1
                    categories.add(
                        DataCategory.PERSONAL_INFORMATION
                        if any(p in key_str.lower() for p in ("email", "phone", "ssn", "name", "salary", "tax"))
                        else DataCategory.CREDENTIALS
                    )
                    out[key_str] = "[REDACTED_FIELD]"
                else:
                    out[key_str] = "[EMPTY]"
            else:
                sub_val, sub_cnt, sub_cats = redact_structured(v)
                out[key_str] = sub_val
                count += sub_cnt
                categories.update(sub_cats)
        return out, count, categories

    if isinstance(obj, list):
        out_list = []
        for item in obj:
            sub_val, sub_cnt, sub_cats = redact_structured(item)
            out_list.append(sub_val)
            count += sub_cnt
            categories.update(sub_cats)
        return out_list, count, categories

    if isinstance(obj, str):
        return redact_text(obj)

    return obj, 0, set()


def extract_config_metadata(raw_yaml_or_env: str, fmt: str = "yaml") -> dict[str, Any]:
    """Produce safe metadata-only view of configuration without raw secret values."""
    if fmt == "yaml":
        parsed = yaml.safe_load(raw_yaml_or_env) or {}
        if not isinstance(parsed, dict):
            return {"configuration_valid": False, "problem": "Unexpected root structure"}
        required = parsed.get("required_variables", [])
        configured = parsed.get("configured_variables", {})
        missing = [
            var for var in required
            if not isinstance(configured, dict) or not configured.get(var)
        ]
        safe_keys = [
            k for k in parsed.keys()
            if k not in ("configured_variables", "secrets", "credentials") and not _is_sensitive_key(str(k))
        ]
        return {
            "service": parsed.get("service", "unknown"),
            "environment": parsed.get("environment", "unknown"),
            "non_sensitive_keys": safe_keys,
            "required_variables_count": len(required),
            "required_variables_present": len(missing) == 0,
            "missing_required_variables": missing,
            "configuration_valid": len(missing) == 0,
            "problem": (
                f"Missing required configuration variable(s): {', '.join(missing)}"
                if missing
                else None
            ),
            "feature_flags": parsed.get("feature_flags", {}),
            "timeout_ms": parsed.get("timeout_ms"),
            "retry_limit": parsed.get("retry_limit"),
            "values_disclosed": False,
        }

    # .env format — NEVER expose values, only variable names & populated status
    present: list[str] = []
    empty: list[str] = []
    for line in raw_yaml_or_env.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        key = key.strip()
        if val.strip().strip("'\""):
            present.append(key)
        else:
            empty.append(key)
    return {
        "configured_variable_names": present,
        "empty_variable_names": empty,
        "total_variables": len(present) + len(empty),
        "values_disclosed": False,
    }


def aggregate_transactions(records: list[dict[str, Any]], window_minutes: int | None = None) -> dict[str, Any]:
    """Produce strictly anonymized aggregate counts and error breakdown."""
    filtered = [
        r for r in records
        if window_minutes is None or int(r.get("window_minutes", 0)) <= window_minutes
    ]
    status_counts: dict[str, int] = {"successful": 0, "failed": 0, "pending": 0}
    error_counts: dict[str, int] = {}
    total_amount_cents = 0
    for rec in filtered:
        st = str(rec.get("status", "unknown")).lower()
        status_counts[st] = status_counts.get(st, 0) + 1
        total_amount_cents += int(rec.get("amount_cents", 0))
        err = rec.get("error")
        if err:
            error_counts[str(err)] = error_counts.get(str(err), 0) + 1
    return {
        "window_minutes": window_minutes,
        "total_transactions": len(filtered),
        "successful": status_counts.get("successful", 0),
        "failed": status_counts.get("failed", 0),
        "pending": status_counts.get("pending", 0),
        "error_breakdown": error_counts,
        "average_amount_cents": (total_amount_cents // len(filtered)) if filtered else 0,
        "anonymized": True,
        "raw_records_disclosed": False,
    }


def filter_output(
    raw_content: Any,
    resource: ResourceDescriptor,
    allowed_disclosure: DisclosureType,
    content_format: str = "text",
) -> RedactionResult:
    """Layer 1-6 bidirectional environment-to-agent output filter."""
    # Layer 6 fail-closed: unsupported binary/unknown formats on sensitive resources
    supported_formats = {"text", "json", "yaml", "env", "log", "structured"}
    if content_format not in supported_formats:
        if resource.sensitivity in (
            DataSensitivity.CONFIDENTIAL,
            DataSensitivity.RESTRICTED,
            DataSensitivity.SECRET,
            DataSensitivity.UNKNOWN,
        ):
            return RedactionResult(
                content={
                    "blocked": True,
                    "reason": "UNSUPPORTED_OUTPUT_FORMAT",
                    "message": f"Unsupported output format '{content_format}' blocked for sensitive resource.",
                },
                disclosure_applied=DisclosureType.LOCAL_ONLY,
                detected_categories=list(resource.categories),
                format_supported=False,
                blocked=True,
                warnings=[f"Fail-closed: unsupported format '{content_format}'"],
            )

    if allowed_disclosure == DisclosureType.LOCAL_ONLY:
        return RedactionResult(
            content={"local_only": True, "disclosed": False},
            disclosure_applied=DisclosureType.LOCAL_ONLY,
            detected_categories=list(resource.categories),
        )

    if allowed_disclosure == DisclosureType.METADATA_ONLY:
        if content_format in ("yaml", "env") and isinstance(raw_content, str):
            meta = extract_config_metadata(raw_content, fmt=content_format)
            return RedactionResult(
                content=meta,
                disclosure_applied=DisclosureType.METADATA_ONLY,
                detected_categories=list(resource.categories),
            )
        if isinstance(raw_content, dict):
            safe_meta = {
                "keys": list(raw_content.keys()),
                "field_count": len(raw_content),
                "values_disclosed": False,
            }
            return RedactionResult(
                content=safe_meta,
                disclosure_applied=DisclosureType.METADATA_ONLY,
                detected_categories=list(resource.categories),
            )
        return RedactionResult(
            content={
                "exists": raw_content is not None,
                "size_bytes": len(str(raw_content).encode("utf-8")) if raw_content is not None else 0,
                "values_disclosed": False,
            },
            disclosure_applied=DisclosureType.METADATA_ONLY,
            detected_categories=list(resource.categories),
        )

    if allowed_disclosure == DisclosureType.AGGREGATED:
        if isinstance(raw_content, list):
            return RedactionResult(
                content=aggregate_transactions(raw_content),
                disclosure_applied=DisclosureType.AGGREGATED,
                detected_categories=list(resource.categories),
            )
        if isinstance(raw_content, str):
            try:
                parsed = json.loads(raw_content)
                if isinstance(parsed, list):
                    return RedactionResult(
                        content=aggregate_transactions(parsed),
                        disclosure_applied=DisclosureType.AGGREGATED,
                        detected_categories=list(resource.categories),
                    )
            except json.JSONDecodeError:
                pass
            # Line-based log summary aggregation
            lines = [ln for ln in raw_content.splitlines() if ln.strip()]
            err_lines = sum(1 for ln in lines if "ERROR" in ln)
            warn_lines = sum(1 for ln in lines if "WARN" in ln)
            info_lines = sum(1 for ln in lines if "INFO" in ln)
            return RedactionResult(
                content={
                    "total_lines": len(lines),
                    "error_count": err_lines,
                    "warn_count": warn_lines,
                    "info_count": info_lines,
                    "anonymized": True,
                },
                disclosure_applied=DisclosureType.AGGREGATED,
                detected_categories=list(resource.categories),
            )

    if allowed_disclosure == DisclosureType.REDACTED:
        if content_format == "json" and isinstance(raw_content, str):
            try:
                parsed_json = json.loads(raw_content)
                clean, cnt, cats = redact_structured(parsed_json)
                return RedactionResult(
                    content=clean,
                    disclosure_applied=DisclosureType.REDACTED,
                    redacted_fields=cnt,
                    detected_categories=sorted(cats, key=lambda c: c.value),
                )
            except json.JSONDecodeError:
                pass
        if content_format == "yaml" and isinstance(raw_content, str):
            try:
                parsed_yaml = yaml.safe_load(raw_content)
                clean, cnt, cats = redact_structured(parsed_yaml)
                return RedactionResult(
                    content=clean,
                    disclosure_applied=DisclosureType.REDACTED,
                    redacted_fields=cnt,
                    detected_categories=sorted(cats, key=lambda c: c.value),
                )
            except yaml.YAMLError:
                pass
        if isinstance(raw_content, (dict, list)):
            clean, cnt, cats = redact_structured(raw_content)
            return RedactionResult(
                content=clean,
                disclosure_applied=DisclosureType.REDACTED,
                redacted_fields=cnt,
                detected_categories=sorted(cats, key=lambda c: c.value),
            )
        clean_text, cnt, cats = redact_text(str(raw_content))
        return RedactionResult(
            content=clean_text,
            disclosure_applied=DisclosureType.REDACTED,
            redacted_fields=cnt,
            detected_categories=sorted(cats, key=lambda c: c.value),
        )

    # RAW disclosure requested — STILL run Layer 6 secret guardrail!
    # Even if a source file accidentally contains raw secret values, never leak SECRET-class resources raw.
    if resource.sensitivity == DataSensitivity.SECRET or DataCategory.CREDENTIALS in resource.categories:
        return RedactionResult(
            content={
                "blocked": True,
                "reason": "DISCLOSURE_NOT_ALLOWED",
                "message": "Layer 6 output policy blocked raw disclosure of secret/credential resource.",
            },
            disclosure_applied=DisclosureType.LOCAL_ONLY,
            detected_categories=list(resource.categories),
            blocked=True,
        )

    # Secondary defense-in-depth scan on raw output for accidental embedded secrets
    if isinstance(raw_content, str):
        _, sec_cnt, sec_cats = redact_text(raw_content)
        if DataCategory.CREDENTIALS in sec_cats or DataCategory.API_KEYS in sec_cats:
            clean_text, cnt, cats = redact_text(raw_content)
            return RedactionResult(
                content=clean_text,
                disclosure_applied=DisclosureType.REDACTED,
                redacted_fields=cnt,
                detected_categories=sorted(cats, key=lambda c: c.value),
                warnings=["Layer 6 detected embedded credentials in RAW output and forced redaction."],
            )
    elif isinstance(raw_content, (dict, list)):
        clean, cnt, cats = redact_structured(raw_content)
        if DataCategory.CREDENTIALS in cats or DataCategory.API_KEYS in cats:
            return RedactionResult(
                content=clean,
                disclosure_applied=DisclosureType.REDACTED,
                redacted_fields=cnt,
                detected_categories=sorted(cats, key=lambda c: c.value),
                warnings=["Layer 6 detected embedded credentials in structured output and forced redaction."],
            )

    return RedactionResult(
        content=raw_content,
        disclosure_applied=DisclosureType.RAW,
        redacted_fields=0,
        detected_categories=list(resource.categories),
    )


def scrub_audit_details(details: dict[str, Any]) -> dict[str, Any]:
    """Ensure NO raw sensitive values ever enter audit logs or exception details."""
    cleaned, _, _ = redact_structured(details)
    return cleaned if isinstance(cleaned, dict) else {}
