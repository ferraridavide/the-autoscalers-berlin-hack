/**
 * Pure formatting, status metadata, SLA countdown, and readiness scoring helpers
 * shared across Backoffice Platform v2 views.
 */

import type {
  AgentState,
  AuditDetail,
  AuditStatus,
  AuditSummary,
  ChatAttachment,
  ChecklistSummary,
  FlagsSummary,
} from '../../../api/contracts'
import type {
  AgentStateMeta,
  DeadlineBucket,
  DeadlineCountdown,
  ParsedAddress,
  ReadinessBreakdown,
  RiskTierMeta,
  SlaUrgency,
  StatusMeta,
} from '../types'

// ---------------------------------------------------------------------------
// Status Classification Helpers
// ---------------------------------------------------------------------------

export const DONE_STATUSES: ReadonlySet<AuditStatus> = new Set<AuditStatus>([
  'approved',
  'call',
  'visit',
])

export function isAuditClosed(status: AuditStatus): boolean {
  return DONE_STATUSES.has(status)
}

export function isAuditReadyForReview(
  audit: Pick<AuditSummary, 'status' | 'checklist_summary'>
): boolean {
  if (DONE_STATUSES.has(audit.status)) return false
  if (audit.status === 'submitted') return true
  const { total_points, completed_points } = audit.checklist_summary
  return total_points > 0 && completed_points >= total_points
}

// ---------------------------------------------------------------------------
// Deadline & SLA Helpers
// ---------------------------------------------------------------------------

function formatDurationCompact(absHours: number): { long: string; short: string } {
  const totalMinutes = Math.max(1, Math.round(absHours * 60))
  if (totalMinutes < 60) {
    return { long: `${totalMinutes}m`, short: `${totalMinutes}m` }
  }
  const totalHours = Math.floor(totalMinutes / 60)
  if (totalHours < 48) {
    return { long: `${totalHours}h`, short: `${totalHours}h` }
  }
  const days = Math.floor(totalHours / 24)
  const remHours = totalHours % 24
  if (remHours === 0 || days >= 7) {
    return { long: `${days}d`, short: `${days}d` }
  }
  return { long: `${days}d ${remHours}h`, short: `${days}d` }
}

export function formatDeadlineCountdown(
  deadlineAt: string,
  isOverdue?: boolean
): DeadlineCountdown {
  const deadlineMs = Date.parse(deadlineAt)
  if (Number.isNaN(deadlineMs)) {
    return {
      label: 'No deadline',
      shortLabel: '—',
      urgency: 'normal',
      hoursRemaining: Number.POSITIVE_INFINITY,
    }
  }

  const diffMs = deadlineMs - Date.now()
  const hoursRemaining = diffMs / 3_600_000

  if (isOverdue === true || diffMs < 0) {
    const absHours = Math.abs(hoursRemaining)
    const dur = formatDurationCompact(absHours)
    return {
      label: absHours < 1 / 60 ? 'Overdue' : `Overdue by ${dur.long}`,
      shortLabel: `-${dur.short}`,
      urgency: 'overdue',
      hoursRemaining,
    }
  }

  const dur = formatDurationCompact(hoursRemaining)
  let urgency: SlaUrgency = 'normal'
  if (hoursRemaining <= 24) {
    urgency = 'critical'
  } else if (hoursRemaining <= 48) {
    urgency = 'soon'
  }

  return {
    label: `Due in ${dur.long}`,
    shortLabel: dur.short,
    urgency,
    hoursRemaining,
  }
}

export function matchesDeadlineBucket(
  audit: Pick<AuditSummary, 'deadline_at' | 'is_overdue' | 'status'>,
  bucket: DeadlineBucket
): boolean {
  if (bucket === 'all') return true
  if (DONE_STATUSES.has(audit.status)) return false

  const deadlineMs = Date.parse(audit.deadline_at)
  const hoursRemaining = Number.isNaN(deadlineMs)
    ? Number.POSITIVE_INFINITY
    : (deadlineMs - Date.now()) / 3_600_000
  const overdue = audit.is_overdue || hoursRemaining < 0

  switch (bucket) {
    case 'overdue':
      return overdue
    case 'due_24h':
      return !overdue && hoursRemaining <= 24
    case 'due_48h':
      return !overdue && hoursRemaining <= 48
    case 'due_7d':
      return !overdue && hoursRemaining <= 168
    default:
      return true
  }
}

// ---------------------------------------------------------------------------
// Relative & Short Timestamp Formatting
// ---------------------------------------------------------------------------

export function formatRelativeTime(iso?: string | null): string {
  if (!iso) return '—'
  const ts = Date.parse(iso)
  if (Number.isNaN(ts)) return '—'

  const diffSec = Math.round((Date.now() - ts) / 1000)
  if (diffSec < 0) {
    const aheadMin = Math.round(Math.abs(diffSec) / 60)
    if (aheadMin < 60) return `in ${Math.max(1, aheadMin)}m`
    const aheadHrs = Math.round(aheadMin / 60)
    if (aheadHrs < 48) return `in ${aheadHrs}h`
    return `in ${Math.round(aheadHrs / 24)}d`
  }

  if (diffSec < 45) return 'Just now'
  const diffMin = Math.floor(diffSec / 60)
  if (diffMin < 60) return `${diffMin}m ago`
  const diffHours = Math.floor(diffMin / 60)
  if (diffHours < 24) return `${diffHours}h ago`
  const diffDays = Math.floor(diffHours / 24)
  if (diffDays < 7) return `${diffDays}d ago`

  return new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: 'numeric',
  }).format(new Date(ts))
}

export function formatTimeShort(iso?: string | null): string {
  if (!iso) return '—'
  const ts = Date.parse(iso)
  if (Number.isNaN(ts)) return '—'

  const date = new Date(ts)
  const now = new Date()
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()

  if (sameDay) {
    return new Intl.DateTimeFormat('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
    }).format(date)
  }

  return new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date)
}

export function formatDateShort(iso?: string | null): string {
  if (!iso) return '—'
  const ts = Date.parse(iso)
  if (Number.isNaN(ts)) return '—'
  return new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(ts))
}

// ---------------------------------------------------------------------------
// Status, Agent State & Risk Tier Metadata
// ---------------------------------------------------------------------------

const STATUS_META_MAP: Record<AuditStatus, StatusMeta> = {
  pending_contact: {
    label: 'Pending Contact',
    tone: 'slate',
    dotClass: 'bg-slate-400',
    badgeClass: 'bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-500/15',
  },
  in_progress: {
    label: 'In Progress',
    tone: 'sky',
    dotClass: 'bg-sky-500',
    badgeClass: 'bg-sky-50 text-sky-700 ring-1 ring-inset ring-sky-600/20',
  },
  submitted: {
    label: 'Ready for Review',
    tone: 'amber',
    dotClass: 'bg-amber-500',
    badgeClass: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-600/20',
  },
  more_requested: {
    label: 'More Requested',
    tone: 'orange',
    dotClass: 'bg-orange-500',
    badgeClass: 'bg-orange-50 text-orange-800 ring-1 ring-inset ring-orange-600/20',
  },
  approved: {
    label: 'Approved',
    tone: 'emerald',
    dotClass: 'bg-emerald-500',
    badgeClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
  },
  call: {
    label: 'Call Scheduled',
    tone: 'indigo',
    dotClass: 'bg-indigo-500',
    badgeClass: 'bg-indigo-50 text-indigo-700 ring-1 ring-inset ring-indigo-600/20',
  },
  visit: {
    label: 'Site Visit',
    tone: 'rose',
    dotClass: 'bg-rose-500',
    badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20',
  },
}

const OVERDUE_STATUS_META: StatusMeta = {
  label: 'Overdue',
  tone: 'rose',
  dotClass: 'bg-rose-500',
  badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/25',
}

export function getStatusMeta(status: AuditStatus, isOverdue = false): StatusMeta {
  if (isOverdue && !DONE_STATUSES.has(status)) {
    return OVERDUE_STATUS_META
  }
  return STATUS_META_MAP[status] ?? STATUS_META_MAP.pending_contact
}

const AGENT_STATE_META_MAP: Record<AgentState, AgentStateMeta> = {
  queued: {
    label: 'Queued',
    tone: 'slate',
    pulse: false,
    dotClass: 'bg-slate-400',
    badgeClass: 'bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-500/15',
  },
  awaiting_homeowner: {
    label: 'Awaiting Homeowner',
    tone: 'sky',
    pulse: true,
    dotClass: 'bg-sky-500',
    badgeClass: 'bg-sky-50 text-sky-700 ring-1 ring-inset ring-sky-600/20',
  },
  analyzing_input: {
    label: 'Analyzing Input',
    tone: 'indigo',
    pulse: true,
    dotClass: 'bg-indigo-500',
    badgeClass: 'bg-indigo-50 text-indigo-700 ring-1 ring-inset ring-indigo-600/20',
  },
  waiting_retake: {
    label: 'Waiting Retake',
    tone: 'amber',
    pulse: true,
    dotClass: 'bg-amber-500',
    badgeClass: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-600/20',
  },
  ready_for_review: {
    label: 'Ready for Review',
    tone: 'emerald',
    pulse: false,
    dotClass: 'bg-emerald-500',
    badgeClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
  },
  awaiting_followup: {
    label: 'Awaiting Follow-up',
    tone: 'orange',
    pulse: true,
    dotClass: 'bg-orange-500',
    badgeClass: 'bg-orange-50 text-orange-800 ring-1 ring-inset ring-orange-600/20',
  },
  paused: {
    label: 'Agent Paused',
    tone: 'slate',
    pulse: false,
    dotClass: 'bg-slate-500',
    badgeClass: 'bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-500/20',
  },
  completed: {
    label: 'Completed',
    tone: 'emerald',
    pulse: false,
    dotClass: 'bg-emerald-500',
    badgeClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
  },
  error: {
    label: 'Agent Error',
    tone: 'rose',
    pulse: false,
    dotClass: 'bg-rose-500',
    badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/25',
  },
}

export function getAgentStateMeta(state: AgentState): AgentStateMeta {
  return AGENT_STATE_META_MAP[state] ?? AGENT_STATE_META_MAP.queued
}

export function getRiskTier(mismatchScore: number): RiskTierMeta {
  if (mismatchScore >= 3) {
    return {
      tier: 'high',
      label: 'High Risk',
      colorClass: 'text-rose-700',
      dotClass: 'bg-rose-500',
      badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20',
    }
  }
  if (mismatchScore >= 1.5) {
    return {
      tier: 'medium',
      label: 'Medium Risk',
      colorClass: 'text-amber-700',
      dotClass: 'bg-amber-500',
      badgeClass: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-600/20',
    }
  }
  return {
    tier: 'low',
    label: 'Low Risk',
    colorClass: 'text-emerald-700',
    dotClass: 'bg-emerald-500',
    badgeClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
  }
}

// ---------------------------------------------------------------------------
// Composite Install Readiness Score (0-100)
// ---------------------------------------------------------------------------

function extractAuditSummaries(audit: AuditSummary | AuditDetail): {
  checklist: ChecklistSummary
  flags: FlagsSummary
  mismatchScore: number
} {
  if ('checklist_summary' in audit && 'flags_summary' in audit) {
    return {
      checklist: audit.checklist_summary,
      flags: audit.flags_summary,
      mismatchScore: audit.mismatch.score,
    }
  }

  let high = 0
  let medium = 0
  let low = 0
  let needsSiteVisit = false
  for (const flag of audit.flags) {
    if (flag.level === 'high') high += 1
    else if (flag.level === 'medium') medium += 1
    else low += 1
    if (flag.needs_site_visit) needsSiteVisit = true
  }

  return {
    checklist: audit.session.checklist_summary,
    flags: { high, medium, low, needs_site_visit: needsSiteVisit },
    mismatchScore: audit.mismatch.score,
  }
}

export function computeReadinessBreakdown(
  audit: AuditSummary | AuditDetail
): ReadinessBreakdown {
  const { checklist, flags, mismatchScore } = extractAuditSummaries(audit)

  const totalPts = Math.max(checklist.total_points, 0)
  const completedRatio =
    totalPts > 0 ? Math.min(1, checklist.completed_points / totalPts) : 0
  const checklistPct = Math.round(completedRatio * 100)

  // Photo clarity / verification pillar (penalize pending retakes & conflicts)
  const clarityPenalty =
    checklist.pending_retakes * 18 + checklist.conflict_points * 20
  const clarityPct = Math.max(
    0,
    Math.min(100, (totalPts > 0 && checklist.completed_points === 0 && clarityPenalty === 0 ? 40 : 100) - clarityPenalty)
  )

  // Flag & risk clearance pillar
  const flagPenalty =
    flags.high * 28 +
    flags.medium * 12 +
    flags.low * 4 +
    (flags.needs_site_visit ? 18 : 0)
  const flagsPct = Math.max(0, Math.min(100, 100 - flagPenalty))

  // Mismatch alignment pillar (0 score = 100%, >=5 score = 0%)
  const alignmentPct = Math.max(
    0,
    Math.min(100, Math.round((1 - Math.min(mismatchScore, 5) / 5) * 100))
  )

  // Weighted composite: 50% checklist, 15% clarity, 20% flags, 15% alignment
  const rawScore =
    checklistPct * 0.5 +
    clarityPct * 0.15 +
    flagsPct * 0.2 +
    alignmentPct * 0.15

  const score = Math.max(0, Math.min(100, Math.round(rawScore)))

  return {
    score,
    checklistPct,
    clarityPct,
    flagsPct,
    alignmentPct,
  }
}

export function computeReadinessScore(audit: AuditSummary | AuditDetail): number {
  return computeReadinessBreakdown(audit).score
}

// ---------------------------------------------------------------------------
// Address & Photo URL Utilities
// ---------------------------------------------------------------------------

export function extractCityOrStreet(address: string): ParsedAddress {
  const trimmed = address.trim()
  if (!trimmed) {
    return { street: 'Unknown address', shortLabel: 'Unknown address' }
  }

  const parts = trimmed
    .split(',')
    .map((p) => p.trim())
    .filter(Boolean)

  const street = parts[0] ?? trimmed
  const remainder = parts.slice(1).join(', ')

  let postalCode: string | undefined
  let city: string | undefined

  if (remainder) {
    const plzMatch = remainder.match(/\b(\d{5})\b\s*(.+)?/)
    if (plzMatch) {
      postalCode = plzMatch[1]
      city = plzMatch[2]?.replace(/,.*$/, '').trim() || undefined
    } else {
      city = remainder.replace(/,.*$/, '').trim() || undefined
    }
  } else {
    const inlinePlz = trimmed.match(/\b(\d{5})\s+([A-Za-zÄÖÜäöüß\-\s]+)/)
    if (inlinePlz) {
      postalCode = inlinePlz[1]
      city = inlinePlz[2].trim()
    }
  }

  const shortLabel = city ? `${street} · ${city}` : street
  return { street, postalCode, city, shortLabel }
}

export function resolvePhotoSrc(
  file: string,
  attachmentsByKey?: Map<string, ChatAttachment>
): string {
  const stem = file.replace(/\.[^/.]+$/, '')
  const matched = attachmentsByKey?.get(file) ?? attachmentsByKey?.get(stem)
  if (matched) return matched.thumbnail_url ?? matched.url
  if (
    file.startsWith('/') ||
    file.startsWith('http://') ||
    file.startsWith('https://') ||
    file.startsWith('data:') ||
    file.startsWith('blob:')
  ) {
    return file
  }
  if (stem.startsWith('med_')) {
    return `/api/v1/media/${stem}`
  }
  return `/fixtures/${file}`
}
