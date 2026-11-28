import {
  AlertTriangle,
  CheckCircle2,
  Crosshair,
  ShieldAlert,
  Sparkles,
  XCircle,
} from 'lucide-react'
import {
  formatIssueLabel,
  formatPhotoRoleMeta,
  formatSlotLabel,
  type GalleryPhoto,
} from './photoAggregation'

interface CardAnnotationOverlayProps {
  photo: GalleryPhoto
}

/**
 * Minimal, crisp technical HUD overlay rendered on gallery grid cards
 * when "Show Annotations on Cards" is toggled ON.
 */
export function CardAnnotationOverlay({ photo }: CardAnnotationOverlayProps) {
  const pc = photo.photoCheck
  const roleMeta = formatPhotoRoleMeta(photo.role)
  const slotLabel = pc?.slot_part_id ? formatSlotLabel(pc.slot_part_id) : roleMeta.shortLabel
  const slotConfPct = pc ? Math.round(pc.slot_confidence * 100) : null
  const previewObs = photo.observations.slice(0, 2)
  const extraObsCount = Math.max(0, photo.observations.length - previewObs.length)

  return (
    <div className="pointer-events-none absolute inset-0 flex flex-col justify-between p-2.5">
      {/* Top row: Slot badge + Target/Quality status */}
      <div className="flex items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1">
          <span className="inline-flex items-center gap-1 rounded-md border border-white/15 bg-slate-950/75 px-2 py-0.5 text-[10px] font-semibold tracking-tight text-white backdrop-blur-md">
            <Crosshair className="h-2.5 w-2.5 text-emerald-400" />
            <span className="max-w-[140px] truncate">{slotLabel}</span>
            {slotConfPct !== null && (
              <span className="font-mono text-[10px] font-medium tabular-nums text-slate-300">
                {slotConfPct}%
              </span>
            )}
          </span>
          {photo.isAnnotatedRetake && (
            <span className="rounded-md border border-indigo-400/40 bg-indigo-600/90 px-1.5 py-0.5 text-[10px] font-semibold text-white backdrop-blur-md">
              Annotated
            </span>
          )}
          {photo.isReference && (
            <span className="rounded-md border border-white/15 bg-slate-800/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-200 backdrop-blur-md">
              Ref
            </span>
          )}
        </div>

        {/* Status pill / quality dot */}
        {pc ? (
          <span
            className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold backdrop-blur-md ${
              photo.isVerifiedClear
                ? 'border-emerald-400/40 bg-emerald-950/75 text-emerald-200'
                : !pc.on_target
                  ? 'border-rose-400/50 bg-rose-950/85 text-rose-200'
                  : 'border-amber-400/50 bg-amber-950/85 text-amber-200'
            }`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                photo.isVerifiedClear
                  ? 'bg-emerald-400'
                  : !pc.on_target
                    ? 'bg-rose-400'
                    : 'bg-amber-400'
              }`}
            />
            {photo.isVerifiedClear ? 'Clear' : !pc.on_target ? 'Off-Target' : 'Retake'}
          </span>
        ) : photo.retakeReasons.length > 0 ? (
          <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-amber-400/50 bg-amber-950/85 px-2 py-0.5 text-[10px] font-semibold text-amber-200 backdrop-blur-md">
            <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />
            Retake
          </span>
        ) : null}
      </div>

      {/* Bottom row: Observation tags + high-flag/issue warning strip */}
      <div className="space-y-1.5">
        {previewObs.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {previewObs.map((obs) => (
              <span
                key={obs.id}
                className="inline-flex max-w-full items-center gap-1 rounded-md border border-white/15 bg-slate-950/75 px-1.5 py-0.5 text-[10px] text-slate-100 backdrop-blur-md"
              >
                <span className="truncate text-slate-300">{obs.keyLabel}:</span>
                <span className="truncate font-semibold text-white">{obs.valueLabel}</span>
              </span>
            ))}
            {extraObsCount > 0 && (
              <span className="inline-flex items-center rounded-md border border-white/15 bg-slate-950/75 px-1.5 py-0.5 font-mono text-[10px] font-semibold tabular-nums text-emerald-300 backdrop-blur-md">
                +{extraObsCount}
              </span>
            )}
          </div>
        )}

        {photo.linkedFlags.some((f) => f.level === 'high') ? (
          <div className="flex items-center gap-1.5 rounded-md border border-rose-400/40 bg-rose-950/85 px-2 py-1 text-[10px] font-semibold text-rose-100 backdrop-blur-md">
            <ShieldAlert className="h-3 w-3 shrink-0 text-rose-300" />
            <span className="truncate">
              {photo.linkedFlags.find((f) => f.level === 'high')?.text}
            </span>
          </div>
        ) : pc && (!pc.clear || !pc.on_target || pc.quality.issues.length > 0) ? (
          <div className="flex items-center gap-1.5 rounded-md border border-amber-400/40 bg-slate-950/80 px-2 py-1 text-[10px] font-medium text-amber-200 backdrop-blur-md">
            <AlertTriangle className="h-3 w-3 shrink-0 text-amber-400" />
            <span className="truncate">
              {pc.what_is_wrong ||
                (pc.quality.issues.length > 0
                  ? pc.quality.issues.map(formatIssueLabel).join(' · ')
                  : 'Quality review needed')}
            </span>
          </div>
        ) : null}
      </div>
    </div>
  )
}

interface LightboxAnnotationHUDProps {
  photo: GalleryPhoto
  selectedObservationId: string | null
  onSelectObservation: (obsId: string) => void
}

/**
 * Non-destructive technical CV callout HUD layered over the Lightbox canvas.
 * Arranges callout tags along the perimeter so the central photographic subject stays unobstructed.
 */
export function LightboxAnnotationHUD({
  photo,
  selectedObservationId,
  onSelectObservation,
}: LightboxAnnotationHUDProps) {
  const pc = photo.photoCheck
  const roleMeta = formatPhotoRoleMeta(photo.role)
  const slotLabel = pc?.slot_part_id ? formatSlotLabel(pc.slot_part_id) : roleMeta.label
  const slotConfPct = pc ? Math.round(pc.slot_confidence * 100) : null

  const diagnosticBanner =
    photo.retakeReasons[0] ??
    pc?.what_is_wrong ??
    pc?.quality.spoken_reasons[0] ??
    (pc && !pc.on_target
      ? 'Subject does not match the expected checklist target slot.'
      : pc && !pc.clear
        ? 'Photo did not pass automated clarity checks.'
        : null)

  // Split observations between right column and bottom-left column along the perimeter
  const rightCallouts = photo.observations.slice(0, 4)
  const leftCallouts = photo.observations.slice(4, 8)

  return (
    <div className="pointer-events-none absolute inset-0 z-10 flex flex-col justify-between p-4 sm:p-5">
      {/* Subtle viewfinder corner reticles */}
      <div className="pointer-events-none absolute top-3 left-3 h-5 w-5 border-t-2 border-l-2 border-white/30" />
      <div className="pointer-events-none absolute top-3 right-3 h-5 w-5 border-t-2 border-r-2 border-white/30" />
      <div className="pointer-events-none absolute bottom-3 left-3 h-5 w-5 border-b-2 border-l-2 border-white/30" />
      <div className="pointer-events-none absolute right-3 bottom-3 h-5 w-5 border-r-2 border-b-2 border-white/30" />

      {/* TOP PERIMETER: Classification Reticle (Left) + Observation Callouts (Right) */}
      <div className="flex items-start justify-between gap-4">
        {/* Top-Left Target Classification Reticle Pill */}
        <div className="pointer-events-auto flex flex-col gap-1.5">
          <div className="inline-flex flex-wrap items-center gap-2 rounded-xl border border-white/15 bg-slate-950/80 px-3 py-2 text-xs text-white shadow-lg backdrop-blur-md">
            <div className="flex items-center gap-1.5">
              <Crosshair
                className={`h-3.5 w-3.5 ${
                  pc ? (pc.on_target ? 'text-emerald-400' : 'text-rose-400') : 'text-sky-400'
                }`}
              />
              <span className="font-semibold tracking-tight">{slotLabel}</span>
            </div>

            {slotConfPct !== null && (
              <span className="rounded bg-white/10 px-1.5 py-0.5 font-mono text-[11px] font-semibold tabular-nums text-slate-200">
                {slotConfPct}%
              </span>
            )}

            {pc ? (
              pc.on_target ? (
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-400/40 bg-emerald-500/20 px-2 py-0.5 text-[10px] font-bold tracking-wider uppercase text-emerald-300">
                  <CheckCircle2 className="h-3 w-3" />
                  ON TARGET
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 rounded-full border border-rose-400/50 bg-rose-500/25 px-2 py-0.5 text-[10px] font-bold tracking-wider uppercase text-rose-200">
                  <XCircle className="h-3 w-3" />
                  OFF TARGET
                </span>
              )
            ) : (
              <span
                className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${roleMeta.darkBadgeClass}`}
              >
                {roleMeta.label}
              </span>
            )}
          </div>

          {/* Left-edge overflow observation callouts (for photos with >4 observations) */}
          {leftCallouts.length > 0 && (
            <div className="mt-1 flex flex-col items-start gap-1.5">
              {leftCallouts.map((obs) => {
                const isSelected = selectedObservationId === obs.id
                const confPct = Math.round(obs.confidence * 100)
                return (
                  <button
                    key={obs.id}
                    type="button"
                    onClick={() => onSelectObservation(obs.id)}
                    className={`pointer-events-auto group flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-[11px] shadow-md backdrop-blur-md transition-all ${
                      isSelected
                        ? 'border-emerald-400 bg-emerald-950/90 text-white ring-2 ring-emerald-400/40'
                        : 'border-white/15 bg-slate-950/75 text-slate-100 hover:border-white/35 hover:bg-slate-900/90'
                    }`}
                  >
                    <span
                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                        isSelected ? 'bg-emerald-400' : 'bg-sky-400'
                      }`}
                    />
                    <span className="text-slate-300">{obs.keyLabel}:</span>
                    <span className="font-semibold text-white">{obs.valueLabel}</span>
                    <span className="font-mono text-[10px] tabular-nums text-emerald-300">
                      · {confPct}%
                    </span>
                  </button>
                )
              })}
            </div>
          )}
        </div>

        {/* Top-Right Structured Observation Callout Stack */}
        {rightCallouts.length > 0 && (
          <div className="flex max-w-[46%] flex-col items-end gap-1.5">
            <div className="inline-flex items-center gap-1 rounded-md bg-slate-950/65 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-slate-300 backdrop-blur-sm">
              <Sparkles className="h-2.5 w-2.5 text-emerald-400" />
              <span>AI Callouts ({photo.observations.length})</span>
            </div>
            {rightCallouts.map((obs) => {
              const isSelected = selectedObservationId === obs.id
              const confPct = Math.round(obs.confidence * 100)
              return (
                <button
                  key={obs.id}
                  type="button"
                  onClick={() => onSelectObservation(obs.id)}
                  className={`pointer-events-auto group flex max-w-full items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-[11px] shadow-md backdrop-blur-md transition-all ${
                    isSelected
                      ? 'border-emerald-400 bg-emerald-950/90 text-white ring-2 ring-emerald-400/40'
                      : 'border-white/15 bg-slate-950/75 text-slate-100 hover:border-white/35 hover:bg-slate-900/90'
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                      isSelected ? 'bg-emerald-400' : 'bg-sky-400'
                    }`}
                  />
                  <span className="truncate text-slate-300">{obs.keyLabel}:</span>
                  <span className="truncate font-semibold text-white">{obs.valueLabel}</span>
                  <span className="shrink-0 font-mono text-[10px] tabular-nums text-emerald-300">
                    · {confPct}%
                  </span>
                </button>
              )
            })}
          </div>
        )}
      </div>

      {/* BOTTOM PERIMETER: Diagnostic / Retake Banner */}
      <div className="flex flex-col gap-2">
        {diagnosticBanner && (
          <div className="pointer-events-auto flex items-start gap-2.5 rounded-xl border border-rose-400/40 bg-rose-950/85 px-3.5 py-2.5 text-xs text-rose-50 shadow-lg backdrop-blur-md">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" />
            <div className="min-w-0 flex-1 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-white">
                  {pc && !pc.on_target ? 'Off-Target Diagnostic' : 'Quality / Retake Diagnostic'}
                </span>
                {pc &&
                  pc.quality.issues.map((issue) => (
                    <span
                      key={issue}
                      className="rounded bg-rose-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-rose-100"
                    >
                      {formatIssueLabel(issue)}
                    </span>
                  ))}
              </div>
              <p className="leading-snug text-rose-100/95">{diagnosticBanner}</p>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
