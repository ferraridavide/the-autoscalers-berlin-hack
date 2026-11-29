import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  ArrowUpDown,
  Calendar,
  Check,
  Flag,
  KeyRound,
  LayoutDashboard,
  List,
  LogOut,
  Map as MapIcon,
  MapPin,
  PanelLeftOpen,
  Plus,
  Search,
  UploadCloud,
  User,
  UserCheck,
  X,
} from 'lucide-react'
import type { AuditStatus, AuditSummary } from '../../../api/contracts'
import type { NavSection, ProjectFilters, ProjectSort } from '../types'
import {
  extractCityOrStreet,
  formatDateShort,
  getEffectiveChecklistTotal,
  getStatusMeta,
  isAuditClosed,
} from '../utils/formatters'

type SidebarFilterKey = 'all' | AuditStatus

const SIDEBAR_STATUS_ORDER: Array<{ key: AuditStatus; label: string; dotClass: string }> = [
  { key: 'in_progress', label: 'In progress', dotClass: 'bg-sky-500' },
  { key: 'submitted', label: 'Awaits approval', dotClass: 'bg-teal-500' },
  { key: 'more_requested', label: 'Requires attention', dotClass: 'bg-orange-500' },
  { key: 'pending_contact', label: 'Pending contact', dotClass: 'bg-slate-400' },
  { key: 'approved', label: 'Approved', dotClass: 'bg-emerald-500' },
  { key: 'call', label: 'Call scheduled', dotClass: 'bg-indigo-500' },
  { key: 'call_confirmed', label: 'Call accepted', dotClass: 'bg-emerald-500' },
  { key: 'call_rejected', label: 'Call rejected', dotClass: 'bg-rose-500' },
  { key: 'visit', label: 'Site visit', dotClass: 'bg-rose-500' },
]

const STATUS_RING_STROKE: Record<AuditStatus, string> = {
  pending_contact: 'stroke-slate-400',
  in_progress: 'stroke-sky-500',
  submitted: 'stroke-teal-500',
  more_requested: 'stroke-orange-500',
  approved: 'stroke-emerald-500',
  call: 'stroke-indigo-500',
  call_confirmed: 'stroke-emerald-500',
  call_rejected: 'stroke-rose-500',
  visit: 'stroke-rose-500',
}

function SidebarChecklistRing({
  completed,
  total,
  status,
}: {
  completed: number
  total: number
  status: AuditStatus
}) {
  const radius = 6.5
  const circumference = 2 * Math.PI * radius
  const ratio = total > 0 ? Math.min(1, Math.max(0, completed / total)) : 0
  const dashOffset = circumference * (1 - ratio)
  const strokeClass = STATUS_RING_STROKE[status] ?? 'stroke-slate-400'

  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 18 18"
      className="shrink-0 -rotate-90"
      aria-label={`Checklist ${completed}/${total}`}
    >
      <circle
        cx="9"
        cy="9"
        r={radius}
        fill="none"
        strokeWidth="2.2"
        className={`${strokeClass} opacity-25`}
      />
      <circle
        cx="9"
        cy="9"
        r={radius}
        fill="none"
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeDasharray={circumference}
        strokeDashoffset={dashOffset}
        className={strokeClass}
      />
    </svg>
  )
}

export interface SidebarProps {
  activeSection: NavSection
  audits: AuditSummary[]
  filteredAudits: AuditSummary[]
  filters: ProjectFilters
  onChangeFilters: (patch: Partial<ProjectFilters>) => void
  onCreateNewAudit: () => void
  selectedAuditId: string | null
  collapsed: boolean
  onToggleCollapse: () => void
  mobileOpen: boolean
  onCloseMobile: () => void
  onSelectSection: (section: NavSection) => void
  onSelectProject: (auditId: string) => void
  userPhone?: string | null
  onLogout?: () => void
  onOpenApiKeys?: () => void
}

export function Sidebar({
  activeSection,
  audits,
  filteredAudits,
  filters,
  onChangeFilters,
  onCreateNewAudit,
  selectedAuditId,
  collapsed,
  onToggleCollapse,
  mobileOpen,
  onCloseMobile,
  onSelectSection,
  onSelectProject,
  userPhone = null,
  onLogout,
  onOpenApiKeys,
}: SidebarProps) {
  const [logoutConfirmOpen, setLogoutConfirmOpen] = useState(false)
  const [sortMenuOpen, setSortMenuOpen] = useState(false)
  const logoutMenuRef = useRef<HTMLDivElement | null>(null)
  const sortMenuRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!logoutConfirmOpen && !sortMenuOpen) return
    const handlePointerDown = (e: MouseEvent) => {
      if (logoutMenuRef.current && !logoutMenuRef.current.contains(e.target as Node)) {
        setLogoutConfirmOpen(false)
      }
      if (sortMenuRef.current && !sortMenuRef.current.contains(e.target as Node)) {
        setSortMenuOpen(false)
      }
    }
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setLogoutConfirmOpen(false)
        setSortMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', handlePointerDown)
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      window.removeEventListener('keydown', handleKeyDown)
    }
  }, [logoutConfirmOpen, sortMenuOpen])

  const filterCounts = useMemo(() => {
    const counts = new Map<AuditStatus, number>()
    for (const a of audits) {
      counts.set(a.status, (counts.get(a.status) ?? 0) + 1)
    }
    return counts
  }, [audits])

  const selectedStatuses = useMemo(() => {
    if (Array.isArray(filters.status)) return new Set<AuditStatus>(filters.status)
    if (filters.status === 'open') {
      return new Set<AuditStatus>(
        SIDEBAR_STATUS_ORDER.map((o) => o.key).filter((k) => !isAuditClosed(k))
      )
    }
    if (filters.status === 'closed') {
      return new Set<AuditStatus>(
        SIDEBAR_STATUS_ORDER.map((o) => o.key).filter((k) => isAuditClosed(k))
      )
    }
    if (filters.status !== 'all') {
      return new Set<AuditStatus>([filters.status])
    }
    return new Set<AuditStatus>()
  }, [filters.status])

  const isAllSelected = selectedStatuses.size === 0

  function handleToggleStatusPill(key: AuditStatus) {
    const next = new Set(selectedStatuses)
    if (next.has(key)) {
      next.delete(key)
    } else {
      next.add(key)
    }
    const nextList = Array.from(next)
    onChangeFilters({ status: nextList.length === 0 ? 'all' : nextList })
  }

  function renderNavBody(isCompact: boolean, isMobileDrawer: boolean) {
    const handleNav = (section: NavSection) => {
      onSelectSection(section)
      if (isMobileDrawer) onCloseMobile()
    }

    const handleProjectClick = (auditId: string) => {
      onSelectProject(auditId)
      if (isMobileDrawer) onCloseMobile()
    }

    const isDashboardActive = activeSection === 'dashboard'
    const isMapActive = activeSection === 'projects' && !selectedAuditId
    const isEvalActive = activeSection === 'eval'

    const navItemClass = (active: boolean) =>
      `group relative flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-900/30 ${
        isCompact ? 'justify-center px-0' : ''
      } ${
        active
          ? 'bg-slate-900 font-semibold text-white shadow-2xs'
          : 'text-slate-600 hover:bg-slate-100/80 hover:text-slate-900'
      }`

    return (
      <div className="flex h-full flex-col bg-white">
        {/* Brand Header */}
        <div
          className={`flex h-14 shrink-0 items-center border-b border-slate-200/90 ${
            isCompact ? 'justify-center px-2' : 'justify-between px-3.5'
          }`}
        >
          <button
            type="button"
            onClick={() => handleNav('dashboard')}
            title="SiteCheck · Solar & Site Ops"
            className="flex min-w-0 items-center gap-2.5 rounded-lg text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-900/30"
          >
            <span
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-900 text-base font-bold leading-none text-white shadow-xs"
              style={{ fontFamily: 'ui-rounded, "SF Pro Rounded", system-ui, sans-serif' }}
            >
              R
            </span>
            {!isCompact && (
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold tracking-tight text-slate-900">
                  SiteCheck
                </p>
                <p className="truncate text-[10px] font-medium uppercase tracking-wider text-slate-400">
                  Solar &amp; Site Ops
                </p>
              </div>
            )}
          </button>

          {isMobileDrawer && (
            <button
              type="button"
              onClick={onCloseMobile}
              aria-label="Close navigation menu"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-800"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        {/* Primary Navigation: Dashboard + Map */}
        <nav aria-label="Primary navigation" className="shrink-0 space-y-1 border-b border-slate-100 px-2.5 py-3">
          <button
            type="button"
            onClick={() => handleNav('dashboard')}
            title="Dashboard"
            className={navItemClass(isDashboardActive)}
          >
            <LayoutDashboard
              className={`h-4 w-4 shrink-0 ${
                isDashboardActive
                  ? 'text-white'
                  : 'text-slate-400 group-hover:text-slate-600'
              }`}
            />
            {!isCompact && <span className="flex-1 truncate text-left">Dashboard</span>}
          </button>

          <button
            type="button"
            onClick={() => handleNav('projects')}
            title="Map"
            className={navItemClass(isMapActive)}
          >
            <MapIcon
              className={`h-4 w-4 shrink-0 ${
                isMapActive
                  ? 'text-white'
                  : 'text-slate-400 group-hover:text-slate-600'
              }`}
            />
            {!isCompact && <span className="flex-1 truncate text-left">Map</span>}
          </button>

          <button
            type="button"
            onClick={() => handleNav('eval')}
            title="Telemetry & Evals"
            className={navItemClass(isEvalActive)}
          >
            <Activity
              className={`h-4 w-4 shrink-0 ${
                isEvalActive
                  ? 'text-white'
                  : 'text-slate-400 group-hover:text-slate-600'
              }`}
            />
            {!isCompact && <span className="flex-1 truncate text-left">Telemetry &amp; Evals</span>}
          </button>

          {isCompact && (
            <button
              type="button"
              onClick={onToggleCollapse}
              title={`Projects (${audits.length}) — expand to browse`}
              aria-label="Expand sidebar to view project list"
              className={navItemClass(Boolean(selectedAuditId))}
            >
              <List
                className={`h-4 w-4 shrink-0 ${
                  selectedAuditId
                    ? 'text-white'
                    : 'text-slate-400 group-hover:text-slate-600'
                }`}
              />
            </button>
          )}
        </nav>

        {/* Project List */}
        {!isCompact ? (
          <div className="flex min-h-0 flex-1 flex-col">
            <div className="flex shrink-0 items-center justify-between px-4 pt-3 pb-1.5">
              <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                Projects
              </span>
              <span className="rsc-num rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-slate-600">
                {filteredAudits.length}
              </span>
            </div>

            {/* Search Bar + Custom Icon-only Sort Menu */}
            <div className="flex shrink-0 items-center gap-1.5 px-2.5 pb-2">
              <div className="relative min-w-0 flex-1">
                <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3 w-3 -translate-y-1/2 text-slate-400" />
                <input
                  type="text"
                  value={filters.search}
                  onChange={(e) => onChangeFilters({ search: e.target.value })}
                  placeholder="Search projects..."
                  aria-label="Search projects"
                  className="h-7.5 w-full rounded-lg border border-slate-200 bg-slate-50/80 pr-6 pl-7 text-[11.5px] text-slate-900 placeholder:text-slate-400 transition-colors focus:border-slate-900 focus:bg-white focus:ring-2 focus:ring-slate-900/10 focus:outline-none"
                />
                {filters.search && (
                  <button
                    type="button"
                    onClick={() => onChangeFilters({ search: '' })}
                    aria-label="Clear search"
                    className="absolute top-1/2 right-1.5 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
                  >
                    <X className="h-3 w-3" />
                  </button>
                )}
              </div>

              <div className="relative shrink-0" ref={sortMenuRef}>
                <button
                  type="button"
                  onClick={() => setSortMenuOpen((prev) => !prev)}
                  aria-expanded={sortMenuOpen}
                  aria-label="Sort projects"
                  title={
                    filters.sort === 'created_desc'
                      ? 'Sort: Recently Created'
                      : 'Sort: Recently Updated'
                  }
                  className={`flex h-7.5 w-7.5 items-center justify-center rounded-lg border transition-colors cursor-pointer ${
                    sortMenuOpen
                      ? 'border-slate-900 bg-slate-900 text-white'
                      : 'border-slate-200 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-900'
                  }`}
                >
                  <ArrowUpDown className="h-3.5 w-3.5" />
                </button>

                {sortMenuOpen && (
                  <div
                    role="menu"
                    aria-label="Sort projects"
                    className="absolute right-0 z-30 mt-1.5 w-44 rounded-xl border border-slate-200 bg-white p-1 shadow-xl"
                  >
                    {(
                      [
                        { value: 'updated_desc', label: 'Recently Updated' },
                        { value: 'created_desc', label: 'Recently Created' },
                      ] as Array<{ value: ProjectSort; label: string }>
                    ).map((opt) => {
                      const active = filters.sort === opt.value
                      return (
                        <button
                          key={opt.value}
                          type="button"
                          role="menuitemradio"
                          aria-checked={active}
                          onClick={() => {
                            onChangeFilters({ sort: opt.value })
                            setSortMenuOpen(false)
                          }}
                          className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors cursor-pointer ${
                            active
                              ? 'bg-slate-900 font-semibold text-white'
                              : 'text-slate-700 hover:bg-slate-100 hover:text-slate-900'
                          }`}
                        >
                          <span>{opt.label}</span>
                          {active && <Check className="h-3.5 w-3.5 shrink-0" />}
                        </button>
                      )
                    })}
                  </div>
                )}
              </div>
            </div>

            {/* Status Filter Pills (Multiselect) */}
            <div className="flex shrink-0 flex-wrap gap-1 px-2.5 pb-2">
              <button
                type="button"
                onClick={() => onChangeFilters({ status: 'all' })}
                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-medium transition-colors cursor-pointer ${
                  isAllSelected
                    ? 'bg-slate-900 text-white'
                    : 'bg-slate-100 text-slate-600 hover:bg-slate-200/70'
                }`}
              >
                <span>All</span>
                <span className="rsc-num opacity-75">{audits.length}</span>
              </button>

              {SIDEBAR_STATUS_ORDER.map((opt) => {
                const count = filterCounts.get(opt.key) ?? 0
                if (count === 0 && opt.key !== 'approved') return null
                const active = selectedStatuses.has(opt.key)
                return (
                  <button
                    key={opt.key}
                    type="button"
                    onClick={() => handleToggleStatusPill(opt.key)}
                    aria-pressed={active}
                    className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-medium transition-colors cursor-pointer ${
                      active
                        ? 'bg-slate-900 text-white'
                        : 'bg-slate-100 text-slate-600 hover:bg-slate-200/70'
                    }`}
                  >
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${opt.dotClass}`} />
                    <span>{opt.label}</span>
                    <span className="rsc-num opacity-75">{count}</span>
                  </button>
                )
              })}
            </div>

            <div className="rsc-scrollbar flex-1 divide-y divide-slate-100 overflow-y-auto px-2.5 pb-3">
              {filteredAudits.length === 0 ? (
                <p className="px-2 py-4 text-center text-[11px] text-slate-400">
                  No projects
                </p>
              ) : (
                filteredAudits.map((audit) => {
                  const isActive =
                    activeSection === 'projects' && selectedAuditId === audit.audit_id
                  const parsedAddr = extractCityOrStreet(audit.address)
                  const statusMeta = getStatusMeta(audit.status)
                  const subtitle =
                    audit.homeowner_name || audit.homeowner_phone || parsedAddr.city || ''
                  const { completed_points } = audit.checklist_summary
                  const total_points = getEffectiveChecklistTotal(audit.checklist_summary)
                  const flagCount = audit.flags_summary.high
                  const createdLabel = formatDateShort(audit.created_at)
                  const isBulkUpload = audit.mode === 'bulk_upload'
                  const modeLabel = isBulkUpload ? 'Bulk upload' : 'Self-assessment'

                  return (
                    <button
                      key={audit.audit_id}
                      type="button"
                      onClick={() => handleProjectClick(audit.audit_id)}
                      title={`${audit.address} · ${modeLabel} · ${statusMeta.label} (${completed_points}/${total_points})${createdLabel !== '—' ? ` · Created ${createdLabel}` : ''}`}
                      className={`group flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-900/30 ${
                        isActive
                          ? 'bg-slate-900 text-white shadow-2xs'
                          : 'text-slate-700 hover:bg-slate-100/80 hover:text-slate-900'
                      }`}
                    >
                      <SidebarChecklistRing
                        completed={completed_points}
                        total={total_points}
                        status={audit.status}
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1">
                          <MapPin
                            className={`h-3 w-3 shrink-0 ${
                              isActive ? 'text-white' : 'text-slate-800'
                            }`}
                          />
                          <p
                            className={`truncate text-xs leading-snug ${
                              isActive ? 'font-semibold text-white' : 'font-medium text-slate-800'
                            }`}
                          >
                            {parsedAddr.street}
                          </p>
                        </div>
                        {subtitle && (
                          <div className="mt-0.5 flex items-center gap-1">
                            <User className="h-3 w-3 shrink-0 text-slate-400" />
                            <p
                              className={`truncate text-[10.5px] leading-snug ${
                                isActive ? 'text-white/70' : 'text-slate-400'
                              }`}
                            >
                              {subtitle}
                            </p>
                          </div>
                        )}
                        {createdLabel !== '—' && (
                          <div className="mt-0.5 flex items-center gap-1">
                            <Calendar className="h-3 w-3 shrink-0 text-slate-400" />
                            <p
                              className={`rsc-num truncate text-[10.5px] leading-snug ${
                                isActive ? 'text-white/70' : 'text-slate-400'
                              }`}
                            >
                              {createdLabel}
                            </p>
                          </div>
                        )}
                        <div className="mt-1 flex items-center gap-1">
                          <span
                            className={`inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] font-medium leading-none ring-1 ring-inset ${
                              isBulkUpload
                                ? isActive
                                  ? 'bg-violet-500/20 text-violet-200 ring-violet-400/30'
                                  : 'bg-violet-50 text-violet-700 ring-violet-600/20'
                                : isActive
                                  ? 'bg-sky-500/20 text-sky-200 ring-sky-400/30'
                                  : 'bg-sky-50 text-sky-700 ring-sky-600/20'
                            }`}
                          >
                            {isBulkUpload ? (
                              <UploadCloud className="h-2.5 w-2.5 shrink-0" />
                            ) : (
                              <UserCheck className="h-2.5 w-2.5 shrink-0" />
                            )}
                            <span>{modeLabel}</span>
                          </span>
                        </div>
                      </div>
                      {flagCount > 0 && (
                        <span
                          title={`${flagCount} active flag${flagCount === 1 ? '' : 's'}`}
                          className={`inline-flex shrink-0 items-center gap-0.5 rounded-full px-1.5 py-0.5 text-[10px] font-semibold ring-1 ring-inset ${
                            isActive
                              ? 'bg-rose-500/20 text-rose-200 ring-rose-400/30'
                              : 'bg-rose-50 text-rose-700 ring-rose-600/20'
                          }`}
                        >
                          <Flag className="h-2.5 w-2.5" />
                          <span className="rsc-num">{flagCount}</span>
                        </span>
                      )}
                    </button>
                  )
                })
              )}
            </div>

            <div className="shrink-0 space-y-2 border-t border-slate-200/90 p-2.5">
              <button
                type="button"
                onClick={() => {
                  onCreateNewAudit()
                  if (isMobileDrawer) onCloseMobile()
                }}
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-slate-800 active:bg-slate-950"
              >
                <Plus className="h-3.5 w-3.5 stroke-[2.5]" />
                <span>New Project</span>
              </button>

              {onOpenApiKeys && (
                <button
                  type="button"
                  onClick={() => {
                    onOpenApiKeys()
                    if (isMobileDrawer) onCloseMobile()
                  }}
                  title="Manage service API keys for Export JSON API"
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900 cursor-pointer"
                >
                  <KeyRound className="h-4 w-4 shrink-0 text-slate-400" />
                  <span>API Keys</span>
                </button>
              )}

              {userPhone && onLogout && (
                <div ref={logoutMenuRef} className="relative">
                {logoutConfirmOpen && (
                  <div
                    role="dialog"
                    aria-label="Confirm logout"
                    className="absolute right-2.5 bottom-full left-2.5 z-30 mb-1.5 rounded-xl border border-slate-200 bg-white p-2.5 shadow-lg"
                  >
                    <p className="text-[11px] font-medium text-slate-700">
                      Sign out of <span className="font-mono font-semibold">{userPhone}</span>?
                    </p>
                    <div className="mt-2 flex items-center justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => setLogoutConfirmOpen(false)}
                        className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setLogoutConfirmOpen(false)
                          onLogout()
                        }}
                        className="rounded-lg bg-rose-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-rose-700 cursor-pointer"
                      >
                        Logout
                      </button>
                    </div>
                  </div>
                )}
                <button
                  type="button"
                  onClick={() => setLogoutConfirmOpen((prev) => !prev)}
                  aria-expanded={logoutConfirmOpen}
                  title={`Logout (${userPhone})`}
                  className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-xs font-medium text-slate-600 transition-colors hover:bg-rose-50 hover:text-rose-600 cursor-pointer"
                >
                  <LogOut className="h-4 w-4 shrink-0" />
                  <span>Logout</span>
                </button>
              </div>
            )}
            </div>
          </div>
        ) : (
          <div className="mt-auto flex shrink-0 flex-col items-center gap-1.5 border-t border-slate-100 p-2.5">
            {onOpenApiKeys && (
              <button
                type="button"
                onClick={onOpenApiKeys}
                title="API Keys"
                aria-label="API Keys"
                className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-900/30 cursor-pointer"
              >
                <KeyRound className="h-4 w-4" />
              </button>
            )}
            {userPhone && onLogout && (
              <div ref={logoutMenuRef} className="relative">
                {logoutConfirmOpen && (
                  <div
                    role="dialog"
                    aria-label="Confirm logout"
                    className="absolute bottom-0 left-full z-30 ml-2 w-48 rounded-xl border border-slate-200 bg-white p-2.5 shadow-lg"
                  >
                    <p className="text-[11px] font-medium text-slate-700">
                      Sign out of <span className="font-mono font-semibold">{userPhone}</span>?
                    </p>
                    <div className="mt-2 flex items-center justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => setLogoutConfirmOpen(false)}
                        className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setLogoutConfirmOpen(false)
                          onLogout()
                        }}
                        className="rounded-lg bg-rose-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-rose-700 cursor-pointer"
                      >
                        Logout
                      </button>
                    </div>
                  </div>
                )}
                <button
                  type="button"
                  onClick={() => setLogoutConfirmOpen((prev) => !prev)}
                  aria-expanded={logoutConfirmOpen}
                  title="Logout"
                  aria-label="Logout"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-500 transition-colors hover:bg-rose-50 hover:text-rose-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-900/30 cursor-pointer"
                >
                  <LogOut className="h-4 w-4" />
                </button>
              </div>
            )}
            {!isMobileDrawer && (
              <button
                type="button"
                onClick={onToggleCollapse}
                title="Expand sidebar"
                aria-label="Expand sidebar"
                className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-900/30"
              >
                <PanelLeftOpen className="h-4 w-4" />
              </button>
            )}
          </div>
        )}
      </div>
    )
  }

  return (
    <>
      {/* Desktop Rail */}
      <aside
        className={`hidden shrink-0 border-r border-slate-200/90 transition-[width] duration-150 ease-out md:block ${
          collapsed ? 'w-[68px]' : 'w-72'
        }`}
      >
        {renderNavBody(collapsed, false)}
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex md:hidden" role="dialog" aria-modal="true">
          <div
            className="fixed inset-0 bg-slate-900/40 backdrop-blur-[1px]"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <div className="relative z-10 flex w-72 max-w-[85vw] flex-col border-r border-slate-200 bg-white shadow-xl">
            {renderNavBody(false, true)}
          </div>
        </div>
      )}
    </>
  )
}
