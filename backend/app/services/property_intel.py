"""Property, roof surface, satellite orthophoto, and solar intelligence service.

Integrates official open-data German geoportals and European solar APIs (all free, no paid keys required):
1. OpenStreetMap Nominatim — address geocoding to WGS84 (lat, lon) + structured location.
2. Berlin GDI ALKIS WFS (Open Data) — official cadastre building footprint polygons, floor count,
   building function, and distance to nearest neighbouring building for Berlin addresses.
3. Berlin GDI Umweltatlas Building Heights WFS (Open Data, ua_gebaeudehoehen) — laser-scanned
   building height (m) and official roof shape (flat, gable, hip, shed, etc.).
4. German LoD2 3D Building Surfaces (Lodapi Free Tier, official Landesvermessungsämter LoD2,
   dl-de-zero-2.0) — exact 3D roof surface polygons across all 16 German states to compute
   measured roof pitch (°), true 3D sloped roof area (m²), and compass azimuth per roof plane.
5. Google Solar API (optional, when GOOGLE_SOLAR_API_KEY / GOOGLE_MAPS_API_KEY is set) —
   LiDAR roof segments, pitch, azimuth, and panel capacity.
6. EU JRC PVGIS v5.3 — official European Commission solar irradiance, optimal tilt, and annual
   kWh/kWp yield.
7. Berlin GDI TrueDOP 2024 WMS (20 cm official distortion-free orthophoto for Berlin) with
   Esri World Imagery fallback (Germany/global) — persisted directly to local object storage
   so both the installer platform and the AI vision agent can inspect the rooftop.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.models import (
    GeoLocation,
    PropertyMetadata,
    RoofAnalysis,
    RoofSegmentEstimate,
    SatelliteImagery,
    SolarPotential,
    utc_now,
)
from app.telemetry import get_tracer, record_property_intel_metrics

logger = logging.getLogger(__name__)

USER_AGENT = "ReonicRemoteSiteCheck/0.2 (+https://github.com/the-autoscalers-berlin-hack)"
EARTH_RADIUS_M = 6_371_000.0
DEFAULT_ASSUMED_PITCH_DEG = 35.0
USABLE_ROOF_FRACTION_PITCHED = 0.65
USABLE_ROOF_FRACTION_FLAT = 0.55
# Typical modern ~430 Wp PV module (~2.0 m^2) -> ~0.21 kWp / m^2 of usable roof area.
KWP_PER_USABLE_M2 = 0.21
PANEL_AREA_M2 = 2.0

# Bounding boxes (WGS84) for official open-data services.
BERLIN_BBOX = (13.08, 52.33, 13.77, 52.68)
GERMANY_BBOX = (5.85, 47.25, 15.05, 55.08)

# Standard CityGML LoD2 surface_class IDs returned by Lodapi / German state LoD2 datasets.
LOD2_CLASS_GROUND = 710
LOD2_CLASS_ROOF = 712

_ROOF_SHAPE_MAP: dict[str, str] = {
    "flachdach": "flat",
    "flat roof": "flat",
    "pultdach": "shed",
    "monopitch roof": "shed",
    "shed roof": "shed",
    "versetztes pultdach": "shed",
    "satteldach": "gable",
    "gable roof": "gable",
    "walmdach": "hip",
    "hipped roof": "hip",
    "hip roof": "hip",
    "krüppelwalmdach": "half_hip",
    "krueppelwalmdach": "half_hip",
    "half-hipped roof": "half_hip",
    "mansarddach": "mansard",
    "mansardendach": "mansard",
    "mansard roof": "mansard",
    "zeltdach": "pyramid",
    "pyramidal roof": "pyramid",
    "kuppeldach": "dome",
    "tonnendach": "barrel",
    "mischform": "complex",
    "mixed form": "complex",
}


@dataclass(frozen=True)
class ImageryFetchResult:
    """Raw satellite/orthophoto image bytes + provider metadata returned before persisting."""

    image_bytes: bytes
    mime_type: str
    filename: str
    imagery: SatelliteImagery


@dataclass(frozen=True)
class PropertyEnrichmentResult:
    """Combined structured property metadata and optional satellite image bytes."""

    metadata: PropertyMetadata
    imagery_fetch: ImageryFetchResult | None = None


class PropertyIntelProvider(Protocol):
    """Pluggable provider interface for property/roof/satellite enrichment."""

    async def enrich(
        self,
        *,
        address: str,
        latitude: float | None = None,
        longitude: float | None = None,
        roof_pitch_deg: float | None = None,
        flat_footprint_m2: float | None = None,
        fetch_imagery: bool = True,
    ) -> PropertyEnrichmentResult:
        ...


# ---------------------------------------------------------------------------
# Pure geometry & solar calculations
# ---------------------------------------------------------------------------


def is_in_berlin(lat: float, lon: float) -> bool:
    min_lon, min_lat, max_lon, max_lat = BERLIN_BBOX
    return min_lat <= lat <= max_lat and min_lon <= lon <= max_lon


def is_in_germany(lat: float, lon: float) -> bool:
    min_lon, min_lat, max_lon, max_lat = GERMANY_BBOX
    return min_lat <= lat <= max_lat and min_lon <= lon <= max_lon


def normalize_german_roof_shape(raw: str | None) -> str | None:
    """Normalize German/English AdV LoD2 roof-shape labels into concise canonical tokens."""
    if not raw:
        return None
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if cleaned in _ROOF_SHAPE_MAP:
        return _ROOF_SHAPE_MAP[cleaned]
    for key, val in _ROOF_SHAPE_MAP.items():
        if key in cleaned:
            return val
    return cleaned.replace(" ", "_")


def analyze_3d_roof_polygon(
    ring_3d: list[list[float]],
) -> tuple[float, float, float, float | None] | None:
    """Analyze a planar 3D WGS84 polygon ([lon, lat, z_m]) via Newell's method.

    Returns (area_3d_m2, flat_area_m2, pitch_deg, azimuth_deg).
    - area_3d_m2: exact true sloped surface area in m^2
    - flat_area_m2: horizontal projected area in m^2
    - pitch_deg: roof inclination angle in degrees [0..90]
    - azimuth_deg: compass facing direction [0..360, 180=South], or None if nearly flat (<2 deg)
    """
    if len(ring_3d) < 3:
        return None
    pts = (
        ring_3d[:-1]
        if len(ring_3d) > 1 and ring_3d[0][:3] == ring_3d[-1][:3]
        else ring_3d
    )
    if len(pts) < 3 or any(len(p) < 3 for p in pts):
        return None

    lat0 = sum(p[1] for p in pts) / len(pts)
    lon0 = sum(p[0] for p in pts) / len(pts)
    m_per_deg_lat = 111_132.92
    m_per_deg_lon = 111_412.84 * max(math.cos(math.radians(lat0)), 0.1)

    enu = [
        ((p[0] - lon0) * m_per_deg_lon, (p[1] - lat0) * m_per_deg_lat, float(p[2]))
        for p in pts
    ]

    nx = ny = nz = 0.0
    n = len(enu)
    for i in range(n):
        x1, y1, z1 = enu[i]
        x2, y2, z2 = enu[(i + 1) % n]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)

    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag < 1e-6:
        return None

    # Orient normal upward (nz >= 0) so pitch is in [0..90] and (nx, ny) points down-slope.
    if nz < 0:
        nx, ny, nz = -nx, -ny, -nz

    area_3d = 0.5 * mag
    flat_area = 0.5 * nz
    cos_pitch = max(-1.0, min(1.0, nz / mag))
    pitch_deg = math.degrees(math.acos(cos_pitch))

    horiz = math.hypot(nx, ny)
    azimuth_deg: float | None = None
    if pitch_deg >= 2.0 and horiz > 1e-6:
        azimuth_deg = round((math.degrees(math.atan2(nx, ny)) + 360.0) % 360.0, 1)

    return (
        round(area_3d, 2),
        round(flat_area, 2),
        round(pitch_deg, 1),
        azimuth_deg,
    )


def infer_roof_shape_from_segments(segments: list[RoofSegmentEstimate]) -> str | None:
    """Infer a concise roof shape (flat, shed, gable, hip, complex) from 3D roof planes."""
    meaningful = [s for s in segments if s.area_m2 >= 4.0]
    if not meaningful:
        return None
    pitched = [s for s in meaningful if s.pitch_deg >= 5.0]
    if not pitched:
        return "flat"

    # Cluster pitched slopes by ~30 deg azimuth buckets to ignore tiny split facets.
    buckets: list[float] = []
    for seg in sorted(pitched, key=lambda s: s.area_m2, reverse=True):
        if not any(
            abs(((seg.azimuth_deg - b + 180.0) % 360.0) - 180.0) < 28.0 for b in buckets
        ):
            buckets.append(seg.azimuth_deg)

    if len(buckets) == 1:
        return "shed"
    if len(buckets) == 2:
        diff = abs(((buckets[0] - buckets[1] + 180.0) % 360.0) - 180.0)
        return "gable" if diff >= 140.0 else "complex"
    if len(buckets) in (3, 4):
        return "hip"
    return "complex"


def _point_to_segment_dist_m(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    dx, dy = x2 - x1, y2 - y1
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_len_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def compute_nearest_neighbour_distance_m(
    target_ring: list[list[float]],
    other_rings: list[list[list[float]]],
) -> float | None:
    """Estimate minimum edge-to-edge distance (m) from target building polygon to nearest neighbour."""
    if len(target_ring) < 3 or not other_rings:
        return None
    lat0 = sum(p[1] for p in target_ring) / len(target_ring)
    lon0 = sum(p[0] for p in target_ring) / len(target_ring)
    m_lat = 111_132.92
    m_lon = 111_412.84 * max(math.cos(math.radians(lat0)), 0.1)

    def to_xy(ring: list[list[float]]) -> list[tuple[float, float]]:
        return [((p[0] - lon0) * m_lon, (p[1] - lat0) * m_lat) for p in ring]

    t_pts = to_xy(target_ring)
    best: float | None = None
    for other in other_rings:
        if len(other) < 3:
            continue
        o_pts = to_xy(other)
        min_d = float("inf")
        for px, py in t_pts:
            for j in range(len(o_pts) - 1):
                d = _point_to_segment_dist_m(
                    px, py, o_pts[j][0], o_pts[j][1], o_pts[j + 1][0], o_pts[j + 1][1]
                )
                if d < min_d:
                    min_d = d
        for px, py in o_pts:
            for j in range(len(t_pts) - 1):
                d = _point_to_segment_dist_m(
                    px, py, t_pts[j][0], t_pts[j][1], t_pts[j + 1][0], t_pts[j + 1][1]
                )
                if d < min_d:
                    min_d = d
        # Ignore touching/shared party walls (< 0.35 m) only if there is a separate neighbour?
        # No — row houses (Reihenhäuser) genuinely have 0 m neighbour distance for heat pump noise!
        if best is None or min_d < best:
            best = min_d
    return round(best, 1) if best is not None and math.isfinite(best) else None


def _segment_usable_pv_area_m2(seg: RoofSegmentEstimate) -> float:
    """Estimate PV-usable area for a single 3D roof slope considering pitch & compass orientation."""
    if seg.pitch_deg < 10.0:
        return round(seg.area_m2 * USABLE_ROOF_FRACTION_FLAT, 2)
    # Distance from due North (0 deg): 0 = due North, 180 = due South.
    north_dist = abs(((seg.azimuth_deg + 180.0) % 360.0) - 180.0)
    if north_dist < 40.0 and seg.pitch_deg >= 20.0:
        # Steep north-facing slope in Germany is normally excluded from primary PV layout.
        return 0.0
    if north_dist < 60.0 and seg.pitch_deg >= 15.0:
        return round(seg.area_m2 * 0.35, 2)
    return round(seg.area_m2 * USABLE_ROOF_FRACTION_PITCHED, 2)


def compute_true_roof_area_m2(flat_footprint_m2: float, roof_pitch_deg: float) -> float:
    """Compute true sloped roof surface area: flat_area / cos(pitch)."""
    clamped = max(0.0, min(roof_pitch_deg, 75.0))
    return round(flat_footprint_m2 / math.cos(math.radians(clamped)), 2)


def polygon_area_m2(ring_lon_lat: list[list[float]]) -> float:
    """Approximate geodesic area (m^2) of a small WGS84 polygon via local equirectangular projection."""
    if len(ring_lon_lat) < 3:
        return 0.0
    lat0 = math.radians(sum(pt[1] for pt in ring_lon_lat) / len(ring_lon_lat))
    m_per_deg_lat = 111_132.92
    m_per_deg_lon = 111_412.84 * math.cos(lat0)

    pts = [(pt[0] * m_per_deg_lon, pt[1] * m_per_deg_lat) for pt in ring_lon_lat]
    area = 0.0
    for idx in range(len(pts)):
        x1, y1 = pts[idx]
        x2, y2 = pts[(idx + 1) % len(pts)]
        area += x1 * y2 - x2 * y1
    return round(abs(area) * 0.5, 2)


def point_in_ring(lon: float, lat: float, ring_lon_lat: list[list[float]]) -> bool:
    """Ray-casting point-in-polygon check for [lon, lat] rings."""
    inside = False
    n = len(ring_lon_lat)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring_lon_lat[i][0], ring_lon_lat[i][1]
        xj, yj = ring_lon_lat[j][0], ring_lon_lat[j][1]
        intersects = ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def ring_centroid(ring_lon_lat: list[list[float]]) -> tuple[float, float]:
    if not ring_lon_lat:
        return 0.0, 0.0
    pts = ring_lon_lat[:-1] if len(ring_lon_lat) > 1 and ring_lon_lat[0] == ring_lon_lat[-1] else ring_lon_lat
    return (
        sum(p[0] for p in pts) / len(pts),
        sum(p[1] for p in pts) / len(pts),
    )


def estimate_dominant_roof_azimuth(ring_lon_lat: list[list[float]]) -> float | None:
    """Estimate facing azimuth (degrees clockwise from North, 180=South) perpendicular to longest edge."""
    if len(ring_lon_lat) < 3:
        return None
    lat0 = math.radians(sum(pt[1] for pt in ring_lon_lat) / len(ring_lon_lat))
    m_per_deg_lat = 111_132.92
    m_per_deg_lon = 111_412.84 * math.cos(lat0)

    best_len = 0.0
    best_dx = 0.0
    best_dy = 0.0
    for i in range(len(ring_lon_lat) - 1):
        dx = (ring_lon_lat[i + 1][0] - ring_lon_lat[i][0]) * m_per_deg_lon
        dy = (ring_lon_lat[i + 1][1] - ring_lon_lat[i][1]) * m_per_deg_lat
        length = math.hypot(dx, dy)
        if length > best_len:
            best_len = length
            best_dx, best_dy = dx, dy

    if best_len <= 0.1:
        return None
    # Edge bearing clockwise from North (0..360); roof slope faces perpendicular (+90 deg).
    edge_bearing = (math.degrees(math.atan2(best_dx, best_dy)) + 360.0) % 360.0
    cand1 = (edge_bearing + 90.0) % 360.0
    cand2 = (edge_bearing + 270.0) % 360.0
    # Prefer the more southern-facing slope (closest to 180 deg) as primary PV orientation.
    diff1 = abs(((cand1 - 180.0 + 180.0) % 360.0) - 180.0)
    diff2 = abs(((cand2 - 180.0 + 180.0) % 360.0) - 180.0)
    return round(cand1 if diff1 <= diff2 else cand2, 1)


def compute_square_bbox(lat: float, lon: float, half_size_m: float = 24.0) -> list[float]:
    """Return [min_lon, min_lat, max_lon, max_lat] for a square centered on (lat, lon)."""
    d_lat = half_size_m / 111_132.92
    d_lon = half_size_m / (111_412.84 * max(math.cos(math.radians(lat)), 0.1))
    return [
        round(lon - d_lon, 7),
        round(lat - d_lat, 7),
        round(lon + d_lon, 7),
        round(lat + d_lat, 7),
    ]


def recompute_roof_and_solar_metrics(
    metadata: PropertyMetadata,
    *,
    prefer_segments: bool = True,
) -> PropertyMetadata:
    """Recompute true sloped roof area, usable PV area, kWp, panel count, annual kWh, and summary."""
    updated = metadata.model_copy(deep=True)
    roof = updated.roof
    solar = updated.solar

    if prefer_segments and roof.segments:
        total_3d_area = round(sum(seg.area_m2 for seg in roof.segments), 2)
        if total_3d_area > 0:
            roof.true_roof_area_m2 = total_3d_area
            usable_sum = 0.0
            for seg in roof.segments:
                if seg.usable_area_m2 is None:
                    seg.usable_area_m2 = _segment_usable_pv_area_m2(seg)
                usable_sum += seg.usable_area_m2
            # If every slope was excluded as steep north, still give a conservative 25% fallback.
            if usable_sum <= 0.1:
                usable_sum = total_3d_area * 0.25
            roof.usable_pv_area_m2 = round(usable_sum, 2)
            roof.estimated_pv_capacity_kwp = round(roof.usable_pv_area_m2 * KWP_PER_USABLE_M2, 2)
            if roof.max_panel_count is None:
                roof.max_panel_count = max(1, int(roof.usable_pv_area_m2 / PANEL_AREA_M2))
    elif roof.flat_footprint_m2 is not None and roof.flat_footprint_m2 > 0:
        if roof.roof_pitch_deg is None:
            roof.roof_pitch_deg = DEFAULT_ASSUMED_PITCH_DEG
            roof.pitch_is_assumed = True
        roof.true_roof_area_m2 = compute_true_roof_area_m2(
            roof.flat_footprint_m2, roof.roof_pitch_deg
        )
        usable_ratio = (
            USABLE_ROOF_FRACTION_FLAT
            if roof.roof_pitch_deg < 10.0
            else USABLE_ROOF_FRACTION_PITCHED
        )
        roof.usable_pv_area_m2 = round(roof.true_roof_area_m2 * usable_ratio, 2)
        roof.estimated_pv_capacity_kwp = round(roof.usable_pv_area_m2 * KWP_PER_USABLE_M2, 2)
        if roof.max_panel_count is None or not prefer_segments:
            roof.max_panel_count = max(1, int(roof.usable_pv_area_m2 / PANEL_AREA_M2))

    if (
        roof.estimated_pv_capacity_kwp is not None
        and solar.annual_yield_kwh_per_kwp is not None
    ):
        solar.estimated_annual_generation_kwh = round(
            roof.estimated_pv_capacity_kwp * solar.annual_yield_kwh_per_kwp, 0
        )

    # Estimate realistic measurement uncertainty bounds based on data provenance.
    sources = set(updated.data_sources)
    if roof.flat_footprint_m2 is not None or roof.true_roof_area_m2 is not None:
        if "google_solar_api" in sources and prefer_segments and not roof.pitch_is_assumed:
            roof.pitch_error_deg = 2.0
            roof.roof_area_error_pct = 5.0
            roof.pv_capacity_error_pct = 10.0
        elif (
            ("germany_lod2_3d_roof" in sources or (prefer_segments and bool(roof.segments)))
            and not roof.pitch_is_assumed
        ):
            roof.pitch_error_deg = 3.0
            roof.roof_area_error_pct = 8.0
            roof.pv_capacity_error_pct = 15.0
        elif not roof.pitch_is_assumed:
            # Installer-supplied pitch + cadastre/manual footprint
            roof.pitch_error_deg = 2.0
            roof.roof_area_error_pct = 8.0
            roof.pv_capacity_error_pct = 15.0
        else:
            # 2D footprint with assumed default 35 deg pitch
            roof.pitch_error_deg = 15.0
            roof.roof_area_error_pct = 20.0
            roof.pv_capacity_error_pct = 25.0

    updated.agent_context_summary = build_agent_context_summary(updated)
    return updated


def build_agent_context_summary(metadata: PropertyMetadata) -> str:
    """Build a concise plain-text brief for the AI SessionAgent to reason over."""
    parts: list[str] = []
    if metadata.location:
        loc = metadata.location
        addr = loc.formatted_address or f"{loc.latitude:.5f}, {loc.longitude:.5f}"
        parts.append(f"Location: {addr} ({loc.latitude:.5f}, {loc.longitude:.5f}).")

    roof = metadata.roof
    if roof.flat_footprint_m2 is not None or roof.true_roof_area_m2 is not None:
        pitch_label = (
            f"{roof.roof_pitch_deg:.0f}° assumed"
            if roof.pitch_is_assumed and roof.roof_pitch_deg is not None
            else (
                f"{roof.roof_pitch_deg:.1f}° 3D measured"
                if roof.roof_pitch_deg is not None
                else "unknown pitch"
            )
        )
        roof_bits: list[str] = []
        if roof.roof_shape:
            roof_bits.append(f"roof shape: {roof.roof_shape}")
        if roof.flat_footprint_m2 is not None:
            roof_bits.append(f"flat footprint ~{roof.flat_footprint_m2:.1f} m²")
        if roof.true_roof_area_m2 is not None:
            roof_bits.append(f"true sloped roof area ~{roof.true_roof_area_m2:.1f} m² ({pitch_label})")
        if roof.usable_pv_area_m2 is not None:
            roof_bits.append(f"est. usable PV area ~{roof.usable_pv_area_m2:.1f} m²")
        if roof.estimated_pv_capacity_kwp is not None:
            roof_bits.append(f"est. capacity ~{roof.estimated_pv_capacity_kwp:.1f} kWp")
        if roof.max_panel_count is not None:
            roof_bits.append(f"~{roof.max_panel_count} panels max")
        if roof.dominant_azimuth_deg is not None:
            roof_bits.append(f"primary slope azimuth ~{roof.dominant_azimuth_deg:.0f}°")
        if roof.segments:
            roof_bits.append(f"{len(roof.segments)} 3D roof plane(s)")
        if roof.building_height_m is not None:
            roof_bits.append(f"height ~{roof.building_height_m:.1f} m")
        if roof.floors_above_ground is not None:
            roof_bits.append(f"{roof.floors_above_ground} above-ground floor(s)")
        if roof.nearest_neighbour_m is not None:
            roof_bits.append(f"nearest neighbour building ~{roof.nearest_neighbour_m:.1f} m")
        if roof.building_function:
            roof_bits.append(f"building type: {roof.building_function}")
        parts.append("Roof/Cadastre: " + ", ".join(roof_bits) + ".")

    solar = metadata.solar
    if solar.annual_yield_kwh_per_kwp is not None:
        solar_bits = [f"PVGIS specific yield ~{solar.annual_yield_kwh_per_kwp:.0f} kWh/kWp/yr"]
        if solar.optimal_tilt_deg is not None:
            solar_bits.append(f"optimal tilt {solar.optimal_tilt_deg:.0f}°")
        if solar.estimated_annual_generation_kwh is not None:
            solar_bits.append(f"est. output ~{solar.estimated_annual_generation_kwh:,.0f} kWh/yr")
        parts.append("Solar: " + ", ".join(solar_bits) + ".")

    if metadata.imagery:
        parts.append(
            f"Aerial imagery available ({metadata.imagery.provider}, "
            f"media_id={metadata.imagery.media_id or 'pending'})."
        )

    if not parts:
        return "No external geospatial/satellite property data available yet."

    parts.append("Note: Satellite/cadastre/LoD2 values are non-binding planning estimates.")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Live geospatial/satellite/solar provider implementation
# ---------------------------------------------------------------------------


_RE_QUERY_SECRET = re.compile(
    r"(?i)([?&](?:key|api_key|apikey|token|access_token|secret)=)[^&\s'\"\\)]+"
)
_RE_GOOGLE_API_KEY = re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b")


def _sanitize_upstream_error(exc: BaseException) -> str:
    """Format upstream HTTP/network errors without leaking query strings or API keys."""
    if isinstance(exc, httpx.HTTPStatusError):
        url = exc.request.url
        return f"HTTP {exc.response.status_code} {exc.response.reason_phrase} ({url.host}{url.path})"
    if isinstance(exc, httpx.RequestError):
        req = getattr(exc, "request", None)
        host = req.url.host if req is not None else "upstream"
        return f"{type(exc).__name__} contacting {host}"
    text = _RE_QUERY_SECRET.sub(r"\1[REDACTED]", str(exc))
    text = _RE_GOOGLE_API_KEY.sub("[REDACTED_API_KEY]", text)
    return text


class LivePropertyIntelService:
    """Async geospatial + cadastre + 3D LoD2 roof + satellite orthophoto + solar enrichment service."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 10.0,
        google_solar_api_key: str | None = None,
        lodapi_api_key: str | None = None,
    ) -> None:
        self._timeout = timeout_seconds
        self._google_solar_api_key = (
            google_solar_api_key
            or os.getenv("GOOGLE_SOLAR_API_KEY")
            or os.getenv("GOOGLE_MAPS_API_KEY")
        )
        self._lodapi_api_key = lodapi_api_key or os.getenv("LODAPI_API_KEY")

    async def enrich(
        self,
        *,
        address: str,
        latitude: float | None = None,
        longitude: float | None = None,
        roof_pitch_deg: float | None = None,
        flat_footprint_m2: float | None = None,
        fetch_imagery: bool = True,
    ) -> PropertyEnrichmentResult:
        tracer = get_tracer("app.services.property_intel")
        t0 = time.perf_counter()
        errors: list[str] = []
        error_sources: list[str] = []
        data_sources: list[str] = []

        with tracer.start_as_current_span("property_intel.enrich") as span:
            span.set_attribute("property.has_coords", latitude is not None and longitude is not None)
            span.set_attribute("property.fetch_imagery", fetch_imagery)

            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                headers={"User-Agent": USER_AGENT},
                follow_redirects=True,
            ) as client:
                location: GeoLocation | None = None
                if latitude is not None and longitude is not None:
                    location = GeoLocation(
                        latitude=latitude,
                        longitude=longitude,
                        formatted_address=address,
                        geocoder_source="provided",
                    )
                else:
                    try:
                        location = await self._geocode_nominatim(client, address)
                        if location is not None:
                            data_sources.append("osm_nominatim")
                    except Exception as exc:
                        safe_err = _sanitize_upstream_error(exc)
                        logger.warning("Nominatim geocoding failed for %r: %s", address, safe_err)
                        errors.append(f"Geocoding failed: {safe_err}")
                        error_sources.append("osm_nominatim")

                if location is None:
                    meta = PropertyMetadata(
                        status="failed",
                        data_sources=data_sources,
                        errors=errors or [f"Could not geocode address: {address}"],
                        enriched_at=utc_now(),
                    )
                    meta = recompute_roof_and_solar_metrics(meta)
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    span.set_attribute("property.status", "failed")
                    record_property_intel_metrics(
                        status="failed",
                        duration_ms=elapsed_ms,
                        data_sources=data_sources,
                        error_sources=error_sources or ["osm_nominatim"],
                    )
                    return PropertyEnrichmentResult(metadata=meta, imagery_fetch=None)

                lat, lon = location.latitude, location.longitude

                tasks: list[Any] = [
                    self._fetch_pvgis(client, lat, lon),
                    self._fetch_cadastre_footprint(client, lat, lon),
                    self._fetch_berlin_building_heights(client, lat, lon),
                    self._fetch_lod2_roof_surfaces(client, lat, lon),
                    self._fetch_google_solar(client, lat, lon)
                    if self._google_solar_api_key
                    else _noop_none(),
                    self._fetch_satellite_imagery(client, lat, lon)
                    if fetch_imagery
                    else _noop_none(),
                ]
                (
                    pvgis_res,
                    cadastre_res,
                    heights_res,
                    lod2_res,
                    google_res,
                    imagery_res,
                ) = await asyncio.gather(*tasks, return_exceptions=True)

            roof = RoofAnalysis()
            solar = SolarPotential()
            imagery_fetch: ImageryFetchResult | None = None

            # 1. Process cadastre footprint (Berlin ALKIS Open Data)
            if isinstance(cadastre_res, Exception):
                safe_err = _sanitize_upstream_error(cadastre_res)
                logger.warning("Cadastre lookup failed: %s", safe_err)
                errors.append(f"Cadastre lookup failed: {safe_err}")
                error_sources.append("berlin_alkis")
            elif isinstance(cadastre_res, dict):
                data_sources.append(cadastre_res["source"])
                roof.flat_footprint_m2 = cadastre_res.get("flat_footprint_m2")
                roof.footprint_polygon = cadastre_res.get("footprint_polygon", [])
                roof.dominant_azimuth_deg = cadastre_res.get("dominant_azimuth_deg")
                roof.building_function = cadastre_res.get("building_function")
                roof.floors_above_ground = cadastre_res.get("floors_above_ground")
                roof.nearest_neighbour_m = cadastre_res.get("nearest_neighbour_m")
                roof.cadastre_id = cadastre_res.get("cadastre_id")

            # 2. Process Berlin Official Building Heights & Roof Shape WFS (Open Data)
            heights_matched_cadastre = False
            if isinstance(heights_res, Exception):
                safe_err = _sanitize_upstream_error(heights_res)
                logger.warning("Berlin building heights lookup failed: %s", safe_err)
                errors.append(f"Berlin building heights lookup failed: {safe_err}")
                error_sources.append("berlin_gdi_ua_gebaeudehoehen")
            elif isinstance(heights_res, dict):
                chosen_h = _select_height_candidate(heights_res, preferred_gmlid=roof.cadastre_id)
                if chosen_h is not None:
                    data_sources.append("berlin_gdi_ua_gebaeudehoehen")
                    heights_matched_cadastre = bool(
                        roof.cadastre_id and chosen_h.get("gml_id") == roof.cadastre_id
                    )
                    if chosen_h.get("roof_shape"):
                        roof.roof_shape = chosen_h["roof_shape"]
                    if chosen_h.get("building_height_m") is not None:
                        roof.building_height_m = chosen_h["building_height_m"]
                    if roof.cadastre_id is None and chosen_h.get("gml_id"):
                        roof.cadastre_id = chosen_h["gml_id"]
                    if roof.flat_footprint_m2 is None and chosen_h.get("flat_footprint_m2"):
                        roof.flat_footprint_m2 = chosen_h["flat_footprint_m2"]
                    if roof.floors_above_ground is None and chosen_h.get("floors_above_ground") is not None:
                        roof.floors_above_ground = chosen_h["floors_above_ground"]
                    if not roof.building_function and chosen_h.get("building_function"):
                        roof.building_function = chosen_h["building_function"]

            # 3. Process German 3D LoD2 Roof Surfaces (Free official state LoD2 via Lodapi)
            if isinstance(lod2_res, Exception):
                safe_err = _sanitize_upstream_error(lod2_res)
                logger.warning("German LoD2 3D roof lookup failed: %s", safe_err)
                errors.append(f"LoD2 3D roof lookup failed: {safe_err}")
                error_sources.append("germany_lod2_3d_roof")
            elif isinstance(lod2_res, dict):
                chosen_lod2 = _select_lod2_building(lod2_res, preferred_gmlid=roof.cadastre_id)
                if chosen_lod2 is not None:
                    data_sources.append("germany_lod2_3d_roof")
                    lod2_matched_cadastre = bool(
                        roof.cadastre_id and chosen_lod2.get("gmlid") == roof.cadastre_id
                    )
                    if chosen_lod2.get("segments"):
                        roof.segments = chosen_lod2["segments"]
                    if chosen_lod2.get("roof_pitch_deg") is not None:
                        roof.roof_pitch_deg = chosen_lod2["roof_pitch_deg"]
                        roof.pitch_is_assumed = False
                    if chosen_lod2.get("dominant_azimuth_deg") is not None:
                        roof.dominant_azimuth_deg = chosen_lod2["dominant_azimuth_deg"]
                    if roof.flat_footprint_m2 is None and chosen_lod2.get("flat_footprint_m2"):
                        roof.flat_footprint_m2 = chosen_lod2["flat_footprint_m2"]
                    if not roof.footprint_polygon and chosen_lod2.get("footprint_polygon"):
                        roof.footprint_polygon = chosen_lod2["footprint_polygon"]
                    if roof.cadastre_id is None and chosen_lod2.get("gmlid"):
                        roof.cadastre_id = chosen_lod2["gmlid"]
                    if chosen_lod2.get("roof_shape") and (
                        roof.roof_shape is None
                        or (lod2_matched_cadastre and not heights_matched_cadastre)
                    ):
                        roof.roof_shape = chosen_lod2["roof_shape"]
                    if chosen_lod2.get("building_height_m") is not None and (
                        roof.building_height_m is None
                        or (lod2_matched_cadastre and not heights_matched_cadastre)
                    ):
                        roof.building_height_m = chosen_lod2["building_height_m"]
                    if roof.nearest_neighbour_m is None and chosen_lod2.get("nearest_neighbour_m") is not None:
                        roof.nearest_neighbour_m = chosen_lod2["nearest_neighbour_m"]

            # 4. Process Google Solar LiDAR insights (optional, when API key configured)
            if isinstance(google_res, Exception):
                safe_err = _sanitize_upstream_error(google_res)
                logger.warning("Google Solar API lookup failed: %s", safe_err)
                errors.append(f"Google Solar lookup failed: {safe_err}")
                error_sources.append("google_solar_api")
            elif isinstance(google_res, dict):
                data_sources.append("google_solar_api")
                if google_res.get("flat_footprint_m2"):
                    roof.flat_footprint_m2 = google_res["flat_footprint_m2"]
                if google_res.get("roof_pitch_deg") is not None:
                    roof.roof_pitch_deg = google_res["roof_pitch_deg"]
                    roof.pitch_is_assumed = False
                if google_res.get("dominant_azimuth_deg") is not None:
                    roof.dominant_azimuth_deg = google_res["dominant_azimuth_deg"]
                if google_res.get("segments"):
                    roof.segments = google_res["segments"]
                if google_res.get("max_panel_count") is not None:
                    roof.max_panel_count = google_res["max_panel_count"]

            # 5. Process EU JRC PVGIS solar yield
            if isinstance(pvgis_res, Exception):
                safe_err = _sanitize_upstream_error(pvgis_res)
                logger.warning("PVGIS lookup failed: %s", safe_err)
                errors.append(f"PVGIS solar lookup failed: {safe_err}")
                error_sources.append("eu_jrc_pvgis_v5_3")
            elif isinstance(pvgis_res, dict):
                data_sources.append("eu_jrc_pvgis_v5_3")
                solar.annual_yield_kwh_per_kwp = pvgis_res.get("annual_yield_kwh_per_kwp")
                solar.optimal_tilt_deg = pvgis_res.get("optimal_tilt_deg")
                solar.optimal_azimuth_deg = pvgis_res.get("optimal_azimuth_deg")
                solar.radiation_db = pvgis_res.get("radiation_db")
                if pvgis_res.get("elevation_m") is not None and location.elevation_m is None:
                    location.elevation_m = pvgis_res["elevation_m"]

            # 6. Process satellite/orthophoto imagery
            if isinstance(imagery_res, Exception):
                safe_err = _sanitize_upstream_error(imagery_res)
                logger.warning("Satellite imagery fetch failed: %s", safe_err)
                errors.append(f"Satellite imagery failed: {safe_err}")
                error_sources.append("satellite_imagery")
            elif isinstance(imagery_res, ImageryFetchResult):
                imagery_fetch = imagery_res
                data_sources.append(imagery_res.imagery.provider)

            # Apply explicit caller overrides (e.g. installer-known roof pitch or footprint)
            manual_override = False
            if flat_footprint_m2 is not None:
                roof.flat_footprint_m2 = flat_footprint_m2
                manual_override = True
            if roof_pitch_deg is not None:
                roof.roof_pitch_deg = roof_pitch_deg
                roof.pitch_is_assumed = False
                manual_override = True

            status = "ready"
            if errors and (
                roof.flat_footprint_m2 is not None
                or roof.segments
                or solar.annual_yield_kwh_per_kwp is not None
                or imagery_fetch is not None
            ):
                status = "partial"
            elif errors and roof.flat_footprint_m2 is None and not roof.segments and imagery_fetch is None:
                status = "partial" if location is not None else "failed"

            unique_sources = sorted(set(data_sources))
            meta = PropertyMetadata(
                status=status,
                location=location,
                roof=roof,
                solar=solar,
                imagery=imagery_fetch.imagery if imagery_fetch else None,
                data_sources=unique_sources,
                errors=errors,
                enriched_at=utc_now(),
            )
            meta = recompute_roof_and_solar_metrics(meta, prefer_segments=not manual_override)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            span.set_attribute("property.status", status)
            span.set_attribute("property.sources_count", len(unique_sources))
            span.set_attribute("property.errors_count", len(error_sources))
            if meta.roof and meta.roof.estimated_pv_capacity_kwp is not None:
                span.set_attribute("property.estimated_pv_kwp", float(meta.roof.estimated_pv_capacity_kwp))
            record_property_intel_metrics(
                status=status,
                duration_ms=elapsed_ms,
                data_sources=unique_sources,
                error_sources=sorted(set(error_sources)),
                estimated_pv_kwp=meta.roof.estimated_pv_capacity_kwp if meta.roof else None,
                pitch_assumed=meta.roof.pitch_is_assumed if meta.roof else None,
            )
            return PropertyEnrichmentResult(metadata=meta, imagery_fetch=imagery_fetch)

    async def _geocode_nominatim(
        self, client: httpx.AsyncClient, address: str
    ) -> GeoLocation | None:
        resp = await client.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": address,
                "format": "jsonv2",
                "addressdetails": 1,
                "limit": 1,
            },
        )
        resp.raise_for_status()
        items = resp.json()
        if not items:
            return None
        hit = items[0]
        addr = hit.get("address") or {}
        return GeoLocation(
            latitude=float(hit["lat"]),
            longitude=float(hit["lon"]),
            formatted_address=hit.get("display_name") or address,
            postal_code=addr.get("postcode"),
            city=addr.get("city") or addr.get("town") or addr.get("village") or addr.get("state"),
            state=addr.get("state"),
            country_code=(addr.get("country_code") or "").upper() or None,
            geocoder_source="osm_nominatim",
        )

    async def _fetch_cadastre_footprint(
        self, client: httpx.AsyncClient, lat: float, lon: float
    ) -> dict[str, Any] | None:
        if not is_in_berlin(lat, lon):
            return None

        bbox = compute_square_bbox(lat, lon, half_size_m=30.0)
        min_lon, min_lat, max_lon, max_lat = bbox
        # WFS 2.0 EPSG:4326 axis order is lat,lon
        wfs_bbox = f"{min_lat},{min_lon},{max_lat},{max_lon},urn:ogc:def:crs:EPSG::4326"
        resp = await client.get(
            "https://gdi.berlin.de/services/wfs/alkis_gebaeude",
            params={
                "SERVICE": "WFS",
                "VERSION": "2.0.0",
                "REQUEST": "GetFeature",
                "TYPENAMES": "alkis_gebaeude:gebaeude",
                "COUNT": 25,
                "SRSNAME": "EPSG:4326",
                "BBOX": wfs_bbox,
                "OUTPUTFORMAT": "application/json",
            },
        )
        resp.raise_for_status()
        data = resp.json()
        features = data.get("features") or []
        if not features:
            return None

        # Rank features: prefer AX_Gebaeude containing (lon, lat), then nearest AX_Gebaeude, then any polygon.
        candidates: list[tuple[int, float, dict[str, Any], list[list[float]]]] = []
        for feat in features:
            ring = _extract_outer_ring(feat.get("geometry"))
            if not ring:
                continue
            props = feat.get("properties") or {}
            is_main_building = props.get("bezeich") == "AX_Gebaeude"
            contains = point_in_ring(lon, lat, ring)
            cx, cy = ring_centroid(ring)
            dist = math.hypot((cx - lon) * math.cos(math.radians(lat)), cy - lat)
            if is_main_building and contains:
                rank = 0
            elif is_main_building:
                rank = 1
            elif contains:
                rank = 2
            else:
                rank = 3
            candidates.append((rank, dist, props, ring))

        if not candidates:
            return None

        candidates.sort(key=lambda item: (item[0], item[1]))
        _, _, props, ring = candidates[0]
        raw_area = props.get("shape_area")
        flat_area = round(float(raw_area), 2) if raw_area else polygon_area_m2(ring)

        # Compute minimum distance to neighbouring AX_Gebaeude buildings in the 30 m bbox.
        chosen_uuid = props.get("uuid")
        neighbour_rings = [
            c_ring
            for _, _, c_props, c_ring in candidates[1:]
            if c_props.get("bezeich") == "AX_Gebaeude"
            and (chosen_uuid is None or c_props.get("uuid") != chosen_uuid)
        ]
        nearest_neighbour = compute_nearest_neighbour_distance_m(ring, neighbour_rings)

        return {
            "source": "berlin_gdi_alkis_wfs",
            "flat_footprint_m2": flat_area,
            "footprint_polygon": ring,
            "dominant_azimuth_deg": estimate_dominant_roof_azimuth(ring),
            "building_function": props.get("bezgfk") or props.get("bezbat"),
            "floors_above_ground": int(props["aog"]) if props.get("aog") is not None else None,
            "nearest_neighbour_m": nearest_neighbour,
            "cadastre_id": chosen_uuid,
        }

    async def _fetch_berlin_building_heights(
        self, client: httpx.AsyncClient, lat: float, lon: float
    ) -> dict[str, Any] | None:
        """Query Berlin Open Data Umweltatlas LoD2 building heights & official roof shape WFS."""
        if not is_in_berlin(lat, lon):
            return None

        bbox = compute_square_bbox(lat, lon, half_size_m=30.0)
        min_lon, min_lat, max_lon, max_lat = bbox
        wfs_bbox = f"{min_lat},{min_lon},{max_lat},{max_lon},urn:ogc:def:crs:EPSG::4326"
        resp = await client.get(
            "https://gdi.berlin.de/services/wfs/ua_gebaeudehoehen",
            params={
                "SERVICE": "WFS",
                "VERSION": "2.0.0",
                "REQUEST": "GetFeature",
                "TYPENAMES": "ua_gebaeudehoehen:gebaeudehoehen",
                "COUNT": 25,
                "SRSNAME": "EPSG:4326",
                "BBOX": wfs_bbox,
                "OUTPUTFORMAT": "application/json",
            },
        )
        resp.raise_for_status()
        data = resp.json()
        features = data.get("features") or []
        if not features:
            return None

        by_gmlid: dict[str, dict[str, Any]] = {}
        ranked: list[tuple[int, float, dict[str, Any]]] = []
        for feat in features:
            props = feat.get("properties") or {}
            ring = _extract_outer_ring(feat.get("geometry"))
            if not ring:
                continue
            contains = point_in_ring(lon, lat, ring)
            cx, cy = ring_centroid(ring)
            dist = math.hypot((cx - lon) * math.cos(math.radians(lat)), cy - lat)
            raw_height = props.get("hoehe")
            raw_area = props.get("shape_area")
            raw_floors = props.get("geschosse")
            floors_int: int | None = None
            if raw_floors is not None:
                try:
                    floors_int = int(str(raw_floors).strip())
                except ValueError:
                    floors_int = None

            entry = {
                "gml_id": props.get("gml_id"),
                "roof_shape": normalize_german_roof_shape(
                    props.get("dachart_txt") or props.get("edachart_txt")
                ),
                "building_height_m": round(float(raw_height), 2)
                if raw_height is not None
                else None,
                "flat_footprint_m2": round(float(raw_area), 2) if raw_area else None,
                "floors_above_ground": floors_int,
                "building_function": props.get("funktion_txt") or props.get("efunktion_txt"),
            }
            if entry["gml_id"]:
                by_gmlid[str(entry["gml_id"])] = entry
            ranked.append((0 if contains else 1, dist, entry))

        if not ranked:
            return None
        ranked.sort(key=lambda item: (item[0], item[1]))
        return {
            "by_gmlid": by_gmlid,
            "best": ranked[0][2],
        }

    async def _fetch_lod2_roof_surfaces(
        self, client: httpx.AsyncClient, lat: float, lon: float
    ) -> dict[str, Any] | None:
        """Query free German official LoD2 3D building surfaces (Lodapi) for true roof angle & area."""
        if not is_in_germany(lat, lon):
            return None

        bbox = compute_square_bbox(lat, lon, half_size_m=28.0)
        min_lon, min_lat, max_lon, max_lat = bbox
        headers: dict[str, str] = {}
        if self._lodapi_api_key:
            headers["X-API-Key"] = self._lodapi_api_key

        resp = await client.get(
            "https://api.lodapi.de/v1/buildings",
            params={
                "bbox": f"{min_lon},{min_lat},{max_lon},{max_lat}",
                "limit": 500,
                "exclude_functions": "53001,51009",
            },
            headers=headers,
        )
        resp.raise_for_status()
        data = resp.json()
        features = data.get("features") or []
        if not features:
            return None

        return _parse_lod2_feature_collection(features, lat=lat, lon=lon)

    async def _fetch_pvgis(
        self, client: httpx.AsyncClient, lat: float, lon: float
    ) -> dict[str, Any] | None:
        resp = await client.get(
            "https://re.jrc.ec.europa.eu/api/v5_3/PVcalc",
            params={
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "peakpower": 1,
                "loss": 14,
                "optimalangles": 1,
                "outputformat": "json",
            },
        )
        resp.raise_for_status()
        data = resp.json()
        totals = ((data.get("outputs") or {}).get("totals") or {}).get("fixed") or {}
        inputs = data.get("inputs") or {}
        fixed_mount = (inputs.get("mounting_system") or {}).get("fixed") or {}
        loc_info = inputs.get("location") or {}
        meteo = inputs.get("meteo_data") or {}

        e_y = totals.get("E_y")
        if e_y is None:
            return None
        return {
            "annual_yield_kwh_per_kwp": round(float(e_y), 1),
            "optimal_tilt_deg": (
                float(fixed_mount["slope"]["value"])
                if isinstance(fixed_mount.get("slope"), dict)
                and fixed_mount["slope"].get("value") is not None
                else None
            ),
            "optimal_azimuth_deg": (
                # PVGIS azimuth is 0=South, -90=East, +90=West -> convert to compass (180=South).
                round((180.0 + float(fixed_mount["azimuth"]["value"])) % 360.0, 1)
                if isinstance(fixed_mount.get("azimuth"), dict)
                and fixed_mount["azimuth"].get("value") is not None
                else None
            ),
            "elevation_m": (
                float(loc_info["elevation"])
                if loc_info.get("elevation") is not None
                else None
            ),
            "radiation_db": meteo.get("radiation_db"),
        }

    async def _fetch_google_solar(
        self, client: httpx.AsyncClient, lat: float, lon: float
    ) -> dict[str, Any] | None:
        if not self._google_solar_api_key:
            return None
        resp = await client.get(
            "https://solar.googleapis.com/v1/buildingInsights:findClosest",
            params={
                "location.latitude": lat,
                "location.longitude": lon,
                "requiredQuality": "LOW",
            },
            headers={"X-Goog-Api-Key": self._google_solar_api_key},
        )
        resp.raise_for_status()
        data = resp.json()
        sp = data.get("solarPotential") or {}
        whole = sp.get("wholeRoofStats") or {}
        raw_segments = sp.get("roofSegmentStats") or []
        segments: list[RoofSegmentEstimate] = []
        weighted_pitch_num = 0.0
        weighted_pitch_den = 0.0
        dominant_azimuth: float | None = None
        largest_seg_area = 0.0

        for idx, seg in enumerate(raw_segments):
            area = float((seg.get("stats") or {}).get("areaMeters2") or 0.0)
            pitch = float(seg.get("pitchDegrees") or 0.0)
            azimuth = float(seg.get("azimuthDegrees") or 0.0)
            if area > 0:
                weighted_pitch_num += pitch * area
                weighted_pitch_den += area
                if area > largest_seg_area:
                    largest_seg_area = area
                    dominant_azimuth = round(azimuth, 1)
                segments.append(
                    RoofSegmentEstimate(
                        segment_id=f"seg_{idx + 1}",
                        pitch_deg=round(pitch, 1),
                        azimuth_deg=round(azimuth, 1),
                        area_m2=round(area, 2),
                    )
                )

        avg_pitch = (
            round(weighted_pitch_num / weighted_pitch_den, 1)
            if weighted_pitch_den > 0
            else None
        )
        ground_area = whole.get("groundAreaMeters2")
        return {
            "flat_footprint_m2": round(float(ground_area), 2) if ground_area else None,
            "roof_pitch_deg": avg_pitch,
            "dominant_azimuth_deg": dominant_azimuth,
            "segments": segments,
            "max_panel_count": sp.get("maxArrayPanelsCount"),
        }

    async def _fetch_satellite_imagery(
        self, client: httpx.AsyncClient, lat: float, lon: float
    ) -> ImageryFetchResult | None:
        bbox = compute_square_bbox(lat, lon, half_size_m=24.0)
        min_lon, min_lat, max_lon, max_lat = bbox

        # 1. Prefer official Berlin GDI 2024 True Orthophoto (20cm, distortion-free, Open Data).
        if is_in_berlin(lat, lon):
            try:
                resp = await client.get(
                    "https://gdi.berlin.de/services/wms/truedop_2024",
                    params={
                        "SERVICE": "WMS",
                        "VERSION": "1.3.0",
                        "REQUEST": "GetMap",
                        "LAYERS": "truedop_2024",
                        "STYLES": "",
                        "CRS": "EPSG:4326",
                        "BBOX": f"{min_lat},{min_lon},{max_lat},{max_lon}",
                        "WIDTH": 640,
                        "HEIGHT": 640,
                        "FORMAT": "image/png",
                    },
                )
                if resp.status_code == 200 and resp.headers.get("content-type", "").startswith(
                    "image/"
                ) and len(resp.content) > 1000:
                    return ImageryFetchResult(
                        image_bytes=resp.content,
                        mime_type="image/png",
                        filename="berlin_truedop_2024.png",
                        imagery=SatelliteImagery(
                            provider="berlin_gdi_truedop_2024",
                            license="dl-de/zero-2-0 (Geoportal Berlin Open Data)",
                            resolution_cm=20.0,
                            bbox=bbox,
                            captured_at=utc_now(),
                        ),
                    )
            except Exception as exc:
                logger.warning("Berlin TrueDOP WMS failed, falling back to Esri: %s", exc)

        # 2. Universal fallback: Esri World Imagery aerial export.
        resp = await client.get(
            "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export",
            params={
                "bbox": f"{min_lon},{min_lat},{max_lon},{max_lat}",
                "bboxSR": 4326,
                "imageSR": 4326,
                "size": "640,640",
                "format": "png",
                "f": "image",
            },
        )
        resp.raise_for_status()
        if not resp.headers.get("content-type", "").startswith("image/"):
            return None
        return ImageryFetchResult(
            image_bytes=resp.content,
            mime_type="image/png",
            filename="esri_world_imagery.png",
            imagery=SatelliteImagery(
                provider="esri_world_imagery",
                license="Esri World Imagery (planning preview only)",
                resolution_cm=30.0,
                bbox=bbox,
                captured_at=utc_now(),
            ),
        )


def _extract_outer_ring(geometry: dict[str, Any] | None) -> list[list[float]]:
    if not isinstance(geometry, dict):
        return []
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if not coords:
        return []
    if gtype == "Polygon":
        return [[float(p[0]), float(p[1])] for p in coords[0]]
    if gtype == "MultiPolygon":
        return [[float(p[0]), float(p[1])] for p in coords[0][0]]
    return []


def _extract_3d_rings(geometry: dict[str, Any] | None) -> list[list[list[float]]]:
    """Extract all exterior 3D rings ([lon, lat, z]) from Polygon or MultiPolygon GeoJSON."""
    if not isinstance(geometry, dict):
        return []
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if not coords:
        return []
    rings: list[list[list[float]]] = []
    if gtype == "Polygon":
        if coords and coords[0]:
            rings.append([[float(c) for c in pt[:3]] for pt in coords[0] if len(pt) >= 3])
    elif gtype == "MultiPolygon":
        for poly in coords:
            if poly and poly[0]:
                rings.append([[float(c) for c in pt[:3]] for pt in poly[0] if len(pt) >= 3])
    return [r for r in rings if len(r) >= 3]


def _select_height_candidate(
    heights_res: dict[str, Any], *, preferred_gmlid: str | None
) -> dict[str, Any] | None:
    by_gmlid = heights_res.get("by_gmlid") or {}
    if preferred_gmlid and preferred_gmlid in by_gmlid:
        return by_gmlid[preferred_gmlid]
    return heights_res.get("best")


def _select_lod2_building(
    lod2_res: dict[str, Any], *, preferred_gmlid: str | None
) -> dict[str, Any] | None:
    by_gmlid = lod2_res.get("by_gmlid") or {}
    if preferred_gmlid and preferred_gmlid in by_gmlid:
        return by_gmlid[preferred_gmlid]
    return lod2_res.get("best")


def _parse_lod2_feature_collection(
    features: list[dict[str, Any]], *, lat: float, lon: float
) -> dict[str, Any] | None:
    """Group CityGML LoD2 surface features by gmlid and compute 3D roof pitch, area, and azimuth."""
    grouped: dict[str, dict[str, list[list[list[float]]]]] = {}
    for feat in features:
        props = feat.get("properties") or {}
        gmlid = str(props.get("gmlid") or feat.get("id") or "").strip()
        if not gmlid:
            continue
        sclass = props.get("surface_class")
        rings_3d = _extract_3d_rings(feat.get("geometry"))
        if not rings_3d:
            continue
        bucket = grouped.setdefault(gmlid, {"roof": [], "ground": [], "all_z": []})
        if sclass == LOD2_CLASS_ROOF:
            bucket["roof"].extend(rings_3d)
        elif sclass == LOD2_CLASS_GROUND:
            bucket["ground"].extend(rings_3d)
        bucket["all_z"].extend(rings_3d)

    if not grouped:
        return None

    # Collect ground/roof 2D footprints for nearest-neighbour estimation outside Berlin.
    footprints_2d: dict[str, list[list[float]]] = {}
    for gmlid, parts in grouped.items():
        source_rings = parts["ground"] or parts["roof"]
        if source_rings:
            best_ring = max(source_rings, key=lambda r: polygon_area_m2([[p[0], p[1]] for p in r]))
            footprints_2d[gmlid] = [[p[0], p[1]] for p in best_ring]

    by_gmlid: dict[str, dict[str, Any]] = {}
    ranked: list[tuple[int, float, dict[str, Any]]] = []

    for gmlid, parts in grouped.items():
        roof_rings = parts["roof"]
        if not roof_rings:
            continue

        segments: list[RoofSegmentEstimate] = []
        total_flat_from_roof = 0.0
        for r_idx, ring_3d in enumerate(roof_rings):
            analyzed = analyze_3d_roof_polygon(ring_3d)
            if analyzed is None:
                continue
            area_3d, flat_area, pitch_deg, azimuth_deg = analyzed
            if area_3d < 1.0:
                continue
            total_flat_from_roof += flat_area
            seg = RoofSegmentEstimate(
                segment_id=f"lod2_seg_{len(segments) + 1}",
                pitch_deg=pitch_deg,
                azimuth_deg=azimuth_deg if azimuth_deg is not None else 180.0,
                area_m2=area_3d,
            )
            seg.usable_area_m2 = _segment_usable_pv_area_m2(seg)
            segments.append(seg)

        if not segments:
            continue

        # Sort largest roof planes first for cleaner UI display
        segments.sort(key=lambda s: s.area_m2, reverse=True)
        for idx, seg in enumerate(segments):
            seg.segment_id = f"roof_{idx + 1}"

        # Area-weighted pitch:
        # - If pitched slopes (>=3 deg) form the majority (>=50% of roof area), weight across pitched slopes
        #   so small flat dormers/balconies don't distort a gable/hip roof's measured angle.
        # - If flat planes (<3 deg) form >=60% of the roof (e.g. Berlin Altbau flat top + steep mansard edges),
        #   report the flat primary roof pitch while keeping every sloped plane in `segments`.
        total_3d = sum(s.area_m2 for s in segments)
        pitched_segs = [s for s in segments if s.pitch_deg >= 3.0]
        flat_segs = [s for s in segments if s.pitch_deg < 3.0]
        pitched_area = sum(s.area_m2 for s in pitched_segs)
        flat_area_sum = sum(s.area_m2 for s in flat_segs)
        if pitched_segs and pitched_area >= total_3d * 0.50:
            weighted_pitch = round(
                sum(s.pitch_deg * s.area_m2 for s in pitched_segs) / pitched_area, 1
            )
        elif flat_segs and flat_area_sum >= total_3d * 0.60:
            weighted_pitch = round(
                sum(s.pitch_deg * s.area_m2 for s in flat_segs) / flat_area_sum, 1
            )
        else:
            weighted_pitch = round(
                sum(s.pitch_deg * s.area_m2 for s in segments) / total_3d, 1
            )

        # Dominant azimuth: for predominantly flat roofs use South (180 deg) for tilted racking;
        # otherwise prefer the largest PV-usable pitched slope, then largest pitched slope.
        usable_pitched = [s for s in pitched_segs if (s.usable_area_m2 or 0.0) > 0]
        if flat_segs and flat_area_sum >= total_3d * 0.60:
            dominant_azimuth = 180.0
        elif usable_pitched:
            dom_seg = max(usable_pitched, key=lambda s: s.usable_area_m2 or 0.0)
            dominant_azimuth = dom_seg.azimuth_deg
        elif pitched_segs:
            dom_seg = max(pitched_segs, key=lambda s: s.area_m2)
            dominant_azimuth = dom_seg.azimuth_deg
        else:
            dominant_azimuth = 180.0

        # Ground footprint area & 2D polygon
        ground_area = 0.0
        for g_ring in parts["ground"]:
            ground_area += polygon_area_m2([[p[0], p[1]] for p in g_ring])
        flat_footprint = round(ground_area, 2) if ground_area > 1.0 else round(total_flat_from_roof, 2)

        # Building height from min/max z across all 3D surfaces
        zs = [p[2] for ring in parts["all_z"] for p in ring if len(p) >= 3]
        building_height_m = round(max(zs) - min(zs), 2) if len(zs) >= 2 and (max(zs) - min(zs)) > 0.5 else None

        # Check point-in-polygon against ground or roof rings
        contains = any(
            point_in_ring(lon, lat, [[p[0], p[1]] for p in ring])
            for ring in (parts["ground"] or parts["roof"])
        )
        fp_2d = footprints_2d.get(gmlid, [])
        cx, cy = ring_centroid(fp_2d) if fp_2d else (lon, lat)
        dist = math.hypot((cx - lon) * math.cos(math.radians(lat)), cy - lat)

        other_fps = [ring for other_id, ring in footprints_2d.items() if other_id != gmlid]
        nearest_neighbour = compute_nearest_neighbour_distance_m(fp_2d, other_fps) if fp_2d else None

        entry = {
            "gmlid": gmlid,
            "segments": segments,
            "roof_pitch_deg": weighted_pitch,
            "dominant_azimuth_deg": dominant_azimuth,
            "flat_footprint_m2": flat_footprint,
            "footprint_polygon": fp_2d,
            "roof_shape": infer_roof_shape_from_segments(segments),
            "building_height_m": building_height_m,
            "nearest_neighbour_m": nearest_neighbour,
        }
        by_gmlid[gmlid] = entry
        ranked.append((0 if contains else 1, dist, entry))

    if not ranked:
        return None
    ranked.sort(key=lambda item: (item[0], item[1]))
    return {
        "by_gmlid": by_gmlid,
        "best": ranked[0][2],
    }


async def _noop_none() -> None:
    return None
