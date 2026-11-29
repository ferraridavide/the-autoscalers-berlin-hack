"""Gemini Vision photo inspector with SHA-256 disk caching and parallel inspection."""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from app.agent.llm import get_gemini_client
from app.config import DEFAULT_GEMINI_MODEL
from app.models import ChecklistPart, Observation, PhotoCheck, PhotoQuality, Point
from app.telemetry import (
    get_tracer,
    record_llm_metrics,
    record_span_exception,
    record_vision_metrics,
)
from app.vision.quality import (
    SPOKEN_REASON_MAP,
    check_photo_quality,
    is_severely_unreadable,
)
from app.vision.vocab import vocab_prompt_block

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env")

DEFAULT_VISION_MODEL = (
    os.environ.get("GEMINI_VISION_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
)
VISION_CACHE_DIR = Path(__file__).resolve().parents[2] / "cache" / "vision"

_MEM_CACHE_MAX_ENTRIES = 512
_MEM_CACHE_LOCK = threading.Lock()
_MEM_CACHE: OrderedDict[tuple[str, str, str], PhotoCheck] = OrderedDict()


class _VisionObservationOut(BaseModel):
    key: str
    value: str | bool | int | float | list[str] | None = None
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)


class _VisionInspectionOut(BaseModel):
    slot_part_id: str | None = None
    slot_confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    on_target: bool = True
    what_is_wrong: str | None = None
    visual_issues: list[str] = Field(
        default_factory=list,
        description="Any of: finger_in_frame, glare, door_closed, cut_off, too_dark, blurry, wrong_subject",
    )
    clear: bool = True
    observations: list[_VisionObservationOut] = Field(default_factory=list)


def _safe_cache_part(value: str) -> str:
    return "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in value)


def _cache_file(sha: str, point_id: str, model_name: str = DEFAULT_VISION_MODEL) -> Path:
    safe_pid = _safe_cache_part(point_id)
    safe_model = _safe_cache_part(model_name or DEFAULT_VISION_MODEL)
    return VISION_CACHE_DIR / f"{sha[:24]}_{safe_pid}_{safe_model}.json"


def _mem_cache_put(key: tuple[str, str, str], pc: PhotoCheck) -> None:
    with _MEM_CACHE_LOCK:
        _MEM_CACHE[key] = pc.model_copy(deep=True)
        _MEM_CACHE.move_to_end(key)
        while len(_MEM_CACHE) > _MEM_CACHE_MAX_ENTRIES:
            _MEM_CACHE.popitem(last=False)


def _load_cached(
    sha: str,
    point_id: str,
    filename: str,
    model_name: str = DEFAULT_VISION_MODEL,
) -> PhotoCheck | None:
    key = (sha, point_id, model_name)
    with _MEM_CACHE_LOCK:
        if key in _MEM_CACHE:
            _MEM_CACHE.move_to_end(key)
            cached = _MEM_CACHE[key].model_copy(deep=True)
            cached.file = filename
            return cached

    path = _cache_file(sha, point_id, model_name)
    if path.exists():
        try:
            pc = PhotoCheck.model_validate(json.loads(path.read_text(encoding="utf-8")))
            pc.file = filename
            _mem_cache_put(key, pc)
            return pc.model_copy(deep=True)
        except Exception:
            return None
    return None


def _save_cached(
    sha: str,
    point_id: str,
    pc: PhotoCheck,
    model_name: str = DEFAULT_VISION_MODEL,
) -> None:
    _mem_cache_put((sha, point_id, model_name), pc)
    try:
        VISION_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_file(sha, point_id, model_name).write_text(
            pc.model_dump_json(indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def _build_vision_prompt(
    point: Point,
    candidate_slots: list[ChecklistPart],
    code_quality: PhotoQuality,
) -> str:
    slots_text = (
        "\n".join(
            f"- {s.id}: {s.title or s.text or s.id}" for s in candidate_slots
        )
        if candidate_slots
        else "- (no specific image slot — general evidence photo)"
    )
    criteria_text = "\n".join(f"- {c}" for c in point.criteria) or "- Clear, well-lit, on-target photo"

    return f"""You are a solar PV and heat pump site-audit vision inspector for Reonic.
Inspect the uploaded homeowner photo for the current checklist point.

Point: {point.point_id} — {point.title}
Homeowner instructions given: {point.script}

Candidate image slots (pick the best matching slot_part_id or null if wrong subject):
{slots_text}

Completion criteria:
{criteria_text}

Code-level image metrics already measured:
- brightness={code_quality.brightness}/255, blur_laplacian={code_quality.blur}, size={code_quality.width}x{code_quality.height}, code_issues={code_quality.issues}

Inspection rules:
1. Check if the photo shows the RIGHT subject for this point (`on_target`).
   - For `pv_meter_cabinet`: door MUST be open showing fuses/breakers/meters. If closed or wrong room, set `on_target=false`, add `"door_closed"` or `"wrong_subject"` to `visual_issues`, and explain in plain friendly English in `what_is_wrong`.
   - For `grid_connection_box`: service connection box (HAK) should be closed with sticker readable; meter 1.8.0 photo must have readable digits (not blocked by glare).
2. Check for visual defects code cannot catch: finger/glove covering frame (`finger_in_frame`), glare/reflection blocking a meter display (`glare`), subject cut off (`cut_off`), too dark to read details (`too_dark`), too blurry (`blurry`).
   - If any severe defect prevents reading required details, set `clear=false` and give a short, helpful homeowner instruction in `what_is_wrong`.
3. Extract structured technical `observations` ONLY when clearly visible. Be accurate on:
   - Old screw-in porcelain fuses (`fuse_type="screw_in"`), wooden board (`board_material="wood"`), black Ferraris disc meter (`meter_type="ferraris"`), vs modern breakers (`fuse_type="breakers"`).
   - Corrugated fibre-cement / Eternit roof (`roof_covering="corrugated_fibre_cement"`, `possible_asbestos=true`, `tile_type="other"`).
   - Roof tile types (`beaver_tail`, `flat_tile`, `pantile`, `frankfurt_pan_tile`, `other`) and obstacles (`roof_obstacles`).
   - Existing PV panels (`existing_pv_panels`) or solar thermal collectors (`solar_thermal_collectors`).
   - Heating boiler + whether a hot water storage tank is visible (`hot_water_tank`, `boiler_type`).
   - Main fuse rating sticker (`main_fuse_rating`, e.g. `"3 x 35 A"`).
   - Half-timbered house (`half_timbered=true`), EV wallbox (`wallbox_present=true`).

{vocab_prompt_block()}

Return strictly valid JSON matching the schema."""


def _call_gemini_vision_sync(
    image_path: Path,
    prompt: str,
    model_name: str,
) -> _VisionInspectionOut:
    from google.genai import types

    tracer = get_tracer("app.vision.inspector")
    t0 = time.perf_counter()
    with tracer.start_as_current_span("llm.gemini_vision") as span:
        span.set_attribute("gen_ai.system", "gemini")
        span.set_attribute("gen_ai.request.model", model_name)
        span.set_attribute("vision.file", image_path.name)
        try:
            client = get_gemini_client()
            mime_type, _ = mimetypes.guess_type(str(image_path))
            mime_type = mime_type or "image/jpeg"
            img_bytes = image_path.read_bytes()
            span.set_attribute("vision.bytes", len(img_bytes))
            span.set_attribute("vision.mime_type", mime_type)

            resp = client.models.generate_content(
                model=model_name,
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type=mime_type),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_VisionInspectionOut,
                    temperature=0.1,
                ),
            )
            usage = getattr(resp, "usage_metadata", None)
            in_tokens: int | None = None
            out_tokens: int | None = None
            if usage is not None:
                raw_in = getattr(usage, "prompt_token_count", None)
                raw_out = getattr(usage, "candidates_token_count", None)
                if raw_in is not None:
                    in_tokens = int(raw_in)
                    span.set_attribute("gen_ai.usage.input_tokens", in_tokens)
                if raw_out is not None:
                    out_tokens = int(raw_out)
                    span.set_attribute("gen_ai.usage.output_tokens", out_tokens)

            if not resp.text:
                raise RuntimeError("Empty Gemini vision response")
            out = _VisionInspectionOut.model_validate_json(resp.text)
            record_llm_metrics(
                model=model_name,
                operation="gemini_vision",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                status="ok",
                input_tokens=in_tokens,
                output_tokens=out_tokens,
            )
            return out
        except Exception as exc:
            record_span_exception(span, exc)
            record_llm_metrics(
                model=model_name,
                operation="gemini_vision",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                status="error",
            )
            raise


def _merge_quality_and_vision(
    filename: str,
    sha: str,
    code_quality: PhotoQuality,
    vision: _VisionInspectionOut,
) -> PhotoCheck:
    merged_issues = list(code_quality.issues)
    merged_reasons = list(code_quality.spoken_reasons)
    for issue in vision.visual_issues:
        norm = issue.strip().lower()
        if norm and norm not in merged_issues:
            merged_issues.append(norm)
            if norm in SPOKEN_REASON_MAP and SPOKEN_REASON_MAP[norm] not in merged_reasons:
                merged_reasons.append(SPOKEN_REASON_MAP[norm])

    quality = PhotoQuality(
        blur=code_quality.blur,
        brightness=code_quality.brightness,
        width=code_quality.width,
        height=code_quality.height,
        issues=merged_issues,
        spoken_reasons=merged_reasons,
    )

    blocking_issues = {"too_dark", "blurry", "too_small", "finger_in_frame", "glare", "glare_or_overexposed", "door_closed", "wrong_subject", "corrupted_image"}
    has_blocking = any(i in blocking_issues for i in merged_issues)
    is_clear = bool(vision.clear) and not has_blocking
    on_target = bool(vision.on_target) and ("wrong_subject" not in merged_issues) and ("door_closed" not in merged_issues)

    what_is_wrong = vision.what_is_wrong
    if not what_is_wrong and (not is_clear or not on_target):
        what_is_wrong = merged_reasons[0] if merged_reasons else "The photo isn't clear enough — please try taking another one."

    observations = [
        Observation(key=o.key, value=o.value, confidence=o.confidence)
        for o in vision.observations
        if o.value is not None
    ]

    return PhotoCheck(
        file=filename,
        sha=sha,
        slot_part_id=vision.slot_part_id,
        slot_confidence=vision.slot_confidence,
        on_target=on_target,
        what_is_wrong=what_is_wrong,
        quality=quality,
        clear=is_clear,
        observations=observations,
    )


async def inspect_photo(
    image_path: Path,
    point: Point,
    candidate_slots: list[ChecklistPart] | None = None,
    *,
    display_name: str | None = None,
    use_llm: bool = True,
    use_cache: bool = True,
    model_name: str = DEFAULT_VISION_MODEL,
) -> PhotoCheck:
    """Inspect a single homeowner photo: fast code quality check + cached Gemini Vision."""
    filename = display_name or image_path.name
    tracer = get_tracer("app.vision.inspector")
    t0 = time.perf_counter()
    with tracer.start_as_current_span("vision.inspect_photo") as span:
        span.set_attribute("point.id", point.point_id)
        span.set_attribute("vision.file", filename)
        span.set_attribute("vision.use_llm", use_llm)
        span.set_attribute("vision.use_cache", use_cache)

        code_quality, sha = await asyncio.to_thread(check_photo_quality, image_path)
        span.set_attribute("vision.code_issues", ",".join(code_quality.issues))

        def _finish(
            result: PhotoCheck,
            *,
            cached: bool,
            short_circuit: bool = False,
            fallback: bool = False,
        ) -> PhotoCheck:
            span.set_attribute("vision.cached", cached)
            span.set_attribute("vision.code_short_circuit", short_circuit)
            span.set_attribute("vision.fallback", fallback)
            span.set_attribute("vision.clear", result.clear)
            span.set_attribute("vision.on_target", result.on_target)
            span.set_attribute("vision.observations_count", len(result.observations))
            span.set_attribute("vision.issues", ",".join(result.quality.issues))
            record_vision_metrics(
                point_id=point.point_id,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                cached=cached,
                clear=result.clear,
                on_target=result.on_target,
                short_circuit=short_circuit,
                fallback=fallback,
                issues=result.quality.issues,
                model=model_name,
            )
            return result

        # Instant code short-circuit for pitch-black / tiny / severely blurred images (< 50 ms)
        if is_severely_unreadable(code_quality):
            reason = (
                code_quality.spoken_reasons[0]
                if code_quality.spoken_reasons
                else "The photo is unreadable — please take another photo with better lighting."
            )
            default_slot = candidate_slots[0].id if candidate_slots else None
            return _finish(
                PhotoCheck(
                    file=filename,
                    sha=sha,
                    slot_part_id=default_slot,
                    slot_confidence=0.25,
                    on_target=False,
                    what_is_wrong=reason,
                    quality=code_quality,
                    clear=False,
                    observations=[],
                ),
                cached=False,
                short_circuit=True,
            )

        if use_cache:
            cached_res = _load_cached(sha, point.point_id, filename, model_name=model_name)
            if cached_res is not None:
                return _finish(cached_res, cached=True)

        if not use_llm or not os.environ.get("GEMINI_API_KEY", "").strip():
            default_slot = candidate_slots[0].id if candidate_slots else None
            is_clear = len(code_quality.issues) == 0
            return _finish(
                PhotoCheck(
                    file=filename,
                    sha=sha,
                    slot_part_id=default_slot,
                    slot_confidence=0.8 if is_clear else 0.35,
                    on_target=is_clear,
                    what_is_wrong=code_quality.spoken_reasons[0] if not is_clear else None,
                    quality=code_quality,
                    clear=is_clear,
                    observations=[],
                ),
                cached=False,
            )

        prompt = _build_vision_prompt(point, candidate_slots or [], code_quality)
        try:
            vision_out = await asyncio.to_thread(
                _call_gemini_vision_sync, image_path, prompt, model_name
            )
            result = _merge_quality_and_vision(filename, sha, code_quality, vision_out)
            if use_cache:
                _save_cached(sha, point.point_id, result, model_name=model_name)
            return _finish(result, cached=False)
        except Exception as exc:
            record_span_exception(span, exc)
            logger.warning(
                "Gemini vision inspection failed for %s (point=%s, model=%s); falling back to code quality check: %s",
                filename,
                point.point_id,
                model_name,
                exc,
            )
            # Graceful degradation: return code-quality verdict rather than failing the turn
            default_slot = candidate_slots[0].id if candidate_slots else None
            is_clear = len(code_quality.issues) == 0
            return _finish(
                PhotoCheck(
                    file=filename,
                    sha=sha,
                    slot_part_id=default_slot,
                    slot_confidence=0.6 if is_clear else 0.3,
                    on_target=is_clear,
                    what_is_wrong=code_quality.spoken_reasons[0] if not is_clear else None,
                    quality=code_quality,
                    clear=is_clear,
                    observations=[],
                ),
                cached=False,
                fallback=True,
            )


async def inspect_photos_parallel(
    image_paths: list[Path],
    point: Point,
    candidate_slots: list[ChecklistPart] | None = None,
    *,
    display_names: list[str] | None = None,
    use_llm: bool = True,
    use_cache: bool = True,
    model_name: str = DEFAULT_VISION_MODEL,
) -> list[PhotoCheck]:
    """Run photo inspection concurrently across multiple images in one turn."""
    if not image_paths:
        return []
    names = display_names or [p.name for p in image_paths]
    tasks = [
        inspect_photo(
            path,
            point,
            candidate_slots,
            display_name=name,
            use_llm=use_llm,
            use_cache=use_cache,
            model_name=model_name,
        )
        for path, name in zip(image_paths, names)
    ]
    return list(await asyncio.gather(*tasks))
