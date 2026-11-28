# API Interface Schema (Phase 0 Frozen Contracts)

Contract between the **Backend (FastAPI)** and the two frontends:
1. **Homeowner Messaging App** (WhatsApp stand-in — WebSocket-first chat & notifications)
2. **Auditor / Installer Platform App** (Open audits queue with deadlines, live session state, and agent checklist)

Pydantic models live in [`backend/app/models.py`](../backend/app/models.py), the backend↔agent seam lives in [`backend/app/agent/interface.py`](../backend/app/agent/interface.py), and matching TypeScript contracts + mock/live clients live in [`frontend/src/api/`](../frontend/src/api/).

---

## Architecture & Flow Overview

```mermaid
sequenceDiagram
    participant HO as Homeowner Messaging App
    participant BE as Backend + Session Agent
    participant PL as Auditor Platform App

    Note over HO: Opens demo & enters random phone (+49151...)
    HO->>BE: POST /api/v1/messaging/register { phone_number }
    BE-->>HO: { session_token, phone_number, threads[] }
    HO<<->>BE: WS /ws/messaging?phone=+49151...&token=...
    BE-->>HO: event: session.connected

    Note over PL: Installer starts audit for that phone + deadline
    PL->>BE: POST /api/v1/audits { homeowner_phone, address, deadline_at }
    BE-->>PL: 201 Created { audit_id, session, ... }
    BE-->>HO: WS event: notification.incoming_audit
    BE-->>HO: WS event: message.received (agent greeting + optional reference image)

    Note over HO: Homeowner sends photo + message
    HO->>BE: POST /api/v1/media/upload (multipart image)
    BE-->>HO: { media_id, url, thumbnail_url, ... }
    HO->>BE: WS event: message.send { thread_id, text, attachments: [media_id] }
    BE-->>HO: WS event: message.ack
    BE-->>HO: WS event: agent.typing { is_typing: true, status_hint: "Analyzing photo..." }
    BE-->>PL: WS/Poll: session.agent.state = analyzing_input

    Note over BE: Vision quality check + extraction + checklist update
    BE-->>HO: WS event: message.received (retake request w/ annotated image or next step)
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
- `thread.updated`: `{ thread_id, status, completed_points, total_points, deadline_at }`
- `pong`: `{ server_time }`
- `error`: `{ code, message, ref_event_id?, retryable }`

---

## Interface 2: Backend ↔ Auditor / Installer Platform App

### REST Endpoints
- `GET /api/v1/audits?status=open&sort=deadline_asc&search=` — List open/all audits with `deadline_at`, `is_overdue`, `session_state`, `checklist_summary`, `flags_summary`, and `mismatch`.
- `POST /api/v1/audits` — Create audit for a `homeowner_phone` + `address` + `deadline_at`; triggers the session agent to notify & message the homeowner over Interface 1.
- `GET /api/v1/messaging/online-phones` — Lists currently connected demo phone numbers (for 1-click selection during live demos).
- `GET /api/v1/audits/{audit_id}` — Full `AuditDetail` (metadata, live `session`, `checklist` points/items/evidence/photo_checks, `flags`, `mismatch`, `decision`, and `messages[]`).
- `GET /api/v1/audits/{audit_id}/state` — Lightweight pollable `AuditSessionState` (`version`, `status`, `deadline_at`, `connection`, `agent`, `checklist_summary`).
- `PATCH /api/v1/audits/{audit_id}` — Update `deadline_at`, `agent_paused`, or `installer_note`.
- `PATCH /api/v1/audits/{audit_id}/items/{item_id}` — Manual auditor edit/verification of a checklist item.
- `POST /api/v1/audits/{audit_id}/request-more` — Reopen specific `point_ids` so the session agent follows up with the homeowner.
- `POST /api/v1/audits/{audit_id}/messages` — Send a direct installer message (with optional image) into the homeowner thread.
- `POST /api/v1/audits/{audit_id}/nudge` — Send a deadline reminder to the homeowner.
- `POST /api/v1/audits/{audit_id}/decision` — Submit final decision (`approve | call | visit`).

### Optional Platform WebSocket
`WS /ws/platform` (or `WS /ws/platform?audit_id={audit_id}`)

**Server → Client Events:**
- `audit.created`: `{ audit: AuditSummary }`
- `audit.state_changed`: `{ state: AuditSessionState }`
- `checklist.point_updated`: `{ audit_id, point_id, point_check, checklist_summary }`
- `audit.message_added`: `{ audit_id, message: ChatMessage }`
- `audit.flags_updated`: `{ audit_id, flags, mismatch }`
- `homeowner.presence_changed`: `{ phone_number, online, last_seen_at }`

---

## Frontend Mock / Demo Mode (Parallel Development)

All frontend components consume `getMessagingClient()` or `getPlatformClient()` from [`frontend/src/api/index.ts`](../frontend/src/api/index.ts).

- **Mode selection priority:** `?api=mock|live` URL param → `localStorage['rsc_api_mode']` → `VITE_API_MODE` env var (default: `mock`).
- **Mock mode features:**
  - Accepts any random phone number on the Messaging App.
  - Supports image uploads locally (via Data URLs so images render across tabs too) and agent-sent reference images.
  - Includes a scripted mock agent (with realistic typing delays and a dark-photo retake loop).
  - Syncs live between two browser tabs (Platform + Messaging) via `BroadcastChannel('reonic-mock-bus')` + `localStorage` so the full cross-app demo works before the backend is running.

---

## 4-Person Team Split

1. **Backend Core & WS Hub:** `backend/app/routes/`, `backend/app/ws/`, `backend/app/store/`, `backend/app/main.py`
2. **Session Agent & AI Pipeline:** `backend/app/agent/`, `backend/app/vision/`, `backend/app/checklist/`, `eval/`
3. **Homeowner Messaging App Frontend:** `frontend/src/messaging/`
4. **Auditor Platform App Frontend:** `frontend/src/platform/` (or `frontend/src/office/`)
