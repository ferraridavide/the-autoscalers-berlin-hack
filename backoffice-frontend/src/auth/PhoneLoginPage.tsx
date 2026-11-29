import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Navigate, useLocation, useNavigate, type Location } from 'react-router-dom'
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  KeyRound,
  Loader2,
  Phone,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Sun,
} from 'lucide-react'
import { MOCK_OTP_CODE, type AuthOtpStartResponse } from '../api'
import { useBackofficeAuth } from './AuthContext'

interface LocationState {
  from?: Location
}

export function PhoneLoginPage() {
  const { status, apiMode, switchApiMode, startOtp, verifyOtp } = useBackofficeAuth()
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
  const [error, setError] = useState<string | null>(null)
  const [info, setInfo] = useState<string | null>(null)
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
    if (busy) return
    setError(null)
    setInfo(null)
    setBusy(true)
    try {
      const res = await startOtp(phone)
      setChallenge(res)
      setPhone(res.phone_number)
      setCode('')
      setStep('otp')
      setResendSeconds(res.resend_after_seconds)
      setInfo(
        apiMode === 'mock'
          ? `Simulated SMS sent to ${res.phone_number}.`
          : `We sent a ${res.code_length}-digit verification code via SMS to ${res.phone_number}.`
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to send verification code.')
    } finally {
      setBusy(false)
    }
  }

  const handleVerifyOtp = async (e: FormEvent) => {
    e.preventDefault()
    if (busy || !challenge) return
    setError(null)
    setBusy(true)
    try {
      await verifyOtp(challenge.challenge_id, challenge.phone_number, code)
      navigate(redirectTo, { replace: true })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Verification failed. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  const handleChangePhone = () => {
    setStep('phone')
    setChallenge(null)
    setCode('')
    setError(null)
    setInfo(null)
    setResendSeconds(0)
  }

  const handleModeSwitch = (mode: 'live' | 'mock') => {
    switchApiMode(mode)
    setStep('phone')
    setChallenge(null)
    setCode('')
    setError(null)
    setInfo(null)
    setResendSeconds(0)
  }

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-slate-50 px-4 py-10 text-slate-900">
      <div className="w-full max-w-md space-y-6">
        {/* Header / Brand + Mode Toggle */}
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-600 text-white shadow-xs">
              <Sun className="h-5 w-5" />
            </span>
            <div>
              <p className="text-base font-semibold tracking-tight text-slate-900">SiteCheck</p>
              <p className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                Solar &amp; Site Ops
              </p>
            </div>
          </div>

          <div
            className="inline-flex rounded-full border border-slate-200 bg-white p-0.5 text-xs font-semibold shadow-2xs"
            role="group"
            aria-label="API Mode"
          >
            <button
              type="button"
              onClick={() => handleModeSwitch('live')}
              className={`rounded-full px-3 py-1 transition-colors cursor-pointer ${
                apiMode === 'live'
                  ? 'bg-emerald-600 text-white shadow-2xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Live
            </button>
            <button
              type="button"
              onClick={() => handleModeSwitch('mock')}
              className={`rounded-full px-3 py-1 transition-colors cursor-pointer ${
                apiMode === 'mock'
                  ? 'bg-indigo-600 text-white shadow-2xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Mock
            </button>
          </div>
        </div>

        {/* Auth Card */}
        <div className="overflow-hidden rounded-2xl border border-slate-200/90 bg-white shadow-sm">
          <div className="space-y-5 p-6 sm:p-7">
            <div className="space-y-1.5">
              <h1 className="text-xl font-semibold tracking-tight text-slate-900">
                {step === 'phone' ? 'Sign in with your phone' : 'Enter verification code'}
              </h1>
              <p className="text-sm leading-relaxed text-slate-500">
                {step === 'phone'
                  ? 'No password required. Enter your mobile number and we’ll send a one-time SMS code via Vonage to sign in or create your account.'
                  : 'Enter the one-time code sent to your phone to unlock the Backoffice workspace.'}
              </p>
            </div>

            {error && (
              <div
                role="alert"
                className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-800"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                <span>{error}</span>
              </div>
            )}

            {step === 'phone' ? (
              <form onSubmit={(e) => void handleStartOtp(e)} className="space-y-4">
                <div className="space-y-1.5">
                  <label
                    htmlFor="backoffice-phone-input"
                    className="block text-xs font-semibold uppercase tracking-wide text-slate-600"
                  >
                    Phone Number (E.164)
                  </label>
                  <div className="relative">
                    <Phone className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-slate-400" />
                    <input
                      id="backoffice-phone-input"
                      type="tel"
                      autoComplete="tel"
                      required
                      autoFocus
                      value={phone}
                      onChange={(e) => setPhone(e.target.value)}
                      placeholder="+49 151 2345 6789"
                      className="w-full rounded-xl border border-slate-300 bg-slate-50/70 py-2.5 pr-4 pl-10 font-mono text-sm text-slate-900 placeholder:text-slate-400 focus:border-emerald-600 focus:bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600/20"
                    />
                  </div>
                  <p className="text-[11px] text-slate-400">
                    Include country code (e.g. <span className="font-mono">+49</span> for Germany).
                  </p>
                </div>

                <button
                  type="submit"
                  disabled={busy || !phone.trim()}
                  className="flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-60 cursor-pointer"
                >
                  {busy ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      <span>Sending SMS code…</span>
                    </>
                  ) : (
                    <>
                      <span>Send verification code</span>
                      <ArrowRight className="h-4 w-4" />
                    </>
                  )}
                </button>
              </form>
            ) : (
              <form onSubmit={(e) => void handleVerifyOtp(e)} className="space-y-4">
                {/* Destination phone pill */}
                <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs">
                  <div className="flex items-center gap-2">
                    <Phone className="h-3.5 w-3.5 text-emerald-600" />
                    <span className="font-mono font-semibold text-slate-800">
                      {challenge?.phone_number ?? phone}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={handleChangePhone}
                    className="inline-flex items-center gap-1 font-semibold text-emerald-700 hover:text-emerald-900 cursor-pointer"
                  >
                    <ArrowLeft className="h-3 w-3" />
                    <span>Change</span>
                  </button>
                </div>

                {info && (
                  <p className="text-xs text-slate-500">{info}</p>
                )}

                {apiMode === 'mock' && (
                  <div className="flex items-center gap-2 rounded-xl border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs text-indigo-800">
                    <Sparkles className="h-4 w-4 shrink-0 text-indigo-600" />
                    <span>
                      Mock Mode active — enter code{' '}
                      <code className="rounded bg-white px-1.5 py-0.5 font-mono font-bold text-indigo-900">
                        {MOCK_OTP_CODE}
                      </code>
                    </span>
                  </div>
                )}

                <div className="space-y-1.5">
                  <label
                    htmlFor="backoffice-otp-input"
                    className="block text-xs font-semibold uppercase tracking-wide text-slate-600"
                  >
                    {challenge?.code_length ?? 6}-Digit SMS Code
                  </label>
                  <div className="relative">
                    <KeyRound className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-slate-400" />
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
                      className="w-full rounded-xl border border-slate-300 bg-slate-50/70 py-2.5 pr-4 pl-10 font-mono text-lg tracking-[0.35em] text-slate-900 placeholder:tracking-normal placeholder:text-slate-400 focus:border-emerald-600 focus:bg-white focus:outline-none focus:ring-2 focus:ring-emerald-600/20"
                    />
                  </div>
                </div>

                <button
                  type="submit"
                  disabled={busy || code.length < 4}
                  className="flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-60 cursor-pointer"
                >
                  {busy ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      <span>Verifying…</span>
                    </>
                  ) : (
                    <>
                      <span>Verify &amp; Sign In</span>
                      <ArrowRight className="h-4 w-4" />
                    </>
                  )}
                </button>

                <div className="flex items-center justify-between pt-1 text-xs text-slate-500">
                  <span>Didn’t receive the SMS?</span>
                  <button
                    type="button"
                    disabled={busy || resendSeconds > 0}
                    onClick={() => void handleStartOtp()}
                    className="inline-flex items-center gap-1 font-semibold text-emerald-700 hover:text-emerald-900 disabled:cursor-not-allowed disabled:text-slate-400 cursor-pointer"
                  >
                    <RefreshCw className="h-3 w-3" />
                    <span>
                      {resendSeconds > 0 ? `Resend in ${resendSeconds}s` : 'Resend code'}
                    </span>
                  </button>
                </div>
              </form>
            )}
          </div>

          <div className="flex items-center justify-between border-t border-slate-100 bg-slate-50 px-6 py-3 text-[11px] text-slate-500">
            <span className="inline-flex items-center gap-1.5 font-medium">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
              Protected by Vonage Verify 2FA
            </span>
            <span className="font-mono text-slate-400">
              {apiMode === 'live' ? 'SMS · Live' : 'SMS · Mock'}
            </span>
          </div>
        </div>
      </div>
    </div>
  )
}
