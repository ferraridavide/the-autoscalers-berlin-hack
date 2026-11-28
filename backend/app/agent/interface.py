"""Backend Core <-> Session Agent seam (Track 1 <-> Track 2).

Track 1 (Backend Core & WS Hub) calls into `SessionAgent` and handles HTTP/WS
serialization, media storage, and persistence.
Track 2 (Session Agent & AI Pipeline) implements `SessionAgent` without
depending on FastAPI or WebSocket internals.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol
from uuid import uuid4

from pydantic import BaseModel, Field

from app.models import (
    AgentState,
    AuditDetail,
    AuditStatus,
    ChatAttachment,
    ChatMessage,
    Flag,
    MessageSender,
    Mismatch,
    PointCheck,
    QuickReply,
    utc_now,
)


class AgentResult(BaseModel):
    """Structured output returned by a SessionAgent step."""

    outbound_messages: list[ChatMessage] = Field(default_factory=list)
    updated_points: dict[str, PointCheck] = Field(default_factory=dict)
    agent_state: AgentState = "awaiting_homeowner"
    status_detail: str | None = None
    audit_status: AuditStatus | None = None
    current_point_id: str | None = None
    current_point_title: str | None = None
    step_index: int | None = None
    total_steps: int | None = None
    attempts_on_current_point: int | None = None
    flags: list[Flag] | None = None
    mismatch: Mismatch | None = None


class FinalizeResult(BaseModel):
    """Cross-check flags and mismatch score produced on checklist completion."""

    flags: list[Flag] = Field(default_factory=list)
    mismatch: Mismatch = Field(default_factory=Mismatch)


class SessionAgent(Protocol):
    """Contract between Backend Core (Track 1) and the AI Session Agent (Track 2)."""

    async def start_session(self, audit: AuditDetail) -> AgentResult:
        """Produce the opening prompt (and optional reference image) for a new audit."""
        ...

    async def handle_homeowner_message(
        self,
        audit: AuditDetail,
        message: ChatMessage,
        media_paths: list[Path],
    ) -> AgentResult:
        """Process a homeowner message + uploaded image(s) and update checklist state."""
        ...

    async def handle_request_more(
        self,
        audit: AuditDetail,
        point_ids: list[str],
        note: str | None = None,
    ) -> AgentResult:
        """Reopen specific checklist points and ask the homeowner for follow-up."""
        ...

    async def finalize(self, audit: AuditDetail) -> FinalizeResult:
        """Compute cross-point flags and explainable mismatch score."""
        ...


class DummySessionAgent:
    """Deterministic stub agent so Track 1 (Backend Core) can run end-to-end before Track 2 lands."""

    def __init__(self, agent_name: str = "Reonic Site Assistant") -> None:
        self._sender = MessageSender(role="agent", name=agent_name)

    def _msg(
        self,
        audit: AuditDetail,
        text: str,
        *,
        point_id: str | None = None,
        attachments: list[ChatAttachment] | None = None,
        quick_replies: list[QuickReply] | None = None,
    ) -> ChatMessage:
        return ChatMessage(
            message_id=f"msg_{uuid4().hex[:10]}",
            thread_id=audit.thread_id,
            audit_id=audit.audit_id,
            sender=self._sender,
            text=text,
            attachments=attachments or [],
            point_id=point_id,
            delivery_status="delivered",
            quick_replies=quick_replies or [],
            created_at=utc_now(),
        )

    async def start_session(self, audit: AuditDetail) -> AgentResult:
        greeting = (
            f"Hi {audit.homeowner_name or 'there'}! We're preparing your site check for "
            f"{audit.address}. First, please open the door of your meter cabinet (don't touch "
            f"anything inside) and send a clear photo."
        )
        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    greeting,
                    point_id="pv_meter_cabinet",
                    quick_replies=[QuickReply(id="qr_skip", label="I can't find it", value="skip")],
                )
            ],
            agent_state="awaiting_homeowner",
            status_detail="Waiting for meter cabinet photo.",
            audit_status="in_progress",
            current_point_id="pv_meter_cabinet",
            current_point_title="Meter cabinet",
            step_index=1,
            total_steps=max(audit.checklist.total_points, 3),
            attempts_on_current_point=0,
        )

    async def handle_homeowner_message(
        self,
        audit: AuditDetail,
        message: ChatMessage,
        media_paths: list[Path],
    ) -> AgentResult:
        has_image = bool(message.attachments or media_paths)
        if not has_image:
            return AgentResult(
                outbound_messages=[
                    self._msg(
                        audit,
                        "Thanks for the message! Please attach a photo when you're ready so I can verify it.",
                        point_id=audit.session.agent.current_point_id,
                    )
                ],
                agent_state="awaiting_homeowner",
                status_detail="Waiting for photo attachment.",
            )

        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    "Got your photo — looks clear! I've updated the checklist and sent this to your installer.",
                    point_id=audit.session.agent.current_point_id,
                )
            ],
            agent_state="ready_for_review",
            status_detail="Stub agent marked check ready for review.",
            audit_status="submitted",
        )

    async def handle_request_more(
        self,
        audit: AuditDetail,
        point_ids: list[str],
        note: str | None = None,
    ) -> AgentResult:
        target = point_ids[0] if point_ids else None
        extra = f" Note from installer: {note}" if note else ""
        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    f"Your installer asked for one quick follow-up ({', '.join(point_ids) or 'details'}).{extra}",
                    point_id=target,
                )
            ],
            agent_state="awaiting_followup",
            status_detail=f"Follow-up requested for {', '.join(point_ids)}",
            audit_status="more_requested",
            current_point_id=target,
        )

    async def finalize(self, audit: AuditDetail) -> FinalizeResult:
        return FinalizeResult(flags=audit.flags, mismatch=audit.mismatch)
