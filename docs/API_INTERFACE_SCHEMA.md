# API Interface Schema

Contract between the **Backend (FastAPI)** and the two frontends:
1. **Homeowner Messaging App (`clientchat-frontend/`)** — WhatsApp stand-in (WebSocket-first chat, photos, voice memos & notifications)
2. **Auditor / Installer Platform App (`backoffice-frontend/`)** — Audits queue, Vonage 2FA login, live session state, agent checklist, property/solar intelligence, bulk after-visit upload, and 3DGS house tours

Pydantic models live in [`backend/app/models.py`](../backend/app/models.py), the backend↔agent seam lives in [`backend/app/agent/interface.py`](../backend/app/agent/interface.py), and matching TypeScript contracts + mock/live clients live in [`backoffice-frontend/src/api/`](../backoffice-frontend/src/api/) and [`clientchat-frontend/src/api/`](../clientchat-frontend/src/api/).

---

## Architecture & Flow Overview

```mermaid
sequenceDiagram
    participant HO as Homeowner Messaging App
    participant BE as Backend + Session Agent
    participant PL as Auditor Platform App

    Note over HO: Opens demo & enters phone (+49151...)
    HO->>BE: POST /api/v1/messaging/register { phone_number }
    BE-->>HO: { session_token, phone_number, threads[] }
    HO<<->>BE: WS /ws/messaging?phone=+49151...&token=...
    BE-->>HO: event: session.connected

    Note over PL: Installer signs in via Vonage 2FA & starts audit
    PL->>BE: POST /api/v1/audits { homeowner_phone, address, mode }
    BE-->>PL: 201 Created { audit_id, session, ... }
    BE-->>HO: WS event: notification.incoming_audit
    BE-->>HO: WS event: message.received (agent greeting + optional reference image)

    Note over HO: Homeowner sends photo/voice + message
    HO->>BE: POST /api/v1/media/upload (multipart image/audio)
    BE-->>HO: { media_id, url, thumbnail_url, ... }
    HO->>BE: WS event: message.send { thread_id, text, attachments: [media_id] }
    BE-->>HO: WS event: message.ack
    BE-->>HO: WS event: agent.typing { is_typing: true, status_hint: "Analyzing photo..." }
    BE-->>PL: WS/Poll: session.agent.state = analyzing_input

    Note over BE: Vision quality check + extraction + checklist update
    BE-->>HO: WS event: message.received (retake request or next step)
    BE-->>PL: WS/Poll: checklist point updated + session.agent.state = awaiting_homeowner
```

---

## Conventions

- **Base REST path:** `/api/v1`
- **WebSocket paths:** `/ws/messaging` (homeowner), `/ws/platform` (auditor, optional live push)
- **Timestamps:** ISO-8601 UTC strings (e.g., `"2026-11-28T16:40:00Z"`)
- **Phone numbers:** Normalized string (spaces/dashes/parentheses stripped on backend, e.g., `"+4915112345678"`). Any arbitrary/random demo number is accepted.
- **IDs:** Prefixed opaque strings (`aud_...`, `thr_...`, `msg_...`, `med_...`, `evt_...`).
- **Images in chat:** Uploaded via `POST /api/v1/media/upload` and referenced by `media_id` / `url` inside WebSocket messages so WS frames stay small and fast.

---

## Interface 1: Backend ↔ Homeowner Messaging App (WhatsApp Stand-In)

### REST Endpoints
- `POST /api/v1/messaging/register` — Register/claim a phone number for the demo session; returns `homeowner_id`, normalized `phone_number`, `session_token`, `ws_url`, and existing `threads[]`.
- `POST /api/v1/media/upload` — `multipart/form-data` (`file`, optional `thread_id`); returns `MediaUploadResponse` (`media_id`, `kind`, `mime_type`, `url`, `thumbnail_url`, `size_bytes`, `width`, `height`, `sha256`).
- `GET /api/v1/media/{media_id}` — Streams raw image/audio bytes (both homeowner-uploaded photos and agent-sent reference/annotated images).
- `GET /api/v1/messaging/threads/{thread_id}/messages?before={msg_id}&limit=50` — Returns `MessageListResponse` (`messages[]`, `has_more`).

### WebSocket Endpoint
`WS /ws/messaging?phone={encoded_phone}&token={session_token}`

All frames share the envelope:
```json
{ "id": "evt_...", "type": "<event_type>", "ts": "2026-11-28T16:40:00Z", "payload": {} }
```

**Client → Server Events:**
- `message.send`: `{ client_msg_id, thread_id, text?, attachments?: [{ media_id, caption? }], reply_to_message_id? }`
- `message.read`: `{ thread_id, last_read_message_id }`
- `typing.update`: `{ thread_id, is_typing }`
- `ping`: `{}`

**Server → Client Events:**
- `session.connected`: `{ homeowner_id, phone_number, threads: ThreadSummary[], server_time }`
- `notification.incoming_audit`: `{ thread: ThreadSummary, title, body }`
- `message.ack`: `{ client_msg_id, message_id, thread_id, delivery_status }`
- `message.received`: `{ message: ChatMessage }` *(supports text + sent/received image attachments + quick replies)*
- `message.status`: `{ thread_id, message_id, delivery_status, photo_verdict?, reason? }`
- `agent.typing`: `{ thread_id, is_typing, status_hint? }`
- `thread.updated`: `{ thread_id, status, completed_points, total_points }`
- `pong`: `{ server_time }`
- `error`: `{ code, message, ref_event_id?, retryable }`

---

## Interface 2: Backend ↔ Auditor / Installer Platform App

### Backoffice Authentication (Vonage Verify v2 SMS 2FA)
- `POST /api/v1/auth/otp/start` — Start SMS 2FA challenge for an E.164 phone number.
- `POST /api/v1/auth/otp/verify` — Verify OTP code and mint a revocable Bearer session token.
- `GET /api/v1/auth/me` — Return the authenticated user and session expiry.
- `POST /api/v1/auth/logout` — Revoke the current Bearer token.

### Audits, Property Intelligence, Voice Memos & 3DGS REST Endpoints
- `GET /api/v1/audits?status=open&sort=updated_desc&search=` — List open/all audits with `session_state`, `checklist_summary`, `flags_summary`, and `property_metadata`.
- `POST /api/v1/audits` — Create audit (`mode: "homeowner" | "bulk_upload"`) for `homeowner_phone` + `address`; triggers property enrichment and either the session agent or bulk after-visit processing.
- `GET /api/v1/messaging/online-phones` — Lists currently connected homeowner phone numbers.
- `GET /api/v1/audits/{audit_id}` — Full `AuditDetail` (metadata, live `session`, `checklist` points/items/evidence/photo_checks, `flags`, `decision`, `property_metadata`, and `messages[]`).
- `GET /api/v1/audits/{audit_id}/export` — Complete `AuditExportPayload` JSON (`audit`, `checklist_output`, `media`, `voice_transcriptions`, `scenes3d`, `summary`, `all_steps_complete`). Supports `?format=complete|checklist`, `?download=true`, and `?require_complete=true`. Accepts either a Vonage 2FA backoffice session or a service API key.
- `GET / POST /api/v1/export-api/keys`, `POST /api/v1/export-api/keys/{key_id}/rotate`, `DELETE /api/v1/export-api/keys/{key_id}` — Create, list, rotate, and revoke service-level API keys (one key per consuming external service; raw key shown once on creation/rotation).
- `GET /api/v1/public/audits/{audit_id}/export` — Externally exposable audit JSON export endpoint for automatic service-to-service retrieval (same payload as the Export JSON button, fetched per `{audit_id}`). Authenticates via a service API key (`X-API-Key`, `Authorization: Bearer <key>`, or `?api_key=<key>`) or optional `RSC_EXPORT_API_KEY`.
- `GET /api/v1/audits/{audit_id}/state` — Lightweight pollable `AuditSessionState` (`version`, `status`, `connection`, `agent`, `checklist_summary`).
- `PATCH /api/v1/audits/{audit_id}` — Update `agent_paused` or `installer_note`.
- `PATCH /api/v1/audits/{audit_id}/items/{item_id}` — Manual auditor edit/verification of a checklist item.
- `POST /api/v1/audits/{audit_id}/request-more` — Reopen specific `point_ids` so the session agent follows up with the homeowner.
- `POST /api/v1/audits/{audit_id}/messages` — Send a direct installer message (with optional image) into the homeowner thread.
- `POST /api/v1/audits/{audit_id}/nudge` — Send a reminder message to the homeowner.
- `POST /api/v1/audits/{audit_id}/decision` — Submit final decision (`approve | call | visit`).
- `POST /api/v1/audits/{audit_id}/decision/revert` — Revert a recorded decision back to `submitted` or `in_progress`.
- `POST /api/v1/property/lookup`, `GET /api/v1/audits/{audit_id}/property`, `POST /api/v1/audits/{audit_id}/property/enrich`, `PATCH /api/v1/audits/{audit_id}/property` — 3D LoD2 roof geometry, Berlin cadastre, satellite orthophoto, and PVGIS solar yield.
- `POST /api/v1/voice/memos`, `GET /api/v1/voice/transcriptions*`, `POST /api/v1/voice/memos/{media_id}/transcribe` — Gradium STT voice memo upload, query, and retry.
- `GET /api/v1/scenes3d/config`, `GET /api/v1/audits/{audit_id}/scenes3d`, `POST /api/v1/audits/{audit_id}/scenes3d/upload-url`, `PUT/POST /api/v1/scenes3d/jobs/{job_id}/upload`, `POST /api/v1/scenes3d/jobs/{job_id}/start`, `GET /api/v1/scenes3d/jobs/{job_id}[/progress|/events|/asset/{filename}]`, `POST /api/v1/scenes3d/jobs/{job_id}/webhook` — 3D Gaussian Splatting (SPZ v2) tour jobs.

### Optional Platform WebSocket
`WS /ws/platform` (or `WS /ws/platform?audit_id={audit_id}&token={bearer_token}`)

**Server → Client Events:**
- `audit.created`: `{ audit: AuditSummary }`
- `audit.state_changed`: `{ state: AuditSessionState }`
- `checklist.point_updated`: `{ audit_id, point_id, point_check, checklist_summary }`
- `audit.message_added`: `{ audit_id, message: ChatMessage }`
- `audit.flags_updated`: `{ audit_id, flags }`
- `voice.transcription_updated`: `{ audit_id, thread_id, message_id, transcription, message }`
- `homeowner.presence_changed`: `{ phone_number, online, last_seen_at }`

---

## Frontend Mock / Demo Mode (Parallel Development)

All frontend components consume `getMessagingClient()` or `getPlatformClient()` from [`backoffice-frontend/src/api/index.ts`](../backoffice-frontend/src/api/index.ts) or [`clientchat-frontend/src/api/index.ts`](../clientchat-frontend/src/api/index.ts).

- **Mode selection priority:** `?api=mock|live` URL param → `localStorage['rsc_api_mode']` → `VITE_API_MODE` env var.
- **Mock mode features:**
  - Accepts any random phone number on the Messaging App (and mock OTP `123456` on the Backoffice login).
  - Supports image uploads locally (via Data URLs so images render across tabs too) and agent-sent reference images.
  - Includes a scripted mock agent (with realistic typing delays and a dark-photo retake loop).
  - Syncs live between two browser tabs (Platform + Messaging) via `BroadcastChannel('reonic-mock-bus')` + `localStorage` so the full cross-app demo works before the backend is running.

---

## 4-Person Team Split

1. **Backend Core & WS Hub:** `backend/app/routes/`, `backend/app/ws/`, `backend/app/store/`, `backend/app/main.py`
2. **Session Agent & AI Pipeline:** `backend/app/agent/`, `backend/app/vision/`, `backend/app/checklist/`, `eval/`
3. **Homeowner Messaging App Frontend:** `clientchat-frontend/src/messaging/`
4. **Auditor Platform App Frontend:** `backoffice-frontend/src/office/`
