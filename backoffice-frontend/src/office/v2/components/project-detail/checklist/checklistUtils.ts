import type {
  AuditDetail,
  ChatAttachment,
  FilledItem,
  ItemSource,
  ItemStatus,
  PhotoCheck,
  PointCheck,
  PointVerdict,
} from '../../../../../api/contracts'

export type ChecklistFilter =
  | 'all'
  | 'needs_attention'
  | 'complete'
  | 'installer_todo'
  | 'requested'

export interface ChecklistPointEntry {
  pointId: string
  stepNumber: number
  point: PointCheck | null
  title: string
}

export function humanizeIdentifier(raw: string): string {
  const cleaned = raw.replace(/^(pv|hp|grid)_/i, '').replace(/_/g, ' ').trim()
  if (!cleaned) return raw
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1)
}

export function buildOrderedPointEntries(audit: AuditDetail): ChecklistPointEntry[] {
  const { ordered_point_ids, points } = audit.checklist
  const seen = new Set<string>()
  const entries: ChecklistPointEntry[] = []

  for (const id of ordered_point_ids) {
    if (seen.has(id)) continue
    seen.add(id)
    const pt = points[id] ?? null
    entries.push({
      pointId: id,
      stepNumber: entries.length + 1,
      point: pt,
      title: pt?.title || humanizeIdentifier(id),
    })
  }

  for (const [id, pt] of Object.entries(points)) {
    if (seen.has(id)) continue
    seen.add(id)
    entries.push({
      pointId: id,
      stepNumber: entries.length + 1,
      point: pt,
      title: pt.title || humanizeIdentifier(id),
    })
  }

  return entries
}

export function buildImageAttachmentIndex(audit: AuditDetail): Map<string, ChatAttachment> {
  const map = new Map<string, ChatAttachment>()
  for (const msg of audit.messages) {
    for (const att of msg.attachments) {
      if (att.kind !== 'image') continue
      map.set(att.media_id, att)
      const stem = att.media_id.replace(/\.[^/.]+$/, '')
      map.set(stem, att)
      if (att.caption) {
        map.set(att.caption, att)
        map.set(att.caption.replace(/\.[^/.]+$/, ''), att)
      }
    }
  }
  return map
}

export function resolveChecklistPhotoSrc(
  file: string,
  attachmentsByKey: Map<string, ChatAttachment>
): string {
  const stem = file.replace(/\.[^/.]+$/, '')
  const matched = attachmentsByKey.get(file) ?? attachmentsByKey.get(stem)
  if (matched) return matched.thumbnail_url ?? matched.url
  if (
    file.startsWith('/') ||
    file.startsWith('http://') ||
    file.startsWith('https://') ||
    file.startsWith('data:')
  ) {
    return file
  }
  if (stem.startsWith('med_')) {
    return `/api/v1/media/${stem}`
  }
  return `/fixtures/${file}`
}

export function formatItemDisplayValue(value: unknown, displayValue?: string | null): string {
  if (displayValue && displayValue.trim().length > 0) return displayValue
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (Array.isArray(value)) {
    if (value.length === 0) return '—'
    return value.map((v) => String(v)).join(', ')
  }
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value)
    } catch {
      return String(value)
    }
  }
  return String(value)
}

export function formatRawEditableValue(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  if (Array.isArray(value)) return value.map((v) => String(v)).join(', ')
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value)
    } catch {
      return String(value)
    }
  }
  return String(value)
}

export function parseEditedValue(rawInput: string, originalValue: unknown): unknown {
  const trimmed = rawInput.trim()
  if (trimmed === '') return null
  if (typeof originalValue === 'boolean') {
    if (trimmed.toLowerCase() === 'true' || trimmed.toLowerCase() === 'yes') return true
    if (trimmed.toLowerCase() === 'false' || trimmed.toLowerCase() === 'no') return false
  }
  if (typeof originalValue === 'number') {
    const num = Number(trimmed)
    if (!Number.isNaN(num)) return num
  }
  if (Array.isArray(originalValue)) {
    return trimmed
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean)
  }
  return trimmed
}

export function pointNeedsAttention(point: PointCheck | null): boolean {
  if (!point) return false
  if (point.verdict === 'needs_more' || point.verdict === 'conflict') return true
  if (point.retake.length > 0 || point.conflicts.length > 0 || point.missing.length > 0) return true
  return Object.values(point.items).some(
    (item) => item.status === 'needs_more' || item.status === 'conflict'
  )
}

export function pointHasInstallerTodo(point: PointCheck | null): boolean {
  if (!point) return false
  return Object.values(point.items).some((item) => item.status === 'installer_todo')
}

export function entryMatchesFilter(
  entry: ChecklistPointEntry,
  filter: ChecklistFilter,
  requestedSet: Set<string>
): boolean {
  switch (filter) {
    case 'all':
      return true
    case 'needs_attention':
      return pointNeedsAttention(entry.point)
    case 'complete':
      return entry.point?.verdict === 'complete'
    case 'installer_todo':
      return pointHasInstallerTodo(entry.point)
    case 'requested':
      return requestedSet.has(entry.pointId)
  }
}

export function entryMatchesSearch(entry: ChecklistPointEntry, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (!q) return true

  if (
    entry.pointId.toLowerCase().includes(q) ||
    entry.title.toLowerCase().includes(q)
  ) {
    return true
  }

  const point = entry.point
  if (!point) return false

  if (
    point.missing.some((m) => m.toLowerCase().includes(q)) ||
    point.conflicts.some((c) => c.toLowerCase().includes(q)) ||
    point.retake.some(
      (r) => r.reason.toLowerCase().includes(q) || r.file.toLowerCase().includes(q)
    ) ||
    point.reply_text.toLowerCase().includes(q)
  ) {
    return true
  }

  for (const item of Object.values(point.items)) {
    if (item.status === 'hidden') continue
    const valStr = formatItemDisplayValue(item.value, item.display_value).toLowerCase()
    if (
      item.title.toLowerCase().includes(q) ||
      item.item_id.toLowerCase().includes(q) ||
      valStr.includes(q) ||
      (item.note ?? '').toLowerCase().includes(q) ||
      item.evidence.some(
        (ev) =>
          (ev.quote ?? '').toLowerCase().includes(q) ||
          (ev.file ?? '').toLowerCase().includes(q)
      )
    ) {
      return true
    }
  }

  return false
}

export function getVisibleItems(point: PointCheck): FilledItem[] {
  return Object.values(point.items).filter((item) => item.status !== 'hidden')
}

export function collectPointPhotos(point: PointCheck): Array<{
  file: string
  check?: PhotoCheck
  retakeReason?: string
}> {
  const checkByFile = new Map<string, PhotoCheck>()
  for (const pc of point.photo_checks) {
    checkByFile.set(pc.file, pc)
  }
  const retakeByFile = new Map<string, string>()
  for (const r of point.retake) {
    retakeByFile.set(r.file, r.reason)
  }

  const orderedFiles: string[] = []
  const seen = new Set<string>()
  const addFile = (f: string | null | undefined) => {
    if (!f || seen.has(f)) return
    seen.add(f)
    orderedFiles.push(f)
  }

  for (const pc of point.photo_checks) addFile(pc.file)
  for (const r of point.retake) addFile(r.file)
  for (const item of Object.values(point.items)) {
    if (Array.isArray(item.value)) {
      for (const v of item.value) {
        if (typeof v === 'string' && /\.(jpe?g|png|webp|gif|svg)$/i.test(v)) {
          addFile(v)
        }
      }
    }
    for (const ev of item.evidence) {
      if (ev.type === 'photo' && ev.file) addFile(ev.file)
    }
  }

  return orderedFiles.map((file) => ({
    file,
    check: checkByFile.get(file),
    retakeReason: retakeByFile.get(file),
  }))
}

export const VERDICT_META: Record<
  PointVerdict,
  { label: string; badgeClass: string; dotClass: string; borderAccent: string }
> = {
  complete: {
    label: 'Complete',
    badgeClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200',
    dotClass: 'bg-emerald-500',
    borderAccent: 'border-l-emerald-500',
  },
  needs_more: {
    label: 'Needs More',
    badgeClass: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200',
    dotClass: 'bg-amber-500',
    borderAccent: 'border-l-amber-500',
  },
  conflict: {
    label: 'Conflict',
    badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200',
    dotClass: 'bg-rose-500',
    borderAccent: 'border-l-rose-500',
  },
  skipped: {
    label: 'Skipped',
    badgeClass: 'bg-slate-100 text-slate-600 ring-1 ring-inset ring-slate-200',
    dotClass: 'bg-slate-400',
    borderAccent: 'border-l-slate-300',
  },
}

export const ITEM_STATUS_META: Record<
  ItemStatus,
  { label: string; badgeClass: string; dotClass: string }
> = {
  complete: {
    label: 'Complete',
    badgeClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200/80',
    dotClass: 'bg-emerald-500',
  },
  needs_more: {
    label: 'Needs More',
    badgeClass: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200/80',
    dotClass: 'bg-amber-500',
  },
  conflict: {
    label: 'Conflict',
    badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200/80',
    dotClass: 'bg-rose-500',
  },
  installer_todo: {
    label: 'Installer To-Do',
    badgeClass: 'bg-indigo-50 text-indigo-700 ring-1 ring-inset ring-indigo-200/80',
    dotClass: 'bg-indigo-500',
  },
  not_applicable: {
    label: 'N/A',
    badgeClass: 'bg-slate-100 text-slate-600 ring-1 ring-inset ring-slate-200/80',
    dotClass: 'bg-slate-400',
  },
  hidden: {
    label: 'Hidden',
    badgeClass: 'bg-slate-100 text-slate-500 ring-1 ring-inset ring-slate-200/80',
    dotClass: 'bg-slate-300',
  },
}

export const ITEM_SOURCE_META: Record<
  ItemSource,
  { label: string; badgeClass: string }
> = {
  ai: {
    label: 'AI',
    badgeClass: 'bg-indigo-50/70 text-indigo-700 ring-1 ring-inset ring-indigo-200/80',
  },
  installer: {
    label: 'Installer',
    badgeClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200/90',
  },
  mirrored: {
    label: 'Mirrored',
    badgeClass: 'bg-slate-100 text-slate-600 ring-1 ring-inset ring-slate-200/80',
  },
}

export const EDITABLE_ITEM_STATUSES: ItemStatus[] = [
  'complete',
  'needs_more',
  'conflict',
  'installer_todo',
  'not_applicable',
]
