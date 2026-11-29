# READ_ME_AGENTS.md — Remote Site Check (Site Visit Copilot)

> Architecture, feature traces, contracts, and safe-modification guide for AI coding agents working on `the-autoscalers-berlin-hack`.

## Table of Contents

- [1. Project Overview](#1-project-overview)
- [2. Repository Map](#2-repository-map)
- [3. Setup & Commands](#3-setup--commands)
- [4. Features (End to End)](#4-features-end-to-end)
  - [4.1 Backoffice Phone-Only 2FA Authentication (Vonage Verify v2)](#41-backoffice-phone-only-2fa-authentication-vonage-verify-v2)
  - [4.2 Homeowner Messaging & Real-Time Chat (WhatsApp Stand-In)](#42-homeowner-messaging--real-time-chat-whatsapp-stand-in)
  - [4.3 AI Site-Check Session Agent, Photo Vision & Checklist Engine](#43-ai-site-check-session-agent-photo-vision--checklist-engine)
  - [4.4 Voice Memo Transcription & Agent Voice Synthesis (Gradium STT/TTS)](#44-voice-memo-transcription--agent-voice-synthesis-gradium-stttts)
  - [4.5 Bulk After-Visit Upload & One-Shot Dossier Generation](#45-bulk-after-visit-upload--one-shot-dossier-generation)
  - [4.6 Property, 3D LoD2 Roof & Solar Intelligence](#46-property-3d-lod2-roof--solar-intelligence)
  - [4.7 Installer Backoffice Workspace, Reviews, Scheduled Calls & Decisions](#47-installer-backoffice-workspace-reviews-scheduled-calls--decisions)
  - [4.8 3D House Tour Reconstruction & SparkJS Splat Viewer (3DGS / SPZ v2)](#48-3d-house-tour-reconstruction--sparkjs-splat-viewer-3dgs--spz-v2)
  - [4.9 Telemetry, PII Masking & ClickHouse OTLP Observability](#49-telemetry-pii-masking--clickhouse-otlp-observability)
  - [4.10 Evaluation Harness (Point Cases & Simulated Homeowners)](#410-evaluation-harness-point-cases--simulated-homeowners)
- [5. Cross-Cutting Concerns](#5-cross-cutting-concerns)
- [6. Conventions & Rules for Agents](#6-conventions--rules-for-agents)
- [7. Gotchas & Known Issues](#7-gotchas--known-issues)
- [8. Glossary](#8-glossary)

---

## 1. Project Overview

**Remote Site Check (Site Visit Copilot)** is a voice-and-photo-first pre-installation site audit platform built for solar PV, battery, and heat pump installers (Reonic Track, Big Berlin Hack 2026). An AI session agent walks homeowners through Reonic's checklist inside a WhatsApp-style chat app (`clientchat-frontend`), validating photo quality and completeness on the spot, while installers manage audits, risk flags, 3D roof/solar data, bulk after-visit uploads, and 3D Gaussian Splatting walkthroughs inside the backoffice (`backoffice-frontend`). Both frontends talk to a single FastAPI backend (`backend/`) backed by SQLite, local object storage, WebSockets, and optional GCP Cloud Run GPU workers.

### Tech Stack & Versions

| Layer | Technology | Version (Locked / Declared) | Source |
| :--- | :--- | :--- | :--- |
| Backend language | Python | `3.12.16` (`>=3.12,<3.14`), managed by `uv 0.13.10` | `backend/pyproject.toml`, `backend/uv.lock` |
| Backend framework | FastAPI + Uvicorn | `fastapi 0.165.0`, `uvicorn 0.55.0` | `backend/pyproject.toml` |
| Data validation | Pydantic v2 | `pydantic 2.14.4` | `backend/pyproject.toml` |
| Persistence | SQLite (WAL mode) + Local filesystem + JSON (`jobs.json`) | Stdlib `sqlite3`, `state/app.db`, `state/media/`, `state/scenes_3d/` | `backend/app/store/database.py`, `backend/app/services/scene3d.py` |
| AI / Vision / Search | Google GenAI SDK, Tavily | `google-genai 3.6.1`, `tavily-python 0.8.5` | `backend/pyproject.toml` |
| Voice (STT / TTS) | Gradium SDK + `ffmpeg`/`ffprobe` | `gradium 0.6.5` | `backend/app/services/voice_memo.py`, `backend/app/agent/voice.py` |
| Image processing | OpenCV headless + Pillow | `opencv-python-headless 5.1.0.95`, `pillow 13.0.0`, `numpy` | `backend/app/vision/quality.py`, `backend/app/store/object_store.py` |
| Observability | OpenTelemetry SDK + OTLP HTTP + ClickHouse | `opentelemetry-sdk 1.45.2`, `clickhouse-connect 1.13.0` | `backend/app/telemetry.py` |
| Auth (2FA) | Vonage Verify API v2 over `httpx` | `httpx 0.29.0` | `backend/app/services/vonage_verify.py` |
| Frontends (both) | React + TypeScript + Vite + Tailwind CSS v4 | `react ^19.1.0`, `typescript ^5.8.3`, `vite ^6.3.5`, `tailwindcss ^4.1.7`, `react-router-dom ^7.6.0`, `lucide-react ^0.511.0` | `backoffice-frontend/package.json`, `clientchat-frontend/package.json` |
| Backoffice Map & 3D | Leaflet + Supercluster + Three.js + SparkJS | `leaflet ^1.9.4`, `supercluster ^9.1.0`, `three ^0.187.0`, `@sparkjsdev/spark ^2.4.0` | `backoffice-frontend/package.json` |
| 3DGS GPU Worker | GCP Cloud Run Jobs (1x NVIDIA L4) + GCS + Terraform | `infra/gcp-3dgs/` (`reconstruct.py`, `Dockerfile`, `terraform/`) | `infra/gcp-3dgs/README.md` |
| Testing & CI | `pytest` + Aikido Security Scan | `pytest 9.2.0`, GitHub Actions (`aikido.yml`) | `backend/pyproject.toml`, `.github/workflows/aikido.yml` |

### High-Level Architecture

```mermaid
flowchart LR
    subgraph Frontends["Browser Frontends (Vite + React 19)"]
        CC["clientchat-frontend :5174\n(Homeowner WhatsApp UI)"]
        BO["backoffice-frontend :5173\n(Installer Dashboard, Map, 3D, Eval)"]
    end

    subgraph Backend["FastAPI Backend :8000 (backend/app/)"]
        ROUTES["REST + WS Routes\nauth, audits, messaging, media, voice, scenes3d"]
        HUB["WsHub (app/ws/hub.py)\n/ws/messaging & /ws/platform"]
        ORCH["AgentOrchestrator\n(app/services/orchestrator.py)"]
        AGENT["SiteCheckSessionAgent\n(extract -> judge -> crosscheck -> flags)"]
        SVCS["Domain Services\nproperty_intel, voice_memo, bulk_visit,\nscene3d, vonage_verify, telemetry"]
        STORE["SQLiteStore (state/app.db)\nLocalObjectStore (state/media/)\nScene3D jobs.json (state/scenes_3d/)"]
    end

    subgraph External["External Services & Cloud"]
        GEMINI["Google Gemini\n(Vision + Structured JSON)"]
        GRADIUM["Gradium EU API\n(STT + TTS)"]
        VONAGE["Vonage Verify v2\n(SMS 2FA)"]
        GEO["Open Geoportals\nNominatim, Berlin ALKIS/Heights/TrueDOP,\nGerman LoD2, EU PVGIS, Esri, Google Solar"]
        GCP["GCP Cloud Run GPU + GCS\n(3DGS Worker)"]
        CH["ClickHouse Cloud\n(OTLP Traces/Logs/Metrics + SQL)"]
        TAVILY["Tavily Search\n(High-Flag Guidance URLs)"]
    end

    CC <-->|"REST + WS /ws/messaging"| ROUTES
    BO <-->|"Bearer REST + WS /ws/platform + SSE"| ROUTES
    ROUTES --> HUB
    ROUTES --> ORCH
    ROUTES --> SVCS
    ORCH --> AGENT
    ORCH --> HUB
    ORCH --> STORE
    ORCH --> SVCS
    SVCS --> STORE
    AGENT --> GEMINI
    AGENT --> TAVILY
    SVCS --> GRADIUM
    SVCS --> VONAGE
    SVCS --> GEO
    SVCS --> GCP
    ROUTES -.->|"OTLP / SQL"| CH
    AGENT -.->|"OTLP / SQL"| CH
```

---

## 2. Repository Map

```text
the-autoscalers-berlin-hack/
├── .env.example                             # Template for API keys and runtime env vars
├── .github/workflows/aikido.yml             # Release-gated SAST/IaC/secrets scan on pushes to main
├── backend/                                 # FastAPI service (Python 3.12, managed via uv)
│   ├── pyproject.toml                       # Backend dependencies & pytest config
│   ├── cache/                               # Disk caches for Gemini vision & Gradium TTS
│   ├── app/
│   │   ├── main.py                          # FastAPI factory create_app(), CORS, /health, /fixtures/{name}
│   │   ├── config.py                        # Settings.from_env() reading .env + RSC_*/GRADIUM_*/VONAGE_*
│   │   ├── deps.py                          # AppContainer DI + Bearer/query/WS auth dependencies
│   │   ├── models.py                        # Frozen Pydantic contracts (Check, AuditDetail, WS, Auth, Voice, Property)
│   │   ├── telemetry.py                     # OpenTelemetry OTLP exporter, ClickHouse SQL writer, mask_pii()
│   │   ├── routes/
│   │   │   ├── auth.py                      # /api/v1/auth/* (Vonage OTP start/verify, /me, /logout)
│   │   │   ├── audits.py                    # /api/v1/audits/*, /api/v1/property/lookup, WS /ws/platform
│   │   │   ├── messaging.py                 # /api/v1/messaging/*, WS /ws/messaging
│   │   │   ├── media.py                     # /api/v1/media/upload, GET /{media_id}, /{media_id}/thumbnail
│   │   │   ├── voice.py                     # /api/v1/voice/memos, transcriptions query & retry endpoints
│   │   │   └── scenes3d.py                  # /api/v1/scenes3d/*, SSE /events, /webhook, /asset/{filename}
│   │   ├── services/
│   │   │   ├── orchestrator.py              # AgentOrchestrator: audit lifecycle, WS fan-out, per-audit locks
│   │   │   ├── bulk_visit.py                # One-shot after-visit audio + batch photo ingestion pipeline
│   │   │   ├── property_intel.py            # Nominatim + ALKIS + Berlin heights + 3D LoD2 + PVGIS + imagery
│   │   │   ├── scene3d.py                   # Scene3DService (GCP Cloud Run/GCS + local_demo SPZ v2 generator)
│   │   │   ├── voice_memo.py                # GradiumVoiceService + VoiceMemoProcessor + ffmpeg normalization
│   │   │   └── vonage_verify.py             # VonageVerifyService (HTTP Basic Auth to Verify API v2)
│   │   ├── agent/
│   │   │   ├── interface.py                 # SessionAgent Protocol, AgentResult, DummySessionAgent
│   │   │   ├── session_agent.py             # SiteCheckSessionAgent deterministic state machine + pipeline
│   │   │   ├── extract.py                   # Structured answer extraction (Gemini + heuristic fallback)
│   │   │   ├── judge.py                     # Completeness judge, conflicts, derive rules, 2-attempt photo cap
│   │   │   ├── reply.py                     # Natural homeowner reply templates (greeting, retake, advance, followup)
│   │   │   ├── llm.py                       # Gemini structured JSON client + analytics logging wrapper
│   │   │   └── voice.py                     # Standalone ffmpeg/Gradium STT + disk-cached TTS helpers
│   │   ├── checklist/
│   │   │   ├── points.yaml                  # 9 interactive + 3 installer-only conversation points & scripts
│   │   │   ├── points.py                    # Point loader + get_interactive_points() / get_installer_points()
│   │   │   ├── schema.py                    # Reonic checklist parser, canonical default items, mirroring, visibility
│   │   │   ├── derive.py                    # Deterministic derivations (meter cabinet replacement, photo quality)
│   │   │   ├── crosscheck.py                # Cross-point & property-vs-claim contradiction detection
│   │   │   ├── rules.yaml                   # 8 domain risk flag definitions + Tavily queries + fallback URLs
│   │   │   └── flags.py                     # evaluate_flags() + cached Tavily guidance URL lookup
│   │   ├── vision/
│   │   │   ├── quality.py                   # OpenCV blur/brightness/resolution check (<100 ms) + SHA-256
│   │   │   ├── inspector.py                 # Gemini Vision inspector + SHA-256 disk/memory cache
│   │   │   ├── vocab.py                     # Shared 22-key OBSERVATION_VOCAB between Vision, Derive, Flags
│   │   │   └── references.py                # Inline SVG reference example attachments sent to homeowners
│   │   ├── store/
│   │   │   ├── database.py                  # SQLiteStore (7 tables, WAL mode, inline schema migrations)
│   │   │   └── object_store.py              # LocalObjectStore (blobs/, voice_memos/, thumbs/, EXIF thumbnails)
│   │   └── ws/
│   │       └── hub.py                       # WsHub tracking homeowner presence and broadcasting WS frames
│   └── tests/                               # 10 pytest suites covering API, AI, auth, voice, LoD2, 3DGS, telemetry
├── backoffice-frontend/                     # Installer Backoffice SPA (port 5173)
│   └── src/
│       ├── App.tsx                          # Routes: /login, /home/:token, /office/*, /v2/* redirect
│       ├── auth/                            # AuthContext.tsx, PhoneLoginPage.tsx
│       ├── api/                             # contracts.ts, index.ts, authClient.ts, scenes3dClient.ts, live/, mock/
│       ├── home/HomeCheckPage.tsx           # Phase 0 fixture-only mobile preview (/home/:token)
│       └── office/
│           ├── EvalPage.tsx                 # Benchmark KPI view (currently reads fixtureEvalLatest)
│           ├── Scene3DPage.tsx              # Standalone 3D studio page wrapping HouseTourPanel
│           ├── scene3d/                     # HouseTourPanel.tsx + SplatViewer.tsx (Three.js + SparkJS)
│           └── v2/                          # Active BackofficePlatform, Dashboard, ProjectsSplitView + Leaflet Map,
│                                            # ProjectWorkspace (Checklist/Photos/Chat/Solar/3D/Flags), NewAuditModal
├── clientchat-frontend/                     # Homeowner WhatsApp Stand-In SPA (port 5174)
│   └── src/
│       ├── App.tsx                          # Routes: /, /messaging, /chat -> MessagingPage
│       ├── api/                             # contracts.ts, index.ts, live/, mock/
│       └── messaging/                       # MessagingPage, PhoneOnboarding, ThreadList, ChatThread,
│                                            # VoiceMessageBubble, ImageLightbox, useMessagingSession
├── eval/                                    # Point cases YAML, truth sheets, simulate.py, results/latest.json
├── fixtures/                                # Hand-written Phase 0 JSON fixtures validated against app/models.py
├── infra/gcp-3dgs/                          # GCP Cloud Run L4 GPU worker (reconstruct.py, Dockerfile, Terraform, deploy.sh)
├── docs/                                    # API_INTERFACE_SCHEMA.md, CONTEXT.md, FINANCIAL_IMPACT.md, IMPLEMENTATION.md
├── data/                                    # (git-ignored) Reonic dataset + demo 3DGS videos
└── state/                                   # (git-ignored) Runtime SQLite DB (app.db), media/, scenes_3d/
```

### Where to Find Key Concerns

| Concern | Locations |
| :--- | :--- |
| Entry points | `backend/app/main.py` (`app = create_app()`), `backoffice-frontend/src/main.tsx`, `clientchat-frontend/src/main.tsx`, `infra/gcp-3dgs/worker/reconstruct.py` |
| HTTP & WS routes | `backend/app/routes/*.py`, `backoffice-frontend/src/App.tsx`, `clientchat-frontend/src/App.tsx` |
| Business logic | `backend/app/services/*.py`, `backend/app/agent/*.py`, `backend/app/checklist/*.py`, `backend/app/vision/*.py` |
| Data models & contracts | `backend/app/models.py` (canonical Pydantic), `backoffice-frontend/src/api/contracts.ts`, `clientchat-frontend/src/api/contracts.ts`, `backend/app/store/database.py` (`SCHEMA_SQL`) |
| Configuration | `backend/app/config.py`, `backend/app/telemetry.py`, `backoffice-frontend/vite.config.ts`, `clientchat-frontend/vite.config.ts`, `.env.example` |
| Tests & Evals | `backend/tests/test_*.py`, `eval/run_point_cases.py`, `eval/simulate.py`, `eval/point_cases/cases.yaml` |

---

## 3. Setup & Commands

### Exact Project Commands

| Task | Directory | Exact Command | Notes |
| :--- | :--- | :--- | :--- |
| Install backend deps | `backend/` | `uv sync` | Uses Python 3.12 virtualenv in `backend/.venv` |
| Run backend API (dev) | `backend/` | `uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000` | Serves REST + WS on `:8000` |
| Run all backend tests | `backend/` | `uv run pytest -q` | Disables ClickHouse telemetry automatically under pytest |
| Install backoffice deps | `backoffice-frontend/` | `npm install` | Node 22+ |
| Run backoffice (live API) | `backoffice-frontend/` | `npm run dev` | Runs `VITE_API_MODE=live vite --host 0.0.0.0 --port 5173`; proxies `/api/v1`, `/ws`, `/health`, `/fixtures` to `127.0.0.1:8000` |
| Run backoffice (mock mode) | `backoffice-frontend/` | `npm run dev:mock` | Runs `VITE_API_MODE=mock vite --host 0.0.0.0 --port 5173` (mock OTP is `123456`) |
| Typecheck + build backoffice | `backoffice-frontend/` | `npm run build` | Runs `tsc -b && vite build` |
| Install clientchat deps | `clientchat-frontend/` | `npm install` | Node 22+ |
| Run homeowner chat (dev) | `clientchat-frontend/` | `npm run dev` | Runs `vite --host 0.0.0.0 --port 5174`; proxies `/api/v1`, `/ws` to `127.0.0.1:8000` |
| Typecheck + build clientchat | `clientchat-frontend/` | `npm run build` | Runs `tsc -b && vite build` |
| Run deterministic point evals | repo root | `cd backend && uv run python ../eval/run_point_cases.py` | Add `--llm` / `--real-photos` for live Gemini runs |
| Run full simulated evals | repo root | `cd backend && uv run python ../eval/simulate.py` | Writes `eval/results/latest.json` |
| DB migrations | automatic | *(no CLI command)* | `SQLiteStore.__init__()` runs `SCHEMA_SQL` + `_ensure_migrations()` automatically on startup |
| Seed data | automatic / fixtures | *(no CLI command)* | `Scene3DService.ensure_demo_scene()` auto-seeds Becker 3D room; mock frontends seed via `mockStore.ts` |
| Lint | *(none configured)* | *(no ESLint/Ruff config)* | TypeScript `tsc -b` via `npm run build` is the active static check; Aikido runs in CI |

### Environment Variables

All backend env vars are loaded from `<repo_root>/.env` via `load_dotenv(override=False)`. Never commit `.env` or real secrets.

| Variable | Layer | Purpose | Default / Required |
| :--- | :--- | :--- | :--- |
| `GEMINI_API_KEY` | Backend AI | Google Gemini Vision + structured extraction | Optional (falls back to heuristics if unset) |
| `GEMINI_FAST_MODEL`, `GEMINI_JUDGE_MODEL`, `GEMINI_VISION_MODEL` | Backend AI | Override Gemini model IDs | `gemini-3.8-flash` (`llm.py`/`inspector.py`); `gemini-2.5-flash` (`bulk_visit.py`) |
| `GRADIUM_API_KEY` | Backend Voice | Gradium STT & TTS authentication | Optional (skips STT/TTS gracefully if unset) |
| `GRADIUM_BASE_URL`, `GRADIUM_STT_MODEL`, `GRADIUM_LANGUAGE` | Backend Voice | Gradium endpoint, model, and language hints | `https://eu.api.gradium.ai/api/`, `default`, `en,de` |
| `VONAGE_API_KEY`, `VONAGE_API_SECRET` | Backend Auth | Vonage Verify API v2 SMS 2FA credentials | Required for live backoffice login |
| `VONAGE_FROM`, `VONAGE_VERIFY_BASE_URL`, `VONAGE_CODE_LENGTH`, `VONAGE_CHANNEL_TIMEOUT` | Backend Auth | SMS brand, Verify endpoint, OTP length (4–10), TTL (60–900s) | `ReonicCheck`, `https://api.nexmo.com/v2/verify`, `6`, `300` |
| `RSC_AUTH_SESSION_TTL_HOURS`, `RSC_AUTH_OTP_COOLDOWN_SECONDS`, `RSC_AUTH_OTP_MAX_PER_WINDOW` | Backend Auth | Bearer session lifetime, resend cooldown, 15-min rate limit | `168`, `30`, `5` |
| `RSC_DATA_DIR`, `RSC_DB_PATH`, `RSC_MEDIA_DIR`, `RSC_MAX_UPLOAD_BYTES` | Backend Storage | Override state root, SQLite path, media dir, upload cap | `<repo>/state`, `state/app.db`, `state/media`, `52428800` (50 MiB) |
| `RSC_AGENT_MODE` | Backend Agent | Select `live` (`SiteCheckSessionAgent`) or `dummy` (`DummySessionAgent`) | `live` |
| `RSC_AUTO_ENRICH_PROPERTY`, `RSC_AUTO_TRANSCRIBE_VOICE` | Backend Services | Toggle auto property enrichment on audit creation and auto STT on voice memos | `1` (enabled) |
| `GOOGLE_SOLAR_API_KEY` / `GOOGLE_MAPS_API_KEY`, `LODAPI_API_KEY` | Backend Property | Optional Google Solar LiDAR insights & Lodapi key | Optional (Berlin/German open data + PVGIS work without keys) |
| `TAVILY_API_KEY` | Backend Flags | Optional live guidance URL lookup for `high` severity flags | Optional (falls back to static URLs in `rules.yaml`) |
| `GCP_PROJECT_ID`, `GCP_REGION`, `GCP_3DGS_RAW_BUCKET`, `GCP_3DGS_SCENES_BUCKET`, `GCP_3DGS_JOB_NAME`, `GCP_3DGS_SIGNING_SA`, `GCP_3DGS_WEBHOOK_URL`, `GCP_3DGS_WEBHOOK_SECRET`, `GCP_3DGS_GPU_TYPE` | Backend 3DGS | Enables `gcp` Cloud Run GPU mode when `GCP_PROJECT_ID` + both buckets are set | Unset → `local_demo` mode; region `europe-west4`, GPU `nvidia-l4` |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS`, `OTEL_SERVICE_NAME`, `OTEL_SERVICE_VERSION`, `OTEL_SDK_DISABLED` | Telemetry | OpenTelemetry OTLP HTTP traces/logs/metrics | Disabled unless endpoint configured |
| `CLICKHOUSE_HOST`, `CLICKHOUSE_PORT`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD`, `CLICKHOUSE_DATABASE`, `CLICKHOUSE_OTLP_API_KEY`, `CLICKHOUSE_SQL_HOST` | Telemetry | ClickHouse Cloud OTLP (auto-detected if `.otel.` or port `4317`/`4318`) and/or SQL `rsc_events` inserts | Optional |
| `RSC_TELEMETRY_ENABLED`, `RSC_TELEMETRY_ALLOW_IN_TESTS`, `RSC_ENV` | Telemetry | Enable/disable telemetry globally or in pytest; deployment env tag | `true`, `false`, `hackathon` |
| `VITE_API_MODE`, `VITE_API_BASE_URL`, `VITE_WS_BASE_URL`, `VITE_BACKOFFICE_URL` | Frontends | Default `live`/`mock` mode, API/WS base URLs (empty uses Vite proxy), link to backoffice | `live`, `""`, `http://localhost:5173/office` |

---

## 4. Features (End to End)

### 4.1 Backoffice Phone-Only 2FA Authentication (Vonage Verify v2)

- **Purpose**: Passwordless phone-only sign-in for installers/auditors using E.164 phone numbers and Vonage Verify API v2 SMS OTPs, issuing revocable Bearer tokens that protect all backoffice REST, SSE, asset, and `/ws/platform` endpoints.
- **Entry points**:
  - UI: `backoffice-frontend/src/auth/PhoneLoginPage.tsx` (route `/login`), guarded by `RequireBackofficeAuth` in `backoffice-frontend/src/auth/AuthContext.tsx`.
  - REST API: `POST /api/v1/auth/otp/start`, `POST /api/v1/auth/otp/verify`, `GET /api/v1/auth/me`, `POST /api/v1/auth/logout` in `backend/app/routes/auth.py`.
- **Flow**:
  1. Unauthenticated visit to `/office*` renders `RequireBackofficeAuth` (`backoffice-frontend/src/auth/AuthContext.tsx`), redirecting to `/login` (`PhoneLoginPage.tsx`).
  2. Installer submits E.164 phone → `PhoneLoginPage.tsx → handleStartOtp()` → `AuthContext.tsx → startOtp()` → `authClient.ts → startOtpLogin()` → `POST /api/v1/auth/otp/start`.
  3. `backend/app/routes/auth.py → start_otp_login()` normalizes phone via `normalize_e164_phone()`, checks per-phone cooldown (`get_latest_otp_challenge_for_phone`) and 15-minute window rate limit (`count_recent_otp_challenges`), best-effort cancels any prior pending Vonage request, calls `VonageVerifyService.start_verification()` (`backend/app/services/vonage_verify.py`), and persists the challenge via `SQLiteStore.create_otp_challenge()`.
  4. Installer enters SMS code → `PhoneLoginPage.tsx → handleVerifyOtp()` → `authClient.ts → verifyOtpLogin()` → `POST /api/v1/auth/otp/verify`.
  5. `backend/app/routes/auth.py → verify_otp_login()` validates challenge ownership/status/expiry, calls `VonageVerifyService.check_verification()`, marks challenge `verified`, auto-creates or updates user via `SQLiteStore.upsert_user_on_login()`, and mints a `usr_<urlsafe>` session token whose SHA-256 hash is stored via `SQLiteStore.create_user_session()`.
  6. Frontend saves `{ accessToken, expiresAt, user, mode }` to `localStorage['rsc_backoffice_auth_v1']` (`authClient.ts → saveAuthSession()`). Subsequent calls in `LivePlatformClient`, `scenes3dClient`, and `SolarPropertyCard` attach `Authorization: Bearer <token>` (or `?token=` for SSE / 3D assets / `/ws/platform`).
  7. Protected routes validate tokens via `require_backoffice_user()`, `require_backoffice_user_or_query_token()`, `require_authenticated_session()`, or `validate_backoffice_ws_user()` in `backend/app/deps.py`. Any HTTP `401` or WS close code `4401` triggers `notifyUnauthorized()` (`rsc:auth-expired` window event), clearing storage and returning to `/login`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant UI as PhoneLoginPage / AuthContext
    participant API as routes/auth.py
    participant DB as SQLiteStore
    participant VON as VonageVerifyService

    UI->>API: POST /api/v1/auth/otp/start {phone_number}
    API->>DB: check cooldown & 15m window count
    API->>VON: start_verification(phone_e164)
    VON-->>API: vonage_request_id
    API->>DB: create_otp_challenge(challenge_id, vonage_request_id)
    API-->>UI: 200 AuthOtpStartResponse {challenge_id, resend_after_seconds}

    UI->>API: POST /api/v1/auth/otp/verify {challenge_id, phone_number, code}
    API->>DB: get_otp_challenge(challenge_id)
    API->>VON: check_verification(vonage_request_id, code)
    VON-->>API: true (status=completed)
    API->>DB: upsert_user_on_login() & create_user_session(sha256(token))
    API-->>UI: 200 AuthSessionResponse {access_token, user, expires_at}
    UI->>API: GET /api/v1/auth/me (Bearer token)
    API-->>UI: 200 AuthMeResponse
```
- **Data**: SQLite tables in `backend/app/store/database.py`:
  - `users` (`user_id`, `phone_number` UNIQUE, `created_at`, `updated_at`, `last_login_at`)
  - `user_sessions` (`session_id`, `user_id` FK, `token_hash` UNIQUE SHA-256, `expires_at`, `revoked_at`, `last_used_at`)
  - `auth_otp_challenges` (`challenge_id`, `phone_number`, `vonage_request_id`, `status`, `attempts`, `expires_at`)
  - Pydantic contracts in `backend/app/models.py`: `AuthOtpStartRequest/Response`, `AuthOtpVerifyRequest`, `AuthSessionResponse`, `AuthMeResponse`.
- **External dependencies**: Vonage Verify API v2 (`https://api.nexmo.com/v2/verify`, HTTP Basic Auth). Upstream errors map cleanly to HTTP `503` (config), `422` (bad phone), `429` (rate limit/concurrent), `401` (bad code), `410` (expired/max attempts), `502` (network/5xx). In Mock Mode (`authClient.ts`), OTP verification runs locally with hardcoded `MOCK_OTP_CODE = '123456'`.
- **State & side effects**: Writes rows to `users`, `user_sessions`, `auth_otp_challenges`; updates `user_sessions.last_used_at` on every validated request; sends real SMS via Vonage; stores session in `localStorage['rsc_backoffice_auth_v1']`.
- **Error handling & edge cases**: Enforces strict E.164 (`^\+[1-9]\d{7,14}$`), strips leading `+` before calling Vonage, enforces resend cooldown (`Retry-After` header), rejects reused/cancelled challenges (`409`) and expired challenges (`410`). `Settings.auth_required` is always `True` in `Settings.from_env()` (only overridden in tests).
- **Tests**: `backend/tests/test_auth.py` — run with `cd backend && uv run pytest tests/test_auth.py -q`.
- **How to modify safely**: Inject a stub `VerifyProvider` into `create_app(verify_service=...)` when adding tests. Never log raw `access_token` or `VONAGE_API_SECRET`. If adding new backoffice endpoints, always attach `Depends(require_backoffice_user)` (or `require_backoffice_user_or_query_token` for `EventSource` / `<img>` / binary fetches).

---

### 4.2 Homeowner Messaging & Real-Time Chat (WhatsApp Stand-In)

- **Purpose**: Gives homeowners a zero-friction WhatsApp-like chat interface to receive site-check invites, reply with text/photos/voice memos/quick replies, and see live delivery ticks and typing indicators.
- **Entry points**:
  - UI: `clientchat-frontend/src/messaging/MessagingPage.tsx`, `PhoneOnboarding.tsx`, `ChatThread.tsx`, `useMessagingSession.ts` (routes `/`, `/messaging`, `/chat`).
  - REST API: `POST /api/v1/messaging/register`, `GET /api/v1/messaging/online-phones`, `GET /api/v1/messaging/threads/{thread_id}/messages` (`backend/app/routes/messaging.py`), `POST /api/v1/media/upload` & `GET /api/v1/media/{media_id}` (`backend/app/routes/media.py`).
  - WebSocket: `WS /ws/messaging?phone=...&token=...` (`backend/app/routes/messaging.py → messaging_websocket()`).
- **Flow**:
  1. Homeowner enters any phone number (min 4 chars) in `PhoneOnboarding.tsx` → `useMessagingSession.ts → loginWithPhone()` → `LiveMessagingClient.register()` → `POST /api/v1/messaging/register`.
  2. `routes/messaging.py → register_messaging()` normalizes phone via `normalize_phone_number()`, calls `SQLiteStore.upsert_homeowner()` (auto-linking any pre-existing installations created for that phone), and returns `{ homeowner_id, session_token, ws_url, threads[] }`.
  3. `useMessagingSession.ts` opens `WS /ws/messaging?phone=...&token=...` via `LiveMessagingClient.connect()`.
  4. `messaging_websocket()` validates `homeowner.session_token == token`, registers the socket in `WsHub.connect_homeowner()`, touches `last_seen_at`, broadcasts `homeowner.presence_changed` to `/ws/platform` if transitioning online, and emits `session.connected`.
  5. To send photos/voice notes, `ChatThread.tsx` first uploads each file via `POST /api/v1/media/upload` (`routes/media.py → upload_media()`), which writes bytes and EXIF-transposed JPEG thumbnails via `LocalObjectStore.put_bytes()` and saves metadata via `SQLiteStore.save_media_record()`.
  6. `ChatThread.tsx → handleSend()` calls `useMessagingSession.ts → sendMessage()`, which appends an optimistic `UiChatMessage` (`delivery_status: 'sending'`) and transmits WS frame `{ type: "message.send", payload: { client_msg_id, thread_id, text, attachments } }`.
  7. `messaging_websocket()` dispatches to `AgentOrchestrator.handle_homeowner_message()`, which persists the message, emits `message.ack` to the homeowner and `audit.message_added` + `audit.state_changed` to `/ws/platform`, runs voice transcription (if audio) and the AI agent turn, then emits `agent.typing(false)`, `message.status`, `message.received`, and `thread.updated`.
  8. On tab/socket close, `messaging_websocket()` removes the socket from `WsHub` and broadcasts `homeowner.presence_changed (online: false)`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant HO as clientchat-frontend
    participant API as routes/messaging.py & media.py
    participant HUB as WsHub
    participant ORCH as AgentOrchestrator
    participant PL as backoffice-frontend (/ws/platform)

    HO->>API: POST /api/v1/messaging/register {phone_number}
    API-->>HO: {homeowner_id, session_token, ws_url, threads[]}
    HO->>API: WS /ws/messaging?phone=...&token=...
    API->>HUB: connect_homeowner(ws, phone)
    HUB-->>PL: event: homeowner.presence_changed (online=true)
    HUB-->>HO: event: session.connected {threads[]}

    HO->>API: POST /api/v1/media/upload (multipart photo/audio)
    API-->>HO: {media_id, url, thumbnail_url, ...}
    HO->>API: WS message.send {client_msg_id, thread_id, text, attachments}
    API->>ORCH: handle_homeowner_message(phone, payload)
    ORCH-->>HO: message.ack + agent.typing(true)
    ORCH-->>PL: audit.message_added + audit.state_changed
    Note over ORCH: Optional STT + SessionAgent turn
    ORCH-->>HO: agent.typing(false) + message.status + message.received + thread.updated
    ORCH-->>PL: checklist.point_updated + audit.message_added + audit.state_changed
```
- **Data**:
  - `homeowners` (`homeowner_id`, `phone_number` UNIQUE, `display_name`, `session_token`, `last_seen_at`)
  - `messages` (`seq` AUTOINCREMENT, `message_id` UNIQUE, `client_msg_id`, `installation_id`, `thread_id`, `sender_role`, `text`, `attachments_json`, `point_id`, `delivery_status`, `quick_replies_json`)
  - `media_objects` (`media_id`, `installation_id`, `thread_id`, `kind`, `role`, `storage_key`, `thumbnail_key`, `width`, `height`, `duration_seconds`, `sha256`).
- **External dependencies**: None for core chat transport; relies on Pillow for thumbnails (`LocalObjectStore._inspect_and_thumbnail`) and `ffprobe`/stdlib `wave` for audio duration.
- **State & side effects**: Writes blobs to `state/media/blobs/` or `state/media/voice_memos/` and thumbnails to `state/media/thumbs/`; persists messages & read cursors (`unread_by_homeowner_count`) in SQLite; keeps live socket map in `WsHub` memory; caches homeowner session in `sessionStorage['rsc_messaging_session_v1']`.
- **Error handling & edge cases**:
  - Unencoded `+` in WS `?phone=` query param is rescued (`messaging.py:96–98`).
  - `LiveMessagingClient` queues `message.send`/`message.read` in `outboxQueue` during WS disconnects and auto-reconnects every 2s with 25s ping heartbeats.
  - Rejects empty uploads (`400`), oversized files (`413`, > 50 MiB), unknown threads (`NOT_FOUND`), and cross-phone access (`FORBIDDEN`).
  - Homeowner self-demo button (`triggerDemoAudit()`) creates an audit via `POST /api/v1/audits` authenticated with `X-Homeowner-Token`.
- **Tests**: `backend/tests/test_backend_api.py`, `backend/tests/test_used_api_endpoints.py` — run with `cd backend && uv run pytest tests/test_backend_api.py tests/test_used_api_endpoints.py -q`.
- **How to modify safely**: Any new WS frame type must be added in `backend/app/models.py`, `backend/app/routes/messaging.py`, `clientchat-frontend/src/api/contracts.ts`, `clientchat-frontend/src/messaging/useMessagingSession.ts`, and `backoffice-frontend/src/api/contracts.ts`. Keep `message_id` deduplication in `appendOrUpdateLiveMessage()` intact because voice transcript updates re-emit `message.received` with the same `message_id`.

---

### 4.3 AI Site-Check Session Agent, Photo Vision & Checklist Engine

- **Purpose**: Deterministically walks homeowners through the 9 interactive Reonic site-check points (skipping 3 installer-only points safely), inspects uploaded photos with OpenCV + Gemini Vision, extracts structured checklist answers, enforces completeness/retake caps, detects contradictions, mirrors duplicate items across blocks, and evaluates domain risk flags.
- **Entry points**:
  - `AgentOrchestrator.start_audit()` → `SiteCheckSessionAgent.start_session()` (`backend/app/agent/session_agent.py`)
  - `AgentOrchestrator.handle_homeowner_message()` → `SiteCheckSessionAgent.handle_homeowner_message()`
  - `AgentOrchestrator.handle_request_more()` → `SiteCheckSessionAgent.handle_request_more()`
  - `AgentOrchestrator.finalize_audit()` → `SiteCheckSessionAgent.finalize()`
- **Flow**:
  1. **Session start**: `SiteCheckSessionAgent._start_session_inner()` loads ordered points from `backend/app/checklist/points.yaml` via `get_interactive_points()`, pre-populates all 9 interactive points as `needs_more` and 3 installer-only points (`pv_roof_pitch_installer`, `hp_wall_penetrations_installer`, `grid_technical_installer`) via `_build_installer_todo_points()` (pre-filling `pv_roof_pitch` with `derived` evidence if 3D LoD2/LiDAR pitch was measured). Emits greeting from `reply.py → build_greeting()` with inline SVG reference image (`vision/references.py → build_reference_attachment()`) and `quick_replies`.
  2. **Per-turn media routing**: `SiteCheckSessionAgent._handle_homeowner_message_inner()` resolves `current_point_id`, splits `media_paths` into audio vs. image extensions, avoids double-transcribing audio already processed by `VoiceMemoProcessor`, and falls back to `agent/voice.py → transcribe_audio()` if needed.
  3. **Photo quality + Vision inspection**: `vision/inspector.py → inspect_photos_parallel()` runs `vision/quality.py → check_photo_quality()` (OpenCV Laplacian blur, mean luminance, clipped highlights, resolution, SHA-256).
     - Short-circuits in `< 50 ms` via `is_severely_unreadable()` (pitch-black `< 42`, `< 320 px`, or blur `< 18.0`) without calling Gemini.
     - Checks in-memory + disk cache (`backend/cache/vision/{sha24}_{point_id}.json`).
     - Calls Gemini (`_call_gemini_vision_sync`) with `OBSERVATION_VOCAB` (`vision/vocab.py`) and merges code + visual issues (`_merge_quality_and_vision()`).
  4. **Structured answer extraction**: `agent/extract.py → extract_point_answers()` runs deterministic `_heuristic_extract()` first, then (if `use_llm=True` and `GEMINI_API_KEY` is set and text is non-empty) calls `llm.py → generate_structured()` with `PointExtractionOut`, validating option IDs (`_validate_option_value`), verifying verbatim quotes (`_verify_quote`), normalizing spoken meter serial numbers (`normalize_spoken_meter_number`), and respecting chronological self-corrections.
  5. **Block-level N/A handling**: If homeowner declines a block (e.g. "heat pump only, no PV"), all untouched points in that block are marked `not_applicable` / `skipped`.
  6. **Completeness judge**: `agent/judge.py → judge_point()` merges items (never overwriting `source == "installer"`), applies point derive rules (`checklist/derive.py → apply_point_derive_rules()`, e.g., `pv_meter_cabinet_replacement` from photo observations), builds `RetakeRequest`s for rejected photos, detects point-level conflicts (meter cabinet photo overrides "looks brand new" claim; tile photo overrides stated tile), enforces special criteria (`hp_indoor_passage` requires BOTH width and height), and applies retry caps (`MAX_RETAKES = 2` for photos, `3` for text follow-ups → marks unresolved items `installer_todo` and advances).
  7. **Reply & state transition**:
     - If `verdict == "needs_more"`: stays on current point, generates tailored prompt via `reply.py → build_retake_reply()` and dynamic follow-up pills via `_followup_quick_replies()`, sets `agent_state = "waiting_retake"` or `"awaiting_homeowner"`.
     - Otherwise: `_find_next_point()` deterministically advances (handling `more_requested` loops first). If a next point exists, emits `build_advance_reply()` + reference image + quick replies.
     - If all interactive points are finished: runs `checklist/crosscheck.py → run_cross_checks()` (6 rules including 3D roof kWp capacity and ALKIS neighbour distance checks), `_apply_mirroring_and_photo_quality()` (`derive_photo_quality_checkbox` + `schema.py → mirror_filled_items()`), and `checklist/flags.py → evaluate_flags()` (8 rules in `rules.yaml` + optional Tavily guidance URLs cached in `backend/cache/tavily_guidance.json`), transitioning audit to `status = "submitted"`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant ORCH as AgentOrchestrator
    participant SA as SiteCheckSessionAgent
    participant VIS as vision/inspector.py & quality.py
    participant EXT as agent/extract.py & llm.py
    participant JDG as agent/judge.py & derive.py
    participant FIN as crosscheck.py & flags.py

    ORCH->>SA: handle_homeowner_message(audit, msg, media_paths)
    alt Has image(s)
        SA->>VIS: inspect_photos_parallel(image_paths, point, slots)
        VIS->>VIS: OpenCV check_photo_quality() + SHA-256 cache
        VIS-->>SA: PhotoCheck[] (clear, on_target, observations[])
    end
    SA->>EXT: extract_point_answers(point, items, combined_text, photo_checks)
    EXT-->>SA: PointExtractionResult (filled_items, skip, na_blocks)
    SA->>JDG: judge_point(point, items, extraction, photo_checks)
    JDG-->>SA: PointCheck (verdict, missing, retake, conflicts)
    alt verdict == needs_more
        SA-->>ORCH: AgentResult (stay on point, retake/followup reply)
    else next point exists
        SA-->>ORCH: AgentResult (advance to next_point + ref SVG + quick_replies)
    else all points done
        SA->>FIN: run_cross_checks() + mirror_filled_items() + evaluate_flags()
        FIN-->>SA: checked_points + Flag[]
        SA-->>ORCH: AgentResult (status=submitted, flags)
    end
```
- **Data**:
  - `backend/app/checklist/points.yaml` (12 points: 9 interactive + 3 installer-only)
  - `backend/app/checklist/schema.py` (`default_checklist_items()` or `data/checklist.example.en.json`, 4 blocks / 9 segments)
  - `backend/app/checklist/rules.yaml` (8 flag rules: `flag_asbestos_roof`, `flag_old_meter_cabinet`, `flag_no_hot_water_tank`, `flag_main_fuse_unknown`, `flag_possibly_listed_building`, `flag_roof_obstacles`, `flag_pv_size_exceeds_roof`, `flag_neighbour_distance_mismatch`)
  - Persisted inside `installations.checklist_json`, `installations.agent_state_json`, `installations.flags_json`.
- **External dependencies**: Google Gemini (`google-genai`), optional Tavily (`tavily-python`). Both degrade gracefully: missing API keys or exceptions fall back to deterministic OpenCV + regex heuristics and static `fallback_guidance_url`s without crashing the turn.
- **State & side effects**: Writes vision cache files (`backend/cache/vision/`), Tavily cache (`backend/cache/tavily_guidance.json`), emits OpenTelemetry spans and ClickHouse analytics events (`session_started`, `turn_needs_more`, `turn_advanced`, `audit_submitted`).
- **Error handling & edge cases**:
  - `AgentOrchestrator` wraps every audit turn in a per-audit `asyncio.Lock` (`_lock_for(audit_id)`) so concurrent messages never corrupt checklist JSON.
  - If `agent.state == "paused"`, `AgentOrchestrator` marks the message `delivered` and skips running the agent so the installer can take over manually.
  - Installer manual edits (`source == "installer"`) are strictly preserved by `_merge_items()`, `apply_point_derive_rules()`, `run_cross_checks()`, and `mirror_filled_items()`.
  - Unhandled agent exceptions set `agent.state = "error"`, clear `agent.typing`, and emit a retryable `AGENT_PROCESSING_ERROR` WS frame.
- **Tests**: `backend/tests/test_ai_pipeline.py`, `backend/tests/test_models.py` — run with `cd backend && uv run pytest tests/test_ai_pipeline.py tests/test_models.py -q`.
- **How to modify safely**:
  - Adding a new checklist point: add items in `schema.py` (`default_checklist_items()`), add the point in `points.yaml`, add keyword routing in `bulk_visit.py` (`_POINT_KEYWORDS`) and `session_agent.py` (`import_transcript()`), and add extraction heuristics in `extract.py`.
  - Adding a new vision observation: add the key/description to `OBSERVATION_VOCAB` (`vision/vocab.py`) so both interactive (`inspector.py`) and bulk (`bulk_visit.py`) prompts emit it consistently.
  - Never alter `SessionAgent` protocol signatures in `backend/app/agent/interface.py` without updating `DummySessionAgent`, `SiteCheckSessionAgent`, and `AgentOrchestrator`.

---

### 4.4 Voice Memo Transcription & Agent Voice Synthesis (Gradium STT/TTS)

- **Purpose**: Enables homeowners to record voice memos (automatically normalized via `ffmpeg`, transcribed with Gradium STT, and persisted in SQLite) and automatically synthesizes spoken WAV voice instructions for every outbound AI agent message via Gradium TTS (auto-played in `clientchat-frontend` at 1.25x default speed).
- **Entry points**:
  - UI (homeowner): `ChatThread.tsx → startVoiceRecording()` / `finishAndSendVoiceRecording()` (MediaRecorder `audio/webm;codecs=opus` → `POST /api/v1/media/upload` → WS `message.send`), playback in `VoiceMessageBubble.tsx`.
  - UI (backoffice): `AudioMessagePlayer.tsx` in `ProjectConversationTab.tsx`.
  - REST API (`backend/app/routes/voice.py`): `POST /api/v1/voice/memos`, `GET /api/v1/voice/transcriptions`, `GET /api/v1/voice/transcriptions/{transcription_id}`, `GET /api/v1/voice/memos/{media_id}/transcription`, `POST /api/v1/voice/memos/{media_id}/transcribe`, `GET /api/v1/audits/{audit_id}/transcriptions`, `GET /api/v1/messaging/threads/{thread_id}/transcriptions`.
- **Flow**:
  1. **Inbound homeowner voice memo**: `ChatThread.tsx` records audio, uploads via `POST /api/v1/media/upload` (or direct REST `POST /api/v1/voice/memos` with `send_message=true`), which stores raw bytes under `state/media/voice_memos/` and creates a `pending` row in `voice_transcriptions` (`VoiceMemoProcessor.register_audio_media()`).
  2. When the homeowner sends the WS `message.send` frame referencing that audio `media_id`, `AgentOrchestrator.handle_homeowner_message()` emits `agent.typing ("Transcribing voice memo...")` and calls `VoiceMemoProcessor.transcribe_media()` (`backend/app/services/voice_memo.py`).
  3. `GradiumVoiceService.transcribe_file()` runs `normalize_audio_to_wav_bytes()` (`ffmpeg` → 24 kHz mono 16-bit PCM WAV) and calls `GradiumClient.stt(setup, audio=wav_bytes)`.
  4. `VoiceMemoProcessor` saves the completed transcript + timestamped `segments` to SQLite (`upsert_voice_transcription()`) and calls `_sync_message_with_transcription()` to append the transcript into `messages.text` and `attachments_json`.
  5. `AgentOrchestrator` re-emits `message.received` to the homeowner (updating the bubble in-place) and broadcasts `voice.transcription_updated` to `/ws/platform`, then passes the enriched `ChatMessage` into `SiteCheckSessionAgent.handle_homeowner_message()`.
  6. **Outbound agent voice instruction**: Before persisting outbound `AgentResult` messages, `AgentOrchestrator._enrich_outbound_with_voice()` calls `VoiceMemoProcessor.synthesize_agent_voice()`.
  7. `GradiumVoiceService.synthesize_speech()` generates WAV bytes (capped at 1400 chars), `_fix_streaming_wav_header()` fixes streaming `0xFFFFFFFF` RIFF headers and prepends 320 ms of PCM silence (preventing Bluetooth/browser first-syllable clipping), caches bytes in memory (`_tts_cache`), persists to `LocalObjectStore` + `media_objects`, and prepends a `role="agent_voice"` `ChatAttachment`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant HO as clientchat-frontend
    participant ORCH as AgentOrchestrator
    participant VMP as VoiceMemoProcessor
    participant GRAD as Gradium EU API (STT/TTS)
    participant DB as SQLiteStore & LocalObjectStore

    HO->>ORCH: WS message.send (audio media_id)
    ORCH->>VMP: transcribe_media(media_id, message_id)
    VMP->>DB: upsert_voice_transcription(status=processing)
    VMP->>VMP: ffmpeg -> 24kHz mono PCM WAV
    VMP->>GRAD: client.stt(wav_bytes, language="en,de")
    GRAD-->>VMP: {text, text_with_timestamps, request_id}
    VMP->>DB: upsert_voice_transcription(status=completed) + _sync_message_with_transcription()
    ORCH-->>HO: message.received (in-place transcript update)
    Note over ORCH: Run SiteCheckSessionAgent with transcript
    ORCH->>VMP: synthesize_agent_voice(reply_text)
    VMP->>GRAD: client.tts(text[:1400], output_format="wav")
    GRAD-->>VMP: raw WAV bytes
    VMP->>VMP: _fix_streaming_wav_header(+320ms silence)
    VMP->>DB: put_bytes() + save_media_record(role=agent_voice)
    ORCH-->>HO: message.received (agent text + audio attachment)
```
- **Data**: SQLite table `voice_transcriptions` (`transcription_id`, `media_id` UNIQUE FK, `message_id`, `installation_id`, `thread_id`, `storage_key`, `status`, `provider`, `model_name`, `language`, `transcript_text`, `segments_json`, `duration_seconds`, `request_id`, `error_message`).
- **External dependencies**: Gradium EU API (`GRADIUM_API_KEY`) and system `ffmpeg`/`ffprobe` binaries. Missing `GRADIUM_API_KEY` gracefully skips agent TTS and marks inbound transcriptions `failed` without breaking chat.
- **State & side effects**: Writes audio files to `state/media/voice_memos/`, caches TTS WAV bytes in `VoiceMemoProcessor._tts_cache` (in-memory) and `backend/cache/tts/` (for `agent/voice.py`), updates `messages` and `voice_transcriptions`.
- **Error handling & edge cases**: Non-audio uploads to `POST /api/v1/voice/memos` are deleted from disk and return `422`. Already-completed transcriptions are reused unless `force=true`. Browser microphone access requires HTTPS (`cloudflared tunnel`) or `localhost`.
- **Tests**: `backend/tests/test_voice_memos.py` — run with `cd backend && uv run pytest tests/test_voice_memos.py -q`.
- **How to modify safely**: Note there are TWO Gradium wrappers (`backend/app/services/voice_memo.py` at 24 kHz used by routes/orchestrator, and `backend/app/agent/voice.py` at 16 kHz used as fallback in `session_agent.py` & `bulk_visit.py`). Keep changes to Gradium SDK options synchronized across both.

---

### 4.5 Bulk After-Visit Upload & One-Shot Dossier Generation

- **Purpose**: Allows an installer returning from an on-site visit to upload one full visit audio recording and a batch of site photos in a single modal, automatically transcribing the recording, classifying every photo to its checklist point/slot, filling all 12 checklist points (including installer-technical points), and flagging risks in one shot.
- **Entry points**:
  - UI: `backoffice-frontend/src/office/v2/components/NewAuditModal.tsx` (Collection Mode = `Bulk After-Visit Upload`).
  - REST API: `POST /api/v1/media/upload` (parallel uploads) followed by `POST /api/v1/audits` with `mode: "bulk_upload"`, `bulk_audio_media_id`, and `bulk_photo_media_ids[]`.
- **Flow**:
  1. In `NewAuditModal.tsx → handleSubmit()`, the browser uploads the audio file (`role='homeowner_voice'`, `uploadedBy='installer'`) and all staged photos (`role='homeowner_photo'`) in parallel via `LivePlatformClient.uploadMedia()`.
  2. `NewAuditModal.tsx` calls `POST /api/v1/audits` with `mode="bulk_upload"` and the collected media IDs.
  3. `AgentOrchestrator.start_audit()` creates the installation, runs optional property enrichment, attaches all media records to the installation, and calls `backend/app/services/bulk_visit.py → process_bulk_after_visit()`.
  4. `process_bulk_after_visit()` executes 4 stages:
     - **Audio STT**: Transcribes `audio_item` via `VoiceMemoProcessor.transcribe_media()` (with `agent/voice.py → transcribe_audio()` fallback) and posts an installer `ChatMessage` containing the audio + transcript.
     - **Parallel photo classification**: Runs `_classify_and_inspect_photo()` across all photos via `asyncio.gather()` — OpenCV quality check + Gemini Vision (`_BulkPhotoInspectionOut`, choosing `point_id` + `slot_part_id` + observations, or `_guess_point_from_filename()` fallback) — and posts a `homeowner_photo` batch `ChatMessage` so the Photo Gallery populates automatically.
     - **Parallel checklist extraction & judging**: `_route_transcript_to_points()` splits sentences by `_POINT_KEYWORDS` (falling back to full transcript if ≤ 2000 chars), then runs `extract_point_answers()` + `judge_point()` concurrently for all 12 points.
     - **Cross-check, mirroring & flags**: Runs `run_cross_checks()`, `derive_photo_quality_checkbox()`, `mirror_filled_items()`, and `evaluate_flags()`, posts an assistant summary message, and returns `BulkVisitResult`.
  5. `AgentOrchestrator` persists the installation with `status = "submitted"` and `agent.state = "ready_for_review"`, skipping homeowner WS invites (`req.mode != "bulk_upload"`), and broadcasts `audit.created` to `/ws/platform`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant UI as NewAuditModal.tsx
    participant MED as routes/media.py
    participant AUD as routes/audits.py & AgentOrchestrator
    participant BULK as services/bulk_visit.py
    participant AI as Gradium STT + Gemini Vision/Extract

    par Upload visit files
        UI->>MED: POST /api/v1/media/upload (audio)
        UI->>MED: POST /api/v1/media/upload (N photos)
    end
    MED-->>UI: bulk_audio_media_id + bulk_photo_media_ids[]
    UI->>AUD: POST /api/v1/audits {mode: "bulk_upload", ...}
    AUD->>BULK: process_bulk_after_visit(audit, audio_item, photo_items)
    BULK->>AI: Transcribe audio (Gradium)
    par Classify & inspect photos
        BULK->>AI: _classify_and_inspect_photo() x N
    end
    par Extract & judge all 12 points
        BULK->>AI: extract_point_answers() + judge_point() x 12
    end
    BULK->>BULK: run_cross_checks() + mirror_filled_items() + evaluate_flags()
    BULK-->>AUD: BulkVisitResult
    AUD-->>UI: 201 AuditDetail (status=submitted, ready_for_review)
```
- **Data**: Reuses `installations`, `messages`, `media_objects`, `voice_transcriptions`. Request fields on `CreateAuditRequest`: `mode: "bulk_upload"`, `bulk_audio_media_id`, `bulk_photo_media_ids`.
- **External dependencies**: Gradium STT, Gemini Vision (`GEMINI_VISION_MODEL`, defaults to `gemini-2.5-flash` in `bulk_visit.py`!) and Gemini fast extraction (`GEMINI_FAST_MODEL`). Degrades to filename-keyword classification and regex heuristics offline.
- **State & side effects**: Creates 1–3 synthetic chat messages (audio+transcript, photo batch, summary), populates all 12 `PointCheck`s, flags, and media links in SQLite; does NOT notify the homeowner over `/ws/messaging`.
- **Error handling & edge cases**: Individual photo vision failures fall back to OpenCV + `_guess_point_from_filename()`. Unhandled bulk errors set `agent.state = "error"` and save `last_error` without aborting installation creation.
- **Tests**: Tested in `backend/tests/test_used_api_endpoints.py` and `backend/tests/test_ai_pipeline.py` — run with `cd backend && uv run pytest tests/test_used_api_endpoints.py -q`.
- **How to modify safely**: `bulk_visit.py` has its own `DEFAULT_VISION_MODEL` (`gemini-2.5-flash`) and `_POINT_KEYWORDS` map separate from `vision/inspector.py` and `session_agent.py`. When updating points or model defaults, update both files.

---

### 4.6 Property, 3D LoD2 Roof & Solar Intelligence

- **Purpose**: Automatically enriches each property address with geocoded coordinates, official Berlin ALKIS cadastre footprints, Berlin Umweltatlas building heights/roof shapes, German 3D LoD2 sloped roof planes (exact pitch, true sloped area, azimuth), EU PVGIS solar yield, optional Google Solar LiDAR, and 20 cm aerial orthophotos—feeding both the Solar & Roof tab and AI cross-checks.
- **Entry points**:
  - Automatic on audit creation: `AgentOrchestrator.start_audit()` (when `enrich_property=True` and `RSC_AUTO_ENRICH_PROPERTY=1`).
  - Automatic on UI load for pending audits & manual refresh: `SolarPropertyCard.tsx → triggerEnrich()`.
  - REST API (`backend/app/routes/audits.py`): `POST /api/v1/property/lookup`, `GET /api/v1/audits/{audit_id}/property`, `POST /api/v1/audits/{audit_id}/property/enrich`, `PATCH /api/v1/audits/{audit_id}/property`.
- **Flow**:
  1. `AgentOrchestrator.enrich_installation_property()` (or `lookup_property()` / `start_audit()`) calls `LivePropertyIntelService.enrich()` (`backend/app/services/property_intel.py`).
  2. Geocodes `address` via OpenStreetMap Nominatim (`_geocode_nominatim`) unless `(latitude, longitude)` are supplied.
  3. Runs 6 external lookups concurrently via `asyncio.gather(..., return_exceptions=True)`:
     - `_fetch_pvgis()` — EU JRC PVGIS v5.3 (`annual_yield_kwh_per_kwp`, optimal tilt/azimuth, elevation).
     - `_fetch_cadastre_footprint()` — Berlin GDI ALKIS WFS (polygon, `flat_footprint_m2`, `floors_above_ground`, `nearest_neighbour_m` via `compute_nearest_neighbour_distance_m()`).
     - `_fetch_berlin_building_heights()` — Berlin Umweltatlas `ua_gebaeudehoehen` WFS (`building_height_m`, official `roof_shape`).
     - `_fetch_lod2_roof_surfaces()` — German 3D LoD2 roof polygons via Lodapi; computes exact 3D sloped area, pitch, and azimuth per plane using Newell's method (`analyze_3d_roof_polygon()`).
     - `_fetch_google_solar()` — Optional Google Solar API LiDAR if `GOOGLE_SOLAR_API_KEY`/`GOOGLE_MAPS_API_KEY` is configured.
     - `_fetch_satellite_imagery()` — Berlin GDI TrueDOP 2024 WMS (20 cm orthophoto) or Esri World Imagery fallback.
  4. `recompute_roof_and_solar_metrics()` sums usable PV area (excluding steep north slopes `< 40°` from North when pitch ≥ 20°), estimates kWp (`0.21 kWp/m²`), max panel count (`2.0 m²/panel`), annual kWh, provenance-based error margins (LiDAR ±2°/5%/10%, LoD2 ±3°/8%/15%, assumed 35° ±15°/20%/25%), and generates `agent_context_summary`.
  5. `AgentOrchestrator._persist_enrichment_result()` saves the aerial image to `LocalObjectStore` + `media_objects`, attaches `media_id`/`image_url`, persists `property_metadata_json` in SQLite, and broadcasts `audit.state_changed`.
  6. Manual overrides via `PATCH /api/v1/audits/{audit_id}/property` call `patch_installation_property()`, recalculating metrics with `prefer_segments=False` when footprint/pitch are overridden.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant UI as SolarPropertyCard.tsx
    participant ORCH as AgentOrchestrator
    participant PROP as LivePropertyIntelService
    participant EXT as Nominatim + ALKIS + Heights + LoD2 + PVGIS + WMS
    participant DB as SQLiteStore & LocalObjectStore

    UI->>ORCH: POST /api/v1/audits/{id}/property/enrich
    ORCH->>PROP: enrich(address, lat, lon, fetch_imagery=true)
    PROP->>EXT: Geocode (Nominatim)
    par Concurrent geospatial lookups
        PROP->>EXT: PVGIS + Berlin ALKIS + Heights + German LoD2 + Imagery (+ Google Solar)
    end
    EXT-->>PROP: Raw polygons, 3D roof faces, solar yield, image bytes
    PROP->>PROP: analyze_3d_roof_polygon() & recompute_roof_and_solar_metrics()
    PROP-->>ORCH: PropertyEnrichmentResult
    ORCH->>DB: put_bytes(orthophoto) + save_installation_state(property_metadata)
    ORCH-->>UI: 200 AuditDetail (with property_metadata)
```
- **Data**: `PropertyMetadata` (`GeoLocation`, `RoofAnalysis`, `RoofSegmentEstimate[]`, `SolarPotential`, `SatelliteImagery`, `data_sources[]`, `errors[]`, `agent_context_summary`) stored in `installations.property_metadata_json`.
- **External dependencies**: Nominatim, Berlin GDI WFS/WMS, Lodapi (German LoD2), EU JRC PVGIS v5.3, Esri World Imagery, optional Google Solar API. All calls use a 10s `httpx.AsyncClient` timeout; individual source failures downgrade `status` to `"partial"` and record strings in `metadata.errors` without failing audit creation.
- **State & side effects**: Stores fetched orthophoto in `state/media/blobs/` + `thumbs/`; updates `installations.property_metadata_json`; feeds `pv_roof_pitch` pre-fill in `SiteCheckSessionAgent` and cross-checks (`flag_pv_size_exceeds_roof`, `flag_neighbour_distance_mismatch`).
- **Error handling & edge cases**: If geocoding fails, returns `status="failed"`. Berlin-specific WFS/WMS services gate on `is_in_berlin(lat, lon)` (`BERLIN_BBOX`), and LoD2 gates on `is_in_germany(lat, lon)`.
- **Tests**: `backend/tests/test_property_lod2.py` — run with `cd backend && uv run pytest tests/test_property_lod2.py -q`.
- **How to modify safely**: Keep pure geometry math (`analyze_3d_roof_polygon`, `recompute_roof_and_solar_metrics`) decoupled from `httpx` so unit tests stay fast and offline. Inject stub `PropertyIntelProvider` via `create_app(property_service=...)` in API tests.

---

### 4.7 Installer Backoffice Workspace, Reviews, Scheduled Calls & Decisions

- **Purpose**: Provides installers with a live operations dashboard, clustered Leaflet map + filterable project split view, per-project dossier workspace (Checklist, Photo Gallery, Chat, Solar & Roof, 3D Site Tour, Flags & Audit), manual pause/resume, direct chat/nudge, follow-up requests (`request-more`), and final decision workflows (`approve`, `call`, `visit`) with revert and homeowner call confirmation.
- **Entry points**:
  - UI: `backoffice-frontend/src/office/v2/BackofficePlatform.tsx` (routes `/office`, `/office/projects`, `/office/projects/:auditId`), state managed by `backoffice-frontend/src/office/v2/hooks/useAuditsWorkspace.ts`, command palette (`Cmd/Ctrl+K`, `G D/P/3/E` chords), `ProjectMap.tsx`, `ProjectWorkspace.tsx`, `ProjectHeader.tsx`.
  - REST & WS API (`backend/app/routes/audits.py`): `GET /api/v1/audits`, `POST /api/v1/audits`, `GET /api/v1/audits/{id}`, `GET /api/v1/audits/{id}/state`, `PATCH /api/v1/audits/{id}`, `PATCH /api/v1/audits/{id}/items/{item_id}`, `POST /api/v1/audits/{id}/request-more`, `POST /api/v1/audits/{id}/messages`, `POST /api/v1/audits/{id}/nudge`, `POST /api/v1/audits/{id}/decision`, `POST /api/v1/audits/{id}/decision/revert`, `WS /ws/platform`.
- **Flow**:
  1. `useAuditsWorkspace.ts` loads all audits (`GET /api/v1/audits?status=all&sort=updated_desc`) and online phones (`GET /api/v1/messaging/online-phones`), subscribes to `WS /ws/platform?token=...` via `LivePlatformClient.subscribe()`, and runs a 15s fallback visibility-aware poll.
  2. Live WS events (`audit.created`, `audit.state_changed`, `checklist.point_updated`, `audit.message_added`, `audit.flags_updated`, `homeowner.presence_changed`) patch React state in real time; `audit.state_changed` also debounces (250 ms) a full `getAudit()` sync for the open project.
  3. **Request More**: Installer clicks request-more on specific points → `POST /api/v1/audits/{id}/request-more` → `AgentOrchestrator.handle_request_more()` reopens those points as `needs_more`, sets `status = "more_requested"`, invokes `SiteCheckSessionAgent.handle_request_more()`, synthesizes agent voice, and pushes the follow-up message to the homeowner.
  4. **Direct Message / Nudge / Pause**: `PATCH /api/v1/audits/{id}` pauses/resumes the AI agent; `POST /api/v1/audits/{id}/messages` and `/nudge` inject installer messages (sanitizing raw operator phone numbers to `"Reonic Engineer"` via `_resolve_installer_sender_name()`).
  5. **Decisions & Scheduled Call Loop**:
     - `POST /api/v1/audits/{id}/decision` records `Decision(by, at, choice, note)` and sets status to `approved`, `call`, or `visit`.
     - If `choice == "call"`, `routes/audits.py → submit_decision()` automatically sends a scheduled-call message to the homeowner with two quick-reply buttons: `Accept scheduled call` and `Reject scheduled call`.
     - When the homeowner replies with accept/reject, `AgentOrchestrator.handle_homeowner_message()` intercepts it BEFORE the AI checklist agent (`orchestrator.py:568–675`), updates audit status to `call_confirmed` or `call_rejected`, and sends an automated confirmation reply.
     - `POST /api/v1/audits/{id}/decision/revert` clears `decision`, restoring status to `submitted` (if all points complete) or `in_progress`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant BO as backoffice-frontend (ProjectHeader)
    participant API as routes/audits.py
    participant ORCH as AgentOrchestrator
    participant HUB as WsHub
    participant HO as clientchat-frontend

    BO->>API: POST /api/v1/audits/{id}/decision {choice: "call", by}
    API->>API: Create scheduled-call ChatMessage w/ Accept/Reject quick_replies
    API->>HUB: send_to_phone(message.received + thread.updated)
    API->>HUB: broadcast_platform(audit.message_added + audit.state_changed)
    HUB-->>HO: Show scheduled call message + quick replies
    HO->>ORCH: WS message.send {text: "Accept scheduled call"}
    Note over ORCH: Intercepted before checklist AI agent
    ORCH->>HUB: send_to_phone(ack + confirmation) & broadcast_platform(status=call_confirmed)
    HUB-->>BO: Update audit badge to Call Confirmed
```
- **Data**: SQLite `installations` table (`status`, `installer_note`, `requested_point_ids_json`, `checklist_json`, `agent_state_json`, `flags_json`, `decision_json`, `session_version`, `unread_by_homeowner_count`). Valid `AuditStatus` values: `pending_contact`, `in_progress`, `submitted`, `more_requested`, `approved`, `call`, `call_confirmed`, `call_rejected`, `visit`.
- **External dependencies**: Esri ArcGIS map tiles (Light Gray + World Imagery) in `ProjectMap.tsx` (Leaflet + Supercluster).
- **State & side effects**: Mutates `installations` and `messages`, increments `session_version`, pushes WS events to both `/ws/platform` and `/ws/messaging`, stores sidebar collapse preference in `localStorage['rsc_sidebar_collapsed_v2']`.
- **Error handling & edge cases**: Missing audit or item returns `404`; empty direct message returns `422`. `LivePlatformClient` retries initial `refreshAudits()` once after 400 ms on transient failure (skipping retry on `401`).
- **Tests**: `backend/tests/test_backend_api.py`, `backend/tests/test_used_api_endpoints.py` — run with `cd backend && uv run pytest tests/test_backend_api.py -q`.
- **How to modify safely**: When changing `AuditStatus` literals, update `backend/app/models.py`, `OPEN_STATUSES`/`CLOSED_STATUSES` in `backend/app/store/database.py`, `backoffice-frontend/src/api/contracts.ts`, `clientchat-frontend/src/api/contracts.ts`, and `backoffice-frontend/src/office/v2/utils/formatters.ts`.

---

### 4.8 3D House Tour Reconstruction & SparkJS Splat Viewer (3DGS / SPZ v2)

- **Purpose**: Reconstructs interactive 3D Gaussian Splatting (`.spz` Niantic SPZ v2) room models from smartphone walkthrough videos so installers can orbit rooms in WebGL2 (`@sparkjsdev/spark`), jump between camera presets, inspect 3D risk pins, and verify VDE clearances—supporting both live GCP Cloud Run L4 GPU jobs and an out-of-the-box `local_demo` mode.
- **Entry points**:
  - UI: `backoffice-frontend/src/office/Scene3DPage.tsx` (route `/office/3d`) and `ProjectWorkspace.tsx` (`3D Site Tour` tab) rendering `HouseTourPanel.tsx` and `SplatViewer.tsx`.
  - REST & SSE API (`backend/app/routes/scenes3d.py`): `GET /api/v1/scenes3d/config`, `GET /api/v1/audits/{audit_id}/scenes3d`, `POST /api/v1/audits/{audit_id}/scenes3d/upload-url`, `PUT|POST /api/v1/scenes3d/jobs/{job_id}/upload`, `POST /api/v1/scenes3d/jobs/{job_id}/start`, `GET /api/v1/scenes3d/jobs/{job_id}`, `GET /api/v1/scenes3d/jobs/{job_id}/progress`, `GET /api/v1/scenes3d/jobs/{job_id}/events` (SSE), `POST /api/v1/scenes3d/jobs/{job_id}/webhook`, `GET /api/v1/scenes3d/jobs/{job_id}/asset/{filename}`.
- **Flow**:
  1. `HouseTourPanel.tsx` loads config (`fetchScene3DConfig()`) and existing scenes (`listAuditScenes3D(auditId)`). On the backend, `Scene3DService.list_scenes()` auto-seeds `s3d_demo_becker_utility` (`ensure_demo_scene()`) with a real procedurally generated Niantic SPZ v2 utility room (`generate_demo_room_spz()` + `pack_spz_v2()`) when requested.
  2. For a new scan, installer selects a `.mp4`/`.mov`/`.webm` video, zone name, and preset (`fast` = AnySplat, `quality` = DA3 Metric + gsplat) in `HouseTourPanel.tsx → handleStartUploadAndReconstruct()`.
  3. Frontend calls `POST /api/v1/audits/{id}/scenes3d/upload-url` → `Scene3DService.create_upload_session()`. In `gcp` mode it issues a GCS V4 signed `PUT` URL (falling back to the FastAPI proxy if ADC lacks signing permissions); in `local_demo` mode it returns `/api/v1/scenes3d/jobs/{job_id}/upload`.
  4. `uploadVideoToSignedUrl()` streams the video via `XMLHttpRequest` with live upload progress, then calls `POST /api/v1/scenes3d/jobs/{job_id}/start`.
  5. `Scene3DService.start_reconstruction()`:
     - **`gcp` mode**: Dispatches Cloud Run Jobs v2 API (`_start_gcp_cloud_run_job()`) passing job env vars to `infra/gcp-3dgs/worker/reconstruct.py`. Worker extracts sharp keyframes, runs 3DGS (`anysplat` / `da3_gsplat` / `pointcloud_fallback`), compresses to `.spz`, writes `progress.json`/`metadata.json`/`scene.spz` to GCS, and posts webhooks to `POST /api/v1/scenes3d/jobs/{job_id}/webhook`. Even without a public webhook URL, `Scene3DService._sync_gcp_job_from_gcs()` polls GCS (`metadata.json`, `error.json`, `progress.json`) and Cloud Run Executions API transparently on read!
     - **`local_demo` mode**: Spawns an async task (`_run_local_demo_pipeline()`) that extracts up to 3 OpenCV video frames (`_extract_video_frames()`), blends frame textures onto the procedural SPZ v2 utility room, writes `thumbnail.jpg` and `scene.spz`, and steps through `extracting_frames` → `reconstructing_3dgs` → `compressing_spz` → `ready`.
  6. `HouseTourPanel.tsx` polls `GET /api/v1/scenes3d/jobs/{job_id}` every 1.5s while any job is in-flight (the backend also exposes `GET /events` SSE streaming). Once `status == "ready"`, `SplatViewer.tsx` loads `scene_url` into Three.js + SparkJS (`SparkRenderer`, `SplatMesh`), computes robust p5–p95 bounds (`computeRobustSplatBounds()`), and renders interactive camera presets, risk pins, and metric rulers.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant UI as HouseTourPanel / SplatViewer
    participant API as routes/scenes3d.py & Scene3DService
    participant GCS as GCS / Local state/scenes_3d
    participant RUN as Cloud Run L4 Worker (or local_demo task)

    UI->>API: POST /api/v1/audits/{id}/scenes3d/upload-url {zone_name, preset, filename}
    API-->>UI: {job_id, upload_url, upload_method: "PUT"}
    UI->>GCS: PUT raw video bytes (XHR w/ progress)
    UI->>API: POST /api/v1/scenes3d/jobs/{job_id}/start
    API->>RUN: Trigger Cloud Run Job (gcp) or asyncio task (local_demo)
    API-->>UI: Scene3DJob (status=queued)
    loop Every 1.5s while in-flight
        UI->>API: GET /api/v1/scenes3d/jobs/{job_id}
        API->>GCS: _sync_gcp_job_from_gcs() (progress.json / metadata.json)
        API-->>UI: Scene3DJob (progress_pct, stage_message, progress_detail)
    end
    RUN-->>API: POST /api/v1/scenes3d/jobs/{job_id}/webhook (optional, secret-verified)
    UI->>API: GET /api/v1/scenes3d/jobs/{job_id}/asset/scene.spz?token=...
    API-->>UI: Gzipped Niantic SPZ v2 binary -> SplatViewer WebGL2
```
- **Data**: JSON file store `state/scenes_3d/jobs.json` (atomic temp-file replace under `threading.Lock`) + per-job folders `state/scenes_3d/{job_id}/` containing video, `thumbnail.jpg`, `scene.spz`. Models in `backend/app/services/scene3d.py`: `Scene3DJob`, `Scene3DProgressDetail`, `CameraPreset`, `RiskPin3D`, `MetricRuler3D`.
- **External dependencies**: In `gcp` mode: `google-cloud-storage`, `google-auth`, Cloud Run Jobs v2 API, GCS buckets (`GCP_3DGS_RAW_BUCKET`, `GCP_3DGS_SCENES_BUCKET`). Note: `google-cloud-storage` and `google-auth` are imported lazily and are NOT listed in `backend/pyproject.toml`! Frontend `scenes3dClient.ts` also includes a full in-browser demo simulator fallback when backend is unreachable or in mock mode.
- **State & side effects**: Writes up to 500 MiB videos and `.spz` binaries to `state/scenes_3d/`; transparently downloads and caches remote GCS `.spz` assets on disk inside `resolve_asset_path()`.
- **Error handling & edge cases**:
  - Strict path-traversal validation (`SAFE_ID_RE`, `SAFE_FILENAME_RE`, `candidate.is_relative_to(job_dir)`).
  - Webhook authentication checks `X-Webhook-Secret`, `X-Scene3D-Webhook-Secret`, `X-Scene3D-Secret`, or `Authorization: Bearer` via `hmac.compare_digest` when `GCP_3DGS_WEBHOOK_SECRET` is set.
  - Note: Frontend `HouseTourPanel.tsx` caps uploads at `350 MB` (`DEMO_CONFIG.max_video_mb`), whereas backend `MAX_VIDEO_UPLOAD_BYTES` is `500 MiB`.
- **Tests**: `backend/tests/test_scenes3d.py` — run with `cd backend && uv run pytest tests/test_scenes3d.py -q`.
- **How to modify safely**:
  - `Scene3DService` is lazily attached to `app.state.scene3d_service` in `routes/scenes3d.py → get_scene3d_service()` (not inside `AppContainer`).
  - `scenes3dClient.ts` translates field-name differences (`progress_pct` ↔ `progress`, `stage_message` ↔ `stage_label`, `pin_id` ↔ `id`, `note` ↔ `description`) inside `normalizeJob()`. Keep that adapter updated if changing backend response schemas.
  - > ⚠️ Unverified: The GPU ML reconstruction backends inside `infra/gcp-3dgs/worker/reconstruct.py` (`anysplat`, `da3_gsplat`, `pointcloud_fallback` below line 100) and `infra/gcp-3dgs/terraform/` were not executed or read line-by-line during this audit.

---

### 4.9 Telemetry, PII Masking & ClickHouse OTLP Observability

- **Purpose**: Exports PII-masked distributed traces, structured logs, and latency metrics (FastAPI requests, agent turns, Gemini LLM calls, OpenCV/Gemini vision inspections, Gradium STT/TTS) to ClickHouse Cloud via OTLP HTTP, plus optional non-blocking ClickHouse SQL inserts into `rsc_events`.
- **Entry points**:
  - Initialization: `backend/app/main.py → create_app()` calls `init_telemetry(application)` and `lifespan()` calls `flush_telemetry()`.
  - Health status: `GET /health` returns `get_telemetry_status()` (redacting secrets).
  - Instrumentation call sites: `backend/app/agent/session_agent.py`, `backend/app/agent/llm.py`, `backend/app/agent/voice.py`, `backend/app/vision/inspector.py`.
- **Flow**:
  1. `init_telemetry(app)` calls `resolve_telemetry_config()`, which detects OTLP endpoints (`OTEL_EXPORTER_OTLP_ENDPOINT` or `.otel.` / port `4317`/`4318` in `CLICKHOUSE_HOST`) and separate SQL hosts (`CLICKHOUSE_SQL_HOST` or non-OTLP `CLICKHOUSE_HOST`).
  2. Automatically disables export during `pytest` (`PYTEST_CURRENT_TEST` set unless `RSC_TELEMETRY_ALLOW_IN_TESTS=true`) or when `OTEL_SDK_DISABLED=true` / `RSC_TELEMETRY_ENABLED=false`.
  3. Sets up `TracerProvider` (`/v1/traces`), `LoggerProvider` (`/v1/logs`) + `_MaskedOtelLogHandler` attached to Python logger `app` (INFO+), `MeterProvider` (`/v1/metrics`) with instruments `rsc.analytics.events`, `rsc.turn.duration_ms`, `rsc.llm.duration_ms`, `rsc.vision.duration_ms`, and `FastAPIInstrumentor.instrument_app(app)`.
  4. `emit_analytics_event()` runs `mask_pii()` (redacting IBANs, meter serials `1XXX...`, DOBs, international phone numbers), attaches a span event, emits an OTLP LogRecord, increments metrics, and optionally spawns a daemon thread (`_insert_clickhouse_sql_async`) to `CREATE TABLE IF NOT EXISTS rsc_events` and insert rows.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant APP as FastAPI / Agent / Vision / LLM
    participant TEL as backend/app/telemetry.py
    participant OTLP as ClickHouse OTLP (/v1/traces,logs,metrics)
    participant SQL as ClickHouse SQL (rsc_events, optional)

    APP->>TEL: emit_analytics_event(event_type, audit_id, latency_ms, payload)
    TEL->>TEL: mask_pii(payload) [IBAN, Meter, DOB, Phone]
    TEL->>OTLP: BatchSpanProcessor / BatchLogRecordProcessor / PeriodicMetricReader
    opt sql_host configured
        TEL->>SQL: Daemon thread clickhouse_connect.insert("rsc_events", ...)
    end
```
- **Data**: ClickHouse table `rsc_events (ts DateTime, event_type String, audit_id String, point_id String, latency_ms Float32, payload String) ENGINE = MergeTree() ORDER BY (ts, audit_id)`.
- **External dependencies**: `opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-http`, `opentelemetry-instrumentation-fastapi`, `clickhouse-connect`. All export calls catch exceptions and never block or fail request handling.
- **State & side effects**: Process-wide singleton `_RUNTIME` in `telemetry.py`; attaches `_MaskedOtelLogHandler` to Python `logging.getLogger("app")`.
- **Error handling & edge cases**: Timeouts are tightly bounded (2s connect, 3–5s export, `query_retries=0`). `record_span_exception()` masks PII in exception messages before recording on spans.
- **Tests**: `backend/tests/test_telemetry.py` — run with `cd backend && uv run pytest tests/test_telemetry.py -q`.
- **How to modify safely**: Always pass untrusted homeowner/installer text through `mask_pii()` before adding custom span attributes or log payloads. In tests that inspect telemetry, call `shutdown_telemetry()` in teardown to reset `_RUNTIME`.

---

### 4.10 Evaluation Harness (Point Cases & Simulated Homeowners)

- **Purpose**: Quantifies AI pipeline accuracy (verdict accuracy, missing-item recall, retake precision, value accuracy, flag recall, decision accuracy, median turn latency) across deterministic point cases and 6 end-to-end simulated homeowner personas.
- **Entry points**:
  - CLI point cases: `cd backend && uv run python ../eval/run_point_cases.py [--llm] [--real-photos]`
  - CLI full benchmark: `cd backend && uv run python ../eval/simulate.py [--llm]`
  - Backoffice UI: `backoffice-frontend/src/office/EvalPage.tsx` (route `/office/eval`).
- **Flow**:
  1. `eval/run_point_cases.py → run_point_cases()` loads `eval/point_cases/cases.yaml`, generates synthetic OpenCV images (`_make_synthetic_image`: `dark`, `blurry`, crisp) or loads `mock_photo_check` / real Reonic photos (`data/`), runs `inspect_photo()` → `extract_point_answers()` → `judge_point()` → `evaluate_flags()`, and scores KPIs + failure records.
  2. `eval/simulate.py → run_all_evals()` calls `run_point_cases()`, loads 6 scenarios from `eval/truth_sheets.py → build_truth_sheets()` (Becker, Fischer, Hoffmann × `accurate`/`sloppy` personas), drives `SiteCheckSessionAgent` in a loop up to 30 turns (`simulate_one()`), computes suggested decisions (`approve`/`call`/`visit`) against `TruthSheet.expected_decision`, and writes `eval/results/latest.json`.
  3. **UI Disconnect**: `backoffice-frontend/src/office/EvalPage.tsx` currently imports static `fixtureEvalLatest` (`fixtures/eval_latest.json`) rather than fetching `eval/results/latest.json` from the backend!
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant CLI as eval/simulate.py
    participant PC as eval/run_point_cases.py
    participant SA as SiteCheckSessionAgent
    participant OUT as eval/results/latest.json

    CLI->>PC: run_point_cases(use_llm=false)
    PC->>PC: inspect_photo -> extract_point_answers -> judge_point -> evaluate_flags
    PC-->>CLI: point_cases KPIs & failures[]
    loop 6 TruthSheet personas
        CLI->>SA: start_session() + handle_homeowner_message() x turns
        SA-->>CLI: Final checklist + flags
    end
    CLI->>OUT: Write JSON benchmark report
```
- **Data**: `eval/point_cases/cases.yaml`, `eval/truth_sheets.py`, `eval/results/latest.json`, `fixtures/eval_latest.json`.
- **External dependencies**: None in default offline mode; optional Gemini API with `--llm` and local Reonic photos (`data/`) with `--real-photos`.
- **State & side effects**: Overwrites `eval/results/latest.json`; creates temporary synthetic JPEGs inside `tempfile.TemporaryDirectory()`.
- **Error handling & edge cases**: Uses `unittest.mock.patch` on `app.agent.session_agent.inspect_photos_parallel` and `Path.exists` inside `simulate_one()` to feed pre-defined `PhotoCheck` fixtures cleanly.
- **Tests**: `eval/run_point_cases.py` and `eval/simulate.py` themselves serve as the evaluation suite (also covered indirectly by `backend/tests/test_ai_pipeline.py`).
- **How to modify safely**: To wire live eval results into `/office/eval`, add a backend route serving `eval/results/latest.json` (or update `fixtures/eval_latest.json`) and update `EvalPage.tsx` to fetch it with `fixtureEvalLatest` as fallback.

---

## 5. Cross-Cutting Concerns

| Concern | Implementation & Conventions |
| :--- | :--- |
| **Auth & Permissions** | Two distinct auth domains: **(1) Backoffice users** use Vonage 2FA Bearer tokens (`users` / `user_sessions`, validated by `require_backoffice_user` or `require_backoffice_user_or_query_token` in `backend/app/deps.py`); **(2) Homeowners** use phone-registration `session_token` (`homeowners` table) passed in `/ws/messaging?phone=&token=` or `X-Homeowner-Token` on `POST /api/v1/audits`. Media upload/download (`/api/v1/media/*`) and voice routes (`/api/v1/voice/*`) are unauthenticated so both apps can stream attachments directly. CORS currently allows `*` (`main.py:67–73`). |
| **Validation** | All REST/WS payloads use Pydantic v2 models in `backend/app/models.py` (and `services/scene3d.py`). E.164 phones use `normalize_e164_phone()` for auth; demo homeowner phones use lenient `normalize_phone_number()`. WS frames validate against `WsFrame` and per-event payload models, returning structured `WsErrorPayload` frames instead of dropping connections. |
| **Logging & Telemetry** | Python `logging` under `app.*` namespace; INFO+ logs are forwarded to ClickHouse OTLP through `_MaskedOtelLogHandler` (`telemetry.py`). Always mask PII via `mask_pii()` (IBAN, meter numbers, DOBs, phone numbers). |
| **Error Handling** | Services raise domain exceptions (`VerifyError` subclasses, `Scene3DError` subclasses, `VoiceTranscriptionError`, `KeyError`/`LookupError`/`PermissionError`), and route handlers translate them to exact HTTP status codes (`400`, `401`, `403`, `404`, `409`, `410`, `413`, `422`, `429`, `502`, `503`). AI/property/voice failures degrade gracefully rather than breaking chat turns. |
| **Caching** | (1) Gemini Vision results cached in memory (`_MEM_CACHE`) and disk (`backend/cache/vision/{sha24}_{point_id}.json`); (2) Tavily guidance URLs cached in `backend/cache/tavily_guidance.json`; (3) Agent TTS WAVs cached in memory (`VoiceMemoProcessor._tts_cache`) and disk (`backend/cache/tts/`); (4) Media endpoints set `Cache-Control: public, max-age=3600` + `ETag`. |
| **Dual Mock / Live Frontend Mode** | Both frontends implement `PlatformClient` / `MessagingClient` with `Live*` and `Mock*` implementations (`src/api/index.ts`). Mock mode syncs across browser tabs via `BroadcastChannel('reonic-mock-bus')` + `localStorage`. Mode precedence in code: `?api=mock\|live` → `localStorage` → `VITE_API_MODE` → `'live'`. |
| **CI / Security** | `.github/workflows/aikido.yml` runs Aikido Release Gated Scan (`--fail-on-sast-scan --fail-on-iac-scan --fail-on-secrets-scan`) on every push to `main`. |

---

## 6. Conventions & Rules for Agents

### Code Style, Naming & Patterns

- **ID prefixes**: Every entity uses a typed prefix (`backend/app/store/database.py`, `backend/app/services/scene3d.py`):
  - `aud_` (installation/audit), `thr_` (thread), `msg_` (message), `med_` (media), `ho_` (homeowner), `usr_` (backoffice user), `ses_` (user session), `chl_` (OTP challenge), `trn_` (voice transcription), `s3d_` (3D scene job), `evt_` (WS frame).
- **Frozen shared contracts**: `backend/app/models.py` is the source of truth; mirror changes into `backoffice-frontend/src/api/contracts.ts` and `clientchat-frontend/src/api/contracts.ts`. Verify contract alignment with `backend/tests/test_used_api_endpoints.py`.
- **Dependency injection for testability**: `create_app()` in `backend/app/main.py` accepts optional `settings`, `agent`, `property_service`, `voice_service`, and `verify_service` overrides (all backed by `typing.Protocol` interfaces). Example pattern from `backend/tests/test_auth.py`:
  ```python
  app = create_app(settings=test_settings, agent=DummySessionAgent(), verify_service=FakeVerify())
  ```
- **Per-audit concurrency serialization**: Every state-mutating orchestrator operation acquires `async with self._lock_for(audit_id):` (`backend/app/services/orchestrator.py:101–106`) and re-reads the installation inside the lock. Follow this pattern for any new multi-step audit mutation.
- **Atomic file writes**: JSON/binary artifacts in `Scene3DService` (`scene3d.py:1745–1750`) write to a `.tmp` sibling and call `tmp_file.replace(target)` to prevent torn reads.
- **Real-time WS updates**: Any route mutating an installation should broadcast `audit.state_changed` (and `checklist.point_updated` / `audit.message_added` / `audit.flags_updated` as applicable) via `container.hub.broadcast_platform(...)` and `thread.updated` via `container.hub.send_to_phone(...)`.

### Things to Never Do

1. **Never overwrite installer-locked items** (`item.source == "installer"`) in AI extraction, derivation, cross-checks, or mirroring (`judge.py:41`, `schema.py:967`, `crosscheck.py:77`).
2. **Never ask homeowners installer-only checklist points** (`audience == "installer"` in `points.yaml`) — safety rule (roof pitch climbing, electrical technicals).
3. **Never log unmasked PII** (IBANs, meter serial numbers, dates of birth, phone numbers) or commit `.env`, `state/`, or `data/` files (enforced by `.gitignore` and Aikido CI).
4. **Never display raw operator phone numbers** to homeowners as the installer chat sender name (always route through `_resolve_installer_sender_name()` in `backend/app/routes/audits.py`).
5. **Never edit generated build output** (`dist/`), lockfiles carelessly, or `backend/cache/` artifacts by hand.
6. **Never break the `backend/tests/test_used_api_endpoints.py` static route check**: every `/api/v1/...` or `/ws/...` string referenced in either frontend must match a registered FastAPI route.

### Definition of Done

Before considering any change complete, verify:
1. `cd backend && uv run pytest -q` passes (all 10 test suites, including `test_used_api_endpoints.py`).
2. `cd backoffice-frontend && npm run build` passes (`tsc -b` + Vite production bundle).
3. `cd clientchat-frontend && npm run build` passes (`tsc -b` + Vite production bundle).
4. If AI pipeline / checklist rules changed: `cd backend && uv run python ../eval/run_point_cases.py` shows no unexpected regressions.
5. No secrets, `.env` edits, or runtime `state/` files are staged for commit.

---

## 7. Gotchas & Known Issues

1. **Default Gemini model mismatch across modules**: `backend/app/agent/llm.py:25–26` and `backend/app/vision/inspector.py:33` default `GEMINI_FAST_MODEL` / `GEMINI_JUDGE_MODEL` / `GEMINI_VISION_MODEL` to `"gemini-3.8-flash"`, whereas `backend/app/services/bulk_visit.py:58` defaults `GEMINI_VISION_MODEL` to `"gemini-2.5-flash"`. Set explicit env vars in `.env` if targeting a specific Gemini model.
2. **`.env.example` vs `config.py` naming drift**: `.env.example` lists `DATA_DIR`, `STATE_DIR`, `CACHE_DIR`, `APP_BASE_URL`, `BACKEND_PORT`, and `LANGFUSE_*`, none of which are read by `backend/app/config.py` (which actually reads `RSC_DATA_DIR`, `RSC_DB_PATH`, `RSC_MEDIA_DIR`, `RSC_AGENT_MODE`, etc.).
3. **API mode precedence comment vs implementation**: The header comments in `backoffice-frontend/src/api/index.ts` and `clientchat-frontend/src/api/index.ts` describe outdated precedence/defaults, while the actual `getApiMode()` function in BOTH apps uses `?api=` → `localStorage` → `VITE_API_MODE` → `'live'`. Switching modes in `localStorage` overrides `npm run dev:mock`'s `VITE_API_MODE=mock`!
4. **Static Phase 0 fixture pages still in `backoffice-frontend`**:
   - `/home/:token` (`backoffice-frontend/src/home/HomeCheckPage.tsx`) is a static Phase 0 preview reading `fixtureInProgress` (not wired to the backend; real homeowner chat lives in `clientchat-frontend`).
   - `/office/eval` (`backoffice-frontend/src/office/EvalPage.tsx`) renders static `fixtures/eval_latest.json` (`fixtureEvalLatest`), NOT `eval/results/latest.json` produced by `eval/simulate.py`.
5. **Unused v2 workspace mutation props**: `ProjectWorkspace.tsx:62–63` receives `onUpdateNote` and `onPatchItem` from `BackofficePlatform.tsx` and aliases them to `_onUpdateNote` / `_onPatchItem` without rendering inline editors, even though `PATCH /api/v1/audits/{id}` and `PATCH /api/v1/audits/{id}/items/{item_id}` are live on the backend.
6. **Duplicated API contract/client folders & leftover `frontend/` directory**: `backoffice-frontend/src/api/` and `clientchat-frontend/src/api/` maintain separate copies of `contracts.ts`, `live/`, and `mock/`—edits to shared contracts must be synced to both. The top-level `frontend/` directory only contains a stale `.vite/` cache folder (not an active app).
7. **Two separate Gradium STT/TTS implementations**: `backend/app/services/voice_memo.py` (24 kHz WAV, SQLite-tracked, in-memory TTS cache) vs. `backend/app/agent/voice.py` (16 kHz WAV, disk TTS cache in `backend/cache/tts/`).
8. **Optional GCP packages omitted from `backend/pyproject.toml`**: Live `gcp` 3DGS mode imports `google.cloud.storage` and `google.auth` lazily in `backend/app/services/scene3d.py`; they are not installed by `uv sync` unless added manually.
9. **Inline SQLite schema drop migrations**: `SQLiteStore._ensure_migrations()` (`database.py:450–471`) drops legacy `deadline_at` and `mismatch_json` columns on startup if an older `state/app.db` is opened. Note that `README.md` and `docs/API_INTERFACE_SCHEMA.md` still mention `deadline_at` and `mismatch`, which have been removed from the active backend/backoffice schema.
10. **Video upload limit mismatch**: Frontend `HouseTourPanel.tsx` enforces `350 MB` (`DEMO_CONFIG.max_video_mb`), while backend `scene3d.py` allows `500 MiB`.
11. **Pre-existing strict TypeScript errors in `backoffice-frontend`**: `npm run build` (`tsc -b`) currently reports unused-symbol/import errors (`TS6133`, `TS6196`, `TS2307`) in `backoffice-frontend/src/office/v2/components/Sidebar.tsx`, `ProjectHeader.tsx`, `FilterToolbar.tsx`, and `ProjectMap.tsx` (whereas `clientchat-frontend`'s `npm run build` passes cleanly).

---

## 8. Glossary

| Term | Meaning & Code Mapping |
| :--- | :--- |
| **Audit / Installation** | A single homeowner site-check dossier (DB table `installations`, API `/api/v1/audits/*`, Pydantic `AuditDetail` / `AuditSummary`). `audit_id` (`aud_...`) and `installation_id` are synonyms. |
| **Thread** | 1:1 WhatsApp-style chat conversation linked to an installation (`thr_...`, `ThreadSummary` in `models.py`). |
| **Point (`Point` / `PointCheck`)** | A logical conversation step grouping 1–8 related Reonic checklist items (`backend/app/checklist/points.yaml`, 9 interactive + 3 installer-only). |
| **Item (`ChecklistItem` / `FilledItem`)** | Individual Reonic form field (`Radio`, `Checkbox`, `Image`, `Freetext`, etc.) defined in `backend/app/checklist/schema.py`. |
| **Derive rule** | Deterministic function computing a `FilledItem` directly from verified photo observations (`backend/app/checklist/derive.py`, e.g., `meter_cabinet_replacement_from_photo`). |
| **Mirroring** | Automatic copying of duplicate answers across Reonic blocks (e.g., PV vs. HP Grid Registration meter number/DOB) via `build_mirror_map()` & `mirror_filled_items()` (`schema.py`). |
| **Flag (`Flag`)** | Domain technical/safety alert (`low`/`medium`/`high`, `needs_site_visit`, optional `guidance_url`) evaluated by `backend/app/checklist/flags.py` against `rules.yaml`. |
| **HAK** | *Hausanschlusskasten* — main electrical service connection box (`grid_connection_box` point; must be photographed closed with fuse rating sticker visible). |
| **SLS / ÜSS / §14a / VDE-AR-N 4100** | German electrical grid compliance terms (selective main switch, surge protection, controllable load reduced grid fees, German meter cabinet standard) referenced in flags, checklist items, and 3D risk pins. |
| **LoD2 / ALKIS / TrueDOP / PVGIS** | Open German/EU geospatial datasets used by `backend/app/services/property_intel.py` for 3D roof faces, cadastre building footprints, 20 cm Berlin aerial orthophotos, and solar yield. |
| **3DGS / SPZ v2** | 3D Gaussian Splatting scenes compressed into Niantic's gzipped binary `.spz` v2 format (`backend/app/services/scene3d.py`, rendered via `@sparkjsdev/spark` in `SplatViewer.tsx`). |
| **Interface 1 / Interface 2** | Frozen architectural split from `docs/API_INTERFACE_SCHEMA.md`: Interface 1 = Homeowner Messaging App (`clientchat-frontend` ↔ `/api/v1/messaging/*`, `/ws/messaging`); Interface 2 = Auditor Platform (`backoffice-frontend` ↔ `/api/v1/audits/*`, `/ws/platform`). |
| **TruthSheet** | Ground-truth simulated homeowner scenario (`backend/app/models.py → TruthSheet`, `eval/truth_sheets.py`) pairing facts, photos, persona (`accurate`/`sloppy`), and `expected_decision`. |
