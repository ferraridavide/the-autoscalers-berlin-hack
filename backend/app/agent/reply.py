"""Friendly, concise reply builder for homeowner site checks."""

from __future__ import annotations

from app.models import CheckMode, Point, PointCheck


def script_for_point(point: Point, mode: CheckMode = "homeowner") -> str:
    del mode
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
    intro = f"Hi {who}! I'm your SiteCheck assistant for {address}."
    note_part = f" Note from your installer: {initial_note}" if initial_note else ""
    return f"{intro}{note_part}\n\n{script_for_point(first_point, mode)}"


_FRIENDLY_MISSING_PHRASES: dict[str, str] = {
    "is the building listed?": "whether the building is a listed historic monument",
    "ownership": "whether you own and live in the home",
    "is there a solar thermal system?": "whether you have a solar thermal system on your roof",
    "how is hot water supplied?": "how your hot water is heated (storage tank, instantaneous heater, or both)",
    "distance to neighbours": "the approximate distance from the outdoor unit spot to the nearest neighbour",
    "existing pv": "whether you already have any solar panels or balcony solar",
    "existing pv system?": "whether you already have any solar panels or balcony solar",
    "roof tile type": "what type of roof tiles or covering you have",
    "scaffolding possible?": "whether there is space around the house for scaffolding",
}


def _humanize_missing(missing: list[str]) -> str:
    phrases: list[str] = []
    for raw in missing:
        cleaned = raw.strip()
        if not cleaned:
            continue
        mapped = _FRIENDLY_MISSING_PHRASES.get(cleaned.lower())
        if mapped:
            phrases.append(mapped)
        else:
            phrases.append(cleaned.rstrip("?.!"))
    if not phrases:
        return ""
    if len(phrases) == 1:
        return phrases[0]
    if len(phrases) == 2:
        return f"{phrases[0]} and {phrases[1]}"
    return f"{', '.join(phrases[:-1])}, and {phrases[-1]}"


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
        # Tailored natural follow-ups for multi-part points
        lower_missing = [m.lower() for m in point_check.missing]
        if point.point_id == "hp_indoor_passage":
            if any("height" in m for m in lower_missing) and not any("width" in m for m in lower_missing):
                return "Got the doorway width — thanks! How high is the doorway or lowest beam (in cm)?"
            if any("width" in m for m in lower_missing) and not any("height" in m for m in lower_missing):
                return "Got the height — thanks! What is the clear width of the narrowest doorway (in cm)?"
            return "Could you please share both the clear width and the clear height of the narrowest doorway in cm?"
        if point.point_id == "hp_hot_water" and any("solar thermal" in m for m in lower_missing) and len(lower_missing) == 1:
            return "Got it — thanks! Do you also have a solar thermal system on your roof?"
        if point.point_id == "pv_building_scaffolding":
            need_listed = any("listed" in m for m in lower_missing)
            need_owner = any("owner" in m for m in lower_missing)
            if need_listed and need_owner:
                return "Thanks! Just two quick questions: are you the owner living in the home, and is the building a listed historic monument?"
            if need_listed:
                return "Thanks! Is the building a listed historic monument?"
            if need_owner:
                return "Thanks! Are you the owner living in the home, or is it rented?"

        humanized = _humanize_missing(point_check.missing)
        if humanized:
            return f"Thanks! Could you also let me know {humanized}?"

    return f"Could you share a bit more detail for {point.title.lower()}?"


def build_advance_reply(
    completed_point: Point,
    point_check: PointCheck,
    next_point: Point | None,
    *,
    mode: CheckMode = "homeowner",
    na_blocks: list[str] | None = None,
    include_home_tour_prompt: bool = False,
) -> str:
    # Brief, warm acknowledgement without arguing on conflicts
    if point_check.verdict == "conflict":
        ack = f"Thanks, that's clear — I've noted {completed_point.title.lower()} for your installer to review."
    elif point_check.verdict == "skipped":
        if point_check.attempts >= 2 and point_check.photo_checks:
            ack = (
                f"Okay, we'll skip {completed_point.title.lower()} for now — "
                f"I've flagged it so your inspector can review what's missing later."
            )
        else:
            ack = f"No problem, we'll skip {completed_point.title.lower()} for now and let your inspector follow up."
    else:
        ack = f"Thanks, got {completed_point.title.lower()}!"

    if na_blocks:
        ack += f" I've also skipped the {', '.join(na_blocks)} section as not applicable."

    if next_point is None:
        closing = (
            f"{ack}\n\n"
            "That's everything! I've compiled your checklist, photos, and notes and sent "
            "them to your installer for review. They'll follow up shortly."
        )
        if include_home_tour_prompt:
            from app.services.home_tour import HOME_TOUR_REQUEST_PARAGRAPH

            return f"{closing}\n\n{HOME_TOUR_REQUEST_PARAGRAPH}"
        return closing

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
