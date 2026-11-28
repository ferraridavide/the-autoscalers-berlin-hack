import { useEffect, useState, type FormEvent } from 'react'
import {
  CalendarClock,
  Loader2,
  MapPin,
  Phone,
  Plus,
  User,
  UserCheck,
  Wifi,
  X,
} from 'lucide-react'
import type {
  AuditDetail,
  CheckMode,
  CreateAuditRequest,
  OnlinePhone,
} from '../../../api/contracts'

export interface NewAuditModalProps {
  open: boolean
  onClose: () => void
  onlinePhones: OnlinePhone[]
  onCreate: (req: CreateAuditRequest) => Promise<AuditDetail>
}

const DEADLINE_PRESETS: Array<{ label: string; hours: number }> = [
  { label: '+24h', hours: 24 },
  { label: '+48h', hours: 48 },
  { label: '+72h', hours: 72 },
  { label: '+7d', hours: 168 },
]

function toDatetimeLocalValue(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours()
  )}:${pad(date.getMinutes())}`
}

function defaultDeadlineValue(hoursFromNow = 48): string {
  return toDatetimeLocalValue(new Date(Date.now() + hoursFromNow * 3_600_000))
}

export function NewAuditModal({
  open,
  onClose,
  onlinePhones,
  onCreate,
}: NewAuditModalProps) {
  const [phone, setPhone] = useState('')
  const [homeownerName, setHomeownerName] = useState('')
  const [address, setAddress] = useState('')
  const [deadlineLocal, setDeadlineLocal] = useState(() => defaultDeadlineValue(48))
  const [activePresetHours, setActivePresetHours] = useState<number | null>(48)
  const [mode, setMode] = useState<CheckMode>('homeowner')
  const [initialNote, setInitialNote] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setPhone('')
    setHomeownerName('')
    setAddress('')
    setDeadlineLocal(defaultDeadlineValue(48))
    setActivePresetHours(48)
    setMode('homeowner')
    setInitialNote('')
    setError(null)
    setSubmitting(false)
  }, [open])

  useEffect(() => {
    if (!open) return
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !submitting) {
        e.preventDefault()
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, submitting, onClose])

  if (!open) return null

  const applyPreset = (hours: number) => {
    setDeadlineLocal(defaultDeadlineValue(hours))
    setActivePresetHours(hours)
  }

  const pickOnlinePhone = (item: OnlinePhone) => {
    setPhone(item.phone_number)
    if (item.display_name && !homeownerName.trim()) {
      setHomeownerName(item.display_name)
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    const trimmedPhone = phone.trim()
    const trimmedAddress = address.trim()

    if (!trimmedPhone) {
      setError('Please enter the homeowner phone number.')
      return
    }
    if (!trimmedAddress) {
      setError('Please enter the property street address.')
      return
    }

    const parsedDeadline = new Date(deadlineLocal)
    if (Number.isNaN(parsedDeadline.getTime())) {
      setError('Please provide a valid SLA deadline.')
      return
    }

    setSubmitting(true)
    setError(null)
    try {
      await onCreate({
        homeowner_phone: trimmedPhone,
        homeowner_name: homeownerName.trim() || null,
        address: trimmedAddress,
        deadline_at: parsedDeadline.toISOString(),
        mode,
        initial_note: initialNote.trim() || null,
      })
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create audit')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="new-audit-modal-title"
      onClick={() => {
        if (!submitting) onClose()
      }}
    >
      <div
        className="rsc-fade-in w-full max-w-lg overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200/90 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600 ring-1 ring-inset ring-emerald-200/80">
              <Plus className="h-4 w-4" />
            </span>
            <div>
              <h2
                id="new-audit-modal-title"
                className="text-sm font-semibold tracking-tight text-slate-900"
              >
                Start New Remote Site Audit
              </h2>
              <p className="text-[11px] text-slate-500">
                Dispatches the AI pre-install checklist directly to the homeowner.
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            aria-label="Close modal"
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-600 disabled:opacity-40"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Form */}
        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4 px-5 py-4">
          {error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-800">
              {error}
            </div>
          )}

          {/* Homeowner Phone + Online Quick Chips */}
          <div className="space-y-1.5">
            <label
              htmlFor="new-audit-phone"
              className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Homeowner Phone <span className="text-rose-500">*</span>
            </label>
            <div className="relative">
              <Phone className="pointer-events-none absolute top-2.5 left-3 h-3.5 w-3.5 text-slate-400" />
              <input
                id="new-audit-phone"
                type="tel"
                required
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                placeholder="+49 170 1234567"
                className="w-full rounded-lg border border-slate-200 bg-white py-2 pr-3 pl-9 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/20"
              />
            </div>

            {onlinePhones.length > 0 && (
              <div className="pt-1">
                <p className="mb-1.5 flex items-center gap-1 text-[11px] font-medium text-emerald-700">
                  <Wifi className="h-3 w-3" />
                  Online now — click to fill:
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {onlinePhones.map((item) => {
                    const selected = phone.trim() === item.phone_number
                    return (
                      <button
                        key={item.phone_number}
                        type="button"
                        onClick={() => pickOnlinePhone(item)}
                        className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                          selected
                            ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                            : 'border-slate-200 bg-slate-50 text-slate-700 hover:border-emerald-300 hover:bg-emerald-50/50'
                        }`}
                      >
                        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />
                        <span>{item.display_name || item.phone_number}</span>
                        {item.display_name && (
                          <span className="font-mono text-[10px] text-slate-400">
                            {item.phone_number}
                          </span>
                        )}
                      </button>
                    )
                  })}
                </div>
              </div>
            )}
          </div>

          {/* Homeowner Name & Address */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label
                htmlFor="new-audit-name"
                className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
              >
                Homeowner Name
              </label>
              <div className="relative">
                <User className="pointer-events-none absolute top-2.5 left-3 h-3.5 w-3.5 text-slate-400" />
                <input
                  id="new-audit-name"
                  type="text"
                  value={homeownerName}
                  onChange={(e) => setHomeownerName(e.target.value)}
                  placeholder="e.g. Familie Becker"
                  className="w-full rounded-lg border border-slate-200 bg-white py-2 pr-3 pl-9 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/20"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="new-audit-address"
                className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
              >
                Property Address <span className="text-rose-500">*</span>
              </label>
              <div className="relative">
                <MapPin className="pointer-events-none absolute top-2.5 left-3 h-3.5 w-3.5 text-slate-400" />
                <input
                  id="new-audit-address"
                  type="text"
                  required
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  placeholder="Kastanienallee 14, 10435 Berlin"
                  className="w-full rounded-lg border border-slate-200 bg-white py-2 pr-3 pl-9 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/20"
                />
              </div>
            </div>
          </div>

          {/* SLA Deadline + Quick Presets */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label
                htmlFor="new-audit-deadline"
                className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
              >
                SLA Deadline <span className="text-rose-500">*</span>
              </label>
              <div className="flex items-center gap-1">
                {DEADLINE_PRESETS.map((preset) => (
                  <button
                    key={preset.label}
                    type="button"
                    onClick={() => applyPreset(preset.hours)}
                    className={`rsc-num rounded-md border px-2 py-0.5 text-[11px] font-semibold transition-colors ${
                      activePresetHours === preset.hours
                        ? 'border-emerald-300 bg-emerald-50 text-emerald-700'
                        : 'border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100'
                    }`}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
            </div>
            <div className="relative">
              <CalendarClock className="pointer-events-none absolute top-2.5 left-3 h-3.5 w-3.5 text-slate-400" />
              <input
                id="new-audit-deadline"
                type="datetime-local"
                required
                value={deadlineLocal}
                onChange={(e) => {
                  setDeadlineLocal(e.target.value)
                  setActivePresetHours(null)
                }}
                className="rsc-num w-full rounded-lg border border-slate-200 bg-white py-2 pr-3 pl-9 text-xs text-slate-900 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/20"
              />
            </div>
          </div>

          {/* Audit Mode */}
          <div className="space-y-1.5">
            <span className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              Collection Mode
            </span>
            <div className="grid grid-cols-2 gap-2.5">
              <button
                type="button"
                onClick={() => setMode('homeowner')}
                className={`flex items-start gap-2.5 rounded-xl border p-3 text-left transition-colors ${
                  mode === 'homeowner'
                    ? 'border-emerald-300 bg-emerald-50/70 ring-1 ring-inset ring-emerald-200'
                    : 'border-slate-200 bg-white hover:bg-slate-50'
                }`}
              >
                <User
                  className={`mt-0.5 h-4 w-4 shrink-0 ${
                    mode === 'homeowner' ? 'text-emerald-600' : 'text-slate-400'
                  }`}
                />
                <div>
                  <p className="text-xs font-semibold text-slate-900">Homeowner Self-Check</p>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    AI guides homeowner via chat &amp; photos
                  </p>
                </div>
              </button>

              <button
                type="button"
                onClick={() => setMode('consultant')}
                className={`flex items-start gap-2.5 rounded-xl border p-3 text-left transition-colors ${
                  mode === 'consultant'
                    ? 'border-emerald-300 bg-emerald-50/70 ring-1 ring-inset ring-emerald-200'
                    : 'border-slate-200 bg-white hover:bg-slate-50'
                }`}
              >
                <UserCheck
                  className={`mt-0.5 h-4 w-4 shrink-0 ${
                    mode === 'consultant' ? 'text-emerald-600' : 'text-slate-400'
                  }`}
                />
                <div>
                  <p className="text-xs font-semibold text-slate-900">Consultant Guided</p>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    Technical script for sales / field rep
                  </p>
                </div>
              </button>
            </div>
          </div>

          {/* Initial Installer Note */}
          <div className="space-y-1.5">
            <label
              htmlFor="new-audit-note"
              className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Initial Installer Note
            </label>
            <textarea
              id="new-audit-note"
              rows={2}
              value={initialNote}
              onChange={(e) => setInitialNote(e.target.value)}
              placeholder="Optional context (e.g., verify meter cabinet space for 12 kWp + wallbox)..."
              className="w-full resize-none rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/20"
            />
          </div>

          {/* Actions */}
          <div className="flex items-center justify-end gap-2 border-t border-slate-100 pt-3">
            <button
              type="button"
              disabled={submitting}
              onClick={onClose}
              className="rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-emerald-700 disabled:opacity-50"
            >
              {submitting ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Creating...
                </>
              ) : (
                <>
                  <Plus className="h-3.5 w-3.5" />
                  Create &amp; Open Audit
                </>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
