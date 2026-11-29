import { AlertTriangle, CheckCircle2, Maximize2 } from 'lucide-react'
import type { PhotoCheck } from '../../../../../api/contracts'
import { formatIssueLabel } from './photoAggregation'

interface QualityMetersProps {
  photoCheck: PhotoCheck
  retakeReasons?: string[]
}

const TONE_TEXT = {
  emerald: 'text-emerald-700',
  amber: 'text-amber-700',
  rose: 'text-rose-700',
} as const

export function QualityMeters({ photoCheck, retakeReasons = [] }: QualityMetersProps) {
  const { quality } = photoCheck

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
