import { ArrowUpRight, Camera, CheckCircle2, ClipboardCheck, Flag, Scale } from 'lucide-react'
import type { AuditDetail } from '../../../../api/contracts'
import { computeReadinessBreakdown } from '../../utils/formatters'

export interface ReadinessScoreCardProps {
  audit: AuditDetail
  onJumpToChecklist?: () => void
  onJumpToPhotos?: () => void
  onJumpToFlags?: () => void
}

interface PillarMetric {
  id: 'checklist' | 'photos' | 'flags' | 'mismatch'
  label: string
  score: number
  detail: string
  onClick?: () => void
  icon: typeof ClipboardCheck
}

function getScoreTone(score: number): {
  stroke: string
  text: string
  badgeBg: string
  badgeText: string
  bar: string
  label: string
} {
  if (score >= 80) {
    return {
      stroke: '#059669',
      text: 'text-emerald-700',
      badgeBg: 'bg-emerald-50 ring-emerald-200/80',
      badgeText: 'text-emerald-800',
      bar: 'bg-emerald-500',
      label: 'Install Ready',
    }
  }
  if (score >= 55) {
    return {
      stroke: '#d97706',
      text: 'text-amber-700',
      badgeBg: 'bg-amber-50 ring-amber-200/80',
      badgeText: 'text-amber-800',
      bar: 'bg-amber-500',
      label: 'Review Needed',
    }
  }
  return {
    stroke: '#e11d48',
    text: 'text-rose-700',
    badgeBg: 'bg-rose-50 ring-rose-200/80',
    badgeText: 'text-rose-800',
    bar: 'bg-rose-500',
    label: 'Action Required',
  }
}

export function ReadinessScoreCard({
  audit,
  onJumpToChecklist,
  onJumpToPhotos,
  onJumpToFlags,
}: ReadinessScoreCardProps) {
  const breakdown = computeReadinessBreakdown(audit)
  const points = Object.values(audit.checklist.points)
  const totalPoints = audit.checklist.total_points || points.length
  const completedPoints = audit.checklist.completed_points

  const allPhotoChecks = points.flatMap((pt) => pt.photo_checks)
  const pendingRetakes = audit.session.checklist_summary.pending_retakes
  const clearOnTargetCount = allPhotoChecks.filter((pc) => pc.clear && pc.on_target).length
  const photoDetail =
    allPhotoChecks.length > 0
      ? pendingRetakes > 0
        ? `${clearOnTargetCount}/${allPhotoChecks.length} clear · ${pendingRetakes} retake`
        : `${clearOnTargetCount}/${allPhotoChecks.length} verified clear`
      : pendingRetakes > 0
        ? `${pendingRetakes} retake${pendingRetakes > 1 ? 's' : ''} pending`
        : 'Awaiting photo checks'

  const highFlags = audit.flags.filter((f) => f.level === 'high').length
  const flagDetail =
    audit.flags.length === 0
      ? 'No flags raised'
      : highFlags > 0
        ? `${highFlags} high · ${audit.flags.length} total`
        : `${audit.flags.length} flag${audit.flags.length > 1 ? 's' : ''} to review`

  const mismatchDetail = `Score ${audit.mismatch.score.toFixed(1)} · ${audit.mismatch.reasons.length} factor${
    audit.mismatch.reasons.length === 1 ? '' : 's'
  }`

  const overallTone = getScoreTone(breakdown.score)

  const pillars: PillarMetric[] = [
    {
      id: 'checklist',
      label: 'Checklist Completeness',
      score: breakdown.checklistPct,
      detail: `${completedPoints}/${totalPoints} points complete`,
      onClick: onJumpToChecklist,
      icon: ClipboardCheck,
    },
    {
      id: 'photos',
      label: 'Photo Clarity & Verification',
      score: breakdown.clarityPct,
      detail: photoDetail,
      onClick: onJumpToPhotos,
      icon: Camera,
    },
    {
      id: 'flags',
      label: 'Risk & Flag Clearance',
      score: breakdown.flagsPct,
      detail: flagDetail,
      onClick: onJumpToFlags,
      icon: Flag,
    },
    {
      id: 'mismatch',
      label: 'Mismatch Alignment',
      score: breakdown.alignmentPct,
      detail: mismatchDetail,
      onClick: onJumpToFlags,
      icon: Scale,
    },
  ]

  const radius = 44
  const circumference = 2 * Math.PI * radius
  const dashOffset = circumference * (1 - breakdown.score / 100)

  return (
    <section className="rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-slate-900">Install Readiness Scorecard</h3>
          <p className="text-[11px] text-slate-500">
            Composite pre-install confidence across 4 verification pillars
          </p>
        </div>
        <span
          className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${overallTone.badgeBg} ${overallTone.badgeText}`}
        >
          <CheckCircle2 className="h-3 w-3" />
          {overallTone.label}
        </span>
      </div>

      <div className="mt-4 flex flex-col gap-5 sm:flex-row sm:items-center">
        {/* Radial SVG Gauge */}
        <div className="relative mx-auto flex h-32 w-32 shrink-0 items-center justify-center sm:mx-0">
          <svg
            viewBox="0 0 112 112"
            className="h-full w-full -rotate-90"
            role="img"
            aria-label={`Install readiness score ${breakdown.score} out of 100`}
          >
            <circle cx="56" cy="56" r={radius} fill="none" stroke="#f1f5f9" strokeWidth="10" />
            <circle
              cx="56"
              cy="56"
              r={radius}
              fill="none"
              stroke={overallTone.stroke}
              strokeWidth="10"
              strokeLinecap="round"
              strokeDasharray={circumference}
              strokeDashoffset={dashOffset}
              className="transition-all duration-700 ease-out"
            />
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
            <span className="font-mono text-3xl font-bold tracking-tight text-slate-900 tabular-nums">
              {breakdown.score}
            </span>
            <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
              / 100
            </span>
          </div>
        </div>

        {/* 4 Pillar Breakdown Bars */}
        <div className="min-w-0 flex-1 space-y-2.5">
          {pillars.map((pillar) => {
            const Icon = pillar.icon
            const tone = getScoreTone(pillar.score)
            const interactive = Boolean(pillar.onClick)
            const Wrapper = interactive ? 'button' : 'div'
            return (
              <Wrapper
                key={pillar.id}
                {...(interactive ? { type: 'button' as const, onClick: pillar.onClick } : {})}
                className={`group block w-full rounded-lg px-2 py-1 text-left transition-colors ${
                  interactive ? 'cursor-pointer hover:bg-slate-50' : ''
                }`}
              >
                <div className="flex items-center justify-between gap-2 text-xs">
                  <span className="flex min-w-0 items-center gap-1.5 font-medium text-slate-800">
                    <Icon className="h-3.5 w-3.5 shrink-0 text-slate-400 group-hover:text-slate-600" />
                    <span className="truncate">{pillar.label}</span>
                    {interactive && (
                      <ArrowUpRight className="h-3 w-3 shrink-0 text-slate-300 opacity-0 transition-opacity group-hover:opacity-100" />
                    )}
                  </span>
                  <div className="flex shrink-0 items-center gap-2">
                    <span className="hidden text-[11px] text-slate-500 sm:inline">
                      {pillar.detail}
                    </span>
                    <span className={`font-mono text-xs font-semibold tabular-nums ${tone.text}`}>
                      {pillar.score}%
                    </span>
                  </div>
                </div>
                <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                  <div
                    className={`h-full rounded-full transition-all duration-500 ${tone.bar}`}
                    style={{ width: `${Math.max(3, pillar.score)}%` }}
                  />
                </div>
                <p className="mt-0.5 text-[11px] text-slate-500 sm:hidden">{pillar.detail}</p>
              </Wrapper>
            )
          })}
        </div>
      </div>
    </section>
  )
}
