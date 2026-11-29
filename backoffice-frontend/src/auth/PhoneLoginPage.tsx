import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Navigate, useLocation, useNavigate, type Location } from 'react-router-dom'
import { AlertCircle, ArrowRight, BookOpen, KeyRound, Loader2, Phone } from 'lucide-react'
import { MOCK_OTP_CODE, type AuthOtpStartResponse } from '../api'
import { useBackofficeAuth } from './AuthContext'

interface LocationState {
  from?: Location
}

export function PhoneLoginPage() {
  const { status, apiMode, switchApiMode, startOtp, verifyOtp, demoLogin } = useBackofficeAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const state = location.state as LocationState | null
  const redirectTo = state?.from
    ? `${state.from.pathname}${state.from.search}${state.from.hash}`
    : '/office'

  const [step, setStep] = useState<'phone' | 'otp'>('phone')
  const [phone, setPhone] = useState('')
  const [challenge, setChallenge] = useState<AuthOtpStartResponse | null>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [demoBusy, setDemoBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [resendSeconds, setResendSeconds] = useState(0)

  const otpInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (resendSeconds <= 0) return
    const timer = window.setInterval(() => {
      setResendSeconds((prev) => (prev <= 1 ? 0 : prev - 1))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [resendSeconds])

  useEffect(() => {
    if (step === 'otp') {
      otpInputRef.current?.focus()
    }
  }, [step])

  if (status === 'authenticated') {
    return <Navigate to={redirectTo} replace />
  }

  const handleStartOtp = async (e?: FormEvent) => {
    e?.preventDefault()
    if (busy || demoBusy) return
    setError(null)
    setBusy(true)
    try {
      const res = await startOtp(phone)
      setChallenge(res)
      setPhone(res.phone_number)
      setCode('')
      setStep('otp')
      setResendSeconds(res.resend_after_seconds)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to send code.')
    } finally {
      setBusy(false)
    }
  }

  const handleDemoLogin = async () => {
    if (busy || demoBusy) return
    setError(null)
    setDemoBusy(true)
    try {
      await demoLogin()
      navigate(redirectTo, { replace: true })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Demo sign-in failed.')
    } finally {
      setDemoBusy(false)
    }
  }

  const handleVerifyOtp = async (e: FormEvent) => {
    e.preventDefault()
    if (busy || demoBusy || !challenge) return
    setError(null)
    setBusy(true)
    try {
      await verifyOtp(challenge.challenge_id, challenge.phone_number, code)
      navigate(redirectTo, { replace: true })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Invalid code.')
    } finally {
      setBusy(false)
    }
  }

  const resetToPhone = (mode?: 'live' | 'mock') => {
    if (mode) switchApiMode(mode)
    setStep('phone')
    setChallenge(null)
    setCode('')
    setError(null)
    setResendSeconds(0)
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4 text-slate-900">
      <div className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-6 shadow-sm space-y-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span
              className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-900 text-base font-bold leading-none text-white"
              style={{ fontFamily: 'ui-rounded, "SF Pro Rounded", system-ui, sans-serif' }}
            >
              S
            </span>
            <span className="text-sm font-semibold tracking-tight">SiteCheck</span>
          </div>

          <div
            className="inline-flex rounded-full border border-slate-200 bg-slate-50 p-0.5 text-[11px] font-semibold"
            role="group"
            aria-label="API Mode"
          >
            <button
              type="button"
              onClick={() => resetToPhone('live')}
              className={`rounded-full px-2.5 py-0.5 transition-colors cursor-pointer ${
                apiMode === 'live' ? 'bg-slate-900 text-white' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Live
            </button>
            <button
              type="button"
              onClick={() => resetToPhone('mock')}
              className={`rounded-full px-2.5 py-0.5 transition-colors cursor-pointer ${
                apiMode === 'mock' ? 'bg-slate-900 text-white' : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Mock
            </button>
          </div>
        </div>

        <div className="space-y-1">
          <h1 className="text-lg font-semibold tracking-tight">
            {step === 'phone' ? 'Sign in' : 'Enter SMS code'}
          </h1>
          <p className="text-xs text-slate-500">
            {step === 'phone'
              ? 'Enter your phone number for Vonage 2FA.'
              : `Sent to ${challenge?.phone_number ?? phone}`}
          </p>
        </div>

        {error && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800"
          >
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-600" />
            <span>{error}</span>
          </div>
        )}

        {step === 'phone' ? (
          <form onSubmit={(e) => void handleStartOtp(e)} className="space-y-3">
            <div className="relative">
              <Phone className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <input
                id="backoffice-phone-input"
                type="tel"
                autoComplete="tel"
                required
                autoFocus
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                placeholder="+49 151 2345 6789"
                className="w-full rounded-xl border border-slate-300 bg-slate-50/70 py-2.5 pr-3 pl-9 font-mono text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:bg-white focus:outline-none focus:ring-2 focus:ring-slate-900/15"
              />
            </div>

            <button
              type="submit"
              disabled={busy || demoBusy || !phone.trim()}
              className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60 cursor-pointer"
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <span>Send code</span>}
              {!busy && <ArrowRight className="h-4 w-4" />}
            </button>

            <button
              type="button"
              disabled={busy || demoBusy}
              onClick={() => void handleDemoLogin()}
              className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-900 transition-colors hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60 cursor-pointer"
            >
              {demoBusy && <Loader2 className="h-4 w-4 animate-spin" />}
              <span>Skip 2FA code (only demo mode)</span>
            </button>
          </form>
        ) : (
          <form onSubmit={(e) => void handleVerifyOtp(e)} className="space-y-3">
            {apiMode === 'mock' && (
              <p className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs text-slate-700">
                Mock code: <code className="font-mono font-bold text-slate-900">{MOCK_OTP_CODE}</code>
              </p>
            )}

            <div className="relative">
              <KeyRound className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <input
                ref={otpInputRef}
                id="backoffice-otp-input"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9]*"
                maxLength={challenge?.code_length ?? 6}
                required
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
                placeholder="123456"
                className="w-full rounded-xl border border-slate-300 bg-slate-50/70 py-2.5 pr-3 pl-9 font-mono text-base tracking-[0.3em] text-slate-900 placeholder:tracking-normal placeholder:text-slate-400 focus:border-slate-900 focus:bg-white focus:outline-none focus:ring-2 focus:ring-slate-900/15"
              />
            </div>

            <button
              type="submit"
              disabled={busy || code.length < 4}
              className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60 cursor-pointer"
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <span>Verify &amp; Sign in</span>}
              {!busy && <ArrowRight className="h-4 w-4" />}
            </button>

            <div className="flex items-center justify-between pt-1 text-xs text-slate-500">
              <button
                type="button"
                onClick={() => resetToPhone()}
                className="hover:text-slate-800 cursor-pointer"
              >
                Change number
              </button>
              <button
                type="button"
                disabled={busy || resendSeconds > 0}
                onClick={() => void handleStartOtp()}
                className="font-medium text-slate-900 hover:underline underline-offset-2 disabled:text-slate-400 disabled:no-underline cursor-pointer"
              >
                {resendSeconds > 0 ? `Resend (${resendSeconds}s)` : 'Resend'}
              </button>
            </div>
          </form>
        )}

        <div className="border-t border-slate-100 pt-3 text-center">
          <a
            href="/devblog"
            className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500 transition-colors hover:text-slate-900"
          >
            <BookOpen className="h-3.5 w-3.5" />
            <span>Read the Engineering Dev Blog</span>
          </a>
        </div>
      </div>
    </div>
  )
}
