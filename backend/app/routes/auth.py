"""Passwordless phone-only user account routes backed exclusively by Vonage Verify 2FA."""

from __future__ import annotations

import math
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from app.deps import (
    AppContainer,
    extract_bearer_token,
    get_container,
    require_authenticated_session,
)
from app.models import (
    AuthMeResponse,
    AuthOtpStartRequest,
    AuthOtpStartResponse,
    AuthOtpVerifyRequest,
    AuthSessionResponse,
    AuthUser,
    normalize_e164_phone,
    utc_now,
)
from app.services import (
    VerifyConfigError,
    VerifyExpiredError,
    VerifyInvalidCodeError,
    VerifyInvalidPhoneError,
    VerifyRateLimitError,
    VerifyUpstreamError,
)
from app.store import UserRecord, UserSessionRecord

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _to_auth_user(record: UserRecord) -> AuthUser:
    return AuthUser(
        user_id=record.user_id,
        phone_number=record.phone_number,
        created_at=record.created_at,
        last_login_at=record.last_login_at,
    )


@router.post("/otp/start", response_model=AuthOtpStartResponse)
async def start_otp_login(
    req: AuthOtpStartRequest,
    container: AppContainer = Depends(get_container),
) -> AuthOtpStartResponse:
    """Start a Vonage Verify API v2 SMS 2FA challenge for a phone-only user account."""
    try:
        phone_e164 = normalize_e164_phone(req.phone_number)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if container.verify_service is None:
        raise HTTPException(
            status_code=503,
            detail="Vonage Verify 2FA service is not available on this server.",
        )

    now = utc_now()
    cooldown_s = container.settings.auth_otp_cooldown_seconds
    if cooldown_s > 0:
        latest = container.store.get_latest_otp_challenge_for_phone(phone_e164)
        if latest is not None and latest.status == "pending":
            elapsed = (now - latest.created_at).total_seconds()
            if elapsed < cooldown_s:
                retry_after = max(1, math.ceil(cooldown_s - elapsed))
                raise HTTPException(
                    status_code=429,
                    detail=f"Please wait {retry_after}s before requesting another code.",
                    headers={"Retry-After": str(retry_after)},
                )

    window_start = now - timedelta(minutes=15)
    recent_count = container.store.count_recent_otp_challenges(phone_e164, window_start)
    if recent_count >= container.settings.auth_otp_max_per_window:
        raise HTTPException(
            status_code=429,
            detail="Too many verification code requests for this number. Please try again in 15 minutes.",
            headers={"Retry-After": "900"},
        )

    # Best-effort cancel any superseded pending challenge so Vonage allows resend cleanly.
    prev_pending = container.store.get_latest_pending_otp_challenge(phone_e164)
    if prev_pending is not None:
        await container.verify_service.cancel_verification(prev_pending.vonage_request_id)
        container.store.update_otp_challenge_status(prev_pending.challenge_id, status="cancelled")

    try:
        vonage_request_id = await container.verify_service.start_verification(phone_e164)
    except VerifyConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except VerifyInvalidPhoneError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except VerifyRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except VerifyUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    ttl_seconds = container.settings.vonage_channel_timeout
    challenge = container.store.create_otp_challenge(
        phone_number=phone_e164,
        vonage_request_id=vonage_request_id,
        expires_at=now + timedelta(seconds=ttl_seconds),
    )

    return AuthOtpStartResponse(
        challenge_id=challenge.challenge_id,
        phone_number=phone_e164,
        channel="sms",
        code_length=container.settings.vonage_code_length,
        expires_in_seconds=ttl_seconds,
        resend_after_seconds=cooldown_s,
    )


@router.post("/otp/verify", response_model=AuthSessionResponse)
async def verify_otp_login(
    req: AuthOtpVerifyRequest,
    container: AppContainer = Depends(get_container),
) -> AuthSessionResponse:
    """Verify a Vonage SMS OTP code and issue a revocable bearer session (auto-creating user on first login)."""
    try:
        phone_e164 = normalize_e164_phone(req.phone_number)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    code = req.code.strip()
    if not code.isdigit() or not (4 <= len(code) <= 10):
        raise HTTPException(
            status_code=422,
            detail="Verification code must be 4 to 10 numeric digits.",
        )

    if container.verify_service is None:
        raise HTTPException(
            status_code=503,
            detail="Vonage Verify 2FA service is not available on this server.",
        )

    challenge = container.store.get_otp_challenge(req.challenge_id)
    if challenge is None or challenge.phone_number != phone_e164:
        raise HTTPException(
            status_code=404,
            detail="Verification challenge not found. Please request a new code.",
        )

    if challenge.status != "pending":
        raise HTTPException(
            status_code=409,
            detail="This verification code has already been used or cancelled. Please request a new code.",
        )

    if challenge.expires_at <= utc_now():
        container.store.update_otp_challenge_status(challenge.challenge_id, status="expired")
        raise HTTPException(
            status_code=410,
            detail="Verification code expired. Please request a new code.",
        )

    try:
        verified = await container.verify_service.check_verification(
            challenge.vonage_request_id, code
        )
    except VerifyInvalidCodeError as exc:
        container.store.update_otp_challenge_status(
            challenge.challenge_id, increment_attempts=True
        )
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except VerifyExpiredError as exc:
        container.store.update_otp_challenge_status(
            challenge.challenge_id, status="expired", increment_attempts=True
        )
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    except VerifyConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except VerifyRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except VerifyUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if not verified:
        container.store.update_otp_challenge_status(
            challenge.challenge_id, increment_attempts=True
        )
        raise HTTPException(status_code=401, detail="Incorrect verification code.")

    container.store.update_otp_challenge_status(
        challenge.challenge_id, status="verified", increment_attempts=True
    )
    user, is_new_account = container.store.upsert_user_on_login(phone_e164)
    raw_token, session = container.store.create_user_session(
        user.user_id, ttl_hours=container.settings.auth_session_ttl_hours
    )

    return AuthSessionResponse(
        access_token=raw_token,
        token_type="bearer",
        expires_at=session.expires_at,
        is_new_account=is_new_account,
        user=_to_auth_user(user),
    )


@router.get("/me", response_model=AuthMeResponse)
def get_current_user(
    auth: tuple[UserRecord, UserSessionRecord] = Depends(require_authenticated_session),
) -> AuthMeResponse:
    """Return the authenticated phone-only user account and session expiry."""
    user, session = auth
    return AuthMeResponse(user=_to_auth_user(user), expires_at=session.expires_at)


@router.post("/logout")
def logout_current_session(
    request: Request,
    _auth: tuple[UserRecord, UserSessionRecord] = Depends(require_authenticated_session),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    """Revoke the current bearer session token."""
    raw_token = extract_bearer_token(request, allow_query=False)
    if raw_token:
        container.store.revoke_user_session(raw_token)
    return {"ok": True}
