import { BellRing, MessageSquare, X } from 'lucide-react'
import type { IncomingToast } from './types'

interface IncomingNotificationToastProps {
  toasts: IncomingToast[]
  onOpenThread: (threadId: string) => void
  onDismiss: (toastId: string) => void
}

export function IncomingNotificationToast({
  toasts,
  onOpenThread,
  onDismiss,
}: IncomingNotificationToastProps) {
  if (toasts.length === 0) return null

  return (
    <div className="fixed top-4 right-4 z-40 flex flex-col gap-2.5 w-[min(92vw,370px)] pointer-events-none">
      {toasts.map((toast) => (
        <div
          key={toast.id}
          className="pointer-events-auto rounded-2xl bg-white shadow-xl border border-emerald-200/80 ring-1 ring-black/5 p-3.5 flex items-start gap-3 rsc-toast-in"
        >
          <div className="w-10 h-10 rounded-full bg-emerald-600 text-white flex items-center justify-center shrink-0 shadow-xs">
            <BellRing className="w-5 h-5" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-emerald-700">
                  {toast.thread.installer_company}
                </p>
                <p className="text-sm font-bold text-slate-900 truncate">{toast.title}</p>
              </div>
              <button
                type="button"
                onClick={() => onDismiss(toast.id)}
                className="text-slate-400 hover:text-slate-600 p-0.5 rounded-lg"
                aria-label="Dismiss notification"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-slate-600 mt-0.5 line-clamp-2">{toast.body}</p>
            <div className="mt-2.5 flex items-center gap-2">
              <button
                type="button"
                onClick={() => onOpenThread(toast.thread.thread_id)}
                className="inline-flex items-center gap-1.5 rounded-full bg-[#00a884] hover:bg-[#008f70] text-white text-xs font-semibold px-3 py-1.5 transition-colors cursor-pointer"
              >
                <MessageSquare className="w-3.5 h-3.5" />
                Open Chat
              </button>
              <button
                type="button"
                onClick={() => onDismiss(toast.id)}
                className="text-xs font-medium text-slate-500 hover:text-slate-800 px-2 py-1 cursor-pointer"
              >
                Later
              </button>
            </div>
          </div>
        </div>
      ))}
    </div>
  )
}
