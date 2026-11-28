/**
 * Executive analytics, priority alert ranking, and client-side filtering/sorting
 * for the Backoffice Platform v2 workspace.
 */

import type { AuditSummary, OnlinePhone } from '../../../api/contracts'
import { normalizePhoneNumber } from '../../../api/contracts'
import type {
  DashboardMetrics,
  DeadlineBreakdownItem,
  DeadlineBucket,
  PriorityAlert,
  ProjectFilters,
  StatusFunnelItem,
  SuggestionBreakdown,
} from '../types'
import {
  computeReadinessScore,
  extractCityOrStreet,
  formatDeadlineCountdown,
  getRiskTier,
  isAuditClosed,
  isAuditReadyForReview,
  matchesDeadlineBucket,
} from './formatters'

function roundOneDecimal(value: number): number {
  return Math.round(value * 10) / 10
}

function getHoursRemaining(audit: Pick<AuditSummary, 'deadline_at'>): number {
  const deadlineMs = Date.parse(audit.deadline_at)
  if (Number.isNaN(deadlineMs)) return Number.POSITIVE_INFINITY
  return (deadlineMs - Date.now()) / 3_600_000
}

function isEffectiveOverdue(
  audit: Pick<AuditSummary, 'deadline_at' | 'is_overdue' | 'status'>
): boolean {
  if (isAuditClosed(audit.status)) return false
  return audit.is_overdue || getHoursRemaining(audit) < 0
}

/**
 * Counts how many audits match each filterable deadline bucket pill.
 * Uses the exact same semantics as `matchesDeadlineBucket` so pill counts match list results.
 */
export function countDeadlineBuckets(
  audits: AuditSummary[]
): Record<DeadlineBucket, number> {
  const counts: Record<DeadlineBucket, number> = {
    all: audits.length,
    overdue: 0,
    due_24h: 0,
    due_48h: 0,
    due_7d: 0,
  }

  for (const audit of audits) {
    if (matchesDeadlineBucket(audit, 'overdue')) counts.overdue += 1
    if (matchesDeadlineBucket(audit, 'due_24h')) counts.due_24h += 1
    if (matchesDeadlineBucket(audit, 'due_48h')) counts.due_48h += 1
    if (matchesDeadlineBucket(audit, 'due_7d')) counts.due_7d += 1
  }

  return counts
}

/**
 * Aggregates executive KPIs, SLA deadline distribution, workflow funnel,
 * solar/PV roof capacity totals, and readiness averages.
 */
export function computeDashboardMetrics(
  audits: AuditSummary[],
  onlinePhones: OnlinePhone[]
): DashboardMetrics {
  const total = audits.length
  let active = 0
  let inProgress = 0
  let pendingContact = 0
  let submitted = 0
  let moreRequested = 0
  let readyForReview = 0
  let decided = 0
  let approved = 0
  let callRequested = 0
  let visitRequested = 0

  let overdue = 0
  let due24h = 0
  let due48h = 0
  let due7d = 0
  let later = 0

  let highRiskCount = 0
  let needsSiteVisitCount = 0
  let pendingRetakesTotal = 0
  let totalFlagsCount = 0
  let highFlagsCount = 0

  let totalEstimatedKwp = 0
  let totalAnnualKwh = 0
  let propertiesWithSolarCount = 0
  let readinessSum = 0

  const suggestionBreakdown: SuggestionBreakdown = {
    approve: 0,
    call: 0,
    visit: 0,
  }

  const onlinePhoneSet = new Set<string>()
  for (const phone of onlinePhones) {
    if (phone.phone_number) {
      onlinePhoneSet.add(normalizePhoneNumber(phone.phone_number))
    }
  }

  for (const audit of audits) {
    const closed = isAuditClosed(audit.status)
    if (closed) {
      decided += 1
      if (audit.status === 'approved') approved += 1
      else if (audit.status === 'call') callRequested += 1
      else if (audit.status === 'visit') visitRequested += 1
    } else {
      active += 1
      if (audit.status === 'pending_contact') pendingContact += 1
      else if (audit.status === 'in_progress') inProgress += 1
      else if (audit.status === 'submitted') submitted += 1
      else if (audit.status === 'more_requested') moreRequested += 1

      if (isAuditReadyForReview(audit)) {
        readyForReview += 1
      }

      // Mutually-exclusive SLA urgency horizon for open audits
      const hoursRemaining = getHoursRemaining(audit)
      if (audit.is_overdue || hoursRemaining < 0) {
        overdue += 1
      } else if (hoursRemaining <= 24) {
        due24h += 1
      } else if (hoursRemaining <= 48) {
        due48h += 1
      } else if (hoursRemaining <= 168) {
        due7d += 1
      } else {
        later += 1
      }
    }

    if (audit.session_state.homeowner_online && audit.homeowner_phone) {
      onlinePhoneSet.add(normalizePhoneNumber(audit.homeowner_phone))
    }

    if (getRiskTier(audit.mismatch.score).tier === 'high') {
      highRiskCount += 1
    }

    if (audit.flags_summary.needs_site_visit) {
      needsSiteVisitCount += 1
    }

    pendingRetakesTotal += audit.checklist_summary.pending_retakes
    highFlagsCount += audit.flags_summary.high
    totalFlagsCount +=
      audit.flags_summary.high + audit.flags_summary.medium + audit.flags_summary.low

    if (audit.mismatch.suggestion === 'approve') suggestionBreakdown.approve += 1
    else if (audit.mismatch.suggestion === 'call') suggestionBreakdown.call += 1
    else if (audit.mismatch.suggestion === 'visit') suggestionBreakdown.visit += 1

    const roof = audit.property_metadata?.roof
    const solar = audit.property_metadata?.solar
    const kwp =
      typeof roof?.estimated_pv_capacity_kwp === 'number' &&
      Number.isFinite(roof.estimated_pv_capacity_kwp) &&
      roof.estimated_pv_capacity_kwp > 0
        ? roof.estimated_pv_capacity_kwp
        : 0

    let annualKwh =
      typeof solar?.estimated_annual_generation_kwh === 'number' &&
      Number.isFinite(solar.estimated_annual_generation_kwh) &&
      solar.estimated_annual_generation_kwh > 0
        ? solar.estimated_annual_generation_kwh
        : 0

    if (
      annualKwh === 0 &&
      kwp > 0 &&
      typeof solar?.annual_yield_kwh_per_kwp === 'number' &&
      Number.isFinite(solar.annual_yield_kwh_per_kwp) &&
      solar.annual_yield_kwh_per_kwp > 0
    ) {
      annualKwh = kwp * solar.annual_yield_kwh_per_kwp
    }

    if (kwp > 0 || annualKwh > 0) {
      propertiesWithSolarCount += 1
      totalEstimatedKwp += kwp
      totalAnnualKwh += annualKwh
    }

    readinessSum += computeReadinessScore(audit)
  }

  const statusFunnel: StatusFunnelItem[] = [
    {
      key: 'pending_contact',
      label: 'Pending Contact',
      count: pendingContact,
      tone: 'slate',
      filterStatus: 'pending_contact',
    },
    {
      key: 'in_progress',
      label: 'In Progress',
      count: inProgress,
      tone: 'sky',
      filterStatus: 'in_progress',
    },
    {
      key: 'submitted',
      label: 'Ready for Review',
      count: submitted,
      tone: 'amber',
      filterStatus: 'submitted',
    },
    {
      key: 'more_requested',
      label: 'More Requested',
      count: moreRequested,
      tone: 'orange',
      filterStatus: 'more_requested',
    },
    {
      key: 'decided',
      label: 'Decided',
      count: decided,
      tone: 'emerald',
      filterStatus: 'closed',
    },
  ]

  const deadlineBreakdown: DeadlineBreakdownItem[] = [
    {
      bucket: 'overdue',
      label: 'Overdue',
      shortLabel: 'Overdue',
      count: overdue,
      urgency: 'overdue',
      filterBucket: 'overdue',
    },
    {
      bucket: 'due_24h',
      label: 'Due < 24h',
      shortLabel: '<24h',
      count: due24h,
      urgency: 'critical',
      filterBucket: 'due_24h',
    },
    {
      bucket: 'due_48h',
      label: 'Due 24–48h',
      shortLabel: '24–48h',
      count: due48h,
      urgency: 'soon',
      filterBucket: 'due_48h',
    },
    {
      bucket: 'due_7d',
      label: 'Due 2–7d',
      shortLabel: '2–7d',
      count: due7d,
      urgency: 'normal',
      filterBucket: 'due_7d',
    },
    {
      bucket: 'later',
      label: 'Later (>7d)',
      shortLabel: '>7d',
      count: later,
      urgency: 'normal',
    },
  ]

  return {
    total,
    active,
    inProgress,
    pendingContact,
    moreRequested,
    overdue,
    due24h,
    due48h,
    due7d,
    later,
    readyForReview,
    decided,
    approved,
    callRequested,
    visitRequested,
    highRiskCount,
    needsSiteVisitCount,
    onlineHomeownersCount: onlinePhoneSet.size,
    pendingRetakesTotal,
    totalFlagsCount,
    highFlagsCount,
    totalEstimatedKwp: roundOneDecimal(totalEstimatedKwp),
    totalAnnualMwh: roundOneDecimal(totalAnnualKwh / 1000),
    propertiesWithSolarCount,
    avgReadinessScore: total > 0 ? Math.round(readinessSum / total) : 0,
    statusFunnel,
    deadlineBreakdown,
    suggestionBreakdown,
  }
}

/**
 * Generates and ranks high-signal operational alerts for installers and auditors.
 * Evaluates only open (undecided) audits so resolved items never create alert fatigue.
 */
export function buildPriorityAlerts(audits: AuditSummary[]): PriorityAlert[] {
  const alerts: Array<PriorityAlert & { _deadlineMs: number }> = []

  for (const audit of audits) {
    if (isAuditClosed(audit.status)) continue

    const parsed = extractCityOrStreet(audit.address)
    const countdown = formatDeadlineCountdown(audit.deadline_at, audit.is_overdue)
    const hoursRemaining = countdown.hoursRemaining
    const overdue = isEffectiveOverdue(audit)
    const deadlineMs = Number.isNaN(Date.parse(audit.deadline_at))
      ? Number.POSITIVE_INFINITY
      : Date.parse(audit.deadline_at)
    const completed = audit.checklist_summary.completed_points
    const total = audit.checklist_summary.total_points
    const allPointsComplete = total > 0 && completed >= total
    const readyForReview = isAuditReadyForReview(audit)
    const homeownerLabel = audit.homeowner_name || audit.homeowner_phone

    let hasFlagOrMismatchAlert = false

    // 1. Overdue SLA
    if (overdue) {
      const overdueHours = Math.max(0, Math.abs(hoursRemaining))
      const shouldReview = readyForReview
      alerts.push({
        id: `alert_overdue_${audit.audit_id}`,
        severity: 'critical',
        category: 'overdue',
        title: `Overdue SLA · ${parsed.street}`,
        subtitle: `${countdown.label} · ${completed}/${total} pts · ${homeownerLabel}`,
        auditId: audit.audit_id,
        address: audit.address,
        homeownerName: audit.homeowner_name,
        ctaLabel: shouldReview ? 'Inspect Project' : 'Nudge Homeowner',
        action: shouldReview ? 'review' : 'nudge',
        intent: shouldReview ? { tab: 'overview' } : { tab: 'conversation' },
        score: 100 + Math.min(40, Math.round(overdueHours)),
        _deadlineMs: deadlineMs,
      })
    }

    // 2. High-severity or site-visit-required flags
    if (audit.flags_summary.needs_site_visit || audit.flags_summary.high > 0) {
      hasFlagOrMismatchAlert = true
      const highCount = audit.flags_summary.high
      const needsVisit = audit.flags_summary.needs_site_visit
      const flagSummary = needsVisit
        ? `Site visit required${highCount > 0 ? ` · ${highCount} high-severity flag${highCount === 1 ? '' : 's'}` : ''}`
        : `${highCount} high-severity flag${highCount === 1 ? '' : 's'} detected`

      alerts.push({
        id: `alert_flag_${audit.audit_id}`,
        severity: needsVisit ? 'critical' : 'high',
        category: 'site_visit_flag',
        title: needsVisit
          ? `Site visit flagged · ${parsed.street}`
          : `${highCount} high-severity flag${highCount === 1 ? '' : 's'} · ${parsed.street}`,
        subtitle: `${flagSummary} · Mismatch ${audit.mismatch.score.toFixed(1)}`,
        auditId: audit.audit_id,
        address: audit.address,
        homeownerName: audit.homeowner_name,
        ctaLabel: 'Review Flags',
        action: 'flags',
        intent: { tab: 'flags' },
        score: 90 + (needsVisit ? 14 : 0) + Math.min(18, highCount * 6),
        _deadlineMs: deadlineMs,
      })
    }

    // 3. Pending retake stalls
    if (
      audit.checklist_summary.pending_retakes > 0 ||
      audit.session_state.agent_state === 'waiting_retake'
    ) {
      const retakeCount = Math.max(1, audit.checklist_summary.pending_retakes)
      const currentPoint = audit.session_state.current_point_title
      const urgentBoost = !overdue && hoursRemaining <= 24 ? 10 : 0
      alerts.push({
        id: `alert_retake_${audit.audit_id}`,
        severity: overdue || hoursRemaining <= 24 ? 'high' : 'medium',
        category: 'retake_stall',
        title: `Retake stalled (${retakeCount}) · ${parsed.street}`,
        subtitle: currentPoint
          ? `Waiting for clearer photo on ${currentPoint} · ${countdown.label}`
          : `Homeowner photo retake pending · ${countdown.label}`,
        auditId: audit.audit_id,
        address: audit.address,
        homeownerName: audit.homeowner_name,
        ctaLabel: 'Nudge Homeowner',
        action: 'nudge',
        intent: { tab: 'photos' },
        score: 76 + Math.min(15, retakeCount * 4) + urgentBoost,
        _deadlineMs: deadlineMs,
      })
    }

    // 4. High mismatch score without explicit high flag alert
    if (audit.mismatch.score >= 3 && !hasFlagOrMismatchAlert) {
      hasFlagOrMismatchAlert = true
      alerts.push({
        id: `alert_mismatch_${audit.audit_id}`,
        severity: 'high',
        category: 'high_mismatch',
        title: `High mismatch (${audit.mismatch.score.toFixed(1)}) · ${parsed.street}`,
        subtitle: `Recommended action: ${audit.mismatch.suggestion} · ${completed}/${total} pts`,
        auditId: audit.audit_id,
        address: audit.address,
        homeownerName: audit.homeowner_name,
        ctaLabel: 'Inspect Project',
        action: 'review',
        intent: { tab: 'overview' },
        score: 82 + Math.min(16, Math.round(audit.mismatch.score * 2)),
        _deadlineMs: deadlineMs,
      })
    }

    // 5. Ready to approve (strictly enforces full checklist completion + approve suggestion)
    if (
      readyForReview &&
      allPointsComplete &&
      audit.mismatch.suggestion === 'approve' &&
      !audit.flags_summary.needs_site_visit &&
      audit.flags_summary.high === 0
    ) {
      const urgentBoost = hoursRemaining <= 24 ? 12 : 0
      alerts.push({
        id: `alert_approve_${audit.audit_id}`,
        severity: 'info',
        category: 'ready_to_approve',
        title: `Ready to approve · ${parsed.street}`,
        subtitle: `All ${total} checklist points verified · Mismatch ${audit.mismatch.score.toFixed(1)} · ${countdown.label}`,
        auditId: audit.audit_id,
        address: audit.address,
        homeownerName: audit.homeowner_name,
        ctaLabel: 'Review & Approve',
        action: 'approve',
        intent: { tab: 'overview' },
        score: 68 + urgentBoost,
        _deadlineMs: deadlineMs,
      })
    } else if (readyForReview && !hasFlagOrMismatchAlert && !overdue) {
      alerts.push({
        id: `alert_review_${audit.audit_id}`,
        severity: hoursRemaining <= 24 ? 'medium' : 'info',
        category: 'ready_to_approve',
        title: `Awaiting decision · ${parsed.street}`,
        subtitle: `${completed}/${total} pts · Suggested: ${audit.mismatch.suggestion} · ${countdown.label}`,
        auditId: audit.audit_id,
        address: audit.address,
        homeownerName: audit.homeowner_name,
        ctaLabel: 'Inspect Project',
        action: 'review',
        intent: { tab: 'overview' },
        score: 66 + (hoursRemaining <= 24 ? 10 : 0),
        _deadlineMs: deadlineMs,
      })
    }
  }

  alerts.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score
    return a._deadlineMs - b._deadlineMs
  })

  return alerts.map(({ _deadlineMs: _ignored, ...alert }) => alert)
}

/**
 * Pure client-side filter & sort pipeline for the Projects Split-View and Map Explorer.
 */
export function filterAndSortAudits(
  audits: AuditSummary[],
  filters: ProjectFilters
): AuditSummary[] {
  const query = filters.search.trim().toLowerCase()

  const filtered = audits.filter((audit) => {
    // Status filter
    if (filters.status === 'open') {
      if (isAuditClosed(audit.status)) return false
    } else if (filters.status === 'closed') {
      if (!isAuditClosed(audit.status)) return false
    } else if (filters.status !== 'all') {
      if (audit.status !== filters.status) return false
    }

    // Deadline bucket filter
    if (!matchesDeadlineBucket(audit, filters.deadline)) {
      return false
    }

    // Risk tier filter
    if (filters.risk !== 'all') {
      if (getRiskTier(audit.mismatch.score).tier !== filters.risk) {
        return false
      }
    }

    // Online-only toggle
    if (filters.onlineOnly && !audit.session_state.homeowner_online) {
      return false
    }

    // Flagged-only toggle
    if (filters.flaggedOnly) {
      const totalFlags =
        audit.flags_summary.high +
        audit.flags_summary.medium +
        audit.flags_summary.low
      if (totalFlags === 0 && !audit.flags_summary.needs_site_visit) {
        return false
      }
    }

    // Free-text search across address, homeowner name/phone, IDs, active step
    if (query) {
      const haystack = [
        audit.address,
        audit.homeowner_name ?? '',
        audit.homeowner_phone,
        audit.audit_id,
        audit.thread_id,
        audit.session_state.current_point_title ?? '',
      ]
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(query)) return false
    }

    return true
  })

  const sorted = [...filtered]
  const readinessCache =
    filters.sort === 'readiness_asc'
      ? new Map(sorted.map((a) => [a.audit_id, computeReadinessScore(a)]))
      : null

  sorted.sort((a, b) => {
    const aClosed = isAuditClosed(a.status)
    const bClosed = isAuditClosed(b.status)
    const aDeadline = Date.parse(a.deadline_at) || Number.POSITIVE_INFINITY
    const bDeadline = Date.parse(b.deadline_at) || Number.POSITIVE_INFINITY
    const aUpdated = Date.parse(a.updated_at) || 0
    const bUpdated = Date.parse(b.updated_at) || 0

    switch (filters.sort) {
      case 'updated_desc':
        return bUpdated - aUpdated

      case 'mismatch_desc':
        if (b.mismatch.score !== a.mismatch.score) {
          return b.mismatch.score - a.mismatch.score
        }
        return bUpdated - aUpdated

      case 'readiness_asc': {
        const aScore = readinessCache?.get(a.audit_id) ?? computeReadinessScore(a)
        const bScore = readinessCache?.get(b.audit_id) ?? computeReadinessScore(b)
        if (aScore !== bScore) return aScore - bScore
        return aDeadline - bDeadline
      }

      case 'deadline_asc':
      default:
        // Keep open audits ahead of already-decided ones when sorting by SLA urgency
        if (aClosed !== bClosed) return aClosed ? 1 : -1
        if (aDeadline !== bDeadline) return aDeadline - bDeadline
        return bUpdated - aUpdated
    }
  })

  return sorted
}
