"""Dependency container and FastAPI request/WebSocket accessors."""

from __future__ import annotations

import os
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, WebSocket

from app.agent import DummySessionAgent, SessionAgent, create_session_agent
from app.config import DEMO_BACKOFFICE_PHONE, Settings
from app.models import normalize_e164_phone
from app.services import (
    AgentOrchestrator,
    GradiumVoiceService,
    LivePropertyIntelService,
    PropertyIntelProvider,
    VerifyProvider,
    VoiceMemoProcessor,
    VoiceTranscriptionProvider,
    VonageVerifyService,
)
from app.services.clickhouse_olap import ClickHouseOLAPSync
from app.store import (
    HomeownerRecord,
    LocalObjectStore,
    SQLiteStore,
    UserRecord,
    UserSessionRecord,
)
from app.telemetry import emit_security_event
from app.ws import WsHub


@dataclass
class AppContainer:
    """Holds all singleton backend services bound to a FastAPI app instance."""

    settings: Settings
    store: SQLiteStore
    object_store: LocalObjectStore
    hub: WsHub
    property_service: PropertyIntelProvider | None
    voice_service: VoiceTranscriptionProvider | None
    verify_service: VerifyProvider | None
    voice_processor: VoiceMemoProcessor
    orchestrator: AgentOrchestrator
    clickhouse_olap: ClickHouseOLAPSync

    @classmethod
    def build(
        cls,
        *,
        settings: Settings | None = None,
        agent: SessionAgent | None = None,
        property_service: PropertyIntelProvider | None = ...,  # type: ignore[assignment]
        voice_service: VoiceTranscriptionProvider | None = ...,  # type: ignore[assignment]
        verify_service: VerifyProvider | None = ...,  # type: ignore[assignment]
    ) -> AppContainer:
        resolved_settings = settings or Settings.from_env()
        resolved_settings.data_dir.mkdir(parents=True, exist_ok=True)
        store = SQLiteStore(resolved_settings.db_path)
        object_store = LocalObjectStore(resolved_settings.media_dir)
        hub = WsHub()
        agent_mode = os.getenv("RSC_AGENT_MODE", "live").strip().lower()
        resolved_agent: SessionAgent = (
            agent
            if agent is not None
            else (DummySessionAgent() if agent_mode == "dummy" else create_session_agent())
        )
        resolved_property_service: PropertyIntelProvider | None = (
            LivePropertyIntelService() if property_service is ... else property_service
        )
        resolved_voice_service: VoiceTranscriptionProvider | None = (
            GradiumVoiceService(
                api_key=resolved_settings.gradium_api_key,
                base_url=resolved_settings.gradium_base_url,
                model_name=resolved_settings.gradium_stt_model,
                default_language=resolved_settings.gradium_language,
            )
            if voice_service is ...
            else voice_service
        )
        resolved_verify_service: VerifyProvider | None = (
            VonageVerifyService(
                api_key=resolved_settings.vonage_api_key,
                api_secret=resolved_settings.vonage_api_secret,
                brand=resolved_settings.vonage_brand,
                base_url=resolved_settings.vonage_verify_base_url,
                code_length=resolved_settings.vonage_code_length,
                channel_timeout=resolved_settings.vonage_channel_timeout,
            )
            if verify_service is ...
            else verify_service
        )
        voice_processor = VoiceMemoProcessor(
            store=store,
            object_store=object_store,
            provider=resolved_voice_service,
            default_language=resolved_settings.gradium_language,
        )
        orchestrator = AgentOrchestrator(
            store=store,
            object_store=object_store,
            hub=hub,
            agent=resolved_agent,
            property_service=resolved_property_service,
            auto_enrich_property=resolved_settings.auto_enrich_property,
            voice_processor=voice_processor,
            auto_transcribe_voice_memos=resolved_settings.auto_transcribe_voice_memos,
        )
        clickhouse_olap = ClickHouseOLAPSync()
        store.set_change_hooks(
            on_audit_changed=clickhouse_olap.sync_audit,
            on_message_added=clickhouse_olap.sync_message,
        )
        return cls(
            settings=resolved_settings,
            store=store,
            object_store=object_store,
            hub=hub,
            property_service=resolved_property_service,
            voice_service=resolved_voice_service,
            verify_service=resolved_verify_service,
            voice_processor=voice_processor,
            orchestrator=orchestrator,
            clickhouse_olap=clickhouse_olap,
        )

    def close(self) -> None:
        self.clickhouse_olap.close()
        self.store.close()


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def get_ws_container(websocket: WebSocket) -> AppContainer:
    return websocket.app.state.container


AUTH_COOKIE_NAME = "rsc_session"
HOMEOWNER_COOKIE_NAME = "rsc_homeowner_session"
BACKOFFICE_ROLES: frozenset[str] = frozenset({"backoffice", "admin"})


def is_phone_allowlisted_for_backoffice(phone_number: str, settings: Settings) -> bool:
    """Return True iff `phone_number` matches an explicitly allowlisted backoffice E.164 phone."""
    if not settings.backoffice_allowed_phones:
        return False
    try:
        normalized_phone = normalize_e164_phone(phone_number)
    except ValueError:
        return False
    return normalized_phone in settings.backoffice_allowed_phones


def is_backoffice_user(user: UserRecord, settings: Settings) -> bool:
    """Fail-closed authorization gate verifying that an authenticated user has backoffice authority.

    Holding an OTP-verified `UserSessionRecord` is NOT sufficient on its own: the user's phone
    must be explicitly allowlisted in `settings.backoffice_allowed_phones` (or match the dedicated
    `DEMO_BACKOFFICE_PHONE` when `settings.demo_auth_skip_enabled` is enabled), and if a `role`
    attribute is present on `user`, it must be in `BACKOFFICE_ROLES`.
    """
    is_demo_allowed = False
    if settings.demo_auth_skip_enabled:
        try:
            is_demo_allowed = normalize_e164_phone(user.phone_number) == DEMO_BACKOFFICE_PHONE
        except ValueError:
            is_demo_allowed = False
    if not is_demo_allowed and not is_phone_allowlisted_for_backoffice(
        user.phone_number, settings
    ):
        return False
    role = getattr(user, "role", None)
    if role is not None and role not in BACKOFFICE_ROLES:
        return False
    return True


def validate_backoffice_session(
    request: Request,
    container: AppContainer,
    *,
    allow_query: bool = False,
) -> tuple[UserRecord, UserSessionRecord] | None:
    """Validate a request's bearer/cookie session AND confirm backoffice authorization."""
    raw_token = extract_bearer_token(request, allow_query=allow_query)
    if not raw_token:
        return None
    validated = container.store.validate_user_session(raw_token)
    if validated is None:
        return None
    if not is_backoffice_user(validated[0], container.settings):
        return None
    return validated


@dataclass(frozen=True)
class ActorContext:
    """Resolved caller identity for endpoints shared by backoffice and homeowners."""

    is_backoffice: bool
    user: UserRecord | None = None
    homeowner: HomeownerRecord | None = None


def extract_homeowner_token(request: Request) -> str | None:
    header_token = (request.headers.get("x-homeowner-token") or "").strip()
    if header_token:
        return header_token
    cookie_token = (request.cookies.get(HOMEOWNER_COOKIE_NAME) or "").strip()
    if cookie_token:
        return cookie_token
    return None


def require_backoffice_or_homeowner(
    request: Request,
    container: AppContainer = Depends(get_container),
) -> ActorContext | None:
    """Require either an authorized backoffice session or a valid homeowner session when auth is enabled."""
    if not container.settings.auth_required:
        return None
    saw_unauthorized_user_session = False
    raw_token = extract_bearer_token(request, allow_query=False)
    if raw_token:
        validated = container.store.validate_user_session(raw_token)
        if validated is not None:
            user = validated[0]
            if is_backoffice_user(user, container.settings):
                return ActorContext(is_backoffice=True, user=user)
            saw_unauthorized_user_session = True
            emit_security_event(
                "auth.backoffice_forbidden",
                outcome="denied",
                actor=user.phone_number,
                detail="Authenticated non-backoffice user denied backoffice authority",
                metadata={"user_id": user.user_id, "path": request.url.path},
            )
    ho_token = extract_homeowner_token(request)
    if ho_token:
        homeowner = container.store.get_homeowner_by_token(ho_token)
        if homeowner is not None:
            return ActorContext(is_backoffice=False, homeowner=homeowner)
    if saw_unauthorized_user_session:
        raise HTTPException(
            status_code=403,
            detail="Backoffice authorization required.",
        )
    raise HTTPException(
        status_code=401,
        detail="Authentication required.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def assert_actor_can_access_installation(
    actor: ActorContext | None,
    *,
    homeowner_phone: str | None,
) -> None:
    """Ensure a homeowner actor only accesses their own installation/thread."""
    if actor is None or actor.is_backoffice:
        return
    if (
        actor.homeowner is None
        or not homeowner_phone
        or homeowner_phone != actor.homeowner.phone_number
    ):
        raise HTTPException(
            status_code=403,
            detail="Access denied for this installation or thread.",
        )


def extract_bearer_token(request: Request, *, allow_query: bool = False) -> str | None:
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    cookie_token = (request.cookies.get(AUTH_COOKIE_NAME) or "").strip()
    if cookie_token:
        return cookie_token
    if allow_query:
        query_token = request.query_params.get("token", "").strip()
        if query_token:
            return query_token
    return None


def require_authenticated_session(
    request: Request,
    container: AppContainer = Depends(get_container),
) -> tuple[UserRecord, UserSessionRecord]:
    """Strictly require a valid Vonage-verified bearer session (used by /auth/me & /auth/logout)."""
    raw_token = extract_bearer_token(request, allow_query=False)
    if not raw_token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in with your phone number via Vonage 2FA.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    validated = container.store.validate_user_session(raw_token)
    if validated is None:
        raise HTTPException(
            status_code=401,
            detail="Session expired or invalid. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return validated


def require_backoffice_user(
    request: Request,
    container: AppContainer = Depends(get_container),
) -> UserRecord | None:
    """Require an authenticated and authorized backoffice user when `settings.auth_required` is enabled."""
    if not container.settings.auth_required:
        return None
    raw_token = extract_bearer_token(request, allow_query=False)
    if not raw_token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in with your phone number via Vonage 2FA.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    validated = container.store.validate_user_session(raw_token)
    if validated is None:
        raise HTTPException(
            status_code=401,
            detail="Session expired or invalid. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = validated[0]
    if not is_backoffice_user(user, container.settings):
        emit_security_event(
            "auth.backoffice_forbidden",
            outcome="denied",
            actor=user.phone_number,
            detail="Authenticated non-backoffice user denied backoffice route access",
            metadata={"user_id": user.user_id, "path": request.url.path},
        )
        raise HTTPException(
            status_code=403,
            detail="Backoffice authorization required.",
        )
    return user


def require_backoffice_user_or_query_token(
    request: Request,
    container: AppContainer = Depends(get_container),
) -> UserRecord | None:
    """Same as `require_backoffice_user`, also accepting `?token=` for EventSource/asset loads."""
    if not container.settings.auth_required:
        return None
    raw_token = extract_bearer_token(request, allow_query=True)
    if not raw_token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Sign in with your phone number via Vonage 2FA.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    validated = container.store.validate_user_session(raw_token)
    if validated is None:
        raise HTTPException(
            status_code=401,
            detail="Session expired or invalid. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = validated[0]
    if not is_backoffice_user(user, container.settings):
        emit_security_event(
            "auth.backoffice_forbidden",
            outcome="denied",
            actor=user.phone_number,
            detail="Authenticated non-backoffice user denied backoffice route access",
            metadata={"user_id": user.user_id, "path": request.url.path},
        )
        raise HTTPException(
            status_code=403,
            detail="Backoffice authorization required.",
        )
    return user


def validate_backoffice_ws_user(
    websocket: WebSocket,
    container: AppContainer,
    token: str | None = None,
) -> tuple[bool, UserRecord | None]:
    """Validate `/ws/platform` WebSocket auth via Authorization header, HttpOnly cookie, or legacy `?token=`."""
    if not container.settings.auth_required:
        return True, None
    raw_token = ""
    auth_header = websocket.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
    if not raw_token:
        raw_token = (websocket.cookies.get(AUTH_COOKIE_NAME) or "").strip()
    if not raw_token:
        raw_token = (token or "").strip()
    if not raw_token:
        return False, None
    validated = container.store.validate_user_session(raw_token)
    if validated is None:
        return False, None
    user = validated[0]
    if not is_backoffice_user(user, container.settings):
        emit_security_event(
            "auth.ws_backoffice_forbidden",
            outcome="denied",
            actor=user.phone_number,
            detail="Authenticated non-backoffice user denied /ws/platform access",
            metadata={"user_id": user.user_id},
        )
        return False, None
    return True, user
