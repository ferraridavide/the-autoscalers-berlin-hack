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
