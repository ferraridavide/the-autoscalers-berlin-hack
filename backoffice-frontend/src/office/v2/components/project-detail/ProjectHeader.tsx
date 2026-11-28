import { useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  Bell,
  Bot,
  CalendarClock,
  Car,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Code2,
  Link2,
  Loader2,
  Pause,
  Phone,
  PhoneCall,
  Play,
  RotateCcw,
  Send,
  User,
} from 'lucide-react'
import type { AuditDetail } from '../../../../api/contracts'
import {
  formatDateShort,
  formatDeadlineCountdown,
  formatRelativeTime,
  getAgentStateMeta,
  getStatusMeta,
  isAuditClosed,
} from '../../utils/formatters'

export interface ProjectHeaderProps {
  audit: AuditDetail
  hasPrev?: boolean
  hasNext?: boolean
  projectPositionLabel?: string
  onBackToProjects: () => void
  onPrevProject?: () => void
  onNextProject?: () => void
  onSubmitDecision: (choice: 'approve' | 'call' | 'visit', note?: string) => Promise<void>
  onRevertDecision: () => Promise<void>
  onRequestMore: (pointIds: string[], note?: string) => Promise<void>
  onToggleAgentPause: (paused: boolean) => Promise<void>
  onUpdateDeadline: (deadlineAt: string) => Promise<void>
  onNudgeHomeowner: (customText?: string) => Promise<void>
  onOpenJsonModal: () => void
}

const NUDGE_TEMPLATES = [
  {
    label: 'Friendly reminder',
    text: 'Hi! Quick reminder to complete the remaining site-check items before the deadline so we can finalize your solar plan.',
  },
  {
    label: 'Photo retake needed',
    text: 'Hi! Could you please retake the flagged photo with better lighting so our engineering team can verify it?',
  },
]

function toDatetimeLocalValue(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(
    d.getHours()
  )}:${pad(d.getMinutes())}`
}

function getDeadlineChipClass(urgency: 'overdue' | 'critical' | 'soon' | 'normal'): string {
  switch (urgency) {
    case 'overdue':
      return 'border-rose-200 bg-rose-50 text-rose-700 hover:bg-rose-100/80'
    case 'critical':
      return 'border-amber-200 bg-amber-50 text-amber-800 hover:bg-amber-100/80'
    case 'soon':
      return 'border-orange-200 bg-orange-50 text-orange-800 hover:bg-orange-100/80'
    default:
      return 'border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100'
  }
}

export function ProjectHeader({
  audit,
  hasPrev = false,
  hasNext = false,
  projectPositionLabel,
  onBackToProjects,
  onPrevProject,
  onNextProject,
  onSubmitDecision,
  onRevertDecision,
  onRequestMore,
  onToggleAgentPause,
  onUpdateDeadline,
  onNudgeHomeowner,
  onOpenJsonModal,
}: ProjectHeaderProps) {
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [copiedLink, setCopiedLink] = useState(false)

  // Popover states
  const [deadlineOpen, setDeadlineOpen] = useState(false)
  const [customDeadline, setCustomDeadline] = useState(() =>
    toDatetimeLocalValue(audit.deadline_at)
  )
  const [nudgeOpen, setNudgeOpen] = useState(false)
  const [nudgeText, setNudgeText] = useState('')
  const [nudgeSent, setNudgeSent] = useState(false)

  const deadlinePopoverRef = useRef<HTMLDivElement | null>(null)
  const nudgePopoverRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    setCustomDeadline(toDatetimeLocalValue(audit.deadline_at))
  }, [audit.audit_id, audit.deadline_at])

  useEffect(() => {
    function handleOutsideClick(e: MouseEvent) {
      if (
        deadlineOpen &&
        deadlinePopoverRef.current &&
        !deadlinePopoverRef.current.contains(e.target as Node)
      ) {
        setDeadlineOpen(false)
      }
      if (
        nudgeOpen &&
        nudgePopoverRef.current &&
        !nudgePopoverRef.current.contains(e.target as Node)
      ) {
        setNudgeOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutsideClick)
    return () => document.removeEventListener('mousedown', handleOutsideClick)
  }, [deadlineOpen, nudgeOpen])

  const statusMeta = getStatusMeta(audit.status, audit.is_overdue)
  const agentMeta = getAgentStateMeta(audit.session.agent.state)
  const deadline = formatDeadlineCountdown(audit.deadline_at, audit.is_overdue)

  const isPaused = audit.session.agent.state === 'paused'
  const isApproved = audit.status === 'approved'
  const isClosed = isAuditClosed(audit.status)
  const allPointsComplete =
    audit.checklist.total_points > 0 &&
    audit.checklist.completed_points >= audit.checklist.total_points

  // Preserved business rule: ONLY suggest Approve when all checklist points are complete
  const suggestApprove =
    !isApproved && audit.mismatch.suggestion === 'approve' && allPointsComplete
  const suggestCall = !isClosed && audit.mismatch.suggestion === 'call'
  const suggestVisit = !isClosed && audit.mismatch.suggestion === 'visit'
  const suggestRequestMore = !isApproved && !allPointsComplete

  const runAction = async (key: string, fn: () => Promise<void>) => {
    if (busyAction) return
    setBusyAction(key)
    try {
      await fn()
    } finally {
      setBusyAction(null)
    }
  }

  const handleRequestMoreIncomplete = async () => {
    const orderedIds = audit.checklist.ordered_point_ids
    const incomplete = orderedIds.filter(
      (id) => audit.checklist.points[id] && audit.checklist.points[id].verdict !== 'complete'
    )
    const fallbackId =
      incomplete[0] ?? orderedIds[0] ?? Object.keys(audit.checklist.points)[0] ?? 'pv_meter_cabinet'
    await runAction('request_more', () =>
      onRequestMore(
        incomplete.length > 0 ? incomplete : [fallbackId],
        'Please provide the missing or clearer details requested.'
      )
    )
  }

  const handleExtendDeadline = async (hoursToAdd: number) => {
    const baseMs = Math.max(Date.now(), Date.parse(audit.deadline_at) || Date.now())
    const nextIso = new Date(baseMs + hoursToAdd * 3_600_000).toISOString()
    await runAction('deadline', async () => {
      await onUpdateDeadline(nextIso)
      setDeadlineOpen(false)
    })
  }

  const handleSaveCustomDeadline = async () => {
    if (!customDeadline) return
    const parsed = new Date(customDeadline)
    if (Number.isNaN(parsed.getTime())) return
    await runAction('deadline', async () => {
      await onUpdateDeadline(parsed.toISOString())
      setDeadlineOpen(false)
    })
  }

  const handleCopyHomeownerLink = async () => {
    const origin = typeof window !== 'undefined' ? window.location.origin : ''
    const url = `${origin}/home/${encodeURIComponent(audit.audit_id)}`
    try {
      await navigator.clipboard.writeText(url)
      setCopiedLink(true)
      window.setTimeout(() => setCopiedLink(false), 1800)
    } catch {
      // Clipboard permission unavailable
    }
  }

  const handleSendNudge = async (text?: string) => {
    const cleaned = text?.trim() || undefined
    await runAction('nudge', async () => {
      await onNudgeHomeowner(cleaned)
      setNudgeText('')
      setNudgeOpen(false)
      setNudgeSent(true)
      window.setTimeout(() => setNudgeSent(false), 2000)
    })
  }

  return (
    <header className="sticky top-0 z-20 border-b border-slate-200/90 bg-white/95 backdrop-blur-md">
      <div className="mx-auto max-w-[1440px] px-5 py-3">
        {/* Top Row: Breadcrumb, Prev/Next, Live Presence, Agent Toggle & Utility Icons */}
        <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5">
          {/* Left: Back + Prev/Next */}
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onBackToProjects}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 transition-colors hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900"
            >
              <ArrowLeft className="h-3.5 w-3.5 text-slate-500" />
              <span>Projects</span>
            </button>

            {(onPrevProject || onNextProject) && (
              <div className="flex items-center gap-0.5 rounded-lg border border-slate-200 bg-slate-50/70 p-0.5">
                <button
                  type="button"
                  disabled={!hasPrev || !onPrevProject}
                  onClick={onPrevProject}
                  title="Previous project (K)"
                  aria-label="Previous project"
                  className="inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-xs text-slate-600 transition-colors hover:bg-white hover:text-slate-900 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                  <kbd className="hidden rounded border border-slate-200 bg-white px-1 font-mono text-[10px] text-slate-400 sm:inline">
                    K
                  </kbd>
                </button>
                {projectPositionLabel && (
                  <span className="px-1.5 font-mono text-[11px] text-slate-500 tabular-nums">
                    {projectPositionLabel}
                  </span>
                )}
                <button
                  type="button"
                  disabled={!hasNext || !onNextProject}
                  onClick={onNextProject}
                  title="Next project (J)"
                  aria-label="Next project"
                  className="inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-xs text-slate-600 transition-colors hover:bg-white hover:text-slate-900 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <kbd className="hidden rounded border border-slate-200 bg-white px-1 font-mono text-[10px] text-slate-400 sm:inline">
                    J
                  </kbd>
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            <span className="hidden font-mono text-[11px] text-slate-400 md:inline">
              {audit.audit_id}
            </span>
          </div>

          {/* Right: Presence, AI Agent Pause/Resume, Utility Icons */}
          <div className="flex flex-wrap items-center gap-1.5">
            {/* Homeowner Live Presence */}
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium ring-1 ring-inset ${
                audit.session.connection.homeowner_online
                  ? 'bg-emerald-50 text-emerald-700 ring-emerald-600/20'
                  : 'bg-slate-50 text-slate-600 ring-slate-200'
              }`}
              title={
                audit.session.connection.homeowner_online
                  ? 'Homeowner is currently connected'
                  : audit.session.connection.last_seen_at
                    ? `Last seen ${formatDateShort(audit.session.connection.last_seen_at)}`
                    : 'Homeowner offline'
              }
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  audit.session.connection.homeowner_online
                    ? 'animate-pulse bg-emerald-500'
                    : 'bg-slate-300'
                }`}
              />
              {audit.session.connection.homeowner_online
                ? 'Online'
                : audit.session.connection.last_seen_at
                  ? `Seen ${formatRelativeTime(audit.session.connection.last_seen_at)}`
                  : 'Offline'}
            </span>

            {/* AI Agent State + Pause/Resume Toggle */}
            <div className="inline-flex items-center overflow-hidden rounded-lg border border-slate-200 bg-white">
              <span
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px] font-medium ${agentMeta.badgeClass} ring-0`}
              >
                <Bot className="h-3 w-3 shrink-0" />
                <span
                  className={`h-1.5 w-1.5 rounded-full ${agentMeta.dotClass} ${
                    agentMeta.pulse ? 'animate-pulse' : ''
                  }`}
                />
                <span className="hidden sm:inline">{agentMeta.label}</span>
              </span>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => void runAction('agent_pause', () => onToggleAgentPause(!isPaused))}
                className={`inline-flex items-center gap-1 border-l border-slate-200 px-2 py-1 text-[11px] font-semibold transition-colors disabled:opacity-50 ${
                  isPaused
                    ? 'bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                    : 'bg-white text-slate-700 hover:bg-slate-50'
                }`}
                title={isPaused ? 'Resume automated AI agent' : 'Pause AI agent for manual takeover'}
              >
                {busyAction === 'agent_pause' ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : isPaused ? (
                  <Play className="h-3 w-3" />
                ) : (
                  <Pause className="h-3 w-3" />
                )}
                <span>{isPaused ? 'Resume' : 'Pause'}</span>
              </button>
            </div>

            {/* Utility Icon: Copy Homeowner Link */}
            <button
              type="button"
              onClick={() => void handleCopyHomeownerLink()}
              title="Copy homeowner check link"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 transition-colors hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900"
            >
              {copiedLink ? (
                <>
                  <Check className="h-3.5 w-3.5 text-emerald-600" />
                  <span className="hidden text-emerald-700 lg:inline">Copied</span>
                </>
              ) : (
                <>
                  <Link2 className="h-3.5 w-3.5" />
                  <span className="hidden lg:inline">Copy Link</span>
                </>
              )}
            </button>

            {/* Utility Icon: Nudge Homeowner Popover */}
            <div className="relative" ref={nudgePopoverRef}>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => setNudgeOpen((prev) => !prev)}
                title="Send reminder nudge to homeowner"
                className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors ${
                  nudgeSent
                    ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                    : 'border-slate-200 bg-white text-slate-600 hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900'
                }`}
              >
                {nudgeSent ? (
                  <Check className="h-3.5 w-3.5 text-emerald-600" />
                ) : (
                  <Bell className="h-3.5 w-3.5" />
                )}
                <span className="hidden lg:inline">{nudgeSent ? 'Nudged' : 'Nudge'}</span>
              </button>

              {nudgeOpen && (
                <div className="absolute right-0 mt-1.5 w-80 rounded-xl border border-slate-200 bg-white p-3.5 shadow-xl z-30">
                  <div className="flex items-center justify-between">
                    <p className="text-xs font-semibold text-slate-900">Nudge Homeowner</p>
                    <span className="text-[10px] text-slate-400">Instant notification</span>
                  </div>
                  <div className="mt-2 space-y-1.5">
                    {NUDGE_TEMPLATES.map((tpl) => (
                      <button
                        key={tpl.label}
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => void handleSendNudge(tpl.text)}
                        className="block w-full rounded-lg border border-slate-200/80 bg-slate-50/70 px-2.5 py-2 text-left transition-colors hover:border-emerald-300 hover:bg-emerald-50/60"
                      >
                        <span className="block text-[11px] font-semibold text-slate-800">
                          {tpl.label}
                        </span>
                        <span className="mt-0.5 block line-clamp-2 text-[11px] text-slate-500">
                          {tpl.text}
                        </span>
                      </button>
                    ))}
                  </div>
                  <div className="mt-2.5 flex items-center gap-1.5">
                    <input
                      type="text"
                      value={nudgeText}
                      onChange={(e) => setNudgeText(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault()
                          void handleSendNudge(nudgeText)
                        }
                      }}
                      placeholder="Custom reminder message..."
                      className="min-w-0 flex-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none"
                    />
                    <button
                      type="button"
                      disabled={busyAction !== null}
                      onClick={() => void handleSendNudge(nudgeText)}
                      className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                    >
                      {busyAction === 'nudge' ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Send className="h-3 w-3" />
                      )}
                      Send
                    </button>
                  </div>
                </div>
              )}
            </div>

            {/* Utility Icon: Inspect Raw JSON */}
            <button
              type="button"
              onClick={onOpenJsonModal}
              title="Inspect Raw Context & Audit JSON"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 transition-colors hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900"
            >
              <Code2 className="h-3.5 w-3.5" />
              <span className="hidden lg:inline">JSON</span>
            </button>
          </div>
        </div>

        {/* Bottom Row: Property Identity + SLA Deadline Chip + Decision Action Bar */}
        <div className="flex flex-wrap items-start justify-between gap-3 pt-0.5">
          {/* Left: Address, Status, Homeowner & SLA Chip */}
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="truncate text-lg font-semibold tracking-tight text-slate-900">
                {audit.address}
              </h1>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${statusMeta.badgeClass}`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${statusMeta.dotClass}`} />
                {statusMeta.label}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600">
              <span className="inline-flex items-center gap-1 font-medium text-slate-700">
                <User className="h-3.5 w-3.5 text-slate-400" />
                {audit.homeowner_name || 'Homeowner'}
              </span>
              <span className="inline-flex items-center gap-1 font-mono text-[11px] text-slate-500">
                <Phone className="h-3 w-3 text-slate-400" />
                {audit.homeowner_phone}
              </span>

              {/* SLA Deadline Chip + Quick-Extend Popover */}
              <div className="relative" ref={deadlinePopoverRef}>
                <button
                  type="button"
                  onClick={() => setDeadlineOpen((prev) => !prev)}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tabular-nums transition-colors ${getDeadlineChipClass(
                    deadline.urgency
                  )}`}
                  title={`Deadline: ${formatDateShort(audit.deadline_at)} · Click to adjust`}
                >
                  <CalendarClock className="h-3 w-3 shrink-0" />
                  <span>{deadline.label}</span>
                </button>

                {deadlineOpen && (
                  <div className="absolute left-0 mt-1.5 w-72 rounded-xl border border-slate-200 bg-white p-3.5 shadow-xl z-30">
                    <p className="text-xs font-semibold text-slate-900">Adjust SLA Deadline</p>
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      Current: {formatDateShort(audit.deadline_at)}
                    </p>
                    <div className="mt-2.5 grid grid-cols-3 gap-1.5">
                      {[
                        { label: '+24h', hours: 24 },
                        { label: '+48h', hours: 48 },
                        { label: '+7 days', hours: 168 },
                      ].map((opt) => (
                        <button
                          key={opt.label}
                          type="button"
                          disabled={busyAction !== null}
                          onClick={() => void handleExtendDeadline(opt.hours)}
                          className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-1.5 text-xs font-semibold text-slate-700 transition-colors hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-800 disabled:opacity-50"
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                    <div className="mt-3 space-y-2 border-t border-slate-100 pt-2.5">
                      <label className="block text-[11px] font-medium text-slate-600">
                        Custom date &amp; time
                      </label>
                      <input
                        type="datetime-local"
                        value={customDeadline}
                        onChange={(e) => setCustomDeadline(e.target.value)}
                        className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-900 focus:border-emerald-500 focus:outline-none"
                      />
                      <div className="flex justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => setDeadlineOpen(false)}
                          className="rounded-lg px-2.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-100"
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          disabled={busyAction !== null || !customDeadline}
                          onClick={() => void handleSaveCustomDeadline()}
                          className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-2.5 py-1 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                        >
                          {busyAction === 'deadline' && (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          )}
                          Save
                        </button>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>

          {/* Right: Decision Action Bar */}
          <div className="flex flex-wrap items-start gap-2">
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
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-50 ${
                    suggestApprove
                      ? 'bg-emerald-600 text-white shadow-xs ring-2 ring-emerald-500/30 hover:bg-emerald-700'
                      : 'bg-emerald-600 text-white hover:bg-emerald-700'
                  }`}
                >
                  {busyAction === 'approve' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  )}
                  Approve
                </button>
              )}
              {suggestApprove && (
                <span className="text-[10px] font-semibold text-emerald-700">Suggested</span>
              )}
            </div>

            {/* Schedule Call */}
            <div className="flex flex-col items-center gap-0.5">
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => void runAction('call', () => onSubmitDecision('call'))}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-50 ${
                  audit.status === 'call'
                    ? 'border border-indigo-300 bg-indigo-50 text-indigo-800'
                    : suggestCall
                      ? 'bg-amber-600 text-white shadow-xs ring-2 ring-amber-500/30 hover:bg-amber-700'
                      : 'border border-amber-200 bg-amber-50 text-amber-800 hover:bg-amber-100'
                }`}
              >
                {busyAction === 'call' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <PhoneCall className="h-3.5 w-3.5" />
                )}
                Schedule Call
              </button>
              {suggestCall && (
                <span className="text-[10px] font-semibold text-amber-700">Suggested</span>
              )}
            </div>

            {/* Site Visit */}
            <div className="flex flex-col items-center gap-0.5">
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => void runAction('visit', () => onSubmitDecision('visit'))}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-50 ${
                  audit.status === 'visit'
                    ? 'border border-rose-300 bg-rose-100 text-rose-800'
                    : suggestVisit
                      ? 'bg-rose-600 text-white shadow-xs ring-2 ring-rose-500/30 hover:bg-rose-700'
                      : 'border border-rose-200 bg-rose-50 text-rose-700 hover:bg-rose-100'
                }`}
              >
                {busyAction === 'visit' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Car className="h-3.5 w-3.5" />
                )}
                Site Visit
              </button>
              {suggestVisit && (
                <span className="text-[10px] font-semibold text-rose-700">Suggested</span>
              )}
            </div>

            {/* Request More */}
            <div className="flex flex-col items-center gap-0.5">
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => void handleRequestMoreIncomplete()}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-50 ${
                  suggestRequestMore
                    ? 'border-slate-300 bg-slate-900 text-white hover:bg-slate-800'
                    : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
                }`}
              >
                {busyAction === 'request_more' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RotateCcw className="h-3.5 w-3.5" />
                )}
                Request More
              </button>
              {suggestRequestMore && (
                <span className="text-[10px] font-semibold text-slate-500">Suggested</span>
              )}
            </div>

            {/* Revert Decision (for Call / Site Visit decisions) */}
            {isClosed && !isApproved && (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => void runAction('revert', onRevertDecision)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-100 disabled:opacity-50"
                title="Revert current decision back to open review"
              >
                {busyAction === 'revert' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RotateCcw className="h-3.5 w-3.5" />
                )}
                Revert Decision
              </button>
            )}
          </div>
        </div>
      </div>
    </header>
  )
}
