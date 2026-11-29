"""Structured answer extraction for a checklist point (Gemini + deterministic fallback)."""

from __future__ import annotations

import logging
import re
from typing import Any

from pydantic import BaseModel, Field

from app.agent.llm import DEFAULT_FAST_MODEL, generate_structured, has_gemini_key
from app.models import ChecklistItem, Evidence, FilledItem, PhotoCheck, Point

logger = logging.getLogger(__name__)


class ExtractedItemOut(BaseModel):
    item_id: str
    value: str | list[str] | None = None
    display_value: str | None = None
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    evidence_quote: str | None = None
    superseded_quote: str | None = None
    homeowner_claim_summary: str | None = None


class PointExtractionOut(BaseModel):
    skip_requested: bool = False
    skip_reason: str | None = None
    not_applicable_blocks: list[str] = Field(
        default_factory=list,
        description="Blocks explicitly declined by homeowner, e.g. ['PV'] if 'heat pump only, no solar'",
    )
    items: list[ExtractedItemOut] = Field(default_factory=list)
    homeowner_claims_modern_cabinet: bool = False


class PointExtractionResult(BaseModel):
    skip_requested: bool = False
    skip_reason: str | None = None
    not_applicable_blocks: list[str] = Field(default_factory=list)
    filled_items: dict[str, FilledItem] = Field(default_factory=dict)
    homeowner_claims_modern_cabinet: bool = False


_WORD_TO_DIGIT = {
    "zero": "0",
    "oh": "0",
    "null": "0",
    "one": "1",
    "eins": "1",
    "two": "2",
    "zwei": "2",
    "three": "3",
    "drei": "3",
    "four": "4",
    "vier": "4",
    "five": "5",
    "fünf": "5",
    "fuenf": "5",
    "six": "6",
    "sechs": "6",
    "seven": "7",
    "sieben": "7",
    "eight": "8",
    "acht": "8",
    "nine": "9",
    "neun": "9",
}

_METER_SEPARATOR_WORDS = frozenset({"dash", "hyphen", "slash", "bindestrich"})


def normalize_spoken_meter_number(text: str) -> str | None:
    """Normalize meter serial numbers like '1ESY1161204937' or spoken 'one E S Y one one six...'."""
    direct = re.search(r"\b(1[A-Z]{3}\d{8,14})\b", text.upper())
    if direct:
        return direct.group(1)

    tokens = re.findall(r"[A-Za-zÄÖÜäöüß0-9]+", text)
    mapped: list[str] = []
    for tok in tokens:
        low = tok.lower()
        if low in _METER_SEPARATOR_WORDS:
            continue
        if low in _WORD_TO_DIGIT:
            mapped.append(_WORD_TO_DIGIT[low])
        elif len(tok) == 1 and tok.isascii() and tok.isalnum():
            mapped.append(tok.upper())
        elif tok.isdigit():
            mapped.append(tok)
        elif tok.isascii() and re.match(r"^[A-Z]{2,4}\d*$", tok.upper()) and len(tok) <= 4:
            mapped.append(tok.upper())
        else:
            mapped.append(" ")
    joined = "".join(mapped)
    m = re.search(r"(1[A-Z]{3}\d{8,14})", joined)
    return m.group(1) if m else None


def _verify_quote(quote: str | None, combined_text: str) -> str | None:
    """Ensure extracted quote is grounded in the homeowner's actual message text."""
    if not quote or not combined_text:
        return None
    q = quote.strip().strip('"').strip("'")
    if not q:
        return None
    if q.lower() in combined_text.lower():
        return q
    # Check substantial token overlap (>= 65%) to allow minor punctuation normalization
    q_words = [w for w in re.findall(r"[a-z0-9]+", q.lower()) if len(w) > 1]
    t_words = set(re.findall(r"[a-z0-9]+", combined_text.lower()))
    if q_words and (sum(1 for w in q_words if w in t_words) / len(q_words)) >= 0.65:
        return q
    return combined_text.strip()[:220]


def _match_option_part(
    raw_token: str,
    by_id: dict[str, ChecklistPart],
    by_text: dict[str, ChecklistPart],
) -> ChecklistPart | None:
    """Match a single Radio/Checkbox token safely without empty-string or loose-substring false positives."""
    s = raw_token.strip().lower()
    if not s:
        return None
    if s in by_id:
        return by_id[s]
    norm_id = re.sub(r"[\s\-]+", "_", s)
    if norm_id in by_id:
        return by_id[norm_id]
    if s in by_text:
        return by_text[s]

    # Only allow word-boundary fuzzy matching for tokens of >= 3 chars, and require a unique hit.
    if len(s) >= 3:
        s_pat = re.compile(rf"\b{re.escape(s)}\b")
        matches: list[ChecklistPart] = []
        for txt, part in by_text.items():
            if not txt:
                continue
            if s_pat.search(txt) or (len(txt) >= 3 and re.search(rf"\b{re.escape(txt)}\b", s)):
                if part not in matches:
                    matches.append(part)
        if len(matches) == 1:
            return matches[0]
    return None


def _validate_option_value(
    item: ChecklistItem, raw_val: Any
) -> tuple[Any, str | None]:
    """Enforce valid option IDs for Radio and Checkbox items."""
    if raw_val is None:
        return None, None
    if item.type == "Radio" and item.parts:
        by_id = {p.id.lower(): p for p in item.parts}
        by_text = {(p.text or "").strip().lower(): p for p in item.parts}
        if isinstance(raw_val, list):
            if not raw_val:
                return None, None
            val_str = str(raw_val[0])
        else:
            val_str = str(raw_val)
        p = _match_option_part(val_str, by_id, by_text)
        if p is not None:
            return p.id, p.text or p.id
        return None, None

    if item.type == "Checkbox" and item.parts:
        by_id = {p.id.lower(): p for p in item.parts}
        by_text = {(p.text or "").strip().lower(): p for p in item.parts}
        raw_list = raw_val if isinstance(raw_val, list) else [raw_val]
        matched_ids: list[str] = []
        matched_labels: list[str] = []
        for rv in raw_list:
            if rv is None:
                continue
            p = _match_option_part(str(rv), by_id, by_text)
            if p and p.id not in matched_ids:
                matched_ids.append(p.id)
                matched_labels.append(p.text or p.id)
        if not matched_ids:
            return None, None
        return matched_ids, ", ".join(matched_labels)

    if isinstance(raw_val, list):
        val_s = ", ".join(str(x) for x in raw_val if str(x).strip())
    else:
        val_s = str(raw_val).strip()
    return (val_s or None), (val_s or None)


def _detect_skip(text: str) -> bool:
    low = text.lower().strip()
    if low in ("skip", "pass", "next", "n/a", "idk"):
        return True
    skip_phrases = [
        "let's skip",
        "lets skip",
        "skip it",
        "skip this",
        "i don't know",
        "i do not know",
        "not sure where",
        "can't find",
        "cannot find",
        "no idea",
        "don't have a tape measure",
        "skip for now",
    ]
    return any(p in low for p in skip_phrases)


def _detect_na_blocks(text: str) -> list[str]:
    low = text.lower()
    blocks: list[str] = []
    if (
        "only want a heat pump" in low
        or "heat pump only" in low
        or "no solar pv" in low
        or "no pv" in low and ("only" in low or "postponed" in low or "not doing pv" in low)
        or "not doing pv" in low
    ):
        blocks.append("PV")
    if "only want solar" in low or "pv only" in low or "no heat pump" in low:
        blocks.append("Heat pump")
    return blocks


def _detect_modern_cabinet_claim(text: str) -> bool:
    low = text.lower()
    patterns = [
        "brand new",
        "fairly new",
        "looks new",
        "pretty new",
        "modern cabinet",
        "recently replaced",
        "already upgraded",
        "updated recently",
        "doesn't need replacing",
        "does not need replacing",
        "no replacement needed",
    ]
    return any(p in low for p in patterns)


def _normalize_metre_dimensions_to_cm(text: str) -> str:
    """Convert doorway-scale metre dimensions (e.g. '0.75 m', '1,95 meters') to cm."""
    def _repl(match: re.Match[str]) -> str:
        raw_num = match.group(1).replace(",", ".")
        try:
            val_m = float(raw_num)
        except ValueError:
            return match.group(0)
        # Only convert realistic indoor doorway/passage lengths (0.30 m .. 4.00 m)
        if 0.3 <= val_m <= 4.0:
            return f"{int(round(val_m * 100))} cm"
        return match.group(0)

    return re.sub(
        r"(?<![a-zA-Z0-9])(\d+(?:[.,]\d+)?)\s*(?:metres?|meters?|m)(?![a-zA-Z])",
        _repl,
        text,
        flags=re.I,
    )


def _extract_passage_dimensions(text: str) -> tuple[int | None, int | None, list[str]]:
    """Parse doorway/passage width and height in cm, respecting self-corrections ('80... no, 76')."""
    text = _normalize_metre_dimensions_to_cm(text)
    superseded: list[str] = []
    width: int | None = None
    height: int | None = None

    # Handle explicit W x H pattern e.g. "72 x 192", "72 by 192"
    m_pair = re.findall(r"(\d{2,3})\s*(?:cm|centimetres?|centimeters?)?\s*(?:x|×|by)\s*(\d{2,3})", text, re.I)
    if m_pair:
        w_s, h_s = m_pair[-1]
        return int(w_s), int(h_s), superseded

    # Handle width mentions in true chronological text order (last mention wins!)
    w_pairs: list[tuple[int, int]] = []
    for pat in (
        r"(?:width\s*(?:is|of)?\s*|about\s*|actually\s*|no,?\s*)?(\d{2,3})\s*(?:cm|centimetres?|centimeters?)?\s*(?:clear\s*)?(?:wide|width)",
        r"(?:wide|width)\s*(?:is|of|:)?\s*(?:about\s*)?(\d{2,3})\s*(?:cm|centimetres?|centimeters?)?",
    ):
        for m in re.finditer(pat, text, re.I):
            w_pairs.append((m.start(), int(m.group(1))))
    w_pairs.sort(key=lambda pair: pair[0])
    all_w = [val for _, val in w_pairs]
    if all_w:
        if len(all_w) > 1:
            superseded.append(f"Earlier width stated: {all_w[0]} cm")
        width = all_w[-1]

    h_pairs: list[tuple[int, int]] = []
    for pat in (
        r"(\d{2,3})\s*(?:cm|centimetres?|centimeters?)?\s*(?:high|tall|height)",
        r"(?:height|high|tall)\s*(?:is|of|:)?\s*(?:about\s*)?(\d{2,3})\s*(?:cm|centimetres?|centimeters?)?",
    ):
        for m in re.finditer(pat, text, re.I):
            h_pairs.append((m.start(), int(m.group(1))))
    h_pairs.sort(key=lambda pair: pair[0])
    all_h = [val for _, val in h_pairs]
    if all_h:
        if len(all_h) > 1:
            superseded.append(f"Earlier height stated: {all_h[0]} cm")
        height = all_h[-1]

    # Self-correction like "eighty... no, 76", "180 cm... wait, actually 195",
    # or "height is 150 cm... no, 135 cm"
    corr_re = re.compile(
        r"(eighty|80|\d{2,3})\s*(?:cm|centimetres?|centimeters?)?\s*"
        r"(?:(?:clear\s+)?(wide|width|high|tall|height)\b)?\s*"
        r"(?:\.\.\.|,|—|-)?\s*"
        r"(?:(?:no|wait|actually|sorry|correction)[,\s]+)+(\d{2,3})"
        r"(?:\s*(?:cm|centimetres?|centimeters?)?\s*(?:clear\s*)?(wide|width|high|tall|height)\b)?",
        re.I,
    )
    prefix_dim_re = re.compile(
        r"\b(wide|width|high|tall|height)\s*"
        r"(?:is|of|:|was|around|about|roughly|approx(?:imately)?|maybe|at)?\s*"
        r"(?:about\s*|around\s*)?$",
        re.I,
    )

    def _dim_from_keyword(kw: str | None) -> str | None:
        if not kw:
            return None
        low_kw = kw.lower()
        if low_kw in ("wide", "width"):
            return "width"
        if low_kw in ("high", "tall", "height"):
            return "height"
        return None

    for m in corr_re.finditer(text):
        raw_initial = m.group(1)
        initial_val = 80 if raw_initial.lower() == "eighty" else int(raw_initial)
        corrected = int(m.group(3))

        # Prefer explicit dimension keywords (trailing > mid > immediately preceding prefix)
        prefix_match = prefix_dim_re.search(text[: m.start()])
        target_dim = (
            _dim_from_keyword(m.group(4))
            or _dim_from_keyword(m.group(2))
            or _dim_from_keyword(prefix_match.group(1) if prefix_match else None)
        )
        if target_dim is None:
            if initial_val == height and initial_val != width:
                target_dim = "height"
            elif initial_val == width and initial_val != height:
                target_dim = "width"
            else:
                target_dim = "width" if corrected < 140 else "height"

        if target_dim == "width":
            if width and width != corrected:
                superseded.append(f"Corrected earlier width {width} cm -> {corrected} cm")
            elif width is None and initial_val != corrected:
                superseded.append(f"Corrected earlier width {initial_val} cm -> {corrected} cm")
            width = corrected
        else:
            if height and height != corrected:
                superseded.append(f"Corrected earlier height {height} cm -> {corrected} cm")
            elif height is None and initial_val != corrected:
                superseded.append(f"Corrected earlier height {initial_val} cm -> {corrected} cm")
            height = corrected

    return width, height, superseded


def _heuristic_extract(
    point: Point,
    items: list[ChecklistItem],
    combined_text: str,
    photo_checks: list[PhotoCheck],
    turn_id: str | None,
) -> PointExtractionResult:
    """Fast deterministic extraction fallback when offline or for non-LLM tests."""
    low = combined_text.lower()
    skip = _detect_skip(combined_text) and not any(pc.clear and pc.on_target for pc in photo_checks)
    na_blocks = _detect_na_blocks(combined_text)
    claims_modern = _detect_modern_cabinet_claim(combined_text)

    filled: dict[str, FilledItem] = {}
    quote = combined_text.strip()[:220] if combined_text.strip() else None

    # Collect clear photo observations
    obs: dict[str, tuple[Any, str, float]] = {}
    for pc in photo_checks:
        if pc.clear and pc.on_target:
            for o in pc.observations:
                obs[o.key] = (o.value, pc.file, o.confidence)

    image_items_on_point = [i for i in items if i.type == "Image"]
    for item in items:
        if item.type == "Image":
            accepted = [pc for pc in photo_checks if pc.clear and pc.on_target]
            slot_ids = {p.id for p in item.parts}
            if len(image_items_on_point) > 1 and slot_ids:
                matched = [pc for pc in accepted if pc.slot_part_id in slot_ids]
                if not matched and item.required:
                    other_slots = {
                        p.id
                        for other in image_items_on_point
                        if other.id != item.id
                        for p in other.parts
                    }
                    matched = [
                        pc
                        for pc in accepted
                        if not pc.slot_part_id or pc.slot_part_id not in other_slots
                    ]
                accepted = matched
            if accepted:
                files = [pc.file for pc in accepted]
                filled[item.id] = FilledItem(
                    item_id=item.id,
                    title=item.title,
                    value=files,
                    display_value=", ".join(files),
                    confidence=round(max(pc.slot_confidence for pc in accepted), 2),
                    evidence=[Evidence(type="photo", turn_id=turn_id, file=f) for f in files],
                    status="complete",
                    source="ai",
                )
            continue

        iid = item.id

        # Hot water type (Checkbox)
        if iid == "hp_hot_water_type":
            vals: list[str] = []
            labels: list[str] = []
            tank_negated = bool(
                re.search(
                    r"\b(?:no|not|without|removed|don't have|do not have|no longer have)\s+"
                    r"(?:a\s+|an\s+|the\s+|our\s+|any\s+)?(?:old\s+|existing\s+)?"
                    r"(?:hot\s+water\s+)?(?:storage\s+)?(?:tank|cylinder)\b",
                    low,
                )
            )
            inst_negated = bool(
                re.search(
                    r"\b(?:no|not|without|don't have|do not have|no longer have)\s+"
                    r"(?:an?\s+|any\s+)?(?:electric\s+)?"
                    r"(?:instantaneous|flow\s+heater|durchlauferhitzer)\b",
                    low,
                )
            )
            has_tank = (
                any(k in low for k in ("storage tank", "hot water tank", "tank", "cylinder", "boiler tank"))
                and not tank_negated
            )
            has_inst = (
                any(k in low for k in ("instantaneous", "electric heater", "durchlauferhitzer", "electric only", "flow heater"))
                and not inst_negated
            )
            if has_tank:
                vals.append("hot_water_storage_tank")
                labels.append("Hot water storage tank")
            if has_inst:
                vals.append("instantaneous_water_heater")
                labels.append("Instantaneous water heater")
            if vals:
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=vals,
                    display_value=", ".join(labels),
                    confidence=0.9,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "hp_solar_thermal":
            if any(p in low for p in ("no solar thermal", "don't have solar thermal", "do not have solar thermal", "no collectors", "without solar thermal")):
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value="no",
                    display_value="No",
                    confidence=0.92,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )
            elif any(p in low for p in ("solar thermal", "thermal collectors", "flat collectors")):
                if "wanted solar thermal" in low or "talked out" in low:
                    val, disp = "no", "No"
                else:
                    val, disp = "yes", "Yes"
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=val,
                    display_value=disp,
                    confidence=0.88,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "hp_narrowest_passage":
            w, h, sup = _extract_passage_dimensions(combined_text)
            if w is not None and h is not None:
                val = f"{w} cm wide x {h} cm high"
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=val,
                    display_value=f"{w} cm wide × {h} cm high",
                    confidence=0.93,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    superseded=[Evidence(type="voice", quote=s) for s in sup],
                    status="complete",
                    source="ai",
                )
            elif w is not None:
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=f"{w} cm wide (height missing)",
                    display_value=f"{w} cm wide",
                    confidence=0.6,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    superseded=[Evidence(type="voice", quote=s) for s in sup],
                    status="needs_more",
                    source="ai",
                )
            elif h is not None:
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=f"{h} cm high (width missing)",
                    display_value=f"{h} cm high",
                    confidence=0.6,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    superseded=[Evidence(type="voice", quote=s) for s in sup],
                    status="needs_more",
                    source="ai",
                )

        elif iid == "pv_tile_type":
            # Check homeowner statement first, then photo observation
            stated_val = None
            stated_disp = None
            tile_map = [
                ("frankfurt", "frankfurt_pan_tile", "Frankfurt pan tile"),
                ("beaver", "beaver_tail", "Beaver tail"),
                ("flat tile", "flat_tile", "Flat tile"),
                ("pantile", "pantile", "Pantile"),
                ("fibre cement", "other", "Other (corrugated fibre cement)"),
                ("corrugated", "other", "Other (corrugated fibre cement)"),
                ("asbestos", "other", "Other (corrugated fibre cement)"),
                ("flat roof", "other", "Other (flat roof)"),
            ]
            # Latest mention wins if homeowner corrects themselves
            best_pos = -1
            for kw, opt_id, opt_disp in tile_map:
                pos = low.rfind(kw)
                if pos > best_pos:
                    best_pos = pos
                    stated_val, stated_disp = opt_id, opt_disp

            if stated_val:
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=stated_val,
                    display_value=stated_disp,
                    confidence=0.88,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )
            elif "roof_covering" in obs and str(obs["roof_covering"][0]).lower() == "corrugated_fibre_cement":
                _, fname, conf = obs["roof_covering"]
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value="other",
                    display_value="Other (corrugated fibre cement)",
                    confidence=conf,
                    evidence=[Evidence(type="photo", turn_id=turn_id, file=fname, quote="Corrugated fibre-cement panels visible")],
                    status="complete",
                    source="ai",
                )
            elif "tile_type" in obs:
                raw_t, fname, conf = obs["tile_type"]
                opt_val, opt_disp = _validate_option_value(item, raw_t)
                if opt_val:
                    filled[iid] = FilledItem(
                        item_id=iid,
                        title=item.title,
                        value=opt_val,
                        display_value=opt_disp,
                        confidence=conf,
                        evidence=[Evidence(type="photo", turn_id=turn_id, file=fname, quote=f"Observed tile: {opt_disp}")],
                        status="complete",
                        source="ai",
                    )

        elif iid == "hp_neighbour_distance":
            # Parse explicit numeric distance or bucket
            nums = re.findall(r"(\d+(?:\.\d+)?)\s*(?:m|metres?|meters?)\b", low)
            dist_val: str | None = None
            if "under 5" in low or "< 5" in low or "less than 5" in low:
                dist_val = "under_5"
            elif "5 to 10" in low or "5-10" in low:
                dist_val = "5_10"
            elif "10 to 20" in low or "10-20" in low:
                dist_val = "10_20"
            elif "20 to 50" in low or "20-50" in low:
                dist_val = "20_50"
            elif "over 50" in low or "> 50" in low:
                dist_val = "over_50"
            elif nums:
                d = float(nums[-1])
                if d < 5:
                    dist_val = "under_5"
                elif d < 10:
                    dist_val = "5_10"
                elif d < 20:
                    dist_val = "10_20"
                elif d <= 50:
                    dist_val = "20_50"
                else:
                    dist_val = "over_50"
            if dist_val:
                v, disp = _validate_option_value(item, dist_val)
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=v,
                    display_value=disp,
                    confidence=0.9,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "grid_pv_meter_number":
            meter_no = normalize_spoken_meter_number(combined_text)
            if not meter_no and "meter_number" in obs and obs["meter_number"][0]:
                meter_no = str(obs["meter_number"][0])
            if meter_no:
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=meter_no,
                    display_value=meter_no,
                    confidence=0.92,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "grid_pv_meter_location":
            for loc_kw in ("basement", "cellar", "hallway", "garage", "utility room", "corridor", "stairs"):
                if loc_kw in low:
                    filled[iid] = FilledItem(
                        item_id=iid,
                        title=item.title,
                        value=combined_text.strip()[:120],
                        display_value=combined_text.strip()[:120],
                        confidence=0.85,
                        evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                        status="complete",
                        source="ai",
                    )
                    break

        elif iid == "pv_ownership":
            owns_negated = bool(re.search(r"\b(?:don't|do not|not)\s+own\b", low))
            if not owns_negated and re.search(
                r"\b(?:own|owns|owned|owner|owners|homeowner|bought|our house|we live)\b", low
            ):
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value="owner_primary",
                    display_value="Owner and primary residence",
                    confidence=0.92,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )
            elif re.search(r"\b(?:tenant|renting)\b", low):
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value="tenant",
                    display_value="Tenant",
                    confidence=0.9,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "pv_building_listed":
            if any(k in low for k in ("not listed", "isn't listed", "no heritage", "no, not listed", "not a listed")):
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value="no",
                    display_value="No",
                    confidence=0.92,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )
            elif "is listed" in low or "historic monument" in low or "denkmalschutz" in low:
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value="yes",
                    display_value="Yes",
                    confidence=0.9,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "pv_scaffolding_possible":
            if "scaffolding" in low:
                if any(k in low for k in ("no scaffolding", "cannot put", "can't put", "not possible")):
                    val, disp = "no", "No"
                else:
                    val, disp = "yes", "Yes"
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=val,
                    display_value=disp,
                    confidence=0.88,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "grid_existing_pv":
            if any(k in low for k in ("balcony solar", "balcony kit", "balkonkraftwerk", "existing pv", "already have solar", "panels on the roof")):
                if any(
                    neg in low
                    for neg in (
                        "no existing pv",
                        "no existing solar",
                        "no solar at all",
                        "no balcony",
                        "nothing at home",
                        "don't have any solar",
                        "do not have any solar",
                    )
                ):
                    val, disp = "no", "No"
                else:
                    val, disp = "yes", "Yes"
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=val,
                    display_value=disp,
                    confidence=0.9,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )
            elif any(k in low for k in ("no pv", "no solar", "no panels", "nothing yet")):
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value="no",
                    display_value="No",
                    confidence=0.9,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "pv_timeline":
            # Latest timeline wins (handles "as soon as possible... actually 4-6 months")
            tl_candidates = [
                ("4-6 months", "4_6_months", "In 4-6 months"),
                ("four, five, six months", "4_6_months", "In 4-6 months"),
                ("4 to 6 months", "4_6_months", "In 4-6 months"),
                ("2-3 months", "2_3_months", "In 2-3 months"),
                ("2 to 3 months", "2_3_months", "In 2-3 months"),
                ("two, three months", "2_3_months", "In 2-3 months"),
                ("over 6 months", "over_6_months", "In > 6 months"),
                ("next year", "over_6_months", "In > 6 months"),
                ("as soon as possible", "asap", "As soon as possible"),
                ("asap", "asap", "As soon as possible"),
            ]
            best_pos = -1
            best_tl = None
            for kw, opt_id, opt_disp in tl_candidates:
                pos = low.rfind(kw)
                if pos > best_pos:
                    best_pos = pos
                    best_tl = (opt_id, opt_disp)
            if best_tl:
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=best_tl[0],
                    display_value=best_tl[1],
                    confidence=0.9,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "pv_smart_energy":
            if "smart energy" in low or "energy manage" in low:
                smart_negated = bool(
                    re.search(
                        r"\b(?:no|not|don't|do not|without|skip|never)\b[^.?!,\n]{0,30}\b(?:smart\s+energy|energy\s+manage)"
                        r"|(?:smart\s+energy|energy\s+manage)[^.?!,\n]{0,20}\b(?:no|not needed|not interested|disabled)\b",
                        low,
                    )
                )
                val = "no" if smart_negated else "yes"
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value=val,
                    display_value="Yes" if val == "yes" else "No",
                    confidence=0.88,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "grid_property_type":
            if "single-family" in low or "single family" in low or "detached" in low:
                filled[iid] = FilledItem(
                    item_id=iid,
                    title=item.title,
                    value="single_family",
                    display_value="Single-family house",
                    confidence=0.9,
                    evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                    status="complete",
                    source="ai",
                )

        elif iid == "pv_other_wishes" and any(k in low for k in ("battery", "wallbox", "backup", "wish")):
            filled[iid] = FilledItem(
                item_id=iid,
                title=item.title,
                value=combined_text.strip()[:200],
                display_value=combined_text.strip()[:200],
                confidence=0.85,
                evidence=[Evidence(type="voice", turn_id=turn_id, quote=quote)],
                status="complete",
                source="ai",
            )

    return PointExtractionResult(
        skip_requested=skip,
        skip_reason="Homeowner asked to skip or could not locate item." if skip else None,
        not_applicable_blocks=na_blocks,
        filled_items=filled,
        homeowner_claims_modern_cabinet=claims_modern,
    )


def _build_extraction_prompt(
    point: Point,
    items: list[ChecklistItem],
    combined_text: str,
    photo_checks: list[PhotoCheck],
) -> str:
    item_specs: list[str] = []
    for item in items:
        if item.type == "Image":
            continue
        if item.parts:
            opts = ", ".join(f"{p.id} ({p.text or p.title})" for p in item.parts)
            item_specs.append(f"- {item.id} [{item.type}] '{item.title}': allowed option IDs = [{opts}]")
        else:
            item_specs.append(f"- {item.id} [{item.type}] '{item.title}': freetext")

    obs_lines: list[str] = []
    for pc in photo_checks:
        if pc.clear and pc.on_target and pc.observations:
            obs_str = ", ".join(f"{o.key}={o.value}" for o in pc.observations)
            obs_lines.append(f"- Photo {pc.file}: {obs_str}")

    return f"""You are a structured information extractor for SiteCheck.
Extract ONLY facts actually stated by the homeowner or observed in clear photos for this checklist point.

Point: {point.point_id} — {point.title}
Items to extract (use exact item_id and exact allowed option IDs for Radio/Checkbox):
{chr(10).join(item_specs) or '- (no text/radio items on this point)'}

Homeowner statements (chronological — LATER statements ALWAYS override earlier ones!):
\"\"\"
{combined_text or '(no text provided)'}
\"\"\"

Clear photo observations:
{chr(10).join(obs_lines) or '- (none)'}

Critical rules:
1. SELF-CORRECTIONS: If the homeowner corrects themselves (e.g. "eighty... no, 76" or "as soon as possible, actually 4-6 months"), extract the LATEST value and put the earlier statement in `superseded_quote`.
2. VALID OPTIONS ONLY: For Radio items return a single allowed option ID string; for Checkbox items return a list of allowed option ID strings. Never invent option IDs.
3. EVIDENCE QUOTES: Copy a short verbatim quote from the homeowner text into `evidence_quote`. Never fabricate quotes.
4. DO NOT GUESS: If an item wasn't answered or is missing a required part (e.g., doorway width given without height), leave it incomplete or note what's present without inventing missing numbers.
5. SKIP: Set `skip_requested=true` ONLY if the homeowner explicitly says they don't know, can't find it, or want to skip.
6. NOT APPLICABLE: If the homeowner says they only want a heat pump (no solar PV), add "PV" to `not_applicable_blocks`. If only solar PV (no heat pump), add "Heat pump".
7. METER CABINET CLAIM: Set `homeowner_claims_modern_cabinet=true` if the homeowner claims their meter cabinet is new, modern, or doesn't need replacement.
8. SPOKEN METER NUMBERS: Normalize spoken digit-by-digit meter numbers (e.g. "one E S Y one one six..." -> "1ESY116...").
9. Do NOT extract `pv_meter_cabinet_replacement` if the homeowner only guessed; that item is derived from photo observations.

Return strictly valid JSON."""


async def extract_point_answers(
    point: Point,
    items: list[ChecklistItem],
    combined_text: str,
    photo_checks: list[PhotoCheck],
    *,
    turn_id: str | None = None,
    use_llm: bool = True,
    model_name: str = DEFAULT_FAST_MODEL,
) -> PointExtractionResult:
    """Extract structured checklist answers for a point using Gemini + deterministic safety net."""
    heuristic = _heuristic_extract(point, items, combined_text, photo_checks, turn_id)

    non_image_items = [i for i in items if i.type != "Image"]
    if not use_llm or not has_gemini_key() or (not combined_text.strip() and not non_image_items):
        return heuristic

    # If there's no text at all, image handling + derive rules already cover everything without an LLM call
    if not combined_text.strip():
        return heuristic

    prompt = _build_extraction_prompt(point, items, combined_text, photo_checks)
    try:
        llm_out = await generate_structured(
            prompt,
            PointExtractionOut,
            model_name=model_name,
            temperature=0.05,
        )
    except Exception as exc:
        logger.warning(
            "Gemini structured extraction failed for point %s (model=%s); falling back to heuristic extractor: %s",
            point.point_id,
            model_name,
            exc,
        )
        return heuristic

    items_by_id = {i.id: i for i in items}
    filled: dict[str, FilledItem] = dict(heuristic.filled_items)

    for ext in llm_out.items:
        meta = items_by_id.get(ext.item_id)
        if not meta or meta.type == "Image":
            continue
        # Never let text extraction overwrite derived meter cabinet replacement; judge handles conflict
        if ext.item_id == "pv_meter_cabinet_replacement":
            continue

        val, disp = _validate_option_value(meta, ext.value)
        if val is None:
            continue

        # Special safeguard for meter number normalization
        if ext.item_id == "grid_pv_meter_number" and isinstance(val, str):
            norm = normalize_spoken_meter_number(val) or normalize_spoken_meter_number(combined_text)
            if norm:
                val, disp = norm, norm

        verified_quote = _verify_quote(ext.evidence_quote, combined_text)
        evidence = [Evidence(type="voice", turn_id=turn_id, quote=verified_quote)] if verified_quote else []
        superseded = []
        if ext.superseded_quote:
            sq = _verify_quote(ext.superseded_quote, combined_text)
            if sq:
                superseded.append(Evidence(type="voice", turn_id=turn_id, quote=sq))

        # Preserve heuristic passage status if only one dimension was given
        status = "complete"
        if ext.item_id == "hp_narrowest_passage":
            w, h, _ = _extract_passage_dimensions(combined_text)
            if w is None or h is None:
                status = "needs_more"

        filled[ext.item_id] = FilledItem(
            item_id=ext.item_id,
            title=meta.title,
            value=val,
            display_value=ext.display_value or disp,
            confidence=ext.confidence,
            evidence=evidence,
            superseded=superseded,
            status=status,
            source="ai",
        )

    na_blocks = list(dict.fromkeys([*heuristic.not_applicable_blocks, *llm_out.not_applicable_blocks]))
    skip_req = (llm_out.skip_requested or heuristic.skip_requested) and not any(
        pc.clear and pc.on_target for pc in photo_checks
    )

    return PointExtractionResult(
        skip_requested=skip_req,
        skip_reason=llm_out.skip_reason or heuristic.skip_reason,
        not_applicable_blocks=na_blocks,
        filled_items=filled,
        homeowner_claims_modern_cabinet=(
            llm_out.homeowner_claims_modern_cabinet or heuristic.homeowner_claims_modern_cabinet
        ),
    )
