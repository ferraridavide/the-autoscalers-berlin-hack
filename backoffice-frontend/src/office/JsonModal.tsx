import { useEffect, useState } from 'react'
import { Check, Copy, X } from 'lucide-react'
import type { AuditDetail } from '../api/contracts'
import { buildContextOutputJson } from './contextJson'

interface JsonModalProps {
  audit: AuditDetail
  onClose: () => void
}

type JsonTab = 'context' | 'raw'

export function JsonModal({ audit, onClose }: JsonModalProps) {
  const [tab, setTab] = useState<JsonTab>('context')
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [onClose])

  const payload = tab === 'context' ? buildContextOutputJson(audit) : audit
  const jsonText = JSON.stringify(payload, null, 2)

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(jsonText)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      // Ignore clipboard permission errors
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Audit JSON"
    >
      <div
        className="flex max-h-[85vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-3">
            <h2 className="text-sm font-bold text-slate-900">Visit JSON · {audit.address}</h2>
            <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-xs font-medium">
              <button
                type="button"
                onClick={() => setTab('context')}
                className={`rounded-md px-2.5 py-1 transition-colors ${
                  tab === 'context' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-600'
                }`}
              >
                Checklist Output
              </button>
              <button
                type="button"
                onClick={() => setTab('raw')}
                className={`rounded-md px-2.5 py-1 transition-colors ${
                  tab === 'raw' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-600'
                }`}
              >
                Full Audit
              </button>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? 'Copied' : 'Copy JSON'}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              aria-label="Close modal"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-auto bg-slate-950 p-4">
          <pre className="font-mono text-xs leading-relaxed text-slate-100">{jsonText}</pre>
        </div>
      </div>
    </div>
  )
}
