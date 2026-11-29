"""WebSocket connection hub for Homeowner Messaging and Auditor Platform live pushes."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import WebSocket
from pydantic import BaseModel

from app.models import OnlinePhone, WsFrame, normalize_phone_number, utc_now
from app.telemetry import record_ws_presence_metrics
from app.telemetry import record_ws_presence_metrics
from app.telemetry import record_ws_presence_metrics
from app.telemetry import record_ws_presence_metrics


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
        self, websocket: WebSocket, audit_id: str | None = None
    ) -> None:
        async with self._lock:
            self._platform_subs[websocket] = _PlatformSubscription(
                websocket=websocket, audit_id=audit_id
            )

    async def disconnect_platform(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._platform_subs.pop(websocket, None)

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

        frame = make_ws_frame(event_type, payload)
        delivered = 0
        dead: list[WebSocket] = []
        for sub in subs:
            if sub.audit_id and audit_id and sub.audit_id != audit_id:
                continue
            try:
                await sub.websocket.send_json(frame)
                delivered += 1
            except Exception:
                dead.append(sub.websocket)

        if dead:
            async with self._lock:
                for ws in dead:
                    self._platform_subs.pop(ws, None)
        return delivered
