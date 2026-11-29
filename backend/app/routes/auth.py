"""Passwordless phone-only user account routes backed exclusively by Vonage Verify 2FA."""

from __future__ import annotations

import asyncio
import math
import time
from collections import OrderedDict, deque
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.config import DEMO_BACKOFFICE_PHONE
from app.deps import (
    AUTH_COOKIE_NAME,
    AppContainer,
    extract_bearer_token,
    get_container,
    is_backoffice_user,
    is_phone_allowlisted_for_backoffice,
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
from app.telemetry import emit_security_event, get_tracer

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_MAX_TRACKED_OTP_LOCKS = 1024
_MAX_TRACKED_IP_BUCKETS = 2048
_OTP_IP_WINDOW_SECONDS = 900.0


def _get_phone_lock(request: Request, phone_e164: str) -> asyncio.Lock:
    """Return a bounded per-phone asyncio.Lock scoped to the FastAPI app instance."""
    locks: OrderedDict[str, asyncio.Lock] | None = getattr(
        request.app.state, "_otp_phone_locks", None
    )
    if locks is None:
        locks = OrderedDict()
        request.app.state._otp_phone_locks = locks
    lock = locks.get(phone_e164)
    if lock is not None:
        locks.move_to_end(phone_e164)
        return lock
    lock = asyncio.Lock()
    locks[phone_e164] = lock
    if len(locks) > _MAX_TRACKED_OTP_LOCKS:
        for key in list(locks.keys()):
            if len(locks) <= _MAX_TRACKED_OTP_LOCKS:
                break
            if key != phone_e164 and not locks[key].locked():
                locks.pop(key, None)
    return lock


def _resolve_client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _enforce_ip_rate_limit(
    request: Request,
    *,
    client_ip: str,
    max_requests: int,
    window_seconds: float = _OTP_IP_WINDOW_SECONDS,
) -> None:
    """Enforce a bounded sliding-window per-IP rate limit on OTP start requests."""
    buckets: OrderedDict[str, deque[float]] | None = getattr(
        request.app.state, "_otp_ip_buckets", None
    )
    if buckets is None:
        buckets = OrderedDict()
        request.app.state._otp_ip_buckets = buckets

    now_mono = time.monotonic()
    cutoff = now_mono - window_seconds
    dq = buckets.get(client_ip)
    if dq is None:
        dq = deque()
        buckets[client_ip] = dq
        while len(buckets) > _MAX_TRACKED_IP_BUCKETS:
            buckets.popitem(last=False)
    else:
        buckets.move_to_end(client_ip)

    while dq and dq[0] <= cutoff:
        dq.popleft()

    if len(dq) >= max_requests:
        retry_after = max(1, math.ceil((dq[0] + window_seconds) - now_mono))
        emit_security_event(
            "auth.otp_ip_rate_limited",
            outcome="rate_limited",
            actor=client_ip,
            detail="Exceeded per-IP 15-minute OTP request window",
            metadata={"recent_count": len(dq), "max_requests": max_requests},
        )
        raise HTTPException(
            status_code=429,
            detail="Too many verification code requests from this network. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    dq.append(now_mono)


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
    request: Request,
    container: AppContainer = Depends(get_container),
) -> AuthOtpStartResponse:
    """Start a Vonage Verify API v2 SMS 2FA challenge for a phone-only user account."""
    try:
        phone_e164 = normalize_e164_phone(req.phone_number)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not is_phone_allowlisted_for_backoffice(phone_e164, container.settings):
        emit_security_event(
            "auth.otp_start_unauthorized_phone",
            outcome="denied",
            actor=phone_e164,
            detail="Phone number is not authorized for backoffice access",
        )
        raise HTTPException(
            status_code=403,
            detail="This phone number is not authorized for backoffice access.",
        )

    if container.verify_service is None:
        raise HTTPException(
            status_code=503,
            detail="Vonage Verify 2FA service is not available on this server.",
        )

    client_ip = _resolve_client_ip(request)
    phone_lock = _get_phone_lock(request, phone_e164)
    async with phone_lock:
        now = utc_now()
        cooldown_s = container.settings.auth_otp_cooldown_seconds
        if cooldown_s > 0:
            latest = container.store.get_latest_otp_challenge_for_phone(phone_e164)
            # Enforce cooldown regardless of whether prior challenge is pending, expired, cancelled, or locked.
            if latest is not None and latest.status != "verified":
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
            emit_security_event(
                "auth.otp_rate_limited",
                outcome="rate_limited",
                actor=phone_e164,
                detail="Exceeded 15-minute OTP request window",
                metadata={"recent_count": recent_count},
            )
            raise HTTPException(
                status_code=429,
                detail="Too many verification code requests for this number. Please try again in 15 minutes.",
                headers={"Retry-After": "900"},
            )

        _enforce_ip_rate_limit(
            request,
            client_ip=client_ip,
            max_requests=container.settings.auth_otp_max_per_ip_window,
        )

        # Best-effort cancel any superseded pending challenge so Vonage allows resend cleanly.
        prev_pending = container.store.get_latest_pending_otp_challenge(phone_e164)
        if prev_pending is not None:
            await container.verify_service.cancel_verification(prev_pending.vonage_request_id)
            container.store.update_otp_challenge_status(
                prev_pending.challenge_id, status="cancelled"
            )

        tracer = get_tracer("app.routes.auth")
        with tracer.start_as_current_span("auth.vonage_otp_start") as span:
            span.set_attribute("auth.provider", "vonage_verify_v2")
            span.set_attribute("auth.channel", "sms")
            try:
                vonage_request_id = await container.verify_service.start_verification(phone_e164)
            except VerifyConfigError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except VerifyInvalidPhoneError as exc:
                emit_security_event(
                    "auth.otp_start_invalid_phone",
                    outcome="denied",
                    actor=phone_e164,
                    detail=str(exc),
                )
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except VerifyRateLimitError as exc:
                emit_security_event(
                    "auth.otp_rate_limited",
                    outcome="rate_limited",
                    actor=phone_e164,
                    detail=str(exc),
                )
                raise HTTPException(status_code=429, detail=str(exc)) from exc
            except VerifyUpstreamError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

        ttl_seconds = container.settings.vonage_channel_timeout
        challenge = container.store.create_otp_challenge(
            phone_number=phone_e164,
            vonage_request_id=vonage_request_id,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )
        emit_security_event(
            "auth.otp_started",
            outcome="ok",
            actor=phone_e164,
            metadata={"challenge_id": challenge.challenge_id, "channel": "sms"},
        )

        return AuthOtpStartResponse(
            challenge_id=challenge.challenge_id,
            phone_number=phone_e164,
            channel="sms",
            code_length=container.settings.vonage_code_length,
            expires_in_seconds=ttl_seconds,
            resend_after_seconds=cooldown_s,
        )


def _set_session_cookie(
    response: Response,
    request: Request,
    raw_token: str,
    max_age_seconds: int,
) -> None:
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=raw_token,
        max_age=max(60, max_age_seconds),
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )


@router.post("/otp/verify", response_model=AuthSessionResponse)
async def verify_otp_login(
    req: AuthOtpVerifyRequest,
    request: Request,
    response: Response,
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

    if not is_phone_allowlisted_for_backoffice(phone_e164, container.settings):
        emit_security_event(
            "auth.otp_verify_unauthorized_phone",
            outcome="denied",
            actor=phone_e164,
            detail="Phone number is not authorized for backoffice access",
        )
        raise HTTPException(
            status_code=403,
            detail="This phone number is not authorized for backoffice access.",
        )

    if container.verify_service is None:
        raise HTTPException(
            status_code=503,
            detail="Vonage Verify 2FA service is not available on this server.",
        )

    max_attempts = container.settings.auth_otp_max_attempts
    outcome, challenge = container.store.claim_otp_challenge_for_verify(
        req.challenge_id,
        phone_e164,
        max_attempts=max_attempts,
    )
    if outcome == "not_found" or challenge is None:
        raise HTTPException(
            status_code=404,
            detail="Verification challenge not found. Please request a new code.",
        )
    if outcome == "too_many_attempts":
        emit_security_event(
            "auth.otp_locked",
            outcome="rate_limited",
            actor=phone_e164,
            detail="Exceeded maximum OTP verification attempts",
            metadata={"challenge_id": challenge.challenge_id, "attempts": challenge.attempts},
        )
        raise HTTPException(
            status_code=429,
            detail="Too many incorrect verification attempts. Please request a new code.",
        )
    if outcome == "already_used":
        raise HTTPException(
            status_code=409,
            detail="This verification code has already been used or cancelled. Please request a new code.",
        )
    if outcome == "expired":
        raise HTTPException(
            status_code=410,
            detail="Verification code expired. Please request a new code.",
        )

    def _record_failed_attempt() -> str:
        next_status = "locked" if (challenge.attempts + 1) >= max_attempts else "pending"
        container.store.update_otp_challenge_status(
            challenge.challenge_id, status=next_status, increment_attempts=True
        )
        return next_status

    tracer = get_tracer("app.routes.auth")
    with tracer.start_as_current_span("auth.vonage_otp_verify") as span:
        span.set_attribute("auth.provider", "vonage_verify_v2")
        try:
            verified = await container.verify_service.check_verification(
                challenge.vonage_request_id, code
            )
        except VerifyInvalidCodeError as exc:
            next_status = _record_failed_attempt()
            emit_security_event(
                "auth.otp_verify_failed",
                outcome="denied",
                actor=phone_e164,
                detail="Incorrect OTP code",
                metadata={"challenge_id": challenge.challenge_id, "status": next_status},
            )
            if next_status == "locked":
                raise HTTPException(
                    status_code=429,
                    detail="Too many incorrect verification attempts. Please request a new code.",
                ) from exc
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except VerifyExpiredError as exc:
            container.store.update_otp_challenge_status(
                challenge.challenge_id, status="expired", increment_attempts=True
            )
            emit_security_event(
                "auth.otp_expired",
                outcome="denied",
                actor=phone_e164,
                detail="OTP challenge expired",
                metadata={"challenge_id": challenge.challenge_id},
            )
            raise HTTPException(status_code=410, detail=str(exc)) from exc
        except VerifyConfigError as exc:
            container.store.update_otp_challenge_status(challenge.challenge_id, status="pending")
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except VerifyRateLimitError as exc:
            container.store.update_otp_challenge_status(challenge.challenge_id, status="pending")
            emit_security_event(
                "auth.otp_rate_limited",
                outcome="rate_limited",
                actor=phone_e164,
                detail=str(exc),
            )
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except VerifyUpstreamError as exc:
            container.store.update_otp_challenge_status(challenge.challenge_id, status="pending")
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception:
            container.store.update_otp_challenge_status(challenge.challenge_id, status="pending")
            raise

    if not verified:
        next_status = _record_failed_attempt()
        emit_security_event(
            "auth.otp_verify_failed",
            outcome="denied",
            actor=phone_e164,
            detail="Verification returned false",
            metadata={"challenge_id": challenge.challenge_id, "status": next_status},
        )
        if next_status == "locked":
            raise HTTPException(
                status_code=429,
                detail="Too many incorrect verification attempts. Please request a new code.",
            )
        raise HTTPException(status_code=401, detail="Incorrect verification code.")

    container.store.update_otp_challenge_status(
        challenge.challenge_id, status="verified", increment_attempts=True
    )
    if not is_phone_allowlisted_for_backoffice(phone_e164, container.settings):
        emit_security_event(
            "auth.otp_verify_unauthorized_phone",
            outcome="denied",
            actor=phone_e164,
            detail="Phone number is not authorized for backoffice access",
        )
        raise HTTPException(
            status_code=403,
            detail="This phone number is not authorized for backoffice access.",
        )
    user, is_new_account = container.store.upsert_user_on_login(phone_e164)
    raw_token, session = container.store.create_user_session(
        user.user_id, ttl_hours=container.settings.auth_session_ttl_hours
    )
    _set_session_cookie(
        response,
        request,
        raw_token,
        max_age_seconds=container.settings.auth_session_ttl_hours * 3600,
    )
    emit_security_event(
        "auth.otp_verify_success",
        outcome="ok",
        actor=phone_e164,
        metadata={"user_id": user.user_id, "is_new_account": is_new_account},
    )

    return AuthSessionResponse(
        access_token=raw_token,
        token_type="bearer",
        expires_at=session.expires_at,
        is_new_account=is_new_account,
        user=_to_auth_user(user),
    )


@router.post("/demo-login", response_model=AuthSessionResponse)
def demo_login(
    request: Request,
    response: Response,
    container: AppContainer = Depends(get_container),
) -> AuthSessionResponse:
    """Issue a real backoffice session for the dedicated demo reviewer account when enabled."""
    if not container.settings.demo_auth_skip_enabled:
        emit_security_event(
            "auth.demo_login_disabled",
            outcome="denied",
            actor=DEMO_BACKOFFICE_PHONE,
            detail="Demo 2FA skip attempted while RSC_DEMO_AUTH_SKIP is disabled",
        )
        raise HTTPException(
            status_code=403,
            detail="Demo 2FA skip is disabled.",
        )

    user, is_new_account = container.store.upsert_user_on_login(DEMO_BACKOFFICE_PHONE)
    raw_token, session = container.store.create_user_session(
        user.user_id, ttl_hours=container.settings.auth_session_ttl_hours
    )
    _set_session_cookie(
        response,
        request,
        raw_token,
        max_age_seconds=container.settings.auth_session_ttl_hours * 3600,
    )
    emit_security_event(
        "auth.demo_login_success",
        outcome="ok",
        actor=DEMO_BACKOFFICE_PHONE,
        metadata={"user_id": user.user_id, "is_new_account": is_new_account},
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
    request: Request,
    response: Response,
    auth: tuple[UserRecord, UserSessionRecord] = Depends(require_authenticated_session),
    container: AppContainer = Depends(get_container),
) -> AuthMeResponse:
    """Return the authenticated authorized backoffice user account and session expiry."""
    user, session = auth
    if container.settings.auth_required and not is_backoffice_user(user, container.settings):
        emit_security_event(
            "auth.me_backoffice_forbidden",
            outcome="denied",
            actor=user.phone_number,
            detail="Authenticated non-backoffice user denied /auth/me access",
            metadata={"user_id": user.user_id},
        )
        raise HTTPException(
            status_code=403,
            detail="Backoffice authorization required.",
        )
    # Upgrade existing Bearer-only sessions seamlessly so WS/asset requests avoid ?token= query strings.
    raw_token = extract_bearer_token(request, allow_query=False)
    if raw_token and request.cookies.get(AUTH_COOKIE_NAME) != raw_token:
        remaining_seconds = int(max(60, (session.expires_at - utc_now()).total_seconds()))
        _set_session_cookie(response, request, raw_token, max_age_seconds=remaining_seconds)
    return AuthMeResponse(user=_to_auth_user(user), expires_at=session.expires_at)


@router.post("/logout")
async def logout_current_session(
    request: Request,
    response: Response,
    auth: tuple[UserRecord, UserSessionRecord] = Depends(require_authenticated_session),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    """Revoke the current bearer session token and disconnect active platform WebSockets."""
    user, session = auth
    raw_token = extract_bearer_token(request, allow_query=False)
    if raw_token:
        container.store.revoke_user_session(raw_token)
    disconnect_session = getattr(container.hub, "disconnect_session", None)
    if disconnect_session is not None:
        await disconnect_session(session.session_id)
    response.delete_cookie(key=AUTH_COOKIE_NAME, path="/", samesite="lax")
    emit_security_event(
        "auth.logout",
        outcome="ok",
        actor=user.phone_number,
        metadata={"user_id": user.user_id, "session_id": session.session_id},
    )
    return {"ok": True}
