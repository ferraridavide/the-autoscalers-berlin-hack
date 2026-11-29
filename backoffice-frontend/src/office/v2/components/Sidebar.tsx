import { useEffect, useMemo, useRef, useState } from 'react'
import {
  LayoutDashboard,
  List,
  LogOut,
  Map as MapIcon,
  MapPin,
  PanelLeftClose,
  PanelLeftOpen,
  User,
  X,
} from 'lucide-react'
import type { AuditStatus, AuditSummary } from '../../../api/contracts'
import type { NavSection } from '../types'
import { extractCityOrStreet, getStatusMeta } from '../utils/formatters'

type SidebarFilterKey = 'all' | AuditStatus

const SIDEBAR_STATUS_ORDER: Array<{ key: AuditStatus; label: string; dotClass: string }> = [
  { key: 'in_progress', label: 'In progress', dotClass: 'bg-sky-500' },
  { key: 'submitted', label: 'Ready for review', dotClass: 'bg-amber-500' },
  { key: 'more_requested', label: 'Requires more data', dotClass: 'bg-orange-500' },
  { key: 'pending_contact', label: 'Pending contact', dotClass: 'bg-slate-400' },
  { key: 'approved', label: 'Approved', dotClass: 'bg-emerald-500' },
  { key: 'call', label: 'Call scheduled', dotClass: 'bg-indigo-500' },
  { key: 'visit', label: 'Site visit', dotClass: 'bg-rose-500' },
]

export interface SidebarProps {
  activeSection: NavSection
  audits: AuditSummary[]
  selectedAuditId: string | null
  collapsed: boolean
  onToggleCollapse: () => void
  mobileOpen: boolean
  onCloseMobile: () => void
  onSelectSection: (section: NavSection) => void
  onSelectProject: (auditId: string) => void
  userPhone?: string | null
  onLogout?: () => void
}

export function Sidebar({
  activeSection,
  audits,
  selectedAuditId,
  collapsed,
  onToggleCollapse,
  mobileOpen,
  onCloseMobile,
  onSelectSection,
  onSelectProject,
  userPhone = null,
  onLogout,
}: SidebarProps) {
  const [statusFilter, setStatusFilter] = useState<SidebarFilterKey>('all')
  const [logoutConfirmOpen, setLogoutConfirmOpen] = useState(false)
  const logoutMenuRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!logoutConfirmOpen) return
    const handlePointerDown = (e: MouseEvent) => {
      if (logoutMenuRef.current && !logoutMenuRef.current.contains(e.target as Node)) {
        setLogoutConfirmOpen(false)
      }
    }
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setLogoutConfirmOpen(false)
      }
    }
    document.addEventListener('mousedown', handlePointerDown)
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      window.removeEventListener('keydown', handleKeyDown)
    }
  }, [logoutConfirmOpen])

  const filterCounts = useMemo(() => {
    const counts = new Map<AuditStatus, number>()
    for (const a of audits) {
      counts.set(a.status, (counts.get(a.status) ?? 0) + 1)
    }
    return counts
  }, [audits])

  const filteredAudits = useMemo(() => {
    if (statusFilter === 'all') return audits
    return audits.filter((a) => a.status === statusFilter)
  }, [audits, statusFilter])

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
            className="flex min-w-0 items-center gap-2.5 rounded-lg text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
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

          {isMobileDrawer ? (
            <button
              type="button"
              onClick={onCloseMobile}
              aria-label="Close navigation menu"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-800"
            >
              <X className="h-4 w-4" />
            </button>
          ) : (
            !isCompact && (
              <button
                type="button"
                onClick={onToggleCollapse}
                title="Collapse sidebar"
                aria-label="Collapse sidebar"
                className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
              >
                <PanelLeftClose className="h-4 w-4" />
              </button>
            )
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

            {/* Status Filter Pills */}
            <div className="flex shrink-0 flex-wrap gap-1 px-2.5 pb-2">
              <button
                type="button"
                onClick={() => setStatusFilter('all')}
                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-medium transition-colors ${
                  statusFilter === 'all'
                    ? 'bg-slate-900 text-white'
                    : 'bg-slate-100 text-slate-600 hover:bg-slate-200/70'
                }`}
              >
                <span>All</span>
                <span className="rsc-num opacity-75">{audits.length}</span>
              </button>

              {SIDEBAR_STATUS_ORDER.map((opt) => {
                const count = filterCounts.get(opt.key) ?? 0
                if (count === 0) return null
                const active = statusFilter === opt.key
                return (
                  <button
                    key={opt.key}
                    type="button"
                    onClick={() => setStatusFilter(opt.key)}
                    className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-medium transition-colors ${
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

            <div className="rsc-scrollbar flex-1 space-y-0.5 overflow-y-auto px-2.5 pb-3">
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

                  return (
                    <button
                      key={audit.audit_id}
                      type="button"
                      onClick={() => handleProjectClick(audit.audit_id)}
                      title={`${audit.address} · ${statusMeta.label}`}
                      className={`group flex w-full items-start gap-2 rounded-lg px-2.5 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40 ${
                        isActive
                          ? 'bg-slate-900 text-white shadow-2xs'
                          : 'text-slate-700 hover:bg-slate-100/80 hover:text-slate-900'
                      }`}
                    >
                      <span
                        className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${statusMeta.dotClass}`}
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
                      </div>
                    </button>
                  )
                })
              )}
            </div>

            {userPhone && onLogout && (
              <div ref={logoutMenuRef} className="relative shrink-0 border-t border-slate-200/90 p-2.5">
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
        ) : (
          <div className="mt-auto flex shrink-0 flex-col items-center gap-1.5 border-t border-slate-100 p-2.5">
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
                  className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-500 transition-colors hover:bg-rose-50 hover:text-rose-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40 cursor-pointer"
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
                className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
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
        className={`hidden shrink-0 border-r border-slate-200/90 transition-[width] duration-150 ease-out lg:block ${
          collapsed ? 'w-[68px]' : 'w-60'
        }`}
      >
        {renderNavBody(collapsed, false)}
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden" role="dialog" aria-modal="true">
          <div
            className="fixed inset-0 bg-slate-900/40 backdrop-blur-[1px]"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <div className="relative z-10 flex w-64 max-w-[85vw] flex-col border-r border-slate-200 bg-white shadow-xl">
            {renderNavBody(false, true)}
          </div>
        </div>
      )}
    </>
  )
}
