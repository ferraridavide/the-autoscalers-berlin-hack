![SiteCheck — Site Visit Copilot](docs/assets/banner.svg)

# SiteCheck

**Reducing manual intervention. Increasing efficiency to reduce costs.**

SiteCheck is a pre-installation site visit copilot for solar, battery, and heat pump installers. The application reduces operational costs by cutting the number of on-site installer visits: homeowners self-gather verified photos, voice answers, and video walkthroughs before a technician is dispatched, while an AI pipeline validates completeness, cross-checks physical and geospatial evidence, and prepares a structured project record for backoffice review.

| | |
|---|---|
| Event | Big Berlin Hack 2026 |
| Track | Reonic — Site Visit Copilot |
| Date | November 2026 |
| Impact model | [Financial & Efficiency Analysis](docs/FINANCIAL_IMPACT.md) |

Live demo: [Back office dashboard](https://sitecheck-copilot.endpoints.berlinhack26ber-4183.cloud.goog/login), [Home owner app](https://sitecheck-copilot.endpoints.berlinhack26ber-4183.cloud.goog/)

## What it does

### Homeowner capture and verification

- **Agent-driven checklist:** Evaluates every Reonic checklist item for photo presence and image quality (blur, brightness, framing), then cross-checks extracted values against conversation context and property records.
- **Autonomous chat with audio and video:** Guides homeowners through the checklist in a WhatsApp-style interface supporting text messages, voice memos, spoken agent prompts, photo uploads, and room tour videos.
- **Proactive photo-issue prompts:** Detects defective or off-target photos on upload and responds with pre-made retake instructions and reference examples in chat; installers can also trigger follow-up requests from the backoffice.

### Property, roof, and 3D inspection

- **Address mapping, roof, and solar estimation:** Resolves address coordinates, roof geometry (pitch, sloped area, azimuth), building heights, orthophotos, and solar yield from multiple sources:
  - OpenStreetMap Nominatim (geocoding)
  - Berlin GDI ALKIS WFS (official building footprints and neighbour distances)
  - Berlin GDI Umweltatlas WFS (laser-scanned building heights and roof shapes)
  - German LoD2 3D building surfaces via Lodapi (measured 3D roof planes across all 16 German states)
  - EU JRC PVGIS v5.3 (solar irradiance, optimal tilt, and annual kWh/kWp yield)
  - Berlin GDI TrueDOP 2024 WMS (20 cm orthophotos, with Esri World Imagery fallback)
  - Google Solar API (optional, when configured)
- **3D annotated Gaussian splatting (beta):** Reconstructs interactive 3D scenes (`.spz`) from homeowner-uploaded room walkthrough videos for spatial and clearance assessment, while automatically identifying and annotating relevant appliances and components (such as meter cabinets, boilers, piping, and inverter zones).

### Installer review, evidence, and integration

- **Click-to-proof on flagged items:** Flags high-risk conditions (outdated meter cabinets, possible asbestos roofs, missing hot water tanks, unknown main fuses). For any flagged item, the installer can open attached photo proofs and jump directly to the referenced point in the homeowner chat history.
- **Online regulatory cross-checking with Tavily:** Attaches authoritative online guidance links (for example, TRGS 519 asbestos rules, VDE-AR-N 4100 meter cabinet standards, and TA Lärm heat pump noise limits) to high-severity flags via Tavily search.
- **Canonical project JSON schema output:** Generates and exports the complete JSON schema for every project from the backoffice UI and through a per-service REST export API. Also supports one-shot bulk after-visit uploads (full visit audio plus unsorted photos).
- **Product dev blog (`/devblog`):** Publishes architecture updates and recent engineering developments directly inside the backoffice frontend.

## Architecture

The system consists of four main components: the homeowner WhatsApp-style demo frontend, the installer backoffice platform, the FastAPI backend, and the AI task orchestrator.

```mermaid
graph TB
    subgraph "Homeowner WhatsApp Demo Frontend"
        H1["Chat, voice memos, photo and video upload"]
    end

    subgraph "Backoffice Platform"
        B1["Checklist review, flags, chat proof links"]
        B2["Roof and solar map, 3DGS viewer, JSON export, /devblog"]
    end

    subgraph "Backend (FastAPI + SQLite + Object Store)"
        API["REST API, WebSocket hub, Vonage 2FA, Export API"]
        DB[("SQLite state, media store, ClickHouse telemetry")]
    end

    subgraph "AI Task Orchestrator"
        O1["Checklist and session agent"]
        O2["Vision quality gate and inspector"]
        O3["Gradium STT and TTS voice service"]
        O4["Roof and LoD2 intel, 3DGS worker, Tavily lookup"]
    end

    H1 <-->|REST + WebSocket| API
    B1 <-->|REST + WebSocket| API
    B2 <-->|REST| API
    API <--> DB
    API <--> O1
    O1 --> O2
    O1 --> O3
    O1 --> O4
```

## How the AI pipeline works

Each homeowner turn (or bulk after-visit upload) runs through a deterministic multi-stage loop rather than a single prompt:

```mermaid
flowchart LR
    A["Homeowner input: text, voice, photo, video"] --> B["Transcribe audio (Gradium STT)"]
    A --> C["Quality check (OpenCV blur and light)"]
    C -->|Defect found| R["Pre-made retake text + Gradium TTS prompt"]
    R --> A
    C -->|Pass| D["Vision inspection (Gemini Vision)"]
    B --> E["Extract answers (Gemini)"]
    D --> E
    E --> F["Cross-check: speech vs. photos vs. LoD2"]
    F --> G["Completeness judge and risk flag rules"]
    G -->|Missing or unclear| R
    G -->|Risk flag| T["Tavily online guidance lookup"]
    G -->|Complete| J["Backoffice triage and JSON schema output"]
    T --> J
```

1. **Ingest:** The backend receives a chat message, voice memo, photo, video walkthrough, or bulk after-visit bundle over WebSocket or REST.
2. **Preprocess:** Voice memos are transcribed with Gradium STT. Uploaded photos pass through an OpenCV quality gate for blur, exposure, and resolution.
3. **Inspect and extract:** Gemini Vision classifies photos into checklist slots and extracts physical observations. The extractor maps transcript and photo findings onto the Reonic checklist schema.
4. **Cross-check and judge:** Deterministic rules compare spoken homeowner answers against photo observations and external roof/LoD2 property data. The completeness judge marks each item as complete, missing, conflicting, or requiring a retake.
5. **Loop or surface:** If an item is missing or a photo fails quality checks, the agent sends a pre-made retake prompt (with optional spoken Gradium TTS audio and reference image) back to the homeowner. High-severity flags are enriched with Tavily reference links, logged to ClickHouse with masked PII, and surfaced in the backoffice for **Approve**, **Schedule a call**, or **Physical visit needed** decisions.

## Partner technologies

| Partner | Role in SiteCheck |
|---|---|
| **Google DeepMind (Gemini)** | Photo classification and hazard inspection, structured checklist answer extraction, completeness judging, bulk visit analysis, and simulated homeowner evaluation. |
| **Gradium** | Speech-to-text (STT) for homeowner voice memos and visit recordings; text-to-speech (TTS) for voice-guided prompts and spoken retake instructions. |
| **ClickHouse** | OpenTelemetry (OTLP / ClickStack) traces, metrics, and PII-masked event and OLAP analytics tables for audit and evaluation tracking. |
| **Tavily** | Online search for German regulatory and technical guidance attached to flagged checklist risks. |
| **Vonage** | Phone-only SMS OTP two-factor authentication (Verify v2) for backoffice access and optional homeowner SMS invites. |
| **Aikido** | Automated release-gated security scanning (SAST, IaC, and secrets) in GitHub Actions on pushes to `main`. |

## Repository structure

| Path | Contents |
|---|---|
| [`backend/`](backend/) | FastAPI service (Python 3.12), AI task orchestrator, checklist engine, vision/voice/roof/3DGS services, SQLite store, and pytest suite |
| [`backoffice-frontend/`](backoffice-frontend/) | Installer backoffice platform (Vite, React, TypeScript, Tailwind): `/login`, `/office`, `/office/3d`, `/office/eval`, `/devblog` |
| [`clientchat-frontend/`](clientchat-frontend/) | Homeowner WhatsApp-style demo frontend (Vite, React, TypeScript, Tailwind): `/`, `/messaging`, `/chat` |
| [`infra/gcp-3dgs/`](infra/gcp-3dgs/) | GCP Cloud Run Jobs (NVIDIA L4 GPU) 3DGS reconstruction worker, Terraform config, and deployment script |
| [`infra/nginx/`](infra/nginx/) | Single-origin Nginx reverse proxy configuration |
| [`eval/`](eval/) | Ground-truth labels, 22 point test cases, 6 simulated homeowner runs, and evaluation results |
| [`fixtures/`](fixtures/) | Schema-validated JSON fixtures for offline/mock development |
| [`docs/`](docs/) | Challenge context, API schema, financial impact model, and visual assets |

## Getting started

### Prerequisites

- Python 3.12 with [`uv`](https://docs.astral.sh/uv/)
- Node.js 20+ with `npm`
- Reonic hackathon dataset placed in `data/` (git-ignored; exclude `__MACOSX`)

### 1. Environment

```bash
cp .env.example .env
```

Fill in the required keys in `.env` (`GEMINI_API_KEY`, `GRADIUM_API_KEY`) and optional partner keys (`CLICKHOUSE_*`, `TAVILY_API_KEY`, `VONAGE_*`).

### 2. Backend

```bash
cd backend
uv sync
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Run the test suite:

```bash
cd backend
uv run pytest -q
```

### 3. Frontends

**Backoffice platform (port 5173):**

```bash
cd backoffice-frontend
npm install
npm run dev
```

- Backoffice: `http://localhost:5173/office`
- 3DGS viewer: `http://localhost:5173/office/3d`
- Eval dashboard: `http://localhost:5173/office/eval`
- Dev blog: `http://localhost:5173/devblog`

**Homeowner WhatsApp demo frontend (port 5174):**

```bash
cd clientchat-frontend
npm install
npm run dev
```

- Homeowner chat: `http://localhost:5174/` (also `/messaging` and `/chat`)

### 4. HTTPS tunnel (for phone microphone and camera)

```bash
cloudflared tunnel --url http://localhost:5174
```

## Automatic Audit JSON Export API

External systems (CRMs, ERPs, workflow tools) can fetch the complete JSON schema for any project using a per-service API key without interactive 2FA login.

### Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/public/audits/{audit_id}/export` | Fetch a project's JSON export. Authenticate via `X-API-Key`, `Authorization: Bearer <key>`, or `?api_key=<key>`. |
| `GET` | `/api/v1/export-api/keys` | List active per-service API keys and usage counts (backoffice auth). |
| `POST` | `/api/v1/export-api/keys` | Create a per-service API key (`{"service_name": "Reonic CRM"}`); returns the raw key once. |
| `POST` | `/api/v1/export-api/keys/{key_id}/rotate` | Rotate an existing service key and invalidate the previous value. |
| `DELETE` | `/api/v1/export-api/keys/{key_id}` | Revoke a service key immediately. |

Query parameters on the export endpoint:
- `?format=complete|checklist` — Full export payload (default) or structured `checklist_output` (`items` and `flags`) only.
- `?require_complete=true` — Returns `409 Conflict` until all checklist items are complete.
- `?download=true` — Returns the payload as a file attachment.

Response headers include `X-Audit-Id`, `X-Audit-Status`, `X-Audit-All-Steps-Complete`, and `Cache-Control: no-store`.

### Quick test (hackathon demo key)

A read-only demo key is pre-configured in `.env.example` via `RSC_EXPORT_API_KEY` (`rsc_demo_reonic_public_readonly_2026`; replace with per-service keys in production):

```bash
curl -H "X-API-Key: rsc_demo_reonic_public_readonly_2026" \
  "http://localhost:8000/api/v1/public/audits/<audit_id>/export"
```

Per-service keys can also be created from the backoffice UI (**Sidebar -> API Keys**).

## Known limitations

- **3D Gaussian splatting (beta):** Full neural reconstruction requires GCP Cloud Run L4 GPU quota (`infra/gcp-3dgs/`); local environments fall back to deterministic SPZ v2 generation for demonstration. Appliance annotations are beta-stage and intended for visual triage rather than certified engineering measurements.
- **Geospatial coverage:** Berlin GDI layers (ALKIS, Umweltatlas, TrueDOP 20 cm) cover Berlin; LoD2 3D roof surfaces cover all 16 German states. Addresses outside Germany fall back to Esri World Imagery, EU PVGIS, and optional Google Solar API.
- **Evaluation dataset:** Evaluation runs (`eval/`) use fictional transcripts and synthetic scenarios derived from Reonic's hackathon dataset rather than production customer visits.

## Data notice

Reonic's fictional English example checklist, transcripts, and AI-generated images are stored locally in `data/` (git-ignored) and used exclusively for Big Berlin Hack 2026. Geospatial data uses open public sources (OpenStreetMap, Berlin GDI, German Landesvermessungsämter LoD2 `dl-de-zero-2.0`, and EU JRC PVGIS). Sensitive personal fields (dates of birth, meter numbers, bank details) are masked in telemetry logs and analytics.
