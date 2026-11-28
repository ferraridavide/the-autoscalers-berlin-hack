import { BarChart3, Car, CheckCircle2, PhoneCall } from 'lucide-react'
import type {
  ProjectFilters,
  SemanticTone,
  StatusFunnelItem,
  SuggestionBreakdown,
} from '../../types'

export interface PipelineFunnelCardProps {
  funnel: StatusFunnelItem[]
  suggestions: SuggestionBreakdown
  totalAudits: number
  onNavigateProjects: (presetFilters?: Partial<ProjectFilters>) => void
}

const TONE_BAR: Record<SemanticTone, { bar: string; dot: string }> = {
  slate: { bar: 'bg-slate-400', dot: 'bg-slate-400' },
  sky: { bar: 'bg-sky-500', dot: 'bg-sky-500' },
  amber: { bar: 'bg-amber-500', dot: 'bg-amber-500' },
  orange: { bar: 'bg-orange-500', dot: 'bg-orange-500' },
  emerald: { bar: 'bg-emerald-500', dot: 'bg-emerald-500' },
  indigo: { bar: 'bg-indigo-500', dot: 'bg-indigo-500' },
  rose: { bar: 'bg-rose-500', dot: 'bg-rose-500' },
}

export function PipelineFunnelCard({
  funnel,
  suggestions,
  totalAudits,
  onNavigateProjects,
}: PipelineFunnelCardProps) {
  const maxCount = Math.max(1, ...funnel.map((f) => f.count))
  const totalSuggestions =
    suggestions.approve + suggestions.call + suggestions.visit

  const approvePct =
    totalSuggestions > 0
      ? Math.round((suggestions.approve / totalSuggestions) * 100)
      : 0
  const callPct =
    totalSuggestions > 0
      ? Math.round((suggestions.call / totalSuggestions) * 100)
      : 0
  const visitPct =
    totalSuggestions > 0
      ? Math.max(0, 100 - approvePct - callPct)
      : 0

  return (
    <section className="flex flex-col justify-between rounded-2xl border border-slate-200/90 bg-white p-5">
      <div>
        <div className="flex items-start justify-between gap-2">
          <div>
            <div className="flex items-center gap-1.5">
              <BarChart3 className="h-3.5 w-3.5 text-slate-400" />
              <h2 className="text-sm font-semibold text-slate-900">
                Audit Pipeline &amp; AI Triage Split
              </h2>
            </div>
            <p className="mt-0.5 text-xs text-slate-500">
              Workflow progression across all {totalAudits} site checks
            </p>
          </div>
        </div>

        {/* Workflow Stage Funnel */}
        <div className="mt-4 space-y-2.5">
          {funnel.map((stage) => {
            const colors = TONE_BAR[stage.tone] ?? TONE_BAR.slate
            const sharePct =
              totalAudits > 0 ? Math.round((stage.count / totalAudits) * 100) : 0
            const barWidth =
              stage.count > 0 ? Math.max(6, (stage.count / maxCount) * 100) : 0

            return (
              <button
                key={stage.key}
                type="button"
                onClick={() =>
                  onNavigateProjects({
                    status: stage.filterStatus,
                    deadline: 'all',
                  })
                }
                className="group block w-full rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-slate-50"
              >
                <div className="flex items-center justify-between text-xs">
                  <span className="inline-flex items-center gap-2 font-medium text-slate-700 group-hover:text-slate-950">
                    <span
                      className={`h-2 w-2 rounded-full ${colors.dot}`}
                    />
                    {stage.label}
                  </span>
                  <span className="rsc-num flex items-center gap-1.5 text-xs">
                    <span className="font-semibold text-slate-900">
                      {stage.count}
                    </span>
                    <span className="w-8 text-right text-[11px] text-slate-400">
                      {sharePct}%
                    </span>
                  </span>
                </div>
                <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                  <div
                    className={`h-full rounded-full transition-all duration-500 ${colors.bar}`}
                    style={{ width: `${barWidth}%` }}
                  />
                </div>
              </button>
            )
          })}
        </div>
      </div>

      {/* Decision Recommendation Split */}
      <div className="mt-5 border-t border-slate-100 pt-4">
        <div className="flex items-center justify-between text-xs">
          <span className="font-medium text-slate-600">
            AI Decision Recommendation Split
          </span>
          <span className="rsc-num text-[11px] text-slate-400">
            {totalSuggestions} scored
          </span>
        </div>

        {/* Proportional 3-way bar */}
        <div className="mt-2.5 flex h-2 w-full overflow-hidden rounded-full bg-slate-100">
          {totalSuggestions > 0 && (
            <>
              {suggestions.approve > 0 && (
                <div
                  style={{ width: `${(suggestions.approve / totalSuggestions) * 100}%` }}
                  className="h-full bg-emerald-500 transition-all duration-500"
                  title={`Approve: ${suggestions.approve}`}
                />
              )}
              {suggestions.call > 0 && (
                <div
                  style={{ width: `${(suggestions.call / totalSuggestions) * 100}%` }}
                  className="h-full bg-amber-500 transition-all duration-500"
                  title={`Call: ${suggestions.call}`}
                />
              )}
              {suggestions.visit > 0 && (
                <div
                  style={{ width: `${(suggestions.visit / totalSuggestions) * 100}%` }}
                  className="h-full bg-rose-500 transition-all duration-500"
                  title={`Site Visit: ${suggestions.visit}`}
                />
              )}
            </>
          )}
        </div>

        {/* 3 interactive recommendation chips */}
        <div className="mt-3 grid grid-cols-3 gap-2">
          <button
            type="button"
            onClick={() => onNavigateProjects({ risk: 'low', status: 'all' })}
            className="flex flex-col rounded-xl border border-slate-200/80 bg-slate-50/50 px-2.5 py-2 text-left transition-colors hover:border-emerald-200 hover:bg-emerald-50/50"
          >
            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-700">
              <CheckCircle2 className="h-3 w-3" />
              Approve
            </span>
            <div className="rsc-num mt-1 flex items-baseline gap-1">
              <span className="text-base font-semibold text-slate-900">
                {suggestions.approve}
              </span>
              <span className="text-[10px] text-slate-400">{approvePct}%</span>
            </div>
          </button>

          <button
            type="button"
            onClick={() => onNavigateProjects({ risk: 'medium', status: 'all' })}
            className="flex flex-col rounded-xl border border-slate-200/80 bg-slate-50/50 px-2.5 py-2 text-left transition-colors hover:border-amber-200 hover:bg-amber-50/50"
          >
            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-amber-700">
              <PhoneCall className="h-3 w-3" />
              Call
            </span>
            <div className="rsc-num mt-1 flex items-baseline gap-1">
              <span className="text-base font-semibold text-slate-900">
                {suggestions.call}
              </span>
              <span className="text-[10px] text-slate-400">{callPct}%</span>
            </div>
          </button>

          <button
            type="button"
            onClick={() => onNavigateProjects({ risk: 'high', status: 'all' })}
            className="flex flex-col rounded-xl border border-slate-200/80 bg-slate-50/50 px-2.5 py-2 text-left transition-colors hover:border-rose-200 hover:bg-rose-50/50"
          >
            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-rose-700">
              <Car className="h-3 w-3" />
              Site Visit
            </span>
            <div className="rsc-num mt-1 flex items-baseline gap-1">
              <span className="text-base font-semibold text-slate-900">
                {suggestions.visit}
              </span>
              <span className="text-[10px] text-slate-400">{visitPct}%</span>
            </div>
          </button>
        </div>
      </div>
    </section>
  )
}
