import type { DevBlogPost } from '../types'

export const productionHardeningPost: DevBlogPost = {
  slug: 'production-hardening-upload-limits-otp-locks-and-edge-cases',
  title: 'Production Hardening: 64 KiB Streaming Uploads, Per-Phone OTP Locks & Edge-Case Suite',
  date: '2026-11-29',
  summary:
    'Preventing OOM upload DoS with bounded 64 KiB chunked streams, closing OTP race conditions with bounded per-phone asyncio locks and IP sliding-window rate limits, and locking behavior with a 1,430-line edge-case suite.',
  tags: ['security', 'performance', 'testing'],
  readingTimeMinutes: 5,
  coverScreenshot: {
    src: '/devblog/screenshots/checklist-hardened.png',
    alt: 'Hardened Project Checklist view with unfolded items, observation pills, Export JSON, and API controls',
    caption:
      'Project Checklist view reflecting hardened extraction, meter/passage normalization, and updated Export JSON + API controls in the project header.',
    routeHint: '/office/projects/aud_fischer_sub_002',
  },
  relatedFiles: [
    'backend/app/routes/upload_limits.py',
    'backend/app/routes/auth.py',
    'backend/app/agent/extract.py',
    'backend/app/services/scene3d.py',
    'backend/tests/test_edge_cases.py',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'Exposing the app on a public HTTPS endpoint (`sitecheck-copilot.endpoints...cloud.goog`) immediately turned hackathon shortcuts into real production failure modes. Calling `await file.read()` on a 500 MiB walkthrough video or a spoofed chunked upload without a `Content-Length` header could buffer unbounded bytes into Python RAM and OOM-kill the Uvicorn worker.',
      },
      {
        type: 'paragraph',
        text: 'Authentication and AI extraction had subtler race and parsing edge cases: two concurrent `POST /api/v1/auth/otp/start` requests for the same phone number could slip past the cooldown check before the first challenge wrote to SQLite, an attacker cycling phone numbers from one IP could abuse Vonage SMS credits, and homeowners speaking doorway measurements in metres (`"0.75 m"` or `"1,95 meters"`) or correcting themselves mid-sentence (`"80... no, 76 cm"`) tripped naïve cm-only regexes.',
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'Instead of patching symptoms inside individual routes, hardening was factored into small reusable primitives and backed by a dedicated 1,430-line regression suite (`backend/tests/test_edge_cases.py`):',
      },
      {
        type: 'bullets',
        items: [
          '**Constant-memory 64 KiB streaming uploads (`upload_limits.py`):** `read_upload_file_bounded`, `stream_request_body_to_tempfile`, and `stream_upload_file_to_tempfile` read in `64 KiB` (`UPLOAD_CHUNK_BYTES`) increments, pre-check `Content-Length` / `file.size`, immediately abort with `HTTP 413` the instant cumulative bytes cross `max_bytes`, offload disk writes via `asyncio.to_thread`, and guarantee temp-file cleanup on any error.',
          '**Bounded LRU per-phone locks & IP sliding windows (`auth.py`):** `_get_phone_lock` stores at most `_MAX_TRACKED_OTP_LOCKS = 1024` `asyncio.Lock` entries in an `OrderedDict` on `request.app.state` so concurrent OTP starts for the same phone serialize cleanly without unbounded memory growth. `_enforce_ip_rate_limit` tracks at most `_MAX_TRACKED_IP_BUCKETS = 2048` monotonic sliding windows (`900s`) and emits `auth.otp_ip_rate_limited` security events before calling Vonage.',
          '**Deterministic unit normalization & chronological extraction (`extract.py`):** `_normalize_metre_dimensions_to_cm` converts doorway-scale metre values (`0.30 m .. 4.00 m`) into centimetres before `_extract_passage_dimensions` evaluates width/height matches in true text order so self-corrections always win.',
          '**Strict state-transition conflict handling (`scene3d.py`):** Introducing `Scene3DConflictError` prevents duplicate/invalid 3DGS job state transitions when retries or webhooks arrive out of order.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'hardening-layers-flow',
          title: 'Defense-in-Depth Request Hardening Layers',
          caption:
            'Incoming public traffic passes through bounded chunked upload streaming, per-IP rate buckets, per-phone asyncio serialization, and deterministic extraction normalization.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'req',
              label: 'Public HTTPS Request',
              sublabel: 'Nginx -> FastAPI',
              col: 0,
              row: 1,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'upload',
              label: '64 KiB Chunked Stream',
              sublabel: 'upload_limits.py',
              col: 1,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'reject413',
              label: 'HTTP 413 + Unlink',
              sublabel: 'constant RAM / no leak',
              col: 2,
              row: 0,
              tone: 'rose',
            },
            {
              id: 'iplimit',
              label: 'IP Sliding Window',
              sublabel: '2,048 LRU buckets / 900s',
              col: 1,
              row: 1,
              tone: 'amber',
              shape: 'decision',
            },
            {
              id: 'lock',
              label: 'Per-Phone asyncio.Lock',
              sublabel: '1,024 LRU phone locks',
              col: 2,
              row: 1,
              tone: 'indigo',
            },
            {
              id: 'vonage',
              label: 'Vonage OTP + SQLite',
              sublabel: 'cooldown serialized',
              col: 3,
              row: 1,
              tone: 'emerald',
            },
            {
              id: 'extract',
              label: 'Metre -> cm Normalizer',
              sublabel: 'chronological self-fix',
              col: 2,
              row: 2,
              tone: 'emerald',
            },
            {
              id: 'tests',
              label: 'test_edge_cases.py',
              sublabel: '1,430 lines regression',
              col: 3,
              row: 2,
              tone: 'slate',
            },
          ],
          edges: [
            { from: 'req', to: 'upload', label: 'media/3DGS', tone: 'sky' },
            { from: 'upload', to: 'reject413', label: '> max_bytes', tone: 'rose' },
            { from: 'req', to: 'iplimit', label: '/auth/otp', tone: 'amber' },
            { from: 'iplimit', to: 'lock', label: 'within cap', tone: 'indigo' },
            { from: 'lock', to: 'vonage', tone: 'emerald' },
            { from: 'req', to: 'extract', label: 'voice/chat', tone: 'emerald' },
            { from: 'extract', to: 'tests', dashed: true, tone: 'slate' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'For large video uploads (up to 500 MiB in `scenes3d.py`), `stream_request_body_to_tempfile` in `backend/app/routes/upload_limits.py` avoids holding the payload in memory altogether, writing 64 KiB chunks off the event loop and unlinking partial temp files on `HTTPException(413)` or disconnect:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/routes/upload_limits.py',
          code: `with os.fdopen(fd, "wb") as fh:
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"{label} exceeds maximum size of {max_bytes} bytes.",
            )
        await asyncio.to_thread(fh.write, chunk)`,
        },
      },
      {
        type: 'paragraph',
        text: 'In `backend/app/routes/auth.py`, `start_otp_login` wraps the cooldown check (now enforced for every non-`verified` prior status — `pending`, `expired`, `cancelled`, or `locked`), 15-minute phone window check, and Vonage call inside `async with _get_phone_lock(request, phone_e164):` while `_enforce_ip_rate_limit` bounds network-level bursts.',
      },
      {
        type: 'paragraph',
        text: 'Across the AI pipeline, `backend/app/agent/extract.py` adds `_normalize_metre_dimensions_to_cm` and `_match_option_part`, while `backend/tests/test_edge_cases.py` systematically exercises OpenCV corrupt/dark/tiny images, spoken meter numbers, metre-to-cm conversions, OTP lock contention, 413 streaming cutoffs, and LoD2 degenerate polygons.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/checklist-hardened.png',
          alt: 'Hardened Project Checklist tab showing unfolded items, conflict diagnostics, and Export/API controls',
          caption:
            'The unfolded Project Checklist view with hardened extraction results, conflict alerts, and the updated Export JSON and API actions in the header.',
          routeHint: '/office/projects/aud_fischer_sub_002',
        },
      },
      {
        type: 'callout',
        tone: 'warning',
        title: 'Limitations & Next Steps',
        text: 'Both `_otp_phone_locks` and `_otp_ip_buckets` live in-process on `request.app.state`, and `_resolve_client_ip` reads `request.client.host` directly (behind Nginx without `--proxy-headers`, all clients appear as `127.0.0.1`). Enabling trusted `X-Real-IP` forwarding in Uvicorn and moving rate-limit buckets to Redis or SQLite is required before running multiple backend workers.',
      },
    ],
  },
}
