# Remote Site Check — Site Visit Copilot (Reonic Track, Big Berlin Hack 2026)

A voice-first **Remote Site Check** copilot for solar, battery, and heat pump installers:
- **Homeowner mobile app (`/home/:token`):** Guides the homeowner through the installer's Reonic checklist by voice, checking photo quality and answer completeness on the spot and requesting retakes immediately by voice.
- **Installer back office (`/office`):** Surfaces submitted checks with clickable photo/voice evidence, domain risk flags (e.g., outdated meter cabinets, possible asbestos roofs, missing hot water tanks), and an explainable mismatch score recommending **Approve**, **Approve after a call**, or **Physical visit needed**.
- **Evaluation tab (`/office/eval`):** Scores deterministic point test cases and end-to-end simulated homeowner runs built from Reonic's transcripts and site photos.

## Repository Layout

```text
backend/        FastAPI service (Python 3.12), frozen contracts in app/models.py
frontend/       Vite + React + TypeScript + Tailwind (/home/:token, /office, /office/eval)
fixtures/       Hand-written JSON fixtures validated against backend/app/models.py
eval/           Ground-truth labels, point cases, simulated homeowner runner, results
data/           (git-ignored) Reonic dataset: checklist JSON, transcripts, 48 photos
state/          (git-ignored) Per-check runtime JSON state and media uploads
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

### 3. Frontend (Vite + React + Tailwind)
```bash
cd frontend
npm install
npm run dev
```
Open:
- Homeowner app: `http://localhost:5173/home/demo-token-becker`
- Back office: `http://localhost:5173/office`
- Eval dashboard: `http://localhost:5173/office/eval`

### 4. HTTPS Tunnel (required for phone microphone)
```bash
cloudflared tunnel --url http://localhost:5173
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
