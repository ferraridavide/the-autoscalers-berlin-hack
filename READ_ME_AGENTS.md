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
  - [4.9 Telemetry, PII Masking & ClickHouse Hybrid OLAP Observability](#49-telemetry-pii-masking--clickhouse-hybrid-olap-observability)
  - [4.10 Evaluation Harness (Point Cases & Simulated Homeowners)](#410-evaluation-harness-point-cases--simulated-homeowners)
  - [4.11 Canonical Audit JSON Export & Per-Service API Keys](#411-canonical-audit-json-export--per-service-api-keys)
  - [4.12 Standalone Engineering DevBlog & Single-Origin Nginx Deployment](#412-standalone-engineering-devblog--single-origin-nginx-deployment)
- [5. Cross-Cutting Concerns](#5-cross-cutting-concerns)
- [6. Conventions & Rules for Agents](#6-conventions--rules-for-agents)
- [7. Gotchas & Known Issues](#7-gotchas--known-issues)
- [8. Glossary](#8-glossary)

---

## 1. Project Overview

**Remote Site Check (Site Visit Copilot)** is a voice-and-photo-first pre-installation site audit platform built for solar PV, battery, and heat pump installers (Reonic Track, Big Berlin Hack 2026). An AI session agent walks homeowners through Reonic's checklist inside a WhatsApp-style chat app (`clientchat-frontend`), validating photo quality and completeness on the spot, while installers manage audits, inline checklist edits/photo corrections, flag dismissals, 3D roof/solar data, bulk after-visit uploads, 3D Gaussian Splatting walkthroughs, live ClickHouse observability, and service-keyed JSON exports inside the backoffice (`backoffice-frontend`). Both frontends (plus a standalone `/devblog` site) talk to a single FastAPI backend (`backend/`) backed by SQLite, local object storage, WebSockets, ClickHouse OTLP/OLAP replication, and optional GCP Cloud Run GPU workers.

### Tech Stack & Versions

| Layer | Technology | Version (Locked / Declared) | Source |
| :--- | :--- | :--- | :--- |
| Backend language | Python | `3.12.16` (`>=3.12,<3.14`), managed by `uv 0.13.10` | `backend/pyproject.toml`, `backend/uv.lock` |
| Backend framework | FastAPI + Uvicorn | `fastapi 0.165.0`, `uvicorn 0.55.0` | `backend/pyproject.toml` |
| Data validation | Pydantic v2 | `pydantic 2.14.4` | `backend/pyproject.toml` |
| Persistence (OLTP) | SQLite (WAL mode, `SCHEMA_VERSION = 5`) + Local filesystem + JSON (`jobs.json`) | Stdlib `sqlite3`, `state/app.db`, `state/media/`, `state/scenes_3d/` | `backend/app/store/database.py`, `backend/app/services/scene3d.py` |
| Analytics (OLAP) | OpenTelemetry OTLP HTTP + ClickHouse Cloud SQL (`rsc_events`, `rsc_audits`, `rsc_flags`, `rsc_messages`) | `opentelemetry-sdk 1.45.2`, `clickhouse-connect 1.13.0` | `backend/app/telemetry.py`, `backend/app/services/clickhouse_olap.py` |
| AI / Vision / Search | Google GenAI SDK (`gemini-3.8-flash` default), Tavily | `google-genai 3.6.1`, `tavily-python 0.8.5` | `backend/pyproject.toml`, `backend/app/config.py` |
| Voice (STT / TTS) | Gradium SDK + `ffmpeg`/`ffprobe` | `gradium 0.6.5` | `backend/app/services/voice_memo.py`, `backend/app/agent/voice.py` |
| Image processing | OpenCV headless + Pillow | `opencv-python-headless 5.1.0.95`, `pillow 13.0.0`, `numpy` | `backend/app/vision/quality.py`, `backend/app/store/object_store.py` |
| Auth (2FA + API Keys) | Vonage Verify API v2 over `httpx`, HttpOnly `rsc_session` cookie + Bearer, SHA-256 service API keys | `httpx 0.29.0` | `backend/app/services/vonage_verify.py`, `backend/app/routes/auth.py`, `backend/app/routes/audits.py` |
| Frontends (both) | React + TypeScript + Vite + Tailwind CSS v4 | `react ^19.1.0`, `typescript ^5.8.3`, `vite ^6.3.5`, `tailwindcss ^4.1.7`, `react-router-dom ^7.6.0`, `lucide-react ^0.511.0` | `backoffice-frontend/package.json`, `clientchat-frontend/package.json` |
| Backoffice Map & 3D | Leaflet + Supercluster + Three.js + SparkJS | `leaflet ^1.9.4`, `supercluster ^9.1.0`, `three ^0.187.0`, `@sparkjsdev/spark ^2.4.0` | `backoffice-frontend/package.json` |
| 3DGS GPU Worker & Edge | GCP Cloud Run Jobs (1x NVIDIA L4) + GCS + Terraform; Nginx + Certbot + GCP Cloud Endpoints DNS | `infra/gcp-3dgs/`, `infra/nginx/` | `infra/gcp-3dgs/README.md`, `infra/nginx/README.md` |
| Testing & CI | `pytest` + GitHub Actions CI (`ci.yml`) + Aikido Security Scan (`aikido.yml`) | `pytest 9.2.0` | `backend/pyproject.toml`, `.github/workflows/ci.yml`, `.github/workflows/aikido.yml` |

### High-Level Architecture

```mermaid
flowchart LR
    subgraph Edge["Single-Origin Edge (Nginx HTTPS / Vite Dev Proxies)"]
        CC["clientchat-frontend :5174\n(Homeowner WhatsApp UI)"]
        BO["backoffice-frontend :5173\n(Installer Dashboard, Map, 3D, Eval, API Keys)"]
        DBLOG["DevBlog SPA (/devblog)\n(backoffice-frontend/devblog.html, public)"]
        EXTSVC["External CRM / ERP\n(X-API-Key -> /api/v1/public/audits/*/export)"]
    end

    subgraph Backend["FastAPI Backend :8000 (backend/app/)"]
        ROUTES["REST + WS + SSE Routes\nauth, audits, messaging, media,\nvoice, scenes3d, telemetry"]
        HUB["WsHub (app/ws/hub.py)\n/ws/messaging & /ws/platform"]
        ORCH["AgentOrchestrator\n(app/services/orchestrator.py)"]
        AGENT["SiteCheckSessionAgent\n(extract -> judge -> crosscheck -> flags)"]
        SVCS["Domain Services\nproperty_intel, voice_memo, bulk_visit,\nscene3d, vonage_verify, clickhouse_olap, telemetry"]
        STORE["SQLiteStore (state/app.db, 8 tables)\nLocalObjectStore (state/media/)\nScene3D jobs.json (state/scenes_3d/)"]
    end

    subgraph External["External Services & Cloud"]
        GEMINI["Google Gemini\n(Vision + Structured JSON)"]
        GRADIUM["Gradium EU API\n(STT + TTS)"]
        VONAGE["Vonage Verify v2\n(SMS 2FA)"]
        GEO["Open Geoportals\nNominatim, Berlin ALKIS/Heights/TrueDOP,\nGerman LoD2, EU PVGIS, Esri, Google Solar"]
        GCP["GCP Cloud Run GPU + GCS\n(3DGS Worker)"]
        CH["ClickHouse Cloud\n(OTLP Traces/Logs/Metrics +\nOLAP Tables: rsc_events/audits/flags/messages)"]
        TAVILY["Tavily Search\n(High-Flag Guidance URLs)"]
    end

    CC <-->|"REST + WS /ws/messaging"| ROUTES
    BO <-->|"Cookie/Bearer REST + WS /ws/platform + SSE"| ROUTES
    EXTSVC -->|"GET /api/v1/public/audits/{id}/export"| ROUTES
    ROUTES --> HUB
    ROUTES --> ORCH
    ROUTES --> SVCS
    ORCH --> AGENT
    ORCH --> HUB
    ORCH --> STORE
    ORCH --> SVCS
    SVCS --> STORE
    STORE -.->|"Change Hooks -> ClickHouseOLAPSync"| CH
    AGENT --> GEMINI
    AGENT --> TAVILY
    SVCS --> GRADIUM
    SVCS --> VONAGE
    SVCS --> GEO
    SVCS --> GCP
    ROUTES -.->|"OTLP / Batched SQL"| CH
    AGENT -.->|"OTLP / Batched SQL"| CH
```

---

## 2. Repository Map

```text
the-autoscalers-berlin-hack/
├── .env.example                             # Template for API keys and runtime env vars
├── .github/workflows/
│   ├── ci.yml                               # Push/PR CI: backend pytest + tsc --noEmit & vite build for both frontends
│   └── aikido.yml                           # Release-gated SAST/IaC/secrets scan on pushes to main
├── backend/                                 # FastAPI service (Python 3.12, managed via uv)
│   ├── pyproject.toml                       # Backend dependencies & pytest config
│   ├── cache/                               # Disk caches for Gemini vision & Gradium TTS
│   ├── scripts/
│   │   └── backfill_clickhouse.py           # CLI to backfill SQLite audits/flags/messages into ClickHouse OLAP tables
│   ├── app/
│   │   ├── main.py                          # FastAPI factory create_app(), CORS, /health, /api/v1/health/details, /fixtures/{name}
│   │   ├── config.py                        # Settings.from_env(), DEFAULT_GEMINI_MODEL, GEMINI_TIMEOUT_MS, OTP/export settings
│   │   ├── deps.py                          # AppContainer DI, ClickHouseOLAPSync wiring, Cookie/Bearer/WS auth dependencies
│   │   ├── models.py                        # Frozen Pydantic contracts (Check, AuditDetail, Export, ServiceApiKey, WS, Auth, Voice, Property)
│   │   ├── telemetry.py                     # OpenTelemetry OTLP exporter, _AnalyticsMirror, _ClickHouseBatchWriter, security events, mask_pii()
│   │   ├── routes/
│   │   │   ├── auth.py                      # /api/v1/auth/* (Vonage OTP start/verify, HttpOnly rsc_session cookie, /me, /logout)
│   │   │   ├── audits.py                    # /api/v1/audits/*, /export, /public/audits/*/export, /export-api/keys*, /flags/*/dismiss, /items/*/photo, WS /ws/platform
│   │   │   ├── messaging.py                 # /api/v1/messaging/*, WS /ws/messaging
│   │   │   ├── media.py                     # /api/v1/media/upload (bounded), GET /{media_id}, /{media_id}/thumbnail
│   │   │   ├── voice.py                     # /api/v1/voice/memos (bounded), transcriptions query & retry endpoints
│   │   │   ├── scenes3d.py                  # /api/v1/scenes3d/* (streaming video uploads), SSE /events, /webhook, /asset/{filename}
│   │   │   ├── telemetry.py                 # /api/v1/telemetry/overview, /fleet, /backfill, /flush, /api/v1/eval/latest
│   │   │   └── upload_limits.py             # Bounded streaming helpers (read_upload_file_bounded, stream_*_to_tempfile)
│   │   ├── services/
│   │   │   ├── orchestrator.py              # AgentOrchestrator: audit lifecycle, lock_for(), submit_item_photo(), WS fan-out
│   │   │   ├── bulk_visit.py                # One-shot after-visit audio/photo ingestion + apply_item_photo_correction()
│   │   │   ├── clickhouse_olap.py           # ClickHouseOLAPSync (rsc_audits, rsc_flags, rsc_messages) & query_fleet_analytics()
│   │   │   ├── property_intel.py            # Nominatim + ALKIS + Berlin heights + 3D LoD2 + PVGIS + imagery
│   │   │   ├── scene3d.py                   # Scene3DService (GCP Cloud Run/GCS + local_demo SPZ v2 generator + URI validation)
│   │   │   ├── voice_memo.py                # Canonical GradiumVoiceService + VoiceMemoProcessor + 24 kHz ffmpeg normalization
│   │   │   └── vonage_verify.py             # VonageVerifyService (HTTP Basic Auth to Verify API v2)
│   │   ├── agent/
│   │   │   ├── interface.py                 # SessionAgent Protocol, AgentResult, DummySessionAgent
│   │   │   ├── session_agent.py             # SiteCheckSessionAgent deterministic state machine + pipeline
│   │   │   ├── extract.py                   # Structured answer extraction (Gemini + heuristic fallback)
│   │   │   ├── judge.py                     # Completeness judge, conflicts, derive rules, 2-attempt photo cap
│   │   │   ├── reply.py                     # Natural homeowner reply templates (greeting, retake, advance, followup)
│   │   │   ├── llm.py                       # Gemini structured JSON client + token/cost/latency telemetry wrapper
│   │   │   └── voice.py                     # Thin wrapper delegating STT/TTS/WAV normalization to app.services.voice_memo
│   │   ├── checklist/
│   │   │   ├── points.yaml                  # 9 interactive + 3 installer-only conversation points & scripts
│   │   │   ├── points.py                    # Point loader + get_interactive_points() / get_installer_points()
│   │   │   ├── schema.py                    # Reonic checklist parser, canonical default items, mirroring, visibility
│   │   │   ├── derive.py                    # Deterministic derivations (meter cabinet replacement, photo quality)
│   │   │   ├── crosscheck.py                # Cross-point & property-vs-claim contradiction detection
│   │   │   ├── rules.yaml                   # 8 domain risk flag definitions + Tavily queries + fallback URLs
│   │   │   └── flags.py                     # evaluate_flags() / evaluate_flags_async() + cached Tavily guidance URL lookup
│   │   ├── vision/
│   │   │   ├── quality.py                   # OpenCV blur/brightness/resolution check (<100 ms) + SHA-256
│   │   │   ├── inspector.py                 # Gemini Vision inspector + model-aware SHA-256 disk/memory cache
│   │   │   ├── vocab.py                     # Shared 22-key OBSERVATION_VOCAB between Vision, Derive, Flags
│   │   │   └── references.py                # Inline SVG reference example attachments sent to homeowners
│   │   ├── store/
│   │   │   ├── database.py                  # SQLiteStore (8 tables, WAL mode, versioned additive migrations v1-v5, optimistic locking, change hooks)
│   │   │   └── object_store.py              # LocalObjectStore (blobs/, voice_memos/, thumbs/, EXIF thumbnails)
│   │   └── ws/
│   │       └── hub.py                       # WsHub tracking homeowner presence and broadcasting WS frames
│   └── tests/                               # 12 pytest suites covering API, AI, auth, export, edge cases, voice, LoD2, 3DGS, telemetry
├── backoffice-frontend/                     # Installer Backoffice SPA + standalone DevBlog entry (port 5173)
│   ├── index.html                           # Backoffice SPA HTML entry
│   ├── devblog.html                         # Standalone public DevBlog HTML entry (/devblog/*)
│   ├── vite.config.ts                       # Dual Rollup inputs (main, devblog), standaloneDevblogRoutePlugin, API/WS proxy
│   └── src/
│       ├── App.tsx                          # Routes: /login, /home/:token, /office/*, /v2/* redirect
│       ├── auth/                            # AuthContext.tsx, PhoneLoginPage.tsx
│       ├── api/                             # contracts.ts, index.ts, authClient.ts, scenes3dClient.ts, telemetryClient.ts, live/, mock/
│       ├── devblog/                         # Standalone engineering blog (DevBlogApp, 12 architecture posts, Flowcharts)
│       ├── home/HomeCheckPage.tsx           # Phase 0 fixture-only mobile preview (/home/:token)
│       └── office/
│           ├── EvalPage.tsx                 # Live benchmark KPIs (/api/v1/eval/latest) + ClickHouseTelemetryPanel
│           ├── ClickHouseTelemetryPanel.tsx # Live OTLP/SQL KPIs, Fleet Solar & Risk OLAP analytics, backfill/flush actions
│           ├── JsonModal.tsx                # Audit JSON viewer & downloader (Complete Export / Checklist Output / Raw Audit)
│           ├── contextJson.ts               # Client-side completeness check, export payload builder, file download helper
│           ├── Scene3DPage.tsx              # Standalone 3D studio page wrapping HouseTourPanel
│           ├── scene3d/                     # HouseTourPanel.tsx + SplatViewer.tsx (Three.js + SparkJS)
│           └── v2/                          # Active BackofficePlatform, Dashboard, ProjectsSplitView + Leaflet Map,
│                                            # ProjectWorkspace (Checklist/Photos/Chat/Solar/3D/Flags), NewAuditModal, ServiceApiKeysModal
├── clientchat-frontend/                     # Homeowner WhatsApp Stand-In SPA (port 5174)
│   └── src/
│       ├── App.tsx                          # Routes: /, /messaging, /chat -> MessagingPage
│       ├── api/                             # contracts.ts, index.ts, live/, mock/
│       └── messaging/                       # MessagingPage, PhoneOnboarding, ThreadList, ChatThread,
│                                            # VoiceMessageBubble, ImageLightbox, useMessagingSession
├── eval/                                    # Point cases YAML, truth sheets, simulate.py, results/latest.json
├── fixtures/                                # Hand-written Phase 0 JSON fixtures validated against app/models.py
├── infra/
│   ├── gcp-3dgs/                            # GCP Cloud Run L4 GPU worker (reconstruct.py, Dockerfile, Terraform, deploy.sh)
│   └── nginx/                               # Single-origin HTTPS Nginx config, GCP Cloud Endpoints DNS YAML, deploy-frontends.sh
├── docs/                                    # API_INTERFACE_SCHEMA.md, CONTEXT.md, FINANCIAL_IMPACT.md, IMPLEMENTATION.md
├── data/                                    # (git-ignored) Reonic dataset + demo 3DGS videos
└── state/                                   # (git-ignored) Runtime SQLite DB (app.db), media/, scenes_3d/
```

### Where to Find Key Concerns

| Concern | Locations |
| :--- | :--- |
| Entry points | `backend/app/main.py` (`app = create_app()`), `backoffice-frontend/src/main.tsx`, `backoffice-frontend/src/devblog/main.tsx`, `clientchat-frontend/src/main.tsx`, `infra/gcp-3dgs/worker/reconstruct.py` |
| HTTP & WS routes | `backend/app/routes/*.py`, `backoffice-frontend/src/App.tsx`, `backoffice-frontend/src/devblog/DevBlogApp.tsx`, `clientchat-frontend/src/App.tsx` |
| Business logic | `backend/app/services/*.py`, `backend/app/agent/*.py`, `backend/app/checklist/*.py`, `backend/app/vision/*.py` |
| Data models & contracts | `backend/app/models.py` (canonical Pydantic), `backoffice-frontend/src/api/contracts.ts`, `clientchat-frontend/src/api/contracts.ts`, `backend/app/store/database.py` (`SCHEMA_SQL`) |
| Configuration | `backend/app/config.py`, `backend/app/telemetry.py`, `backoffice-frontend/vite.config.ts`, `clientchat-frontend/vite.config.ts`, `.env.example`, `infra/nginx/sitecheck-copilot.conf` |
| Tests & Evals | `backend/tests/test_*.py` (12 suites), `eval/run_point_cases.py`, `eval/simulate.py`, `eval/point_cases/cases.yaml` |

---

## 3. Setup & Commands

### Exact Project Commands

| Task | Directory | Exact Command | Notes |
| :--- | :--- | :--- | :--- |
| Install backend deps | `backend/` | `uv sync` | Uses Python 3.12 virtualenv in `backend/.venv` |
| Run backend API (dev) | `backend/` | `uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000` | Serves REST + WS + SSE on `:8000` |
| Run all backend tests | `backend/` | `uv run pytest -q` | 12 suites; disables ClickHouse telemetry automatically under pytest |
| Backfill ClickHouse OLAP | `backend/` | `uv run python scripts/backfill_clickhouse.py` | Replicates all SQLite audits, flags, and messages to ClickHouse SQL |
| Install backoffice deps | `backoffice-frontend/` | `npm install` | Node 22+ |
| Run backoffice (live API) | `backoffice-frontend/` | `npm run dev` | Runs `VITE_API_MODE=live vite --host 0.0.0.0 --port 5173`; serves `/office/*` + `/devblog/*` and proxies `/api/v1`, `/ws`, `/health`, `/fixtures` |
| Run backoffice (mock mode) | `backoffice-frontend/` | `npm run dev:mock` | Runs `VITE_API_MODE=mock vite --host 0.0.0.0 --port 5173` (mock OTP is `123456`) |
| Typecheck backoffice | `backoffice-frontend/` | `npx tsc --noEmit` | Mirrors `.github/workflows/ci.yml` |
| Typecheck + build backoffice | `backoffice-frontend/` | `npm run build` | Runs `tsc -b && vite build` (builds both `index.html` and `devblog.html`) |
| Install clientchat deps | `clientchat-frontend/` | `npm install` | Node 22+ |
| Run homeowner chat (dev) | `clientchat-frontend/` | `npm run dev` | Runs `vite --host 0.0.0.0 --port 5174`; proxies `/api/v1`, `/ws` to `127.0.0.1:8000` |
| Typecheck + build clientchat | `clientchat-frontend/` | `npx tsc --noEmit && npm run build` | Runs TypeScript check + Vite production build |
| Run deterministic point evals | repo root | `cd backend && uv run python ../eval/run_point_cases.py` | Add `--llm` / `--real-photos` for live Gemini runs |
| Run full simulated evals | repo root | `cd backend && uv run python ../eval/simulate.py` | Writes `eval/results/latest.json` (served by `GET /api/v1/eval/latest`) |
| Deploy frontends to Nginx | repo root | `./infra/nginx/deploy-frontends.sh` | Builds and deploys `clientchat-frontend` + `backoffice-frontend` (+ DevBlog) for single-origin HTTPS |
| DB migrations | automatic | *(no CLI command)* | `SQLiteStore.__init__()` runs `SCHEMA_SQL` + versioned additive `_ensure_migrations()` (`PRAGMA user_version = 5`) on startup |
| Seed data | automatic / fixtures | *(no CLI command)* | `Scene3DService.ensure_demo_scene()` auto-seeds Becker 3D room; mock frontends seed via `mockStore.ts` |
| Lint | *(none configured)* | *(no ESLint/Ruff config)* | CI runs `pytest`, `npx tsc --noEmit`, `npm run build` (`.github/workflows/ci.yml`), and Aikido (`.github/workflows/aikido.yml`) |

### Environment Variables

All backend env vars are loaded from `<repo_root>/.env` via `load_dotenv(override=False)`. Never commit `.env` or real secrets.

| Variable | Layer | Purpose | Default / Required |
| :--- | :--- | :--- | :--- |
| `GEMINI_API_KEY` | Backend AI | Google Gemini Vision + structured extraction | Optional (falls back to heuristics if unset) |
| `GEMINI_FAST_MODEL`, `GEMINI_JUDGE_MODEL`, `GEMINI_VISION_MODEL` | Backend AI | Override Gemini model IDs across extraction, vision, and bulk upload | `gemini-3.8-flash` (`DEFAULT_GEMINI_MODEL` in `app/config.py`) |
| `GEMINI_TIMEOUT_MS` | Backend AI | Timeout for Gemini API calls in milliseconds | `45000` |
| `GRADIUM_API_KEY` | Backend Voice | Gradium STT & TTS authentication | Optional (skips STT/TTS gracefully if unset) |
| `GRADIUM_BASE_URL`, `GRADIUM_STT_MODEL`, `GRADIUM_LANGUAGE`, `GRADIUM_TTS_VOICE_ID` | Backend Voice | Gradium endpoint, STT model, language hints, and TTS voice ID | `https://eu.api.gradium.ai/api/`, `default`, `en,de`, `YTpq7expH9539ERJ` |
| `VONAGE_API_KEY`, `VONAGE_API_SECRET` | Backend Auth | Vonage Verify API v2 SMS 2FA credentials | Required for live backoffice login |
| `VONAGE_FROM`, `VONAGE_VERIFY_BASE_URL`, `VONAGE_CODE_LENGTH`, `VONAGE_CHANNEL_TIMEOUT` | Backend Auth | SMS brand, Verify endpoint, OTP length (4–10), TTL (60–900s) | `ReonicCheck`, `https://api.nexmo.com/v2/verify`, `6`, `300` |
| `RSC_AUTH_SESSION_TTL_HOURS`, `RSC_AUTH_OTP_COOLDOWN_SECONDS`, `RSC_AUTH_OTP_MAX_PER_WINDOW`, `RSC_AUTH_OTP_MAX_PER_IP_WINDOW`, `RSC_AUTH_OTP_MAX_ATTEMPTS` | Backend Auth | Session lifetime, resend cooldown, 15-min per-phone & per-IP limits, max verify attempts before lockout | `168`, `30`, `5`, `15`, `5` |
| `CORS_ALLOW_ORIGINS`, `FRONTEND_ORIGIN` | Backend HTTP | Comma-separated allowed CORS origins (never `*`) | `http://localhost:5173,5174,5175` + `127.0.0.1` equivalents |
| `RSC_EXPORT_API_KEY` | Backend Export | Optional env-level service API key for `/api/v1/public/audits/{id}/export` (in addition to DB-managed keys) | Unset (create keys via `/api/v1/export-api/keys`) |
| `RSC_DATA_DIR`, `RSC_DB_PATH`, `RSC_MEDIA_DIR`, `RSC_MAX_UPLOAD_BYTES` | Backend Storage | Override state root, SQLite path, media dir, upload cap | `<repo>/state`, `state/app.db`, `state/media`, `52428800` (50 MiB) |
| `RSC_AGENT_MODE` | Backend Agent | Select `live` (`SiteCheckSessionAgent`) or `dummy` (`DummySessionAgent`) | `live` |
| `RSC_AUTO_ENRICH_PROPERTY`, `RSC_AUTO_TRANSCRIBE_VOICE` | Backend Services | Toggle auto property enrichment on audit creation and auto STT on voice memos | `1` (enabled) |
| `GOOGLE_SOLAR_API_KEY` / `GOOGLE_MAPS_API_KEY`, `LODAPI_API_KEY` | Backend Property | Optional Google Solar LiDAR insights & Lodapi key | Optional (Berlin/German open data + PVGIS work without keys) |
| `TAVILY_API_KEY` | Backend Flags | Optional live guidance URL lookup for `high` severity flags | Optional (falls back to static URLs in `rules.yaml`) |
| `GCP_PROJECT_ID`, `GCP_REGION`, `GCP_3DGS_RAW_BUCKET`, `GCP_3DGS_SCENES_BUCKET`, `GCP_3DGS_JOB_NAME`, `GCP_3DGS_SIGNING_SA`, `GCP_3DGS_WEBHOOK_URL`, `GCP_3DGS_WEBHOOK_SECRET`, `GCP_3DGS_GPU_TYPE` | Backend 3DGS | Enables `gcp` Cloud Run GPU mode when `GCP_PROJECT_ID` + both buckets are set | Unset → `local_demo` mode; region `europe-west4`, GPU `nvidia-l4` |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS`, `OTEL_SERVICE_NAME`, `OTEL_SERVICE_VERSION`, `OTEL_SDK_DISABLED` | Telemetry | OpenTelemetry OTLP HTTP traces/logs/metrics | Disabled unless endpoint configured |
| `CLICKHOUSE_HOST`, `CLICKHOUSE_PORT`, `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD`, `CLICKHOUSE_DATABASE`, `CLICKHOUSE_OTLP_API_KEY`, `CLICKHOUSE_SQL_HOST`, `CLICKHOUSE_SQL_PASSWORD` | Telemetry & OLAP | ClickHouse Cloud OTLP (auto-detected if `.otel.` or port `4317`/`4318`) and/or SQL OLAP tables (`rsc_events`, `rsc_audits`, `rsc_flags`, `rsc_messages`) | Optional (`CLICKHOUSE_SQL_PASSWORD` falls back to `CLICKHOUSE_PASSWORD`) |
| `RSC_TELEMETRY_ENABLED`, `RSC_TELEMETRY_ALLOW_IN_TESTS`, `RSC_ENV` | Telemetry | Enable/disable telemetry globally or in pytest; deployment env tag | `true`, `false`, `hackathon` |
| `VITE_API_MODE`, `VITE_API_BASE_URL`, `VITE_WS_BASE_URL`, `VITE_BACKOFFICE_URL` | Frontends | Default `live`/`mock` mode, API/WS base URLs (empty uses Vite proxy), link to backoffice | `live`, `""`, `http://localhost:5173/office` |

---

## 4. Features (End to End)

### 4.1 Backoffice Phone-Only 2FA Authentication (Vonage Verify v2)

- **Purpose**: Passwordless phone-only sign-in for installers/auditors using E.164 phone numbers and Vonage Verify API v2 SMS OTPs, issuing revocable session tokens (returned as Bearer tokens AND set as `HttpOnly` `rsc_session` cookies) that protect all backoffice REST, SSE, asset, telemetry, export-key, and `/ws/platform` endpoints.
- **Entry points**:
  - UI: `backoffice-frontend/src/auth/PhoneLoginPage.tsx` (route `/login`), guarded by `RequireBackofficeAuth` in `backoffice-frontend/src/auth/AuthContext.tsx`.
  - REST API: `POST /api/v1/auth/otp/start`, `POST /api/v1/auth/otp/verify`, `GET /api/v1/auth/me`, `POST /api/v1/auth/logout` in `backend/app/routes/auth.py`.
- **Flow**:
  1. Unauthenticated visit to `/office*` renders `RequireBackofficeAuth` (`backoffice-frontend/src/auth/AuthContext.tsx`), redirecting to `/login` (`PhoneLoginPage.tsx`).
  2. Installer submits E.164 phone → `PhoneLoginPage.tsx → handleStartOtp()` → `AuthContext.tsx → startOtp()` → `authClient.ts → startOtpLogin()` → `POST /api/v1/auth/otp/start`.
  3. `backend/app/routes/auth.py → start_otp_login()` normalizes phone via `normalize_e164_phone()`, checks per-IP sliding-window rate limit (`_enforce_ip_rate_limit()`, default 15 per 15 min), acquires a per-phone `asyncio.Lock` (`_get_phone_lock()`), checks per-phone cooldown (`get_latest_otp_challenge_for_phone`) and 15-minute window limit (`count_recent_otp_challenges`), best-effort cancels any prior pending Vonage request, calls `VonageVerifyService.start_verification()`, persists the challenge via `SQLiteStore.create_otp_challenge()`, and logs `auth.otp_started` via `emit_security_event()`.
  4. Installer enters SMS code → `PhoneLoginPage.tsx → handleVerifyOtp()` → `authClient.ts → verifyOtpLogin()` → `POST /api/v1/auth/otp/verify`.
  5. `backend/app/routes/auth.py → verify_otp_login()` acquires `_get_phone_lock()`, atomically validates & increments attempt counts via `SQLiteStore.claim_otp_challenge_for_verify(max_attempts=settings.auth_otp_max_attempts)` (locking the challenge at max attempts → `429`), calls `VonageVerifyService.check_verification()`, marks challenge `verified`, upserts the user (`upsert_user_on_login()`), mints a `usr_<urlsafe>` session token whose SHA-256 hash is stored via `create_user_session()`, sets an `HttpOnly` `SameSite=Lax` cookie (`_set_session_cookie()` → `SESSION_COOKIE_NAME = "rsc_session"`, `Secure` when HTTPS), and emits `auth.otp_verify_success`.
  6. Frontend saves `{ accessToken, expiresAt, user, mode }` to `localStorage['rsc_backoffice_auth_v1']`. Calling `GET /api/v1/auth/me` with a valid Bearer header also upgrades the browser to the `rsc_session` cookie so `<img>`, SSE `EventSource`, and WebSockets authenticate without leaking tokens in URLs.
  7. Protected routes validate credentials via `require_backoffice_user()`, `require_backoffice_user_or_query_token()`, `require_authenticated_session()`, or `validate_backoffice_ws_user()` in `backend/app/deps.py`, which check `Authorization: Bearer`, `rsc_session` cookie, and (where explicitly enabled) legacy `?token=`. Any HTTP `401` or WS close `4401` triggers `notifyUnauthorized()` (`rsc:auth-expired`), clearing storage and redirecting to `/login`. `POST /api/v1/auth/logout` revokes the session and deletes `rsc_session`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant UI as PhoneLoginPage / AuthContext
    participant API as routes/auth.py
    participant DB as SQLiteStore
    participant VON as VonageVerifyService

    UI->>API: POST /api/v1/auth/otp/start {phone_number}
    API->>API: Per-IP rate check + _get_phone_lock(phone)
    API->>DB: check cooldown & 15m window count
    API->>VON: start_verification(phone_e164)
    VON-->>API: vonage_request_id
    API->>DB: create_otp_challenge(challenge_id, vonage_request_id)
    API-->>UI: 200 AuthOtpStartResponse {challenge_id, resend_after_seconds}

    UI->>API: POST /api/v1/auth/otp/verify {challenge_id, phone_number, code}
    API->>DB: claim_otp_challenge_for_verify(max_attempts=5)
    API->>VON: check_verification(vonage_request_id, code)
    VON-->>API: true (status=completed)
    API->>DB: upsert_user_on_login() & create_user_session(sha256(token))
    API-->>UI: 200 AuthSessionResponse + Set-Cookie: rsc_session (HttpOnly)
    UI->>API: GET /api/v1/auth/me (Bearer or rsc_session cookie)
    API-->>UI: 200 AuthMeResponse
```
- **Data**: SQLite tables in `backend/app/store/database.py`:
  - `users` (`user_id`, `phone_number` UNIQUE, `created_at`, `updated_at`, `last_login_at`)
  - `user_sessions` (`session_id`, `user_id` FK, `token_hash` UNIQUE SHA-256, `expires_at`, `revoked_at`, `last_used_at`)
  - `auth_otp_challenges` (`challenge_id`, `phone_number`, `vonage_request_id`, `status` [`pending`/`verified`/`expired`/`cancelled`/`locked`], `attempts`, `expires_at`)
  - Pydantic contracts in `backend/app/models.py`: `AuthOtpStartRequest/Response`, `AuthOtpVerifyRequest`, `AuthSessionResponse`, `AuthMeResponse`.
- **External dependencies**: Vonage Verify API v2 (`https://api.nexmo.com/v2/verify`, HTTP Basic Auth). Upstream errors map cleanly to HTTP `503` (config), `422` (bad phone), `429` (rate limit/concurrent), `401` (bad code), `410` (expired/max attempts), `502` (network/5xx). In Mock Mode (`authClient.ts`), OTP verification runs locally with hardcoded `MOCK_OTP_CODE = '123456'`.
- **State & side effects**: Writes rows to `users`, `user_sessions`, `auth_otp_challenges`; updates `user_sessions.last_used_at`; sets/clears `rsc_session` cookie; sends real SMS via Vonage; emits PII-masked security events (`auth.otp_started`, `auth.otp_rate_limited`, `auth.otp_verify_success`, `auth.otp_verify_failed`, `auth.otp_locked`, `auth.logout`) to ClickHouse telemetry; stores session in `localStorage['rsc_backoffice_auth_v1']`.
- **Error handling & edge cases**: Enforces strict E.164 (`^\+[1-9]\d{7,14}$`), strips leading `+` before calling Vonage, enforces per-phone cooldown (`Retry-After` header) and per-IP sliding window (`429`), locks brute-forced challenges after `RSC_AUTH_OTP_MAX_ATTEMPTS` (`429`), rejects reused/cancelled challenges (`409`) and expired challenges (`410`). `Settings.auth_required` is always `True` in `Settings.from_env()` (only overridden in tests).
- **Tests**: `backend/tests/test_auth.py` — run with `cd backend && uv run pytest tests/test_auth.py -q`.
- **How to modify safely**: Inject a stub `VerifyProvider` into `create_app(verify_service=...)` when adding tests. Never log raw `access_token` or `VONAGE_API_SECRET`. Attach `Depends(require_backoffice_user)` (or `require_backoffice_user_or_query_token` for `EventSource` / binary assets) to any new backoffice route.

---

### 4.2 Homeowner Messaging & Real-Time Chat (WhatsApp Stand-In)

- **Purpose**: Gives homeowners a zero-friction WhatsApp-like chat interface to receive site-check invites, reply with text/photos/voice memos/quick replies, and see live delivery ticks, connection status, and typing indicators.
- **Entry points**:
  - UI: `clientchat-frontend/src/messaging/MessagingPage.tsx`, `PhoneOnboarding.tsx`, `ThreadList.tsx`, `ChatThread.tsx`, `useMessagingSession.ts` (routes `/`, `/messaging`, `/chat`).
  - REST API: `POST /api/v1/messaging/register`, `GET /api/v1/messaging/online-phones`, `GET /api/v1/messaging/threads/{thread_id}/messages` (`backend/app/routes/messaging.py`), `POST /api/v1/media/upload` & `GET /api/v1/media/{media_id}` (`backend/app/routes/media.py`).
  - WebSocket: `WS /ws/messaging?phone=...&token=...` (`backend/app/routes/messaging.py → messaging_websocket()`).
- **Flow**:
  1. Homeowner enters a phone number in `PhoneOnboarding.tsx` → `useMessagingSession.ts → loginWithPhone()` → `LiveMessagingClient.register()` → `POST /api/v1/messaging/register`.
  2. `routes/messaging.py → register_messaging()` normalizes phone via `normalize_phone_number()`, calls `SQLiteStore.upsert_homeowner()` (auto-linking any pre-existing installations created for that phone), and returns `{ homeowner_id, session_token, ws_url, threads[] }`.
  3. `useMessagingSession.ts` subscribes to connection state (`LiveMessagingClient.onStatusChange()`) and opens `WS /ws/messaging?phone=...&token=...` via `LiveMessagingClient.connect()`.
  4. `messaging_websocket()` validates `hmac.compare_digest(homeowner.session_token, token)`, registers the socket in `WsHub.connect_homeowner()`, touches `last_seen_at`, broadcasts `homeowner.presence_changed` to `/ws/platform` if transitioning online, and emits `session.connected`.
  5. To send photos/voice notes, `ChatThread.tsx` first uploads each file via `POST /api/v1/media/upload` (`routes/media.py → upload_media()`), which reads chunks safely via `upload_limits.py → read_upload_file_bounded()` (enforcing `max_upload_bytes` before buffering in RAM), writes bytes and EXIF-transposed JPEG thumbnails via `LocalObjectStore.put_bytes()`, and saves metadata via `SQLiteStore.save_media_record()`.
  6. `ChatThread.tsx → handleSend()` calls `useMessagingSession.ts → sendMessage()`, which appends an optimistic `UiChatMessage` (`delivery_status: 'sending'`) and transmits WS frame `{ type: "message.send", payload: { client_msg_id, thread_id, text, attachments } }`.
  7. `messaging_websocket()` dispatches to `AgentOrchestrator.handle_homeowner_message()`, which checks media ownership via `_assert_media_belongs_to_audit()` (blocking cross-audit media references), persists the message, emits `message.ack` to the homeowner and `audit.message_added` + `audit.state_changed` to `/ws/platform`, runs voice transcription (if audio) and the AI agent turn, then emits `agent.typing(false)`, `message.status`, `message.received`, and `thread.updated`.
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

    HO->>API: POST /api/v1/media/upload (bounded multipart photo/audio)
    API-->>HO: {media_id, url, thumbnail_url, ...}
    HO->>API: WS message.send {client_msg_id, thread_id, text, attachments}
    API->>ORCH: handle_homeowner_message(phone, payload)
    ORCH-->>HO: message.ack + agent.typing(true)
    ORCH-->>PL: audit.message_added + audit.state_changed
    Note over ORCH: Ownership check + Optional STT + SessionAgent turn
    ORCH-->>HO: agent.typing(false) + message.status + message.received + thread.updated
    ORCH-->>PL: checklist.point_updated + audit.message_added + audit.state_changed
```
- **Data**:
  - `homeowners` (`homeowner_id`, `phone_number` UNIQUE, `display_name`, `session_token`, `last_seen_at`)
  - `messages` (`seq` AUTOINCREMENT, `message_id` UNIQUE, `client_msg_id`, `installation_id`, `thread_id`, `sender_role`, `text`, `attachments_json`, `point_id`, `delivery_status`, `quick_replies_json`)
  - `media_objects` (`media_id`, `installation_id`, `thread_id`, `kind`, `role`, `storage_key`, `thumbnail_key`, `width`, `height`, `duration_seconds`, `sha256`).
- **External dependencies**: None for core chat transport; relies on Pillow for thumbnails (`LocalObjectStore._inspect_and_thumbnail`) and `ffprobe`/stdlib `wave` for audio duration.
- **State & side effects**: Writes blobs to `state/media/blobs/` or `state/media/voice_memos/` and thumbnails to `state/media/thumbs/`; persists messages & read cursors (`unread_by_homeowner_count`) in SQLite (triggering ClickHouse OLAP hooks); keeps live socket map in `WsHub` memory; caches homeowner session in `sessionStorage['rsc_messaging_session_v1']`.
- **Error handling & edge cases**:
  - Unencoded `+` in WS `?phone=` query param is rescued (`messaging.py`).
  - `LiveMessagingClient` queues `message.send`/`message.read` in `outboxQueue` during WS disconnects, reconnects with backoff (`reconnectAttempt`), and halts reconnect loops if the server responds with `UNAUTHORIZED`.
  - Rejects empty uploads (`400`), oversized files (`413`, > 50 MiB, streamed via `read_upload_file_bounded`), unknown threads (`NOT_FOUND`), cross-phone access (`FORBIDDEN`), and cross-audit media IDs (`PermissionError` → `FORBIDDEN`).
  - Homeowner self-demo button (`triggerDemoAudit()`) creates an audit via `POST /api/v1/audits` authenticated with `X-Homeowner-Token`.
- **Tests**: `backend/tests/test_backend_api.py`, `backend/tests/test_edge_cases.py`, `backend/tests/test_used_api_endpoints.py` — run with `cd backend && uv run pytest tests/test_backend_api.py tests/test_edge_cases.py tests/test_used_api_endpoints.py -q`.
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
     - Checks model-scoped in-memory + disk cache (`_cache_file(sha, point_id, model_name)` under `backend/cache/vision/`), preventing stale cross-model cache collisions.
     - Calls Gemini (`_call_gemini_vision_sync` using `DEFAULT_VISION_MODEL` = `gemini-3.8-flash` and `GEMINI_TIMEOUT_MS` = `45000`) with `OBSERVATION_VOCAB` (`vision/vocab.py`) and merges code + visual issues (`_merge_quality_and_vision()`).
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
        VIS->>VIS: OpenCV check_photo_quality() + model-scoped SHA-256 cache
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
- **External dependencies**: Google Gemini (`google-genai`, unified `DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"`, bounded by `GEMINI_TIMEOUT_MS`), optional Tavily (`tavily-python`). Both degrade gracefully: missing API keys, timeouts, or exceptions fall back to deterministic OpenCV + regex heuristics and static `fallback_guidance_url`s without crashing the turn.
- **State & side effects**: Writes vision cache files (`backend/cache/vision/`), Tavily cache (`backend/cache/tavily_guidance.json`), emits OpenTelemetry spans, LLM/vision metrics, high-severity security flag events, and ClickHouse analytics events (`session_started`, `turn_needs_more`, `turn_advanced`, `audit_submitted`).
- **Error handling & edge cases**:
  - `AgentOrchestrator` wraps every audit turn in a per-audit `asyncio.Lock` (`lock_for(audit_id)` / `_lock_for(audit_id)`) so concurrent messages never corrupt checklist JSON.
  - If `agent.state == "paused"`, `AgentOrchestrator` marks the message `delivered` and skips running the agent so the installer can take over manually.
  - Installer manual edits (`source == "installer"`) are strictly preserved by `_merge_items()`, `apply_point_derive_rules()`, `run_cross_checks()`, and `mirror_filled_items()`.
  - Unhandled agent exceptions set `agent.state = "error"`, clear `agent.typing`, and emit a retryable `AGENT_PROCESSING_ERROR` WS frame.
- **Tests**: `backend/tests/test_ai_pipeline.py`, `backend/tests/test_models.py`, `backend/tests/test_edge_cases.py` — run with `cd backend && uv run pytest tests/test_ai_pipeline.py tests/test_models.py tests/test_edge_cases.py -q`.
- **How to modify safely**:
  - Adding a new checklist point: add items in `schema.py` (`default_checklist_items()`), add the point in `points.yaml`, add keyword routing in `bulk_visit.py` (`_POINT_KEYWORDS`) and `session_agent.py` (`import_transcript()`), and add extraction heuristics in `extract.py`.
  - Adding a new vision observation: add the key/description to `OBSERVATION_VOCAB` (`vision/vocab.py`) so both interactive (`inspector.py`) and bulk (`bulk_visit.py`) prompts emit it consistently.
  - Never alter `SessionAgent` protocol signatures in `backend/app/agent/interface.py` without updating `DummySessionAgent`, `SiteCheckSessionAgent`, and `AgentOrchestrator`.

---

### 4.4 Voice Memo Transcription & Agent Voice Synthesis (Gradium STT/TTS)

- **Purpose**: Enables homeowners to record voice memos (automatically normalized via `ffmpeg` to 24 kHz mono PCM WAV, transcribed with Gradium STT, and persisted in SQLite) and automatically synthesizes spoken WAV voice instructions for every outbound AI agent message via Gradium TTS (auto-played in `clientchat-frontend` at 1.25x default speed).
- **Entry points**:
  - UI (homeowner): `ChatThread.tsx → startVoiceRecording()` / `finishAndSendVoiceRecording()` (MediaRecorder `audio/webm;codecs=opus` → `POST /api/v1/media/upload` → WS `message.send`), playback in `VoiceMessageBubble.tsx`.
  - UI (backoffice): `AudioMessagePlayer.tsx` in `ProjectConversationTab.tsx`.
  - REST API (`backend/app/routes/voice.py`): `POST /api/v1/voice/memos`, `GET /api/v1/voice/transcriptions`, `GET /api/v1/voice/transcriptions/{transcription_id}`, `GET /api/v1/voice/memos/{media_id}/transcription`, `POST /api/v1/voice/memos/{media_id}/transcribe`, `GET /api/v1/audits/{audit_id}/transcriptions`, `GET /api/v1/messaging/threads/{thread_id}/transcriptions`.
- **Flow**:
  1. **Inbound homeowner voice memo**: `ChatThread.tsx` records audio, uploads via `POST /api/v1/media/upload` (or direct REST `POST /api/v1/voice/memos` with `send_message=true`, both enforcing `read_upload_file_bounded()`), which stores raw bytes under `state/media/voice_memos/` and creates a `pending` row in `voice_transcriptions` (`VoiceMemoProcessor.register_audio_media()`).
  2. When the homeowner sends the WS `message.send` frame referencing that audio `media_id`, `AgentOrchestrator.handle_homeowner_message()` emits `agent.typing ("Transcribing voice memo...")` and calls `VoiceMemoProcessor.transcribe_media()` (`backend/app/services/voice_memo.py`).
  3. `GradiumVoiceService.transcribe_file()` runs `normalize_audio_to_wav_bytes()` (`ffmpeg` → 24 kHz mono 16-bit PCM WAV), calls `GradiumClient.stt(setup, audio=wav_bytes)`, and records voice latency via `record_voice_metrics()`.
  4. `VoiceMemoProcessor` saves the completed transcript + timestamped `segments` to SQLite (`upsert_voice_transcription()`) and calls `_sync_message_with_transcription()` to append the transcript into `messages.text` and `attachments_json`.
  5. `AgentOrchestrator` re-emits `message.received` (in-place transcript update) to the homeowner and `audit.message_added` to `/ws/platform`, then runs `SiteCheckSessionAgent` with the transcript.
  6. **Outbound agent TTS**: `AgentOrchestrator._enrich_outbound_with_voice()` calls `VoiceMemoProcessor.synthesize_agent_voice()`, which strips markdown, calls `GradiumVoiceService.synthesize_speech()` (capped at 1400 chars, configurable via `GRADIUM_TTS_VOICE_ID`), repairs streaming WAV headers (`_fix_streaming_wav_header()` + 320 ms trailing silence), stores the WAV as `role="agent_voice"`, and attaches it to the outgoing `ChatMessage`.
  7. Standalone helpers in `backend/app/agent/voice.py` (`transcribe_audio()`, `synthesize_speech()`, `normalize_audio_to_wav()`, `pregenerate_point_scripts()`) now delegate directly to the canonical `GradiumVoiceService` and `normalize_audio_to_wav_bytes()` in `app.services.voice_memo` while adding disk caching in `backend/cache/tts/`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant HO as clientchat-frontend
    participant ORCH as AgentOrchestrator
    participant VMP as VoiceMemoProcessor & GradiumVoiceService
    participant DB as SQLiteStore & LocalObjectStore
    participant GRAD as Gradium EU API

    HO->>ORCH: WS message.send {audio media_id}
    ORCH->>VMP: transcribe_media(media_id, message_id)
    VMP->>DB: upsert_voice_transcription(status=processing)
    VMP->>VMP: normalize_audio_to_wav_bytes() (24kHz mono PCM WAV)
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
- **State & side effects**: Writes audio files to `state/media/voice_memos/`, caches TTS WAV bytes in `VoiceMemoProcessor._tts_cache` (in-memory) and `backend/cache/tts/` (for `agent/voice.py`), updates `messages` and `voice_transcriptions`, records Gradium STT/TTS latency metrics in `telemetry.py`.
- **Error handling & edge cases**: Non-audio uploads to `POST /api/v1/voice/memos` are deleted from disk and return `422`; oversized uploads fail fast with `413`. Already-completed transcriptions are reused unless `force=true`. Browser microphone access requires HTTPS (e.g. single-origin Nginx Let's Encrypt domain) or `localhost`.
- **Tests**: `backend/tests/test_voice_memos.py` — run with `cd backend && uv run pytest tests/test_voice_memos.py -q`.
- **How to modify safely**: `backend/app/services/voice_memo.py` is the single canonical Gradium integration (`backend/app/agent/voice.py` delegates to it). Update SDK/model/voice options in `GradiumVoiceService` and `Settings.from_env()` (`backend/app/config.py`).

---

### 4.5 Bulk After-Visit Upload & One-Shot Dossier Generation

- **Purpose**: Allows an installer returning from an on-site visit to upload one full visit audio recording and a batch of site photos in a single modal, automatically transcribing the recording, classifying every photo to its checklist point/slot, filling all 12 checklist points (including installer-technical points), flagging risks in one shot, and supporting targeted per-item correction photo uploads afterward.
- **Entry points**:
  - UI: `backoffice-frontend/src/office/v2/components/NewAuditModal.tsx` (Collection Mode = `Bulk After-Visit Upload`) and `ProjectChecklistTab.tsx` (per-item photo correction upload).
  - REST API: `POST /api/v1/media/upload` (parallel uploads) → `POST /api/v1/audits` (`mode: "bulk_upload"`, `bulk_audio_media_id`, `bulk_photo_media_ids[]`), plus `POST /api/v1/audits/{audit_id}/items/{item_id}/photo` for post-ingestion photo corrections.
- **Flow**:
  1. In `NewAuditModal.tsx → handleSubmit()`, the browser uploads the audio file (`role='homeowner_voice'`, `uploadedBy='installer'`) and all staged photos (`role='homeowner_photo'`) in parallel via `LivePlatformClient.uploadMedia()`.
  2. `NewAuditModal.tsx` calls `POST /api/v1/audits` with `mode="bulk_upload"` and the collected media IDs.
  3. `AgentOrchestrator.start_audit()` creates the installation, runs optional property enrichment, attaches all media records to the installation, and calls `backend/app/services/bulk_visit.py → process_bulk_after_visit()`.
  4. `process_bulk_after_visit()` executes 4 stages:
     - **Audio STT**: Transcribes `audio_item` via `VoiceMemoProcessor.transcribe_media()` (with `agent/voice.py → transcribe_audio()` fallback) and posts an installer `ChatMessage` containing the audio + transcript.
     - **Parallel photo classification**: Runs `_classify_and_inspect_photo()` across all photos via `asyncio.gather()` — OpenCV quality check + Gemini Vision (`_BulkPhotoInspectionOut` using the shared `DEFAULT_VISION_MODEL` imported from `vision/inspector.py`, choosing `point_id` + `slot_part_id` + observations, or `_guess_point_from_filename()` fallback) — and posts a `homeowner_photo` batch `ChatMessage` so the Photo Gallery populates automatically.
     - **Parallel checklist extraction & judging**: `_route_transcript_to_points()` routes Q&A segments and sentences by `_POINT_KEYWORDS` (with full-transcript fallback for short transcripts), then runs `extract_point_answers()` + `judge_point()` concurrently for all 12 points (with property-measured roof pitch pre-fill via `_build_measured_roof_pitch_item()` and missing-item gap reporting via `_build_missing_point_check()`).
     - **Cross-check, mirroring & flags**: Runs `run_cross_checks()`, `derive_photo_quality_checkbox()`, `mirror_filled_items()`, and `evaluate_flags()`, posts an assistant summary message, and returns `BulkVisitResult`.
  5. `AgentOrchestrator` persists the installation with `status = "submitted"` and `agent.state = "ready_for_review"`, skipping homeowner WS invites (`req.mode != "bulk_upload"`), and broadcasts `audit.created` to `/ws/platform`.
  6. **Per-item photo correction (`POST /api/v1/audits/{audit_id}/items/{item_id}/photo`)**: `AgentOrchestrator.submit_item_photo()` verifies media ownership, directly attaches installer-only documentation photos (fast path) or runs `bulk_visit.py → apply_item_photo_correction()` to re-inspect the photo, update mirrored points, recompute flags, and broadcast `audit.message_added`, `checklist.point_updated`, `audit.flags_updated`, and `audit.state_changed`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant UI as NewAuditModal / ProjectChecklistTab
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

    opt Missing/retake item photo correction
        UI->>AUD: POST /api/v1/audits/{id}/items/{item_id}/photo {media_id, note}
        AUD->>BULK: apply_item_photo_correction() (or direct installer attach)
        BULK-->>AUD: ItemPhotoCorrectionResult
        AUD-->>UI: 200 AuditDetail + WS point/flags/state events
    end
```
- **Data**: Reuses `installations`, `messages`, `media_objects`, `voice_transcriptions`. Request models: `CreateAuditRequest` (`mode: "bulk_upload"`, `bulk_audio_media_id`, `bulk_photo_media_ids`) and `UploadItemPhotoRequest` (`media_id`, `note`).
- **External dependencies**: Gradium STT, Gemini Vision (`DEFAULT_VISION_MODEL` from `vision/inspector.py`, default `gemini-3.8-flash`) and Gemini fast extraction (`GEMINI_FAST_MODEL`). Degrades to filename-keyword classification and regex heuristics offline.
- **State & side effects**: Creates 1–3 synthetic chat messages (audio+transcript, photo batch, summary), populates all 12 `PointCheck`s, flags, and media links in SQLite; does NOT notify the homeowner over `/ws/messaging`.
- **Error handling & edge cases**: Individual photo vision failures fall back to OpenCV + `_guess_point_from_filename()`. Unhandled bulk errors set `agent.state = "error"` and save `last_error` without aborting installation creation. `submit_item_photo()` rejects non-image media (`422`), cross-audit media (`403`), and homeowner-mode non-installer fields (`422`).
- **Tests**: Covered in `backend/tests/test_used_api_endpoints.py`, `backend/tests/test_ai_pipeline.py`, and `backend/tests/test_edge_cases.py` — run with `cd backend && uv run pytest tests/test_used_api_endpoints.py tests/test_edge_cases.py -q`.
- **How to modify safely**: `bulk_visit.py` now shares `DEFAULT_VISION_MODEL` from `vision/inspector.py`, but maintains its own `_POINT_KEYWORDS` routing map; update `_POINT_KEYWORDS` whenever adding or renaming points in `points.yaml`.

---

### 4.6 Property, 3D LoD2 Roof & Solar Intelligence

- **Purpose**: Automatically enriches each property address with geocoded coordinates, official Berlin ALKIS cadastre footprints, Berlin Umweltatlas building heights/roof shapes, German 3D LoD2 sloped roof planes (exact pitch, true sloped area, azimuth), EU PVGIS solar yield, optional Google Solar LiDAR, and 20 cm aerial orthophotos—feeding both the Solar & Roof tab and AI cross-checks.
- **Entry points**:
  - Automatic on audit creation: `AgentOrchestrator.start_audit()` (when `enrich_property=True` and `RSC_AUTO_ENRICH_PROPERTY=1`).
  - Automatic on UI load for pending audits & manual refresh: `SolarPropertyCard.tsx → triggerEnrich()`.
  - REST API (`backend/app/routes/audits.py`): `POST /api/v1/property/lookup`, `GET /api/v1/audits/{audit_id}/property`, `POST /api/v1/audits/{audit_id}/property/enrich`, `PATCH /api/v1/audits/{audit_id}/property`.
- **Flow**:
  1. `AgentOrchestrator.enrich_installation_property()` (or `lookup_property()` / `start_audit()`) calls `LivePropertyIntelService.enrich()` (`backend/app/services/property_intel.py`).
  2. Geocodes `address` via OpenStreetMap Nominatim (`_geocode_nominatim`) unless `(latitude, longitude)` are supplied (validated with strict finite bounds `allow_inf_nan=False`, `[-90, 90]` / `[-180, 180]`).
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
- **State & side effects**: Stores fetched orthophoto in `state/media/blobs/` + `thumbs/`; updates `installations.property_metadata_json`; feeds `pv_roof_pitch` pre-fill in `SiteCheckSessionAgent` and cross-checks (`flag_pv_size_exceeds_roof`, `flag_neighbour_distance_mismatch`) plus ClickHouse OLAP fleet solar capacity (`pv_kwp`, `annual_kwh`).
- **Error handling & edge cases**: If geocoding fails, returns `status="failed"`. Berlin-specific WFS/WMS services gate on `is_in_berlin(lat, lon)` (`BERLIN_BBOX`), and LoD2 gates on `is_in_germany(lat, lon)`. Rejects `NaN`/`Inf` coordinates (`422`).
- **Tests**: `backend/tests/test_property_lod2.py` — run with `cd backend && uv run pytest tests/test_property_lod2.py -q`.
- **How to modify safely**: Keep pure geometry math (`analyze_3d_roof_polygon`, `recompute_roof_and_solar_metrics`) decoupled from `httpx` so unit tests stay fast and offline. Inject stub `PropertyIntelProvider` via `create_app(property_service=...)` in API tests.

---

### 4.7 Installer Backoffice Workspace, Reviews, Scheduled Calls & Decisions

- **Purpose**: Provides installers with a live operations dashboard, clustered Leaflet map + filterable project split view, per-project dossier workspace (Checklist with inline edits & photo upload, Photo Gallery/Viewer, Chat, Solar & Roof, 3D Site Tour, Flags & Audit with persistent flag dismissal), manual pause/resume, direct chat/nudge, follow-up requests (`request-more`), and final decision workflows (`approve`, `call`, `visit`) with revert and homeowner call confirmation.
- **Entry points**:
  - UI: `backoffice-frontend/src/office/v2/BackofficePlatform.tsx` (routes `/office`, `/office/projects`, `/office/projects/:auditId`), state managed by `backoffice-frontend/src/office/v2/hooks/useAuditsWorkspace.ts`, command palette (`Cmd/Ctrl+K`, `G D/P/3/E` chords), `ProjectMap.tsx`, `ProjectWorkspace.tsx`, `ProjectHeader.tsx`, `ProjectChecklistTab.tsx`, `ProjectFlagsTab.tsx`, `JsonModal.tsx`.
  - REST & WS API (`backend/app/routes/audits.py`): `GET /api/v1/audits`, `POST /api/v1/audits`, `GET /api/v1/audits/{id}`, `GET /api/v1/audits/{id}/state`, `PATCH /api/v1/audits/{id}`, `PATCH /api/v1/audits/{id}/items/{item_id}`, `POST /api/v1/audits/{id}/items/{item_id}/photo`, `POST /api/v1/audits/{id}/flags/{flag_id}/dismiss`, `POST /api/v1/audits/{id}/request-more`, `POST /api/v1/audits/{id}/messages`, `POST /api/v1/audits/{id}/nudge`, `POST /api/v1/audits/{id}/decision`, `POST /api/v1/audits/{id}/decision/revert`, `WS /ws/platform`.
- **Flow**:
  1. `useAuditsWorkspace.ts` loads all audits (`GET /api/v1/audits?status=all&sort=updated_desc`) and online phones (`GET /api/v1/messaging/online-phones`), subscribes to `WS /ws/platform` via `LivePlatformClient.subscribe()`, and runs a 15s visibility-aware fallback poll.
  2. Live WS events (`audit.created`, `audit.state_changed`, `checklist.point_updated`, `audit.message_added`, `audit.flags_updated`, `homeowner.presence_changed`) patch React state in real time; `audit.state_changed` also debounces (250 ms) a full `getAudit()` sync for the open project.
  3. **Inline Checklist Edit (`PATCH /api/v1/audits/{id}/items/{item_id}`)**: `ProjectChecklistTab.tsx` invokes `onPatchItem` → `routes/audits.py → patch_audit_item()`, which acquires `orchestrator.lock_for(audit_id)`, updates the item with `source="installer"` and `expected_version`, propagates mirrored fields via `apply_mirrored_items_to_points()`, recomputes point verdicts via `recompute_point_verdict()`, re-evaluates domain flags via `evaluate_flags_async()`, and broadcasts `checklist.point_updated`, `audit.flags_updated`, and `audit.state_changed`.
  4. **Persistent Flag Dismissal (`POST /api/v1/audits/{id}/flags/{flag_id}/dismiss`)**: `ProjectFlagsTab.tsx` invokes `onDismissFlag` → `routes/audits.py → dismiss_audit_flag()`, which acquires `orchestrator.lock_for(audit_id)`, calls `SQLiteStore.dismiss_flag()` (removing the flag AND marking its linked checklist items complete with `recompute_point_verdict()`), and broadcasts `checklist.point_updated`, `audit.flags_updated`, `audit.state_changed`, and `thread.updated`.
  5. **Request More / Direct Message / Nudge / Pause**: `POST /api/v1/audits/{id}/request-more` invokes `AgentOrchestrator.handle_request_more()` to reopen points and follow up with the homeowner; `PATCH /api/v1/audits/{id}` pauses/resumes the agent; `POST /api/v1/audits/{id}/messages` (with cross-audit media ownership check) and `/nudge` inject installer messages (sanitizing raw operator phones to `"Reonic Engineer"` via `_resolve_installer_sender_name()`).
  6. **Decisions & Scheduled Call Loop**:
     - `POST /api/v1/audits/{id}/decision` records `Decision(by, at, choice, note)` under `orchestrator.lock_for(audit_id)` + `expected_version` and sets status to `approved`, `call`, or `visit`.
     - If `choice == "call"`, `submit_decision()` automatically sends a scheduled-call message to the homeowner with `Accept scheduled call` and `Reject scheduled call` quick replies.
     - Homeowner replies are intercepted BEFORE the checklist AI agent in `AgentOrchestrator.handle_homeowner_message()`, updating status to `call_confirmed` or `call_rejected` and sending an automated confirmation reply.
     - `POST /api/v1/audits/{id}/decision/revert` clears `decision`, restoring status to `submitted` (if all points complete) or `in_progress`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant BO as backoffice-frontend (ProjectWorkspace)
    participant API as routes/audits.py
    participant DB as SQLiteStore (lock_for + expected_version)
    participant HUB as WsHub
    participant HO as clientchat-frontend

    BO->>API: POST /api/v1/audits/{id}/flags/{flag_id}/dismiss
    API->>DB: dismiss_flag() (remove flag + complete linked items)
    API->>HUB: broadcast_platform(point_updated + flags_updated + state_changed)
    API->>HUB: send_to_phone(thread.updated)
    API-->>BO: 200 AuditDetail

    BO->>API: POST /api/v1/audits/{id}/decision {choice: "call", by}
    API->>DB: save_installation_state(status="call", expected_version)
    API->>HUB: send_to_phone(scheduled-call message w/ Accept/Reject quick_replies)
    HUB-->>HO: Show scheduled call message + quick replies
    HO->>API: WS message.send {text: "Accept scheduled call"}
    API->>HUB: send_to_phone(confirmation) & broadcast_platform(status=call_confirmed)
    HUB-->>BO: Update audit badge to Call Confirmed
```
- **Data**: SQLite `installations` table (`status`, `mode`, `installer_note`, `requested_point_ids_json`, `checklist_json`, `agent_state_json`, `flags_json`, `decision_json`, `session_version`, `unread_by_homeowner_count`). Valid `AuditStatus` values: `pending_contact`, `in_progress`, `submitted`, `more_requested`, `approved`, `call`, `call_confirmed`, `call_rejected`, `visit`.
- **External dependencies**: Esri ArcGIS map tiles (Light Gray + World Imagery) in `ProjectMap.tsx` (Leaflet + Supercluster).
- **State & side effects**: Mutates `installations` and `messages`, increments `session_version` (optimistic locking), fires ClickHouse OLAP change hooks, pushes WS events to `/ws/platform` and `/ws/messaging`, stores sidebar collapse preference in `localStorage['rsc_sidebar_collapsed_v2']`.
- **Error handling & edge cases**: Missing audit/item/flag returns `404`; optimistic locking conflicts (`ConcurrencyConflictError`) return `409`; cross-audit media attachment in direct messages returns `403`; empty direct messages return `422`. `LivePlatformClient` retries initial `refreshAudits()` once after 400 ms on transient failure (skipping retry on `401`).
- **Tests**: `backend/tests/test_backend_api.py`, `backend/tests/test_edge_cases.py`, `backend/tests/test_used_api_endpoints.py` — run with `cd backend && uv run pytest tests/test_backend_api.py tests/test_edge_cases.py -q`.
- **How to modify safely**: Wrap every mutating audit route in `async with container.orchestrator.lock_for(audit_id):` and pass `expected_version=audit.session.version` to `save_installation_state()`. When changing `AuditStatus` literals, update `backend/app/models.py`, `OPEN_STATUSES`/`CLOSED_STATUSES` in `backend/app/store/database.py`, `backoffice-frontend/src/api/contracts.ts`, `clientchat-frontend/src/api/contracts.ts`, and `backoffice-frontend/src/office/v2/utils/formatters.ts`.

---

### 4.8 3D House Tour Reconstruction & SparkJS Splat Viewer (3DGS / SPZ v2)

- **Purpose**: Reconstructs interactive 3D Gaussian Splatting (`.spz` Niantic SPZ v2) room models from smartphone walkthrough videos so installers can orbit rooms in WebGL2 (`@sparkjsdev/spark`), jump between camera presets, inspect 3D risk pins, and verify VDE clearances—supporting both live GCP Cloud Run L4 GPU jobs and an out-of-the-box `local_demo` mode.
- **Entry points**:
  - UI: `backoffice-frontend/src/office/Scene3DPage.tsx` (route `/office/3d`) and `ProjectWorkspace.tsx` (`3D Site Tour` tab) rendering `HouseTourPanel.tsx` and `SplatViewer.tsx`.
  - REST & SSE API (`backend/app/routes/scenes3d.py`): `GET /api/v1/scenes3d/config`, `GET /api/v1/audits/{audit_id}/scenes3d`, `POST /api/v1/audits/{audit_id}/scenes3d/upload-url`, `PUT|POST /api/v1/scenes3d/jobs/{job_id}/upload`, `POST /api/v1/scenes3d/jobs/{job_id}/start`, `GET /api/v1/scenes3d/jobs/{job_id}`, `GET /api/v1/scenes3d/jobs/{job_id}/progress`, `GET /api/v1/scenes3d/jobs/{job_id}/events` (SSE), `POST /api/v1/scenes3d/jobs/{job_id}/webhook`, `GET /api/v1/scenes3d/jobs/{job_id}/asset/{filename}`.
- **Flow**:
  1. `HouseTourPanel.tsx` loads config (`fetchScene3DConfig()`) and existing scenes (`listAuditScenes3D(auditId)`). On the backend, `Scene3DService.list_scenes()` auto-seeds `s3d_demo_becker_utility` (`ensure_demo_scene()`) with a procedurally generated Niantic SPZ v2 utility room (`generate_demo_room_spz()` + `pack_spz_v2()`) when requested.
  2. For a new scan, installer selects a `.mp4`/`.mov`/`.webm` video (up to `500 MB`), zone name, and preset (`fast` = AnySplat, `quality` = DA3 Metric + gsplat) in `HouseTourPanel.tsx → handleStartUploadAndReconstruct()`.
  3. Frontend calls `POST /api/v1/audits/{id}/scenes3d/upload-url` → `Scene3DService.create_upload_session()`. In `gcp` mode it issues a GCS V4 signed `PUT` URL (falling back to the FastAPI proxy if ADC lacks signing permissions); in `local_demo` mode it returns `/api/v1/scenes3d/jobs/{job_id}/upload`.
  4. `uploadVideoToSignedUrl()` streams the video via `XMLHttpRequest` with live upload progress. When proxied through FastAPI, `routes/scenes3d.py` streams chunks straight to disk via `stream_request_body_to_tempfile()` / `stream_upload_file_to_tempfile()` and `Scene3DService.save_uploaded_video_file()` (never buffering 500 MiB videos in RAM, uploading to GCS via `_upload_file_to_gcs()` in `gcp` mode), then frontend calls `POST /api/v1/scenes3d/jobs/{job_id}/start`.
  5. `Scene3DService.start_reconstruction()`:
     - **`gcp` mode**: Dispatches Cloud Run Jobs v2 API (`_start_gcp_cloud_run_job()`) passing job env vars to `infra/gcp-3dgs/worker/reconstruct.py`. Worker extracts sharp keyframes, runs 3DGS (`anysplat` / `da3_gsplat` / `pointcloud_fallback`), compresses to `.spz`, writes `progress.json`/`metadata.json`/`scene.spz` to GCS, and posts webhooks to `POST /api/v1/scenes3d/jobs/{job_id}/webhook` (validated against job-scoped GCS/asset URLs via `_validate_job_gcs_uri()` and `_validate_webhook_asset_url()`). Even without a public webhook URL, `Scene3DService._sync_gcp_job_from_gcs()` polls GCS (`metadata.json`, `error.json`, `progress.json`) and Cloud Run Executions API transparently on read.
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
    UI->>GCS: PUT raw video bytes (XHR w/ progress; FastAPI streams to tempfile)
    UI->>API: POST /api/v1/scenes3d/jobs/{job_id}/start
    API->>RUN: Trigger Cloud Run Job (gcp) or asyncio task (local_demo)
    API-->>UI: Scene3DJob (status=queued)
    loop Every 1.5s while in-flight
        UI->>API: GET /api/v1/scenes3d/jobs/{job_id}
        API->>GCS: _sync_gcp_job_from_gcs() (progress.json / metadata.json)
        API-->>UI: Scene3DJob (progress_pct, stage_message, progress_detail)
    end
    RUN-->>API: POST /api/v1/scenes3d/jobs/{job_id}/webhook (secret & URI validated)
    UI->>API: GET /api/v1/scenes3d/jobs/{job_id}/asset/scene.spz
    API-->>UI: Gzipped Niantic SPZ v2 binary -> SplatViewer WebGL2
```
- **Data**: JSON file store `state/scenes_3d/jobs.json` (atomic temp-file replace under `threading.Lock`) + per-job folders `state/scenes_3d/{job_id}/` containing video, `thumbnail.jpg`, `scene.spz`. Models in `backend/app/services/scene3d.py`: `Scene3DJob`, `Scene3DProgressDetail`, `CameraPreset`, `RiskPin3D`, `MetricRuler3D`.
- **External dependencies**: In `gcp` mode: `google-cloud-storage`, `google-auth`, Cloud Run Jobs v2 API, GCS buckets (`GCP_3DGS_RAW_BUCKET`, `GCP_3DGS_SCENES_BUCKET`). Note: `google-cloud-storage` and `google-auth` are imported lazily and are NOT listed in `backend/pyproject.toml`. Frontend `scenes3dClient.ts` also includes a full in-browser demo simulator fallback when backend is unreachable or in mock mode.
- **State & side effects**: Writes up to 500 MiB videos and `.spz` binaries to `state/scenes_3d/`; transparently downloads and caches remote GCS `.spz` assets on disk inside `resolve_asset_path()`.
- **Error handling & edge cases**:
  - Strict path-traversal validation (`SAFE_ID_RE`, `SAFE_FILENAME_RE`, `candidate.is_relative_to(job_dir)`).
  - Webhook authentication checks `X-Webhook-Secret`, `X-Scene3D-Webhook-Secret`, `X-Scene3D-Secret`, or `Authorization: Bearer` via `hmac.compare_digest` when `GCP_3DGS_WEBHOOK_SECRET` is set, and rejects arbitrary out-of-scope GCS URIs / asset URLs (`_validate_job_gcs_uri()`, `_validate_webhook_asset_url()`).
  - Both frontend (`scenes3dClient.ts`, `HouseTourPanel.tsx`) and backend (`MAX_VIDEO_UPLOAD_BYTES`) enforce a 500 MB cap.
- **Tests**: `backend/tests/test_scenes3d.py` — run with `cd backend && uv run pytest tests/test_scenes3d.py -q`.
- **How to modify safely**:
  - `Scene3DService` is lazily attached to `app.state.scene3d_service` in `routes/scenes3d.py → get_scene3d_service()` (not inside `AppContainer`).
  - `scenes3dClient.ts` translates field-name differences (`progress_pct` ↔ `progress`, `stage_message` ↔ `stage_label`, `pin_id` ↔ `id`, `note` ↔ `description`) inside `normalizeJob()`. Keep that adapter updated if changing backend response schemas.
  - > ⚠️ Unverified: The GPU ML reconstruction backends inside `infra/gcp-3dgs/worker/reconstruct.py` (`anysplat`, `da3_gsplat`, `pointcloud_fallback`) and `infra/gcp-3dgs/terraform/` were not executed on live GCP GPU hardware during this audit.

---

### 4.9 Telemetry, PII Masking & ClickHouse Hybrid OLAP Observability

- **Purpose**: Provides real-time AI observability, security/2FA audit logging, PII redaction tracking, and fleet-wide solar/risk OLAP analytics by combining OpenTelemetry OTLP export, batched ClickHouse SQL event logging (`rsc_events`), live SQLite → ClickHouse OLAP table replication (`rsc_audits`, `rsc_flags`, `rsc_messages`), and an in-process rolling mirror (`_AnalyticsMirror`) displayed in the backoffice.
- **Entry points**:
  - Initialization: `backend/app/main.py → create_app()` calls `init_telemetry(application)`; `backend/app/deps.py → build_container()` creates `ClickHouseOLAPSync` and registers `store.set_change_hooks(on_audit_changed=..., on_message_added=...)`; `lifespan()` flushes both telemetry and OLAP sync on shutdown.
  - REST API (`backend/app/routes/telemetry.py`, all backoffice-authenticated): `GET /api/v1/telemetry/overview`, `GET /api/v1/telemetry/fleet`, `POST /api/v1/telemetry/backfill`, `POST /api/v1/telemetry/flush`; plus `GET /api/v1/health/details` in `main.py`.
  - CLI backfill: `cd backend && uv run python scripts/backfill_clickhouse.py`.
  - Backoffice UI: `backoffice-frontend/src/office/ClickHouseTelemetryPanel.tsx` (embedded in `EvalPage.tsx` at `/office/eval`), backed by `backoffice-frontend/src/api/telemetryClient.ts`.
- **Flow**:
  1. **OTLP + SQL Telemetry (`backend/app/telemetry.py`)**: `init_telemetry(app)` calls `resolve_telemetry_config()`, which resolves OTLP endpoints (`OTEL_EXPORTER_OTLP_ENDPOINT` or `.otel.` / port `4317`/`4318` in `CLICKHOUSE_HOST`) and SQL hosts (`CLICKHOUSE_SQL_HOST` or non-OTLP `CLICKHOUSE_HOST`). Automatically disables remote export under `pytest` (when `PYTEST_CURRENT_TEST` or `pytest` in `sys.modules`, unless `RSC_TELEMETRY_ALLOW_IN_TESTS=1`).
  2. Sets up `TracerProvider` (`/v1/traces`), `LoggerProvider` (`/v1/logs`) + `_MaskedOtelLogHandler` on Python logger `app` (INFO+), `MeterProvider` (`/v1/metrics`) with counters/histograms (`rsc.analytics.events`, `rsc.security.events`, `rsc.llm.tokens`, `rsc.turn.duration_ms`, `rsc.llm.duration_ms`, `rsc.vision.duration_ms`, `rsc.voice.duration_ms`), `FastAPIInstrumentor`, and a persistent background `_ClickHouseBatchWriter` (`batch_size=50`, `flush_interval_s=2.0`, `max_queue_size=4096`) writing to `rsc_events`.
  3. Every call to `emit_analytics_event()`, `emit_security_event()`, `record_llm_metrics()`, `record_vision_metrics()`, `record_voice_metrics()`, or `emit_eval_run_event()` masks PII via `mask_pii()` (IBAN, meter serial `1XXX...`, DOB, email, phone), updates the thread-safe rolling `_AnalyticsMirror` (p50/p95 latencies, token counts, cache hit rates, security & PII redaction totals, recent events), and forwards to OTLP + `_ClickHouseBatchWriter`.
  4. **Hybrid SQLite → ClickHouse OLAP Sync (`backend/app/services/clickhouse_olap.py`)**: Whenever `SQLiteStore` mutates an installation or inserts a message, `_notify_audit_changed()` / `_notify_message_added()` enqueue PII-free snapshots into `ClickHouseOLAPSync` (`sync_audit()`, `sync_message()`, and `sync_flag_dismissed()`), which batches inserts into ClickHouse tables `rsc_audits` (`ReplacingMergeTree`), `rsc_flags` (`ReplacingMergeTree`), and `rsc_messages` (`MergeTree`).
  5. **Backoffice Dashboard (`ClickHouseTelemetryPanel.tsx`)**: Polls `GET /api/v1/telemetry/overview` (`get_telemetry_overview()`, merging `_AnalyticsMirror` + 24h ClickHouse SQL aggregates when available) and `GET /api/v1/telemetry/fleet` (`ClickHouseOLAPSync.query_fleet_analytics()`, querying ClickHouse SQL or falling back cleanly to SQLite live aggregates) every 15s, with buttons for `Sync SQLite → ClickHouse` (`POST /api/v1/telemetry/backfill`) and `Flush to ClickHouse` (`POST /api/v1/telemetry/flush`).
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant APP as FastAPI / Agent / Auth / SQLiteStore
    participant TEL as app/telemetry.py (_AnalyticsMirror & BatchWriter)
    participant OLAP as services/clickhouse_olap.py
    participant CH as ClickHouse Cloud (OTLP + SQL)
    participant UI as ClickHouseTelemetryPanel.tsx

    APP->>TEL: emit_analytics_event() / emit_security_event() / record_*_metrics()
    TEL->>TEL: mask_pii() + update _AnalyticsMirror
    TEL->>CH: OTLP (/v1/traces,logs,metrics) + _ClickHouseBatchWriter (rsc_events)

    APP->>OLAP: SQLite change hook (on_audit_changed / on_message_added)
    OLAP->>CH: Batched PII-free inserts (rsc_audits, rsc_flags, rsc_messages)

    UI->>TEL: GET /api/v1/telemetry/overview
    TEL-->>UI: Mirror KPIs + 24h ClickHouse SQL summary
    UI->>OLAP: GET /api/v1/telemetry/fleet
    OLAP->>CH: Query fleet solar & risk aggregates (or SQLite fallback)
    OLAP-->>UI: FleetAnalyticsResponse (kWp, MWh, top_flags, top_cities)
```
- **Data**:
  - ClickHouse `rsc_events` (`MergeTree`, partitioned by `toYYYYMM(ts)`, ordered by `(category, event_type, ts, audit_id)`).
  - ClickHouse `rsc_audits` (`ReplacingMergeTree(synced_at)`), `rsc_flags` (`ReplacingMergeTree(synced_at)`), `rsc_messages` (`MergeTree`) — strictly PII-free (coarse city only, no homeowner names/phones/street addresses/message text).
- **External dependencies**: `opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-http`, `opentelemetry-instrumentation-fastapi`, `clickhouse-connect`. All network calls have tight timeouts (2–5s) and degrade silently to `_AnalyticsMirror` + SQLite fallback if ClickHouse is unreachable or unconfigured.
- **State & side effects**: Process-wide `_RUNTIME` and `_ANALYTICS` singletons in `telemetry.py`; background daemon threads for `_ClickHouseBatchWriter` and `ClickHouseOLAPSync`; `_MaskedOtelLogHandler` attached to `logging.getLogger("app")`.
- **Error handling & edge cases**: `_MaskedOtelLogHandler` skips `app.telemetry*` logger records to prevent infinite error recursion. Transport errors close and reset the `clickhouse_connect` client cleanly so the next batch reconnects without leaking sockets. `query_fleet_analytics()` transparently falls back to SQLite when ClickHouse SQL is unconfigured or empty (`source: "sqlite_fallback"` or `"clickhouse_sql_empty_fallback"`).
- **Tests**: `backend/tests/test_telemetry.py` — run with `cd backend && uv run pytest tests/test_telemetry.py -q`.
- **How to modify safely**: Always pass untrusted homeowner/installer text through `mask_pii()` before adding custom span attributes or log payloads. Never write street addresses, names, phone numbers, or raw transcripts into `rsc_audits`/`rsc_flags`/`rsc_messages`. In tests that inspect telemetry, call `shutdown_telemetry()` and `reset_analytics_mirror()` in teardown.

---

### 4.10 Evaluation Harness (Point Cases & Simulated Homeowners)

- **Purpose**: Quantifies AI pipeline accuracy (verdict accuracy, missing-item recall, retake precision, value accuracy, flag recall, decision accuracy, median turn latency) across deterministic point cases and 6 end-to-end simulated homeowner personas, and surfaces the latest results live in the backoffice Evaluation page.
- **Entry points**:
  - CLI point cases: `cd backend && uv run python ../eval/run_point_cases.py [--llm] [--real-photos]`
  - CLI full benchmark: `cd backend && uv run python ../eval/simulate.py [--llm]`
  - REST API: `GET /api/v1/eval/latest` (`backend/app/routes/telemetry.py → get_latest_eval_report()`, requires backoffice auth).
  - Backoffice UI: `backoffice-frontend/src/office/EvalPage.tsx` (route `/office/eval`), fetching via `telemetryClient.ts → fetchLatestEvalReport(apiMode)` and embedding `<ClickHouseTelemetryPanel />`.
- **Flow**:
  1. `eval/run_point_cases.py → run_point_cases()` loads `eval/point_cases/cases.yaml`, generates synthetic OpenCV images (`_make_synthetic_image`: `dark`, `blurry`, crisp) or loads `mock_photo_check` / real Reonic photos (`data/`), runs `inspect_photo()` → `extract_point_answers()` → `judge_point()` → `evaluate_flags()`, and scores KPIs + failure records.
  2. `eval/simulate.py → run_all_evals()` calls `run_point_cases()`, loads 6 scenarios from `eval/truth_sheets.py → build_truth_sheets()` (Becker, Fischer, Hoffmann × `accurate`/`sloppy` personas), drives `SiteCheckSessionAgent` in a loop up to 30 turns (`simulate_one()`), computes suggested decisions (`approve`/`call`/`visit`) against `TruthSheet.expected_decision`, emits `emit_eval_run_event(report)` to telemetry, and writes `eval/results/latest.json`.
  3. Opening `/office/eval` mounts `EvalPage.tsx`, which calls `fetchLatestEvalReport(apiMode)` → `GET /api/v1/eval/latest`. `routes/telemetry.py → get_latest_eval_report()` serves `eval/results/latest.json` if present (otherwise falls back to `fixtures/eval_latest.json`), while `ClickHouseTelemetryPanel` renders live telemetry and OLAP fleet stats right above the KPI grid.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant CLI as eval/simulate.py
    participant PC as eval/run_point_cases.py
    participant SA as SiteCheckSessionAgent
    participant OUT as eval/results/latest.json
    participant API as routes/telemetry.py
    participant UI as EvalPage.tsx

    CLI->>PC: run_point_cases(use_llm=false)
    PC->>PC: inspect_photo -> extract_point_answers -> judge_point -> evaluate_flags
    PC-->>CLI: point_cases KPIs & failures[]
    loop 6 TruthSheet personas
        CLI->>SA: start_session() + handle_homeowner_message() x turns
        SA-->>CLI: Final checklist + flags
    end
    CLI->>OUT: Write JSON benchmark report (+ emit_eval_run_event)
    UI->>API: GET /api/v1/eval/latest
    API->>OUT: Read eval/results/latest.json (fallback: fixtures/eval_latest.json)
    API-->>UI: 200 EvalResults -> render KPIs & simulated runs
```
- **Data**: `eval/point_cases/cases.yaml`, `eval/truth_sheets.py`, `eval/results/latest.json`, `fixtures/eval_latest.json`.
- **External dependencies**: None in default offline mode; optional Gemini API with `--llm` and local Reonic photos (`data/`) with `--real-photos`.
- **State & side effects**: Overwrites `eval/results/latest.json`; creates temporary synthetic JPEGs inside `tempfile.TemporaryDirectory()`.
- **Error handling & edge cases**: Uses `unittest.mock.patch` on `app.agent.session_agent.inspect_photos_parallel` and `Path.exists` inside `simulate_one()` to feed pre-defined `PhotoCheck` fixtures cleanly. If `eval/results/latest.json` is missing or unreadable, `/api/v1/eval/latest` seamlessly serves `fixtures/eval_latest.json` (`is_fixture: true`).
- **Tests**: `eval/run_point_cases.py` and `eval/simulate.py` themselves serve as the evaluation suite (also covered indirectly by `backend/tests/test_ai_pipeline.py` and `backend/tests/test_telemetry.py`).
- **How to modify safely**: Keep the JSON schema written by `eval/simulate.py` aligned with `EvalResults` in `backoffice-frontend/src/types.ts` and `fixtures/eval_latest.json`.

---

### 4.11 Canonical Audit JSON Export & Per-Service API Keys

- **Purpose**: Exposes a complete, canonical JSON representation of any site audit (metadata, summary counts, full `AuditDetail`, Reonic-compatible `checklist_output`, media index, voice transcriptions, and 3D scenes) both inside the backoffice UI (`JsonModal.tsx`) and over a public service-to-service endpoint authenticated by per-service revocable/rotatable API keys (`ServiceApiKeysModal.tsx`).
- **Entry points**:
  - Backoffice UI: `ProjectWorkspace.tsx` → `JsonModal.tsx` (`Complete Export` / `Checklist Output` / `Raw Audit` tabs, copy & download) and `BackofficePlatform.tsx` → `ServiceApiKeysModal.tsx` (create, copy-once, rotate, revoke keys + cURL snippet).
  - REST API (`backend/app/routes/audits.py`):
    - `GET /api/v1/audits/{audit_id}/export` (accepts backoffice session cookie/Bearer OR a service API key)
    - `GET /api/v1/public/audits/{audit_id}/export` (external service-to-service endpoint; requires a valid service API key or `RSC_EXPORT_API_KEY`)
    - `GET /api/v1/export-api/keys`, `POST /api/v1/export-api/keys`, `POST /api/v1/export-api/keys/{key_id}/rotate`, `DELETE /api/v1/export-api/keys/{key_id}` (all require backoffice auth).
- **Flow**:
  1. **Service Key Lifecycle**: Installer opens `ServiceApiKeysModal.tsx` → enters a service name (e.g., `"Reonic CRM"`) → `POST /api/v1/export-api/keys` → `SQLiteStore.create_service_api_key()` generates a secret (`rsc_sk_...`), stores only its `key_prefix` and SHA-256 `token_hash` in `service_api_keys`, and returns the raw key once in `CreateServiceApiKeyResponse`.
  2. Keys can be rotated in place (`POST /api/v1/export-api/keys/{key_id}/rotate` → `rotate_service_api_key()`, immediately invalidating the previous secret while preserving `key_id`) or revoked (`DELETE /api/v1/export-api/keys/{key_id}` → `revoke_service_api_key()`).
  3. **External Retrieval**: An external system calls `GET /api/v1/public/audits/{audit_id}/export` passing the key via `X-API-Key`, `Authorization: Bearer`, or `?api_key=`.
  4. `routes/audits.py → public_export_audit_json()` extracts the key (`_extract_export_api_key()`), validates it via `_validate_service_api_key()` (checking optional `RSC_EXPORT_API_KEY` via `hmac.compare_digest` and then `SQLiteStore.validate_service_api_key()`, which atomically increments `access_count` and updates `last_used_at`).
  5. `_build_audit_export_payload()` assembles `AuditExportPayload` (`export_version="1.0"`, `all_steps_complete=are_all_audit_steps_complete(audit)`, `AuditExportSummary`, `audit`, `_build_checklist_output(audit)`, `media[]`, `voice_transcriptions[]`, and non-demo `scenes3d[]`).
  6. `_render_audit_export_response()` enforces `?require_complete=true` (returning HTTP `409` if any checklist point or installer field remains incomplete), selects `?format=complete` or `?format=checklist`, adds `Content-Disposition: attachment; filename="site_audit_..."` when `?download=true`, and sets headers `Cache-Control: no-store`, `X-Audit-Id`, `X-Audit-Status`, and `X-Audit-All-Steps-Complete`.
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant BO as ServiceApiKeysModal.tsx
    participant API as routes/audits.py
    participant DB as SQLiteStore (service_api_keys)
    participant CRM as External CRM / ERP Service

    BO->>API: POST /api/v1/export-api/keys {service_name: "Reonic CRM"}
    API->>DB: create_service_api_key() (stores sha256 hash only)
    API-->>BO: 201 {key: ServiceApiKeyInfo, api_key: "rsc_sk_..."} (shown once)

    CRM->>API: GET /api/v1/public/audits/{id}/export?format=complete&require_complete=true (X-API-Key)
    API->>DB: validate_service_api_key(sha256) -> bump access_count & last_used_at
    API->>API: _build_audit_export_payload() + are_all_audit_steps_complete()
    alt require_complete=true and incomplete
        API-->>CRM: 409 Conflict
    else ready
        API-->>CRM: 200 AuditExportPayload (Cache-Control: no-store, X-Audit-*)
    end
```
- **Data**:
  - SQLite table `service_api_keys` (`key_id`, `service_name`, `key_prefix`, `token_hash` UNIQUE SHA-256, `created_at`, `updated_at`, `last_used_at`, `access_count`, `revoked_at`).
  - Pydantic contracts in `backend/app/models.py`: `ExportMediaItem`, `AuditExportSummary`, `AuditExportPayload`, `CreateServiceApiKeyRequest`, `ServiceApiKeyInfo`, `CreateServiceApiKeyResponse`, `ServiceApiKeyListResponse`.
- **External dependencies**: None (pure SQLite + in-process assembly; gracefully returns `scenes3d: []` if `Scene3DService` is unavailable).
- **State & side effects**: Writes/updates `service_api_keys` rows (`access_count`, `last_used_at`, `revoked_at`); never mutates audit state.
- **Error handling & edge cases**: Invalid/missing/revoked API key returns `401`; unknown audit returns `404`; `?require_complete=true` on an unfinished audit returns `409`; empty/whitespace `service_name` returns `422`. In `JsonModal.tsx`, the Download JSON button stays disabled until `areAllAuditStepsComplete(audit)` is `true` (showing remaining unanswered count in tooltip).
- **Tests**: `backend/tests/test_audit_export.py` — run with `cd backend && uv run pytest tests/test_audit_export.py -q`.
- **How to modify safely**: Keep `are_all_audit_steps_complete()` in `backend/app/routes/audits.py` and `areAllAuditStepsComplete()` in `backoffice-frontend/src/office/contextJson.ts` strictly in sync. Never store plaintext API keys in SQLite or return `token_hash` in API responses.

---

### 4.12 Standalone Engineering DevBlog & Single-Origin Nginx Deployment

- **Purpose**: Serves a public, zero-auth engineering DevBlog (`/devblog`, `/devblog/:slug`) detailing 12 architecture deep-dives with interactive flowcharts and screenshots, and packages all three web apps (`clientchat-frontend`, `backoffice-frontend`, DevBlog) plus FastAPI REST/WS/SSE under a single public HTTPS origin via Nginx + Certbot + GCP Cloud Endpoints DNS.
- **Entry points**:
  - DevBlog multi-page Vite entry: `backoffice-frontend/devblog.html` → `backoffice-frontend/src/devblog/main.tsx` → `DevBlogApp.tsx` (routes `/devblog`, `/devblog/:slug`, 12 posts registered in `src/devblog/posts/index.ts`, screenshots in `backoffice-frontend/public/devblog/screenshots/`).
  - Dev server rewrite: `standaloneDevblogRoutePlugin()` in `backoffice-frontend/vite.config.ts` rewrites `/devblog` and `/devblog/*` (excluding static assets) to `/devblog.html`.
  - Production edge & deploy scripts (`infra/nginx/`): `sitecheck-copilot.conf`, `deploy-frontends.sh`, `openapi-dns.yaml`, `README.md`.
- **Flow**:
  1. Running `cd backoffice-frontend && npm run build` builds TWO Rollup HTML entries (`index.html` for `/office/*`, `devblog.html` for `/devblog/*`) with shared asset directory `backoffice-assets/` so backoffice bundles never collide with `clientchat-frontend`'s `assets/` when served from one origin.
  2. `./infra/nginx/deploy-frontends.sh` builds both frontends and publishes their `dist/` artifacts to the Nginx web roots.
  3. Nginx (`infra/nginx/sitecheck-copilot.conf`, TLS via Let's Encrypt on GCP Cloud Endpoints subdomain defined in `openapi-dns.yaml`) routes:
     - `/`, `/messaging`, `/chat` → `clientchat-frontend`
     - `/devblog`, `/devblog/*` → `devblog.html` (public, no auth)
     - `/office`, `/office/*`, `/login`, `/home/:token` → `backoffice-frontend`
     - `/api/v1/*`, `/ws/*`, `/health`, `/fixtures/*`, `/docs`, `/openapi.json` → FastAPI on `127.0.0.1:8000` (with WebSocket upgrade headers, SSE buffering disabled, and 500 MB `client_max_body_size`).
- **Sequence diagram**:
```mermaid
sequenceDiagram
    participant USR as Browser (Phone / Desktop)
    participant NGX as Nginx HTTPS (sitecheck-copilot.conf)
    participant SPA as Static dist/ (clientchat, backoffice, devblog)
    participant API as FastAPI :8000

    USR->>NGX: GET / or /messaging
    NGX->>SPA: Serve clientchat-frontend/dist/index.html
    USR->>NGX: GET /devblog/session-agent
    NGX->>SPA: Serve backoffice-frontend/dist/devblog.html (no auth)
    USR->>NGX: GET /office/projects/:id
    NGX->>SPA: Serve backoffice-frontend/dist/index.html
    USR->>NGX: /api/v1/* or /ws/* (SSE / WS / 500MB video)
    NGX->>API: Reverse proxy to 127.0.0.1:8000
```
- **Data**: Static TypeScript post modules under `backoffice-frontend/src/devblog/posts/*.ts` (`DevBlogPost` in `src/devblog/types.ts`) and PNG screenshots in `backoffice-frontend/public/devblog/screenshots/`. No database tables.
- **External dependencies**: Nginx, Certbot (Let's Encrypt TLS required for browser microphone/camera APIs on mobile devices), GCP Cloud Endpoints DNS (`infra/nginx/openapi-dns.yaml`).
- **State & side effects**: Purely static frontend build; `deploy-frontends.sh` updates served web roots on the VM.
- **Error handling & edge cases**: Unknown `/devblog/*` routes fall back to `/devblog` (`DevBlogApp.tsx`). Static files under `/devblog/screenshots/*` bypass the HTML rewrite in `standaloneDevblogRoutePlugin()`.
- **Tests**: Verified by TypeScript compilation & Vite multi-entry build: `cd backoffice-frontend && npx tsc --noEmit && npm run build`.
- **How to modify safely**: Keep `build.assetsDir: 'backoffice-assets'` in `backoffice-frontend/vite.config.ts` so Nginx can serve `clientchat-frontend` and `backoffice-frontend` side-by-side without asset path collisions. When adding a new DevBlog post, create a file in `src/devblog/posts/` and register it in `src/devblog/posts/index.ts`.

---

## 5. Cross-Cutting Concerns

| Concern | Implementation & Conventions |
| :--- | :--- |
| **Auth & Permissions** | Three distinct auth domains: **(1) Backoffice users** authenticate via Vonage 2FA and receive both a revocable Bearer token and an `HttpOnly` `SameSite=Lax` `rsc_session` cookie (validated by `require_backoffice_user`, `require_backoffice_user_or_query_token`, `validate_backoffice_ws_user` in `backend/app/deps.py`); **(2) Homeowners** use phone-registration `session_token` (`homeowners` table) in `/ws/messaging?phone=&token=` or `X-Homeowner-Token` on `POST /api/v1/audits`; **(3) External services** authenticate to `/api/v1/public/audits/{id}/export` (and `/api/v1/audits/{id}/export`) via per-service SHA-256 API keys (`service_api_keys` table) or `RSC_EXPORT_API_KEY`. Media upload/download (`/api/v1/media/*`) and voice routes (`/api/v1/voice/*`) remain open so both apps can stream attachments directly, while cross-audit media attachment is blocked (`403`). |
| **CORS & Health Surface** | `backend/app/main.py` restricts CORS to explicit origins from `CORS_ALLOW_ORIGINS` / `FRONTEND_ORIGIN` (defaulting to localhost/127.0.0.1 ports `5173`, `5174`, `5175` — never `*`) with explicit methods/headers and `allow_credentials=True`. `GET /health` returns only `{"ok": true, "service": "remote-site-check"}`; detailed paths/telemetry moved to authenticated `GET /api/v1/health/details`. |
| **Upload Bounds & DoS Protection** | `backend/app/routes/upload_limits.py` enforces streaming byte caps before buffering: `read_upload_file_bounded()` in `media.py` and `voice.py` (50 MiB default), and `stream_request_body_to_tempfile()` / `stream_upload_file_to_tempfile()` in `scenes3d.py` (500 MiB). Oversized payloads fail fast with HTTP `413`. |
| **Concurrency & Optimistic Locking** | All mutating audit endpoints acquire `container.orchestrator.lock_for(audit_id)` (`asyncio.Lock` per audit) and pass `expected_version=audit.session.version` to `SQLiteStore.save_installation_state()`, raising `ConcurrencyConflictError` → HTTP `409` on concurrent version drift. OTP start/verify serialize per phone with `_get_phone_lock()` and use atomic SQLite `claim_otp_challenge_for_verify()`. |
| **Validation** | All REST/WS payloads use Pydantic v2 models in `backend/app/models.py` (and `services/scene3d.py`), including strict finite lat/lon bounds (`allow_inf_nan=False`). E.164 phones use `normalize_e164_phone()` for auth; demo homeowner phones use lenient `normalize_phone_number()`. WS frames validate against `WsFrame` and return structured `WsErrorPayload` frames instead of dropping connections. |
| **Logging & Telemetry** | Python `logging` under `app.*` namespace; INFO+ logs are forwarded to ClickHouse OTLP via `_MaskedOtelLogHandler` (`telemetry.py`). Security/auth/flag events use `emit_security_event()`. Always mask PII via `mask_pii()` (IBAN, meter numbers, DOBs, emails, phone numbers). |
| **Error Handling** | Services raise domain exceptions (`VerifyError` subclasses, `Scene3DError` subclasses, `VoiceTranscriptionError`, `ConcurrencyConflictError`, `KeyError`/`LookupError`/`PermissionError`), and route handlers translate them to exact HTTP status codes (`400`, `401`, `403`, `404`, `409`, `410`, `413`, `422`, `429`, `502`, `503`). AI/property/voice/telemetry failures degrade gracefully rather than breaking chat turns. |
| **Caching** | (1) Gemini Vision results cached in memory (`_MEM_CACHE`) and disk (`backend/cache/vision/{sha24}_{point_id}_{model}.json`); (2) Tavily guidance URLs cached in `backend/cache/tavily_guidance.json`; (3) Agent TTS WAVs cached in memory (`VoiceMemoProcessor._tts_cache`) and disk (`backend/cache/tts/`); (4) Media endpoints set `Cache-Control: public, max-age=3600` + `ETag`; export endpoints set `Cache-Control: no-store`. |
| **Dual Mock / Live Frontend Mode** | Both frontends implement `PlatformClient` / `MessagingClient` with `Live*` and `Mock*` implementations (`src/api/index.ts`). Mock mode syncs across browser tabs via `BroadcastChannel('reonic-mock-bus')` + `localStorage`. Actual runtime precedence in `getApiMode()`: `?api=mock\|live` → `localStorage` → `VITE_API_MODE` → `'live'`. |
| **CI / Security** | `.github/workflows/ci.yml` runs backend `pytest` plus `npx tsc --noEmit` and `npm run build` for both frontends on pushes/PRs. `.github/workflows/aikido.yml` runs Aikido Release Gated Scan (`--fail-on-sast-scan --fail-on-iac-scan --fail-on-secrets-scan`) on pushes to `main`. |

---

## 6. Conventions & Rules for Agents

### Code Style, Naming & Patterns

- **ID prefixes**: Every entity uses a typed prefix (`backend/app/store/database.py`, `backend/app/services/scene3d.py`):
  - `aud_` (installation/audit), `thr_` (thread), `msg_` (message), `med_` (media), `ho_` (homeowner), `usr_` (backoffice user), `ses_` (user session), `chl_` (OTP challenge), `key_` (service API key, raw secret `rsc_sk_...`), `trn_` (voice transcription), `s3d_` (3D scene job), `evt_` (WS frame).
- **Frozen shared contracts**: `backend/app/models.py` is the source of truth; mirror changes into `backoffice-frontend/src/api/contracts.ts` and `clientchat-frontend/src/api/contracts.ts`. Verify contract alignment with `backend/tests/test_used_api_endpoints.py`.
- **Dependency injection for testability**: `create_app()` in `backend/app/main.py` accepts optional `settings`, `agent`, `property_service`, `voice_service`, and `verify_service` overrides (all backed by `typing.Protocol` interfaces). Example pattern from `backend/tests/test_auth.py`:
  ```python
  app = create_app(settings=test_settings, agent=DummySessionAgent(), verify_service=FakeVerify())
  ```
- **Per-audit lock + optimistic version**: Every state-mutating route or orchestrator operation acquires `async with container.orchestrator.lock_for(audit_id):` (or `self._lock_for(audit_id)`), re-reads the installation inside the lock, and passes `expected_version=audit.session.version` to `save_installation_state()`.
- **Bounded uploads**: Never call `await file.read()` or `await request.body()` directly on user uploads; always use `read_upload_file_bounded()`, `stream_request_body_to_tempfile()`, or `stream_upload_file_to_tempfile()` from `backend/app/routes/upload_limits.py`.
- **Additive versioned SQLite migrations**: Increment `SCHEMA_VERSION` in `backend/app/store/database.py` and add a transactional `_migrate_vN_*` method in `_ensure_migrations()`. Never drop legacy columns destructively on startup.
- **Atomic file writes**: JSON/binary artifacts in `Scene3DService` write to a `.tmp` sibling and call `tmp_file.replace(target)` to prevent torn reads.
- **Real-time WS updates**: Any route mutating an installation must broadcast `audit.state_changed` (and `checklist.point_updated` / `audit.message_added` / `audit.flags_updated` as applicable) via `container.hub.broadcast_platform(...)` and `thread.updated` via `container.hub.send_to_phone(...)`.

### Things to Never Do

1. **Never overwrite installer-locked items** (`item.source == "installer"`) in AI extraction, derivation, cross-checks, or mirroring (`judge.py`, `schema.py`, `crosscheck.py`).
2. **Never ask homeowners installer-only checklist points** (`audience == "installer"` in `points.yaml`) — safety rule (roof pitch climbing, electrical technicals).
3. **Never log unmasked PII** (IBANs, meter serial numbers, dates of birth, emails, phone numbers), never write PII into ClickHouse OLAP tables, and never commit `.env`, `state/`, or `data/` files (enforced by `.gitignore` and Aikido CI).
4. **Never set `allow_origins=["*"]`** in CORS or bypass `rsc_session` / Bearer / service API key auth checks on backoffice or export routes.
5. **Never display raw operator phone numbers** to homeowners as the installer chat sender name (always route through `_resolve_installer_sender_name()` in `backend/app/routes/audits.py`).
6. **Never edit generated build output** (`dist/`), lockfiles carelessly, or `backend/cache/` artifacts by hand.
7. **Never break `backend/tests/test_used_api_endpoints.py`**: every `/api/v1/...` or `/ws/...` string referenced in either frontend must match a registered FastAPI route.

### Definition of Done

Before considering any change complete, verify (matching `.github/workflows/ci.yml`):
1. `cd backend && uv run pytest -q` passes (all 12 test suites, including `test_used_api_endpoints.py`, `test_audit_export.py`, and `test_edge_cases.py`).
2. `cd backoffice-frontend && npx tsc --noEmit && npm run build` passes (`tsc`, `tsc -b`, and Vite multi-entry bundle for `index.html` + `devblog.html`).
3. `cd clientchat-frontend && npx tsc --noEmit && npm run build` passes.
4. If AI pipeline / checklist rules changed: `cd backend && uv run python ../eval/run_point_cases.py` shows no unexpected regressions.
5. No secrets, `.env` edits, or runtime `state/` files are staged for commit.

---

## 7. Gotchas & Known Issues

1. **`.env.example` vs `config.py` naming drift**: `.env.example` lists `DATA_DIR`, `STATE_DIR`, `CACHE_DIR`, `APP_BASE_URL`, `BACKEND_PORT`, and `LANGFUSE_*`, none of which are read by `backend/app/config.py` (which actually reads `RSC_DATA_DIR`, `RSC_DB_PATH`, `RSC_MEDIA_DIR`, `RSC_AGENT_MODE`, etc.).
2. **API mode precedence comment vs implementation**: The top-of-file docblocks in `backoffice-frontend/src/api/index.ts` and `clientchat-frontend/src/api/index.ts` describe outdated precedence/defaults, while the actual `getApiMode()` function in BOTH apps checks `?api=` → `localStorage` → `VITE_API_MODE` → `'live'`. Setting a mode in `localStorage` overrides `npm run dev:mock`'s `VITE_API_MODE=mock`.
3. **Static Phase 0 fixture page still routed in `backoffice-frontend`**: `/home/:token` (`backoffice-frontend/src/home/HomeCheckPage.tsx`) is a static Phase 0 preview reading `fixtureInProgress` (not wired to the backend; the real homeowner chat lives in `clientchat-frontend`).
4. **Unused `onUpdateNote` prop in `ProjectWorkspace.tsx`**: `ProjectWorkspace.tsx` receives `onUpdateNote` from `BackofficePlatform.tsx` and aliases it to `_onUpdateNote` without rendering an installer-note editor (whereas `onPatchItem`, `onDismissFlag`, and `onUploadItemPhoto` ARE actively wired).
5. **Duplicated API contract/client folders across the two frontends**: `backoffice-frontend/src/api/` and `clientchat-frontend/src/api/` maintain separate copies of `contracts.ts`, `live/`, and `mock/`—edits to shared contracts must be synced to both.
6. **Optional GCP packages omitted from `backend/pyproject.toml`**: Live `gcp` 3DGS mode imports `google.cloud.storage` and `google.auth` lazily in `backend/app/services/scene3d.py`; they are not installed by `uv sync` unless added manually.
7. **Legacy schema docs vs active SQLite schema**: `README.md` and `docs/API_INTERFACE_SCHEMA.md` still mention legacy `deadline_at` and `mismatch` fields that are no longer part of the active Pydantic models (`SQLiteStore._ensure_migrations()` preserves legacy columns on older DBs for backwards compatibility without dropping them, via `_DEPRECATED_INSTALLATION_COLUMNS`).
8. **Pre-existing strict `tsc -b` errors in `backoffice-frontend`**: While `npx tsc --noEmit` passes, `npm run build` (`tsc -b && vite build`) currently fails with 8 strict unused-symbol/import errors (`TS6196`, `TS6133`, `TS2307`) in `backoffice-frontend/src/office/v2/components/Sidebar.tsx`, `ProjectHeader.tsx`, `PhotoLightbox.tsx`, `FilterToolbar.tsx`, and `ProjectMap.tsx` (whereas `clientchat-frontend` builds cleanly).

---

## 8. Glossary

| Term | Meaning & Code Mapping |
| :--- | :--- |
| **Audit / Installation** | A single homeowner site-check dossier (DB table `installations`, API `/api/v1/audits/*`, Pydantic `AuditDetail` / `AuditSummary`). `audit_id` (`aud_...`) and `installation_id` are synonyms. |
| **Thread** | 1:1 WhatsApp-style chat conversation linked to an installation (`thr_...`, `ThreadSummary` in `models.py`). |
| **Point (`Point` / `PointCheck`)** | A logical conversation step grouping 1–8 related Reonic checklist items (`backend/app/checklist/points.yaml`, 9 interactive + 3 installer-only). |
| **Item (`ChecklistItem` / `FilledItem`)** | Individual Reonic form field (`Radio`, `Checkbox`, `Image`, `Freetext`, etc.) defined in `backend/app/checklist/schema.py`. |
| **Derive rule** | Deterministic function computing a `FilledItem` directly from verified photo observations (`backend/app/checklist/derive.py`, e.g., `meter_cabinet_replacement_from_photo`). |
| **Mirroring** | Automatic copying of duplicate answers across Reonic blocks (e.g., PV vs. HP Grid Registration meter number/DOB) via `build_mirror_map()`, `mirror_filled_items()`, and `apply_mirrored_items_to_points()` (`schema.py`). |
| **Flag (`Flag`)** | Domain technical/safety alert (`low`/`medium`/`high`, `needs_site_visit`, optional `guidance_url`) evaluated by `backend/app/checklist/flags.py` against `rules.yaml`; can be dismissed persistently via `POST /api/v1/audits/{id}/flags/{flag_id}/dismiss`. |
| **AuditExportPayload / Service API Key** | Canonical complete JSON export contract (`GET /api/v1/public/audits/{id}/export`) authenticated by per-service SHA-256 keys (`service_api_keys` table, `key_` IDs, `rsc_sk_` secrets) managed in `ServiceApiKeysModal.tsx`. |
| **`rsc_session` Cookie** | `HttpOnly`, `SameSite=Lax` backoffice session cookie set on OTP verification and `/auth/me` so binary assets, SSE, and `/ws/platform` authenticate without query-string tokens. |
| **ClickHouse OLAP Sync** | Non-blocking SQLite change-hook replicator (`backend/app/services/clickhouse_olap.py`) mirroring PII-free audit, flag, and message snapshots into ClickHouse `rsc_audits`, `rsc_flags`, and `rsc_messages` tables for fleet analytics. |
| **Optimistic Locking (`expected_version`)** | Monotonic `installations.session_version` check enforced in `SQLiteStore.save_installation_state()` alongside per-audit `asyncio.Lock` (`orchestrator.lock_for()`); conflicts raise `ConcurrencyConflictError` (`409`). |
| **HAK** | *Hausanschlusskasten* — main electrical service connection box (`grid_connection_box` point; must be photographed closed with fuse rating sticker visible). |
| **SLS / ÜSS / §14a / VDE-AR-N 4100** | German electrical grid compliance terms (selective main switch, surge protection, controllable load reduced grid fees, German meter cabinet standard) referenced in flags, checklist items, and 3D risk pins. |
| **LoD2 / ALKIS / TrueDOP / PVGIS** | Open German/EU geospatial datasets used by `backend/app/services/property_intel.py` for 3D roof faces, cadastre building footprints, 20 cm Berlin aerial orthophotos, and solar yield. |
| **3DGS / SPZ v2** | 3D Gaussian Splatting compressed into Niantic's gzipped `.spz` binary format (version 2) rendered in WebGL2 by `@sparkjsdev/spark` (`SplatViewer.tsx`). |
| **Mock Mode / Live Mode** | Frontend runtime toggle (`?api=mock\|live`) switching between browser-only `mockStore.ts` + `BroadcastChannel` and real FastAPI REST/WS/SSE calls. |
