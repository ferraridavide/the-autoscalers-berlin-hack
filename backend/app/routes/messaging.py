"""Interface 1 routes: Homeowner Messaging App REST & WebSocket."""

from __future__ import annotations

import hmac
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.deps import (
    HOMEOWNER_COOKIE_NAME,
    ActorContext,
    AppContainer,
    assert_actor_can_access_installation,
    get_container,
    get_ws_container,
    require_backoffice_or_homeowner,
    require_backoffice_user,
)
from app.store import UserRecord
from app.models import (
    MessageListResponse,
    OnlinePhonesResponse,
    RegisterMessagingRequest,
    RegisterMessagingResponse,
    WsErrorPayload,
    WsFrame,
    WsMarkReadPayload,
    WsSendMessagePayload,
    WsSessionConnectedPayload,
    WsTypingUpdatePayload,
    normalize_phone_number,
    utc_now,
)

router = APIRouter(tags=["messaging"])


@router.post("/api/v1/messaging/register", response_model=RegisterMessagingResponse)
def register_messaging(
    req: RegisterMessagingRequest,
    request: Request,
    response: Response,
    container: AppContainer = Depends(get_container),
) -> RegisterMessagingResponse:
    """Register or resume a homeowner demo phone number and return active threads."""
    normalized = normalize_phone_number(req.phone_number)
    if not normalized or len(normalized) < 4:
        raise HTTPException(
            status_code=422, detail="Phone number must contain at least 4 characters."
        )

    homeowner = container.store.upsert_homeowner(normalized, req.display_name)
    threads = container.store.list_threads_for_phone(
        homeowner.phone_number, online_phones=container.hub.online_phones()
    )
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
    )
    response.set_cookie(
        key=HOMEOWNER_COOKIE_NAME,
        value=homeowner.session_token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    ws_url = (
        f"/ws/messaging?phone={quote(homeowner.phone_number, safe='')}"
        f"&token={quote(homeowner.session_token, safe='')}"
    )
    return RegisterMessagingResponse(
        homeowner_id=homeowner.homeowner_id,
        phone_number=homeowner.phone_number,
        display_name=homeowner.display_name,
        session_token=homeowner.session_token,
        ws_url=ws_url,
        threads=threads,
    )


@router.get("/api/v1/messaging/online-phones", response_model=OnlinePhonesResponse)
def list_online_phones(
    _user: UserRecord | None = Depends(require_backoffice_user),
    container: AppContainer = Depends(get_container),
) -> OnlinePhonesResponse:
    """List currently connected homeowner phone numbers for 1-click installer demo selection."""
    return OnlinePhonesResponse(phones=container.hub.list_online_phones())


@router.get(
    "/api/v1/messaging/threads/{thread_id}/messages",
    response_model=MessageListResponse,
)
def get_thread_messages(
    thread_id: str,
    before: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    actor: ActorContext | None = Depends(require_backoffice_or_homeowner),
    container: AppContainer = Depends(get_container),
) -> MessageListResponse:
    """Return paginated messages for a homeowner thread in chronological order."""
    audit = container.store.get_installation_by_thread(thread_id)
    if audit is None:
        raise HTTPException(status_code=404, detail=f"Thread not found: {thread_id}")
    assert_actor_can_access_installation(actor, homeowner_phone=audit.homeowner_phone)
    return container.store.get_thread_messages(thread_id, before=before, limit=limit)


@router.websocket("/ws/messaging")
async def messaging_websocket(
    websocket: WebSocket,
    phone: str = Query(...),
    token: str = Query(...),
    container: AppContainer = Depends(get_ws_container),
) -> None:
    """Bidirectional WebSocket channel for the Homeowner Messaging App."""
    normalized = normalize_phone_number(phone)
    homeowner = container.store.get_homeowner_by_phone(normalized)
    if homeowner is None and normalized and not normalized.startswith("+"):
        # Handle callers that passed an unencoded '+' in the query string (decoded as space).
        homeowner = container.store.get_homeowner_by_phone(f"+{normalized}")
    await websocket.accept()

    if homeowner is None or not hmac.compare_digest(homeowner.session_token, token):
        await container.hub.send_frame(
            websocket,
            "error",
            WsErrorPayload(
                code="UNAUTHORIZED",
                message="Invalid phone number or session token. Please register again.",
                retryable=False,
            ),
        )
        await websocket.close(code=4401)
        return

    was_offline, connected_at = await container.hub.connect_homeowner(
        websocket, homeowner.phone_number, homeowner.display_name
    )
    container.store.touch_homeowner_seen(homeowner.phone_number, connected_at)

    if was_offline:
        await container.hub.broadcast_platform(
            "homeowner.presence_changed",
            {
                "phone_number": homeowner.phone_number,
                "online": True,
                "last_seen_at": connected_at.isoformat().replace("+00:00", "Z"),
            },
        )

    threads = container.store.list_threads_for_phone(
        homeowner.phone_number, online_phones=container.hub.online_phones()
    )
    await container.hub.send_frame(
        websocket,
        "session.connected",
        WsSessionConnectedPayload(
            homeowner_id=homeowner.homeowner_id,
            phone_number=homeowner.phone_number,
            threads=threads,
            server_time=utc_now(),
        ),
    )

    try:
        while True:
            raw = await websocket.receive_json()
            try:
                frame = WsFrame.model_validate(raw)
            except ValidationError as exc:
                await container.hub.send_frame(
                    websocket,
                    "error",
                    WsErrorPayload(
                        code="INVALID_FRAME",
                        message=f"Malformed WebSocket frame: {exc.error_count()} validation error(s).",
                        retryable=False,
                    ),
                )
                continue

            if frame.type == "ping":
                await container.hub.send_frame(
                    websocket,
                    "pong",
                    {"server_time": utc_now().isoformat().replace("+00:00", "Z")},
                )
            elif frame.type == "message.send":
                try:
                    payload = WsSendMessagePayload.model_validate(frame.payload)
                except ValidationError as exc:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="INVALID_PAYLOAD",
                            message=str(exc),
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue

                if not (payload.text and payload.text.strip()) and not payload.attachments:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="EMPTY_MESSAGE",
                            message="Message must contain text or at least one attachment.",
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue

                try:
                    await container.orchestrator.handle_homeowner_message(
                        phone_number=homeowner.phone_number,
                        payload=payload,
                    )
                except LookupError as exc:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="NOT_FOUND",
                            message=str(exc),
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                except PermissionError as exc:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="FORBIDDEN",
                            message=str(exc),
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
            elif frame.type == "message.read":
                try:
                    payload = WsMarkReadPayload.model_validate(frame.payload)
                except ValidationError as exc:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="INVALID_PAYLOAD",
                            message=str(exc),
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue

                target_audit = container.store.get_installation_by_thread(payload.thread_id)
                if target_audit is None:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="NOT_FOUND",
                            message=f"Unknown thread: {payload.thread_id}",
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue
                if target_audit.homeowner_phone != homeowner.phone_number:
                    await container.hub.send_frame(
                        websocket,
                        "error",
                        WsErrorPayload(
                            code="FORBIDDEN",
                            message="Thread does not belong to this homeowner phone.",
                            ref_event_id=frame.id,
                            retryable=False,
                        ),
                    )
                    continue

                updated = container.store.mark_thread_read(
                    payload.thread_id, payload.last_read_message_id
                )
                if updated is not None:
                    # Enrich live presence before broadcasting
                    updated = container.store.get_installation(
                        updated.audit_id, online_phones=container.hub.online_phones()
                    )
                    if updated is not None:
                        await container.hub.broadcast_platform(
                            "audit.state_changed",
                            {"state": updated.session.model_dump(mode="json")},
                            audit_id=updated.audit_id,
                        )
            elif frame.type == "typing.update":
                try:
                    WsTypingUpdatePayload.model_validate(frame.payload)
                except ValidationError:
                    pass
            else:
                await container.hub.send_frame(
                    websocket,
                    "error",
                    WsErrorPayload(
                        code="UNKNOWN_EVENT",
                        message=f"Unsupported event type: {frame.type}",
                        ref_event_id=frame.id,
                        retryable=False,
                    ),
                )
    except WebSocketDisconnect:
        pass
    finally:
        went_offline, disconnected_at = await container.hub.disconnect_homeowner(
            websocket, homeowner.phone_number
        )
        container.store.touch_homeowner_seen(homeowner.phone_number, disconnected_at)
        if went_offline:
            await container.hub.broadcast_platform(
                "homeowner.presence_changed",
                {
                    "phone_number": homeowner.phone_number,
                    "online": False,
                    "last_seen_at": disconnected_at.isoformat().replace("+00:00", "Z"),
                },
            )
