import type {
  AttachmentRole,
  AuditDetail,
  ChatAttachment,
  Flag,
  Observation,
  PhotoCheck,
  PointVerdict,
  SenderRole,
} from '../../../../../api/contracts'
import { formatObservationLabel } from '../../../../observationLabels'

export type GalleryFilterKey =
  | 'all'
  | 'needs_retake'
  | 'verified_clear'
  | 'off_target'
  | 'annotated_retake'
  | 'warnings'

export interface FormattedObservation {
  id: string
  index: number
  key: string
  keyLabel: string
  valueLabel: string
  confidence: number
  raw: Observation
}

export interface LinkedChecklistItem {
  itemId: string
  title: string
  status: string
  superseded?: boolean
  note?: string | null
}

export interface GalleryPhoto {
  /** Stable unique React key */
  id: string
  /** Canonical filename / media identifier used for focus matching & cross-tab linking */
  file: string
  /** Stem without extension for matching media_id or caption */
  stem: string
  /** Full-resolution URL for lightbox inspection */
  fullUrl: string
  /** Fast thumbnail URL for grid cards */
  thumbnailUrl: string
  /** Linked checklist point ID (if known) */
  pointId: string | null
  /** Human-readable checklist point title */
  pointTitle: string
  /** Verdict of the linked checklist point */
  pointVerdict: PointVerdict | null
  /** Full AI Vision PhotoCheck telemetry (null for reference examples / unanalyzed attachments) */
  photoCheck: PhotoCheck | null
  /** Attachment role (homeowner_photo, annotated_retake, reference_example, etc.) */
  role: AttachmentRole
  /** Human-readable observations formatted via observationLabels.ts */
  observations: FormattedObservation[]
  /** Explicit retake request reasons referencing this photo */
  retakeReasons: string[]
  /** Linked checklist items that reference this photo as evidence or superseded proof */
  linkedItems: LinkedChecklistItem[]
  /** Audit safety/risk flags that reference this photo or its items */
  linkedFlags: Flag[]
  /** Message metadata if this photo appeared in conversation */
  messageId: string | null
  senderRole: SenderRole | null
  senderName: string | null
  capturedAt: string | null
  caption: string | null
  mediaId: string | null
  width: number | null
  height: number | null
  /** Derived status helpers for fast filtering & badging */
  isVerifiedClear: boolean
  needsRetakeOrIssues: boolean
  isOffTarget: boolean
  isAnnotatedRetake: boolean
  isReference: boolean
}

const SLOT_LABELS: Record<string, string> = {
  slot_scaffolding_area: 'Scaffolding Area',
  slot_roof_surface: 'Roof Surface',
  slot_roof_not_cover: 'Excluded Roof Area',
  slot_roof_tile: 'Roof Tile Close-Up',
  slot_meter_cabinet_open: 'Open Meter Cabinet',
  slot_solar_thermal: 'Solar Thermal Collector',
  slot_heating_system: 'Heating System',
  slot_heating_nameplate: 'Heating Nameplate',
  slot_indoor_location: 'Indoor Unit Location',
  slot_wall_penetration_inside: 'Wall Penetration (Inside)',
  slot_outdoor_location: 'Outdoor Unit Location',
  slot_wall_penetration_outside: 'Wall Penetration (Outside)',
  slot_meter_180: 'Meter Reading (1.8.0)',
  slot_meter_280: 'Meter Reading (2.8.0)',
  slot_connection_box: 'Main Connection Box',
  slot_poa_pv: 'PV Point of Assembly',
  slot_meter_180_hp: 'Heat Pump Meter (1.8.0)',
  slot_poa_hp: 'Heat Pump POA',
}

const ISSUE_LABELS: Record<string, string> = {
  too_dark: 'Too Dark',
  glare_or_overexposed: 'Glare / Overexposed',
  blurry: 'Blurry / Out of Focus',
  too_small: 'Low Resolution',
  finger_in_frame: 'Obstruction in Frame',
  glare: 'Glare / Reflection',
  door_closed: 'Cabinet Door Closed',
  cut_off: 'Subject Cut Off',
  wrong_subject: 'Wrong Subject',
}

export function getFileStem(file: string): string {
  const base = file.split('/').pop() ?? file
  return base.replace(/\.[^/.]+$/, '')
}

export function formatSlotLabel(slotPartId?: string | null): string {
  if (!slotPartId) return 'Unclassified Subject'
  if (SLOT_LABELS[slotPartId]) return SLOT_LABELS[slotPartId]
  const cleaned = slotPartId.replace(/^slot_/, '').replace(/_/g, ' ').trim()
  if (!cleaned) return slotPartId
  return cleaned
    .split(' ')
    .map((w) => (w ? w.charAt(0).toUpperCase() + w.slice(1) : ''))
    .join(' ')
}

export function formatIssueLabel(issue: string): string {
  if (ISSUE_LABELS[issue]) return ISSUE_LABELS[issue]
  const cleaned = issue.replace(/_/g, ' ').trim()
  return cleaned ? cleaned.charAt(0).toUpperCase() + cleaned.slice(1) : issue
}

export function formatPhotoRoleMeta(role: AttachmentRole): {
  label: string
  shortLabel: string
  badgeClass: string
  darkBadgeClass: string
} {
  switch (role) {
    case 'annotated_retake':
      return {
        label: 'Annotated Retake',
        shortLabel: 'Annotated',
        badgeClass: 'bg-indigo-50 text-indigo-700 border-indigo-200',
        darkBadgeClass: 'bg-indigo-500/90 text-white border-indigo-400/50',
      }
    case 'reference_example':
      return {
        label: 'Reference Example',
        shortLabel: 'Reference',
        badgeClass: 'bg-slate-100 text-slate-700 border-slate-200',
        darkBadgeClass: 'bg-slate-700/90 text-slate-100 border-slate-500/50',
      }
    case 'homeowner_photo':
    default:
      return {
        label: 'Homeowner Photo',
        shortLabel: 'Site Photo',
        badgeClass: 'bg-emerald-50 text-emerald-700 border-emerald-200',
        darkBadgeClass: 'bg-slate-900/80 text-slate-100 border-white/15',
      }
  }
}

export interface QualityRating {
  label: string
  tone: 'emerald' | 'amber' | 'rose'
  percent: number
  detail: string
}

/**
 * Calibrated directly against backend/app/vision/quality.py:
 * BLUR_LAPLACIAN_THRESHOLD = 55.0 (severe < 18.0)
 * Higher Laplacian variance = sharper image.
 */
export function computeBlurRating(blur: number): QualityRating {
  const clamped = Math.max(0, blur)
  // Map 0..350 onto 0..100% smoothly so 55 sits around ~25% and 250+ is high-sharpness
  const percent = Math.min(100, Math.round((Math.min(clamped, 350) / 350) * 100))
  if (clamped < 18) {
    return {
      label: 'Severely Blurry',
      tone: 'rose',
      percent: Math.max(6, percent),
      detail: 'Below critical focus threshold (18)',
    }
  }
  if (clamped < 55) {
    return {
      label: 'Soft / Blurry',
      tone: 'rose',
      percent: Math.max(12, percent),
      detail: 'Below sharp threshold (55)',
    }
  }
  if (clamped < 110) {
    return {
      label: 'Acceptable',
      tone: 'amber',
      percent,
      detail: 'Usable focus; fine labels may be soft',
    }
  }
  if (clamped < 220) {
    return {
      label: 'Sharp',
      tone: 'emerald',
      percent,
      detail: 'Clear edge definition',
    }
  }
  return {
    label: 'Crisp',
    tone: 'emerald',
    percent: Math.max(82, percent),
    detail: 'High-clarity detail legible',
  }
}

/**
 * Calibrated directly against backend/app/vision/quality.py:
 * DARK_BRIGHTNESS_THRESHOLD = 55.0 (severe < 42.0)
 * OVEREXPOSED_BRIGHTNESS_THRESHOLD = 232.0
 */
export function computeBrightnessRating(brightness: number): QualityRating {
  const clamped = Math.max(0, Math.min(255, brightness))
  const percent = Math.round((clamped / 255) * 100)
  if (clamped < 42) {
    return {
      label: 'Severely Dark',
      tone: 'rose',
      percent,
      detail: 'Underexposed — critical details obscured',
    }
  }
  if (clamped < 55) {
    return {
      label: 'Too Dark',
      tone: 'rose',
      percent,
      detail: 'Below minimum luminance (55/255)',
    }
  }
  if (clamped < 85) {
    return {
      label: 'Dim',
      tone: 'amber',
      percent,
      detail: 'Slightly low ambient lighting',
    }
  }
  if (clamped <= 215) {
    return {
      label: 'Well Exposed',
      tone: 'emerald',
      percent,
      detail: 'Optimal luminance window (85–215)',
    }
  }
  if (clamped <= 232) {
    return {
      label: 'Bright',
      tone: 'amber',
      percent,
      detail: 'Approaching highlight clipping',
    }
  }
  return {
    label: 'Overexposed',
    tone: 'rose',
    percent,
    detail: 'Exceeds max luminance (232/255)',
  }
}

export function resolvePhotoUrls(
  file: string,
  attachmentsByKey: Map<string, ChatAttachment>
): { fullUrl: string; thumbnailUrl: string; matchedAttachment: ChatAttachment | null } {
  const stem = getFileStem(file)
  const matched =
    attachmentsByKey.get(file) ??
    attachmentsByKey.get(stem) ??
    attachmentsByKey.get(file.split('/').pop() ?? file) ??
    null

  if (matched) {
    return {
      fullUrl: matched.url || matched.thumbnail_url || '',
      thumbnailUrl: matched.thumbnail_url ?? matched.url ?? '',
      matchedAttachment: matched,
    }
  }

  if (
    file.startsWith('/') ||
    file.startsWith('http://') ||
    file.startsWith('https://') ||
    file.startsWith('data:') ||
    file.startsWith('blob:')
  ) {
    return { fullUrl: file, thumbnailUrl: file, matchedAttachment: null }
  }

  if (stem.startsWith('med_')) {
    const apiUrl = `/api/v1/media/${stem}`
    return { fullUrl: apiUrl, thumbnailUrl: apiUrl, matchedAttachment: null }
  }

  const fixtureUrl = `/fixtures/${file}`
  return { fullUrl: fixtureUrl, thumbnailUrl: fixtureUrl, matchedAttachment: null }
}

function formatPhotoObservations(observations: Observation[]): FormattedObservation[] {
  const result: FormattedObservation[] = []
  observations.forEach((obs, index) => {
    const formatted = formatObservationLabel(obs)
    if (!formatted) return
    result.push({
      id: `${obs.key}_${index}`,
      index,
      key: obs.key,
      keyLabel: formatted.keyLabel,
      valueLabel: formatted.valueLabel,
      confidence: obs.confidence,
      raw: obs,
    })
  })
  return result
}

export function matchesPhotoFocus(photo: GalleryPhoto, focus: string): boolean {
  const target = focus.trim()
  if (!target) return false
  const targetStem = getFileStem(target)
  return (
    photo.file === target ||
    photo.stem === target ||
    photo.stem === targetStem ||
    photo.mediaId === target ||
    photo.mediaId === targetStem ||
    photo.fullUrl === target ||
    photo.thumbnailUrl === target ||
    photo.caption === target
  )
}

export function buildDefaultRetakeReason(photo: GalleryPhoto): string {
  if (photo.retakeReasons.length > 0) {
    return photo.retakeReasons[0]
  }
  if (photo.photoCheck?.what_is_wrong) {
    return photo.photoCheck.what_is_wrong
  }
  if (photo.photoCheck?.quality.spoken_reasons && photo.photoCheck.quality.spoken_reasons.length > 0) {
    return photo.photoCheck.quality.spoken_reasons[0]
  }
  const subject = photo.photoCheck?.slot_part_id
    ? formatSlotLabel(photo.photoCheck.slot_part_id).toLowerCase()
    : photo.pointTitle.toLowerCase()
  return `Please send a clearer, well-lit photo of the ${subject} so our team can verify all technical details.`
}

/**
 * Unifies all photos across `audit.checklist.points[*].photo_checks` and
 * `audit.messages[*].attachments` (kind === 'image'), enriching every photo with
 * resolved live/mock URLs, retake reasons, linked checklist items, flags, and message context.
 */
export function aggregateAuditPhotos(audit: AuditDetail): GalleryPhoto[] {
  const attachmentsByKey = new Map<string, ChatAttachment>()
  const messageByAttachmentId = new Map<
    string,
    {
      messageId: string
      pointId: string | null
      senderRole: SenderRole
      senderName: string
      createdAt: string
      attachment: ChatAttachment
    }
  >()

  const imageAttachments: Array<{
    messageId: string
    pointId: string | null
    senderRole: SenderRole
    senderName: string
    createdAt: string
    attachment: ChatAttachment
  }> = []

  for (const msg of audit.messages) {
    // Include site photos submitted by the homeowner or uploaded by the installer (bulk upload / corrections);
    // skip agent messages and reference examples / retake guides.
    if (msg.sender.role !== 'homeowner' && msg.sender.role !== 'installer') continue
    for (const att of msg.attachments) {
      if (att.kind !== 'image') continue
      if (att.role === 'reference_example' || att.role === 'annotated_retake') continue
      const entry = {
        messageId: msg.message_id,
        pointId: msg.point_id ?? null,
        senderRole: msg.sender.role,
        senderName: msg.sender.name,
        createdAt: msg.created_at,
        attachment: att,
      }
      imageAttachments.push(entry)
      messageByAttachmentId.set(att.media_id, entry)

      attachmentsByKey.set(att.media_id, att)
      attachmentsByKey.set(getFileStem(att.media_id), att)
      if (att.caption) {
        attachmentsByKey.set(att.caption, att)
        attachmentsByKey.set(getFileStem(att.caption), att)
      }
      if (att.url) {
        attachmentsByKey.set(att.url, att)
        const urlLast = att.url.split('/').pop()
        if (urlLast && !urlLast.startsWith('data:')) {
          attachmentsByKey.set(urlLast, att)
          attachmentsByKey.set(getFileStem(urlLast), att)
        }
      }
    }
  }

  // Build ordered checklist points list
  const orderedPoints = []
  const seenPointIds = new Set<string>()
  for (const pid of audit.checklist.ordered_point_ids) {
    const pt = audit.checklist.points[pid]
    if (pt) {
      seenPointIds.add(pid)
      orderedPoints.push(pt)
    }
  }
  for (const [pid, pt] of Object.entries(audit.checklist.points)) {
    if (!seenPointIds.has(pid)) {
      orderedPoints.push(pt)
    }
  }

  const photos: GalleryPhoto[] = []
  const claimedAttachmentIds = new Set<string>()
  const seenPhotoKeys = new Set<string>()

  // Helper to collect flags linked to a photo file or its checklist items
  const findLinkedFlags = (file: string, stem: string, itemIds: Set<string>): Flag[] => {
    return audit.flags.filter((flag) => {
      const matchesItem = flag.item_ids.some((id) => itemIds.has(id))
      const matchesEvidence = flag.evidence.some(
        (ev) => ev.file && (ev.file === file || getFileStem(ev.file) === stem)
      )
      return matchesItem || matchesEvidence
    })
  }

  // 1. Collect all PhotoChecks from checklist points
  for (const point of orderedPoints) {
    const retakeMap = new Map<string, string[]>()
    for (const r of point.retake) {
      const rStem = getFileStem(r.file)
      const list = retakeMap.get(rStem) ?? []
      if (!list.includes(r.reason)) list.push(r.reason)
      retakeMap.set(rStem, list)
    }

    const collectLinkedItems = (file: string, stem: string): LinkedChecklistItem[] => {
      const linked: LinkedChecklistItem[] = []
      for (const item of Object.values(point.items)) {
        const inValue =
          Array.isArray(item.value) &&
          item.value.some((v) => typeof v === 'string' && (v === file || getFileStem(v) === stem))
        const inEvidence = item.evidence.some(
          (ev) => ev.file && (ev.file === file || getFileStem(ev.file) === stem)
        )
        const inSuperseded = item.superseded.some(
          (ev) => ev.file && (ev.file === file || getFileStem(ev.file) === stem)
        )
        if (inValue || inEvidence || inSuperseded) {
          linked.push({
            itemId: item.item_id,
            title: item.title,
            status: item.status,
            superseded: !inValue && !inEvidence && inSuperseded,
            note: item.note,
          })
        }
      }
      return linked
    }

    for (const pc of point.photo_checks) {
      const stem = getFileStem(pc.file)
      const dedupeKey = `${point.point_id}::${pc.sha || stem}`
      if (seenPhotoKeys.has(dedupeKey)) continue
      seenPhotoKeys.add(dedupeKey)

      const { fullUrl, thumbnailUrl, matchedAttachment } = resolvePhotoUrls(
        pc.file,
        attachmentsByKey
      )
      const msgCtx = matchedAttachment
        ? messageByAttachmentId.get(matchedAttachment.media_id) ?? null
        : null

      if (matchedAttachment) {
        claimedAttachmentIds.add(matchedAttachment.media_id)
      }

      const role: AttachmentRole = matchedAttachment?.role ?? 'homeowner_photo'
      const retakeReasons = retakeMap.get(stem) ?? []
      const linkedItems = collectLinkedItems(pc.file, stem)
      const itemIdSet = new Set(linkedItems.map((i) => i.itemId))
      const linkedFlags = findLinkedFlags(pc.file, stem, itemIdSet)
      const observations = formatPhotoObservations(pc.observations)

      const isAnnotatedRetake = role === 'annotated_retake'
      const isReference = role === 'reference_example'
      const isOffTarget = !pc.on_target
      const hasQualityIssues = pc.quality.issues.length > 0
      const needsRetakeOrIssues =
        !pc.clear ||
        !pc.on_target ||
        Boolean(pc.what_is_wrong) ||
        hasQualityIssues ||
        retakeReasons.length > 0 ||
        isAnnotatedRetake
      const isVerifiedClear =
        pc.clear && pc.on_target && !hasQualityIssues && retakeReasons.length === 0 && !isReference

      photos.push({
        id: `pc_${point.point_id}_${pc.sha || stem}_${photos.length}`,
        file: pc.file,
        stem,
        fullUrl,
        thumbnailUrl,
        pointId: point.point_id,
        pointTitle: point.title || point.point_id,
        pointVerdict: point.verdict,
        photoCheck: pc,
        role,
        observations,
        retakeReasons,
        linkedItems,
        linkedFlags,
        messageId: msgCtx?.messageId ?? null,
        senderRole: msgCtx?.senderRole ?? 'homeowner',
        senderName: msgCtx?.senderName ?? audit.homeowner_name ?? 'Homeowner',
        capturedAt: msgCtx?.createdAt ?? null,
        caption: matchedAttachment?.caption ?? pc.file,
        mediaId: matchedAttachment?.media_id ?? null,
        width: pc.quality.width ?? matchedAttachment?.width ?? null,
        height: pc.quality.height ?? matchedAttachment?.height ?? null,
        isVerifiedClear,
        needsRetakeOrIssues,
        isOffTarget,
        isAnnotatedRetake,
        isReference,
      })
    }
  }

  // 2. Collect remaining homeowner-uploaded image attachments from audit.messages
  for (const entry of imageAttachments) {
    const { attachment: att } = entry
    if (claimedAttachmentIds.has(att.media_id)) continue
    if (entry.senderRole !== 'homeowner') continue
    if (att.role === 'reference_example' || att.role === 'annotated_retake') continue
    claimedAttachmentIds.add(att.media_id)

    const file = att.caption || att.media_id
    const stem = getFileStem(file)
    const point = entry.pointId ? audit.checklist.points[entry.pointId] : undefined
    const role: AttachmentRole = att.role ?? 'homeowner_photo'

    const retakeReasons: string[] = []
    if (point) {
      for (const r of point.retake) {
        if (r.file === file || getFileStem(r.file) === stem || getFileStem(r.file) === att.media_id) {
          retakeReasons.push(r.reason)
        }
      }
    }

    const isAnnotatedRetake = false
    const isReference = false
    const needsRetakeOrIssues = retakeReasons.length > 0

    photos.push({
      id: `att_${att.media_id}_${photos.length}`,
      file,
      stem,
      fullUrl: att.url || att.thumbnail_url || '',
      thumbnailUrl: att.thumbnail_url ?? att.url ?? '',
      pointId: entry.pointId,
      pointTitle: point?.title ?? (entry.pointId ? entry.pointId.replace(/_/g, ' ') : 'General Thread'),
      pointVerdict: point?.verdict ?? null,
      photoCheck: null,
      role,
      observations: [],
      retakeReasons,
      linkedItems: [],
      linkedFlags: [],
      messageId: entry.messageId,
      senderRole: entry.senderRole,
      senderName: entry.senderName,
      capturedAt: entry.createdAt,
      caption: att.caption ?? null,
      mediaId: att.media_id,
      width: att.width ?? null,
      height: att.height ?? null,
      isVerifiedClear: false,
      needsRetakeOrIssues,
      isOffTarget: false,
      isAnnotatedRetake,
      isReference,
    })
  }

  return photos
}
