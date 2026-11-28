import { useEffect, useState } from 'react'
import {
  ArrowUpRight,
  Camera,
  Check,
  ChevronDown,
  ChevronRight,
  History,
  Link2,
  Loader2,
  Mic,
  Pencil,
  Sparkles,
  Wrench,
  X,
} from 'lucide-react'
import type {
  Evidence,
  FilledItem,
  ItemStatus,
  PatchItemRequest,
  PhotoCheck,
} from '../../../../../api/contracts'
import { formatObservationLabel } from '../../../../observationLabels'
import type { ProjectNavigationIntent } from '../../../types'
import {
  EDITABLE_ITEM_STATUSES,
  ITEM_SOURCE_META,
  ITEM_STATUS_META,
  formatItemDisplayValue,
  formatRawEditableValue,
  parseEditedValue,
} from './checklistUtils'

interface ChecklistItemRowProps {
  pointId: string
  item: FilledItem
  photoChecksByFile: Map<string, PhotoCheck>
  onPatchItem: (itemId: string, req: PatchItemRequest) => Promise<void>
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
}

function getConfidenceVisuals(confidence: number, status: ItemStatus): {
  pct: number
  barClass: string
  textClass: string
} {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(confidence) ? confidence : 0))
  const pct = Math.round(clamped * 100)
  if (status === 'installer_todo' || status === 'not_applicable' || pct === 0) {
    return { pct, barClass: 'bg-slate-300', textClass: 'text-slate-400' }
  }
  if (pct >= 85) {
    return { pct, barClass: 'bg-emerald-500', textClass: 'text-emerald-700' }
  }
  if (pct >= 55) {
    return { pct, barClass: 'bg-amber-500', textClass: 'text-amber-700' }
  }
  return { pct, barClass: 'bg-rose-500', textClass: 'text-rose-700' }
}

function EvidenceChip({
  evidence,
  pointId,
  onNavigateIntent,
  muted = false,
}: {
  evidence: Evidence
  pointId: string
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
  muted?: boolean
}) {
  const hasPhoto = Boolean(evidence.file)
  const hasTurn = Boolean(evidence.turn_id) || evidence.type === 'voice'

  if (evidence.type === 'photo' && evidence.file) {
    return (
      <button
        type="button"
        onClick={() => onNavigateIntent({ tab: 'photos', photoFile: evidence.file ?? undefined })}
        className={`group inline-flex max-w-full items-center gap-1.5 rounded-lg border px-2 py-1 text-left text-[11px] transition-colors ${
          muted
            ? 'border-slate-200/80 bg-slate-50/80 text-slate-500 hover:border-slate-300 hover:bg-slate-100 hover:text-slate-700'
            : 'border-slate-200 bg-white text-slate-700 hover:border-emerald-300 hover:bg-emerald-50/50 hover:text-emerald-900'
        }`}
        title={`Inspect ${evidence.file} in Photo Gallery`}
      >
        <Camera className="h-3 w-3 shrink-0 text-slate-400 group-hover:text-emerald-600" />
        <span className="truncate font-mono text-[10.5px] font-medium">{evidence.file}</span>
        {evidence.quote && (
          <span className="truncate italic text-slate-500">“{evidence.quote}”</span>
        )}
        <ArrowUpRight className="h-3 w-3 shrink-0 text-slate-300 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-emerald-600" />
      </button>
    )
  }

  if (evidence.type === 'voice' || (!hasPhoto && hasTurn)) {
    return (
      <button
        type="button"
        onClick={() =>
          onNavigateIntent({
            tab: 'conversation',
            pointId,
            turnId: evidence.turn_id ?? undefined,
          })
        }
        className={`group inline-flex max-w-full items-center gap-1.5 rounded-lg border px-2 py-1 text-left text-[11px] transition-colors ${
          muted
            ? 'border-slate-200/80 bg-slate-50/80 text-slate-500 hover:border-slate-300 hover:bg-slate-100 hover:text-slate-700'
            : 'border-slate-200 bg-white text-slate-700 hover:border-sky-300 hover:bg-sky-50/50 hover:text-sky-900'
        }`}
        title="Jump to this turn in Agent Conversation"
      >
        <Mic className="h-3 w-3 shrink-0 text-slate-400 group-hover:text-sky-600" />
        <span className="shrink-0 font-medium text-slate-500">
          {evidence.type === 'voice' ? 'Transcript' : evidence.type}
        </span>
        {evidence.quote ? (
          <span className="truncate italic text-slate-700">“{evidence.quote}”</span>
        ) : evidence.turn_id ? (
          <span className="font-mono text-[10.5px] text-slate-500">{evidence.turn_id}</span>
        ) : null}
        <ArrowUpRight className="h-3 w-3 shrink-0 text-slate-300 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-sky-600" />
      </button>
    )
  }

  if (hasPhoto && evidence.file) {
    return (
      <button
        type="button"
        onClick={() => onNavigateIntent({ tab: 'photos', photoFile: evidence.file ?? undefined })}
        className={`group inline-flex max-w-full items-center gap-1.5 rounded-lg border px-2 py-1 text-left text-[11px] transition-colors ${
          muted
            ? 'border-slate-200/80 bg-slate-50/80 text-slate-500 hover:border-slate-300 hover:bg-slate-100'
            : 'border-slate-200 bg-white text-slate-700 hover:border-emerald-300 hover:bg-emerald-50/50 hover:text-emerald-900'
        }`}
        title={`Inspect ${evidence.file} in Photo Gallery`}
      >
        <Sparkles className="h-3 w-3 shrink-0 text-slate-400 group-hover:text-emerald-600" />
        <span className="shrink-0 font-medium capitalize text-slate-500">{evidence.type}</span>
        {evidence.quote ? (
          <span className="truncate text-slate-600">{evidence.quote}</span>
        ) : (
          <span className="truncate font-mono text-[10.5px]">{evidence.file}</span>
        )}
        <ArrowUpRight className="h-3 w-3 shrink-0 text-slate-300 group-hover:text-emerald-600" />
      </button>
    )
  }

  return (
    <span className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] text-slate-600">
      <Link2 className="h-3 w-3 shrink-0 text-slate-400" />
      <span className="shrink-0 font-medium capitalize text-slate-500">{evidence.type}</span>
      {evidence.quote && <span className="truncate italic">“{evidence.quote}”</span>}
    </span>
  )
}

export function ChecklistItemRow({
  pointId,
  item,
  photoChecksByFile,
  onPatchItem,
  onNavigateIntent,
}: ChecklistItemRowProps) {
  const [editing, setEditing] = useState(false)
  const [rawValue, setRawValue] = useState(() => formatRawEditableValue(item.value))
  const [displayValue, setDisplayValue] = useState(() => item.display_value ?? '')
  const [status, setStatus] = useState<ItemStatus>(item.status)
  const [note, setNote] = useState(() => item.note ?? '')
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [justSaved, setJustSaved] = useState(false)
  const [showSuperseded, setShowSuperseded] = useState(false)

  useEffect(() => {
    if (!editing) {
      setRawValue(formatRawEditableValue(item.value))
      setDisplayValue(item.display_value ?? '')
      setStatus(item.status)
      setNote(item.note ?? '')
    }
  }, [editing, item.value, item.display_value, item.status, item.note])

  useEffect(() => {
    if (!justSaved) return
    const timer = window.setTimeout(() => setJustSaved(false), 2400)
    return () => window.clearTimeout(timer)
  }, [justSaved])

  const statusMeta = ITEM_STATUS_META[item.status]
  const sourceMeta = ITEM_SOURCE_META[item.source]
  const confidence = getConfidenceVisuals(item.confidence, item.status)

  // Gather AI photo observations tied to photo files referenced by this item
  const observations: Array<{ id: string; keyLabel: string; valueLabel: string }> = []
  const seenObs = new Set<string>()
  const linkedPhotoFiles = new Set<string>()
  if (Array.isArray(item.value)) {
    for (const v of item.value) {
      if (typeof v === 'string' && photoChecksByFile.has(v)) linkedPhotoFiles.add(v)
    }
  }
  for (const ev of item.evidence) {
    if (ev.file && photoChecksByFile.has(ev.file)) linkedPhotoFiles.add(ev.file)
  }
  for (const file of linkedPhotoFiles) {
    const pc = photoChecksByFile.get(file)
    if (!pc) continue
    for (const obs of pc.observations) {
      const formatted = formatObservationLabel(obs)
      if (!formatted) continue
      const key = `${formatted.keyLabel}:${formatted.valueLabel}`
      if (seenObs.has(key)) continue
      seenObs.add(key)
      observations.push({ id: key, ...formatted })
    }
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault()
    setSaving(true)
    setSaveError(null)
    try {
      const parsedVal = parseEditedValue(rawValue, item.value)
      const trimmedDisplay = displayValue.trim()
      const trimmedNote = note.trim()
      const req: PatchItemRequest = {
        value: parsedVal,
        display_value: trimmedDisplay.length > 0 ? trimmedDisplay : rawValue.trim() || null,
        status,
        note: trimmedNote.length > 0 ? trimmedNote : null,
      }
      await onPatchItem(item.item_id, req)
      setEditing(false)
      setJustSaved(true)
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Failed to save override')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className={`group/row px-4 py-3 transition-colors ${
        editing ? 'bg-slate-50/90' : 'hover:bg-slate-50/50'
      }`}
    >
      {/* Top Grid Row */}
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
        {/* Left: Item Title & Value */}
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-medium text-slate-500">{item.title}</span>
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${statusMeta.badgeClass}`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${statusMeta.dotClass}`} />
              {statusMeta.label}
            </span>
            <span
              className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${sourceMeta.badgeClass}`}
              title={`Source: ${sourceMeta.label}`}
            >
              {item.source === 'installer' ? (
                <Wrench className="h-2.5 w-2.5" />
              ) : item.source === 'ai' ? (
                <Sparkles className="h-2.5 w-2.5" />
              ) : (
                <Link2 className="h-2.5 w-2.5" />
              )}
              {sourceMeta.label}
            </span>
            {justSaved && (
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10.5px] font-semibold text-emerald-700 ring-1 ring-inset ring-emerald-200">
                <Check className="h-2.5 w-2.5" />
                Saved
              </span>
            )}
          </div>

          <p className="text-sm font-semibold text-slate-900">
            {formatItemDisplayValue(item.value, item.display_value)}
          </p>
        </div>

        {/* Right: Confidence Meter + Edit Action */}
        <div className="flex shrink-0 items-center gap-3 self-start">
          {/* Micro Confidence Meter */}
          <div
            className="flex items-center gap-2"
            title={`AI confidence: ${confidence.pct}%`}
          >
            <div className="h-1.5 w-16 overflow-hidden rounded-full bg-slate-100">
              <div
                className={`h-full rounded-full transition-all ${confidence.barClass}`}
                style={{ width: `${confidence.pct}%` }}
              />
            </div>
            <span className={`w-8 text-right text-[11px] font-semibold tabular-nums ${confidence.textClass}`}>
              {confidence.pct}%
            </span>
          </div>

          {/* Inline Edit Button */}
          {!editing && (
            <button
              type="button"
              onClick={() => {
                setSaveError(null)
                setEditing(true)
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-600 transition-colors hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900"
            >
              <Pencil className="h-3 w-3 text-slate-400" />
              Edit
            </button>
          )}
        </div>
      </div>

      {/* Observation Fact Pills */}
      {observations.length > 0 && !editing && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {observations.map((obs) => (
            <span
              key={obs.id}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200/80 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-700"
            >
              <span className="font-medium text-slate-500">{obs.keyLabel}:</span>
              <span className="font-medium text-slate-800">{obs.valueLabel}</span>
            </span>
          ))}
        </div>
      )}

      {/* Item Note */}
      {item.note && !editing && (
        <div className="mt-2 rounded-lg border border-amber-200/70 bg-amber-50/70 px-2.5 py-1.5 text-xs text-amber-900">
          {item.note}
        </div>
      )}

      {/* Clickable Evidence Chips + Superseded Toggle */}
      {(item.evidence.length > 0 || item.superseded.length > 0) && !editing && (
        <div className="mt-2.5 space-y-1.5">
          <div className="flex flex-wrap items-center gap-1.5">
            {item.evidence.map((ev, idx) => (
              <EvidenceChip
                key={`${ev.type}-${ev.file ?? ev.turn_id ?? idx}-${idx}`}
                evidence={ev}
                pointId={pointId}
                onNavigateIntent={onNavigateIntent}
              />
            ))}

            {item.superseded.length > 0 && (
              <button
                type="button"
                onClick={() => setShowSuperseded((prev) => !prev)}
                className="inline-flex items-center gap-1 rounded-lg border border-dashed border-slate-300 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-500 transition-colors hover:border-slate-400 hover:text-slate-700"
              >
                <History className="h-3 w-3" />
                <span>
                  {item.superseded.length} superseded
                </span>
                {showSuperseded ? (
                  <ChevronDown className="h-3 w-3" />
                ) : (
                  <ChevronRight className="h-3 w-3" />
                )}
              </button>
            )}
          </div>

          {showSuperseded && item.superseded.length > 0 && (
            <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50/70 p-2.5">
              <p className="mb-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-slate-400">
                Superseded Evidence History
              </p>
              <div className="flex flex-wrap gap-1.5">
                {item.superseded.map((ev, idx) => (
                  <EvidenceChip
                    key={`sup-${ev.type}-${ev.file ?? ev.turn_id ?? idx}-${idx}`}
                    evidence={ev}
                    pointId={pointId}
                    onNavigateIntent={onNavigateIntent}
                    muted
                  />
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Crisp Inline Edit / Installer Override Form */}
      {editing && (
        <form
          onSubmit={(e) => void handleSave(e)}
          className="mt-3 space-y-3 rounded-xl border border-slate-200 bg-white p-3.5 shadow-xs"
        >
          <div className="flex items-center justify-between gap-2 border-b border-slate-100 pb-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
              <Wrench className="h-3.5 w-3.5 text-emerald-600" />
              <span>Installer Override</span>
              <span className="font-mono text-[10.5px] font-normal text-slate-400">
                {item.item_id}
              </span>
            </div>
            <button
              type="button"
              onClick={() => setEditing(false)}
              disabled={saving}
              aria-label="Cancel editing"
              className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600 disabled:opacity-50"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-slate-600">Value</span>
              <input
                type="text"
                value={rawValue}
                onChange={(e) => setRawValue(e.target.value)}
                disabled={saving}
                placeholder="Enter value..."
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none disabled:bg-slate-50"
              />
            </label>

            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-slate-600">
                Display Label <span className="text-slate-400">(optional)</span>
              </span>
              <input
                type="text"
                value={displayValue}
                onChange={(e) => setDisplayValue(e.target.value)}
                disabled={saving}
                placeholder="Formatted display text..."
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none disabled:bg-slate-50"
              />
            </label>

            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-slate-600">Status</span>
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value as ItemStatus)}
                disabled={saving}
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-900 focus:border-slate-900 focus:outline-none disabled:bg-slate-50"
              >
                {EDITABLE_ITEM_STATUSES.map((st) => (
                  <option key={st} value={st}>
                    {ITEM_STATUS_META[st].label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <label className="block space-y-1">
            <span className="text-[11px] font-medium text-slate-600">
              Override Note <span className="text-slate-400">(optional)</span>
            </span>
            <input
              type="text"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              disabled={saving}
              placeholder="Explain why this value or status was updated..."
              className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none disabled:bg-slate-50"
            />
          </label>

          {saveError && (
            <p className="rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-xs text-rose-700">
              {saveError}
            </p>
          )}

          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={() => setEditing(false)}
              disabled={saving}
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {saving ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Saving...
                </>
              ) : (
                <>
                  <Check className="h-3.5 w-3.5" />
                  Save Override
                </>
              )}
            </button>
          </div>
        </form>
      )}
    </div>
  )
}
