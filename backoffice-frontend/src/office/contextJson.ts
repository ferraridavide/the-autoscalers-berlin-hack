import type {
  AuditDetail,
  AuditExportPayload,
  AuditStatus,
  Evidence,
  ExportMediaItem,
  ItemStatus,
} from '../api/contracts'

export interface ContextJsonItem {
  title?: string
  point_id?: string
  value: unknown
  display_value?: string | null
  status: 'filled' | 'missing' | 'conflict' | 'needs human' | 'not_applicable'
  raw_status?: ItemStatus
  source?: string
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
    flag_id?: string
    level: string
    text: string
    needs_site_visit?: boolean
    item_ids?: string[]
    guidance_url?: string | null
  }>
}

const CLOSED_AUDIT_STATUSES: ReadonlySet<AuditStatus> = new Set<AuditStatus>([
  'approved',
  'call',
  'call_confirmed',
  'visit',
])

/**
 * Returns true when every step of a self-guided (`homeowner`) or bulk-upload
 * (`bulk_upload`) audit is complete and the full dataset is ready to export.
 */
export function areAllAuditStepsComplete(audit: AuditDetail): boolean {
  if (CLOSED_AUDIT_STATUSES.has(audit.status)) return true

  const points = Object.values(audit.checklist.points)
  if (audit.mode === 'bulk_upload') {
    if (audit.status !== 'submitted' || points.length === 0) return false
    for (const pt of points) {
      if (pt.verdict === 'needs_more' || pt.verdict === 'conflict') return false
      if (pt.verdict !== 'complete' && pt.retake.length > 0) return false
      for (const item of Object.values(pt.items)) {
        if (
          item.status === 'needs_more' ||
          item.status === 'conflict' ||
          item.status === 'installer_todo'
        ) {
          return false
        }
      }
    }
    return true
  }

  // Self-guided (homeowner) mode: all interactive steps finish when status becomes `submitted`.
  if (audit.status === 'submitted') return true
  if (
    audit.status === 'pending_contact' ||
    audit.status === 'more_requested' ||
    audit.status === 'call_rejected'
  ) {
    return false
  }

  const summary = audit.session.checklist_summary
  const effectiveTotal = Math.max(0, summary.total_points - (summary.skipped_points ?? 0))
  return (
    effectiveTotal > 0 &&
    summary.completed_points >= effectiveTotal &&
    summary.needs_more_points === 0 &&
    summary.conflict_points === 0 &&
    summary.pending_retakes === 0
  )
}

function mapItemStatus(status: ItemStatus): ContextJsonItem['status'] {
  if (status === 'needs_more') return 'missing'
  if (status === 'conflict') return 'conflict'
  if (status === 'installer_todo') return 'needs human'
  if (status === 'not_applicable') return 'not_applicable'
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

  const orderedIds = [...audit.checklist.ordered_point_ids]
  for (const pid of Object.keys(audit.checklist.points)) {
    if (!orderedIds.includes(pid)) orderedIds.push(pid)
  }

  for (const pid of orderedIds) {
    const point = audit.checklist.points[pid]
    if (!point) continue
    for (const item of Object.values(point.items)) {
      if (item.status === 'hidden') continue
      const entry: ContextJsonItem = {
        title: item.title,
        point_id: point.point_id,
        value: item.value ?? null,
        status: mapItemStatus(item.status),
        raw_status: item.status,
        source: item.source,
      }
      if (item.display_value != null) {
        entry.display_value = item.display_value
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
    flag_id: f.flag_id,
    level: f.level,
    text: f.text,
    ...(f.needs_site_visit ? { needs_site_visit: true } : {}),
    ...(f.item_ids.length > 0 ? { item_ids: f.item_ids } : {}),
    ...(f.guidance_url ? { guidance_url: f.guidance_url } : {}),
  }))

  return { items, flags }
}

/**
 * Builds the complete audit export JSON client-side (used in mock mode and as fallback).
 */
export function buildCompleteAuditExport(audit: AuditDetail): AuditExportPayload {
  const mediaById = new Map<string, ExportMediaItem>()
  const voiceTranscriptions: Array<Record<string, unknown>> = []

  for (const msg of audit.messages) {
    for (const att of msg.attachments) {
      if (!mediaById.has(att.media_id)) {
        mediaById.set(att.media_id, {
          media_id: att.media_id,
          kind: att.kind,
          role: att.role ?? null,
          uploaded_by: msg.sender.role,
          original_filename: att.caption ?? null,
          mime_type: att.mime_type,
          url: att.url,
          thumbnail_url: att.thumbnail_url ?? null,
          size_bytes: 0,
          width: att.width ?? null,
          height: att.height ?? null,
          duration_seconds: att.duration_seconds ?? null,
          sha256: '',
          created_at: msg.created_at,
        })
      }
      if (att.kind === 'audio' && (att.transcript || att.transcription_status)) {
        voiceTranscriptions.push({
          media_id: att.media_id,
          message_id: msg.message_id,
          audit_id: audit.audit_id,
          thread_id: audit.thread_id,
          audio_url: att.url,
          mime_type: att.mime_type,
          duration_seconds: att.duration_seconds ?? null,
          status: att.transcription_status ?? 'completed',
          text: att.transcript ?? null,
          created_at: msg.created_at,
        })
      }
    }
  }

  const media = Array.from(mediaById.values())
  const summary = audit.session.checklist_summary
  const checklistOutput = buildContextOutputJson(audit)

  return {
    export_version: '1.0',
    exported_at: new Date().toISOString(),
    audit_id: audit.audit_id,
    mode: audit.mode,
    status: audit.status,
    all_steps_complete: areAllAuditStepsComplete(audit),
    summary: {
      address: audit.address,
      homeowner_name: audit.homeowner_name ?? null,
      homeowner_phone: audit.homeowner_phone,
      total_points: summary.total_points,
      completed_points: summary.completed_points,
      skipped_points: summary.skipped_points,
      needs_more_points: summary.needs_more_points,
      conflict_points: summary.conflict_points,
      pending_retakes: summary.pending_retakes,
      flags_count: audit.flags.length,
      high_flags_count: audit.flags.filter((f) => f.level === 'high').length,
      messages_count: audit.messages.length,
      media_count: media.length,
      voice_transcriptions_count: voiceTranscriptions.length,
      scenes3d_count: 0,
    },
    audit,
    checklist_output: checklistOutput as unknown as Record<string, unknown>,
    media,
    voice_transcriptions: voiceTranscriptions,
    scenes3d: [],
  }
}

export function buildAuditExportFilename(
  audit: Pick<AuditDetail, 'address' | 'audit_id'>,
  suffix = ''
): string {
  const slug = audit.address
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48)
  const safeId = audit.audit_id.replace(/[^a-zA-Z0-9_-]+/g, '').slice(0, 32) || 'audit'
  const base = slug ? `site_audit_${slug}_${safeId}` : `site_audit_${safeId}`
  return suffix ? `${base}_${suffix}.json` : `${base}.json`
}

export function downloadJsonFile(data: unknown, filename: string): void {
  const jsonText = JSON.stringify(data, null, 2)
  const blob = new Blob([jsonText], { type: 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
