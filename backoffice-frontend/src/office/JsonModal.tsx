import { useEffect, useMemo, useState } from 'react'
import { Check, CheckCircle2, Copy, Download, Loader2, X } from 'lucide-react'
import type { AuditDetail, AuditExportPayload } from '../api/contracts'
import {
  areAllAuditStepsComplete,
  buildAuditExportFilename,
  buildCompleteAuditExport,
  buildContextOutputJson,
  countUnansweredAuditItems,
  downloadJsonFile,
} from './contextJson'

interface JsonModalProps {
  audit: AuditDetail
  onFetchExportJson?: () => Promise<AuditExportPayload>
  onClose: () => void
}

type JsonTab = 'complete' | 'context' | 'raw'

export function JsonModal({ audit, onFetchExportJson, onClose }: JsonModalProps) {
  const allStepsComplete = useMemo(() => areAllAuditStepsComplete(audit), [audit])
  const unansweredCount = useMemo(() => countUnansweredAuditItems(audit), [audit])
  const [tab, setTab] = useState<JsonTab>(allStepsComplete ? 'complete' : 'context')
  const [copied, setCopied] = useState(false)
  const [downloaded, setDownloaded] = useState(false)
  const [completePayload, setCompletePayload] = useState<AuditExportPayload | null>(null)
  const [loadingComplete, setLoadingComplete] = useState(false)

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [onClose])

  useEffect(() => {
    let cancelled = false
    if (!onFetchExportJson) {
      setCompletePayload(buildCompleteAuditExport(audit))
      return
    }
    setLoadingComplete(true)
    void onFetchExportJson()
      .then((res) => {
        if (!cancelled) setCompletePayload(res)
      })
      .catch(() => {
        if (!cancelled) setCompletePayload(buildCompleteAuditExport(audit))
      })
      .finally(() => {
        if (!cancelled) setLoadingComplete(false)
      })
    return () => {
      cancelled = true
    }
  }, [audit, onFetchExportJson])

  const fallbackComplete = useMemo(() => buildCompleteAuditExport(audit), [audit])

  const payload = useMemo(() => {
    if (tab === 'complete') return completePayload ?? fallbackComplete
    if (tab === 'context') return buildContextOutputJson(audit)
    return audit
  }, [tab, completePayload, fallbackComplete, audit])

  const jsonText = useMemo(() => JSON.stringify(payload, null, 2), [payload])

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(jsonText)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      // Ignore clipboard permission errors
    }
  }

  function handleDownload() {
    const suffix = tab === 'complete' ? '' : tab === 'context' ? 'checklist' : 'raw'
    const filename = buildAuditExportFilename(audit, suffix)
    downloadJsonFile(payload, filename)
    setDownloaded(true)
    window.setTimeout(() => setDownloaded(false), 1800)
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
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="text-sm font-bold text-slate-900">Audit JSON · {audit.address}</h2>
            {allStepsComplete && (
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 ring-1 ring-inset ring-emerald-600/20">
                <CheckCircle2 className="h-3 w-3" />
                Complete
              </span>
            )}
            <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-xs font-medium">
              <button
                type="button"
                onClick={() => setTab('complete')}
                className={`rounded-md px-2.5 py-1 transition-colors cursor-pointer ${
                  tab === 'complete' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-600'
                }`}
              >
                Complete Export
              </button>
              <button
                type="button"
                onClick={() => setTab('context')}
                className={`rounded-md px-2.5 py-1 transition-colors cursor-pointer ${
                  tab === 'context' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-600'
                }`}
              >
                Checklist Output
              </button>
              <button
                type="button"
                onClick={() => setTab('raw')}
                className={`rounded-md px-2.5 py-1 transition-colors cursor-pointer ${
                  tab === 'raw' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-600'
                }`}
              >
                Raw Audit
              </button>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {loadingComplete && tab === 'complete' && (
              <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                <Loader2 className="h-3 w-3 animate-spin" />
                Syncing…
              </span>
            )}
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? 'Copied' : 'Copy JSON'}
            </button>
            <button
              type="button"
              disabled={!allStepsComplete}
              onClick={handleDownload}
              title={
                allStepsComplete
                  ? 'Download complete audit JSON file'
                  : `Answer all remaining checklist questions (${unansweredCount} left, including installer fields) to enable JSON export`
              }
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
                allStepsComplete
                  ? 'bg-slate-900 text-white hover:bg-slate-800 cursor-pointer'
                  : 'border border-slate-200 bg-slate-100 text-slate-400 cursor-not-allowed'
              }`}
            >
              {downloaded ? (
                <Check className="h-3.5 w-3.5 text-emerald-400" />
              ) : (
                <Download className="h-3.5 w-3.5" />
              )}
              {downloaded ? 'Downloaded' : 'Download JSON'}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800 cursor-pointer"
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
