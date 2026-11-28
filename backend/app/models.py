"""Frozen shared data contracts for Remote Site Check (Phase 0).

All 4 tracks (A: checklist/API/eval, B: photos/flags, C: voice/engine, D: frontend)
build against these models. Keep frontend/src/types.ts in sync with any updates.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Checklist schema & conversation points
# ---------------------------------------------------------------------------

ChecklistItemType = Literal[
    "Checkbox",
    "Radio",
    "Image",
    "Freetext",
    "Signature",
    "Title",
    "Description",
    "PlannedLayout",
    "Datasheets",
    "ComponentList",
    "CircuitPlan",
]

Audience = Literal["homeowner", "guided", "installer"]
CheckMode = Literal["homeowner", "consultant"]


class ChecklistPart(BaseModel):
    id: str
    text: str | None = None
    title: str | None = None
    required: bool = False
    max_attachments: int | None = None
    allowed_attachment_type: str | None = None


class ConditionalCondition(BaseModel):
    type: Literal["partFilled"] = "partFilled"
    filled: bool = True
    item_id: str
    part_id: str


class ConditionalAction(BaseModel):
    action: Literal["show", "hide"]
    condition: ConditionalCondition


class ChecklistItem(BaseModel):
    id: str
    path: list[int] = Field(description="[block_idx, segment_idx]")
    block_title: str = ""
    segment_title: str = ""
    type: ChecklistItemType
    title: str
    description: str | None = None
    required: bool = False
    is_dropdown: bool | None = None
    rows: int | None = None
    is_single_line: bool | None = None
    parts: list[ChecklistPart] = Field(default_factory=list)
    conditional_action: ConditionalAction | None = None


class Point(BaseModel):
    point_id: str
    title: str = ""
    block: str = ""
    segment: str = ""
    item_ids: list[str]
    audience: Audience
    script: str
    consultant_script: str | None = None
    criteria: list[str] = Field(default_factory=list)
    derive: dict[str, Any] | None = None
    critical: bool = False


# ---------------------------------------------------------------------------
# Conversation turns & photo inspection (B -> C)
# ---------------------------------------------------------------------------

Speaker = Literal["bot", "homeowner", "consultant"]


class Turn(BaseModel):
    turn_id: str
    check_id: str
    point_id: str
    speaker: Speaker
    text: str
    audio_file: str | None = None
    photo_files: list[str] = Field(default_factory=list)
    at: datetime = Field(default_factory=utc_now)


class PhotoQuality(BaseModel):
    blur: float = Field(description="Laplacian variance; higher is sharper")
    brightness: float = Field(description="Mean luminance 0-255")
    width: int | None = None
    height: int | None = None
    issues: list[str] = Field(default_factory=list)
    spoken_reasons: list[str] = Field(default_factory=list)


class Observation(BaseModel):
    key: str
    value: Any
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class PhotoCheck(BaseModel):
    file: str
    sha: str
    slot_part_id: str | None = None
    slot_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    on_target: bool = True
    what_is_wrong: str | None = None
    quality: PhotoQuality
    clear: bool = True
    observations: list[Observation] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Evidence, filled checklist items & point verdicts (C -> A)
# ---------------------------------------------------------------------------

EvidenceType = Literal["voice", "photo", "installer", "mirrored", "derived"]
ItemStatus = Literal[
    "complete",
    "needs_more",
    "conflict",
    "installer_todo",
    "not_applicable",
    "hidden",
]
ItemSource = Literal["ai", "installer", "mirrored"]
PointVerdict = Literal["complete", "needs_more", "conflict", "skipped"]


class Evidence(BaseModel):
    type: EvidenceType
    turn_id: str | None = None
    file: str | None = None
    quote: str | None = None


class FilledItem(BaseModel):
    item_id: str
    title: str = ""
    value: Any = None
    display_value: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence: list[Evidence] = Field(default_factory=list)
    superseded: list[Evidence] = Field(default_factory=list)
    status: ItemStatus = "needs_more"
    source: ItemSource = "ai"
    note: str | None = None


class RetakeRequest(BaseModel):
    file: str
    reason: str


class PointCheck(BaseModel):
    point_id: str
    title: str = ""
    verdict: PointVerdict
    missing: list[str] = Field(default_factory=list)
    retake: list[RetakeRequest] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    attempts: int = 0
    items: dict[str, FilledItem] = Field(default_factory=dict)
    photo_checks: list[PhotoCheck] = Field(default_factory=list)
    reply_text: str = ""


# ---------------------------------------------------------------------------
# Flags, mismatch scoring, decisions & full Check state (A -> D)
# ---------------------------------------------------------------------------

FlagLevel = Literal["low", "medium", "high"]
DecisionSuggestion = Literal["approve", "call", "visit"]
DecisionChoice = Literal["approve", "call", "visit", "more_requested"]
CheckStatus = Literal[
    "in_progress",
    "submitted",
    "approved",
    "call",
    "visit",
    "more_requested",
]


class Flag(BaseModel):
    flag_id: str = ""
    level: FlagLevel
    text: str
    item_ids: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    needs_site_visit: bool = False
    guidance_url: str | None = None


class MismatchReason(BaseModel):
    text: str
    weight: float
    item_ids: list[str] = Field(default_factory=list)


class Mismatch(BaseModel):
    score: float = 0.0
    reasons: list[MismatchReason] = Field(default_factory=list)
    suggestion: DecisionSuggestion = "approve"


class Decision(BaseModel):
    by: str
    at: datetime = Field(default_factory=utc_now)
    choice: DecisionChoice
    note: str | None = None


class Check(BaseModel):
    check_id: str
    token: str
    address: str
    homeowner_name: str | None = None
    mode: CheckMode = "homeowner"
    status: CheckStatus = "in_progress"
    current_point_id: str | None = None
    requested_point_ids: list[str] = Field(default_factory=list)
    installer_note: str | None = None
    total_points: int = 0
    completed_points: int = 0
    points: dict[str, PointCheck] = Field(default_factory=dict)
    turns: list[Turn] = Field(default_factory=list)
    flags: list[Flag] = Field(default_factory=list)
    mismatch: Mismatch = Field(default_factory=Mismatch)
    decision: Decision | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# Evaluation contracts
# ---------------------------------------------------------------------------

Persona = Literal["accurate", "sloppy"]


class TruthSheet(BaseModel):
    case_id: str
    label: str = ""
    facts: dict[str, Any] = Field(default_factory=dict)
    photos: dict[str, str] = Field(default_factory=dict)
    persona: Persona = "accurate"
    quirks: list[str] = Field(default_factory=list)
    expected_decision: DecisionSuggestion = "approve"


# ---------------------------------------------------------------------------
# REST API payload contracts (A <-> D)
# ---------------------------------------------------------------------------


class CreateCheckRequest(BaseModel):
    address: str
    homeowner_name: str | None = None
    mode: CheckMode = "homeowner"


class CreateCheckResponse(BaseModel):
    check_id: str
    token: str
    homeowner_url: str
    qr_svg: str | None = None


class NextTurnResponse(BaseModel):
    check_id: str
    status: CheckStatus
    step_index: int
    total_steps: int
    section_label: str
    point: Point | None = None
    bot_turn: Turn | None = None
    point_check: PointCheck | None = None
    ready_to_submit: bool = False
    installer_note: str | None = None


class PatchItemRequest(BaseModel):
    value: Any
    display_value: str | None = None
    status: ItemStatus = "complete"
    note: str | None = None


class DecisionRequest(BaseModel):
    by: str
    choice: Literal["approve", "call", "visit"]
    note: str | None = None


class RequestMoreRequest(BaseModel):
    by: str
    point_ids: list[str]
    note: str | None = None


# ---------------------------------------------------------------------------
# Phase 0 v2: Messaging (WhatsApp stand-in) & Auditor Platform Contracts
# ---------------------------------------------------------------------------


def normalize_phone_number(phone: str) -> str:
    """Normalize arbitrary demo phone numbers by stripping formatting characters."""
    cleaned = "".join(ch for ch in phone.strip() if ch.isdigit() or ch == "+")
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    return cleaned or phone.strip()


AttachmentKind = Literal["image", "audio", "document"]
AttachmentRole = Literal["homeowner_photo", "reference_example", "annotated_retake"]
SenderRole = Literal["homeowner", "agent", "installer"]
MessageDeliveryStatus = Literal[
    "sending",
    "sent",
    "delivered",
    "read",
    "processing",
    "failed",
]
ThreadStatus = Literal["active", "waiting_review", "more_requested", "completed"]


class ChatAttachment(BaseModel):
    media_id: str
    kind: AttachmentKind = "image"
    url: str
    thumbnail_url: str | None = None
    mime_type: str
    width: int | None = None
    height: int | None = None
    caption: str | None = None
    role: AttachmentRole | None = None


class AttachmentRef(BaseModel):
    media_id: str
    caption: str | None = None


class MessageSender(BaseModel):
    role: SenderRole
    name: str
    avatar_url: str | None = None


class QuickReply(BaseModel):
    id: str
    label: str
    value: str


class ChatMessage(BaseModel):
    message_id: str
    client_msg_id: str | None = None
    thread_id: str
    audit_id: str
    sender: MessageSender
    text: str | None = None
    attachments: list[ChatAttachment] = Field(default_factory=list)
    point_id: str | None = None
    reply_to_message_id: str | None = None
    delivery_status: MessageDeliveryStatus = "sent"
    quick_replies: list[QuickReply] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class ThreadSummary(BaseModel):
    thread_id: str
    audit_id: str
    title: str
    installer_company: str = "Reonic Partner Installer"
    status: ThreadStatus = "active"
    deadline_at: datetime
    unread_count: int = 0
    completed_points: int = 0
    total_points: int = 0
    last_message_preview: str | None = None
    last_message_at: datetime | None = None


# -- Interface 1 REST payloads (Homeowner Messaging App <-> Backend) --------


class RegisterMessagingRequest(BaseModel):
    phone_number: str
    display_name: str | None = None


class RegisterMessagingResponse(BaseModel):
    homeowner_id: str
    phone_number: str
    display_name: str | None = None
    session_token: str
    ws_url: str
    threads: list[ThreadSummary] = Field(default_factory=list)


class MediaUploadResponse(BaseModel):
    media_id: str
    kind: AttachmentKind = "image"
    mime_type: str
    url: str
    thumbnail_url: str | None = None
    size_bytes: int
    width: int | None = None
    height: int | None = None
    sha256: str


class MessageListResponse(BaseModel):
    messages: list[ChatMessage] = Field(default_factory=list)
    has_more: bool = False


# -- Interface 1 WebSocket envelope & event payloads ------------------------


class WsFrame(BaseModel):
    id: str
    type: str
    ts: datetime = Field(default_factory=utc_now)
    payload: dict[str, Any] = Field(default_factory=dict)


class WsSendMessagePayload(BaseModel):
    client_msg_id: str
    thread_id: str
    text: str | None = None
    attachments: list[AttachmentRef] = Field(default_factory=list)
    reply_to_message_id: str | None = None


class WsMarkReadPayload(BaseModel):
    thread_id: str
    last_read_message_id: str


class WsTypingUpdatePayload(BaseModel):
    thread_id: str
    is_typing: bool


class WsSessionConnectedPayload(BaseModel):
    homeowner_id: str
    phone_number: str
    threads: list[ThreadSummary] = Field(default_factory=list)
    server_time: datetime = Field(default_factory=utc_now)


class WsIncomingAuditNotificationPayload(BaseModel):
    thread: ThreadSummary
    title: str
    body: str


class WsMessageAckPayload(BaseModel):
    client_msg_id: str
    message_id: str
    thread_id: str
    delivery_status: Literal["sent", "processing"] = "sent"


class WsMessageReceivedPayload(BaseModel):
    message: ChatMessage


class WsMessageStatusPayload(BaseModel):
    thread_id: str
    message_id: str
    delivery_status: MessageDeliveryStatus
    photo_verdict: Literal["accepted", "retake_needed"] | None = None
    reason: str | None = None


class WsAgentTypingPayload(BaseModel):
    thread_id: str
    is_typing: bool
    status_hint: str | None = None


class WsThreadUpdatedPayload(BaseModel):
    thread_id: str
    status: ThreadStatus
    completed_points: int
    total_points: int
    deadline_at: datetime


class WsErrorPayload(BaseModel):
    code: str
    message: str
    ref_event_id: str | None = None
    retryable: bool = True


# -- Interface 2 payloads (Auditor / Installer Platform <-> Backend) --------

AuditStatus = Literal[
    "pending_contact",
    "in_progress",
    "submitted",
    "more_requested",
    "approved",
    "call",
    "visit",
]

AgentState = Literal[
    "queued",
    "awaiting_homeowner",
    "analyzing_input",
    "waiting_retake",
    "ready_for_review",
    "awaiting_followup",
    "paused",
    "completed",
    "error",
]


class AuditConnectionState(BaseModel):
    homeowner_phone: str
    homeowner_online: bool = False
    last_seen_at: datetime | None = None
    unread_by_homeowner_count: int = 0


class AuditAgentState(BaseModel):
    state: AgentState = "queued"
    status_detail: str | None = None
    current_point_id: str | None = None
    current_point_title: str | None = None
    step_index: int = 0
    total_steps: int = 0
    attempts_on_current_point: int = 0
    last_turn_at: datetime | None = None
    last_error: str | None = None


class ChecklistSummary(BaseModel):
    total_points: int = 0
    completed_points: int = 0
    needs_more_points: int = 0
    conflict_points: int = 0
    skipped_points: int = 0
    installer_todo_items: int = 0
    pending_retakes: int = 0


class FlagsSummary(BaseModel):
    high: int = 0
    medium: int = 0
    low: int = 0
    needs_site_visit: bool = False


class AuditSessionState(BaseModel):
    audit_id: str
    thread_id: str
    version: int = 1
    status: AuditStatus = "pending_contact"
    deadline_at: datetime
    is_overdue: bool = False
    connection: AuditConnectionState
    agent: AuditAgentState = Field(default_factory=AuditAgentState)
    checklist_summary: ChecklistSummary = Field(default_factory=ChecklistSummary)
    updated_at: datetime = Field(default_factory=utc_now)


class AuditSessionBadge(BaseModel):
    homeowner_online: bool = False
    agent_state: AgentState = "queued"
    current_point_id: str | None = None
    current_point_title: str | None = None
    last_activity_at: datetime | None = None


class MismatchSummary(BaseModel):
    score: float = 0.0
    suggestion: DecisionSuggestion = "approve"


class AuditSummary(BaseModel):
    audit_id: str
    thread_id: str
    address: str
    homeowner_name: str | None = None
    homeowner_phone: str
    status: AuditStatus = "pending_contact"
    deadline_at: datetime
    is_overdue: bool = False
    time_remaining_seconds: int = 0
    session_state: AuditSessionBadge = Field(default_factory=AuditSessionBadge)
    checklist_summary: ChecklistSummary = Field(default_factory=ChecklistSummary)
    flags_summary: FlagsSummary = Field(default_factory=FlagsSummary)
    mismatch: MismatchSummary = Field(default_factory=MismatchSummary)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class AuditChecklist(BaseModel):
    template_id: str = "reonic_pv_hp_v1"
    total_points: int = 0
    completed_points: int = 0
    ordered_point_ids: list[str] = Field(default_factory=list)
    points: dict[str, PointCheck] = Field(default_factory=dict)


class AuditDetail(BaseModel):
    audit_id: str
    thread_id: str
    address: str
    homeowner_name: str | None = None
    homeowner_phone: str
    mode: CheckMode = "homeowner"
    status: AuditStatus = "pending_contact"
    deadline_at: datetime
    is_overdue: bool = False
    installer_note: str | None = None
    requested_point_ids: list[str] = Field(default_factory=list)
    session: AuditSessionState
    checklist: AuditChecklist = Field(default_factory=AuditChecklist)
    flags: list[Flag] = Field(default_factory=list)
    mismatch: Mismatch = Field(default_factory=Mismatch)
    decision: Decision | None = None
    messages: list[ChatMessage] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class AuditListResponse(BaseModel):
    items: list[AuditSummary] = Field(default_factory=list)
    total: int = 0
    counts_by_status: dict[str, int] = Field(default_factory=dict)


class OnlinePhone(BaseModel):
    phone_number: str
    display_name: str | None = None
    connected_at: datetime = Field(default_factory=utc_now)


class OnlinePhonesResponse(BaseModel):
    phones: list[OnlinePhone] = Field(default_factory=list)


class CreateAuditRequest(BaseModel):
    homeowner_phone: str
    homeowner_name: str | None = None
    address: str
    deadline_at: datetime
    checklist_template_id: str = "reonic_pv_hp_v1"
    mode: CheckMode = "homeowner"
    installer_name: str | None = None
    initial_note: str | None = None


class UpdateAuditRequest(BaseModel):
    deadline_at: datetime | None = None
    agent_paused: bool | None = None
    installer_note: str | None = None


class SendInstallerMessageRequest(BaseModel):
    by: str
    text: str | None = None
    attachments: list[AttachmentRef] = Field(default_factory=list)


class NudgeRequest(BaseModel):
    by: str
    custom_text: str | None = None
