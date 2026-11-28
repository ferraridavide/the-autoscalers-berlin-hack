"""Friendly, concise reply builder for homeowner and consultant modes."""

from __future__ import annotations

from app.models import CheckMode, Point, PointCheck


def script_for_point(point: Point, mode: CheckMode = "homeowner") -> str:
    if mode == "consultant" and point.consultant_script:
        return point.consultant_script
    return point.script


def build_greeting(
    homeowner_name: str | None,
    address: str,
    first_point: Point,
    *,
    mode: CheckMode = "homeowner",
    initial_note: str | None = None,
) -> str:
    who = homeowner_name or "there"
    intro = (
        f"Hi {who}! I'm your Reonic site check assistant for {address}."
        if mode == "homeowner"
        else f"Site check started (consultant mode) for {address}."
    )
    note_part = f" Note from your installer: {initial_note}" if initial_note else ""
    return f"{intro}{note_part}\n\n{script_for_point(first_point, mode)}"


def build_retake_reply(point: Point, point_check: PointCheck, mode: CheckMode = "homeowner") -> str:
    if point_check.retake:
        reason = point_check.retake[-1].reason
        safety = (
            " (Remember: only open the outer door and don't touch anything inside.)"
            if point.point_id == "pv_meter_cabinet" and mode == "homeowner"
            else ""
        )
        return f"I couldn't quite use that photo: {reason}{safety}"

    if point_check.missing:
        # Tailored natural follow-up for missing width or height
        missing_str = ", ".join(point_check.missing)
        if point.point_id == "hp_indoor_passage":
            if any("height" in m.lower() for m in point_check.missing) and not any(
                "width" in m.lower() for m in point_check.missing
            ):
                return "Got the doorway width — thanks! How high is the doorway or lowest beam (in cm)?"
            if any("width" in m.lower() for m in point_check.missing) and not any(
                "height" in m.lower() for m in point_check.missing
            ):
                return "Got the height — thanks! What is the clear width of the narrowest doorway (in cm)?"
            return "Could you please share both the clear width and the clear height of the narrowest doorway in cm?"
        return f"Thanks! To complete {point.title.lower()}, I still need: {missing_str}."

    return f"Could you share a bit more detail for {point.title.lower()}?"


def build_advance_reply(
    completed_point: Point,
    point_check: PointCheck,
    next_point: Point | None,
    *,
    mode: CheckMode = "homeowner",
    na_blocks: list[str] | None = None,
) -> str:
    # Brief, warm acknowledgement without arguing on conflicts
    if point_check.verdict == "conflict":
        ack = f"Thanks, that's clear — I've noted {completed_point.title.lower()} for your installer to review."
    elif point_check.verdict == "skipped":
        if point_check.attempts >= 2 and point_check.photo_checks:
            ack = (
                f"No worries — we'll move on and let your installer double-check "
                f"{completed_point.title.lower()}."
            )
        else:
            ack = f"No problem, I've marked {completed_point.title.lower()} for your installer."
    else:
        ack = f"Thanks, got {completed_point.title.lower()}!"

    if na_blocks:
        ack += f" I've also skipped the {', '.join(na_blocks)} section as not applicable."

    if next_point is None:
        return (
            f"{ack}\n\n"
            "That's everything! I've compiled your checklist, photos, and notes and sent "
            "them to your installer for review. They'll follow up shortly."
        )

    return f"{ack}\n\nNext up — {next_point.title}: {script_for_point(next_point, mode)}"


def build_followup_reply(
    point: Point,
    note: str | None = None,
    *,
    mode: CheckMode = "homeowner",
) -> str:
    note_txt = f" Note from installer: {note}" if note else ""
    return (
        f"Your installer asked for one quick follow-up on {point.title}.{note_txt}\n\n"
        f"{script_for_point(point, mode)}"
    )
