"""Contract & end-to-end verification tests for every API endpoint used by the frontends.

Verifies two things:
1. Static alignment: every `/api/v1/...` and `/ws/...` endpoint referenced by
   `backoffice-frontend` and `clientchat-frontend` matches a real registered FastAPI route.
2. Runtime behavior (with `auth_required=True`): every used REST, WebSocket, and SSE
   endpoint accepts the exact headers, query parameters, and request payloads sent by the
   frontends, enforces authentication, handles error cases, and returns all response fields
   expected by the frontend TypeScript contracts.
"""

from __future__ import annotations

import io
import json
import re
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from PIL import Image

from app.agent.interface import AgentResult, FinalizeResult
from app.config import Settings
from app.main import create_app
from app.models import (
    AuditDetail,
    ChatMessage,
    FilledItem,
    Flag,
    GeoLocation,
    MessageSender,
    PointCheck,
    PropertyMetadata,
    RoofAnalysis,
    RoofSegmentEstimate,
    SatelliteImagery,
    SolarPotential,
    utc_now,
)
from app.services.property_intel import ImageryFetchResult, PropertyEnrichmentResult
from app.services.scene3d import Scene3DService
from app.services.vonage_verify import VerifyExpiredError, VerifyInvalidCodeError

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKOFFICE_SRC = REPO_ROOT / "backoffice-frontend" / "src"
CLIENTCHAT_SRC = REPO_ROOT / "clientchat-frontend" / "src"

# Active frontend files that directly invoke backend HTTP/WS/SSE endpoints.
FRONTEND_API_FILES = [
    BACKOFFICE_SRC / "api" / "authClient.ts",
    BACKOFFICE_SRC / "api" / "live" / "livePlatformClient.ts",
    BACKOFFICE_SRC / "api" / "scenes3dClient.ts",
    BACKOFFICE_SRC / "api" / "telemetryClient.ts",
    BACKOFFICE_SRC / "office" / "v2" / "components" / "project-detail" / "SolarPropertyCard.tsx",
    CLIENTCHAT_SRC / "api" / "live" / "liveMessagingClient.ts",
    CLIENTCHAT_SRC / "messaging" / "useMessagingSession.ts",
]


# ---------------------------------------------------------------------------
# Deterministic Stubs (no external network, LLM, or Vonage calls)
# ---------------------------------------------------------------------------


def _make_png_bytes(width: int = 320, height: int = 240) -> bytes:
    img = Image.new("RGB", (width, height), color=(24, 130, 196))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class StubVerifyProvider:
    """In-memory Vonage Verify v2 stand-in."""

    def __init__(self, expected_code: str = "654321") -> None:
        self.expected_code = expected_code
        self._active: dict[str, str] = {}
        self._seq = 0

    async def start_verification(self, phone_e164: str) -> str:
        self._seq += 1
        req_id = f"stub_req_{self._seq}"
        self._active[req_id] = phone_e164
        return req_id

    async def check_verification(self, request_id: str, code: str) -> bool:
        if request_id not in self._active:
            raise VerifyExpiredError("Verification expired.")
        if code != self.expected_code:
            raise VerifyInvalidCodeError("Incorrect verification code.")
        del self._active[request_id]
        return True

    async def cancel_verification(self, request_id: str) -> None:
        self._active.pop(request_id, None)


class StubSessionAgent:
    """Deterministic SessionAgent exercising checklist, follow-up, and finalize hooks."""

    use_llm = False
    allow_live_tavily = False

    def __init__(self) -> None:
        self._sender = MessageSender(role="agent", name="SiteCheck Assistant")

    def _msg(self, audit: AuditDetail, text: str, point_id: str | None = None) -> ChatMessage:
        return ChatMessage(
            message_id=f"msg_agent_{uuid4().hex[:10]}",
            thread_id=audit.thread_id,
            audit_id=audit.audit_id,
            sender=self._sender,
            text=text,
            point_id=point_id,
            delivery_status="delivered",
            created_at=utc_now(),
        )

    async def start_session(self, audit: AuditDetail) -> AgentResult:
        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    f"Hi! Let's start the site check for {audit.address}. Please photograph your meter cabinet.",
                    point_id="pv_meter_cabinet",
                )
            ],
            updated_points={
                "pv_meter_cabinet": PointCheck(
                    point_id="pv_meter_cabinet",
                    title="Meter cabinet",
                    verdict="needs_more",
                    missing=["Clear photo of open meter cabinet"],
                    items={
                        "pv_meter_cabinet_photo": FilledItem(
                            item_id="pv_meter_cabinet_photo",
                            title="Meter cabinet photo",
                            status="needs_more",
                        )
                    },
                )
            },
            agent_state="awaiting_homeowner",
            status_detail="Waiting for meter cabinet photo.",
            audit_status="in_progress",
            current_point_id="pv_meter_cabinet",
            current_point_title="Meter cabinet",
            step_index=1,
            total_steps=1,
            attempts_on_current_point=0,
        )

    async def handle_homeowner_message(
        self,
        audit: AuditDetail,
        message: ChatMessage,
        media_paths: list[Path],
    ) -> AgentResult:
        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    "Thanks for the update! Everything looks good—submitting for installer review.",
                    point_id="pv_meter_cabinet",
                )
            ],
            updated_points={
                "pv_meter_cabinet": PointCheck(
                    point_id="pv_meter_cabinet",
                    title="Meter cabinet",
                    verdict="complete",
                    attempts=1,
                    items={
                        "pv_meter_cabinet_photo": FilledItem(
                            item_id="pv_meter_cabinet_photo",
                            title="Meter cabinet photo",
                            value=[p.name for p in media_paths] or ["confirmed"],
                            display_value="Meter cabinet verified",
                            confidence=0.95,
                            status="complete",
                            source="ai",
                        )
                    },
                )
            },
            agent_state="ready_for_review",
            status_detail="Checklist complete.",
            audit_status="submitted",
            step_index=1,
            total_steps=1,
            attempts_on_current_point=1,
        )

    async def handle_request_more(
        self,
        audit: AuditDetail,
        point_ids: list[str],
        note: str | None = None,
    ) -> AgentResult:
        return AgentResult(
            outbound_messages=[
                self._msg(
                    audit,
                    f"Could you provide more detail for {', '.join(point_ids)}? {note or ''}".strip(),
                    point_id=point_ids[0] if point_ids else None,
                )
            ],
            agent_state="awaiting_followup",
            status_detail=f"Follow-up requested: {', '.join(point_ids)}",
            audit_status="more_requested",
            current_point_id=point_ids[0] if point_ids else None,
        )

    async def finalize(self, audit: AuditDetail) -> FinalizeResult:
        return FinalizeResult(
            flags=[
                Flag(
                    flag_id="flag_panel_age",
                    level="medium",
                    text="Verify main breaker rating on site.",
                    item_ids=["pv_meter_cabinet_photo"],
                    needs_site_visit=False,
                )
            ]
        )


class StubPropertyService:
    """Deterministic PropertyIntelProvider returning valid roof/solar/imagery metadata."""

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
        pitch = roof_pitch_deg if roof_pitch_deg is not None else 35.0
        footprint = flat_footprint_m2 if flat_footprint_m2 is not None else 92.0
        imagery_meta = (
            SatelliteImagery(
                provider="berlin_gdi_truedop_2024",
                license="dl-de/zero-2-0",
                resolution_cm=20.0,
                bbox=[13.254, 52.451, 13.256, 52.453],
            )
            if fetch_imagery
            else None
        )
        meta = PropertyMetadata(
            status="ready",
            location=GeoLocation(
                latitude=latitude if latitude is not None else 52.4521,
                longitude=longitude if longitude is not None else 13.2554,
                formatted_address=address,
                geocoder_source="stub",
            ),
            roof=RoofAnalysis(
                flat_footprint_m2=footprint,
                roof_pitch_deg=pitch,
                pitch_is_assumed=False,
                pitch_error_deg=3.0,
                true_roof_area_m2=112.3,
                roof_area_error_pct=8.0,
                usable_pv_area_m2=61.8,
                estimated_pv_capacity_kwp=11.4,
                pv_capacity_error_pct=15.0,
                dominant_azimuth_deg=180.0,
                roof_shape="gable",
                max_panel_count=26,
                segments=[
                    RoofSegmentEstimate(
                        segment_id="seg_south",
                        pitch_deg=pitch,
                        azimuth_deg=180.0,
                        area_m2=56.0,
                        usable_area_m2=35.0,
                    )
                ],
            ),
            solar=SolarPotential(
                annual_yield_kwh_per_kwp=980.0,
                estimated_annual_generation_kwh=11172.0,
                optimal_tilt_deg=35.0,
                optimal_azimuth_deg=180.0,
                radiation_db="PVGIS-SARAH3",
            ),
            imagery=imagery_meta,
            data_sources=["germany_lod2_3d_roof", "eu_jrc_pvgis_v5_3"],
            enriched_at=utc_now(),
        )
        imagery_fetch = (
            ImageryFetchResult(
                image_bytes=_make_png_bytes(160, 160),
                mime_type="image/png",
                filename="berlin_truedop.png",
                imagery=imagery_meta,
            )
            if imagery_meta is not None
            else None
        )
        return PropertyEnrichmentResult(metadata=meta, imagery_fetch=imagery_fetch)


def _clear_gcp_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force local_demo mode so endpoint tests never hit live GCS or dispatch Cloud Run GPU jobs."""
    for var in (
        "GCP_PROJECT_ID",
        "GCP_REGION",
        "GCP_3DGS_RAW_BUCKET",
        "GCP_3DGS_SCENES_BUCKET",
        "GCP_3DGS_JOB_NAME",
        "GCP_3DGS_SIGNING_SA",
        "GCP_3DGS_WEBHOOK_URL",
        "GCP_3DGS_WEBHOOK_SECRET",
    ):
        monkeypatch.setenv(var, "")


def _build_app(tmp_path: Path, *, auth_required: bool = True):
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "app.db",
        media_dir=tmp_path / "media",
        auto_enrich_property=False,
        auth_required=auth_required,
        auth_otp_cooldown_seconds=0,
        auth_otp_max_per_window=20,
        backoffice_allowed_phones=("+4915123456789",),
    )
    return create_app(
        settings=settings,
        agent=StubSessionAgent(),
        property_service=StubPropertyService(),
        verify_service=StubVerifyProvider(expected_code="654321"),
    )


def _login_backoffice(client: TestClient, phone: str = "+4915123456789") -> tuple[str, dict[str, Any]]:
    start_res = client.post("/api/v1/auth/otp/start", json={"phone_number": phone})
    assert start_res.status_code == 200, start_res.text
    challenge_id = start_res.json()["challenge_id"]

    verify_res = client.post(
        "/api/v1/auth/otp/verify",
        json={"challenge_id": challenge_id, "phone_number": phone, "code": "654321"},
    )
    assert verify_res.status_code == 200, verify_res.text
    session = verify_res.json()
    return session["access_token"], session


def _normalize_frontend_path(raw: str) -> str:
    """Strip query string and replace JS template interpolations with `{param}`."""
    path = raw.split("?", 1)[0]
    path = re.sub(r"\$\{[^}]+\}", "{param}", path)
    # Strip trailing truncated conditional template interpolation like `/messages${qs`
    path = re.sub(r"\$\{.*$", "", path)
    # Strip trailing non-path punctuation
    path = path.rstrip("`'\"),; ")
    # Collapse duplicate slashes if any
    path = re.sub(r"//+", "/", path)
    # Collapse trailing param-only query suffix like `/api/v1/audits{param}`
    path = re.sub(r"(?<=[^/])\{param\}$", "", path)
    return path


def _iter_fastapi_routes(routes: list[Any], prefix: str = "") -> list[tuple[Any, str]]:
    """Recursively flatten APIRoute/APIWebSocketRoute across FastAPI `_IncludedRouter` wrappers."""
    collected: list[tuple[Any, str]] = []
    for route in routes:
        orig_router = getattr(route, "original_router", None)
        if orig_router is not None:
            inc_ctx = getattr(route, "include_context", None)
            inc_prefix = getattr(inc_ctx, "prefix", "") if inc_ctx is not None else ""
            collected.extend(_iter_fastapi_routes(orig_router.routes, prefix + inc_prefix))
        elif hasattr(route, "routes") and not isinstance(route, (APIRoute, APIWebSocketRoute)):
            collected.extend(_iter_fastapi_routes(route.routes, prefix))
        elif isinstance(route, (APIRoute, APIWebSocketRoute)):
            collected.append((route, f"{prefix}{route.path}"))
    return collected


def _route_regex(fastapi_path: str) -> re.Pattern[str]:
    escaped = re.escape(fastapi_path)
    # Convert FastAPI `{name:path}` and `{name}` to wildcards matching `{param}` or literals
    pattern = re.sub(r"\\\{[^}]+\\:path\\\}", ".+", escaped)
    pattern = re.sub(r"\\\{[^}]+\\\}", "[^/]+", pattern)
    return re.compile(f"^{pattern}$")


# ---------------------------------------------------------------------------
# 1. Static Frontend <-> Backend Route Alignment Test
# ---------------------------------------------------------------------------


def test_frontend_used_routes_all_exist_on_backend(tmp_path: Path) -> None:
    """Every `/api/v1/...` and `/ws/...` URL referenced in frontend API clients must match a real route."""
    app = _build_app(tmp_path)

    http_patterns: list[tuple[str, re.Pattern[str]]] = []
    ws_patterns: list[tuple[str, re.Pattern[str]]] = []
    for route, full_path in _iter_fastapi_routes(app.routes):
        if isinstance(route, APIRoute):
            http_patterns.append((full_path, _route_regex(full_path)))
        elif isinstance(route, APIWebSocketRoute):
            ws_patterns.append((full_path, _route_regex(full_path)))

    # Regex matching literal or template URLs starting with /api/v1/ or /ws/
    url_re = re.compile(r"['\"`]((?:/api/v1|/ws)/[^'\"`\s]+)['\"`]")
    # Also handle `${API_BASE}/api/v1/...` or `${this.apiBase}/api/v1/...`
    tpl_re = re.compile(r"\$\{[^}]+\}((?:/api/v1|/ws)/[^'\"`\s]+)")

    discovered: set[tuple[str, str]] = set()
    for file_path in FRONTEND_API_FILES:
        assert file_path.exists(), f"Expected frontend API client file missing: {file_path}"
        text = file_path.read_text(encoding="utf-8")
        # Ignore comment lines so docstrings mentioning wildcards like `/api/v1/audits/*` are skipped
        code_lines = [
            line
            for line in text.splitlines()
            if not line.lstrip().startswith(("*", "//", "/*"))
        ]
        code = "\n".join(code_lines)

        for match in list(url_re.finditer(code)) + list(tpl_re.finditer(code)):
            raw = match.group(1)
            # Skip prefix checks like `rawUrl.startsWith('/api/v1/scenes3d/')`
            if raw.endswith("/"):
                continue
            normalized = _normalize_frontend_path(raw)
            discovered.add((file_path.name, normalized))

    assert len(discovered) >= 20, f"Unexpectedly few frontend endpoints discovered: {discovered}"

    unmatched: list[tuple[str, str]] = []
    for fname, path in sorted(discovered):
        patterns = ws_patterns if path.startswith("/ws/") else http_patterns
        if not any(regex.match(path) for _, regex in patterns):
            unmatched.append((fname, path))

    assert not unmatched, f"Frontend references routes missing on backend: {unmatched}"


# ---------------------------------------------------------------------------
# 2. Health & Auth Endpoints (authClient.ts)
# ---------------------------------------------------------------------------


def test_health_and_auth_endpoints_lifecycle(tmp_path: Path) -> None:
    app = _build_app(tmp_path, auth_required=True)
    with TestClient(app) as client:
        # GET /health (public)
        health = client.get("/health")
        assert health.status_code == 200
        h_body = health.json()
        assert h_body["ok"] is True
        assert h_body["service"] == "remote-site-check"

        # GET /api/v1/auth/me without token -> 401
        assert client.get("/api/v1/auth/me").status_code == 401

        # POST /api/v1/auth/otp/start (authClient.ts:startOtpLogin)
        start = client.post("/api/v1/auth/otp/start", json={"phone_number": "+4915123456789"})
        assert start.status_code == 200, start.text
        start_data = start.json()
        for key in (
            "challenge_id",
            "phone_number",
            "channel",
            "code_length",
            "expires_in_seconds",
            "resend_after_seconds",
        ):
            assert key in start_data, f"Missing {key} in /auth/otp/start response"
        assert start_data["phone_number"] == "+4915123456789"

        # Wrong OTP code -> 401
        bad_verify = client.post(
            "/api/v1/auth/otp/verify",
            json={
                "challenge_id": start_data["challenge_id"],
                "phone_number": "+4915123456789",
                "code": "000000",
            },
        )
        assert bad_verify.status_code == 401

        # POST /api/v1/auth/otp/verify (authClient.ts:verifyOtpLogin)
        verify = client.post(
            "/api/v1/auth/otp/verify",
            json={
                "challenge_id": start_data["challenge_id"],
                "phone_number": "+4915123456789",
                "code": "654321",
            },
        )
        assert verify.status_code == 200, verify.text
        sess = verify.json()
        assert sess["token_type"] == "bearer"
        assert sess["access_token"]
        assert sess["is_new_account"] is True
        assert sess["expires_at"]
        assert sess["user"]["phone_number"] == "+4915123456789"
        assert sess["user"]["user_id"]

        headers = {"Authorization": f"Bearer {sess['access_token']}"}

        # GET /api/v1/auth/me (authClient.ts:fetchCurrentUser)
        me = client.get("/api/v1/auth/me", headers=headers)
        assert me.status_code == 200, me.text
        me_data = me.json()
        assert me_data["user"]["user_id"] == sess["user"]["user_id"]
        assert me_data["expires_at"]

        # POST /api/v1/auth/logout (authClient.ts:logoutSession)
        logout = client.post("/api/v1/auth/logout", headers=headers)
        assert logout.status_code == 200
        assert logout.json()["ok"] is True

        # Revoked token is immediately rejected
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


# ---------------------------------------------------------------------------
# 3. Authentication Enforcement Across All Protected Used Endpoints
# ---------------------------------------------------------------------------


def test_protected_used_endpoints_reject_unauthenticated_requests(tmp_path: Path) -> None:
    app = _build_app(tmp_path, auth_required=True)
    with TestClient(app) as client:
        protected_calls = [
            ("GET", "/api/v1/audits", None),
            ("POST", "/api/v1/audits", {"homeowner_phone": "+4915771986174", "address": "Teststr. 1"}),
            ("GET", "/api/v1/audits/aud_missing", None),
            ("GET", "/api/v1/audits/aud_missing/export", None),
            ("GET", "/api/v1/export-api/keys", None),
            ("POST", "/api/v1/export-api/keys", {"service_name": "CRM"}),
            ("POST", "/api/v1/export-api/keys/skey_missing/rotate", None),
            ("DELETE", "/api/v1/export-api/keys/skey_missing", None),
            ("GET", "/api/v1/public/audits/aud_missing/export", None),
            ("GET", "/api/v1/audits/aud_missing/state", None),
            ("PATCH", "/api/v1/audits/aud_missing", {"installer_note": "hi"}),
            ("PATCH", "/api/v1/audits/aud_missing/items/item_1", {"display_value": "x"}),
            ("POST", "/api/v1/audits/aud_missing/flags/flag_1/dismiss", None),
            ("POST", "/api/v1/audits/aud_missing/items/item_1/photo", {"media_id": "med_1"}),
            ("POST", "/api/v1/audits/aud_missing/request-more", {"by": "op", "point_ids": ["p1"]}),
            ("POST", "/api/v1/audits/aud_missing/messages", {"by": "op", "text": "hi"}),
            ("POST", "/api/v1/audits/aud_missing/nudge", {"by": "op"}),
            ("POST", "/api/v1/audits/aud_missing/decision", {"by": "op", "choice": "approve"}),
            ("POST", "/api/v1/audits/aud_missing/decision/revert", None),
            ("POST", "/api/v1/audits/aud_missing/property/enrich", {"fetch_imagery": True}),
            ("GET", "/api/v1/messaging/online-phones", None),
            ("GET", "/api/v1/scenes3d/config", None),
            ("GET", "/api/v1/audits/aud_missing/scenes3d", None),
            (
                "POST",
                "/api/v1/audits/aud_missing/scenes3d/upload-url",
                {"zone_name": "Utility", "filename": "walk.mp4", "content_type": "video/mp4", "preset": "fast"},
            ),
            ("POST", "/api/v1/scenes3d/jobs/job_1/start", None),
            ("GET", "/api/v1/scenes3d/jobs/job_1", None),
            ("GET", "/api/v1/scenes3d/jobs/job_1/progress", None),
            ("GET", "/api/v1/scenes3d/jobs/job_1/events", None),
            ("GET", "/api/v1/scenes3d/jobs/job_1/asset/scene.spz", None),
            ("GET", "/api/v1/telemetry/overview", None),
            ("GET", "/api/v1/telemetry/fleet", None),
            ("POST", "/api/v1/telemetry/backfill", None),
            ("POST", "/api/v1/telemetry/flush", None),
            ("GET", "/api/v1/eval/latest", None),
        ]

        for method, path, payload in protected_calls:
            res = client.request(method, path, json=payload)
            assert res.status_code == 401, f"{method} {path} expected 401 without auth, got {res.status_code}"

        # /ws/platform without token must return UNAUTHORIZED frame and close 4401
        with client.websocket_connect("/ws/platform") as ws:
            frame = ws.receive_json()
            assert frame["type"] == "error"
            assert frame["payload"]["code"] == "UNAUTHORIZED"


# ---------------------------------------------------------------------------
# 4. Client Chat Endpoints: Register, WS, Threads, Media, Homeowner Demo Audit
# ---------------------------------------------------------------------------


def test_clientchat_messaging_media_and_homeowner_audit_endpoints(tmp_path: Path) -> None:
    app = _build_app(tmp_path, auth_required=True)
    with TestClient(app) as client:
        # POST /api/v1/messaging/register (liveMessagingClient.ts:register)
        bad_reg = client.post("/api/v1/messaging/register", json={"phone_number": "12"})
        assert bad_reg.status_code == 422

        reg_res = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+49 157 7198 6174", "display_name": "Vlad Test"},
        )
        assert reg_res.status_code == 200, reg_res.text
        reg = reg_res.json()
        assert reg["phone_number"] == "+4915771986174"
        assert reg["display_name"] == "Vlad Test"
        assert reg["homeowner_id"]
        assert reg["session_token"]
        assert reg["ws_url"].startswith("/ws/messaging?")
        assert isinstance(reg["threads"], list)

        # Invalid WS token -> UNAUTHORIZED error frame
        with client.websocket_connect(
            f"/ws/messaging?phone={reg['phone_number']}&token=wrong_token"
        ) as bad_ws:
            err = bad_ws.receive_json()
            assert err["type"] == "error"
            assert err["payload"]["code"] == "UNAUTHORIZED"

        # POST /api/v1/audits using X-Homeowner-Token (useMessagingSession.ts:triggerDemoAudit)
        demo_payload = {
            "homeowner_phone": reg["phone_number"],
            "homeowner_name": reg["display_name"],
            "address": "Birkenweg 14, 14195 Berlin",
            "checklist_template_id": "reonic_pv_hp_v1",
            "mode": "homeowner",
            "installer_name": "Sonne & Wärme Berlin GmbH",
            "enrich_property": False,
        }
        # Wrong homeowner token rejected
        assert (
            client.post(
                "/api/v1/audits",
                headers={"X-Homeowner-Token": "invalid"},
                json=demo_payload,
            ).status_code
            == 401
        )

        # Valid WS session + live incoming audit notification + media upload + message flow
        with client.websocket_connect(reg["ws_url"]) as ws:
            connected = ws.receive_json()
            assert connected["type"] == "session.connected"
            assert connected["payload"]["phone_number"] == "+4915771986174"
            assert connected["payload"]["server_time"]

            # ping -> pong
            ws.send_json({"id": "evt_ping_1", "type": "ping", "ts": utc_now().isoformat(), "payload": {}})
            pong = ws.receive_json()
            assert pong["type"] == "pong"
            assert "server_time" in pong["payload"]

            # Trigger demo audit from homeowner client
            create_res = client.post(
                "/api/v1/audits",
                headers={"X-Homeowner-Token": reg["session_token"]},
                json=demo_payload,
            )
            assert create_res.status_code == 201, create_res.text
            created = create_res.json()
            thread_id = created["thread_id"]
            audit_id = created["audit_id"]
            assert created["status"] == "in_progress"
            assert len(created["messages"]) == 1

            # Receive incoming audit notification + opening agent message over WS
            notif = ws.receive_json()
            assert notif["type"] == "notification.incoming_audit"
            assert notif["payload"]["thread"]["thread_id"] == thread_id

            opening_ws = ws.receive_json()
            assert opening_ws["type"] == "message.received"
            opening_msg_id = opening_ws["payload"]["message"]["message_id"]

            # GET /api/v1/messaging/threads/{thread_id}/messages (liveMessagingClient.ts:getMessages)
            msgs_res = client.get(
                f"/api/v1/messaging/threads/{thread_id}/messages",
                params={"limit": 50},
            )
            assert msgs_res.status_code == 200, msgs_res.text
            msgs_body = msgs_res.json()
            assert len(msgs_body["messages"]) == 1
            assert msgs_body["messages"][0]["thread_id"] == thread_id
            assert msgs_body["has_more"] is False

            # Unknown thread -> 404
            assert client.get("/api/v1/messaging/threads/thr_unknown/messages").status_code == 404

            # POST /api/v1/media/upload (liveMessagingClient.ts:uploadMedia)
            png = _make_png_bytes(640, 480)
            up_res = client.post(
                "/api/v1/media/upload",
                data={"thread_id": thread_id},
                files={"file": ("meter.png", png, "image/png")},
            )
            assert up_res.status_code == 200, up_res.text
            media = up_res.json()
            assert media["media_id"].startswith("med_")
            assert media["kind"] == "image"
            assert media["width"] == 640
            assert media["height"] == 480
            assert media["url"] == f"/api/v1/media/{media['media_id']}"
            assert media["thumbnail_url"] == f"/api/v1/media/{media['media_id']}/thumbnail"

            # Empty upload -> 400
            empty_up = client.post(
                "/api/v1/media/upload",
                files={"file": ("empty.png", b"", "image/png")},
            )
            assert empty_up.status_code == 400

            # GET /api/v1/media/{media_id} & /thumbnail (used by both frontends)
            raw_res = client.get(media["url"])
            assert raw_res.status_code == 200
            assert raw_res.content == png
            assert "etag" in {k.lower() for k in raw_res.headers}

            thumb_res = client.get(media["thumbnail_url"])
            assert thumb_res.status_code == 200
            assert len(thumb_res.content) > 0

            assert client.get("/api/v1/media/med_does_not_exist").status_code == 404

            # Mark read + typing.update + message.send with photo attachment over WS
            ws.send_json(
                {
                    "id": "evt_read_1",
                    "type": "message.read",
                    "ts": utc_now().isoformat(),
                    "payload": {"thread_id": thread_id, "last_read_message_id": opening_msg_id},
                }
            )
            ws.send_json(
                {
                    "id": "evt_type_1",
                    "type": "typing.update",
                    "ts": utc_now().isoformat(),
                    "payload": {"thread_id": thread_id, "is_typing": True},
                }
            )
            ws.send_json(
                {
                    "id": "evt_send_1",
                    "type": "message.send",
                    "ts": utc_now().isoformat(),
                    "payload": {
                        "client_msg_id": "tmp_client_1",
                        "thread_id": thread_id,
                        "text": "Here is my meter cabinet photo",
                        "attachments": [{"media_id": media["media_id"], "caption": "Cabinet"}],
                    },
                }
            )

            seen_types: set[str] = set()
            for _ in range(8):
                frame = ws.receive_json()
                seen_types.add(frame["type"])
                if {"message.ack", "message.received", "thread.updated"}.issubset(seen_types):
                    break

            assert "message.ack" in seen_types
            assert "message.received" in seen_types
            assert "thread.updated" in seen_types

            # Confirm audit progressed to submitted with new messages and finalize flag
            token, _ = _login_backoffice(client)
            auth_headers = {"Authorization": f"Bearer {token}"}
            detail = client.get(
                f"/api/v1/audits/{audit_id}",
                headers=auth_headers,
            ).json()
            assert detail["status"] == "submitted"
            assert len(detail["messages"]) >= 3
            assert any(f["flag_id"] == "flag_panel_age" for f in detail["flags"])

            # POST /api/v1/audits/{audit_id}/flags/{flag_id}/dismiss (livePlatformClient.ts:dismissFlag)
            dismiss_res = client.post(
                f"/api/v1/audits/{audit_id}/flags/flag_panel_age/dismiss",
                headers=auth_headers,
            )
            assert dismiss_res.status_code == 200, dismiss_res.text
            assert all(f["flag_id"] != "flag_panel_age" for f in dismiss_res.json()["flags"])


# ---------------------------------------------------------------------------
# 5. Backoffice Audit Platform Endpoints & /ws/platform (livePlatformClient.ts)
# ---------------------------------------------------------------------------


def test_backoffice_audits_full_lifecycle_and_platform_ws(tmp_path: Path) -> None:
    app = _build_app(tmp_path, auth_required=True)
    with TestClient(app) as client:
        token, _ = _login_backoffice(client)
        auth_headers = {"Authorization": f"Bearer {token}"}

        # Connect a homeowner so /messaging/online-phones returns a live phone
        reg = client.post(
            "/api/v1/messaging/register",
            json={"phone_number": "+491701234567", "display_name": "Fam. Becker"},
        ).json()

        with (
            client.websocket_connect(reg["ws_url"]) as ho_ws,
            client.websocket_connect(f"/ws/platform?token={token}") as plat_ws,
        ):
            assert ho_ws.receive_json()["type"] == "session.connected"
            plat_ws.send_json({"type": "ping"})
            assert plat_ws.receive_json()["type"] == "pong"

            # GET /api/v1/messaging/online-phones (livePlatformClient.ts:listOnlinePhones)
            online_res = client.get("/api/v1/messaging/online-phones", headers=auth_headers)
            assert online_res.status_code == 200, online_res.text
            phones = online_res.json()["phones"]
            assert any(p["phone_number"] == "+491701234567" for p in phones)

            # POST /api/v1/audits (livePlatformClient.ts:createAudit)
            create_res = client.post(
                "/api/v1/audits",
                headers=auth_headers,
                json={
                    "homeowner_phone": "+491701234567",
                    "homeowner_name": "Fam. Becker",
                    "address": "Onkel-Tom-Straße 60, 14169 Berlin",
                    "mode": "homeowner",
                    "installer_name": "Reonic Installer",
                    "initial_note": "Check meter cabinet space",
                    "enrich_property": False,
                },
            )
            assert create_res.status_code == 201, create_res.text
            audit = create_res.json()
            audit_id = audit["audit_id"]
            assert audit["address"] == "Onkel-Tom-Straße 60, 14169 Berlin"
            assert audit["installer_note"] == "Check meter cabinet space"
            assert audit["status"] == "in_progress"

            # Verify platform WS received audit.created
            created_evt = plat_ws.receive_json()
            assert created_evt["type"] == "audit.created"
            assert created_evt["payload"]["audit"]["audit_id"] == audit_id

            # Drain homeowner incoming audit frames
            assert ho_ws.receive_json()["type"] == "notification.incoming_audit"
            assert ho_ws.receive_json()["type"] == "message.received"

            # GET /api/v1/audits?status=all&sort=updated_desc&search=... (livePlatformClient.ts:listAudits)
            list_res = client.get(
                "/api/v1/audits",
                params={"status": "all", "sort": "updated_desc", "search": "Onkel-Tom"},
                headers=auth_headers,
            )
            assert list_res.status_code == 200, list_res.text
            list_body = list_res.json()
            assert list_body["total"] == 1
            assert list_body["items"][0]["audit_id"] == audit_id
            assert isinstance(list_body["counts_by_status"], dict)

            # GET /api/v1/audits/{audit_id} (livePlatformClient.ts:getAudit)
            get_res = client.get(f"/api/v1/audits/{audit_id}", headers=auth_headers)
            assert get_res.status_code == 200
            assert get_res.json()["audit_id"] == audit_id
            assert client.get("/api/v1/audits/aud_nope", headers=auth_headers).status_code == 404

            # GET /api/v1/audits/{audit_id}/state (livePlatformClient.ts:getAuditState)
            state_res = client.get(f"/api/v1/audits/{audit_id}/state", headers=auth_headers)
            assert state_res.status_code == 200
            state_body = state_res.json()
            assert state_body["audit_id"] == audit_id
            assert state_body["connection"]["homeowner_online"] is True
            assert "checklist_summary" in state_body

            # PATCH /api/v1/audits/{audit_id} (livePlatformClient.ts:updateAudit)
            pause_res = client.patch(
                f"/api/v1/audits/{audit_id}",
                headers=auth_headers,
                json={"installer_note": "Updated note", "agent_paused": True},
            )
            assert pause_res.status_code == 200, pause_res.text
            assert pause_res.json()["installer_note"] == "Updated note"
            assert pause_res.json()["session"]["agent"]["state"] == "paused"

            resume_res = client.patch(
                f"/api/v1/audits/{audit_id}",
                headers=auth_headers,
                json={"agent_paused": False},
            )
            assert resume_res.status_code == 200
            assert resume_res.json()["session"]["agent"]["state"] == "awaiting_homeowner"

            # PATCH /api/v1/audits/{audit_id}/items/{item_id} (livePlatformClient.ts:patchItem)
            patch_item_res = client.patch(
                f"/api/v1/audits/{audit_id}/items/pv_meter_cabinet_photo",
                headers=auth_headers,
                json={
                    "value": ["confirmed"],
                    "display_value": "Verified manually",
                    "status": "complete",
                    "note": "Confirmed via call",
                },
            )
            assert patch_item_res.status_code == 200, patch_item_res.text
            patched_item = patch_item_res.json()["checklist"]["points"]["pv_meter_cabinet"]["items"][
                "pv_meter_cabinet_photo"
            ]
            assert patched_item["display_value"] == "Verified manually"
            assert patched_item["status"] == "complete"

            # POST /api/v1/audits/{audit_id}/request-more (livePlatformClient.ts:requestMore)
            more_res = client.post(
                f"/api/v1/audits/{audit_id}/request-more",
                headers=auth_headers,
                json={
                    "by": "Installer Max",
                    "point_ids": ["pv_meter_cabinet"],
                    "note": "Please also capture the bottom breaker row",
                },
            )
            assert more_res.status_code == 200, more_res.text
            assert more_res.json()["status"] == "more_requested"
            assert more_res.json()["requested_point_ids"] == ["pv_meter_cabinet"]

            # POST /api/v1/audits/{audit_id}/messages (livePlatformClient.ts:sendMessage)
            empty_msg = client.post(
                f"/api/v1/audits/{audit_id}/messages",
                headers=auth_headers,
                json={"by": "Installer Max", "text": "   "},
            )
            assert empty_msg.status_code == 422

            msg_res = client.post(
                f"/api/v1/audits/{audit_id}/messages",
                headers=auth_headers,
                json={"by": "Installer Max", "text": "Can you open the lower panel door?"},
            )
            assert msg_res.status_code == 200, msg_res.text
            sent_msg = msg_res.json()
            assert sent_msg["sender"]["role"] == "installer"
            assert sent_msg["text"] == "Can you open the lower panel door?"

            # POST /api/v1/audits/{audit_id}/nudge (livePlatformClient.ts:nudgeHomeowner)
            nudge_res = client.post(
                f"/api/v1/audits/{audit_id}/nudge",
                headers=auth_headers,
                json={"by": "Installer Max", "custom_text": "Quick reminder!"},
            )
            assert nudge_res.status_code == 200, nudge_res.text
            assert nudge_res.json() == {"ok": True}

            # POST /api/v1/audits/{audit_id}/property/enrich (SolarPropertyCard.tsx:triggerEnrich)
            enrich_res = client.post(
                f"/api/v1/audits/{audit_id}/property/enrich",
                headers=auth_headers,
                json={"fetch_imagery": True},
            )
            assert enrich_res.status_code == 200, enrich_res.text
            enriched = enrich_res.json()
            prop = enriched["property_metadata"]
            assert prop["status"] == "ready"
            assert prop["roof"]["estimated_pv_capacity_kwp"] == 7.35
            assert prop["solar"]["estimated_annual_generation_kwh"] > 0
            assert prop["imagery"]["image_url"].startswith("/api/v1/media/")
            # Verify the returned aerial imagery URL actually serves the image
            assert client.get(prop["imagery"]["image_url"]).status_code == 200

            # POST /api/v1/audits/{audit_id}/decision -> call (with homeowner quick replies)
            call_res = client.post(
                f"/api/v1/audits/{audit_id}/decision",
                headers=auth_headers,
                json={"by": "Installer Max", "choice": "call", "note": "Need quick clarification"},
            )
            assert call_res.status_code == 200, call_res.text
            call_body = call_res.json()
            assert call_body["status"] == "call"
            assert call_body["decision"]["choice"] == "call"
            last_msg = call_body["messages"][-1]
            assert any(qr["id"] == "qr_accept_scheduled_call" for qr in last_msg["quick_replies"])

            # POST /api/v1/audits/{audit_id}/decision/revert (livePlatformClient.ts:revertDecision)
            revert_res = client.post(
                f"/api/v1/audits/{audit_id}/decision/revert",
                headers=auth_headers,
            )
            assert revert_res.status_code == 200, revert_res.text
            assert revert_res.json()["decision"] is None
            assert revert_res.json()["status"] in {"submitted", "in_progress"}

            # POST /api/v1/audits/{audit_id}/decision -> visit, then revert, then approve
            visit_res = client.post(
                f"/api/v1/audits/{audit_id}/decision",
                headers=auth_headers,
                json={"by": "Installer Max", "choice": "visit"},
            )
            assert visit_res.status_code == 200
            assert visit_res.json()["status"] == "visit"

            assert (
                client.post(
                    f"/api/v1/audits/{audit_id}/decision/revert",
                    headers=auth_headers,
                ).status_code
                == 200
            )

            approve_res = client.post(
                f"/api/v1/audits/{audit_id}/decision",
                headers=auth_headers,
                json={"by": "Installer Max", "choice": "approve"},
            )
            assert approve_res.status_code == 200
            assert approve_res.json()["status"] == "approved"
            assert approve_res.json()["decision"]["choice"] == "approve"

            # Backoffice bulk_upload media + audit creation (NewAuditModal.tsx + livePlatformClient.ts)
            bulk_photo = client.post(
                "/api/v1/media/upload",
                headers=auth_headers,
                data={"role": "homeowner_photo", "uploaded_by": "homeowner"},
                files={"file": ("roof.png", _make_png_bytes(400, 300), "image/png")},
            )
            assert bulk_photo.status_code == 200, bulk_photo.text
            bulk_res = client.post(
                "/api/v1/audits",
                headers=auth_headers,
                json={
                    "homeowner_phone": "+491701234567",
                    "homeowner_name": "Fam. Becker",
                    "address": "Kastanienallee 14, 10435 Berlin",
                    "mode": "bulk_upload",
                    "bulk_photo_media_ids": [bulk_photo.json()["media_id"]],
                    "enrich_property": False,
                },
            )
            assert bulk_res.status_code == 201, bulk_res.text
            bulk_audit = bulk_res.json()
            bulk_audit_id = bulk_audit["audit_id"]
            assert bulk_audit["mode"] == "bulk_upload"

            # POST /api/v1/audits/{audit_id}/items/{item_id}/photo (livePlatformClient.ts:uploadItemPhoto)
            correction_photo = client.post(
                "/api/v1/media/upload",
                headers=auth_headers,
                data={"role": "homeowner_photo", "uploaded_by": "installer"},
                files={"file": ("cabinet_fix.png", _make_png_bytes(400, 300), "image/png")},
            )
            assert correction_photo.status_code == 200, correction_photo.text
            item_photo_res = client.post(
                f"/api/v1/audits/{bulk_audit_id}/items/pv_meter_cabinet_photo/photo",
                headers=auth_headers,
                json={"media_id": correction_photo.json()["media_id"], "note": "Clear closeup"},
            )
            assert item_photo_res.status_code == 200, item_photo_res.text
            assert item_photo_res.json()["audit_id"] == bulk_audit_id

            # GET /api/v1/audits/{audit_id}/export (livePlatformClient.ts:exportAudit)
            export_res = client.get(f"/api/v1/audits/{audit_id}/export", headers=auth_headers)
            assert export_res.status_code == 200, export_res.text
            export_body = export_res.json()
            assert export_body["audit"]["audit_id"] == audit_id
            assert "checklist_output" in export_body

            # GET/POST/DELETE /api/v1/export-api/keys & public export endpoint
            keys_0 = client.get("/api/v1/export-api/keys", headers=auth_headers)
            assert keys_0.status_code == 200, keys_0.text
            assert keys_0.json()["keys"] == []

            key_created = client.post(
                "/api/v1/export-api/keys",
                headers=auth_headers,
                json={"service_name": "Reonic CRM"},
            )
            assert key_created.status_code == 201, key_created.text
            key_info = key_created.json()
            assert key_info["api_key"]
            service_key_id = key_info["key"]["key_id"]

            pub_res = client.get(
                f"/api/v1/public/audits/{audit_id}/export",
                headers={"X-API-Key": key_info["api_key"]},
            )
            assert pub_res.status_code == 200, pub_res.text
            assert pub_res.json()["audit"]["audit_id"] == audit_id

            # Same service key works for another audit too
            pub_bulk_res = client.get(
                f"/api/v1/public/audits/{bulk_audit_id}/export",
                headers={"X-API-Key": key_info["api_key"]},
            )
            assert pub_bulk_res.status_code == 200, pub_bulk_res.text
            assert pub_bulk_res.json()["audit"]["audit_id"] == bulk_audit_id

            key_rev = client.delete(
                f"/api/v1/export-api/keys/{service_key_id}",
                headers=auth_headers,
            )
            assert key_rev.status_code == 200, key_rev.text
            assert key_rev.json()["ok"] is True


# ---------------------------------------------------------------------------
# 6. 3D Site Tour Endpoints (scenes3dClient.ts)
# ---------------------------------------------------------------------------


def test_scenes3d_used_endpoints_and_query_token_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_gcp_env(monkeypatch)
    app = _build_app(tmp_path, auth_required=True)
    app.state.scene3d_service = Scene3DService(state_dir=tmp_path, demo_step_delay=0.05)
    with TestClient(app) as client:
        token, _ = _login_backoffice(client)
        auth_headers = {"Authorization": f"Bearer {token}"}
        audit_id = "demo-audit-becker"

        # GET /api/v1/scenes3d/config (scenes3dClient.ts:fetchScene3DConfig)
        cfg_res = client.get("/api/v1/scenes3d/config", headers=auth_headers)
        assert cfg_res.status_code == 200, cfg_res.text
        cfg = cfg_res.json()
        assert cfg["mode"] == "local_demo"
        assert cfg["gcp_configured"] is False
        assert cfg["gpu_type"]

        # GET /api/v1/audits/{audit_id}/scenes3d (scenes3dClient.ts:listAuditScenes3D)
        list_res = client.get(f"/api/v1/audits/{audit_id}/scenes3d", headers=auth_headers)
        assert list_res.status_code == 200, list_res.text
        list_body = list_res.json()
        assert list_body["audit_id"] == audit_id
        assert len(list_body["scenes"]) >= 1
        demo_job = list_body["scenes"][0]
        demo_job_id = demo_job["job_id"]

        # GET /api/v1/scenes3d/jobs/{job_id}/asset/{filename}?token=... (scenes3dClient.ts:resolveSceneAssetUrl)
        asset_res = client.get(
            f"/api/v1/scenes3d/jobs/{demo_job_id}/asset/scene.spz",
            params={"token": token},
        )
        assert asset_res.status_code == 200, asset_res.text
        assert len(asset_res.content) > 0

        # Path traversal must be rejected
        bad_asset = client.get(
            f"/api/v1/scenes3d/jobs/{demo_job_id}/asset/..%2F..%2Fapp.db",
            params={"token": token},
        )
        assert bad_asset.status_code in {400, 404}

        # POST /api/v1/audits/{audit_id}/scenes3d/upload-url (scenes3dClient.ts:requestSceneUploadUrl)
        up_url_res = client.post(
            f"/api/v1/audits/{audit_id}/scenes3d/upload-url",
            headers=auth_headers,
            json={
                "zone_name": "Basement Utility Room",
                "filename": "walkthrough.mp4",
                "content_type": "video/mp4",
                "preset": "fast",
            },
        )
        assert up_url_res.status_code == 200, up_url_res.text
        up_url_body = up_url_res.json()
        job_id = up_url_body["job"]["job_id"]
        upload_url = up_url_body["upload_url"]
        upload_method = up_url_body["upload_method"]
        assert upload_url.startswith("/api/v1/scenes3d/jobs/")

        # PUT /api/v1/scenes3d/jobs/{job_id}/upload (scenes3dClient.ts:uploadVideoToSignedUrl)
        put_res = client.request(
            upload_method,
            upload_url,
            headers={**auth_headers, "Content-Type": "video/mp4"},
            content=b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 1024,
        )
        assert put_res.status_code == 200, put_res.text

        # POST /api/v1/scenes3d/jobs/{job_id}/start (scenes3dClient.ts:startSceneReconstruction)
        start_res = client.post(f"/api/v1/scenes3d/jobs/{job_id}/start", headers=auth_headers)
        assert start_res.status_code == 200, start_res.text
        assert start_res.json()["job_id"] == job_id

        # GET /api/v1/scenes3d/jobs/{job_id} (scenes3dClient.ts:getScene3DJob)
        job_res = client.get(f"/api/v1/scenes3d/jobs/{job_id}", headers=auth_headers)
        assert job_res.status_code == 200, job_res.text
        assert job_res.json()["job_id"] == job_id

        # GET /api/v1/scenes3d/jobs/{job_id}/progress (scenes3dClient.ts:getScene3DJobProgress)
        prog_res = client.get(f"/api/v1/scenes3d/jobs/{job_id}/progress", headers=auth_headers)
        assert prog_res.status_code == 200, prog_res.text
        prog = prog_res.json()
        for key in ("job_id", "status", "progress_pct", "stage_message", "is_terminal"):
            assert key in prog, f"Missing {key} in /scenes3d/jobs/{{id}}/progress"

        # Wait briefly for local_demo reconstruction to reach terminal state so SSE terminates cleanly
        snap = prog
        deadline = time.time() + 10.0
        while time.time() < deadline:
            snap = client.get(f"/api/v1/scenes3d/jobs/{job_id}/progress", headers=auth_headers).json()
            if snap["is_terminal"]:
                break
            time.sleep(0.05)
        assert snap["is_terminal"] is True, f"Local demo job did not finish: {snap}"
        assert snap["status"] == "ready"

        # GET /api/v1/scenes3d/jobs/{job_id}/events?poll_interval=0.20&token=... (scenes3dClient.ts:subscribeScene3DJobProgress)
        sse_res = client.get(
            f"/api/v1/scenes3d/jobs/{job_id}/events",
            params={"poll_interval": "0.20", "token": token},
        )
        assert sse_res.status_code == 200, sse_res.text
        assert "text/event-stream" in sse_res.headers["content-type"]
        data_lines = [
            line[len("data: ") :]
            for line in sse_res.text.splitlines()
            if line.startswith("data: ")
        ]
        assert len(data_lines) >= 1
        sse_payload = json.loads(data_lines[0])
        assert sse_payload["job_id"] == job_id
        assert sse_payload["status"] == "ready"
        assert sse_payload["is_terminal"] is True


# ---------------------------------------------------------------------------
# 7. Telemetry & Eval Endpoints (telemetryClient.ts)
# ---------------------------------------------------------------------------


def test_telemetry_and_eval_used_endpoints(tmp_path: Path) -> None:
    app = _build_app(tmp_path, auth_required=True)
    with TestClient(app) as client:
        token, _ = _login_backoffice(client)
        auth_headers = {"Authorization": f"Bearer {token}"}

        # GET /api/v1/telemetry/overview
        ov_res = client.get("/api/v1/telemetry/overview", headers=auth_headers)
        assert ov_res.status_code == 200, ov_res.text
        ov = ov_res.json()
        for key in ("generated_at", "data_source", "connection", "metrics"):
            assert key in ov, f"Missing {key} in /telemetry/overview"

        # GET /api/v1/telemetry/fleet
        fleet_res = client.get("/api/v1/telemetry/fleet", headers=auth_headers)
        assert fleet_res.status_code == 200, fleet_res.text
        fleet = fleet_res.json()
        for key in ("generated_at", "source", "sync_status", "totals", "by_status", "by_mode"):
            assert key in fleet, f"Missing {key} in /telemetry/fleet"

        # POST /api/v1/telemetry/backfill
        bf_res = client.post("/api/v1/telemetry/backfill", headers=auth_headers)
        assert bf_res.status_code == 200, bf_res.text
        bf = bf_res.json()
        assert "ok" in bf and "status" in bf

        # POST /api/v1/telemetry/flush
        fl_res = client.post("/api/v1/telemetry/flush", headers=auth_headers)
        assert fl_res.status_code == 200, fl_res.text
        fl = fl_res.json()
        assert fl["ok"] is True
        assert "connection" in fl

        # GET /api/v1/eval/latest
        ev_res = client.get("/api/v1/eval/latest", headers=auth_headers)
        assert ev_res.status_code == 200, ev_res.text
        ev = ev_res.json()
        assert "point_cases" in ev and "simulated_homeowners" in ev
