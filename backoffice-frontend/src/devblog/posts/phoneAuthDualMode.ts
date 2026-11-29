import type { DevBlogPost } from '../types'

export const phoneAuthDualModePost: DevBlogPost = {
  slug: 'passwordless-phone-auth-and-dual-mode-api',
  title: 'Phone-Only Vonage Verify v2 Auth & Live/Mock Dual-Mode Client Architecture',
  date: '2026-11-28',
  summary:
    'Passwordless E.164 SMS 2FA with Vonage Verify v2, rate limits, revocable bearer tokens, global 401 expiry events, and a factory-switched live/mock frontend transport layer.',
  tags: ['auth', 'security', 'frontend'],
  readingTimeMinutes: 5,
  deprecated: true,
  deprecatedReason:
    'Outdated after commit a8c35df: auth now issues HttpOnly SameSite=Lax session cookies (_set_session_cookie), auto-upgrades Bearer sessions on /me for WS/media requests, and emits ClickHouse security events.',
  supersededBySlug: 'hybrid-oltp-clickhouse-olap-and-live-observability',
  coverScreenshot: {
    src: '/devblog/screenshots/login-otp.png',
    alt: 'Phone-only Sign in screen with Vonage 2FA input and Live/Mock mode toggle',
    caption:
      'PhoneLoginPage combining E.164 phone-only Vonage Verify v2 login with an explicit Live / Mock mode switcher.',
    routeHint: '/login',
  },
  relatedFiles: [
    'backend/app/routes/auth.py',
    'backend/app/services/vonage_verify.py',
    'backoffice-frontend/src/auth/AuthContext.tsx',
    'backoffice-frontend/src/api/authClient.ts',
    'backoffice-frontend/src/api/index.ts',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'Installers in the field and back-office engineers need quick access to site audits without managing yet another password or email-verification flow — while sensitive homeowner addresses, phone numbers, and property photos cannot sit behind an unauthenticated endpoint.',
      },
      {
        type: 'paragraph',
        text: 'Simultaneously, four hackathon tracks were building the FastAPI backend, AI agent, homeowner messaging app, and installer backoffice in parallel (`docs/IMPLEMENTATION.md`). Blocking UI work whenever the backend restarted or Vonage SMS credits were unavailable would have stalled frontend iteration, while mismatched auth state between Live and Mock modes caused login loops (fixed in commit `3ec9532`).',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/login-otp.png',
          alt: 'SiteCheck passwordless phone login card with Live and Mock toggle',
          caption:
            'The minimal phone-only login screen accepts E.164 numbers for Vonage SMS 2FA and lets developers switch cleanly into local Mock Mode (OTP 123456).',
          routeHint: '/login',
        },
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'Commit `2d20549` introduced phone-only user accounts backed exclusively by Vonage Verify API v2 (`backend/app/routes/auth.py` and `vonage_verify.py`). Users are auto-provisioned on first successful OTP verification (`upsert_user_on_login`), eliminating registration forms and password storage altogether.',
      },
      {
        type: 'bullets',
        items: [
          '**Abuse protection & clean resends:** Before calling Vonage, `/api/v1/auth/otp/start` enforces both a per-number resend cooldown (`Retry-After` HTTP 429) and a 15-minute rolling window cap (`auth_otp_max_per_window`). Any superseded pending challenge is cancelled best-effort via `cancel_verification` so Vonage does not reject the resend as a concurrent request.',
          '**Revocable server-side sessions over stateless JWTs:** Verifying an OTP issues a random bearer token persisted in SQLite (`create_user_session`), so `/api/v1/auth/logout` immediately revokes the token server-side without maintaining a JWT denylist.',
          '**Broadcast `401` expiry decoupled from React context:** Low-level fetch clients (`LivePlatformClient`, `scenes3dClient`, `SolarPropertyCard`) have no React tree reference. Calling `notifyUnauthorized()` clears `localStorage` and dispatches a `CustomEvent("rsc:auth-expired")` that `AuthProvider` listens for to transition cleanly to `unauthenticated`.',
          '**Mode-scoped sessions:** Storing `mode: "live" | "mock"` inside `StoredAuthSession` and checking `stored.mode !== apiMode` inside `AuthProvider` solved the mock-mode login loop when switching between `?api=mock` and `?api=live`.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'auth-dual-mode-flow',
          title: 'Phone-Only Vonage OTP Flow & Dual-Mode Client Factory',
          caption:
            'API mode resolution routes both auth calls and platform data clients to either FastAPI + Vonage Verify v2 or an in-browser MockStore synced across tabs via BroadcastChannel.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'mode',
              label: 'getApiMode()',
              sublabel: '?api -> storage -> env',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'branch',
              label: 'Live or Mock?',
              sublabel: 'client factory switch',
              col: 1,
              row: 0,
              tone: 'amber',
              shape: 'decision',
            },
            {
              id: 'live',
              label: 'FastAPI /api/v1/auth',
              sublabel: 'cooldown + 15m cap',
              col: 2,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'vonage',
              label: 'Vonage Verify v2',
              sublabel: 'SMS OTP (no leading +)',
              col: 3,
              row: 0,
              tone: 'indigo',
            },
            {
              id: 'mock',
              label: 'Local Mock Auth',
              sublabel: 'code 123456 + MockStore',
              col: 2,
              row: 1,
              tone: 'emerald',
            },
            {
              id: 'session',
              label: 'Bearer Session',
              sublabel: 'rsc_backoffice_auth_v1',
              col: 3,
              row: 1,
              tone: 'emerald',
            },
            {
              id: 'guard',
              label: 'RequireBackofficeAuth',
              sublabel: '/api/v1/auth/me check',
              col: 2,
              row: 2,
              tone: 'slate',
            },
            {
              id: 'expired',
              label: '401 -> AUTH_EXPIRED',
              sublabel: 'window CustomEvent',
              col: 3,
              row: 2,
              tone: 'rose',
            },
          ],
          edges: [
            { from: 'mode', to: 'branch', tone: 'slate' },
            { from: 'branch', to: 'live', label: 'live', tone: 'sky' },
            { from: 'branch', to: 'mock', label: 'mock', tone: 'emerald' },
            { from: 'live', to: 'vonage', tone: 'sky' },
            { from: 'vonage', to: 'session', label: 'verified', tone: 'emerald' },
            { from: 'mock', to: 'session', tone: 'emerald' },
            { from: 'session', to: 'guard', tone: 'slate' },
            { from: 'guard', to: 'expired', label: '401', dashed: true, tone: 'rose' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'In `backend/app/services/vonage_verify.py`, `VonageVerifyService` strips the leading `+` required by Vonage Verify v2 (`to_digits = phone_e164.lstrip("+")`), sends an SMS workflow request via `httpx.AsyncClient` with HTTP Basic Auth, and maps upstream status codes onto typed exceptions (`VerifyConfigError`, `VerifyInvalidPhoneError`, `VerifyRateLimitError`, `VerifyInvalidCodeError`, `VerifyExpiredError`, `VerifyUpstreamError`) that `backend/app/routes/auth.py` translates cleanly into HTTP `401 / 409 / 410 / 422 / 429 / 502 / 503` responses.',
      },
      {
        type: 'paragraph',
        text: 'On the frontend, `backoffice-frontend/src/api/index.ts` resolves transport mode once and exposes `createPlatformClient` / `createMessagingClient`, while `authClient.ts` exports `notifyUnauthorized()` for global 401 handling:',
      },
      {
        type: 'code',
        block: {
          language: 'typescript',
          filename: 'backoffice-frontend/src/api/index.ts',
          code: `export function getApiMode(): ApiMode {
  if (typeof window !== 'undefined') {
    const urlMode = new URLSearchParams(window.location.search).get('api')
    if (urlMode === 'mock' || urlMode === 'live') return urlMode
    try {
      const stored = window.localStorage.getItem(MODE_STORAGE_KEY)
      if (stored === 'mock' || stored === 'live') return stored
    } catch {
      // Ignore storage access errors
    }
  }
  const envMode = import.meta.env.VITE_API_MODE as string | undefined
  if (envMode === 'live' || envMode === 'mock') return envMode
  return 'live'
}

export function createPlatformClient(modeOverride?: ApiMode): PlatformClient {
  const mode = modeOverride ?? getApiMode()
  return mode === 'live' ? new LivePlatformClient(getApiBaseUrl()) : new MockPlatformClient()
}`,
        },
      },
      {
        type: 'paragraph',
        text: 'In Mock Mode, `mockStore.ts` seeds four Berlin projects from validated JSON fixtures (`fixtureInProgress`, `fixtureSubmitted`) and broadcasts mutations over `BroadcastChannel("reonic-mock-bus")`, allowing `backoffice-frontend` and `clientchat-frontend` to run end-to-end live demos across browser tabs with zero backend running.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/dashboard.png',
          alt: 'Authenticated SiteCheck Dashboard showing project statuses, KPIs, and sidebar navigation',
          caption:
            'Authenticated Operations Dashboard hydrated identically through PlatformClient whether backed by FastAPI + SQLite (live) or MockStore (mock).',
          routeHint: '/office',
        },
      },
      {
        type: 'callout',
        tone: 'info',
        title: 'Limitations & Next Steps',
        text: 'Bearer tokens are currently persisted in `localStorage` (`rsc_backoffice_auth_v1`) for simplicity across Vite dev proxies and cross-origin tunnels. Moving sessions to `HttpOnly; SameSite=Lax; Secure` cookies and adding role-based access control (admin vs. field technician) would harden production deployments against XSS.',
      },
    ],
  },
}
