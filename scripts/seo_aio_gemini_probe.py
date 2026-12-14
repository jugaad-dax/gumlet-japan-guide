#!/usr/bin/env python3
"""Manual, bounded real-API probe; never writes credentials or raw responses.

Run inside GitHub Actions with its existing GEMINI_API_KEY Secret. A model list
is not proof of inference access: every candidate gets a generate_content call.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from seo_aio_optimizer import MODEL, FALLBACK_MODELS

# Share optimizer candidates; only successful inference establishes access.
PROBE_MODELS = tuple(dict.fromkeys((MODEL, *FALLBACK_MODELS)))
FALLBACK_PROBE_MODELS = FALLBACK_MODELS
STATUSES = {"INVALID_ARGUMENT", "FAILED_PRECONDITION", "UNAUTHENTICATED", "PERMISSION_DENIED",
            "NOT_FOUND", "RESOURCE_EXHAUSTED", "INTERNAL", "UNAVAILABLE", "DEADLINE_EXCEEDED"}
REASONS = {"SERVICE_DISABLED", "BILLING_DISABLED", "CONSUMER_INVALID", "IAM_PERMISSION_DENIED",
           "API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED", "API_KEY_HTTP_REFERRER_BLOCKED",
           "API_KEY_IP_ADDRESS_BLOCKED", "ACCESS_TOKEN_SCOPE_INSUFFICIENT", "SECURITY_POLICY_VIOLATED",
           "VPC_SERVICE_CONTROLS", "RATE_LIMIT_EXCEEDED", "QUOTA_EXCEEDED", "API_KEY_NOT_FOUND",
           "API_KEY_REVOKED", "SERVICE_ACCOUNT_DISABLED", "FREE_TIER_VERIFICATION_REQUIRED"}


def error_fields(exc: Exception) -> dict:
    """Project only fixed, allowlisted diagnostics from the real API response."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    result = {"http_status": code if isinstance(code, int) and 100 <= code <= 599 else "unknown"}
    payload = getattr(exc, "details", None) or getattr(exc, "response_json", None)
    if isinstance(payload, dict):
        error = payload.get("error", payload)
        if isinstance(error, dict):
            if isinstance(error.get("status"), str) and error["status"] in STATUSES:
                result["api_status"] = error["status"]
            details = error.get("details", [])
            result["reasons"] = sorted({item["reason"] for item in details
                if isinstance(item, dict) and isinstance(item.get("reason"), str) and item["reason"] in REASONS}) if isinstance(details, list) else []
            message = str(error.get("message", "")).lower()
            phrases = {
                "api keys are not supported by this api": "API_KEY_NOT_SUPPORTED",
                "reported as leaked": "API_KEY_LEAKED",
                "model is overloaded": "MODEL_OVERLOADED",
                "high demand": "MODEL_HIGH_DEMAND",
                "api key not valid": "API_KEY_INVALID",
            }
            result["reasons"] = sorted(set(result["reasons"]) | {label for phrase, label in phrases.items() if phrase in message})
    return result


def emit(record: dict) -> None:
    print("GEMINI_PROBE " + json.dumps(record, sort_keys=True), flush=True)


def probe(models=PROBE_MODELS, backends=(False, True)) -> bool:
    from google import genai
    from google.genai import types

    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        emit({"operation": "configuration", "result": "missing_secret"})
        return False
    successes = []
    for vertexai in backends:
        backend = "vertex" if vertexai else "developer"
        client = None
        try:
            client = genai.Client(vertexai=vertexai, api_key=key, http_options=types.HttpOptions(
                base_url="https://aiplatform.googleapis.com/" if vertexai else "https://generativelanguage.googleapis.com/",
                api_version="v1" if vertexai else "v1beta", timeout=60000,
                retry_options=types.HttpRetryOptions(attempts=1)))
            try:
                listed = set()
                for item in client.models.list(config=types.ListModelsConfig(query_base=True, page_size=100)):
                    model = (item.name or "").rsplit("/", 1)[-1]
                    if model in models:
                        listed.add(model)
                emit({"backend": backend, "operation": "list", "result": "success", "candidates_listed": sorted(listed)})
            except Exception as exc:
                emit({"backend": backend, "operation": "list", "result": "error", **error_fields(exc)})
            for model in models:
                try:
                    response = client.models.generate_content(model=model,
                        contents='Return a JSON object with the single field probe set to the string ok.',
                        config=types.GenerateContentConfig(response_mime_type="application/json",
                            response_json_schema={"type": "object", "properties": {"probe": {"type": "string"}}, "required": ["probe"]},
                            temperature=1.0, max_output_tokens=1024,
                            thinking_config=types.ThinkingConfig(thinking_level="LOW")))
                    valid = json.loads(response.text or "null") == {"probe": "ok"}
                    emit({"backend": backend, "operation": "generate_content", "model": model,
                          "http_status": 200, "result": "success" if valid else "invalid_output"})
                    if valid:
                        successes.append({"backend": backend, "model": model})
                except Exception as exc:
                    emit({"backend": backend, "operation": "generate_content", "model": model,
                          "result": "error", **error_fields(exc)})
        except Exception as exc:
            # Never print exception str/repr, even on client construction errors.
            emit({"backend": backend, "operation": "client", "result": "error", **error_fields(exc)})
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    emit({"backend": backend, "operation": "close", "result": "error"})
    emit({"operation": "summary", "successful_combinations": successes})
    return bool(successes)


if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--fallback-only", action="store_true")
        args = parser.parse_args()
        ok = probe(FALLBACK_PROBE_MODELS, (False,)) if args.fallback_only else probe()
        sys.exit(0 if ok else 1)
    except Exception:
        emit({"operation": "probe", "result": "internal_error_raw_details_hidden"})
        sys.exit(1)
