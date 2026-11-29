# Remote Site Check — Site Visit Copilot (Reonic Track, Big Berlin Hack 2026)

A voice-first **Remote Site Check** copilot for solar, battery, and heat pump installers:
- **Homeowner chat app (`clientchat-frontend`, `/`):** Guides the homeowner through the installer's Reonic checklist via WhatsApp-style messaging, photos, and voice memos, checking photo quality and answer completeness on the spot and requesting retakes immediately.
- **Installer back office (`backoffice-frontend`, `/office`, protected by Vonage Verify v2 SMS 2FA):** Surfaces submitted checks with clickable photo/voice evidence, 3D LoD2 roof & solar intelligence, interactive 3D Gaussian Splatting house tours (`/api/v1/scenes3d/*`), one-shot bulk after-visit uploads, domain risk flags (e.g., outdated meter cabinets, possible asbestos roofs, missing hot water tanks), and installer actions (**Approve**, **Schedule a call**, or **Physical visit needed**).
- **Evaluation tab (`/office/eval`):** Scores deterministic point test cases and end-to-end simulated homeowner runs built from Reonic's transcripts and site photos.

## Repository Layout

```text
backend/              FastAPI service (Python 3.12), contracts in app/models.py
backoffice-frontend/  Vite + React + TypeScript + Tailwind (/login, /office, /office/eval, /home/:token)
clientchat-frontend/  Vite + React + TypeScript + Tailwind (homeowner chat at /, /messaging, /chat)
infra/gcp-3dgs/       GCP Cloud Run L4 GPU 3DGS worker, Dockerfile, Terraform, deploy script
fixtures/             Hand-written JSON fixtures validated against backend/app/models.py
eval/                 Ground-truth labels, point cases, simulated homeowner runner, results
docs/                 Hackathon context, API schema, implementation notes, financial impact
data/                 (git-ignored) Reonic dataset: checklist JSON, transcripts, photos
state/                (git-ignored) Per-check runtime SQLite DB, media uploads, and 3D scenes
```

## Quick Start

### 1. Environment & Data
1. Copy `.env.example` to `.env` and add your API keys.
2. Copy Reonic's hackathon dataset into `data/` (git-ignored; exclude `__MACOSX`).

### 2. Backend (FastAPI)
```bash
cd backend
uv sync
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
Run tests:
```bash
cd backend
uv run pytest -q
```

### 3. Frontends (Vite + React + Tailwind)

**Back office (`backoffice-frontend`, port 5173):**
```bash
cd backoffice-frontend
npm install
npm run dev
```
Open:
- Back office: `http://localhost:5173/office`
- Eval dashboard: `http://localhost:5173/office/eval`
- Homeowner check: `http://localhost:5173/home/demo-token-becker`

**Homeowner chat (`clientchat-frontend`, port 5174):**
```bash
cd clientchat-frontend
npm install
npm run dev
```
Open:
- Homeowner chat: `http://localhost:5174/` (also `/messaging` and `/chat`)

### 4. HTTPS Tunnel (required for phone microphone)
```bash
cloudflared tunnel --url http://localhost:5174   # homeowner chat (or :5173 for backoffice)
```

## Partner APIs Used
- **Google DeepMind (Gemini):** Vision photo checks, structured answer extraction, completeness judge, and simulated homeowner evaluation.
- **Gradium:** Real-time speech-to-text (ASR) and text-to-speech (TTS) for voice-guided checks and spoken retake prompts.
- **ClickHouse:** PII-masked event log, turn latency analytics, and evaluation run history.
- **Tavily:** Authoritative installer guidance links attached to high-severity flags.
- **Aikido:** Automated dependency and security scanning in GitHub Actions.
- **Vonage (optional):** SMS homeowner invite links and Verify.

## Data Notice
Reonic's fictional English example checklist, transcripts, and AI-generated images are stored locally in `data/` (git-ignored) and used exclusively for Big Berlin Hack 2026. Sensitive fields (dates of birth, meter numbers, bank details) are masked in logs and analytics.
