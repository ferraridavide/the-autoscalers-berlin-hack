import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { Navigate, useLocation } from 'react-router-dom'
import { Loader2 } from 'lucide-react'
import {
  AUTH_EXPIRED_EVENT,
  clearAuthSession,
  demoLogin as demoLoginRequest,
  fetchCurrentUser,
  getApiMode,
  getStoredAuthSession,
  logoutSession,
  saveAuthSession,
  setApiMode,
  startOtpLogin,
  verifyOtpLogin,
  type ApiMode,
  type AuthOtpStartResponse,
  type AuthSessionResponse,
  type AuthUser,
} from '../api'

export type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated'

export interface BackofficeAuthContextValue {
  status: AuthStatus
  user: AuthUser | null
  token: string | null
  expiresAt: string | null
  apiMode: ApiMode
  switchApiMode: (mode: ApiMode) => void
  startOtp: (phoneNumber: string) => Promise<AuthOtpStartResponse>
  verifyOtp: (
    challengeId: string,
    phoneNumber: string,
    code: string
  ) => Promise<AuthSessionResponse>
  demoLogin: () => Promise<AuthSessionResponse>
  logout: () => Promise<void>
}

const BackofficeAuthContext = createContext<BackofficeAuthContextValue | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [apiMode, setApiModeState] = useState<ApiMode>(() => getApiMode())
  const [status, setStatus] = useState<AuthStatus>('loading')
  const [user, setUser] = useState<AuthUser | null>(null)
  const [token, setToken] = useState<string | null>(null)
  const [expiresAt, setExpiresAt] = useState<string | null>(null)

  // Validate persisted session on mount & mode changes
  useEffect(() => {
    let cancelled = false
    const stored = getStoredAuthSession()
    if (!stored || stored.mode !== apiMode) {
      setUser(null)
      setToken(null)
      setExpiresAt(null)
      setStatus('unauthenticated')
      return
    }

    setStatus('loading')
    void (async () => {
      try {
        const me = await fetchCurrentUser(stored.accessToken, apiMode)
        if (cancelled) return
        const refreshed = {
          accessToken: stored.accessToken,
          expiresAt: me.expires_at,
          user: me.user,
          mode: apiMode,
        }
        saveAuthSession(refreshed)
        setUser(me.user)
        setToken(stored.accessToken)
        setExpiresAt(me.expires_at)
        setStatus('authenticated')
      } catch {
        if (cancelled) return
        clearAuthSession()
        setUser(null)
        setToken(null)
        setExpiresAt(null)
        setStatus('unauthenticated')
      }
    })()

    return () => {
      cancelled = true
    }
  }, [apiMode])

  // Global 401 listener from LivePlatformClient / scenes3dClient / SolarPropertyCard
  useEffect(() => {
    const handleExpired = () => {
      if (apiMode === 'mock') return
      setUser(null)
      setToken(null)
      setExpiresAt(null)
      setStatus('unauthenticated')
    }
    window.addEventListener(AUTH_EXPIRED_EVENT, handleExpired)
    return () => {
      window.removeEventListener(AUTH_EXPIRED_EVENT, handleExpired)
    }
  }, [apiMode])

  const switchApiMode = useCallback((nextMode: ApiMode) => {
    setApiMode(nextMode)
    setApiModeState(nextMode)
    const stored = getStoredAuthSession()
    if (stored && stored.mode !== nextMode) {
      clearAuthSession()
      setUser(null)
      setToken(null)
      setExpiresAt(null)
      setStatus('unauthenticated')
    }
  }, [])

  const startOtp = useCallback(
    async (phoneNumber: string) => {
      return startOtpLogin(phoneNumber, apiMode)
    },
    [apiMode]
  )

  const applyAuthSession = useCallback(
    (res: AuthSessionResponse) => {
      saveAuthSession({
        accessToken: res.access_token,
        expiresAt: res.expires_at,
        user: res.user,
        mode: apiMode,
      })
      setUser(res.user)
      setToken(res.access_token)
      setExpiresAt(res.expires_at)
      setStatus('authenticated')
    },
    [apiMode]
  )

  const verifyOtp = useCallback(
    async (challengeId: string, phoneNumber: string, code: string) => {
      const res = await verifyOtpLogin(
        { challenge_id: challengeId, phone_number: phoneNumber, code },
        apiMode
      )
      applyAuthSession(res)
      return res
    },
    [apiMode, applyAuthSession]
  )

  const demoLogin = useCallback(async () => {
    const res = await demoLoginRequest(apiMode)
    applyAuthSession(res)
    return res
  }, [apiMode, applyAuthSession])

  const logout = useCallback(async () => {
    const activeToken = token
    setUser(null)
    setToken(null)
    setExpiresAt(null)
    setStatus('unauthenticated')
    await logoutSession(activeToken, apiMode)
  }, [apiMode, token])

  const value = useMemo<BackofficeAuthContextValue>(
    () => ({
      status,
      user,
      token,
      expiresAt,
      apiMode,
      switchApiMode,
      startOtp,
      verifyOtp,
      demoLogin,
      logout,
    }),
    [
      status,
      user,
      token,
      expiresAt,
      apiMode,
      switchApiMode,
      startOtp,
      verifyOtp,
      demoLogin,
      logout,
    ]
  )

  return <BackofficeAuthContext.Provider value={value}>{children}</BackofficeAuthContext.Provider>
}

export function useBackofficeAuth(): BackofficeAuthContextValue {
  const ctx = useContext(BackofficeAuthContext)
  if (!ctx) {
    throw new Error('useBackofficeAuth must be used inside <AuthProvider>')
  }
  return ctx
}

export function RequireBackofficeAuth({ children }: { children: ReactNode }) {
  const { status } = useBackofficeAuth()
  const location = useLocation()

  if (status === 'loading') {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 bg-slate-50 text-slate-600">
        <span
          className="flex h-10 w-10 items-center justify-center rounded-xl bg-slate-900 text-lg font-bold leading-none text-white shadow-sm"
          style={{ fontFamily: 'ui-rounded, "SF Pro Rounded", system-ui, sans-serif' }}
        >
          R
        </span>
        <div className="flex items-center gap-2 text-xs font-medium text-slate-500">
          <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-900" />
          <span>Verifying session…</span>
        </div>
      </div>
    )
  }

  if (status !== 'authenticated') {
    return <Navigate to="/login" state={{ from: location }} replace />
  }

  return <>{children}</>
}
