/**
 * Shared TypeScript interfaces & navigation contracts for Backoffice Platform v2.
 */

import type { AuditStatus } from '../../api/contracts'

// ---------------------------------------------------------------------------
// Top-level Navigation & Project Tabs
// ---------------------------------------------------------------------------

export type NavSection = 'dashboard' | 'projects' | '3d' | 'eval'

export type ProjectTab =
  | 'overview'
  | 'checklist'
  | 'photos'
  | 'conversation'
  | 'tour3d'
  | 'flags'

export type ProjectsViewMode = 'split' | 'list' | 'map'

// ---------------------------------------------------------------------------
// Filtering, Sorting & Map Viewport
// ---------------------------------------------------------------------------

export type ProjectStatusFilter = 'all' | 'open' | 'closed' | AuditStatus | AuditStatus[]

export type ProjectSort = 'updated_desc' | 'created_desc'

export interface ProjectFilters {
  search: string
  status: ProjectStatusFilter
  onlineOnly: boolean
  flaggedOnly: boolean
  sort: ProjectSort
}

export const DEFAULT_PROJECT_FILTERS: ProjectFilters = {
  search: '',
  status: 'all',
  onlineOnly: false,
  flaggedOnly: false,
  sort: 'updated_desc',
}

export interface GeoPoint {
  lat: number
  lng: number
  city?: string
  district?: string
  source: 'known' | 'geocoded' | 'derived'
}

export interface MapBounds {
  north: number
  south: number
  east: number
  west: number
}

// ---------------------------------------------------------------------------
// Cross-Tab Evidence Deep-Linking & Toasts
// ---------------------------------------------------------------------------

export interface ProjectNavigationIntent {
  tab?: ProjectTab
  photoFile?: string
  pointId?: string
  turnId?: string
  messageId?: string
}

export type ToastTone = 'success' | 'info' | 'warning' | 'error'

export interface ToastItem {
  id: string
  tone: ToastTone
  title: string
  detail?: string
}

// ---------------------------------------------------------------------------
// Semantic Presentation Metadata
// ---------------------------------------------------------------------------

export type SemanticTone =
  | 'slate'
  | 'sky'
  | 'amber'
  | 'orange'
  | 'emerald'
  | 'indigo'
  | 'rose'

export interface StatusMeta {
  label: string
  tone: SemanticTone
  dotClass: string
  badgeClass: string
}

export interface AgentStateMeta {
  label: string
  tone: SemanticTone
  pulse: boolean
  dotClass: string
  badgeClass: string
}

export interface ParsedAddress {
  street: string
  postalCode?: string
  city?: string
  shortLabel: string
}

// ---------------------------------------------------------------------------
// Executive Dashboard Analytics & Priority Alerts
// ---------------------------------------------------------------------------

export interface StatusFunnelItem {
  key: 'pending_contact' | 'in_progress' | 'submitted' | 'more_requested' | 'decided'
  label: string
  count: number
  tone: SemanticTone
  filterStatus: ProjectStatusFilter
}

export interface DashboardMetrics {
  total: number
  active: number
  inProgress: number
  pendingContact: number
  moreRequested: number
  readyForReview: number
  decided: number
  approved: number
  callRequested: number
  visitRequested: number
  needsSiteVisitCount: number
  onlineHomeownersCount: number
  pendingRetakesTotal: number
  totalFlagsCount: number
  highFlagsCount: number
  totalEstimatedKwp: number
  totalAnnualMwh: number
  propertiesWithSolarCount: number
  statusFunnel: StatusFunnelItem[]
}

export type AlertSeverity = 'critical' | 'high' | 'medium' | 'info'

export type AlertActionKind = 'review' | 'nudge' | 'flags' | 'approve'

export interface PriorityAlert {
  id: string
  severity: AlertSeverity
  category:
    | 'site_visit_flag'
    | 'ready_to_approve'
    | 'retake_stall'
  title: string
  subtitle: string
  auditId: string
  address: string
  homeownerName?: string | null
  ctaLabel: string
  action: AlertActionKind
  intent?: ProjectNavigationIntent
  score: number
}
