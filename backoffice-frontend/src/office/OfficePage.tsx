import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertCircle,
  AlertTriangle,
  Camera,
  Car,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  Code2,
  ExternalLink,
  MapPin,
  Mic,
  MinusCircle,
  PhoneCall,
  RefreshCw,
  RotateCcw,
  Search,
  User,
  XCircle,
} from 'lucide-react'
import { createPlatformClient } from '../api'
import type {
  AuditDetail,
  AuditStatus,
  AuditSummary,
  ChatAttachment,
  DecisionRequest,
  ItemStatus,
  PhotoCheck,
  PointCheck,
  PointVerdict,
} from '../api/contracts'
import { JsonModal } from './JsonModal'
import { formatObservationLabel } from './observationLabels'

type SidebarGroupKey = 'overdue' | AuditStatus

const DONE_STATUSES = new Set<AuditStatus>(['approved', 'call', 'visit'])

const SIDEBAR_GROUPS: Array<{ key: SidebarGroupKey; label: string }> = [
  { key: 'overdue', label: 'Overdue' },
  { key: 'submitted', label: 'Submitted' },
  { key: 'more_requested', label: 'More Requested' },
  { key: 'in_progress', label: 'In Progress' },
  { key: 'pending_contact', label: 'Pending Contact' },
  { key: 'call', label: 'Call' },
  { key: 'visit', label: 'Require Visit' },
  { key: 'approved', label: 'Approved' },
]

const AUDIT_STATUS_BADGE: Record<AuditStatus, string> = {
  pending_contact: 'bg-slate-100 text-slate-700',
  in_progress: 'bg-sky-100 text-sky-800',
  submitted: 'bg-amber-100 text-amber-800',
  more_requested: 'bg-orange-100 text-orange-800',
  approved: 'bg-emerald-100 text-emerald-800',
  call: 'bg-indigo-100 text-indigo-800',
  visit: 'bg-rose-100 text-rose-800',
}

const POINT_VERDICT_BADGE: Record<PointVerdict, string> = {
  complete: 'bg-emerald-100 text-emerald-800',
  needs_more: 'bg-amber-100 text-amber-800',
  conflict: 'bg-rose-100 text-rose-800',
  skipped: 'bg-slate-100 text-slate-600',
}

const ITEM_STATUS_DOT: Record<ItemStatus, string> = {
  complete: 'bg-emerald-500',
  needs_more: 'bg-amber-500',
  conflict: 'bg-rose-500',
  installer_todo: 'bg-rose-500',
  not_applicable: 'bg-slate-400',
  hidden: 'bg-slate-300',
}

function formatStatusLabel(status: string): string {
  if (status === 'needs_more') return 'requires data'
  if (status === 'visit') return 'require visit'
  return status.replace(/_/g, ' ')
}

function formatItemValue(value: unknown, displayValue?: string | null): string {
  if (displayValue) return displayValue
  if (value === null || value === undefined || value === '') return '—'
  if (Array.isArray(value)) return value.length > 0 ? value.join(', ') : '—'
  return String(value)
}

function resolveAuditDisplayStatus(status: AuditStatus, isOverdue: boolean): {
  label: string
  badgeClass: string
} {
  if (isOverdue && !DONE_STATUSES.has(status)) {
    return { label: 'overdue', badgeClass: 'bg-rose-100 text-rose-800' }
  }
  return { label: formatStatusLabel(status), badgeClass: AUDIT_STATUS_BADGE[status] }
}

function resolvePhotoSrc(
  file: string,
  attachmentsByKey: Map<string, ChatAttachment>
): string {
  const stem = file.replace(/\.[^/.]+$/, '')
  const matched = attachmentsByKey.get(file) ?? attachmentsByKey.get(stem)
  if (matched) return matched.thumbnail_url ?? matched.url
  if (
    file.startsWith('/') ||
    file.startsWith('http://') ||
    file.startsWith('https://') ||
    file.startsWith('data:')
  ) {
    return file
  }
  if (stem.startsWith('med_')) {
    return `/api/v1/media/${stem}`
  }
  return `/fixtures/${file}`
}

function ChecklistProgressRing({ completed, total }: { completed: number; total: number }) {
  const radius = 7
  const circumference = 2 * Math.PI * radius
  const ratio = total > 0 ? Math.min(1, Math.max(0, completed / total)) : 0
  const dashOffset = circumference * (1 - ratio)
  const strokeClass =
    ratio >= 1 ? 'text-emerald-600' : ratio > 0 ? 'text-sky-600' : 'text-slate-300'

  return (
    <span
      className="inline-flex shrink-0 items-center"
      title={`${completed}/${total} points complete`}
      aria-label={`${completed} of ${total} checklist points complete`}
    >
      <svg className="h-4 w-4 -rotate-90" viewBox="0 0 20 20" aria-hidden="true">
        <circle
          cx="10"
          cy="10"
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth="2.5"
          className="text-slate-200"
        />
        <circle
          cx="10"
          cy="10"
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={dashOffset}
          className={strokeClass}
        />
      </svg>
    </span>
  )
}

export function OfficePage() {
  const client = useMemo(() => createPlatformClient(), [])

  const [audits, setAudits] = useState<AuditSummary[]>([])
  const [loadingList, setLoadingList] = useState(true)
  const [openGroups, setOpenGroups] = useState<Record<SidebarGroupKey, boolean>>({
    overdue: true,
    submitted: true,
    more_requested: true,
    in_progress: true,
    pending_contact: true,
    call: true,
    visit: true,
    approved: true,
  })
  const [search, setSearch] = useState('')

  const [selectedAuditId, setSelectedAuditId] = useState<string | null>(null)
  const [selectedAudit, setSelectedAudit] = useState<AuditDetail | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [actionBusy, setActionBusy] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [toastMsg, setToastMsg] = useState<string | null>(null)
  const [jsonModalOpen, setJsonModalOpen] = useState(false)
  const [openPoints, setOpenPoints] = useState<Record<string, boolean>>({})

  useEffect(() => {
    setOpenPoints({})
  }, [selectedAuditId])

  useEffect(() => {
    if (!toastMsg) return
    const timer = window.setTimeout(() => setToastMsg(null), 3500)
    return () => window.clearTimeout(timer)
  }, [toastMsg])

  const loadAudits = useCallback(async () => {
    setLoadingList(true)
    setErrorMsg(null)
    try {
      const res = await client.listAudits({ status: 'all', sort: 'updated_desc' })
      setAudits(res.items)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to load site visits')
    } finally {
      setLoadingList(false)
    }
  }, [client])

  const loadAuditDetail = useCallback(
    async (auditId: string) => {
      setLoadingDetail(true)
      setErrorMsg(null)
      try {
        const detail = await client.getAudit(auditId)
        setSelectedAudit(detail)
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : 'Failed to load visit details')
      } finally {
        setLoadingDetail(false)
      }
    },
    [client]
  )

  useEffect(() => {
    void loadAudits()
  }, [loadAudits])

  useEffect(() => {
    if (!selectedAuditId) {
      setSelectedAudit(null)
      return
    }
    void loadAuditDetail(selectedAuditId)
  }, [selectedAuditId, loadAuditDetail])

  useEffect(() => {
    return client.subscribe(() => {
      void loadAudits()
      if (selectedAuditId) {
        void loadAuditDetail(selectedAuditId)
      }
    })
  }, [client, loadAudits, loadAuditDetail, selectedAuditId])

  const groupedAudits = useMemo(() => {
    const q = search.trim().toLowerCase()
    const buckets: Record<SidebarGroupKey, AuditSummary[]> = {
      overdue: [],
      submitted: [],
      more_requested: [],
      in_progress: [],
      pending_contact: [],
      call: [],
      visit: [],
      approved: [],
    }

    for (const a of audits) {
      if (q) {
        const matches =
          a.address.toLowerCase().includes(q) ||
          (a.homeowner_name ?? '').toLowerCase().includes(q) ||
          a.homeowner_phone.toLowerCase().includes(q)
        if (!matches) continue
      }
      const key: SidebarGroupKey =
        a.is_overdue && !DONE_STATUSES.has(a.status) ? 'overdue' : a.status
      buckets[key].push(a)
    }

    return SIDEBAR_GROUPS.map((g) => ({
      key: g.key,
      label: g.label,
      items: buckets[g.key],
    })).filter((g) => g.items.length > 0)
  }, [audits, search])

  const orderedPoints = useMemo<PointCheck[]>(() => {
    if (!selectedAudit) return []
    const { ordered_point_ids, points } = selectedAudit.checklist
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
  }, [selectedAudit])

  const attachmentsByCaption = useMemo(() => {
    const map = new Map<string, ChatAttachment>()
    if (!selectedAudit) return map
    for (const msg of selectedAudit.messages) {
      for (const att of msg.attachments) {
        if (att.kind !== 'image') continue
        map.set(att.media_id, att)
        if (att.caption) {
          map.set(att.caption, att)
        }
      }
    }
    return map
  }, [selectedAudit])

  async function handleDecision(choice: DecisionRequest['choice']) {
    if (!selectedAudit) return
    setActionBusy(true)
    setErrorMsg(null)
    try {
      const updated = await client.submitDecision(selectedAudit.audit_id, {
        by: 'Planner',
        choice,
      })
      setSelectedAudit(updated)
      const choiceLabels: Record<DecisionRequest['choice'], string> = {
        approve: 'Approved',
        call: 'Call requested',
        visit: 'Require visit',
      }
      setToastMsg(`Decision saved: ${choiceLabels[choice]}`)
      await loadAudits()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to submit decision')
    } finally {
      setActionBusy(false)
    }
  }

  async function handleRequestMore() {
    if (!selectedAudit) return
    const pointIds = orderedPoints
      .filter((p) => p.verdict !== 'complete')
      .map((p) => p.point_id)
    setActionBusy(true)
    setErrorMsg(null)
    try {
      const updated = await client.requestMore(selectedAudit.audit_id, {
        by: 'Planner',
        point_ids: pointIds.length > 0 ? pointIds : [orderedPoints[0]?.point_id ?? 'pv_meter_cabinet'],
        note: 'Please provide the missing or clearer details requested.',
      })
      setSelectedAudit(updated)
      setToastMsg('Requested more information from homeowner')
      await loadAudits()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to request more information')
    } finally {
      setActionBusy(false)
    }
  }

  async function handleRevertDecision(toastText: string) {
    if (!selectedAudit) return
    setActionBusy(true)
    setErrorMsg(null)
    try {
      const updated = await client.revertDecision(selectedAudit.audit_id)
      setSelectedAudit(updated)
      setToastMsg(toastText)
      await loadAudits()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to revert decision')
    } finally {
      setActionBusy(false)
    }
  }

  return (
    <div className="flex h-screen select-none flex-col bg-slate-50 text-slate-900">
      {/* Header */}
      <header className="flex shrink-0 items-center justify-between border-b border-slate-200 bg-white px-6 py-3.5">
        <div className="flex items-center gap-3">
          <h1 className="text-lg font-bold tracking-tight text-slate-900">Site Visit Dashboard</h1>
        </div>
        <button
          type="button"
          onClick={() => {
            void loadAudits()
            if (selectedAuditId) void loadAuditDetail(selectedAuditId)
          }}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loadingList ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </header>

      {/* Main Split View */}
      <div className="flex min-h-0 flex-1">
        {/* Sidebar */}
        <aside className="flex w-80 shrink-0 flex-col border-r border-slate-200 bg-white">
          <div className="border-b border-slate-200 p-3.5">
            <div className="relative">
              <Search className="pointer-events-none absolute top-2.5 left-2.5 h-4 w-4 text-slate-400" />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search address or homeowner..."
                className="w-full rounded-lg border border-slate-200 bg-slate-50 py-1.5 pr-3 pl-8 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:bg-white focus:outline-none"
              />
            </div>
          </div>

          <div className="flex-1 overflow-y-auto">
            {loadingList && audits.length === 0 ? (
              <p className="p-4 text-xs text-slate-500">Loading visits...</p>
            ) : groupedAudits.length === 0 ? (
              <p className="p-4 text-xs text-slate-400">No visits</p>
            ) : (
              groupedAudits.map((group) => {
                const isOpen = openGroups[group.key]
                return (
                  <div key={group.key} className="border-b border-slate-200">
                    <button
                      type="button"
                      onClick={() =>
                        setOpenGroups((prev) => ({ ...prev, [group.key]: !prev[group.key] }))
                      }
                      className="flex w-full items-center justify-between bg-slate-50 px-3.5 py-2 text-left text-xs font-semibold uppercase tracking-wide text-slate-600 hover:bg-slate-100"
                    >
                      <span>
                        {group.label} ({group.items.length})
                      </span>
                      {isOpen ? (
                        <ChevronDown className="h-3.5 w-3.5 text-slate-500" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 text-slate-500" />
                      )}
                    </button>

                    {isOpen && (
                      <div className="divide-y divide-slate-100">
                        {group.items.length === 0 ? (
                          <p className="px-3.5 py-3 text-xs text-slate-400">No visits</p>
                        ) : (
                          group.items.map((audit) => {
                            const isSelected = audit.audit_id === selectedAuditId
                            const flagCount =
                              audit.flags_summary.high +
                              audit.flags_summary.medium +
                              audit.flags_summary.low
                            const effectiveTotal = Math.max(
                              0,
                              audit.checklist_summary.total_points -
                                audit.checklist_summary.skipped_points
                            )
                            return (
                              <button
                                key={audit.audit_id}
                                type="button"
                                onClick={() => setSelectedAuditId(audit.audit_id)}
                                className={`w-full space-y-1.5 p-3.5 text-left transition-colors focus:outline-none ${
                                  isSelected ? 'bg-slate-200/80' : 'hover:bg-slate-50'
                                }`}
                              >
                                <p className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
                                  <MapPin className="h-3.5 w-3.5 shrink-0 text-slate-900" />
                                  <span className="truncate">{audit.address}</span>
                                </p>

                                <div className="flex items-center gap-1.5 text-xs text-slate-500">
                                  <span className="flex min-w-0 flex-1 items-center gap-1.5">
                                    <User className="h-3 w-3 shrink-0 text-slate-400" />
                                    <span className="truncate">
                                      {audit.homeowner_name || audit.homeowner_phone}
                                    </span>
                                  </span>
                                  {flagCount > 0 && (
                                    <span className="shrink-0 text-[11px] font-semibold text-rose-700">
                                      {flagCount} warnings
                                    </span>
                                  )}
                                  <span className="shrink-0 text-[11px] text-slate-600">
                                    {audit.checklist_summary.completed_points}/{effectiveTotal} done
                                  </span>
                                  <ChecklistProgressRing
                                    completed={audit.checklist_summary.completed_points}
                                    total={effectiveTotal}
                                  />
                                </div>
                              </button>
                            )
                          })
                        )}
                      </div>
                    )}
                  </div>
                )
              })
            )}
          </div>
        </aside>

        {/* Main Content */}
        <main className="flex min-w-0 flex-1 flex-col overflow-hidden">
          {errorMsg && (
            <div className="mx-6 mt-6 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
              {errorMsg}
            </div>
          )}

          {!selectedAuditId ? (
            <div className="flex h-full min-h-[320px] flex-col items-center justify-center p-8 text-center">
              <ClipboardList className="mb-3 h-10 w-10 text-slate-300" />
              <p className="text-sm font-medium text-slate-500">Select a visit to view data</p>
            </div>
          ) : loadingDetail && !selectedAudit ? (
            <div className="flex h-full min-h-[320px] items-center justify-center p-6 text-sm text-slate-500">
              Loading visit data...
            </div>
          ) : selectedAudit ? (
            <>
              {/* Site Visit Header */}
              <header className="shrink-0 border-b border-slate-200 bg-white px-6 py-3.5">
                <div className="mx-auto max-w-6xl space-y-2.5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2.5">
                        <h2 className="select-text text-lg font-bold text-slate-900">
                          {selectedAudit.address}
                        </h2>
                        {(() => {
                          const displayStatus = resolveAuditDisplayStatus(
                            selectedAudit.status,
                            selectedAudit.is_overdue
                          )
                          return (
                            <span
                              className={`rounded-full px-2.5 py-0.5 text-xs font-semibold uppercase ${displayStatus.badgeClass}`}
                            >
                              {displayStatus.label}
                            </span>
                          )
                        })()}
                        {selectedAudit.mismatch.score >= 1.5 && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-2.5 py-0.5 text-xs font-semibold text-rose-800">
                            <AlertCircle className="h-3.5 w-3.5" />
                            Requires attention
                          </span>
                        )}
                      </div>
                      <p className="text-sm text-slate-600">
                        {selectedAudit.homeowner_name || 'Homeowner'} ·{' '}
                        <span className="select-text">{selectedAudit.homeowner_phone}</span>
                      </p>
                    </div>

                    <div className="flex flex-wrap items-start gap-2">
                      {(() => {
                        const anyPointRequiresVisit = orderedPoints.some((p) =>
                          Object.values(p.items).some((it) => it.status === 'installer_todo')
                        )
                        return (
                          <>
                      <div className="flex flex-col items-center gap-0.5">
                        {selectedAudit.status === 'approved' ? (
                          <button
                            type="button"
                            disabled={actionBusy}
                            onClick={() => void handleRevertDecision('Approval reverted')}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800 hover:bg-emerald-100 disabled:opacity-50"
                          >
                            <RotateCcw className="h-3.5 w-3.5" /> Revert Approve
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={actionBusy}
                            onClick={() => void handleDecision('approve')}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                          >
                            <CheckCircle2 className="h-3.5 w-3.5" /> Approve
                          </button>
                        )}
                        {!anyPointRequiresVisit &&
                          selectedAudit.status !== 'approved' &&
                          selectedAudit.mismatch.suggestion === 'approve' &&
                          orderedPoints.some((p) => p.verdict !== 'skipped') &&
                          orderedPoints.every(
                            (p) => p.verdict === 'complete' || p.verdict === 'skipped'
                          ) && (
                            <span className="text-[10px] font-medium text-slate-500">Suggested</span>
                          )}
                      </div>
                      <div className="flex flex-col items-center gap-0.5">
                        <button
                          type="button"
                          disabled={actionBusy || selectedAudit.status === 'approved'}
                          onClick={() => void handleDecision('call')}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          <PhoneCall className="h-3.5 w-3.5" /> Call Client
                        </button>
                        {!anyPointRequiresVisit &&
                          selectedAudit.status !== 'approved' &&
                          selectedAudit.mismatch.suggestion === 'call' && (
                            <span className="text-[10px] font-medium text-slate-500">Suggested</span>
                          )}
                      </div>
                      <div className="flex flex-col items-center gap-0.5">
                        {selectedAudit.status === 'visit' ? (
                          <button
                            type="button"
                            disabled={actionBusy}
                            onClick={() => void handleRevertDecision('Require visit cancelled')}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-800 hover:bg-rose-100 disabled:opacity-50"
                          >
                            <RotateCcw className="h-3.5 w-3.5" /> Cancel Require Visit
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={actionBusy || selectedAudit.status === 'approved'}
                            onClick={() => void handleDecision('visit')}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <Car className="h-3.5 w-3.5" /> Require Visit
                          </button>
                        )}
                        {selectedAudit.status !== 'approved' &&
                          selectedAudit.status !== 'visit' &&
                          (anyPointRequiresVisit ||
                            selectedAudit.mismatch.suggestion === 'visit') && (
                            <span className="text-[10px] font-medium text-slate-500">Suggested</span>
                          )}
                      </div>
                      <div className="flex flex-col items-center gap-0.5">
                        <button
                          type="button"
                          disabled={actionBusy || selectedAudit.status === 'approved'}
                          onClick={() => void handleRequestMore()}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                        >
                          <RotateCcw className="h-3.5 w-3.5" /> Request More Info
                        </button>
                        {!anyPointRequiresVisit &&
                          selectedAudit.status !== 'approved' &&
                          (orderedPoints.some((p) => p.verdict === 'needs_more') ||
                            !orderedPoints.some((p) => p.verdict !== 'skipped') ||
                            orderedPoints.some(
                              (p) => p.verdict !== 'complete' && p.verdict !== 'skipped'
                            )) && (
                            <span className="text-[10px] font-medium text-slate-500">Suggested</span>
                          )}
                      </div>
                          </>
                        )
                      })()}
                    </div>
                  </div>

                  {selectedAudit.mismatch.reasons.length > 0 && (
                    <details className="group">
                      <summary className="inline-flex cursor-pointer list-none items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-700">
                        <ChevronRight className="h-3.5 w-3.5 transition-transform group-open:rotate-90" />
                        Issues found ({selectedAudit.mismatch.reasons.length})
                      </summary>
                      <ul className="mt-1.5 space-y-1 text-xs text-slate-600">
                        {selectedAudit.mismatch.reasons.map((r, idx) => (
                          <li key={idx}>• {r.text}</li>
                        ))}
                      </ul>
                    </details>
                  )}

                  {selectedAudit.installer_note && (
                    <p className="rounded-lg bg-slate-50 px-2.5 py-1.5 text-xs text-slate-700">
                      Note: {selectedAudit.installer_note}
                    </p>
                  )}
                </div>
              </header>

              <div className="flex-1 overflow-y-auto">
                <div className="mx-auto max-w-6xl space-y-6 p-6">

              {/* Warnings */}
              <section className="space-y-2.5">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 text-slate-500" />
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Warnings ({selectedAudit.flags.length})
                  </h3>
                </div>
                {selectedAudit.flags.length === 0 ? (
                  <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs text-slate-500">
                    No warnings raised for this visit.
                  </div>
                ) : (
                  <div className="space-y-1.5">
                    {selectedAudit.flags.map((flag) => (
                      <div
                        key={flag.flag_id}
                        className={`space-y-1 rounded-xl border px-3.5 py-2.5 text-sm ${
                          flag.level === 'high'
                            ? 'border-rose-200 bg-rose-50'
                            : flag.level === 'medium'
                              ? 'border-amber-200 bg-amber-50'
                              : 'border-slate-200 bg-white'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2 text-xs font-semibold uppercase">
                          <span
                            className={
                              flag.level === 'high'
                                ? 'text-rose-700'
                                : flag.level === 'medium'
                                  ? 'text-amber-700'
                                  : 'text-slate-600'
                            }
                          >
                            {flag.level}
                            {flag.needs_site_visit ? ' · Site visit required' : ''}
                          </span>
                          {flag.guidance_url && (
                            <a
                              href={flag.guidance_url}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 normal-case text-slate-700 hover:underline"
                            >
                              Guidance <ExternalLink className="h-3 w-3" />
                            </a>
                          )}
                        </div>
                        <p className="text-sm text-slate-900">{flag.text}</p>
                        {flag.item_ids.length > 0 && (
                          <p className="font-mono text-[11px] text-slate-500">
                            Items: {flag.item_ids.join(', ')}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </section>

              {/* Checklist */}
              <section className="space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <ClipboardList className="h-4 w-4 text-slate-500" />
                    <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                      Checklist ({orderedPoints.length})
                    </h3>
                  </div>
                  {orderedPoints.length > 0 && (() => {
                    const allOpen = orderedPoints.every((p) => openPoints[p.point_id])
                    return (
                      <button
                        type="button"
                        onClick={() => {
                          const next: Record<string, boolean> = {}
                          for (const p of orderedPoints) next[p.point_id] = !allOpen
                          setOpenPoints(next)
                        }}
                        className="text-xs font-medium text-slate-600 hover:text-slate-900"
                      >
                        {allOpen ? 'Fold all' : 'Unfold all'}
                      </button>
                    )
                  })()}
                </div>

                {orderedPoints.length === 0 ? (
                  <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs text-slate-500">
                    No checklist items recorded yet.
                  </div>
                ) : (
                  <div className="divide-y divide-slate-200 overflow-hidden rounded-xl border border-slate-200 bg-white">
                    {orderedPoints.map((point) => {
                      const items = Object.values(point.items)
                      const isPointOpen = Boolean(openPoints[point.point_id])
                      const hasRequiresVisit = items.some((it) => it.status === 'installer_todo')
                      return (
                        <div key={point.point_id} className="bg-white">
                          <button
                            type="button"
                            onClick={() =>
                              setOpenPoints((prev) => ({
                                ...prev,
                                [point.point_id]: !prev[point.point_id],
                              }))
                            }
                            aria-expanded={isPointOpen}
                            className={`flex w-full flex-wrap items-center justify-between gap-2 bg-slate-50/70 px-4 py-2.5 text-left hover:bg-slate-100/70 ${
                              isPointOpen ? 'border-b border-slate-100' : ''
                            }`}
                          >
                            <div className="flex items-center gap-2">
                              <ChevronRight
                                className={`h-4 w-4 text-slate-400 transition-transform ${
                                  isPointOpen ? 'rotate-90' : ''
                                }`}
                              />
                              <span className="text-sm font-bold text-slate-900">
                                {point.title || point.point_id}
                              </span>
                            </div>
                            {hasRequiresVisit ? (
                              <span
                                title="requires visit"
                                aria-label="requires visit"
                                className="inline-flex items-center justify-center rounded-full bg-rose-100 p-1 text-rose-800"
                              >
                                <XCircle className="h-3.5 w-3.5" />
                              </span>
                            ) : (
                              <span
                                title={formatStatusLabel(point.verdict)}
                                aria-label={formatStatusLabel(point.verdict)}
                                className={`inline-flex items-center justify-center rounded-full p-1 ${POINT_VERDICT_BADGE[point.verdict]}`}
                              >
                                {point.verdict === 'complete' ? (
                                  <CheckCircle2 className="h-3.5 w-3.5" />
                                ) : point.verdict === 'skipped' ? (
                                  <MinusCircle className="h-3.5 w-3.5" />
                                ) : (
                                  <AlertCircle className="h-3.5 w-3.5" />
                                )}
                              </span>
                            )}
                          </button>

                          {isPointOpen && (
                            <>

                          {point.conflicts.length > 0 && (
                            <div className="border-b border-rose-100 bg-rose-50 px-4 py-2 text-xs text-rose-800">
                              {point.conflicts.join(' · ')}
                            </div>
                          )}

                          <div className="divide-y divide-slate-100">
                            {(() => {
                              const matchedChecks = new Map<string, PhotoCheck>(
                                point.photo_checks.map((pc) => [pc.file, pc])
                              )
                              const assignedPhotos = new Set<string>()
                              const itemPhotoLists = items.map((item) => {
                                const valueFiles = Array.isArray(item.value)
                                  ? item.value.filter(
                                      (v): v is string =>
                                        typeof v === 'string' && /\.(jpe?g|png|webp|gif|svg)$/i.test(v)
                                    )
                                  : []
                                const evFiles = item.evidence
                                  .filter((ev) => ev.type === 'photo' && ev.file)
                                  .map((ev) => ev.file as string)
                                return { item, valueFiles, candidates: Array.from(new Set([...valueFiles, ...evFiles])) }
                              })

                              // Prefer items whose value directly holds the photo files
                              for (const entry of itemPhotoLists) {
                                for (const f of entry.valueFiles) assignedPhotos.add(f)
                              }

                              const claimedByOtherItem = new Set<string>()
                              return itemPhotoLists.map(({ item, valueFiles, candidates }) => {
                                const photoFiles = candidates.filter((file) => {
                                  if (valueFiles.includes(file)) {
                                    if (claimedByOtherItem.has(file)) return false
                                    claimedByOtherItem.add(file)
                                    return true
                                  }
                                  if (assignedPhotos.has(file) || claimedByOtherItem.has(file)) return false
                                  claimedByOtherItem.add(file)
                                  return true
                                })

                                const isPhotoOnlyValue =
                                  valueFiles.length > 0 &&
                                  Array.isArray(item.value) &&
                                  valueFiles.length === item.value.length

                                const visibleEvidence = item.evidence.filter(
                                  (ev) => Boolean(ev.quote) || ev.type !== 'photo'
                                )

                                return (
                                  <div key={item.item_id} className="space-y-2 px-4 py-3">
                                    <div className="flex items-center gap-2">
                                      <span
                                        className={`inline-block h-2.5 w-2.5 shrink-0 rounded-full ${ITEM_STATUS_DOT[item.status]}`}
                                        title={formatStatusLabel(item.status)}
                                        aria-label={formatStatusLabel(item.status)}
                                      />
                                      <span className="text-sm font-semibold text-slate-900">
                                        {item.title}
                                      </span>
                                    </div>

                                    {!isPhotoOnlyValue && (
                                      <p className="text-sm text-slate-700">
                                        {formatItemValue(item.value, item.display_value)}
                                      </p>
                                    )}

                                    {photoFiles.length > 0 && (
                                      <div className="grid grid-cols-1 gap-3 pt-1 sm:grid-cols-2 lg:grid-cols-3">
                                        {photoFiles.map((file) => (
                                          <div
                                            key={file}
                                            className="aspect-video overflow-hidden rounded-xl border border-slate-200 bg-slate-100"
                                          >
                                            <img
                                              src={resolvePhotoSrc(file, attachmentsByCaption)}
                                              alt={item.title}
                                              className="h-full w-full object-cover"
                                              onError={(e) => {
                                                e.currentTarget.style.display = 'none'
                                              }}
                                            />
                                          </div>
                                        ))}
                                      </div>
                                    )}

                                    {(() => {
                                      const photoWarnings: string[] = []
                                      const factPills: Array<{ id: string; keyLabel: string; valueLabel: string }> = []
                                      const seenFacts = new Set<string>()
                                      for (const file of photoFiles) {
                                        const pc = matchedChecks.get(file)
                                        if (!pc) continue
                                        if (pc.what_is_wrong && !photoWarnings.includes(pc.what_is_wrong)) {
                                          photoWarnings.push(pc.what_is_wrong)
                                        }
                                        for (const obs of pc.observations) {
                                          const formatted = formatObservationLabel(obs)
                                          if (!formatted) continue
                                          const factKey = `${formatted.keyLabel}:${formatted.valueLabel}`
                                          if (seenFacts.has(factKey)) continue
                                          seenFacts.add(factKey)
                                          factPills.push({ id: factKey, ...formatted })
                                        }
                                      }
                                      if (photoWarnings.length === 0 && factPills.length === 0) return null
                                      return (
                                        <div className="space-y-1.5 pt-0.5">
                                          {photoWarnings.map((warning) => (
                                            <p key={warning} className="text-xs text-amber-800">
                                              {warning}
                                            </p>
                                          ))}
                                          {factPills.length > 0 && (
                                            <div className="flex flex-wrap gap-1.5">
                                              {factPills.map((fact) => (
                                                <span
                                                  key={fact.id}
                                                  className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs text-slate-700"
                                                >
                                                  <span className="font-medium text-slate-500">
                                                    {fact.keyLabel}:
                                                  </span>
                                                  <span>{fact.valueLabel}</span>
                                                </span>
                                              ))}
                                            </div>
                                          )}
                                        </div>
                                      )
                                    })()}

                                    {item.note && (
                                      <p className="rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-900">
                                        {item.note}
                                      </p>
                                    )}

                                    {visibleEvidence.length > 0 && (
                                      <details className="group pt-1">
                                        <summary className="inline-flex cursor-pointer list-none items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-700">
                                          <ChevronRight className="h-3.5 w-3.5 transition-transform group-open:rotate-90" />
                                          Proofs ({visibleEvidence.length})
                                        </summary>
                                        <div className="mt-2 flex flex-wrap gap-2">
                                          {visibleEvidence.map((ev, idx) => (
                                            <span
                                              key={idx}
                                              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-700"
                                            >
                                              {ev.type === 'voice' ? (
                                                <Mic className="h-3 w-3 text-slate-500" />
                                              ) : (
                                                <Camera className="h-3 w-3 text-slate-500" />
                                              )}
                                              <span className="font-semibold text-slate-500">
                                                {ev.type === 'voice'
                                                  ? 'User input'
                                                  : ev.type === 'photo'
                                                    ? 'Photo'
                                                    : formatStatusLabel(ev.type)}
                                              </span>
                                              {ev.quote && <span className="italic">“{ev.quote}”</span>}
                                            </span>
                                          ))}
                                        </div>
                                      </details>
                                    )}
                                  </div>
                                )
                              })
                            })()}
                          </div>
                            </>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}
              </section>

              {/* Property & Roof Intelligence (if available) */}
              {selectedAudit.property_metadata?.roof && (
                <section className="rounded-2xl border border-slate-200 bg-white p-4 text-xs text-slate-600">
                  <p className="mb-1.5 font-semibold uppercase tracking-wide text-slate-500">
                    Property &amp; Roof Intelligence
                  </p>
                  <div className="flex flex-wrap gap-4">
                    {selectedAudit.property_metadata.roof.true_roof_area_m2 != null && (
                      <span>
                        Roof area: <strong>{selectedAudit.property_metadata.roof.true_roof_area_m2} m²</strong>
                      </span>
                    )}
                    {selectedAudit.property_metadata.roof.roof_pitch_deg != null && (
                      <span>
                        Pitch: <strong>{selectedAudit.property_metadata.roof.roof_pitch_deg}°</strong>
                      </span>
                    )}
                    {selectedAudit.property_metadata.roof.estimated_pv_capacity_kwp != null && (
                      <span>
                        Est. PV:{' '}
                        <strong>
                          {selectedAudit.property_metadata.roof.estimated_pv_capacity_kwp} kWp
                        </strong>
                      </span>
                    )}
                  </div>
                </section>
              )}

              {/* Bottom View JSON button */}
              <div className="flex justify-end pt-2">
                <button
                  type="button"
                  onClick={() => setJsonModalOpen(true)}
                  className="inline-flex items-center gap-2 rounded-xl bg-slate-900 px-4 py-2.5 text-xs font-semibold text-white hover:bg-slate-800"
                >
                  <Code2 className="h-4 w-4" />
                  View JSON
                </button>
              </div>
                </div>
              </div>
            </>
          ) : null}
        </main>
      </div>

      {/* Footer */}
      <footer className="flex shrink-0 items-center justify-between border-t border-slate-200 bg-white px-6 py-2.5 text-xs text-slate-500">
        <span>Site Visit Dashboard</span>
        <div className="flex items-center gap-4">
          <Link to="/office/3d" className="font-medium text-slate-600 hover:text-slate-900">
            3D View
          </Link>
          <Link to="/office/eval" className="font-medium text-slate-600 hover:text-slate-900">
            Eval Tab
          </Link>
          <Link
            to="/home/demo-token-becker"
            className="font-medium text-slate-600 hover:text-slate-900"
          >
            Homeowner App
          </Link>
        </div>
      </footer>

      {toastMsg && (
        <div
          role="status"
          className="fixed right-6 bottom-14 z-50 flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-semibold text-emerald-900 shadow-lg"
        >
          <CheckCircle2 className="h-4 w-4 text-emerald-600" />
          <span>{toastMsg}</span>
        </div>
      )}

      {jsonModalOpen && selectedAudit && (
        <JsonModal audit={selectedAudit} onClose={() => setJsonModalOpen(false)} />
      )}
    </div>
  )
}
