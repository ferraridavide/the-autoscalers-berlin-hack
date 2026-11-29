import { AlertTriangle, ChevronRight, Clock } from 'lucide-react'
import type { AuditDetail } from '../../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../../types'
import { formatRelativeTime, getAgentStateMeta } from '../../../utils/formatters'

export interface AgentStatusBarProps {
  audit: AuditDetail
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
}

function getInitials(label: string): string {
  const parts = label
    .trim()
    .split(/\s+/)
    .filter(Boolean)
  if (parts.length === 0) return 'SC'
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase()
  return `${parts[0][0] ?? ''}${parts[1][0] ?? ''}`.toUpperCase()
}

export function AgentStatusBar({ audit, onNavigateIntent }: AgentStatusBarProps) {
  const { agent, connection } = audit.session
  const stateMeta = getAgentStateMeta(agent.state)

  const totalSteps = Math.max(agent.total_steps, audit.checklist.total_points, 1)
  const currentStep = Math.min(Math.max(agent.step_index, 0), totalSteps)

  const currentPointTitle =
    agent.current_point_title ||
    (agent.current_point_id ? audit.checklist.points[agent.current_point_id]?.title : null) ||
    (agent.current_point_id ? agent.current_point_id.replace(/_/g, ' ') : null)

  const headerTitle = audit.homeowner_name?.trim() || audit.address
  const presenceLabel = connection.homeowner_online
    ? 'online'
    : connection.last_seen_at
      ? `last seen ${formatRelativeTime(connection.last_seen_at)}`
      : 'offline'

  return (
    <header className="shrink-0 bg-[#075e54] text-white shadow-xs z-20">
      <div className="flex items-center gap-2.5 px-3 sm:px-4 py-2.5 min-w-0">
        <div className="relative shrink-0">
          <div className="flex h-10 w-10 items-center justify-center rounded-full border border-emerald-200/40 bg-emerald-400/25 text-sm font-bold text-white">
            {getInitials(headerTitle)}
          </div>
          <span
            className={`absolute right-0 bottom-0 h-2.5 w-2.5 rounded-full ring-2 ring-[#075e54] ${
              connection.homeowner_online ? 'bg-[#25d366]' : 'bg-slate-400'
            }`}
            title={connection.homeowner_online ? 'Homeowner online' : 'Homeowner offline'}
          />
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-sm sm:text-base font-semibold leading-tight text-white">
              {headerTitle}
            </h2>
            {audit.homeowner_name?.trim() && (
              <span className="hidden truncate text-xs text-emerald-100/75 lg:inline">
                · {audit.address}
              </span>
            )}
          </div>

          <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-emerald-100/90">
            <span className="truncate">
              {presenceLabel} · AI {stateMeta.label} · Step {currentStep}/{totalSteps}
            </span>

            {currentPointTitle && (
              <>
                <span className="opacity-60">·</span>
                {agent.current_point_id ? (
                  <button
                    type="button"
                    onClick={() =>
                      onNavigateIntent({
                        tab: 'checklist',
                        pointId: agent.current_point_id ?? undefined,
                      })
                    }
                    className="inline-flex max-w-[180px] items-center gap-0.5 truncate font-medium text-white underline-offset-2 hover:underline cursor-pointer"
                    title={`Jump to checklist point: ${currentPointTitle}`}
                  >
                    <span className="truncate">{currentPointTitle}</span>
                    <ChevronRight className="h-3 w-3 shrink-0 opacity-80" />
                  </button>
                ) : (
                  <span className="max-w-[180px] truncate">{currentPointTitle}</span>
                )}
              </>
            )}

            {connection.unread_by_homeowner_count > 0 && (
              <span className="inline-flex items-center gap-1 rounded-full bg-amber-400/25 px-1.5 py-0.5 text-[10px] font-semibold text-amber-100">
                <Clock className="h-2.5 w-2.5" />
                {connection.unread_by_homeowner_count} unread
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Subtle error line when needed */}
      {agent.last_error && (
        <div className="flex items-center justify-between gap-2 bg-rose-600/95 px-4 py-1.5 text-xs text-white">
          <div className="flex min-w-0 items-center gap-1.5">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span className="truncate">{agent.last_error}</span>
          </div>
          {agent.last_turn_at && (
            <span className="shrink-0 font-mono text-[11px] opacity-85">
              Last turn {formatRelativeTime(agent.last_turn_at)}
            </span>
          )}
        </div>
      )}
    </header>
  )
}
