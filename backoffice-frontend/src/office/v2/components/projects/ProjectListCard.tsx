import { useState } from 'react'
import {
  AlertTriangle,
  ArrowUpRight,
  BellRing,
  Camera,
  Check,
  Clock,
  Flag,
  Loader2,
  MapPin,
  MessageSquare,
  Sun,
} from 'lucide-react'
import type { AuditSummary } from '../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../types'
import {
  extractCityOrStreet,
  formatRelativeTime,
  getStatusMeta,
  isAuditClosed,
} from '../../utils/formatters'

export interface ProjectListCardProps {
  audit: AuditSummary
  isHovered: boolean
  isFocused: boolean
  showMapLocate?: boolean
  onHover: (auditId: string | null) => void
  onFocusOnMap?: (auditId: string) => void
  onSelectProject: (auditId: string, intent?: ProjectNavigationIntent) => void
  onNudgeAudit: (auditId: string) => Promise<void>
}

export function ProjectListCard({
  audit,
  isHovered,
  isFocused,
  showMapLocate = true,
  onHover,
  onFocusOnMap,
  onSelectProject,
  onNudgeAudit,
}: ProjectListCardProps) {
  const [nudging, setNudging] = useState(false)
  const [nudgeSent, setNudgeSent] = useState(false)

  const parsedAddr = extractCityOrStreet(audit.address)
  const statusMeta = getStatusMeta(audit.status)
  const closed = isAuditClosed(audit.status)

  const {
    completed_points,
    total_points,
    pending_retakes,
    conflict_points,
  } = audit.checklist_summary
  const progressPct =
    total_points > 0 ? Math.min(100, Math.round((completed_points / total_points) * 100)) : 0

  const totalFlags =
    audit.flags_summary.high + audit.flags_summary.medium + audit.flags_summary.low
  const roofKwp = audit.property_metadata?.roof?.estimated_pv_capacity_kwp
  const isOnline = audit.session_state.homeowner_online

  const progressBarClass =
    conflict_points > 0
      ? 'bg-rose-500'
      : progressPct >= 100
        ? 'bg-emerald-500'
        : pending_retakes > 0
          ? 'bg-amber-500'
          : 'bg-sky-500'

  async function handleNudgeClick(e: React.MouseEvent) {
    e.stopPropagation()
    if (nudging || closed) return
    setNudging(true)
    try {
      await onNudgeAudit(audit.audit_id)
      setNudgeSent(true)
      window.setTimeout(() => setNudgeSent(false), 2600)
    } finally {
      setNudging(false)
    }
  }

  return (
    <article
      role="button"
      tabIndex={0}
      onMouseEnter={() => onHover(audit.audit_id)}
      onMouseLeave={() => onHover(null)}
      onFocus={() => onHover(audit.audit_id)}
      onClick={() => onSelectProject(audit.audit_id)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          onSelectProject(audit.audit_id)
        }
      }}
      className={`group relative cursor-pointer rounded-xl border bg-white p-3.5 transition-all duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 ${
        isFocused
          ? 'border-emerald-400 bg-emerald-50/25 shadow-sm ring-1 ring-emerald-400/50'
          : isHovered
            ? 'border-slate-300 shadow-sm ring-1 ring-slate-200/80'
            : 'border-slate-200/90 hover:border-slate-300 hover:shadow-xs'
      }`}
    >
      {/* Left urgency accent edge */}
      {!closed && audit.flags_summary.needs_site_visit && (
        <span
          aria-hidden="true"
          className="absolute inset-y-2.5 left-0 w-0.5 rounded-r-full bg-rose-500"
        />
      )}

      {/* Row 1: Property Address + Status Pill */}
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-[13.5px] font-semibold tracking-tight text-slate-900 group-hover:text-emerald-800 transition-colors">
            {parsedAddr.street}
          </h3>
          <div className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
            <span className="relative flex h-2 w-2 shrink-0 items-center justify-center">
              {isOnline ? (
                <>
                  <span className="absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75 animate-pulse" />
                  <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-emerald-500" />
                </>
              ) : (
                <span className="inline-flex h-1.5 w-1.5 rounded-full bg-slate-300" />
              )}
            </span>
            <span className="truncate font-medium text-slate-700">
              {audit.homeowner_name || audit.homeowner_phone}
            </span>
            {parsedAddr.city && (
              <>
                <span className="text-slate-300">·</span>
                <span className="truncate text-slate-500">
                  {parsedAddr.postalCode ? `${parsedAddr.postalCode} ` : ''}
                  {parsedAddr.city}
                </span>
              </>
            )}
          </div>
        </div>

        <div className="flex shrink-0 flex-col items-end gap-1">
          <span
            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${statusMeta.badgeClass}`}
          >
            <span className={`h-1.5 w-1.5 rounded-full ${statusMeta.dotClass}`} />
            {statusMeta.label}
          </span>
        </div>
      </div>

      {/* Row 2: Compact Checklist Progress + Updated Timestamp */}
      <div className="mt-2.5 space-y-1.5">
        <div className="flex items-center justify-between gap-2 text-[11px]">
          <div className="flex items-center gap-2">
            <span className="rsc-num font-semibold text-slate-700">
              {completed_points}/{total_points}
              <span className="ml-1 font-normal text-slate-500">pts</span>
            </span>

            {pending_retakes > 0 && (
              <span className="rsc-num inline-flex items-center gap-1 rounded bg-amber-50 px-1.5 py-0.25 text-[10px] font-semibold text-amber-800 ring-1 ring-inset ring-amber-600/20">
                <Camera className="h-2.5 w-2.5" />
                {pending_retakes} retake{pending_retakes > 1 ? 's' : ''}
              </span>
            )}

            {conflict_points > 0 && (
              <span className="rsc-num inline-flex items-center gap-1 rounded bg-rose-50 px-1.5 py-0.25 text-[10px] font-semibold text-rose-700 ring-1 ring-inset ring-rose-600/20">
                <AlertTriangle className="h-2.5 w-2.5" />
                {conflict_points} conflict{conflict_points > 1 ? 's' : ''}
              </span>
            )}

            {totalFlags > 0 && (
              <span
                className={`rsc-num inline-flex items-center gap-1 rounded px-1.5 py-0.25 text-[10px] font-semibold ${
                  audit.flags_summary.high > 0 || audit.flags_summary.needs_site_visit
                    ? 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20'
                    : 'bg-slate-100 text-slate-600'
                }`}
              >
                <Flag className="h-2.5 w-2.5" />
                {totalFlags}
              </span>
            )}
          </div>

          <span
            className="rsc-num inline-flex items-center gap-1 rounded-md bg-slate-100 px-1.5 py-0.5 text-[10.5px] font-medium text-slate-600"
            title={`Updated: ${new Date(audit.updated_at).toLocaleString()}`}
          >
            <Clock className="h-3 w-3 shrink-0" />
            {formatRelativeTime(audit.updated_at)}
          </span>
        </div>

        {/* Sleek Checklist Progress Bar */}
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
          <div
            className={`h-full rounded-full transition-all duration-300 ${progressBarClass}`}
            style={{ width: `${progressPct}%` }}
          />
        </div>
      </div>

      {/* Row 3: Solar Roof kWp + Hover Actions */}
      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 pt-0.5">
        <div className="flex flex-wrap items-center gap-1.5">
          {/* Solar Roof Capacity Chip */}
          {typeof roofKwp === 'number' && roofKwp > 0 && (
            <span
              className="rsc-num inline-flex items-center gap-1 rounded-md bg-emerald-50/70 px-1.5 py-0.5 text-[10.5px] font-semibold text-emerald-800 ring-1 ring-inset ring-emerald-600/15"
              title="Estimated roof PV capacity"
            >
              <Sun className="h-3 w-3 text-amber-500" />
              {roofKwp.toFixed(1)} kWp
            </span>
          )}
        </div>

        {/* Quick Hover Actions */}
        <div
          className={`flex items-center gap-1 transition-opacity duration-150 ${
            isHovered || isFocused
              ? 'opacity-100'
              : 'opacity-0 group-hover:opacity-100 group-focus-within:opacity-100'
          }`}
        >
          {showMapLocate && onFocusOnMap && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation()
                onFocusOnMap(audit.audit_id)
              }}
              title="Focus on map"
              aria-label={`Locate ${parsedAddr.street} on map`}
              className="inline-flex h-6 w-6 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-500 transition-colors hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900"
            >
              <MapPin className="h-3 w-3" />
            </button>
          )}

          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              onSelectProject(audit.audit_id, { tab: 'conversation' })
            }}
            title="Open conversation"
            className="inline-flex h-6 items-center gap-1 rounded-md border border-slate-200 bg-white px-2 text-[11px] font-medium text-slate-700 transition-colors hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700"
          >
            <MessageSquare className="h-3 w-3" />
            <span>Chat</span>
          </button>

          {!closed && (
            <button
              type="button"
              disabled={nudging}
              onClick={(e) => void handleNudgeClick(e)}
              title="Send homeowner nudge"
              className={`inline-flex h-6 items-center gap-1 rounded-md border px-2 text-[11px] font-medium transition-colors disabled:opacity-60 ${
                nudgeSent
                  ? 'border-emerald-300 bg-emerald-50 text-emerald-700'
                  : 'border-slate-200 bg-white text-slate-700 hover:border-amber-300 hover:bg-amber-50 hover:text-amber-800'
              }`}
            >
              {nudging ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : nudgeSent ? (
                <Check className="h-3 w-3" />
              ) : (
                <BellRing className="h-3 w-3" />
              )}
              <span>{nudgeSent ? 'Sent' : 'Nudge'}</span>
            </button>
          )}

          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              onSelectProject(audit.audit_id)
            }}
            className="inline-flex h-6 items-center gap-0.5 rounded-md bg-slate-900 px-2 text-[11px] font-semibold text-white transition-colors hover:bg-emerald-600"
          >
            <span>Open</span>
            <ArrowUpRight className="h-3 w-3" />
          </button>
        </div>
      </div>
    </article>
  )
}
