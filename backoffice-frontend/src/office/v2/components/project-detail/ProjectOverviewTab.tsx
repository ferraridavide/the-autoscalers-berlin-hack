import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Camera,
  Check,
  CheckCircle2,
  Flag as FlagIcon,
  Loader2,
  NotebookPen,
} from 'lucide-react'
import type { AuditDetail, PointCheck } from '../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../types'
import { ReadinessScoreCard } from './ReadinessScoreCard'
import { SolarPropertyCard } from './SolarPropertyCard'

export interface ProjectOverviewTabProps {
  audit: AuditDetail
  onUpdateNote: (note: string) => Promise<void>
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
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
}: ProjectOverviewTabProps) {
  const [noteDraft, setNoteDraft] = useState(audit.installer_note ?? '')
  const [savingNote, setSavingNote] = useState(false)
  const [noteSaved, setNoteSaved] = useState(false)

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
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
      {/* Install Readiness Scorecard */}
      <div className="lg:col-span-2">
        <ReadinessScoreCard
          audit={audit}
          onJumpToChecklist={() => onNavigateIntent({ tab: 'checklist' })}
          onJumpToPhotos={() => onNavigateIntent({ tab: 'photos' })}
          onJumpToFlags={() => onNavigateIntent({ tab: 'flags' })}
        />
      </div>

      {/* Solar & Roof Intelligence Card */}
      <SolarPropertyCard
        auditId={audit.audit_id}
        metadata={audit.property_metadata}
        address={audit.address}
      />

      {/* Critical & Active Flags Preview */}
      <section className="flex flex-col rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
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
          <section className="flex flex-col rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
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

          <textarea
            value={noteDraft}
            onChange={(e) => setNoteDraft(e.target.value)}
            rows={4}
            placeholder="Add installer notes, electrical panel remarks, or site-visit prep instructions..."
            className="mt-3 w-full resize-y rounded-lg border border-slate-200 bg-slate-50/50 px-3 py-2 text-xs leading-relaxed text-slate-900 placeholder:text-slate-400 transition-colors focus:border-emerald-500 focus:bg-white focus:outline-none"
          />

          <div className="mt-2.5 flex items-center justify-between gap-2">
            <span className="text-[11px] text-slate-400">
              {noteDirty ? 'Unsaved changes' : ''}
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
  )
}
