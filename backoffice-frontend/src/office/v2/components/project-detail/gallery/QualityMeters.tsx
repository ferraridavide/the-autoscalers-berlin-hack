import { AlertTriangle, Aperture, CheckCircle2, Maximize2, Sun } from 'lucide-react'
import type { PhotoCheck } from '../../../../../api/contracts'
import {
  computeBlurRating,
  computeBrightnessRating,
  formatIssueLabel,
} from './photoAggregation'

interface QualityMetersProps {
  photoCheck: PhotoCheck
  retakeReasons?: string[]
}

const TONE_TEXT = {
  emerald: 'text-emerald-700',
  amber: 'text-amber-700',
  rose: 'text-rose-700',
} as const

const TONE_BAR = {
  emerald: 'bg-emerald-500',
  amber: 'bg-amber-500',
  rose: 'bg-rose-500',
} as const

const TONE_BADGE = {
  emerald: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  amber: 'bg-amber-50 text-amber-700 border-amber-200',
  rose: 'bg-rose-50 text-rose-700 border-rose-200',
} as const

export function QualityMeters({ photoCheck, retakeReasons = [] }: QualityMetersProps) {
  const { quality } = photoCheck
  const blurRating = computeBlurRating(quality.blur)
  const brightnessRating = computeBrightnessRating(quality.brightness)

  const width = quality.width ?? null
  const height = quality.height ?? null
  const minDim = width && height ? Math.min(width, height) : null
  const isLowRes = minDim !== null && minDim < 320
  const megapixels =
    width && height ? ((width * height) / 1_000_000).toFixed(1) : null

  const diagnosticMessages = Array.from(
    new Set([
      ...(photoCheck.what_is_wrong ? [photoCheck.what_is_wrong] : []),
      ...retakeReasons,
      ...quality.spoken_reasons,
    ])
  )

  return (
    <div className="space-y-3.5">
      {/* Sharpness / Blur Meter */}
      <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 p-3">
        <div className="mb-1.5 flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs font-medium text-slate-700">
            <Aperture className="h-3.5 w-3.5 text-slate-500" />
            <span>Sharpness / Focus</span>
          </div>
          <div className="flex items-center gap-2">
            <span className="font-mono text-xs font-semibold tabular-nums text-slate-900">
              {quality.blur.toFixed(1)}
            </span>
            <span
              className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${TONE_BADGE[blurRating.tone]}`}
            >
              {blurRating.label}
            </span>
          </div>
        </div>

        {/* Track with threshold marker at 55 / 350 (~15.7%) */}
        <div className="relative h-2 w-full overflow-hidden rounded-full bg-slate-200/90">
          <div
            className={`h-full rounded-full transition-all duration-300 ${TONE_BAR[blurRating.tone]}`}
            style={{ width: `${blurRating.percent}%` }}
          />
          <div
            className="absolute top-0 bottom-0 w-0.5 bg-slate-700/60"
            style={{ left: '15.7%' }}
            title="Minimum sharpness threshold (55.0)"
          />
        </div>
        <div className="mt-1 flex items-center justify-between text-[10px] text-slate-500">
          <span>{blurRating.detail}</span>
          <span className="tabular-nums">Min: 55</span>
        </div>
      </div>

      {/* Brightness / Exposure Meter */}
      <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 p-3">
        <div className="mb-1.5 flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs font-medium text-slate-700">
            <Sun className="h-3.5 w-3.5 text-slate-500" />
            <span>Brightness / Exposure</span>
          </div>
          <div className="flex items-center gap-2">
            <span className="font-mono text-xs font-semibold tabular-nums text-slate-900">
              {Math.round(quality.brightness)}/255
            </span>
            <span
              className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${TONE_BADGE[brightnessRating.tone]}`}
            >
              {brightnessRating.label}
            </span>
          </div>
        </div>

        {/* Luminance spectrum bar with highlighted optimal window (55..232 -> 21.5%..91%) */}
        <div className="relative h-2 w-full rounded-full bg-gradient-to-r from-slate-800 via-slate-300 to-amber-100">
          {/* Optimal exposure zone overlay */}
          <div
            className="absolute top-0 bottom-0 rounded-full border border-emerald-500/40 bg-emerald-400/20"
            style={{ left: '21.5%', width: '69.5%' }}
            title="Optimal luminance window (55–232)"
          />
          {/* Live luminance marker needle */}
          <div
            className={`absolute top-1/2 h-3.5 w-2 -translate-x-1/2 -translate-y-1/2 rounded-sm border border-white shadow-sm ${TONE_BAR[brightnessRating.tone]}`}
            style={{ left: `${brightnessRating.percent}%` }}
          />
        </div>
        <div className="mt-1 flex items-center justify-between text-[10px] text-slate-500">
          <span>{brightnessRating.detail}</span>
          <span className="tabular-nums">Target: 55–232</span>
        </div>
      </div>

      {/* Resolution & Dimensions */}
      <div className="flex items-center justify-between rounded-xl border border-slate-200/80 bg-slate-50/70 px-3 py-2.5">
        <div className="flex items-center gap-1.5 text-xs font-medium text-slate-700">
          <Maximize2 className="h-3.5 w-3.5 text-slate-500" />
          <span>Resolution</span>
        </div>
        <div className="flex items-center gap-2">
          <span className="font-mono text-xs font-semibold tabular-nums text-slate-900">
            {width && height ? `${width} × ${height}` : 'Unknown'}
          </span>
          {megapixels && (
            <span className="text-[11px] tabular-nums text-slate-500">{megapixels} MP</span>
          )}
          {isLowRes ? (
            <span className="rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 text-[10px] font-semibold text-rose-700">
              Low Res
            </span>
          ) : width && height ? (
            <span className={`text-[10px] font-semibold ${TONE_TEXT.emerald}`}>OK</span>
          ) : null}
        </div>
      </div>

      {/* Quality Issues Pills */}
      <div className="space-y-1.5">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
          Automated Quality Checks
        </p>
        {quality.issues.length === 0 ? (
          <div className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50/70 px-2.5 py-1 text-xs font-medium text-emerald-800">
            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
            <span>No optical or framing defects detected</span>
          </div>
        ) : (
          <div className="flex flex-wrap gap-1.5">
            {quality.issues.map((issue) => (
              <span
                key={issue}
                className="inline-flex items-center gap-1 rounded-full border border-rose-200 bg-rose-50 px-2.5 py-0.5 text-xs font-semibold text-rose-700"
              >
                <AlertTriangle className="h-3 w-3" />
                {formatIssueLabel(issue)}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Diagnostic / Retake Explanations */}
      {diagnosticMessages.length > 0 && (
        <div className="space-y-1.5 rounded-xl border border-amber-200/90 bg-amber-50/80 p-3">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-amber-800">
            <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
            <span>Vision Diagnostics</span>
          </div>
          <ul className="space-y-1 text-xs leading-relaxed text-amber-950">
            {diagnosticMessages.map((msg, idx) => (
              <li key={idx} className="flex items-start gap-1.5">
                <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-amber-600" />
                <span>{msg}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
