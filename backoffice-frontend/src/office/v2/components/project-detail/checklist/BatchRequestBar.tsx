import { useState } from 'react'
import { ArrowRight, CheckSquare, Loader2, X } from 'lucide-react'

interface BatchRequestBarProps {
  selectedPoints: Array<{ pointId: string; title: string }>
  onClear: () => void
  onSubmit: (pointIds: string[], note?: string) => Promise<void>
}

export function BatchRequestBar({
  selectedPoints,
  onClear,
  onSubmit,
}: BatchRequestBarProps) {
  const [note, setNote] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (selectedPoints.length === 0) return null

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (selectedPoints.length === 0 || submitting) return
    setSubmitting(true)
    setError(null)
    try {
      await onSubmit(
        selectedPoints.map((p) => p.pointId),
        note.trim() || undefined
      )
      setNote('')
      onClear()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to request follow-up')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="sticky bottom-4 z-20 mx-auto max-w-4xl px-2 pt-2">
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="rounded-2xl border border-slate-700/80 bg-slate-900/95 p-3 text-white shadow-2xl backdrop-blur-md"
      >
        <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center">
          {/* Selection Count & Clear */}
          <div className="flex shrink-0 items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500/20 px-2.5 py-1.5 text-xs font-semibold tabular-nums text-emerald-300 ring-1 ring-inset ring-emerald-400/30">
              <CheckSquare className="h-3.5 w-3.5" />
              {selectedPoints.length} {selectedPoints.length === 1 ? 'point' : 'points'}
            </span>
            <button
              type="button"
              onClick={onClear}
              disabled={submitting}
              aria-label="Clear selected checklist points"
              className="rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-white/10 hover:text-white disabled:opacity-50"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          {/* Optional Note Input */}
          <div className="min-w-0 flex-1">
            <input
              type="text"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              disabled={submitting}
              placeholder="Optional note for homeowner (e.g. please turn on hallway light for cabinet photo)..."
              className="w-full rounded-xl border border-slate-700 bg-slate-800/90 px-3 py-2 text-xs text-white placeholder:text-slate-400 focus:border-emerald-400 focus:outline-none disabled:opacity-60"
            />
          </div>

          {/* Submit CTA */}
          <button
            type="submit"
            disabled={submitting}
            className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-xl bg-emerald-500 px-4 py-2 text-xs font-semibold text-slate-950 transition-colors hover:bg-emerald-400 disabled:opacity-60"
          >
            {submitting ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Sending...
              </>
            ) : (
              <>
                Request Follow-up
                <ArrowRight className="h-3.5 w-3.5" />
              </>
            )}
          </button>
        </div>

        {/* Selected Point Chips Preview */}
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          {selectedPoints.slice(0, 5).map((pt) => (
            <span
              key={pt.pointId}
              className="rounded-md bg-white/10 px-2 py-0.5 text-[10.5px] font-medium text-slate-200"
            >
              {pt.title}
            </span>
          ))}
          {selectedPoints.length > 5 && (
            <span className="text-[10.5px] text-slate-400">
              +{selectedPoints.length - 5} more
            </span>
          )}
        </div>

        {error && (
          <p className="mt-2 rounded-lg bg-rose-500/20 px-2.5 py-1.5 text-xs text-rose-200 ring-1 ring-inset ring-rose-400/30">
            {error}
          </p>
        )}
      </form>
    </div>
  )
}
