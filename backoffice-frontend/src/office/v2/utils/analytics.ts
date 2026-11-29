/**
 * Executive analytics, priority alert ranking, and client-side filtering/sorting
 * for the Backoffice Platform v2 workspace.
 */

import type { AuditSummary, OnlinePhone } from '../../../api/contracts'
import { normalizePhoneNumber } from '../../../api/contracts'
import type {
  DashboardMetrics,
  PriorityAlert,
  ProjectFilters,
  StatusFunnelItem,
} from '../types'
import {
  extractCityOrStreet,
  isAuditClosed,
  isAuditReadyForReview,
} from './formatters'

function roundOneDecimal(value: number): number {
  return Math.round(value * 10) / 10
}

/**
 * Aggregates executive KPIs, workflow funnel, and solar/PV roof capacity totals.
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

  let needsSiteVisitCount = 0
  let pendingRetakesTotal = 0
  let totalFlagsCount = 0
  let highFlagsCount = 0

  let totalEstimatedKwp = 0
  let totalAnnualKwh = 0
  let propertiesWithSolarCount = 0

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
    }

    if (audit.session_state.homeowner_online && audit.homeowner_phone) {
      onlinePhoneSet.add(normalizePhoneNumber(audit.homeowner_phone))
    }

    if (audit.flags_summary.needs_site_visit) {
      needsSiteVisitCount += 1
    }

    pendingRetakesTotal += audit.checklist_summary.pending_retakes
    highFlagsCount += audit.flags_summary.high
    totalFlagsCount +=
      audit.flags_summary.high + audit.flags_summary.medium + audit.flags_summary.low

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
      label: 'Awaits Approval',
      count: submitted,
      tone: 'amber',
      filterStatus: 'submitted',
    },
    {
      key: 'more_requested',
      label: 'Requires attention',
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

  return {
    total,
    active,
    inProgress,
    pendingContact,
    moreRequested,
    readyForReview,
    decided,
    approved,
    callRequested,
    visitRequested,
    needsSiteVisitCount,
    onlineHomeownersCount: onlinePhoneSet.size,
    pendingRetakesTotal,
    totalFlagsCount,
    highFlagsCount,
    totalEstimatedKwp: roundOneDecimal(totalEstimatedKwp),
    totalAnnualMwh: roundOneDecimal(totalAnnualKwh / 1000),
    propertiesWithSolarCount,
    statusFunnel,
  }
}

/**
 * Generates and ranks high-signal operational alerts for installers and auditors.
 * Evaluates only open (undecided) audits so resolved items never create alert fatigue.
 */
export function buildPriorityAlerts(audits: AuditSummary[]): PriorityAlert[] {
  const alerts: Array<PriorityAlert & { _updatedMs: number }> = []

  for (const audit of audits) {
    if (isAuditClosed(audit.status)) continue

    const parsed = extractCityOrStreet(audit.address)
    const updatedMs = Date.parse(audit.updated_at) || 0
    const completed = audit.checklist_summary.completed_points
    const total = audit.checklist_summary.total_points
    const allPointsComplete = total > 0 && completed >= total
    const readyForReview = isAuditReadyForReview(audit)

    let hasFlagAlert = false

    // 1. High-severity or site-visit-required flags
    if (audit.flags_summary.needs_site_visit || audit.flags_summary.high > 0) {
      hasFlagAlert = true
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
        subtitle: flagSummary,
        auditId: audit.audit_id,
        address: audit.address,
        homeownerName: audit.homeowner_name,
        ctaLabel: 'Review Flags',
        action: 'flags',
        intent: { tab: 'flags' },
        score: 90 + (needsVisit ? 14 : 0) + Math.min(18, highCount * 6),
        _updatedMs: updatedMs,
      })
    }

    // 2. Pending retake stalls
    if (
      audit.checklist_summary.pending_retakes > 0 ||
      audit.session_state.agent_state === 'waiting_retake'
    ) {
      const retakeCount = Math.max(1, audit.checklist_summary.pending_retakes)
      const currentPoint = audit.session_state.current_point_title
      alerts.push({
        id: `alert_retake_${audit.audit_id}`,
        severity: 'medium',
        category: 'retake_stall',
        title: `Retake stalled (${retakeCount}) · ${parsed.street}`,
        subtitle: currentPoint
          ? `Waiting for clearer photo on ${currentPoint}`
          : 'Homeowner photo retake pending',
        auditId: audit.audit_id,
        address: audit.address,
        homeownerName: audit.homeowner_name,
        ctaLabel: 'Nudge Homeowner',
        action: 'nudge',
        intent: { tab: 'photos' },
        score: 76 + Math.min(15, retakeCount * 4),
        _updatedMs: updatedMs,
      })
    }

    // 3. Ready to review / approve
    if (
      readyForReview &&
      allPointsComplete &&
      !audit.flags_summary.needs_site_visit &&
      audit.flags_summary.high === 0
    ) {
      alerts.push({
        id: `alert_approve_${audit.audit_id}`,
        severity: 'info',
        category: 'ready_to_approve',
        title: `Ready to approve · ${parsed.street}`,
        subtitle: `All ${total} checklist points verified`,
        auditId: audit.audit_id,
        address: audit.address,
        homeownerName: audit.homeowner_name,
        ctaLabel: 'Review & Approve',
        action: 'approve',
        intent: { tab: 'checklist' },
        score: 68,
        _updatedMs: updatedMs,
      })
    } else if (readyForReview && !hasFlagAlert) {
      alerts.push({
        id: `alert_review_${audit.audit_id}`,
        severity: 'info',
        category: 'ready_to_approve',
        title: `Awaiting decision · ${parsed.street}`,
        subtitle: `${completed}/${total} pts completed`,
        auditId: audit.audit_id,
        address: audit.address,
        homeownerName: audit.homeowner_name,
        ctaLabel: 'Inspect Project',
        action: 'review',
        intent: { tab: 'checklist' },
        score: 66,
        _updatedMs: updatedMs,
      })
    }
  }

  alerts.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score
    return b._updatedMs - a._updatedMs
  })

  return alerts.map(({ _updatedMs: _ignored, ...alert }) => alert)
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
    if (Array.isArray(filters.status)) {
      if (filters.status.length > 0 && !filters.status.includes(audit.status)) {
        return false
      }
    } else if (filters.status === 'open') {
      if (isAuditClosed(audit.status)) return false
    } else if (filters.status === 'closed') {
      if (!isAuditClosed(audit.status)) return false
    } else if (filters.status !== 'all') {
      if (audit.status !== filters.status) return false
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
  sorted.sort((a, b) => {
    if (filters.sort === 'created_desc') {
      return (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0)
    }
    return (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0)
  })

  return sorted
}
