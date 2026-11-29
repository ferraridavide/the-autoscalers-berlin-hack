"""WebSocket connection hub for Homeowner Messaging and Auditor Platform live pushes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import WebSocket
from pydantic import BaseModel

from app.models import OnlinePhone, WsErrorPayload, WsFrame, normalize_phone_number, utc_now
from app.telemetry import emit_security_event, record_ws_presence_metrics

WS_CLOSE_SESSION_INVALID = 4401

SessionValidator = Callable[[], bool]


def _is_expired(expires_at: datetime | None, now: datetime) -> bool:
    if expires_at is None:
        return False
    exp = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=timezone.utc)
    return exp <= now


def make_ws_frame(event_type: str, payload: dict[str, Any] | BaseModel) -> dict[str, Any]:
    raw_payload = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    frame = WsFrame(
        id=f"evt_{uuid4().hex[:10]}",
        type=event_type,
        ts=utc_now(),
        payload=raw_payload,
    )
    return frame.model_dump(mode="json")


@dataclass
class _PlatformSubscription:
    websocket: WebSocket
    audit_id: str | None = None
    session_id: str | None = None
    user_id: str | None = None
    expires_at: datetime | None = None
    session_validator: SessionValidator | None = None


def _is_subscription_valid(sub: _PlatformSubscription, now: datetime | None = None) -> bool:
    check_now = now or utc_now()
    if _is_expired(sub.expires_at, check_now):
        return False
    if sub.session_validator is not None:
        try:
            return bool(sub.session_validator())
        except Exception:
            return False
    return True


class WsHub:
    """Manages active WebSocket clients for both frontends and tracks homeowner presence."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._homeowner_sockets: dict[str, set[WebSocket]] = {}
        self._online_meta: dict[str, OnlinePhone] = {}
        self._platform_subs: dict[WebSocket, _PlatformSubscription] = {}

    async def connect_homeowner(
        self,
        websocket: WebSocket,
        phone_number: str,
        display_name: str | None = None,
    ) -> tuple[bool, datetime]:
        normalized = normalize_phone_number(phone_number)
        now = utc_now()
        async with self._lock:
            sockets = self._homeowner_sockets.setdefault(normalized, set())
            was_offline = len(sockets) == 0
            sockets.add(websocket)
            if was_offline:
                self._online_meta[normalized] = OnlinePhone(
                    phone_number=normalized,
                    display_name=display_name,
                    connected_at=now,
                )
            elif display_name and not self._online_meta[normalized].display_name:
                self._online_meta[normalized] = OnlinePhone(
                    phone_number=normalized,
                    display_name=display_name,
                    connected_at=self._online_meta[normalized].connected_at,
                )
            active_count = len(self._online_meta)
        record_ws_presence_metrics(connected=True, active_count=active_count)
        return was_offline, now

    async def disconnect_homeowner(
        self, websocket: WebSocket, phone_number: str
    ) -> tuple[bool, datetime]:
        normalized = normalize_phone_number(phone_number)
        now = utc_now()
        async with self._lock:
            sockets = self._homeowner_sockets.get(normalized)
            if not sockets:
                return False, now
            sockets.discard(websocket)
            went_offline = len(sockets) == 0
            if went_offline:
                self._homeowner_sockets.pop(normalized, None)
                self._online_meta.pop(normalized, None)
            active_count = len(self._online_meta)
        record_ws_presence_metrics(connected=False, active_count=active_count)
        return went_offline, now

    def online_phones(self) -> set[str]:
        return set(self._online_meta.keys())

    def is_online(self, phone_number: str) -> bool:
        return normalize_phone_number(phone_number) in self._online_meta

    def list_online_phones(self) -> list[OnlinePhone]:
        return sorted(self._online_meta.values(), key=lambda p: p.connected_at, reverse=True)

    async def send_frame(
        self, websocket: WebSocket, event_type: str, payload: dict[str, Any] | BaseModel
    ) -> bool:
        frame = make_ws_frame(event_type, payload)
        try:
            await websocket.send_json(frame)
            return True
        except Exception:
            return False

    async def send_to_phone(
        self, phone_number: str, event_type: str, payload: dict[str, Any] | BaseModel
    ) -> int:
        normalized = normalize_phone_number(phone_number)
        async with self._lock:
            targets = list(self._homeowner_sockets.get(normalized, ()))
        if not targets:
            return 0

        frame = make_ws_frame(event_type, payload)
        delivered = 0
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(frame)
                delivered += 1
            except Exception:
                dead.append(ws)

        if dead:
            async with self._lock:
                sockets = self._homeowner_sockets.get(normalized)
                if sockets is not None:
                    for ws in dead:
                        sockets.discard(ws)
                    if not sockets:
                        self._homeowner_sockets.pop(normalized, None)
                        self._online_meta.pop(normalized, None)
        return delivered

    async def connect_platform(
        self,
        websocket: WebSocket,
        audit_id: str | None = None,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        expires_at: datetime | None = None,
        session_validator: SessionValidator | None = None,
    ) -> None:
        async with self._lock:
            self._platform_subs[websocket] = _PlatformSubscription(
                websocket=websocket,
                audit_id=audit_id,
                session_id=session_id,
                user_id=user_id,
                expires_at=expires_at,
                session_validator=session_validator,
            )

    async def disconnect_platform(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._platform_subs.pop(websocket, None)

    def is_platform_connected(self, websocket: WebSocket) -> bool:
        return websocket in self._platform_subs

    async def _close_invalid_platform_socket(
        self,
        websocket: WebSocket,
        *,
        code: int = WS_CLOSE_SESSION_INVALID,
        reason: str = "Session expired or revoked.",
        session_id: str | None = None,
        user_id: str | None = None,
    ) -> None:
        emit_security_event(
            "ws.platform_session_terminated",
            outcome="denied",
            actor=user_id,
            detail=reason,
            metadata={"session_id": session_id, "close_code": code},
        )
        try:
            await self.send_frame(
                websocket,
                "error",
                WsErrorPayload(
                    code="UNAUTHORIZED",
                    message=reason,
                    retryable=False,
                ),
            )
        except Exception:
            pass
        try:
            await websocket.close(code=code, reason=reason)
        except Exception:
            pass

    async def validate_platform_socket(
        self,
        websocket: WebSocket,
        *,
        code: int = WS_CLOSE_SESSION_INVALID,
        reason: str = "Session expired or revoked.",
    ) -> bool:
        """Verify that a connected platform WebSocket still has a valid, unrevoked session.

        If invalid, atomically removes the subscription and closes the socket with `4401`.
        Returns False if the socket was already removed or was just terminated.
        """
        async with self._lock:
            sub = self._platform_subs.get(websocket)
        if sub is None:
            return False
        if _is_subscription_valid(sub):
            return True
        popped: _PlatformSubscription | None = None
        async with self._lock:
            popped = self._platform_subs.pop(websocket, None)
        if popped is not None:
            await self._close_invalid_platform_socket(
                websocket,
                code=code,
                reason=reason,
                session_id=popped.session_id,
                user_id=popped.user_id,
            )
        return False

    async def disconnect_session(
        self,
        session_id: str,
        *,
        code: int = WS_CLOSE_SESSION_INVALID,
        reason: str = "Session revoked.",
    ) -> int:
        """Immediately disconnect and close all platform WebSockets bound to `session_id`."""
        if not session_id:
            return 0
        async with self._lock:
            to_close = [
                sub
                for sub in self._platform_subs.values()
                if sub.session_id == session_id
            ]
            for sub in to_close:
                self._platform_subs.pop(sub.websocket, None)
        for sub in to_close:
            await self._close_invalid_platform_socket(
                sub.websocket,
                code=code,
                reason=reason,
                session_id=sub.session_id,
                user_id=sub.user_id,
            )
        return len(to_close)

    async def disconnect_user(
        self,
        user_id: str,
        *,
        code: int = WS_CLOSE_SESSION_INVALID,
        reason: str = "User sessions revoked.",
    ) -> int:
        """Immediately disconnect and close all platform WebSockets bound to `user_id`."""
        if not user_id:
            return 0
        async with self._lock:
            to_close = [
                sub
                for sub in self._platform_subs.values()
                if sub.user_id == user_id
            ]
            for sub in to_close:
                self._platform_subs.pop(sub.websocket, None)
        for sub in to_close:
            await self._close_invalid_platform_socket(
                sub.websocket,
                code=code,
                reason=reason,
                session_id=sub.session_id,
                user_id=sub.user_id,
            )
        return len(to_close)

    async def disconnect_expired_platform_sessions(
        self,
        *,
        code: int = WS_CLOSE_SESSION_INVALID,
        reason: str = "Session expired or revoked.",
    ) -> int:
        """Sweep all connected platform WebSockets and close any expired or revoked sessions."""
        async with self._lock:
            subs = list(self._platform_subs.values())
        if not subs:
            return 0
        now = utc_now()
        invalid = [sub for sub in subs if not _is_subscription_valid(sub, now)]
        if not invalid:
            return 0
        to_close: list[_PlatformSubscription] = []
        async with self._lock:
            for sub in invalid:
                popped = self._platform_subs.pop(sub.websocket, None)
                if popped is not None:
                    to_close.append(popped)
        for sub in to_close:
            await self._close_invalid_platform_socket(
                sub.websocket,
                code=code,
                reason=reason,
                session_id=sub.session_id,
                user_id=sub.user_id,
            )
        return len(to_close)

    async def broadcast_platform(
        self,
        event_type: str,
        payload: dict[str, Any] | BaseModel,
        *,
        audit_id: str | None = None,
    ) -> int:
        async with self._lock:
            subs = list(self._platform_subs.values())
        if not subs:
            return 0

        now = utc_now()
        frame = make_ws_frame(event_type, payload)
        delivered = 0
        dead: list[WebSocket] = []
        invalid: list[_PlatformSubscription] = []
        for sub in subs:
            if not _is_subscription_valid(sub, now):
                invalid.append(sub)
                continue
            if sub.audit_id and audit_id and sub.audit_id != audit_id:
                continue
            try:
                await sub.websocket.send_json(frame)
                delivered += 1
            except Exception:
                dead.append(sub.websocket)

        to_close: list[_PlatformSubscription] = []
        if dead or invalid:
            async with self._lock:
                for ws in dead:
                    self._platform_subs.pop(ws, None)
                for sub in invalid:
                    popped = self._platform_subs.pop(sub.websocket, None)
                    if popped is not None:
                        to_close.append(popped)

        for sub in to_close:
            await self._close_invalid_platform_socket(
                sub.websocket,
                reason="Session expired or revoked.",
                session_id=sub.session_id,
                user_id=sub.user_id,
            )
        return delivered
