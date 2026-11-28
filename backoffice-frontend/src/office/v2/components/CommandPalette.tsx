import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Box,
  Clock,
  Filter,
  LayoutDashboard,
  MapPin,
  Plus,
  RefreshCw,
  Search,
  Smartphone,
  Wifi,
  X,
} from 'lucide-react'
import type { AuditSummary } from '../../../api/contracts'
import type { NavSection, ProjectFilters, ProjectNavigationIntent } from '../types'
import {
  formatDeadlineCountdown,
  getStatusMeta,
  isAuditClosed,
  isAuditReadyForReview,
  matchesDeadlineBucket,
} from '../utils/formatters'

export interface CommandPaletteProps {
  open: boolean
  onClose: () => void
  audits: AuditSummary[]
  onlinePhoneSet?: Set<string>
  onOpenProject: (auditId: string, intent?: ProjectNavigationIntent) => void
  onNavigateSection: (section: NavSection) => void
  onApplyQuickFilter: (patch: Partial<ProjectFilters>) => void
  onOpenNewAudit: () => void
  onRefresh: () => void
  onOpenHomeownerApp?: () => void
}

type PaletteGroup = 'Projects' | 'Quick Filters' | 'Views' | 'Actions'

interface PaletteEntry {
  id: string
  group: PaletteGroup
  title: string
  subtitle?: string
  keywords: string
  badge?: string
  badgeClass?: string
  urgencyLabel?: string
  urgencyClass?: string
  online?: boolean
  icon: 'project' | 'dashboard' | 'map' | '3d' | 'eval' | 'filter' | 'overdue' | 'online' | 'new' | 'refresh' | 'homeowner'
  onSelect: () => void
}

function fuzzyScore(query: string, text: string): number {
  const q = query.trim().toLowerCase()
  if (!q) return 1
  const target = text.toLowerCase()
  if (target === q) return 120
  if (target.startsWith(q)) return 95
  const idx = target.indexOf(q)
  if (idx !== -1) return 75 - Math.min(idx, 30)

  // Token match (all space-separated terms present)
  const terms = q.split(/\s+/).filter(Boolean)
  if (terms.length > 1 && terms.every((t) => target.includes(t))) {
    return 65
  }

  // Subsequence match
  let qi = 0
  let streak = 0
  let bestStreak = 0
  for (let ti = 0; ti < target.length && qi < q.length; ti++) {
    if (target[ti] === q[qi]) {
      qi += 1
      streak += 1
      if (streak > bestStreak) bestStreak = streak
    } else {
      streak = 0
    }
  }
  if (qi === q.length) {
    return 30 + bestStreak * 2
  }
  return 0
}

function renderIcon(kind: PaletteEntry['icon']) {
  const base = 'h-4 w-4 shrink-0'
  switch (kind) {
    case 'dashboard':
      return <LayoutDashboard className={`${base} text-slate-500`} />
    case 'map':
      return <MapPin className={`${base} text-emerald-600`} />
    case '3d':
      return <Box className={`${base} text-indigo-600`} />
    case 'eval':
      return <Activity className={`${base} text-sky-600`} />
    case 'overdue':
      return <AlertTriangle className={`${base} text-rose-600`} />
    case 'online':
      return <Wifi className={`${base} text-emerald-600`} />
    case 'filter':
      return <Filter className={`${base} text-amber-600`} />
    case 'new':
      return <Plus className={`${base} text-emerald-600`} />
    case 'refresh':
      return <RefreshCw className={`${base} text-slate-500`} />
    case 'homeowner':
      return <Smartphone className={`${base} text-slate-500`} />
    default:
      return <MapPin className={`${base} text-slate-400`} />
  }
}

export function CommandPalette({
  open,
  onClose,
  audits,
  onlinePhoneSet,
  onOpenProject,
  onNavigateSection,
  onApplyQuickFilter,
  onOpenNewAudit,
  onRefresh,
  onOpenHomeownerApp,
}: CommandPaletteProps) {
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const listRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) return
    setQuery('')
    setActiveIndex(0)
    const frame = window.requestAnimationFrame(() => {
      inputRef.current?.focus()
    })
    return () => window.cancelAnimationFrame(frame)
  }, [open])

  const allEntries = useMemo<PaletteEntry[]>(() => {
    const overdueCount = audits.filter((a) => matchesDeadlineBucket(a, 'overdue')).length
    const due24Count = audits.filter((a) => matchesDeadlineBucket(a, 'due_24h')).length
    const readyCount = audits.filter((a) => isAuditReadyForReview(a)).length
    const highRiskCount = audits.filter((a) => !isAuditClosed(a.status) && a.mismatch.score >= 3).length
    const onlineCount = audits.filter(
      (a) => a.session_state.homeowner_online || Boolean(onlinePhoneSet?.has(a.homeowner_phone))
    ).length

    const projectEntries: PaletteEntry[] = audits.map((audit) => {
      const statusMeta = getStatusMeta(audit.status, audit.is_overdue)
      const countdown = formatDeadlineCountdown(audit.deadline_at, audit.is_overdue)
      const closed = isAuditClosed(audit.status)
      const isOnline =
        audit.session_state.homeowner_online || Boolean(onlinePhoneSet?.has(audit.homeowner_phone))

      const urgencyClass = closed
        ? 'text-slate-400'
        : countdown.urgency === 'overdue'
          ? 'text-rose-700 font-semibold'
          : countdown.urgency === 'critical'
            ? 'text-amber-700 font-semibold'
            : 'text-slate-500'

      return {
        id: `project:${audit.audit_id}`,
        group: 'Projects',
        title: audit.address,
        subtitle: `${audit.homeowner_name || 'Homeowner'} · ${audit.homeowner_phone} · ${audit.checklist_summary.completed_points}/${audit.checklist_summary.total_points} pts`,
        keywords: [
          audit.address,
          audit.homeowner_name ?? '',
          audit.homeowner_phone,
          audit.audit_id,
          audit.status,
          statusMeta.label,
          audit.is_overdue ? 'overdue sla' : '',
          audit.mismatch.suggestion,
          isOnline ? 'online live' : '',
        ].join(' '),
        badge: statusMeta.label,
        badgeClass: statusMeta.badgeClass,
        urgencyLabel: closed ? undefined : countdown.shortLabel,
        urgencyClass,
        online: isOnline,
        icon: 'project',
        onSelect: () => {
          onOpenProject(audit.audit_id)
          onClose()
        },
      }
    })

    const viewEntries: PaletteEntry[] = [
      {
        id: 'view:dashboard',
        group: 'Views',
        title: 'Dashboard',
        subtitle: 'Executive KPIs, SLA urgency horizon & priority alerts',
        keywords: 'dashboard overview kpi metrics home alerts sla',
        icon: 'dashboard',
        onSelect: () => {
          onNavigateSection('dashboard')
          onClose()
        },
      },
      {
        id: 'view:projects',
        group: 'Views',
        title: 'Projects & Map Explorer',
        subtitle: 'Split-view audit list & clustered Leaflet map',
        keywords: 'projects map split view explorer list audits geocoding',
        icon: 'map',
        onSelect: () => {
          onNavigateSection('projects')
          onClose()
        },
      },
      {
        id: 'view:3d',
        group: 'Views',
        title: '3D Site Tours',
        subtitle: 'Gaussian Splatting house tour studio & clearance tool',
        keywords: '3d tour splat viewer house gaussian reconstruction measure',
        icon: '3d',
        onSelect: () => {
          onNavigateSection('3d')
          onClose()
        },
      },
      {
        id: 'view:eval',
        group: 'Views',
        title: 'AI Quality Evals',
        subtitle: 'Verdict accuracy, simulated homeowner runs & failure audit',
        keywords: 'eval quality ai metrics accuracy simulated homeowner benchmark',
        icon: 'eval',
        onSelect: () => {
          onNavigateSection('eval')
          onClose()
        },
      },
    ]

    const filterEntries: PaletteEntry[] = [
      {
        id: 'filter:overdue',
        group: 'Quick Filters',
        title: 'Show Overdue Projects',
        subtitle: 'Jump to SLA-breached active audits',
        keywords: 'filter overdue sla late urgent red',
        badge: `${overdueCount}`,
        badgeClass: overdueCount > 0 ? 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20' : 'bg-slate-100 text-slate-500',
        icon: 'overdue',
        onSelect: () => {
          onApplyQuickFilter({ deadline: 'overdue', status: 'all', onlineOnly: false, risk: 'all' })
          onClose()
        },
      },
      {
        id: 'filter:due24h',
        group: 'Quick Filters',
        title: 'Show Due < 24h',
        subtitle: 'Active audits approaching SLA within 24 hours',
        keywords: 'filter due 24h critical deadline soon',
        badge: `${due24Count}`,
        badgeClass: due24Count > 0 ? 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-600/20' : 'bg-slate-100 text-slate-500',
        icon: 'filter',
        onSelect: () => {
          onApplyQuickFilter({ deadline: 'due_24h', status: 'all', onlineOnly: false, risk: 'all' })
          onClose()
        },
      },
      {
        id: 'filter:ready',
        group: 'Quick Filters',
        title: 'Show Ready to Review',
        subtitle: 'Submitted audits awaiting planner decision',
        keywords: 'filter ready review submitted approve',
        badge: `${readyCount}`,
        badgeClass: readyCount > 0 ? 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20' : 'bg-slate-100 text-slate-500',
        icon: 'filter',
        onSelect: () => {
          onApplyQuickFilter({ status: 'submitted', deadline: 'all', onlineOnly: false, risk: 'all' })
          onClose()
        },
      },
      {
        id: 'filter:online',
        group: 'Quick Filters',
        title: 'Show Online Homeowners',
        subtitle: 'Projects where the homeowner is connected live right now',
        keywords: 'filter online homeowners live connected active chat',
        badge: `${onlineCount}`,
        badgeClass: onlineCount > 0 ? 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20' : 'bg-slate-100 text-slate-500',
        icon: 'online',
        onSelect: () => {
          onApplyQuickFilter({ onlineOnly: true, status: 'all', deadline: 'all', risk: 'all' })
          onClose()
        },
      },
      {
        id: 'filter:high_risk',
        group: 'Quick Filters',
        title: 'Show High-Risk Projects',
        subtitle: 'Mismatch score >= 3.0 requiring close inspection',
        keywords: 'filter high risk mismatch flags site visit',
        badge: `${highRiskCount}`,
        badgeClass: highRiskCount > 0 ? 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20' : 'bg-slate-100 text-slate-500',
        icon: 'overdue',
        onSelect: () => {
          onApplyQuickFilter({ risk: 'high', status: 'open', deadline: 'all', onlineOnly: false })
          onClose()
        },
      },
    ]

    const actionEntries: PaletteEntry[] = [
      {
        id: 'action:new_audit',
        group: 'Actions',
        title: 'Start New Audit',
        subtitle: 'Create a remote pre-install site check for a homeowner',
        keywords: 'new create audit start visit homeowner phone',
        icon: 'new',
        onSelect: () => {
          onClose()
          onOpenNewAudit()
        },
      },
      {
        id: 'action:refresh',
        group: 'Actions',
        title: 'Refresh Data',
        subtitle: 'Sync latest audits, presence, and telemetry',
        keywords: 'refresh reload sync fetch data',
        icon: 'refresh',
        onSelect: () => {
          onRefresh()
          onClose()
        },
      },
    ]

    if (onOpenHomeownerApp) {
      actionEntries.push({
        id: 'action:homeowner_app',
        group: 'Actions',
        title: 'Open Homeowner App Preview',
        subtitle: 'Inspect the homeowner mobile messaging experience',
        keywords: 'homeowner app preview demo mobile chat',
        icon: 'homeowner',
        onSelect: () => {
          onClose()
          onOpenHomeownerApp()
        },
      })
    }

    return [...actionEntries, ...viewEntries, ...filterEntries, ...projectEntries]
  }, [
    audits,
    onlinePhoneSet,
    onApplyQuickFilter,
    onClose,
    onNavigateSection,
    onOpenHomeownerApp,
    onOpenNewAudit,
    onOpenProject,
    onRefresh,
  ])

  const filteredEntries = useMemo(() => {
    const q = query.trim()
    if (!q) {
      // Show concise default set: top 6 projects + views + quick filters + actions
      const projects = allEntries.filter((e) => e.group === 'Projects').slice(0, 6)
      const rest = allEntries.filter((e) => e.group !== 'Projects')
      return [...projects, ...rest]
    }

    return allEntries
      .map((entry) => ({
        entry,
        score: Math.max(
          fuzzyScore(q, entry.title) * 1.2,
          fuzzyScore(q, `${entry.title} ${entry.subtitle ?? ''} ${entry.keywords}`)
        ),
      }))
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 24)
      .map((item) => item.entry)
  }, [allEntries, query])

  const grouped = useMemo(() => {
    const order: PaletteGroup[] = ['Projects', 'Quick Filters', 'Views', 'Actions']
    const groups: Array<{ group: PaletteGroup; items: Array<{ entry: PaletteEntry; flatIndex: number }> }> = []
    let cursor = 0
    for (const g of order) {
      const matches = filteredEntries.filter((e) => e.group === g)
      if (matches.length === 0) continue
      groups.push({
        group: g,
        items: matches.map((entry) => ({ entry, flatIndex: cursor++ })),
      })
    }
    return groups
  }, [filteredEntries])

  const orderedFlat = useMemo(
    () => grouped.flatMap((g) => g.items.map((item) => item.entry)),
    [grouped]
  )

  useEffect(() => {
    setActiveIndex(0)
  }, [query])

  useEffect(() => {
    if (!open) return
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        onClose()
      } else if (e.key === 'ArrowDown') {
        e.preventDefault()
        setActiveIndex((prev) =>
          orderedFlat.length === 0 ? 0 : (prev + 1) % orderedFlat.length
        )
      } else if (e.key === 'ArrowUp') {
        e.preventDefault()
        setActiveIndex((prev) =>
          orderedFlat.length === 0 ? 0 : (prev - 1 + orderedFlat.length) % orderedFlat.length
        )
      } else if (e.key === 'Enter') {
        e.preventDefault()
        const target = orderedFlat[activeIndex]
        if (target) target.onSelect()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, activeIndex, orderedFlat, onClose])

  useEffect(() => {
    if (!open || !listRef.current) return
    const activeEl = listRef.current.querySelector<HTMLElement>('[data-palette-active="true"]')
    activeEl?.scrollIntoView({ block: 'nearest' })
  }, [activeIndex, open])

  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-slate-900/45 px-4 pt-[10vh] backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-label="Command palette"
      onClick={onClose}
    >
      <div
        className="rsc-fade-in w-full max-w-xl overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Search Input */}
        <div className="flex items-center gap-2.5 border-b border-slate-200/90 px-4 py-3">
          <Search className="h-4 w-4 shrink-0 text-slate-400" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search projects by address, homeowner, phone, or jump to view..."
            className="w-full bg-transparent text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              aria-label="Clear search"
              className="inline-flex h-6 w-6 items-center justify-center rounded-md text-slate-400 hover:bg-slate-100 hover:text-slate-600"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
          <kbd className="hidden rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] font-medium text-slate-400 sm:inline-block">
            ESC
          </kbd>
        </div>

        {/* Results */}
        <div ref={listRef} className="rsc-scrollbar max-h-[60vh] overflow-y-auto p-2">
          {orderedFlat.length === 0 ? (
            <div className="px-4 py-10 text-center">
              <p className="text-sm font-medium text-slate-700">No matching results</p>
              <p className="mt-1 text-xs text-slate-400">
                Try an address, homeowner name, phone number, or view name.
              </p>
            </div>
          ) : (
            <div className="space-y-3">
              {grouped.map(({ group, items }) => (
                <div key={group}>
                  <p className="px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    {group}
                  </p>
                  <div className="space-y-0.5">
                    {items.map(({ entry, flatIndex }) => {
                      const isActive = flatIndex === activeIndex
                      return (
                        <button
                          key={entry.id}
                          type="button"
                          data-palette-active={isActive ? 'true' : 'false'}
                          onMouseEnter={() => setActiveIndex(flatIndex)}
                          onClick={entry.onSelect}
                          className={`flex w-full items-center gap-3 rounded-xl px-2.5 py-2 text-left transition-colors ${
                            isActive ? 'bg-emerald-50/90 text-slate-900' : 'text-slate-700 hover:bg-slate-50'
                          }`}
                        >
                          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-slate-200/80 bg-white">
                            {renderIcon(entry.icon)}
                          </span>

                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              {entry.online && (
                                <span
                                  title="Homeowner online"
                                  className="inline-block h-2 w-2 shrink-0 animate-pulse rounded-full bg-emerald-500"
                                />
                              )}
                              <p className="truncate text-xs font-semibold text-slate-900">
                                {entry.title}
                              </p>
                            </div>
                            {entry.subtitle && (
                              <p className="rsc-num truncate text-[11px] text-slate-500">
                                {entry.subtitle}
                              </p>
                            )}
                          </div>

                          <div className="flex shrink-0 items-center gap-1.5">
                            {entry.urgencyLabel && (
                              <span
                                className={`rsc-num inline-flex items-center gap-0.5 text-[11px] ${entry.urgencyClass ?? 'text-slate-500'}`}
                              >
                                <Clock className="h-3 w-3" />
                                {entry.urgencyLabel}
                              </span>
                            )}
                            {entry.badge && (
                              <span
                                className={`rsc-num rounded-full px-2 py-0.5 text-[10px] font-semibold ${entry.badgeClass ?? 'bg-slate-100 text-slate-600'}`}
                              >
                                {entry.badge}
                              </span>
                            )}
                            {isActive && <ArrowRight className="h-3.5 w-3.5 text-emerald-600" />}
                          </div>
                        </button>
                      )
                    })}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Footer Hints */}
        <div className="flex items-center justify-between border-t border-slate-100 bg-slate-50/70 px-4 py-2 text-[11px] text-slate-400">
          <div className="flex items-center gap-3">
            <span>
              <kbd className="rounded border border-slate-200 bg-white px-1 py-0.5 font-mono text-[10px] text-slate-500">
                ↑↓
              </kbd>{' '}
              Navigate
            </span>
            <span>
              <kbd className="rounded border border-slate-200 bg-white px-1 py-0.5 font-mono text-[10px] text-slate-500">
                ↵
              </kbd>{' '}
              Open
            </span>
            <span>
              <kbd className="rounded border border-slate-200 bg-white px-1 py-0.5 font-mono text-[10px] text-slate-500">
                Esc
              </kbd>{' '}
              Close
            </span>
          </div>
          <span className="rsc-num">{audits.length} projects indexed</span>
        </div>
      </div>
    </div>
  )
}
