"""End-to-end simulated homeowner evaluation runner (A7).

Drives the real SiteCheckSessionAgent across 6 personas (Becker, Fischer, Hoffmann × accurate/sloppy),
combines with the 22 point cases, and writes eval/results/latest.json for /office/eval.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
EVAL_DIR = REPO_ROOT / "eval"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from app.agent.session_agent import SiteCheckSessionAgent
from app.telemetry import emit_eval_run_event, flush_telemetry
from app.models import (
    AuditConnectionState,
    AuditDetail,
    AuditSessionState,
    ChatMessage,
    MessageSender,
    PhotoCheck,
    TruthSheet,
    utc_now,
)
from run_point_cases import run_point_cases
from truth_sheets import build_truth_sheets

RESULTS_PATH = EVAL_DIR / "results" / "latest.json"


def _make_audit(sheet: TruthSheet) -> AuditDetail:
    return AuditDetail(
        audit_id=f"aud_sim_{sheet.case_id}",
        thread_id=f"thr_sim_{sheet.case_id}",
        address=f"{sheet.label} Demo House, Berlin",
        homeowner_name=sheet.label,
        homeowner_phone="+4915100000000",
        session=AuditSessionState(
            audit_id=f"aud_sim_{sheet.case_id}",
            thread_id=f"thr_sim_{sheet.case_id}",
            connection=AuditConnectionState(homeowner_phone="+4915100000000", homeowner_online=True),
        ),
    )


def _apply_agent_result(audit: AuditDetail, res: Any) -> None:
    audit.messages.extend(res.outbound_messages)
    for pid, pc in res.updated_points.items():
        audit.checklist.points[pid] = pc
    audit.session.agent.state = res.agent_state
    audit.session.agent.status_detail = res.status_detail
    if res.audit_status is not None:
        audit.status = res.audit_status
        audit.session.status = res.audit_status
    audit.session.agent.current_point_id = res.current_point_id
    audit.session.agent.current_point_title = res.current_point_title
    if res.step_index is not None:
        audit.session.agent.step_index = res.step_index
    if res.total_steps is not None:
        audit.session.agent.total_steps = res.total_steps
    if res.attempts_on_current_point is not None:
        audit.session.agent.attempts_on_current_point = res.attempts_on_current_point
    if res.flags is not None:
        audit.flags = res.flags


def _score_facts(sheet: TruthSheet, audit: AuditDetail) -> float:
    all_items = {}
    for pc in audit.checklist.points.values():
        all_items.update(pc.items)

    total = len(sheet.facts)
    if total == 0:
        return 1.0
    hits = 0
    for iid, expected in sheet.facts.items():
        item = all_items.get(iid)
        got = item.value if item else None
        if isinstance(expected, list):
            got_set = {str(x).lower() for x in (got if isinstance(got, list) else [got]) if x is not None}
            if {str(x).lower() for x in expected} == got_set:
                hits += 1
        elif got is not None and str(expected).strip().lower() == str(got).strip().lower():
            hits += 1
    return round(hits / total, 3)


async def simulate_one(
    sheet: TruthSheet,
    scripted_turns: dict[str, list[dict[str, Any]]],
    *,
    use_llm: bool = False,
) -> dict[str, Any]:
    agent = SiteCheckSessionAgent(use_llm=use_llm, allow_live_tavily=False)
    audit = _make_audit(sheet)
    start_res = await agent.start_session(audit)
    _apply_agent_result(audit, start_res)

    turn_cursor: dict[str, int] = {}
    turns = 1  # opening greeting

    for _ in range(30):
        if audit.status == "submitted" or audit.session.agent.current_point_id is None:
            break
        pid = audit.session.agent.current_point_id
        idx = turn_cursor.get(pid, 0)
        turn_cursor[pid] = idx + 1

        point_script = scripted_turns.get(pid) or []
        if idx < len(point_script):
            spec = point_script[idx]
        else:
            spec = {"text": "skip"}

        msg = ChatMessage(
            message_id=f"msg_sim_{turns}",
            thread_id=audit.thread_id,
            audit_id=audit.audit_id,
            sender=MessageSender(role="homeowner", name=sheet.label),
            text=spec.get("text", ""),
            point_id=pid,
            created_at=utc_now(),
        )
        audit.messages.append(msg)
        turns += 1

        mock_pc: PhotoCheck | None = spec.get("photo_check")
        if mock_pc is not None:
            # Feed the photo check directly through inspect_photos_parallel seam
            async def _fake_inspect(*args: Any, **kwargs: Any) -> list[PhotoCheck]:
                return [mock_pc]

            with (
                patch("app.agent.session_agent.inspect_photos_parallel", side_effect=_fake_inspect),
                patch.object(Path, "exists", return_value=True),
            ):
                res = await agent.handle_homeowner_message(audit, msg, [Path(mock_pc.file)])
        else:
            res = await agent.handle_homeowner_message(audit, msg, [])

        _apply_agent_result(audit, res)
        turns += len(res.outbound_messages)

    val_acc = _score_facts(sheet, audit)
    has_visit_flag = any(f.needs_site_visit for f in audit.flags)
    has_conflicts_or_skips = any(
        (
            pc.conflicts
            or (
                pc.verdict == "skipped"
                and pc.attempts > 0
                and not (pc.items and all(it.status == "not_applicable" for it in pc.items.values()))
            )
        )
        for pc in audit.checklist.points.values()
    )
    high_or_med_flags = sum(1 for f in audit.flags if f.level in ("high", "medium"))
    if has_visit_flag or (high_or_med_flags >= 2 and has_conflicts_or_skips):
        suggested = "visit"
    elif has_conflicts_or_skips or any(f.level == "high" for f in audit.flags):
        suggested = "call"
    else:
        suggested = "approve"
    passed = suggested == sheet.expected_decision

    return {
        "case_id": sheet.case_id,
        "home": sheet.label,
        "persona": sheet.persona,
        "value_accuracy": val_acc,
        "expected_decision": sheet.expected_decision,
        "suggested_decision": suggested,
        "turns": turns,
        "flags": [f.flag_id for f in audit.flags],
        "passed": passed,
    }


async def run_all_evals(*, use_llm: bool = False, write_output: bool = True) -> dict[str, Any]:
    point_summary = await run_point_cases(use_llm=use_llm, use_real_photos=False)
    scenarios = build_truth_sheets()

    sim_runs: list[dict[str, Any]] = []
    for sheet, turns in scenarios:
        sim_runs.append(await simulate_one(sheet, turns, use_llm=use_llm))

    decision_acc = round(sum(1 for r in sim_runs if r["passed"]) / max(len(sim_runs), 1), 3)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "is_fixture": False,
        "point_cases": point_summary,
        "simulated_homeowners": {
            "decision_accuracy": decision_acc,
            "runs": sim_runs,
        },
    }

    if write_output:
        RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        RESULTS_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")

    try:
        emit_eval_run_event(report)
        flush_telemetry()
    except Exception:
        pass

    return report


if __name__ == "__main__":
    use_llm_flag = "--llm" in sys.argv
    out = asyncio.run(run_all_evals(use_llm=use_llm_flag, write_output=True))
    print(json.dumps(out, indent=2))
