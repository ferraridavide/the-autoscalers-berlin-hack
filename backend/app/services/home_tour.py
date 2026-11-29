"""Post-questionnaire POV Home Tour Video task helpers (user-side for self-audit & bulk upload)."""

from __future__ import annotations

from app.models import AuditDetail, HomeTourStatus, QuickReply

HOME_TOUR_POINT_ID = "home_tour_video"
HOME_TOUR_UPLOAD_QR_ID = "qr_home_tour_upload"
HOME_TOUR_SKIP_QR_ID = "qr_home_tour_skip"
HOME_TOUR_UPLOAD_MARKER = "POV home tour video uploaded"

_HOME_TOUR_SKIP_VALUES: frozenset[str] = frozenset(
    {
        "skip home tour video for now",
        "skip home tour video",
        "skip video",
        "skip for now",
        "skip",
        "no video",
        "not possible",
        "cannot provide video",
        "can't provide video",
        "no home tour video",
    }
)

HOME_TOUR_REQUEST_PARAGRAPH = (
    "One last optional task (if possible): since all questionnaires are now complete, "
    "could you upload a short POV video of your house showing all views of the room where "
    "you want to install the solar component (walls, meter cabinet / inverter space, floor, "
    "and ceiling clearance)? This helps our engineers plan your installation accurately."
)

HOME_TOUR_SKIP_ACK_TEXT = (
    "No problem at all! Your completed site check is already with your installer for review. "
    "If you're able to record a quick POV video of the installation room later, you can upload "
    "it here anytime."
)


def home_tour_quick_replies() -> list[QuickReply]:
    """Quick-reply actions attached to the post-questionnaire home tour video prompt."""
    return [
        QuickReply(
            id=HOME_TOUR_UPLOAD_QR_ID,
            label="Upload POV home tour video",
            value="upload_home_tour_video",
        ),
        QuickReply(
            id=HOME_TOUR_SKIP_QR_ID,
            label="Skip for now",
            value="Skip home tour video for now",
        ),
    ]


def build_home_tour_prompt_text(homeowner_name: str | None, address: str) -> str:
    """Build standalone assistant prompt sent once all questionnaires are completed."""
    who = homeowner_name.strip() if homeowner_name and homeowner_name.strip() else "there"
    return (
        f"Hi {who}! All site-check questionnaires for {address} are now complete.\n\n"
        f"{HOME_TOUR_REQUEST_PARAGRAPH}"
    )


def is_questionnaire_completed(audit: AuditDetail) -> bool:
    """Return True only once all homeowner-facing questionnaire points are completed.

    Applies uniformly to both self-audit (`homeowner`) and `bulk_upload` modes:
    - Returns False while the audit is still `pending_contact`, `in_progress`, or `more_requested`.
    - Returns False if any non-installer questionnaire point (or any of its items) still has
      status/verdict `needs_more`.
    """
    if audit.status in ("pending_contact", "in_progress", "more_requested"):
        return False
    if not audit.checklist.points:
        return False

    questionnaire_points = [
        pc for pid, pc in audit.checklist.points.items() if not pid.endswith("_installer")
    ]
    if not questionnaire_points:
        return False

    for pc in questionnaire_points:
        if pc.verdict == "needs_more":
            return False
        for item in pc.items.values():
            if item.status == "needs_more":
                return False
    return True


def is_home_tour_skip_reply(text: str | None) -> bool:
    """Return True when a homeowner explicitly declines/skips the optional home tour video."""
    normalized = (text or "").strip().lower().rstrip(".!")
    if not normalized:
        return False
    return normalized in _HOME_TOUR_SKIP_VALUES or normalized.startswith("skip home tour")


def has_home_tour_prompt(audit: AuditDetail) -> bool:
    """Return True if the homeowner has already been prompted for a home tour video."""
    for msg in audit.messages:
        if msg.sender.role == "homeowner":
            continue
        if msg.point_id == HOME_TOUR_POINT_ID:
            return True
        if any(qr.id == HOME_TOUR_UPLOAD_QR_ID for qr in msg.quick_replies):
            return True
    return False


def has_home_tour_upload(audit: AuditDetail) -> bool:
    """Return True if the homeowner has already uploaded a POV home tour video."""
    marker_lower = HOME_TOUR_UPLOAD_MARKER.lower()
    for msg in audit.messages:
        if msg.sender.role != "homeowner":
            continue
        if msg.point_id == HOME_TOUR_POINT_ID and marker_lower in (msg.text or "").lower():
            return True
    return False


def compute_home_tour_status(audit: AuditDetail) -> HomeTourStatus:
    """Compute the homeowner-side home tour video task status for a thread."""
    if not is_questionnaire_completed(audit):
        return "locked"

    if has_home_tour_upload(audit):
        return "uploaded"

    skipped = False
    for msg in audit.messages:
        if msg.sender.role != "homeowner":
            continue
        if msg.point_id == HOME_TOUR_POINT_ID and is_home_tour_skip_reply(msg.text):
            skipped = True
    if skipped:
        return "skipped"

    return "prompted"
