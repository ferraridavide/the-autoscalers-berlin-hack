"""Gemini LLM helper, PII masking, and ClickHouse OTLP tracing/analytics event logger."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any, TypeVar

from dotenv import load_dotenv
from pydantic import BaseModel

from app.telemetry import (
    emit_analytics_event,
    get_tracer,
    mask_pii,
    record_llm_metrics,
    record_span_exception,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env")

DEFAULT_FAST_MODEL = os.environ.get("GEMINI_FAST_MODEL", "gemini-3.8-flash")
DEFAULT_JUDGE_MODEL = os.environ.get("GEMINI_JUDGE_MODEL", "gemini-3.8-flash")

TModel = TypeVar("TModel", bound=BaseModel)

__all__ = [
    "DEFAULT_FAST_MODEL",
    "DEFAULT_JUDGE_MODEL",
    "generate_structured",
    "has_gemini_key",
    "log_analytics_event",
    "mask_pii",
]


def has_gemini_key() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY", "").strip())


def _generate_structured_sync(
    prompt: str,
    response_schema: type[TModel],
    *,
    model_name: str,
    temperature: float,
) -> TModel:
    from google import genai
    from google.genai import types

    tracer = get_tracer("app.agent.llm")
    t0 = time.perf_counter()
    with tracer.start_as_current_span("llm.generate_structured") as span:
        span.set_attribute("gen_ai.system", "gemini")
        span.set_attribute("gen_ai.request.model", model_name)
        span.set_attribute("gen_ai.request.temperature", float(temperature))
        span.set_attribute("llm.response_schema", response_schema.__name__)
        span.set_attribute("llm.prompt_chars", len(prompt))

        try:
            api_key = os.environ.get("GEMINI_API_KEY", "").strip()
            if not api_key:
                raise RuntimeError("GEMINI_API_KEY is not configured")

            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=response_schema,
                    temperature=temperature,
                ),
            )
            usage = getattr(resp, "usage_metadata", None)
            in_tokens: int | None = None
            out_tokens: int | None = None
            if usage is not None:
                raw_in = getattr(usage, "prompt_token_count", None)
                raw_out = getattr(usage, "candidates_token_count", None)
                if raw_in is not None:
                    in_tokens = int(raw_in)
                    span.set_attribute("gen_ai.usage.input_tokens", in_tokens)
                if raw_out is not None:
                    out_tokens = int(raw_out)
                    span.set_attribute("gen_ai.usage.output_tokens", out_tokens)

            if not resp.text:
                raise RuntimeError("Empty Gemini structured response")
            span.set_attribute("llm.response_chars", len(resp.text))
            parsed = response_schema.model_validate_json(resp.text)
            record_llm_metrics(
                model=model_name,
                operation=response_schema.__name__,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                status="ok",
                input_tokens=in_tokens,
                output_tokens=out_tokens,
            )
            return parsed
        except Exception as exc:
            record_span_exception(span, exc)
            record_llm_metrics(
                model=model_name,
                operation=response_schema.__name__,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                status="error",
            )
            raise


async def generate_structured(
    prompt: str,
    response_schema: type[TModel],
    *,
    model_name: str = DEFAULT_FAST_MODEL,
    temperature: float = 0.1,
) -> TModel:
    """Call Gemini with Pydantic structured JSON output asynchronously."""
    return await asyncio.to_thread(
        _generate_structured_sync,
        prompt,
        response_schema,
        model_name=model_name,
        temperature=temperature,
    )


def log_analytics_event(
    event_type: str,
    *,
    audit_id: str,
    point_id: str | None = None,
    latency_ms: float | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Best-effort masked analytics event exported to ClickHouse (OTLP traces/logs/metrics + optional SQL)."""
    emit_analytics_event(
        event_type,
        audit_id=audit_id,
        point_id=point_id,
        latency_ms=latency_ms,
        payload=payload,
    )
