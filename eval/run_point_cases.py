"""Run deterministic and live point-level evaluation cases (eval/point_cases/cases.yaml)."""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agent.extract import extract_point_answers
from app.agent.judge import judge_point
from app.checklist.flags import evaluate_flags
from app.checklist.points import get_points_by_id
from app.checklist.schema import load_checklist_items
from app.models import PhotoCheck
from app.vision.inspector import inspect_photo

CASES_PATH = REPO_ROOT / "eval" / "point_cases" / "cases.yaml"
DATA_DIR = REPO_ROOT / "data"


def _make_synthetic_image(kind: str, tmp_dir: Path) -> Path:
    path = tmp_dir / f"synth_{kind}.jpg"
    if kind == "dark":
        img = np.full((720, 960, 3), 18, dtype=np.uint8)
    elif kind == "blurry":
        base = np.full((720, 960, 3), 130, dtype=np.uint8)
        cv2.rectangle(base, (200, 150), (760, 570), (160, 160, 160), -1)
        img = cv2.GaussianBlur(base, (61, 61), 25)
    else:
        img = np.full((720, 960, 3), 145, dtype=np.uint8)
        for x in range(80, 880, 40):
            cv2.line(img, (x, 80), (x, 640), (30, 30, 30), 2)
        for y in range(80, 640, 40):
            cv2.line(img, (80, y), (880, y), (30, 30, 30), 2)
    cv2.imwrite(str(path), img)
    return path


def _find_real_photo(filename: str | None) -> Path | None:
    if not filename or not DATA_DIR.exists():
        return None
    suffix = filename.split("_", 1)[-1].lower()
    for p in DATA_DIR.rglob("*.jpeg"):
        if p.name.lower() == filename.lower() or suffix in p.name.lower():
            return p
    for p in DATA_DIR.rglob("*.jpg"):
        if p.name.lower() == filename.lower() or suffix in p.name.lower():
            return p
    return None


def _value_matches(expected: Any, got: Any) -> bool:
    if isinstance(expected, list):
        got_set = {str(x).lower() for x in (got if isinstance(got, list) else [got]) if x is not None}
        return {str(x).lower() for x in expected} == got_set
    if got is None:
        return False
    return str(expected).strip().lower() == str(got).strip().lower()


async def run_point_cases(
    *,
    cases_path: Path = CASES_PATH,
    use_llm: bool = False,
    use_real_photos: bool = False,
) -> dict[str, Any]:
    raw = yaml.safe_load(cases_path.read_text(encoding="utf-8")) or {}
    cases = raw.get("cases") or []

    points_by_id = get_points_by_id()
    items_by_id = {i.id: i for i in load_checklist_items()}

    verdict_hits = 0
    missing_expected_total = 0
    missing_hits = 0
    retake_predicted = 0
    retake_true_positive = 0
    value_total = 0
    value_hits = 0
    flag_total = 0
    flag_hits = 0
    latencies: list[float] = []
    failures: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        for case in cases:
            t0 = time.perf_counter()
            case_id = case["case_id"]
            pid = case["point_id"]
            point = points_by_id[pid]
            point_items = [items_by_id[iid] for iid in point.item_ids if iid in items_by_id]
            candidate_slots = [s for it in point_items if it.type == "Image" for s in it.parts]

            photo_checks: list[PhotoCheck] = []
            if case.get("synthetic_image"):
                img_path = _make_synthetic_image(case["synthetic_image"], tmp_dir)
                pc = await inspect_photo(
                    img_path,
                    point,
                    candidate_slots,
                    display_name=case.get("photo_file") or img_path.name,
                    use_llm=False,
                    use_cache=False,
                )
                photo_checks.append(pc)
            elif use_real_photos and _find_real_photo(case.get("photo_file")):
                real_path = _find_real_photo(case.get("photo_file"))
                assert real_path is not None
                pc = await inspect_photo(
                    real_path,
                    point,
                    candidate_slots,
                    display_name=case.get("photo_file"),
                    use_llm=use_llm,
                    use_cache=True,
                )
                photo_checks.append(pc)
            elif case.get("mock_photo_check"):
                photo_checks.append(PhotoCheck.model_validate(case["mock_photo_check"]))

            text = case.get("text", "")
            extraction = await extract_point_answers(
                point,
                point_items,
                text,
                photo_checks,
                turn_id=f"turn_{case_id}",
                use_llm=use_llm,
            )
            point_check = judge_point(
                point,
                point_items,
                extraction,
                photo_checks,
                combined_text=text,
                turn_id=f"turn_{case_id}",
            )
            elapsed = time.perf_counter() - t0
            latencies.append(elapsed)

            # Score verdict
            exp_verdict = case["expected_verdict"]
            if point_check.verdict == exp_verdict:
                verdict_hits += 1
            else:
                failures.append(
                    {
                        "case_id": case_id,
                        "point_id": pid,
                        "expected": exp_verdict,
                        "got": point_check.verdict,
                        "reason": f"Verdict mismatch (missing={point_check.missing}, conflicts={point_check.conflicts})",
                    }
                )

            # Score retake precision
            exp_retake = bool(case.get("expected_retake", False))
            got_retake = len(point_check.retake) > 0
            if got_retake:
                retake_predicted += 1
                if exp_retake:
                    retake_true_positive += 1
            elif exp_retake:
                failures.append(
                    {
                        "case_id": case_id,
                        "point_id": pid,
                        "expected": "retake_requested",
                        "got": "no_retake",
                        "reason": "Expected photo retake was not triggered.",
                    }
                )

            # Score missing recall
            exp_missing_any = case.get("expected_missing_any") or []
            if exp_missing_any:
                missing_expected_total += 1
                joined_missing = " ".join(point_check.missing).lower()
                if any(tok.lower() in joined_missing for tok in exp_missing_any):
                    missing_hits += 1
                else:
                    failures.append(
                        {
                            "case_id": case_id,
                            "point_id": pid,
                            "expected": f"missing containing {exp_missing_any}",
                            "got": str(point_check.missing),
                            "reason": "Missing detail not flagged by completeness judge.",
                        }
                    )

            # Score extracted/derived values
            for iid, exp_val in (case.get("expected_values") or {}).items():
                value_total += 1
                got_item = point_check.items.get(iid)
                got_val = got_item.value if got_item else None
                if _value_matches(exp_val, got_val):
                    value_hits += 1
                else:
                    failures.append(
                        {
                            "case_id": case_id,
                            "point_id": pid,
                            "expected": f"{iid}={exp_val}",
                            "got": f"{iid}={got_val}",
                            "reason": f"Extracted/derived value mismatch on {iid}.",
                        }
                    )

            # Score flags
            exp_flags = case.get("expected_flags") or []
            if exp_flags:
                # Include a dummy hp point if testing grid_connection_box main fuse flag
                pts_map = {pid: point_check}
                if "flag_main_fuse_unknown" in exp_flags and "hp_hot_water" not in pts_map:
                    pts_map["hp_hot_water"] = point_check.model_copy(
                        update={"point_id": "hp_hot_water", "verdict": "complete"}
                    )
                got_flags = {f.flag_id for f in evaluate_flags(pts_map, allow_live_tavily=False)}
                for ef in exp_flags:
                    flag_total += 1
                    if ef in got_flags:
                        flag_hits += 1
                    else:
                        failures.append(
                            {
                                "case_id": case_id,
                                "point_id": pid,
                                "expected": f"flag {ef}",
                                "got": str(sorted(got_flags)),
                                "reason": f"Expected domain flag {ef} did not fire.",
                            }
                        )

    total = len(cases)
    return {
        "total": total,
        "verdict_accuracy": round(verdict_hits / max(total, 1), 3),
        "missing_recall": round(missing_hits / max(missing_expected_total, 1), 3),
        "retake_precision": round(retake_true_positive / max(retake_predicted, 1), 3),
        "value_accuracy": round(value_hits / max(value_total, 1), 3),
        "flag_recall": round(flag_hits / max(flag_total, 1), 3),
        "median_turn_seconds": round(statistics.median(latencies), 3) if latencies else 0.0,
        "failures": failures,
    }


if __name__ == "__main__":
    use_llm_flag = "--llm" in sys.argv
    real_photos_flag = "--real-photos" in sys.argv
    res = asyncio.run(run_point_cases(use_llm=use_llm_flag, use_real_photos=real_photos_flag))
    print(json.dumps(res, indent=2))
