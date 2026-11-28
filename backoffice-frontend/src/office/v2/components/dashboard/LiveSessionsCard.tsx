import { useMemo } from 'react'
import { ArrowRight, Bot, MessageSquare, Radio, Smartphone } from 'lucide-react'
import type { AuditSummary, OnlinePhone } from '../../../../api/contracts'
import { normalizePhoneNumber } from '../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../types'
import {
  extractCityOrStreet,
  formatRelativeTime,
  getAgentStateMeta,
} from '../../utils/formatters'

export interface LiveSessionsCardProps {
  audits: AuditSummary[]
  onlinePhones: OnlinePhone[]
  onOpenProject: (auditId: string, intent?: ProjectNavigationIntent) => void
}

export function LiveSessionsCard({
  audits,
  onlinePhones,
  onOpenProject,
}: LiveSessionsCardProps) {
  const { liveAudits, unmatchedPhones } = useMemo(() => {
    const onlinePhoneSet = new Set(
      onlinePhones.map((p) => normalizePhoneNumber(p.phone_number))
    )

    const matchedPhoneSet = new Set<string>()
    const live: AuditSummary[] = []

    for (const audit of audits) {
      const normalized = normalizePhoneNumber(audit.homeowner_phone)
      if (audit.session_state.homeowner_online || onlinePhoneSet.has(normalized)) {
        live.push(audit)
        matchedPhoneSet.add(normalized)
      }
    }

    // Sort live audits by most recent activity first
    live.sort((a, b) => {
      const ta = Date.parse(a.session_state.last_activity_at ?? a.updated_at) || 0
      const tb = Date.parse(b.session_state.last_activity_at ?? b.updated_at) || 0
      return tb - ta
    })

    const unmatched = onlinePhones.filter(
      (p) => !matchedPhoneSet.has(normalizePhoneNumber(p.phone_number))
    )

    return { liveAudits: live, unmatchedPhones: unmatched }
  }, [audits, onlinePhones])

  const totalOnline = liveAudits.length + unmatchedPhones.length

  return (
    <section className="flex flex-col rounded-2xl border border-slate-200/90 bg-white">
      <div className="flex items-center justify-between gap-2 border-b border-slate-100 px-5 py-4">
        <div className="flex items-center gap-2">
          <div className="relative flex h-7 w-7 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600 ring-1 ring-inset ring-emerald-600/15">
            <Radio className="h-3.5 w-3.5" />
            {totalOnline > 0 && (
              <span className="absolute -top-0.5 -right-0.5 flex h-2 w-2">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
                <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
              </span>
            )}
          </div>
          <div>
            <h2 className="text-sm font-semibold text-slate-900">
              Live Active Sessions
            </h2>
            <p className="text-xs text-slate-500">
              Homeowners online &amp; AI agent step telemetry
            </p>
          </div>
        </div>

        <span
          className={`rsc-num inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
            totalOnline > 0
              ? 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20'
              : 'bg-slate-100 text-slate-500'
          }`}
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              totalOnline > 0 ? 'animate-pulse bg-emerald-500' : 'bg-slate-400'
            }`}
          />
          {totalOnline} online
        </span>
      </div>

      <div className="divide-y divide-slate-100">
        {totalOnline === 0 ? (
          <div className="flex flex-col items-center justify-center px-5 py-9 text-center">
            <div className="flex h-9 w-9 items-center justify-center rounded-full bg-slate-100 text-slate-400">
              <MessageSquare className="h-4 w-4" />
            </div>
            <p className="mt-2.5 text-xs font-semibold text-slate-700">
              No homeowners currently connected
            </p>
            <p className="mt-0.5 max-w-[240px] text-[11px] text-slate-400">
              Live AI walkthrough sessions will appear here automatically as homeowners open chat.
            </p>
          </div>
        ) : (
          <>
            {liveAudits.map((audit) => {
              const agentMeta = getAgentStateMeta(audit.session_state.agent_state)
              const parsed = extractCityOrStreet(audit.address)
              const { completed_points, total_points } = audit.checklist_summary

              return (
                <div
                  key={audit.audit_id}
                  className="flex flex-col gap-3 px-5 py-3.5 transition-colors hover:bg-slate-50/70"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-emerald-500" />
                        <p className="truncate text-sm font-semibold text-slate-900">
                          {audit.homeowner_name || audit.homeowner_phone}
                        </p>
                      </div>
                      <p className="mt-0.5 truncate pl-4 text-xs text-slate-500">
                        {parsed.shortLabel}
                      </p>
                    </div>

                    <span
                      className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] font-semibold ${agentMeta.badgeClass}`}
                    >
                      <span
                        className={`h-1.5 w-1.5 rounded-full ${agentMeta.dotClass} ${
                          agentMeta.pulse ? 'animate-pulse' : ''
                        }`}
                      />
                      {agentMeta.label}
                    </span>
                  </div>

                  {/* Active AI Step Strip */}
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50/70 px-3 py-2">
                    <div className="flex min-w-0 items-center gap-2 text-xs text-slate-600">
                      <Bot className="h-3.5 w-3.5 shrink-0 text-indigo-500" />
                      <span className="truncate font-medium text-slate-700">
                        {audit.session_state.current_point_title ||
                          'Guided walkthrough'}
                      </span>
                      <span className="rsc-num shrink-0 text-[11px] text-slate-400">
                        ({completed_points}/{total_points})
                      </span>
                    </div>

                    <button
                      type="button"
                      onClick={() =>
                        onOpenProject(audit.audit_id, {
                          tab: 'conversation',
                          pointId:
                            audit.session_state.current_point_id ?? undefined,
                        })
                      }
                      className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-white px-2.5 py-1 text-[11px] font-semibold text-indigo-700 shadow-2xs ring-1 ring-inset ring-indigo-200 transition-colors hover:bg-indigo-50"
                    >
                      Watch Conversation
                      <ArrowRight className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              )
            })}

            {unmatchedPhones.map((phone) => (
              <div
                key={phone.phone_number}
                className="flex items-center justify-between gap-3 px-5 py-3 text-xs"
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600">
                    <Smartphone className="h-3.5 w-3.5" />
                  </div>
                  <div className="min-w-0">
                    <p className="truncate font-medium text-slate-900">
                      {phone.display_name || phone.phone_number}
                    </p>
                    <p className="truncate text-[11px] text-slate-400">
                      Connected {formatRelativeTime(phone.connected_at)} · Ready for audit
                    </p>
                  </div>
                </div>
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />
                  Idle
                </span>
              </div>
            ))}
          </>
        )}
      </div>
    </section>
  )
}
