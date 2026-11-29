import { BarChart3 } from 'lucide-react'
import type {
  ProjectFilters,
  SemanticTone,
  StatusFunnelItem,
} from '../../types'

export interface PipelineFunnelCardProps {
  funnel: StatusFunnelItem[]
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
  totalAudits,
  onNavigateProjects,
}: PipelineFunnelCardProps) {
  const maxCount = Math.max(1, ...funnel.map((f) => f.count))

  return (
    <section className="flex flex-col justify-between rounded-2xl border border-slate-200/90 bg-white p-5">
      <div>
        <div className="flex items-start justify-between gap-2">
          <div>
            <div className="flex items-center gap-1.5">
              <BarChart3 className="h-3.5 w-3.5 text-slate-400" />
              <h2 className="text-sm font-semibold text-slate-900">
                Audit Pipeline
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
    </section>
  )
}
