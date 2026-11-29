/**
 * Pure formatting and status metadata helpers
 * shared across Backoffice Platform v2 views.
 */

import type {
  AgentState,
  AuditStatus,
  AuditSummary,
  ChatAttachment,
} from '../../../api/contracts'
import type {
  AgentStateMeta,
  ParsedAddress,
  StatusMeta,
} from '../types'

// ---------------------------------------------------------------------------
// Status Classification Helpers
// ---------------------------------------------------------------------------

export const DONE_STATUSES: ReadonlySet<AuditStatus> = new Set<AuditStatus>([
  'approved',
  'call',
  'call_confirmed',
  'visit',
])

export function isAuditClosed(status: AuditStatus): boolean {
  return DONE_STATUSES.has(status)
}

export function getEffectiveChecklistTotal(summary: {
  total_points: number
  skipped_points?: number | null
}): number {
  return Math.max(0, summary.total_points - (summary.skipped_points ?? 0))
}

export function isAuditReadyForReview(
  audit: Pick<AuditSummary, 'status' | 'checklist_summary'>
): boolean {
  if (DONE_STATUSES.has(audit.status)) return false
  if (audit.status === 'submitted') return true
  const totalPoints = getEffectiveChecklistTotal(audit.checklist_summary)
  return totalPoints > 0 && audit.checklist_summary.completed_points >= totalPoints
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
    label: 'Awaits Approval',
    tone: 'amber',
    dotClass: 'bg-teal-500',
    badgeClass: 'bg-teal-50 text-teal-800 ring-1 ring-inset ring-teal-600/20',
  },
  more_requested: {
    label: 'Requires attention',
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
  call_confirmed: {
    label: 'Call Accepted',
    tone: 'emerald',
    dotClass: 'bg-emerald-500',
    badgeClass: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
  },
  call_rejected: {
    label: 'Call Rejected',
    tone: 'rose',
    dotClass: 'bg-rose-500',
    badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20',
  },
  visit: {
    label: 'Site Visit',
    tone: 'rose',
    dotClass: 'bg-rose-500',
    badgeClass: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20',
  },
}

export function getStatusMeta(status: AuditStatus): StatusMeta {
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
    label: 'Awaits Approval',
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
