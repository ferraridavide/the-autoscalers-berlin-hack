import type { AuditDetail, Evidence, ItemStatus } from '../api/contracts'

export interface ContextJsonItem {
  value: unknown
  status: 'filled' | 'missing' | 'conflict' | 'needs human'
  confidence?: number
  evidence?: Array<{
    type: 'photo' | 'transcript' | string
    file?: string
    quote?: string
    turn_id?: string
  }>
  note?: string
}

export interface ContextJsonOutput {
  items: Record<string, ContextJsonItem>
  flags: Array<{
    level: string
    text: string
    needs_site_visit?: boolean
    item_ids?: string[]
  }>
}

function mapItemStatus(status: ItemStatus): ContextJsonItem['status'] {
  if (status === 'needs_more') return 'missing'
  if (status === 'conflict') return 'conflict'
  if (status === 'installer_todo') return 'needs human'
  return 'filled'
}

function mapEvidence(ev: Evidence): NonNullable<ContextJsonItem['evidence']>[number] {
  const entry: NonNullable<ContextJsonItem['evidence']>[number] = {
    type: ev.type === 'voice' ? 'transcript' : ev.type,
  }
  if (ev.file) entry.file = ev.file
  if (ev.quote) entry.quote = ev.quote
  if (ev.turn_id) entry.turn_id = ev.turn_id
  return entry
}

export function buildContextOutputJson(audit: AuditDetail): ContextJsonOutput {
  const items: Record<string, ContextJsonItem> = {}

  for (const point of Object.values(audit.checklist.points)) {
    for (const item of Object.values(point.items)) {
      const entry: ContextJsonItem = {
        value: item.value ?? null,
        status: mapItemStatus(item.status),
      }
      if (item.confidence > 0) {
        entry.confidence = Number(item.confidence.toFixed(2))
      }
      if (item.evidence.length > 0) {
        entry.evidence = item.evidence.map(mapEvidence)
      }
      if (item.note) {
        entry.note = item.note
      }
      items[item.item_id] = entry
    }
  }

  const flags = audit.flags.map((f) => ({
    level: f.level,
    text: f.text,
    ...(f.needs_site_visit ? { needs_site_visit: true } : {}),
    ...(f.item_ids.length > 0 ? { item_ids: f.item_ids } : {}),
  }))

  return { items, flags }
}
