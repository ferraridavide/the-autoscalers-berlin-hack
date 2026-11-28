import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Camera,
  Car,
  Check,
  CheckCircle2,
  ChevronRight,
  ClipboardList,
  Flag as FlagIcon,
  Loader2,
  MapPin,
  NotebookPen,
  PhoneCall,
  RotateCcw,
  Sparkles,
} from 'lucide-react'
import type { AuditDetail, PointCheck } from '../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../types'
import {
  extractCityOrStreet,
  formatDateShort,
  formatRelativeTime,
  getRiskTier,
  isAuditClosed,
} from '../../utils/formatters'
import { resolveAuditCoordinates } from '../../utils/geocoding'
import { ReadinessScoreCard } from './ReadinessScoreCard'
import { SolarPropertyCard } from './SolarPropertyCard'

export interface ProjectOverviewTabProps {
  audit: AuditDetail
  onUpdateNote: (note: string) => Promise<void>
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
  onOpenOnMap?: (auditId: string) => void
  onRevertDecision?: () => Promise<void>
}

const FLAG_ORDER: Record<'high' | 'medium' | 'low', number> = {
  high: 0,
  medium: 1,
  low: 2,
}

export function ProjectOverviewTab({
  audit,
  onUpdateNote,
  onNavigateIntent,
  onOpenOnMap,
  onRevertDecision,
}: ProjectOverviewTabProps) {
  const [noteDraft, setNoteDraft] = useState(audit.installer_note ?? '')
  const [savingNote, setSavingNote] = useState(false)
  const [noteSaved, setNoteSaved] = useState(false)
  const [reverting, setReverting] = useState(false)

  useEffect(() => {
    setNoteDraft(audit.installer_note ?? '')
    setNoteSaved(false)
  }, [audit.audit_id, audit.installer_note])

  const noteDirty = noteDraft.trim() !== (audit.installer_note ?? '').trim()

  const orderedPoints = useMemo<PointCheck[]>(() => {
    const { ordered_point_ids, points } = audit.checklist
    const seen = new Set<string>()
    const list: PointCheck[] = []
    for (const id of ordered_point_ids) {
      if (points[id]) {
        seen.add(id)
        list.push(points[id])
      }
    }
    for (const [id, pt] of Object.entries(points)) {
      if (!seen.has(id)) list.push(pt)
    }
    return list
  }, [audit.checklist])

  const itemToPointMap = useMemo(() => {
    const map = new Map<string, { pointId: string; itemTitle: string }>()
    for (const pt of orderedPoints) {
      for (const item of Object.values(pt.items)) {
        map.set(item.item_id, { pointId: pt.point_id, itemTitle: item.title })
      }
    }
    return map
  }, [orderedPoints])

  const sortedFlags = useMemo(
    () => [...audit.flags].sort((a, b) => FLAG_ORDER[a.level] - FLAG_ORDER[b.level]),
    [audit.flags]
  )

  const attentionPoints = useMemo(
    () =>
      orderedPoints.filter(
        (pt) =>
          pt.verdict !== 'complete' ||
          pt.missing.length > 0 ||
          pt.retake.length > 0 ||
          pt.conflicts.length > 0
      ),
    [orderedPoints]
  )

  const geo = useMemo(
    () => resolveAuditCoordinates(audit.audit_id, audit.address),
    [audit.audit_id, audit.address]
  )
  const parsedAddress = useMemo(() => extractCityOrStreet(audit.address), [audit.address])
  const riskTier = getRiskTier(audit.mismatch.score)

  const allPointsComplete =
    audit.checklist.total_points > 0 &&
    audit.checklist.completed_points >= audit.checklist.total_points

  // Smart recommendation banner respecting conditional Approve rule
  const recommendation = useMemo(() => {
    if (audit.mismatch.suggestion === 'visit') {
      return {
        label: 'Site Visit Recommended',
        sublabel: 'High-risk findings or structural/electrical flags require an on-site visit.',
        icon: Car,
        boxClass: 'border-rose-200/90 bg-rose-50/55',
        iconClass: 'bg-rose-100 text-rose-700',
        titleClass: 'text-rose-900',
      }
    }
    if (audit.mismatch.suggestion === 'call') {
      return {
        label: 'Call Homeowner Recommended',
        sublabel: 'Clarify open discrepancies or moderate mismatches directly with the homeowner.',
        icon: PhoneCall,
        boxClass: 'border-amber-200/90 bg-amber-50/55',
        iconClass: 'bg-amber-100 text-amber-800',
        titleClass: 'text-amber-950',
      }
    }
    if (!allPointsComplete) {
      const remaining = Math.max(
        0,
        audit.checklist.total_points - audit.checklist.completed_points
      )
      return {
        label: 'Collect Remaining Checklist Items',
        sublabel: `${remaining} checklist point${
          remaining === 1 ? '' : 's'
        } still incomplete. Approval unlocks once all points are verified.`,
        icon: ClipboardList,
        boxClass: 'border-slate-200 bg-slate-50/80',
        iconClass: 'bg-slate-200/80 text-slate-700',
        titleClass: 'text-slate-900',
      }
    }
    return {
      label: 'Ready to Approve',
      sublabel: 'All checklist points are complete with low mismatch risk.',
      icon: CheckCircle2,
      boxClass: 'border-emerald-200/90 bg-emerald-50/55',
      iconClass: 'bg-emerald-100 text-emerald-700',
      titleClass: 'text-emerald-950',
    }
  }, [
    allPointsComplete,
    audit.checklist.completed_points,
    audit.checklist.total_points,
    audit.mismatch.suggestion,
  ])

  const RecommendationIcon = recommendation.icon

  const handleSaveNote = async () => {
    if (savingNote) return
    setSavingNote(true)
    try {
      await onUpdateNote(noteDraft.trim())
      setNoteSaved(true)
      window.setTimeout(() => setNoteSaved(false), 2000)
    } finally {
      setSavingNote(false)
    }
  }

  return (
    <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
      {/* Left Primary Column */}
      <div className="space-y-5 xl:col-span-7">
        {/* AI Audit Recommendation Card */}
        <section className="rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-3">
              <span
                className={`inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${recommendation.iconClass}`}
              >
                <RecommendationIcon className="h-4.5 w-4.5" />
              </span>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                    <Sparkles className="h-3 w-3 text-indigo-500" />
                    AI Audit Recommendation
                  </span>
                </div>
                <h2 className={`mt-0.5 text-base font-semibold ${recommendation.titleClass}`}>
                  {recommendation.label}
                </h2>
                <p className="mt-0.5 text-xs text-slate-600">{recommendation.sublabel}</p>
              </div>
            </div>

            {/* Mismatch Score Pill */}
            <div className="flex flex-col items-end gap-1">
              <span
                className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold tabular-nums ${riskTier.badgeClass}`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${riskTier.dotClass}`} />
                Mismatch {audit.mismatch.score.toFixed(1)}
              </span>
              <span className="text-[11px] text-slate-400">{riskTier.label}</span>
            </div>
          </div>

          {/* Active Decision Banner (if already decided) */}
          {audit.decision && isAuditClosed(audit.status) && (
            <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs">
              <div className="space-y-0.5">
                <p className="font-semibold text-slate-900">
                  Decision recorded:{' '}
                  <span className="uppercase">{audit.decision.choice}</span> by {audit.decision.by}
                </p>
                <p className="text-[11px] text-slate-500">
                  {formatDateShort(audit.decision.at)} ({formatRelativeTime(audit.decision.at)})
                  {audit.decision.note ? ` · “${audit.decision.note}”` : ''}
                </p>
              </div>
              {onRevertDecision && (
                <button
                  type="button"
                  disabled={reverting}
                  onClick={async () => {
                    setReverting(true)
                    try {
                      await onRevertDecision()
                    } finally {
                      setReverting(false)
                    }
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                >
                  {reverting ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <RotateCcw className="h-3 w-3" />
                  )}
                  Revert
                </button>
              )}
            </div>
          )}

          {/* Folded Mismatch Reasons (collapsed by default!) */}
          {audit.mismatch.reasons.length > 0 && (
            <details className="group mt-4 rounded-lg border border-slate-200/80 bg-slate-50/70 px-3.5 py-2.5">
              <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-xs font-medium text-slate-700 hover:text-slate-900">
                <span className="inline-flex items-center gap-1.5">
                  <ChevronRight className="h-3.5 w-3.5 text-slate-400 transition-transform group-open:rotate-90" />
                  <span>
                    Mismatch reasons ({audit.mismatch.reasons.length})
                  </span>
                </span>
                <span className="font-mono text-[11px] text-slate-400 tabular-nums">
                  Click to expand
                </span>
              </summary>

              <ul className="mt-2.5 space-y-2 border-t border-slate-200/70 pt-2.5">
                {audit.mismatch.reasons.map((reason, idx) => (
                  <li
                    key={`${reason.text}-${idx}`}
                    className="flex flex-wrap items-start justify-between gap-2 text-xs text-slate-700"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <p className="leading-relaxed">{reason.text}</p>
                      {reason.item_ids.length > 0 && (
                        <div className="flex flex-wrap gap-1">
                          {reason.item_ids.map((itemId) => {
                            const mapped = itemToPointMap.get(itemId)
                            return (
                              <button
                                key={itemId}
                                type="button"
                                onClick={() =>
                                  onNavigateIntent({
                                    tab: 'checklist',
                                    pointId: mapped?.pointId,
                                  })
                                }
                                className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-1.5 py-0.5 font-mono text-[10px] text-slate-600 transition-colors hover:border-slate-300 hover:text-slate-900"
                              >
                                {mapped?.itemTitle ?? itemId}
                              </button>
                            )
                          })}
                        </div>
                      )}
                    </div>
                    <span className="shrink-0 rounded-md bg-rose-50 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-rose-700 tabular-nums">
                      +{reason.weight.toFixed(1)}
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </section>

        {/* Install Readiness Scorecard */}
        <ReadinessScoreCard
          audit={audit}
          onJumpToChecklist={() => onNavigateIntent({ tab: 'checklist' })}
          onJumpToPhotos={() => onNavigateIntent({ tab: 'photos' })}
          onJumpToFlags={() => onNavigateIntent({ tab: 'flags' })}
        />

        {/* Quick Critical Flags & Missing Items Preview */}
        <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
          {/* Critical & Active Flags Preview */}
          <section className="flex flex-col rounded-xl border border-slate-200/90 bg-white p-4 shadow-2xs">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <FlagIcon className="h-4 w-4 text-slate-400" />
                <h3 className="text-sm font-semibold text-slate-900">
                  Active Flags ({audit.flags.length})
                </h3>
              </div>
              <button
                type="button"
                onClick={() => onNavigateIntent({ tab: 'flags' })}
                className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-900"
              >
                View all
                <ArrowRight className="h-3 w-3" />
              </button>
            </div>

            <div className="mt-3 flex-1 space-y-2">
              {sortedFlags.length === 0 ? (
                <div className="flex h-full min-h-[112px] flex-col items-center justify-center rounded-lg border border-dashed border-slate-200 bg-slate-50/60 px-3 py-4 text-center">
                  <CheckCircle2 className="h-5 w-5 text-emerald-500" />
                  <p className="mt-1.5 text-xs font-medium text-slate-700">No flags raised</p>
                  <p className="text-[11px] text-slate-500">All automated risk checks are clear.</p>
                </div>
              ) : (
                sortedFlags.slice(0, 3).map((flag) => (
                  <button
                    key={flag.flag_id}
                    type="button"
                    onClick={() => onNavigateIntent({ tab: 'flags' })}
                    className={`block w-full rounded-lg border p-2.5 text-left transition-colors ${
                      flag.level === 'high'
                        ? 'border-rose-200/90 bg-rose-50/50 hover:bg-rose-50'
                        : flag.level === 'medium'
                          ? 'border-amber-200/90 bg-amber-50/50 hover:bg-amber-50'
                          : 'border-slate-200/80 bg-slate-50/50 hover:bg-slate-50'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`text-[10px] font-bold uppercase tracking-wide ${
                          flag.level === 'high'
                            ? 'text-rose-700'
                            : flag.level === 'medium'
                              ? 'text-amber-800'
                              : 'text-slate-600'
                        }`}
                      >
                        {flag.level}
                      </span>
                      {flag.needs_site_visit && (
                        <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[10px] font-semibold text-rose-700">
                          Site Visit
                        </span>
                      )}
                    </div>
                    <p className="mt-1 line-clamp-2 text-xs text-slate-800">{flag.text}</p>
                  </button>
                ))
              )}
            </div>
          </section>

          {/* Missing Items & Retakes Preview */}
          <section className="flex flex-col rounded-xl border border-slate-200/90 bg-white p-4 shadow-2xs">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 text-slate-400" />
                <h3 className="text-sm font-semibold text-slate-900">
                  Needs Attention ({attentionPoints.length})
                </h3>
              </div>
              <button
                type="button"
                onClick={() => onNavigateIntent({ tab: 'checklist' })}
                className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-900"
              >
                Checklist
                <ArrowRight className="h-3 w-3" />
              </button>
            </div>

            <div className="mt-3 flex-1 space-y-2">
              {attentionPoints.length === 0 ? (
                <div className="flex h-full min-h-[112px] flex-col items-center justify-center rounded-lg border border-dashed border-slate-200 bg-slate-50/60 px-3 py-4 text-center">
                  <CheckCircle2 className="h-5 w-5 text-emerald-500" />
                  <p className="mt-1.5 text-xs font-medium text-slate-700">
                    All checklist points verified
                  </p>
                  <p className="text-[11px] text-slate-500">
                    No missing items or pending photo retakes.
                  </p>
                </div>
              ) : (
                attentionPoints.slice(0, 4).map((pt) => (
                  <div
                    key={pt.point_id}
                    className="rounded-lg border border-slate-200/80 bg-slate-50/50 p-2.5 transition-colors hover:border-slate-300"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          onNavigateIntent({ tab: 'checklist', pointId: pt.point_id })
                        }
                        className="truncate text-xs font-semibold text-slate-900 hover:text-emerald-700"
                      >
                        {pt.title || pt.point_id}
                      </button>
                      <span
                        className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${
                          pt.verdict === 'conflict'
                            ? 'bg-rose-100 text-rose-700'
                            : pt.verdict === 'needs_more'
                              ? 'bg-amber-100 text-amber-800'
                              : 'bg-slate-200 text-slate-700'
                        }`}
                      >
                        {pt.verdict.replace(/_/g, ' ')}
                      </span>
                    </div>

                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
                      {pt.missing.length > 0 && (
                        <span>{pt.missing.length} missing</span>
                      )}
                      {pt.conflicts.length > 0 && (
                        <span className="text-rose-600">{pt.conflicts.length} conflict</span>
                      )}
                      {pt.retake.length > 0 && (
                        <button
                          type="button"
                          onClick={() =>
                            onNavigateIntent({
                              tab: 'photos',
                              photoFile: pt.retake[0]?.file,
                            })
                          }
                          className="inline-flex items-center gap-1 rounded bg-amber-50 px-1.5 py-0.5 font-medium text-amber-800 hover:bg-amber-100"
                        >
                          <Camera className="h-3 w-3" />
                          {pt.retake.length} retake
                        </button>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>
          </section>
        </div>
      </div>

      {/* Right Secondary Column */}
      <div className="space-y-5 xl:col-span-5">
        {/* Solar & Roof Intelligence Card */}
        <SolarPropertyCard metadata={audit.property_metadata} address={audit.address} />

        {/* Mini Location & Property Card */}
        <section className="rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <span className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-sky-200/80 bg-sky-50 text-sky-600">
                <MapPin className="h-4 w-4" />
              </span>
              <div>
                <h3 className="text-sm font-semibold text-slate-900">Property &amp; Location</h3>
                <p className="text-[11px] text-slate-500">
                  {geo.district
                    ? `${geo.district}, ${geo.city ?? ''}`
                    : geo.city ?? parsedAddress.city ?? 'Site coordinates'}
                </p>
              </div>
            </div>

            {onOpenOnMap && (
              <button
                type="button"
                onClick={() => onOpenOnMap(audit.audit_id)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 transition-colors hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900"
              >
                <MapPin className="h-3.5 w-3.5 text-emerald-600" />
                View on Map
              </button>
            )}
          </div>

          <div className="mt-3.5 rounded-lg border border-slate-200/80 bg-slate-50/70 p-3 text-xs">
            <p className="font-semibold text-slate-900">{parsedAddress.street}</p>
            {(parsedAddress.postalCode || parsedAddress.city) && (
              <p className="mt-0.5 text-slate-600">
                {[parsedAddress.postalCode, parsedAddress.city].filter(Boolean).join(' ')}
              </p>
            )}
            <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-slate-200/70 pt-2 font-mono text-[11px] text-slate-500 tabular-nums">
              <span>
                {geo.lat.toFixed(4)}° N, {geo.lng.toFixed(4)}° E
              </span>
              <span className="capitalize text-slate-400">
                {audit.mode === 'consultant' ? 'Consultant guided' : 'Homeowner self-serve'}
              </span>
            </div>
          </div>

          <div className="mt-3 grid grid-cols-2 gap-2 text-[11px] text-slate-500">
            <div className="rounded-lg bg-slate-50/70 px-2.5 py-1.5">
              <span className="block text-[10px] uppercase tracking-wide text-slate-400">
                Created
              </span>
              <span className="font-medium text-slate-700 tabular-nums">
                {formatDateShort(audit.created_at)}
              </span>
            </div>
            <div className="rounded-lg bg-slate-50/70 px-2.5 py-1.5">
              <span className="block text-[10px] uppercase tracking-wide text-slate-400">
                Last Updated
              </span>
              <span className="font-medium text-slate-700 tabular-nums">
                {formatRelativeTime(audit.updated_at)}
              </span>
            </div>
          </div>
        </section>

        {/* Installer Notes Editor */}
        <section className="rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <NotebookPen className="h-4 w-4 text-slate-400" />
              <h3 className="text-sm font-semibold text-slate-900">Installer Notes</h3>
            </div>
            {noteSaved && (
              <span className="inline-flex items-center gap-1 text-xs font-medium text-emerald-700">
                <Check className="h-3.5 w-3.5" />
                Saved
              </span>
            )}
          </div>
          <p className="mt-0.5 text-[11px] text-slate-500">
            Internal engineering notes, roof access caveats, or handover instructions.
          </p>

          <textarea
            value={noteDraft}
            onChange={(e) => setNoteDraft(e.target.value)}
            rows={4}
            placeholder="Add installer notes, electrical panel remarks, or site-visit prep instructions..."
            className="mt-3 w-full resize-y rounded-lg border border-slate-200 bg-slate-50/50 px-3 py-2 text-xs leading-relaxed text-slate-900 placeholder:text-slate-400 transition-colors focus:border-emerald-500 focus:bg-white focus:outline-none"
          />

          <div className="mt-2.5 flex items-center justify-between gap-2">
            <span className="text-[11px] text-slate-400">
              {noteDirty ? 'Unsaved changes' : 'Synced with audit record'}
            </span>
            <button
              type="button"
              disabled={!noteDirty || savingNote}
              onClick={() => void handleSaveNote()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40"
            >
              {savingNote ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Check className="h-3.5 w-3.5" />
              )}
              Save Note
            </button>
          </div>
        </section>
      </div>
    </div>
  )
}
