"""Unit tests for 3D LoD2 roof geometry, Berlin building heights, agent pre-fill, and cross-checks."""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta, timezone

import pytest

from app.agent.session_agent import SiteCheckSessionAgent
from app.checklist.crosscheck import parse_desired_kwp, run_cross_checks
from app.checklist.flags import evaluate_flags
from app.models import (
    AuditChecklist,
    AuditConnectionState,
    AuditDetail,
    AuditSessionState,
    FilledItem,
    PointCheck,
    PropertyMetadata,
    RoofAnalysis,
    RoofSegmentEstimate,
    SolarPotential,
)
from app.services.property_intel import (
    LOD2_CLASS_GROUND,
    LOD2_CLASS_ROOF,
    _parse_lod2_feature_collection,
    _select_lod2_building,
    analyze_3d_roof_polygon,
    compute_nearest_neighbour_distance_m,
    infer_roof_shape_from_segments,
    normalize_german_roof_shape,
    recompute_roof_and_solar_metrics,
)


def _offset_lon_lat(lon: float, lat: float, east_m: float, north_m: float) -> tuple[float, float]:
    d_lat = north_m / 111_132.92
    d_lon = east_m / (111_412.84 * math.cos(math.radians(lat)))
    return lon + d_lon, lat + d_lat


def _make_3d_rect(
    lon0: float,
    lat0: float,
    x0: float,
    y0: float,
    dx: float,
    dy: float,
    z_func,
) -> list[list[float]]:
    corners = [
        (x0, y0),
        (x0 + dx, y0),
        (x0 + dx, y0 + dy),
        (x0, y0 + dy),
        (x0, y0),
    ]
    ring: list[list[float]] = []
    for x, y in corners:
        lon, lat = _offset_lon_lat(lon0, lat0, x, y)
        ring.append([lon, lat, float(z_func(x, y))])
    return ring


def test_analyze_3d_roof_polygon_flat_and_sloped_45_south() -> None:
    lon0, lat0 = 13.30, 52.46

    # 1. Flat 10m x 10m roof at z = 50m -> 100 m^2, 0 deg pitch
    flat_ring = _make_3d_rect(lon0, lat0, 0, 0, 10, 10, lambda x, y: 50.0)
    flat_res = analyze_3d_roof_polygon(flat_ring)
    assert flat_res is not None
    area_3d, flat_area, pitch_deg, azimuth_deg = flat_res
    assert area_3d == pytest.approx(100.0, rel=0.01)
    assert flat_area == pytest.approx(100.0, rel=0.01)
    assert pitch_deg == pytest.approx(0.0, abs=0.1)
    assert azimuth_deg is None

    # 2. South-facing 45 deg roof plane (y=0 eave at z=50, y=10 ridge at z=60)
    # Exact sloped area = 10 * sqrt(10^2 + 10^2) = 141.42 m^2, pitch = 45.0 deg, azimuth = 180.0 (South)
    south_45 = _make_3d_rect(lon0, lat0, 0, 0, 10, 10, lambda x, y: 50.0 + y)
    s_res = analyze_3d_roof_polygon(south_45)
    assert s_res is not None
    s_area_3d, s_flat, s_pitch, s_az = s_res
    assert s_area_3d == pytest.approx(141.42, abs=0.3)
    assert s_flat == pytest.approx(100.0, abs=0.3)
    assert s_pitch == pytest.approx(45.0, abs=0.2)
    assert s_az == pytest.approx(180.0, abs=0.5)

    # 3. East-facing 30 deg slope (x=0 ridge at z=50+10*tan(30), x=10 eave at z=50)
    tan30 = math.tan(math.radians(30.0))
    east_30 = _make_3d_rect(lon0, lat0, 0, 0, 10, 8, lambda x, y: 50.0 + (10.0 - x) * tan30)
    e_res = analyze_3d_roof_polygon(east_30)
    assert e_res is not None
    e_area_3d, _, e_pitch, e_az = e_res
    assert e_area_3d == pytest.approx(80.0 / math.cos(math.radians(30.0)), abs=0.3)
    assert e_pitch == pytest.approx(30.0, abs=0.2)
    assert e_az == pytest.approx(90.0, abs=0.5)


def test_parse_lod2_gable_building_and_neighbour_distance() -> None:
    lon0, lat0 = 13.30, 52.46
    # Gable house: 10m (E-W) x 10m (N-S), ridge at y=5m with 35 deg pitch on South & North halves
    tan35 = math.tan(math.radians(35.0))
    south_plane = _make_3d_rect(lon0, lat0, 0, 0, 10, 5, lambda x, y: 56.0 + y * tan35)
    north_plane = _make_3d_rect(lon0, lat0, 0, 5, 10, 5, lambda x, y: 56.0 + (10.0 - y) * tan35)
    ground_plane = _make_3d_rect(lon0, lat0, 0, 0, 10, 10, lambda x, y: 50.0)

    # Neighbouring building located 4.0m to the East (x=14..22)
    neigh_ground = _make_3d_rect(lon0, lat0, 14, 0, 8, 10, lambda x, y: 50.0)
    neigh_roof = _make_3d_rect(lon0, lat0, 14, 0, 8, 10, lambda x, y: 57.0)

    features = [
        {
            "type": "Feature",
            "id": "DEBE_HOUSE_1",
            "geometry": {"type": "MultiPolygon", "coordinates": [[south_plane]]},
            "properties": {"gmlid": "DEBE_HOUSE_1", "surface_class": LOD2_CLASS_ROOF},
        },
        {
            "type": "Feature",
            "id": "DEBE_HOUSE_1",
            "geometry": {"type": "MultiPolygon", "coordinates": [[north_plane]]},
            "properties": {"gmlid": "DEBE_HOUSE_1", "surface_class": LOD2_CLASS_ROOF},
        },
        {
            "type": "Feature",
            "id": "DEBE_HOUSE_1",
            "geometry": {"type": "MultiPolygon", "coordinates": [[ground_plane]]},
            "properties": {"gmlid": "DEBE_HOUSE_1", "surface_class": LOD2_CLASS_GROUND},
        },
        {
            "type": "Feature",
            "id": "DEBE_NEIGHBOUR_2",
            "geometry": {"type": "MultiPolygon", "coordinates": [[neigh_ground]]},
            "properties": {"gmlid": "DEBE_NEIGHBOUR_2", "surface_class": LOD2_CLASS_GROUND},
        },
        {
            "type": "Feature",
            "id": "DEBE_NEIGHBOUR_2",
            "geometry": {"type": "MultiPolygon", "coordinates": [[neigh_roof]]},
            "properties": {"gmlid": "DEBE_NEIGHBOUR_2", "surface_class": LOD2_CLASS_ROOF},
        },
    ]

    # Query point inside DEBE_HOUSE_1
    q_lon, q_lat = _offset_lon_lat(lon0, lat0, 5.0, 5.0)
    parsed = _parse_lod2_feature_collection(features, lat=q_lat, lon=q_lon)
    assert parsed is not None
    chosen = _select_lod2_building(parsed, preferred_gmlid="DEBE_HOUSE_1")
    assert chosen is not None
    assert chosen["gmlid"] == "DEBE_HOUSE_1"
    assert chosen["roof_pitch_deg"] == pytest.approx(35.0, abs=0.2)
    assert chosen["dominant_azimuth_deg"] == pytest.approx(180.0, abs=0.5)
    assert chosen["roof_shape"] == "gable"
    assert chosen["flat_footprint_m2"] == pytest.approx(100.0, abs=0.5)
    assert chosen["building_height_m"] == pytest.approx(6.0 + 5.0 * tan35, abs=0.15)
    assert chosen["nearest_neighbour_m"] == pytest.approx(4.0, abs=0.2)
    assert len(chosen["segments"]) == 2

    # Check recompute_roof_and_solar_metrics uses 3D segments and excludes steep North face from usable PV
    meta = recompute_roof_and_solar_metrics(
        PropertyMetadata(
            status="ready",
            roof=RoofAnalysis(
                flat_footprint_m2=chosen["flat_footprint_m2"],
                roof_pitch_deg=chosen["roof_pitch_deg"],
                pitch_is_assumed=False,
                dominant_azimuth_deg=chosen["dominant_azimuth_deg"],
                roof_shape=chosen["roof_shape"],
                building_height_m=chosen["building_height_m"],
                nearest_neighbour_m=chosen["nearest_neighbour_m"],
                segments=chosen["segments"],
            ),
            solar=SolarPotential(annual_yield_kwh_per_kwp=1050.0),
            data_sources=["germany_lod2_3d_roof"],
        )
    )
    expected_total_3d = 100.0 / math.cos(math.radians(35.0))
    assert meta.roof.true_roof_area_m2 == pytest.approx(expected_total_3d, abs=0.5)
    # Only south half (~61 m^2 * 0.65 ~= 39.7 m^2) is usable; north 35 deg slope is excluded
    assert meta.roof.usable_pv_area_m2 == pytest.approx((expected_total_3d / 2.0) * 0.65, abs=0.5)
    assert meta.roof.max_panel_count is not None and meta.roof.max_panel_count >= 15
    assert meta.roof.pitch_error_deg == 3.0
    assert meta.roof.roof_area_error_pct == 8.0
    assert meta.roof.pv_capacity_error_pct == 15.0
    assert "3D measured" in (meta.agent_context_summary or "")

    # Verify assumed-pitch fallback reports wider uncertainty margins
    assumed_meta = recompute_roof_and_solar_metrics(
        PropertyMetadata(
            status="ready",
            roof=RoofAnalysis(flat_footprint_m2=100.0),
            data_sources=["berlin_gdi_alkis_wfs"],
        )
    )
    assert assumed_meta.roof.pitch_is_assumed is True
    assert assumed_meta.roof.pitch_error_deg == 15.0
    assert assumed_meta.roof.roof_area_error_pct == 20.0
    assert assumed_meta.roof.pv_capacity_error_pct == 25.0


def test_roof_shape_normalizer_and_neighbour_distance_helper() -> None:
    assert normalize_german_roof_shape("Satteldach") == "gable"
    assert normalize_german_roof_shape("Flat roof") == "flat"
    assert normalize_german_roof_shape("Walmdach") == "hip"
    assert normalize_german_roof_shape("Krüppelwalmdach") == "half_hip"

    segs = [
        RoofSegmentEstimate(segment_id="r1", pitch_deg=12.0, azimuth_deg=10.0, area_m2=80.0),
        RoofSegmentEstimate(segment_id="r2", pitch_deg=12.0, azimuth_deg=100.0, area_m2=120.0),
        RoofSegmentEstimate(segment_id="r3", pitch_deg=12.0, azimuth_deg=190.0, area_m2=80.0),
        RoofSegmentEstimate(segment_id="r4", pitch_deg=12.0, azimuth_deg=280.0, area_m2=120.0),
    ]
    assert infer_roof_shape_from_segments(segs) == "hip"

    lon0, lat0 = 13.40, 52.52
    r1 = [[p[0], p[1]] for p in _make_3d_rect(lon0, lat0, 0, 0, 10, 10, lambda x, y: 0)]
    r2 = [[p[0], p[1]] for p in _make_3d_rect(lon0, lat0, 13.5, 0, 10, 10, lambda x, y: 0)]
    assert compute_nearest_neighbour_distance_m(r1, [r2]) == pytest.approx(3.5, abs=0.2)


def test_agent_prefills_measured_roof_pitch_and_runs_property_crosschecks() -> None:
    assert parse_desired_kwp("15 kWp") == 15.0
    assert parse_desired_kwp("12-15 kW") == 12.0
    assert parse_desired_kwp("8,5 kWp") == 8.5

    measured_meta = recompute_roof_and_solar_metrics(
        PropertyMetadata(
            status="ready",
            roof=RoofAnalysis(
                flat_footprint_m2=60.0,
                roof_pitch_deg=32.5,
                pitch_is_assumed=False,
                dominant_azimuth_deg=185.0,
                roof_shape="gable",
                nearest_neighbour_m=2.8,
            ),
            solar=SolarPotential(annual_yield_kwh_per_kwp=1040.0),
            data_sources=["berlin_gdi_alkis_wfs", "germany_lod2_3d_roof"],
        )
    )
    # 60 / cos(32.5) ~= 71.14 m^2 -> usable ~= 46.24 m^2 -> est_kwp ~= 9.71 kWp
    assert measured_meta.roof.estimated_pv_capacity_kwp is not None
    assert measured_meta.roof.estimated_pv_capacity_kwp < 11.0

    # 1. Verify SessionAgent pre-fills pv_roof_pitch when 3D pitch is measured
    audit = AuditDetail(
        audit_id="aud_lod2_test",
        thread_id="thr_lod2_test",
        address="Clayallee 104, 14195 Berlin",
        homeowner_name="Test Owner",
        homeowner_phone="+4915100001111",
        mode="homeowner",
        property_metadata=measured_meta,
        session=AuditSessionState(
            audit_id="aud_lod2_test",
            thread_id="thr_lod2_test",
            connection=AuditConnectionState(homeowner_phone="+4915100001111"),
        ),
        checklist=AuditChecklist(),
    )
    agent = SiteCheckSessionAgent(use_llm=False, allow_live_tavily=False)
    start_res = asyncio.run(agent.start_session(audit))
    pitch_pc = start_res.updated_points["pv_roof_pitch_installer"]
    assert pitch_pc.verdict == "complete"
    pitch_item = pitch_pc.items["pv_roof_pitch"]
    assert pitch_item.status == "complete"
    assert pitch_item.value == "32.5°"
    assert pitch_item.evidence and pitch_item.evidence[0].type == "derived"

    # 2. Verify cross-checks & flags catch oversized PV request (18 kWp vs ~9.7 kWp) and close neighbour (2.8m vs 10-20m)
    points = {
        "pv_project_basics": PointCheck(
            point_id="pv_project_basics",
            title="Project goals & existing PV",
            verdict="complete",
            items={
                "pv_desired_size": FilledItem(
                    item_id="pv_desired_size",
                    title="Desired PV size",
                    value="18 kWp",
                    display_value="18 kWp",
                    status="complete",
                    confidence=0.9,
                )
            },
        ),
        "hp_outdoor_area": PointCheck(
            point_id="hp_outdoor_area",
            title="Outdoor unit location & neighbour distance",
            verdict="complete",
            items={
                "hp_neighbour_distance": FilledItem(
                    item_id="hp_neighbour_distance",
                    title="Distance to neighbours",
                    value="10-20 m",
                    display_value="10-20 m",
                    status="complete",
                    confidence=0.9,
                )
            },
        ),
    }

    checked = run_cross_checks(points, property_metadata=measured_meta)
    assert checked["pv_project_basics"].verdict == "conflict"
    assert checked["pv_project_basics"].items["pv_desired_size"].status == "conflict"
    assert checked["hp_outdoor_area"].verdict == "conflict"
    assert checked["hp_outdoor_area"].items["hp_neighbour_distance"].status == "conflict"

    flags = evaluate_flags(checked, allow_live_tavily=False, property_metadata=measured_meta)
    flag_ids = {f.flag_id for f in flags}
    assert "flag_pv_size_exceeds_roof" in flag_ids
    assert "flag_neighbour_distance_mismatch" in flag_ids


def test_coordinate_validation_rejects_out_of_range_and_nan() -> None:
    from pydantic import ValidationError

    from app.models import CreateAuditRequest, PatchPropertyRequest, PropertyLookupRequest
    from app.routes.audits import EnrichPropertyRequest

    # Valid Berlin coordinates succeed
    req = PropertyLookupRequest(address="Berlin", latitude=52.52, longitude=13.405)
    assert req.latitude == 52.52 and req.longitude == 13.405

    for model_cls, base in (
        (PropertyLookupRequest, {"address": "Berlin"}),
        (PatchPropertyRequest, {}),
        (EnrichPropertyRequest, {}),
        (CreateAuditRequest, {"homeowner_phone": "+4915100001111", "address": "Berlin"}),
    ):
        for bad_kwargs in (
            {"latitude": 91.0},
            {"latitude": -91.0},
            {"longitude": 181.0},
            {"longitude": -181.0},
            {"latitude": float("nan")},
            {"longitude": float("inf")},
        ):
            with pytest.raises(ValidationError):
                model_cls(**base, **bad_kwargs)


def test_google_solar_uses_header_key_and_sanitizes_upstream_errors() -> None:
    import asyncio
    import httpx

    from app.services.property_intel import LivePropertyIntelService, _sanitize_upstream_error

    secret_key = "AIzaSyFAKEKEY1234567890ABCDEFGHIJK"
    captured_requests: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(404, json={"error": {"message": "Not found"}}, request=request)

    svc = LivePropertyIntelService(google_solar_api_key=secret_key)

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            with pytest.raises(httpx.HTTPStatusError) as exc_info:
                await svc._fetch_google_solar(client, 52.52, 13.405)
            sanitized = _sanitize_upstream_error(exc_info.value)
            assert secret_key not in sanitized
            assert "key=" not in sanitized
            assert "404" in sanitized
            assert "solar.googleapis.com" in sanitized

    asyncio.run(_run())

    assert len(captured_requests) == 1
    req = captured_requests[0]
    assert req.headers.get("x-goog-api-key") == secret_key
    assert "key=" not in str(req.url)
    assert secret_key not in str(req.url)

    # Generic exceptions containing leaked URL query params or AIza keys are also redacted
    leaked = RuntimeError(
        f"Failed GET https://solar.googleapis.com/v1/x?key={secret_key}&token=supersecret"
    )
    cleaned = _sanitize_upstream_error(leaked)
    assert secret_key not in cleaned
    assert "supersecret" not in cleaned
    assert "[REDACTED]" in cleaned
