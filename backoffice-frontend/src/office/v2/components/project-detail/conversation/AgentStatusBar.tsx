import { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Bell,
  Bot,
  Check,
  ChevronRight,
  Clock,
  Loader2,
  Pause,
  Play,
  Send,
  Wifi,
  WifiOff,
  X,
} from 'lucide-react'
import type { AuditDetail } from '../../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../../types'
import { formatRelativeTime, getAgentStateMeta } from '../../../utils/formatters'

export interface AgentStatusBarProps {
  audit: AuditDetail
  onToggleAgentPause: (paused: boolean) => Promise<void>
  onNudgeHomeowner: (customText?: string) => Promise<void>
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
}

interface NudgeTemplate {
  id: string
  title: string
  description: string
  text: string
}

const NUDGE_TEMPLATES: NudgeTemplate[] = [
  {
    id: 'deadline_reminder',
    title: 'Friendly reminder before deadline',
    description: 'Gentle prompt to finish remaining steps on time',
    text: 'Friendly reminder: could you finish the remaining site check items before the deadline? It only takes a couple of minutes — thank you!',
  },
  {
    id: 'photo_retake',
    title: 'Quick photo retake needed',
    description: 'Ask for a brighter, sharper, full-frame retake',
    text: 'Quick update: we need one clearer photo with good lighting and the whole area inside the frame so our technical team can sign off your check.',
  },
  {
    id: 'ready_to_help',
    title: 'Offer quick human assistance',
    description: 'Let homeowner know an installer is standing by',
    text: 'Hi! Our installation planner is reviewing your pre-install check now. Reply here anytime if anything is unclear or hard to find.',
  },
]

export function AgentStatusBar({
  audit,
  onToggleAgentPause,
  onNudgeHomeowner,
  onNavigateIntent,
}: AgentStatusBarProps) {
  const { agent, connection } = audit.session
  const stateMeta = getAgentStateMeta(agent.state)
  const isPaused = agent.state === 'paused'
  const isCompleted = agent.state === 'completed'

  const [pauseBusy, setPauseBusy] = useState(false)
  const [nudgeOpen, setNudgeOpen] = useState(false)
  const [nudgeText, setNudgeText] = useState('')
  const [selectedTemplateId, setSelectedTemplateId] = useState<string | null>(null)
  const [nudgeBusy, setNudgeBusy] = useState(false)
  const [nudgeSuccess, setNudgeSuccess] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const popoverRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!nudgeOpen) return
    function handleOutsideClick(ev: MouseEvent) {
      if (popoverRef.current && !popoverRef.current.contains(ev.target as Node)) {
        setNudgeOpen(false)
      }
    }
    function handleEscape(ev: KeyboardEvent) {
      if (ev.key === 'Escape') setNudgeOpen(false)
    }
    document.addEventListener('mousedown', handleOutsideClick)
    document.addEventListener('keydown', handleEscape)
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick)
      document.removeEventListener('keydown', handleEscape)
    }
  }, [nudgeOpen])

  useEffect(() => {
    if (!nudgeSuccess) return
    const timer = window.setTimeout(() => setNudgeSuccess(false), 2400)
    return () => window.clearTimeout(timer)
  }, [nudgeSuccess])

  async function handlePauseToggle() {
    if (pauseBusy) return
    setPauseBusy(true)
    setActionError(null)
    try {
      await onToggleAgentPause(!isPaused)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to toggle AI agent')
    } finally {
      setPauseBusy(false)
    }
  }

  async function handleSendNudge(textToSend?: string) {
    if (nudgeBusy) return
    setNudgeBusy(true)
    setActionError(null)
    try {
      const cleaned = textToSend?.trim() || undefined
      await onNudgeHomeowner(cleaned)
      setNudgeSuccess(true)
      setNudgeText('')
      setSelectedTemplateId(null)
      setNudgeOpen(false)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to send nudge')
    } finally {
      setNudgeBusy(false)
    }
  }

  const totalSteps = Math.max(agent.total_steps, audit.checklist.total_points, 1)
  const currentStep = Math.min(Math.max(agent.step_index, 0), totalSteps)
  const stepPct = Math.round((currentStep / totalSteps) * 100)

  const currentPointTitle =
    agent.current_point_title ||
    (agent.current_point_id ? audit.checklist.points[agent.current_point_id]?.title : null) ||
    (agent.current_point_id ? agent.current_point_id.replace(/_/g, ' ') : null)

  return (
    <div className="shrink-0 border-b border-slate-200 bg-white">
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        {/* Left: Agent State + Current Step Progress */}
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-3">
          <div className="flex items-center gap-2">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold ${stateMeta.badgeClass}`}
            >
              <span className="relative flex h-2 w-2">
                {stateMeta.pulse && (
                  <span
                    className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-75 ${stateMeta.dotClass}`}
                  />
                )}
                <span className={`relative inline-flex h-2 w-2 rounded-full ${stateMeta.dotClass}`} />
              </span>
              <Bot className="h-3.5 w-3.5 opacity-80" />
              <span>{stateMeta.label}</span>
            </span>

            {/* Step Progress Pill */}
            <div className="flex items-center gap-2 rounded-lg border border-slate-200/90 bg-slate-50/80 px-2.5 py-1">
              <span className="font-mono text-[11px] font-semibold tabular-nums text-slate-700">
                Step {currentStep}/{totalSteps}
              </span>
              <div className="hidden h-1.5 w-14 overflow-hidden rounded-full bg-slate-200 sm:block">
                <div
                  className={`h-full rounded-full transition-all duration-300 ${
                    isPaused ? 'bg-slate-400' : 'bg-indigo-500'
                  }`}
                  style={{ width: `${stepPct}%` }}
                />
              </div>
              {currentPointTitle && (
                <>
                  <span className="text-slate-300">·</span>
                  {agent.current_point_id ? (
                    <button
                      type="button"
                      onClick={() =>
                        onNavigateIntent({
                          tab: 'checklist',
                          pointId: agent.current_point_id ?? undefined,
                        })
                      }
                      className="inline-flex max-w-[180px] items-center gap-0.5 truncate text-xs font-medium text-slate-700 transition-colors hover:text-indigo-700"
                      title={`Jump to checklist point: ${currentPointTitle}`}
                    >
                      <span className="truncate">{currentPointTitle}</span>
                      <ChevronRight className="h-3 w-3 shrink-0 opacity-60" />
                    </button>
                  ) : (
                    <span className="max-w-[180px] truncate text-xs font-medium text-slate-700">
                      {currentPointTitle}
                    </span>
                  )}
                </>
              )}
              {agent.attempts_on_current_point > 0 && (
                <span
                  className={`rounded-md px-1.5 py-0.5 text-[10px] font-semibold tabular-nums ${
                    agent.attempts_on_current_point >= 2
                      ? 'bg-amber-100 text-amber-800'
                      : 'bg-slate-200/70 text-slate-600'
                  }`}
                >
                  Attempt {agent.attempts_on_current_point}
                </span>
              )}
            </div>
          </div>

          {/* Homeowner Presence & Unread Telemetry */}
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium ${
                connection.homeowner_online
                  ? 'border-emerald-200 bg-emerald-50/80 text-emerald-800'
                  : 'border-slate-200 bg-white text-slate-600'
              }`}
            >
              {connection.homeowner_online ? (
                <>
                  <span className="relative flex h-2 w-2">
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
                    <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
                  </span>
                  <Wifi className="h-3 w-3 text-emerald-600" />
                  <span>Homeowner Online</span>
                </>
              ) : (
                <>
                  <WifiOff className="h-3 w-3 text-slate-400" />
                  <span>
                    {connection.last_seen_at
                      ? `Seen ${formatRelativeTime(connection.last_seen_at)}`
                      : 'Not connected yet'}
                  </span>
                </>
              )}
            </span>

            {connection.unread_by_homeowner_count > 0 && (
              <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold tabular-nums text-amber-800 ring-1 ring-inset ring-amber-600/20">
                <Clock className="h-3 w-3" />
                {connection.unread_by_homeowner_count} unread by homeowner
              </span>
            )}
          </div>
        </div>

        {/* Right: Action Controls (Pause/Resume + Nudge Popover) */}
        <div className="flex items-center gap-2">
          {!isCompleted && (
            <button
              type="button"
              disabled={pauseBusy}
              onClick={() => void handlePauseToggle()}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-50 ${
                isPaused
                  ? 'bg-indigo-600 text-white shadow-xs hover:bg-indigo-700'
                  : 'border border-slate-200 bg-white text-slate-700 hover:border-amber-300 hover:bg-amber-50/60 hover:text-amber-900'
              }`}
            >
              {pauseBusy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : isPaused ? (
                <Play className="h-3.5 w-3.5 fill-current" />
              ) : (
                <Pause className="h-3.5 w-3.5" />
              )}
              <span>{isPaused ? 'Resume AI Agent' : 'Pause AI Agent'}</span>
            </button>
          )}

          {/* Nudge Popover Trigger */}
          <div className="relative" ref={popoverRef}>
            <button
              type="button"
              onClick={() => {
                setNudgeOpen((prev) => !prev)
                setActionError(null)
              }}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition-colors ${
                nudgeSuccess
                  ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                  : nudgeOpen
                    ? 'border-slate-900 bg-slate-900 text-white'
                    : 'border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50'
              }`}
            >
              {nudgeSuccess ? (
                <>
                  <Check className="h-3.5 w-3.5 text-emerald-600" />
                  <span>Nudge Sent</span>
                </>
              ) : (
                <>
                  <Bell className="h-3.5 w-3.5" />
                  <span>Nudge Homeowner</span>
                </>
              )}
            </button>

            {nudgeOpen && (
              <div className="rsc-fade-in absolute top-full right-0 z-30 mt-2 w-80 rounded-2xl border border-slate-200 bg-white p-3.5 shadow-xl sm:w-96">
                <div className="mb-2.5 flex items-center justify-between">
                  <div>
                    <h4 className="text-xs font-semibold text-slate-900">Nudge Homeowner</h4>
                    <p className="text-[11px] text-slate-500">
                      Pick a quick reminder or write a custom message
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setNudgeOpen(false)}
                    aria-label="Close nudge popover"
                    className="rounded-lg p-1 text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>

                <div className="space-y-1.5">
                  {NUDGE_TEMPLATES.map((tpl) => {
                    const isSelected = selectedTemplateId === tpl.id
                    return (
                      <button
                        key={tpl.id}
                        type="button"
                        onClick={() => {
                          setSelectedTemplateId(tpl.id)
                          setNudgeText(tpl.text)
                        }}
                        className={`w-full rounded-xl border px-3 py-2 text-left transition-colors ${
                          isSelected
                            ? 'border-emerald-300 bg-emerald-50/70'
                            : 'border-slate-200/90 bg-slate-50/50 hover:border-slate-300 hover:bg-slate-50'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-slate-900">{tpl.title}</span>
                          {isSelected && <Check className="h-3.5 w-3.5 text-emerald-600" />}
                        </div>
                        <p className="mt-0.5 text-[11px] text-slate-500">{tpl.description}</p>
                      </button>
                    )
                  })}
                </div>

                <div className="mt-3 space-y-2 border-t border-slate-100 pt-3">
                  <label className="block text-[11px] font-medium text-slate-600">
                    Message preview / custom nudge
                  </label>
                  <textarea
                    rows={3}
                    value={nudgeText}
                    onChange={(e) => {
                      setNudgeText(e.target.value)
                      setSelectedTemplateId(null)
                    }}
                    placeholder="Leave blank to send default friendly reminder, or type custom text..."
                    className="w-full resize-none rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-emerald-500/15"
                  />

                  <div className="flex items-center justify-end gap-2 pt-0.5">
                    <button
                      type="button"
                      onClick={() => setNudgeOpen(false)}
                      className="rounded-lg px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      disabled={nudgeBusy}
                      onClick={() => void handleSendNudge(nudgeText)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-slate-800 disabled:opacity-50"
                    >
                      {nudgeBusy ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Send className="h-3.5 w-3.5" />
                      )}
                      <span>{nudgeText.trim() ? 'Send Nudge' : 'Send Default Nudge'}</span>
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Subtle status detail / error telemetry line */}
      {(agent.status_detail || agent.last_error || actionError) && (
        <div
          className={`flex flex-wrap items-center justify-between gap-2 border-t px-4 py-1.5 text-xs ${
            agent.last_error || actionError
              ? 'border-rose-200/80 bg-rose-50/80 text-rose-800'
              : isPaused
                ? 'border-amber-200/70 bg-amber-50/60 text-amber-900'
                : 'border-slate-100 bg-slate-50/60 text-slate-600'
          }`}
        >
          <div className="flex min-w-0 items-center gap-1.5">
            {agent.last_error || actionError ? (
              <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-rose-600" />
            ) : null}
            <span className="truncate">
              {actionError || agent.last_error || agent.status_detail}
            </span>
          </div>
          {agent.last_turn_at && (
            <span className="shrink-0 font-mono text-[11px] tabular-nums text-slate-400">
              Last turn {formatRelativeTime(agent.last_turn_at)}
            </span>
          )}
        </div>
      )}
    </div>
  )
}
