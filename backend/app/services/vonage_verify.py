"""Vonage Verify API v2 SMS 2FA service."""

from __future__ import annotations

import logging
import time
from typing import Any, Protocol

import httpx

from app.telemetry import get_tracer, record_span_exception, record_verify_metrics

logger = logging.getLogger(__name__)


class VerifyError(Exception):
    """Base error for phone OTP verification operations."""


class VerifyConfigError(VerifyError):
    """Raised when Vonage Verify credentials are missing or rejected."""


class VerifyInvalidPhoneError(VerifyError):
    """Raised when Vonage rejects the target phone number."""


class VerifyRateLimitError(VerifyError):
    """Raised when Vonage rate-limits or rejects a concurrent verification."""


class VerifyInvalidCodeError(VerifyError):
    """Raised when the user submits an incorrect OTP code."""


class VerifyExpiredError(VerifyError):
    """Raised when the OTP request expired, was cancelled, or exceeded attempts."""


class VerifyUpstreamError(VerifyError):
    """Raised on transient network or 5xx upstream failures from Vonage."""


class VerifyProvider(Protocol):
    """Interface for phone 2FA providers (Vonage Verify v2 in prod, stub in tests)."""

    async def start_verification(self, phone_e164: str) -> str:
        """Send an SMS OTP to `phone_e164` and return the provider's `request_id`."""
        ...

    async def check_verification(self, request_id: str, code: str) -> bool:
        """Verify `code` for `request_id`. Returns True on success or raises VerifyError."""
        ...

    async def cancel_verification(self, request_id: str) -> None:
        """Best-effort cancel an in-flight verification request."""
        ...


def _extract_error_detail(response: httpx.Response) -> str:
    try:
        payload: Any = response.json()
        if isinstance(payload, dict):
            detail = payload.get("detail") or payload.get("title")
            if isinstance(detail, str) and detail.strip():
                return detail.strip()
    except Exception:
        pass
    return response.text.strip()[:200] or f"HTTP {response.status_code}"


class VonageVerifyService:
    """Vonage Verify API v2 client using HTTP Basic Auth (API key + secret) and SMS OTP."""

    def __init__(
        self,
        *,
        api_key: str | None,
        api_secret: str | None,
        brand: str = "ReonicCheck",
        base_url: str = "https://api.nexmo.com/v2/verify",
        code_length: int = 6,
        channel_timeout: int = 300,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = (api_key or "").strip() or None
        self._api_secret = (api_secret or "").strip() or None
        self._brand = (brand.strip() or "ReonicCheck")[:18]
        self._base_url = base_url.rstrip("/")
        self._code_length = max(4, min(10, code_length))
        self._channel_timeout = max(60, min(900, channel_timeout))
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    def _require_auth(self) -> httpx.BasicAuth:
        if not self._api_key or not self._api_secret:
            raise VerifyConfigError(
                "Vonage Verify is not configured. Set VONAGE_API_KEY and VONAGE_API_SECRET."
            )
        return httpx.BasicAuth(self._api_key, self._api_secret)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            auth=self._require_auth(),
            timeout=self._timeout_seconds,
            transport=self._transport,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )

    async def start_verification(self, phone_e164: str) -> str:
        # Vonage Verify API v2 requires E.164 digits without a leading '+'.
        to_digits = phone_e164.lstrip("+")
        payload = {
            "brand": self._brand,
            "code_length": self._code_length,
            "channel_timeout": self._channel_timeout,
            "workflow": [
                {
                    "channel": "sms",
                    "to": to_digits,
                }
            ],
        }
        tracer = get_tracer("app.services.vonage_verify")
        t0 = time.perf_counter()
        with tracer.start_as_current_span("vonage.start_verification") as span:
            span.set_attribute("verify.provider", "vonage")
            span.set_attribute("verify.operation", "start")
            span.set_attribute("verify.channel", "sms")
            try:
                async with self._client() as client:
                    response = await client.post(self._base_url, json=payload)
            except VerifyConfigError as exc:
                record_span_exception(span, exc)
                record_verify_metrics(
                    operation="start",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    status="config_error",
                )
                raise
            except httpx.HTTPError as exc:
                record_span_exception(span, exc)
                record_verify_metrics(
                    operation="start",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    status="network_error",
                )
                logger.warning("Vonage Verify start network error: %s", exc)
                raise VerifyUpstreamError("Unable to reach Vonage Verify service.") from exc

            span.set_attribute("http.response.status_code", response.status_code)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if response.status_code in (200, 202):
                data = response.json()
                request_id = data.get("request_id")
                if not isinstance(request_id, str) or not request_id.strip():
                    record_verify_metrics(
                        operation="start",
                        duration_ms=elapsed_ms,
                        status="upstream_error",
                        http_status=response.status_code,
                    )
                    raise VerifyUpstreamError("Vonage Verify returned an empty request_id.")
                record_verify_metrics(
                    operation="start",
                    duration_ms=elapsed_ms,
                    status="ok",
                    http_status=response.status_code,
                )
                return request_id.strip()

            detail = _extract_error_detail(response)
            if response.status_code in (401, 403):
                record_verify_metrics(operation="start", duration_ms=elapsed_ms, status="auth_error", http_status=response.status_code)
                logger.error("Vonage Verify authentication failed (%s): %s", response.status_code, detail)
                raise VerifyConfigError("Vonage Verify credentials were rejected by upstream.")
            if response.status_code == 409:
                record_verify_metrics(operation="start", duration_ms=elapsed_ms, status="rate_limited", http_status=response.status_code)
                raise VerifyRateLimitError(
                    "A verification code was already sent to this number. Please wait before resending."
                )
            if response.status_code == 422:
                record_verify_metrics(operation="start", duration_ms=elapsed_ms, status="invalid_phone", http_status=response.status_code)
                raise VerifyInvalidPhoneError(f"Invalid phone number: {detail}")
            if response.status_code == 429:
                record_verify_metrics(operation="start", duration_ms=elapsed_ms, status="rate_limited", http_status=response.status_code)
                raise VerifyRateLimitError("Too many verification requests. Please try again shortly.")
            record_verify_metrics(operation="start", duration_ms=elapsed_ms, status="upstream_error", http_status=response.status_code)
            logger.warning("Vonage Verify start failed (%s): %s", response.status_code, detail)
            raise VerifyUpstreamError(f"Failed to send verification code: {detail}")

    async def check_verification(self, request_id: str, code: str) -> bool:
        url = f"{self._base_url}/{request_id}"
        tracer = get_tracer("app.services.vonage_verify")
        t0 = time.perf_counter()
        with tracer.start_as_current_span("vonage.check_verification") as span:
            span.set_attribute("verify.provider", "vonage")
            span.set_attribute("verify.operation", "check")
            try:
                async with self._client() as client:
                    response = await client.post(url, json={"code": code.strip()})
            except VerifyConfigError as exc:
                record_span_exception(span, exc)
                record_verify_metrics(
                    operation="check",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    status="config_error",
                )
                raise
            except httpx.HTTPError as exc:
                record_span_exception(span, exc)
                record_verify_metrics(
                    operation="check",
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    status="network_error",
                )
                logger.warning("Vonage Verify check network error: %s", exc)
                raise VerifyUpstreamError("Unable to reach Vonage Verify service.") from exc

            span.set_attribute("http.response.status_code", response.status_code)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if response.status_code == 200:
                data = response.json()
                status_val = str(data.get("status", "")).lower()
                if status_val == "completed":
                    record_verify_metrics(
                        operation="check",
                        duration_ms=elapsed_ms,
                        status="ok",
                        http_status=response.status_code,
                    )
                    return True
                record_verify_metrics(
                    operation="check",
                    duration_ms=elapsed_ms,
                    status="invalid_code",
                    http_status=response.status_code,
                )
                raise VerifyInvalidCodeError("Verification code was not accepted.")

            detail = _extract_error_detail(response)
            if response.status_code == 400:
                record_verify_metrics(operation="check", duration_ms=elapsed_ms, status="invalid_code", http_status=response.status_code)
                raise VerifyInvalidCodeError("Incorrect verification code. Please try again.")
            if response.status_code == 404:
                record_verify_metrics(operation="check", duration_ms=elapsed_ms, status="expired", http_status=response.status_code)
                raise VerifyExpiredError("Verification request expired or was not found. Request a new code.")
            if response.status_code == 409:
                record_verify_metrics(operation="check", duration_ms=elapsed_ms, status="expired", http_status=response.status_code)
                raise VerifyExpiredError("Verification request is no longer active. Request a new code.")
            if response.status_code == 410:
                record_verify_metrics(operation="check", duration_ms=elapsed_ms, status="expired", http_status=response.status_code)
                raise VerifyExpiredError("Too many incorrect attempts. Please request a new code.")
            if response.status_code in (401, 403):
                record_verify_metrics(operation="check", duration_ms=elapsed_ms, status="auth_error", http_status=response.status_code)
                logger.error("Vonage Verify check auth failed (%s): %s", response.status_code, detail)
                raise VerifyConfigError("Vonage Verify credentials were rejected by upstream.")
            if response.status_code == 422:
                record_verify_metrics(operation="check", duration_ms=elapsed_ms, status="invalid_code", http_status=response.status_code)
                raise VerifyInvalidCodeError(f"Invalid verification code format: {detail}")
            if response.status_code == 429:
                record_verify_metrics(operation="check", duration_ms=elapsed_ms, status="rate_limited", http_status=response.status_code)
                raise VerifyRateLimitError("Too many verification checks. Please wait a moment.")
            record_verify_metrics(operation="check", duration_ms=elapsed_ms, status="upstream_error", http_status=response.status_code)
            logger.warning("Vonage Verify check failed (%s): %s", response.status_code, detail)
            raise VerifyUpstreamError(f"Failed to verify code: {detail}")

    async def cancel_verification(self, request_id: str) -> None:
        url = f"{self._base_url}/{request_id}"
        try:
            async with self._client() as client:
                await client.delete(url)
        except Exception as exc:
            logger.debug("Best-effort Vonage cancel for %s failed: %s", request_id, exc)
