import { useState, type FormEvent } from 'react'
import {
  ArrowRight,
  ExternalLink,
  MessageCircle,
  Phone,
  ShieldCheck,
  Shuffle,
  Sparkles,
  User,
} from 'lucide-react'
import type { ApiMode } from '../api'
import { generateRandomGermanPhone } from './formatters'

function resolveBackofficeUrl(): string {
  const configured = import.meta.env.VITE_BACKOFFICE_URL as string | undefined
  if (configured) return configured
  if (typeof window !== 'undefined' && window.location.port === '5174') {
    return `${window.location.protocol}//${window.location.hostname}:5173/office`
  }
  return '/office'
}

const BACKOFFICE_URL = resolveBackofficeUrl()

interface PhoneOnboardingProps {
  apiMode: ApiMode
  isRegistering: boolean
  error: string | null
  onSwitchApiMode: (mode: ApiMode) => void
  onSubmit: (phoneNumber: string, displayName?: string) => Promise<void>
}

const DEMO_PRESETS = [
  {
    label: 'Fam. Becker',
    tag: 'Active retake chat',
    phone: '+49 151 0000 1001',
    name: 'Fam. Becker',
  },
  {
    label: 'Herr Hoffmann',
    tag: 'Pending invite',
    phone: '+49 151 0000 3003',
    name: 'Herr Hoffmann',
  },
]

export function PhoneOnboarding({
  apiMode,
  isRegistering,
  error,
  onSwitchApiMode,
  onSubmit,
}: PhoneOnboardingProps) {
  const [phone, setPhone] = useState(() => generateRandomGermanPhone())
  const [displayName, setDisplayName] = useState('')

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    void onSubmit(phone, displayName)
  }

  return (
    <div className="min-h-screen bg-[#eae6df] flex flex-col">
      {/* Authentic WhatsApp Web top teal ribbon */}
      <div className="h-44 bg-[#00a884] px-4 pt-6">
        <div className="max-w-lg mx-auto flex items-center justify-between text-white">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-full bg-white/15 flex items-center justify-center">
              <MessageCircle className="w-5 h-5" />
            </div>
            <div>
              <p className="font-bold tracking-tight leading-tight">SiteCheck Messenger</p>
              <p className="text-[11px] text-emerald-100">Homeowner WhatsApp Demo</p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="inline-flex rounded-full bg-black/20 p-0.5 text-xs font-semibold">
              <button
                type="button"
                onClick={() => onSwitchApiMode('live')}
                className={`px-2.5 py-1 rounded-full transition-colors cursor-pointer ${
                  apiMode === 'live' ? 'bg-white text-emerald-900 shadow-xs' : 'text-white/85 hover:text-white'
                }`}
              >
                Live WS
              </button>
              <button
                type="button"
                onClick={() => onSwitchApiMode('mock')}
                className={`px-2.5 py-1 rounded-full transition-colors cursor-pointer ${
                  apiMode === 'mock' ? 'bg-white text-emerald-900 shadow-xs' : 'text-white/85 hover:text-white'
                }`}
              >
                Mock
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Main registration card */}
      <main className="flex-1 px-4 -mt-24 pb-10">
        <div className="max-w-lg mx-auto rounded-3xl bg-white shadow-xl border border-slate-200/80 overflow-hidden">
          <div className="p-6 sm:p-8 space-y-6">
            <div className="space-y-1.5">
              <h1 className="text-2xl font-bold text-slate-900">Enter your phone number</h1>
              <p className="text-sm text-slate-600 leading-relaxed">
                Pick any phone number (or generate a random one) to open your homeowner inbox. Your
                installer can immediately reach this number with site-check requests and photos.
              </p>
            </div>

            {error && (
              <div className="rounded-xl bg-rose-50 border border-rose-200 px-3.5 py-2.5 text-sm text-rose-800">
                {error}
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <label htmlFor="phone-input" className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                    Homeowner Phone Number
                  </label>
                  <button
                    type="button"
                    onClick={() => setPhone(generateRandomGermanPhone())}
                    className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-700 hover:text-emerald-900 cursor-pointer"
                  >
                    <Shuffle className="w-3.5 h-3.5" />
                    Random number
                  </button>
                </div>
                <div className="relative">
                  <Phone className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
                  <input
                    id="phone-input"
                    type="tel"
                    required
                    value={phone}
                    onChange={(e) => setPhone(e.target.value)}
                    placeholder="+49 151 9823 4410"
                    className="w-full rounded-xl border border-slate-300 bg-slate-50/70 pl-10 pr-4 py-3 text-base font-mono text-slate-900 focus:bg-white focus:border-[#00a884] focus:outline-none focus:ring-2 focus:ring-[#00a884]/25"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <label htmlFor="name-input" className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                  Display Name <span className="font-normal normal-case text-slate-400">(optional)</span>
                </label>
                <div className="relative">
                  <User className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
                  <input
                    id="name-input"
                    type="text"
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                    placeholder="e.g. Fam. Müller"
                    className="w-full rounded-xl border border-slate-300 bg-slate-50/70 pl-10 pr-4 py-2.5 text-sm text-slate-900 focus:bg-white focus:border-[#00a884] focus:outline-none focus:ring-2 focus:ring-[#00a884]/25"
                  />
                </div>
              </div>

              <button
                type="submit"
                disabled={isRegistering}
                className="w-full rounded-xl bg-[#00a884] hover:bg-[#008f70] disabled:opacity-60 text-white font-semibold py-3 px-4 flex items-center justify-center gap-2 shadow-sm transition-colors cursor-pointer"
              >
                {isRegistering ? 'Connecting WebSocket…' : 'Open Homeowner Messenger'}
                <ArrowRight className="w-4 h-4" />
              </button>
            </form>

            {/* Quick demo presets when in mock mode */}
            {apiMode === 'mock' && (
              <div className="pt-2 border-t border-slate-100 space-y-2.5">
                <p className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-500">
                  <Sparkles className="w-3.5 h-3.5 text-emerald-600" />
                  Quick demo presets (Mock Mode)
                </p>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {DEMO_PRESETS.map((preset) => (
                    <button
                      key={preset.phone}
                      type="button"
                      onClick={() => void onSubmit(preset.phone, preset.name)}
                      className="text-left rounded-xl border border-slate-200 hover:border-emerald-400 hover:bg-emerald-50/50 p-3 transition-colors cursor-pointer"
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="text-sm font-semibold text-slate-900">{preset.label}</span>
                        <span className="text-[10px] font-semibold rounded-full bg-emerald-100 text-emerald-800 px-2 py-0.5">
                          {preset.tag}
                        </span>
                      </div>
                      <p className="text-xs font-mono text-slate-500 mt-1">{preset.phone}</p>
                    </button>
                  ))}
                </div>
                <p className="text-[11px] text-slate-500">
                  Tip: Using a fresh random number automatically simulates an incoming installer site
                  check after ~1.5s, or open{' '}
                  <a
                    href={BACKOFFICE_URL}
                    target="_blank"
                    rel="noreferrer"
                    className="text-emerald-700 font-medium hover:underline inline-flex items-center gap-0.5"
                  >
                    Back Office <ExternalLink className="w-3 h-3" />
                  </a>{' '}
                  in a second tab to contact this phone live.
                </p>
              </div>
            )}
          </div>

          <div className="bg-slate-50 border-t border-slate-100 px-6 py-3 flex items-center justify-between text-xs text-slate-500">
            <span className="inline-flex items-center gap-1.5">
              <ShieldCheck className="w-4 h-4 text-emerald-600" />
              Real-time WebSocket chat &amp; photo checks
            </span>
            <span className="font-mono text-[11px] text-slate-400">
              mode: {apiMode}
            </span>
          </div>
        </div>
      </main>
    </div>
  )
}
