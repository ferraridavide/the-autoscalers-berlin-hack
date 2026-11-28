import { Clock } from 'lucide-react'
import type { DeadlineBreakdownItem, ProjectFilters } from '../../types'

export interface SlaHorizonCardProps {
  breakdown: DeadlineBreakdownItem[]
  activeCount: number
  onNavigateProjects: (presetFilters?: Partial<ProjectFilters>) => void
}

const BUCKET_VISUAL: Record<
  DeadlineBreakdownItem['bucket'],
  {
    bar: string
    dot: string
    pillHover: string
    countText: string
  }
> = {
  overdue: {
    bar: 'bg-rose-500 hover:bg-rose-600',
    dot: 'bg-rose-500',
    pillHover: 'hover:border-rose-300 hover:bg-rose-50/50',
    countText: 'text-rose-700',
  },
  due_24h: {
    bar: 'bg-amber-500 hover:bg-amber-600',
    dot: 'bg-amber-500',
    pillHover: 'hover:border-amber-300 hover:bg-amber-50/50',
    countText: 'text-amber-700',
  },
  due_48h: {
    bar: 'bg-orange-400 hover:bg-orange-500',
    dot: 'bg-orange-400',
    pillHover: 'hover:border-orange-300 hover:bg-orange-50/50',
    countText: 'text-orange-700',
  },
  due_7d: {
    bar: 'bg-sky-500 hover:bg-sky-600',
    dot: 'bg-sky-500',
    pillHover: 'hover:border-sky-300 hover:bg-sky-50/50',
    countText: 'text-sky-700',
  },
  later: {
    bar: 'bg-slate-300 hover:bg-slate-400',
    dot: 'bg-slate-400',
    pillHover: 'hover:border-slate-300 hover:bg-slate-50',
    countText: 'text-slate-700',
  },
}

export function SlaHorizonCard({
  breakdown,
  activeCount,
  onNavigateProjects,
}: SlaHorizonCardProps) {
  const totalInBuckets = breakdown.reduce((acc, b) => acc + b.count, 0)

  function handleSelectBucket(item: DeadlineBreakdownItem) {
    onNavigateProjects({
      status: 'open',
      deadline: item.filterBucket ?? 'all',
      sort: 'deadline_asc',
    })
  }

  return (
    <section className="rounded-2xl border border-slate-200/90 bg-white p-5">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-1.5">
            <Clock className="h-3.5 w-3.5 text-slate-400" />
            <h2 className="text-sm font-semibold text-slate-900">
              Deadline SLA Horizon
            </h2>
          </div>
          <p className="mt-0.5 text-xs text-slate-500">
            Click any urgency window to open filtered projects
          </p>
        </div>
        <span className="rsc-num rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold text-slate-600">
          {activeCount} open
        </span>
      </div>

      {/* Stacked interactive timeline bar */}
      <div className="mt-4">
        <div
          className="flex h-3 w-full overflow-hidden rounded-full bg-slate-100 p-0.5"
          role="group"
          aria-label="SLA deadline distribution"
        >
          {totalInBuckets === 0 ? (
            <div className="h-full w-full rounded-full bg-slate-200/60" />
          ) : (
            breakdown.map((item) => {
              if (item.count === 0) return null
              const pct = (item.count / totalInBuckets) * 100
              const visual = BUCKET_VISUAL[item.bucket]
              return (
                <button
                  key={item.bucket}
                  type="button"
                  onClick={() => handleSelectBucket(item)}
                  style={{ width: `${Math.max(pct, 6)}%` }}
                  title={`${item.label}: ${item.count} (${Math.round(pct)}%) — Click to filter`}
                  className={`mx-[1px] h-full first:ml-0 first:rounded-l-full last:mr-0 last:rounded-r-full transition-all ${visual.bar}`}
                />
              )
            })
          )}
        </div>
      </div>

      {/* Interactive urgency tiles */}
      <div className="mt-4 grid grid-cols-5 gap-2">
        {breakdown.map((item) => {
          const visual = BUCKET_VISUAL[item.bucket]
          const hasItems = item.count > 0
          return (
            <button
              key={item.bucket}
              type="button"
              onClick={() => handleSelectBucket(item)}
              className={`flex flex-col items-start rounded-xl border border-slate-200/80 bg-slate-50/50 px-2.5 py-2 text-left transition-all ${visual.pillHover}`}
            >
              <span className="inline-flex items-center gap-1.5 text-[10px] font-medium text-slate-500">
                <span className={`h-1.5 w-1.5 rounded-full ${visual.dot}`} />
                <span className="truncate">{item.shortLabel}</span>
              </span>
              <span
                className={`rsc-num mt-1 text-lg font-semibold leading-none ${
                  hasItems ? visual.countText : 'text-slate-300'
                }`}
              >
                {item.count}
              </span>
            </button>
          )
        })}
      </div>
    </section>
  )
}
