import { useEffect, useRef, useState } from 'react'
import {
  Car,
  CheckCircle2,
  Download,
  Loader2,
  MapPin,
  Phone,
  PhoneCall,
  RotateCcw,
  Share,
  User,
} from 'lucide-react'
import type { AuditDetail } from '../../../../api/contracts'
import {
  extractCityOrStreet,
  formatDateShort,
  formatRelativeTime,
  getStatusMeta,
  isAuditClosed,
} from '../../utils/formatters'
import { resolveAuditCoordinates } from '../../utils/geocoding'

export interface ProjectHeaderProps {
  audit: AuditDetail
  hasPrev?: boolean
  hasNext?: boolean
  projectPositionLabel?: string
  onBackToProjects: () => void
  onPrevProject?: () => void
  onNextProject?: () => void
  onOpenOnMap?: (auditId: string) => void
  onSubmitDecision: (choice: 'approve' | 'call' | 'visit', note?: string) => Promise<void>
  onRevertDecision: () => Promise<void>
  onRequestMore?: (pointIds: string[], note?: string) => Promise<void>
  onOpenJsonModal: () => void
  allStepsComplete?: boolean
  unansweredItemsCount?: number
  onExportCompleteJson?: () => Promise<void>
}

export function ProjectHeader({
  audit,
  onOpenOnMap,
  onSubmitDecision,
  onRevertDecision,
  onOpenJsonModal,
  allStepsComplete = false,
  unansweredItemsCount = 0,
  onExportCompleteJson,
}: ProjectHeaderProps) {
  const [busyAction, setBusyAction] = useState<string | null>(null)

  // Popover state
  const [infoOpen, setInfoOpen] = useState(false)
  const infoPopoverRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    function handleOutsideClick(e: MouseEvent) {
      if (
        infoOpen &&
        infoPopoverRef.current &&
        !infoPopoverRef.current.contains(e.target as Node)
      ) {
        setInfoOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutsideClick)
    return () => document.removeEventListener('mousedown', handleOutsideClick)
  }, [infoOpen])

  const geo = resolveAuditCoordinates(audit.audit_id, audit.address)
  const parsedAddress = extractCityOrStreet(audit.address)
  const cityLabel = geo.city ?? parsedAddress.city
  const locationLabel = cityLabel ? `${cityLabel}, Germany` : 'Germany'

  const statusMeta = getStatusMeta(audit.status)

  const isApproved = audit.status === 'approved'
  const isClosed = isAuditClosed(audit.status)

  const runAction = async (key: string, fn: () => Promise<void>) => {
    if (busyAction) return
    setBusyAction(key)
    try {
      await fn()
    } finally {
      setBusyAction(null)
    }
  }

  return (
    <header className="sticky top-0 z-20 border-b border-slate-200/90 bg-white/95 backdrop-blur-md">
      <div className="mx-auto max-w-[1440px] px-5 py-3">
        {/* Property Identity + Decision Action Bar */}
        <div className="flex flex-wrap items-start justify-between gap-3">
          {/* Left: Address, Status & Homeowner Line */}
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="truncate text-lg font-semibold tracking-tight text-slate-900">
                {audit.address}
              </h1>
              <span
                className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${statusMeta.badgeClass}`}
              >
                {statusMeta.label}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs leading-none text-slate-600">
              <span className="inline-flex items-center gap-1 leading-none">
                <User className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                <span>{audit.homeowner_name || 'Homeowner'}</span>
              </span>
              <span className="inline-flex items-center gap-1 leading-none">
                <Phone className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                <span>{audit.homeowner_phone}</span>
              </span>

              {/* Property & Audit Info Popover */}
              <div className="relative inline-flex items-center" ref={infoPopoverRef}>
                <button
                  type="button"
                  onClick={() => setInfoOpen((prev) => !prev)}
                  className="inline-flex items-center gap-1 p-0 leading-none transition-colors hover:text-slate-900 hover:underline underline-offset-2 cursor-pointer"
                  title="Property & audit info"
                  aria-label="Property and audit info"
                >
                  <MapPin className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                  <span>{locationLabel}</span>
                </button>

                {infoOpen && (
                  <div className="absolute left-0 mt-1.5 w-72 rounded-xl border border-slate-200 bg-white p-3.5 shadow-xl z-30">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="text-xs font-semibold text-slate-900">Property &amp; Audit Info</p>
                        <p className="mt-0.5 text-[11px] text-slate-500">
                          {geo.district
                            ? `${geo.district}, ${geo.city ?? ''}`
                            : geo.city ?? parsedAddress.city ?? 'Site coordinates'}
                        </p>
                      </div>
                      {onOpenOnMap && (
                        <button
                          type="button"
                          onClick={() => {
                            setInfoOpen(false)
                            onOpenOnMap(audit.audit_id)
                          }}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          <MapPin className="h-3 w-3 text-slate-600" />
                          Map
                        </button>
                      )}
                    </div>

                    <div className="mt-2.5 space-y-1.5 rounded-lg border border-slate-200/80 bg-slate-50/70 p-2.5 text-[11px]">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-slate-400">Coordinates</span>
                        <span className="font-mono text-slate-600 tabular-nums">
                          {geo.lat.toFixed(4)}° N, {geo.lng.toFixed(4)}° E
                        </span>
                      </div>
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-slate-400">Mode</span>
                        <span className="text-slate-700">
                          {audit.mode === 'bulk_upload' ? 'Bulk after-visit upload' : 'Homeowner self-serve'}
                        </span>
                      </div>
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-slate-400">Created</span>
                        <span className="text-slate-700 tabular-nums">
                          {formatDateShort(audit.created_at)}
                        </span>
                      </div>
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-slate-400">Updated</span>
                        <span className="text-slate-700 tabular-nums">
                          {formatRelativeTime(audit.updated_at)}
                        </span>
                      </div>
                    </div>
                  </div>
                )}
              </div>

              <button
                type="button"
                onClick={onOpenJsonModal}
                title="Preview Audit JSON"
                className="inline-flex items-center gap-1 p-0 leading-none transition-colors hover:text-slate-900 hover:underline underline-offset-2 cursor-pointer"
              >
                <Share className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                <span>JSON</span>
              </button>
            </div>
          </div>

          {/* Right: Decision Action Bar */}
          <div className="flex flex-wrap items-start gap-2">
            {/* Export Complete JSON — active ONLY when every question (including installer fields) is answered */}
            {onExportCompleteJson && (
              <button
                type="button"
                disabled={!allStepsComplete || busyAction !== null}
                onClick={() => void runAction('export', onExportCompleteJson)}
                title={
                  allStepsComplete
                    ? 'Download complete audit data as JSON'
                    : `Answer all remaining checklist questions (${unansweredItemsCount} left, including installer fields) to enable JSON export`
                }
                className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors ${
                  allStepsComplete
                    ? 'border-slate-900 bg-slate-900 text-white hover:bg-slate-800 disabled:opacity-50 cursor-pointer'
                    : 'border-slate-200 bg-slate-100 text-slate-400 cursor-not-allowed'
                }`}
              >
                {busyAction === 'export' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Download className="h-3.5 w-3.5" />
                )}
                Export JSON
              </button>
            )}
            {/* Approve / Revert Approve */}
            <div className="flex flex-col items-center gap-0.5">
              {isApproved ? (
                <button
                  type="button"
                  disabled={busyAction !== null}
                  onClick={() => void runAction('revert', onRevertDecision)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800 transition-colors hover:bg-emerald-100 disabled:opacity-50"
                >
                  {busyAction === 'revert' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RotateCcw className="h-3.5 w-3.5" />
                  )}
                  Revert Approve
                </button>
              ) : (
                <button
                  type="button"
                  disabled={busyAction !== null}
                  onClick={() => void runAction('approve', () => onSubmitDecision('approve'))}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-emerald-700 disabled:opacity-50"
                >
                  {busyAction === 'approve' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  )}
                  Approve
                </button>
              )}
              {!isApproved && audit.status === 'submitted' && (
                <span className="text-[10px] font-semibold text-emerald-700">Suggested</span>
              )}
            </div>

            {/* Schedule Call / Revert Schedule Call */}
            {audit.status === 'call' || audit.status === 'call_confirmed' ? (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => void runAction('revert', onRevertDecision)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-400 bg-slate-100 px-3 py-1.5 text-xs font-semibold text-slate-900 transition-colors hover:bg-slate-200/70 disabled:opacity-50"
              >
                {busyAction === 'revert' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RotateCcw className="h-3.5 w-3.5" />
                )}
                Revert Schedule Call
              </button>
            ) : (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => void runAction('call', () => onSubmitDecision('call'))}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-50"
              >
                {busyAction === 'call' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <PhoneCall className="h-3.5 w-3.5" />
                )}
                Schedule Call
              </button>
            )}

            {/* Site Visit / Revert Site Visit */}
            {audit.status === 'visit' ? (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => void runAction('revert', onRevertDecision)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-400 bg-slate-100 px-3 py-1.5 text-xs font-semibold text-slate-900 transition-colors hover:bg-slate-200/70 disabled:opacity-50"
              >
                {busyAction === 'revert' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RotateCcw className="h-3.5 w-3.5" />
                )}
                Revert Site Visit
              </button>
            ) : (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => void runAction('visit', () => onSubmitDecision('visit'))}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-50"
              >
                {busyAction === 'visit' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Car className="h-3.5 w-3.5" />
                )}
                Site Visit
              </button>
            )}
          </div>
        </div>
      </div>
    </header>
  )
}
