/**
 * Backoffice passwordless phone-only auth client (Vonage Verify API v2 SMS 2FA).
 *
 * Supports both:
 *  - Live mode: calls FastAPI `/api/v1/auth/*` endpoints backed by Vonage Verify v2
 *  - Mock mode: simulates SMS OTP verification locally (accepting code `123456`)
 */

import type {
  ApiMode,
  AuthMeResponse,
  AuthOtpStartResponse,
  AuthOtpVerifyRequest,
  AuthSessionResponse,
  AuthUser,
} from './contracts'
import { normalizePhoneNumber } from './contracts'

export const AUTH_STORAGE_KEY = 'rsc_backoffice_auth_v1'
export const AUTH_EXPIRED_EVENT = 'rsc:auth-expired'
export const MOCK_OTP_CODE = '123456'
export const DEMO_BACKOFFICE_PHONE = '+490000000000'

const MOCK_USERS_STORAGE_KEY = 'rsc_backoffice_mock_users_v1'
const E164_RE = /^\+[1-9]\d{7,14}$/

export interface StoredAuthSession {
  accessToken: string
  expiresAt: string
  user: AuthUser
  mode: ApiMode
}

interface MockChallenge {
  challengeId: string
  phoneNumber: string
  expiresAtMs: number
}

const mockChallenges = new Map<string, MockChallenge>()

function getApiBaseUrl(): string {
  return ((import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '').replace(/\/$/, '')
}

export function normalizeE164Phone(raw: string): string {
  let cleaned = normalizePhoneNumber(raw)
  if (!cleaned.startsWith('+') && /^\d+$/.test(cleaned)) {
    cleaned = `+${cleaned}`
  }
  if (!E164_RE.test(cleaned)) {
    throw new Error('Enter a valid international phone number in E.164 format (e.g. +4915123456789).')
  }
  return cleaned
}

export function getStoredAuthSession(): StoredAuthSession | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.localStorage.getItem(AUTH_STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<StoredAuthSession>
    if (!parsed.accessToken || !parsed.user?.phone_number || !parsed.expiresAt) {
      return null
    }
    if (Date.parse(parsed.expiresAt) <= Date.now()) {
      window.localStorage.removeItem(AUTH_STORAGE_KEY)
      return null
    }
    return {
      accessToken: parsed.accessToken,
      expiresAt: parsed.expiresAt,
      user: parsed.user,
      mode: parsed.mode === 'mock' ? 'mock' : 'live',
    }
  } catch {
    return null
  }
}

export function getStoredAuthToken(): string | null {
  return getStoredAuthSession()?.accessToken ?? null
}

export function saveAuthSession(session: StoredAuthSession): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(session))
  } catch {
    // Ignore storage errors
  }
}

export function clearAuthSession(): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.removeItem(AUTH_STORAGE_KEY)
  } catch {
    // Ignore storage errors
  }
}

export function notifyUnauthorized(): void {
  clearAuthSession()
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(AUTH_EXPIRED_EVENT))
  }
}

async function parseErrorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown }
    if (typeof body.detail === 'string' && body.detail.trim()) {
      return body.detail.trim()
    }
  } catch {
    try {
      const text = await res.text()
      if (text.trim()) return text.trim()
    } catch {
      // Ignore secondary parse error
    }
  }
  return `${fallback} (${res.status})`
}

function loadMockUsers(): Record<string, AuthUser> {
  if (typeof window === 'undefined') return {}
  try {
    const raw = window.localStorage.getItem(MOCK_USERS_STORAGE_KEY)
    return raw ? (JSON.parse(raw) as Record<string, AuthUser>) : {}
  } catch {
    return {}
  }
}

function saveMockUsers(users: Record<string, AuthUser>): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(MOCK_USERS_STORAGE_KEY, JSON.stringify(users))
  } catch {
    // Ignore storage errors
  }
}

export async function startOtpLogin(
  phoneNumber: string,
  mode: ApiMode
): Promise<AuthOtpStartResponse> {
  const phoneE164 = normalizeE164Phone(phoneNumber)

  if (mode === 'mock') {
    const challengeId = `chl_mock_${Math.random().toString(36).slice(2, 12)}`
    mockChallenges.set(challengeId, {
      challengeId,
      phoneNumber: phoneE164,
      expiresAtMs: Date.now() + 300_000,
    })
    return {
      challenge_id: challengeId,
      phone_number: phoneE164,
      channel: 'sms',
      code_length: 6,
      expires_in_seconds: 300,
      resend_after_seconds: 15,
    }
  }

  const res = await fetch(`${getApiBaseUrl()}/api/v1/auth/otp/start`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ phone_number: phoneE164 }),
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Could not send verification code'))
  }
  return (await res.json()) as AuthOtpStartResponse
}

export async function verifyOtpLogin(
  req: AuthOtpVerifyRequest,
  mode: ApiMode
): Promise<AuthSessionResponse> {
  const phoneE164 = normalizeE164Phone(req.phone_number)
  const code = req.code.trim()
  if (!/^\d{4,10}$/.test(code)) {
    throw new Error('Enter the numeric verification code from your SMS.')
  }

  if (mode === 'mock') {
    const challenge = mockChallenges.get(req.challenge_id)
    if (!challenge || challenge.phoneNumber !== phoneE164) {
      throw new Error('Verification challenge not found. Request a new code.')
    }
    if (challenge.expiresAtMs <= Date.now()) {
      mockChallenges.delete(req.challenge_id)
      throw new Error('Verification code expired. Request a new code.')
    }
    if (code !== MOCK_OTP_CODE) {
      throw new Error(`Incorrect verification code. In Mock Mode, enter ${MOCK_OTP_CODE}.`)
    }
    mockChallenges.delete(req.challenge_id)

    const nowIso = new Date().toISOString()
    const expiresAt = new Date(Date.now() + 7 * 24 * 3600_000).toISOString()
    const users = loadMockUsers()
    const existing = users[phoneE164]
    const isNewAccount = !existing
    const user: AuthUser = existing
      ? { ...existing, last_login_at: nowIso }
      : {
          user_id: `usr_mock_${Math.random().toString(36).slice(2, 10)}`,
          phone_number: phoneE164,
          created_at: nowIso,
          last_login_at: nowIso,
        }
    users[phoneE164] = user
    saveMockUsers(users)

    return {
      access_token: `mock_usr_${Math.random().toString(36).slice(2, 18)}`,
      token_type: 'bearer',
      expires_at: expiresAt,
      is_new_account: isNewAccount,
      user,
    }
  }

  const res = await fetch(`${getApiBaseUrl()}/api/v1/auth/otp/verify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      challenge_id: req.challenge_id,
      phone_number: phoneE164,
      code,
    }),
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Verification failed'))
  }
  return (await res.json()) as AuthSessionResponse
}

export async function demoLogin(mode: ApiMode): Promise<AuthSessionResponse> {
  if (mode === 'mock') {
    const nowIso = new Date().toISOString()
    const expiresAt = new Date(Date.now() + 7 * 24 * 3600_000).toISOString()
    const users = loadMockUsers()
    const existing = users[DEMO_BACKOFFICE_PHONE]
    const isNewAccount = !existing
    const user: AuthUser = existing
      ? { ...existing, last_login_at: nowIso }
      : {
          user_id: `usr_mock_demo`,
          phone_number: DEMO_BACKOFFICE_PHONE,
          created_at: nowIso,
          last_login_at: nowIso,
        }
    users[DEMO_BACKOFFICE_PHONE] = user
    saveMockUsers(users)

    return {
      access_token: `mock_usr_${Math.random().toString(36).slice(2, 18)}`,
      token_type: 'bearer',
      expires_at: expiresAt,
      is_new_account: isNewAccount,
      user,
    }
  }

  const res = await fetch(`${getApiBaseUrl()}/api/v1/auth/demo-login`, {
    method: 'POST',
    credentials: 'include',
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Demo sign-in failed'))
  }
  return (await res.json()) as AuthSessionResponse
}

export async function fetchCurrentUser(token: string, mode: ApiMode): Promise<AuthMeResponse> {
  if (mode === 'mock') {
    const stored = getStoredAuthSession()
    if (!stored || stored.mode !== 'mock' || stored.accessToken !== token) {
      throw new Error('Mock session expired')
    }
    return { user: stored.user, expires_at: stored.expiresAt }
  }

  const res = await fetch(`${getApiBaseUrl()}/api/v1/auth/me`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Session invalid'))
  }
  return (await res.json()) as AuthMeResponse
}

export async function logoutSession(token: string | null, mode: ApiMode): Promise<void> {
  if (mode === 'live' && token) {
    try {
      await fetch(`${getApiBaseUrl()}/api/v1/auth/logout`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      })
    } catch {
      // Best-effort server revoke; always clear local session
    }
  }
  clearAuthSession()
}
