import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from 'lucide-react'
import type { ToastItem, ToastTone } from '../types'

export interface ToastStackProps {
  toasts: ToastItem[]
  onDismiss: (id: string) => void
}

const TONE_STYLE: Record<
  ToastTone,
  {
    container: string
    iconClass: string
    Icon: typeof CheckCircle2
  }
> = {
  success: {
    container: 'border-emerald-200/90 bg-white text-slate-900',
    iconClass: 'text-emerald-600',
    Icon: CheckCircle2,
  },
  info: {
    container: 'border-sky-200/90 bg-white text-slate-900',
    iconClass: 'text-sky-600',
    Icon: Info,
  },
  warning: {
    container: 'border-amber-200/90 bg-white text-slate-900',
    iconClass: 'text-amber-600',
    Icon: AlertTriangle,
  },
  error: {
    container: 'border-rose-200/90 bg-white text-slate-900',
    iconClass: 'text-rose-600',
    Icon: AlertCircle,
  },
}

const TONE_ACCENT_BAR: Record<ToastTone, string> = {
  success: 'bg-emerald-500',
  info: 'bg-sky-500',
  warning: 'bg-amber-500',
  error: 'bg-rose-500',
}

export function ToastStack({ toasts, onDismiss }: ToastStackProps) {
  if (toasts.length === 0) return null

  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed right-5 bottom-5 z-50 flex w-full max-w-sm flex-col gap-2"
    >
      {toasts.map((toast) => {
        const cfg = TONE_STYLE[toast.tone] ?? TONE_STYLE.info
        const Icon = cfg.Icon
        return (
          <div
            key={toast.id}
            role={toast.tone === 'error' ? 'alert' : 'status'}
            className={`rsc-toast-in pointer-events-auto relative flex items-start gap-2.5 overflow-hidden rounded-xl border px-3.5 py-3 shadow-lg ${cfg.container}`}
          >
            <span
              aria-hidden="true"
              className={`absolute inset-y-0 left-0 w-1 ${TONE_ACCENT_BAR[toast.tone]}`}
            />
            <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${cfg.iconClass}`} />
            <div className="min-w-0 flex-1">
              <p className="text-xs font-semibold leading-snug text-slate-900">{toast.title}</p>
              {toast.detail && (
                <p className="mt-0.5 text-[11px] leading-relaxed text-slate-500">{toast.detail}</p>
              )}
            </div>
            <button
              type="button"
              onClick={() => onDismiss(toast.id)}
              aria-label="Dismiss notification"
              className="-mr-1 -mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )
      })}
    </div>
  )
}
