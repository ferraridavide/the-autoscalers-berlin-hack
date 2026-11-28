import { Link } from 'react-router-dom'
import {
  Activity,
  Box,
  LayoutDashboard,
  MapPin,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  Search,
  Smartphone,
  Sun,
  X,
} from 'lucide-react'
import type { ApiMode } from '../../../api/contracts'
import type { NavSection, ProjectFilters } from '../types'

export interface SidebarQuickCounts {
  active: number
  overdue: number
  due24h: number
  readyForReview: number
  onlineCount: number
}

export interface SidebarProps {
  activeSection: NavSection
  activeFilters?: ProjectFilters
  counts: SidebarQuickCounts
  collapsed: boolean
  onToggleCollapse: () => void
  mobileOpen: boolean
  onCloseMobile: () => void
  onSelectSection: (section: NavSection) => void
  onQuickFilter: (patch: Partial<ProjectFilters>) => void
  onOpenNewAudit: () => void
  onOpenCommandPalette: () => void
  apiMode: ApiMode
  wsConnected?: boolean
  onSwitchApiMode?: (nextMode: ApiMode) => void
  onRefresh?: () => void
  isRefreshing?: boolean
}

interface QuickFilterItem {
  id: string
  label: string
  count: number
  dotClass: string
  pulse?: boolean
  activeBadgeClass: string
  isActive: (filters?: ProjectFilters) => boolean
  patch: Partial<ProjectFilters>
}

export function Sidebar({
  activeSection,
  activeFilters,
  counts,
  collapsed,
  onToggleCollapse,
  mobileOpen,
  onCloseMobile,
  onSelectSection,
  onQuickFilter,
  onOpenNewAudit,
  onOpenCommandPalette,
  apiMode,
  wsConnected = false,
  onSwitchApiMode,
  onRefresh,
  isRefreshing = false,
}: SidebarProps) {
  const quickFilters: QuickFilterItem[] = [
    {
      id: 'overdue',
      label: 'Overdue SLA',
      count: counts.overdue,
      dotClass: 'bg-rose-500',
      activeBadgeClass: 'bg-rose-50 text-rose-700',
      isActive: (f) => f?.deadline === 'overdue',
      patch: { deadline: 'overdue', status: 'all', onlineOnly: false, risk: 'all' },
    },
    {
      id: 'due_24h',
      label: 'Due < 24h',
      count: counts.due24h,
      dotClass: 'bg-amber-500',
      activeBadgeClass: 'bg-amber-50 text-amber-800',
      isActive: (f) => f?.deadline === 'due_24h',
      patch: { deadline: 'due_24h', status: 'all', onlineOnly: false, risk: 'all' },
    },
    {
      id: 'ready',
      label: 'Ready to Review',
      count: counts.readyForReview,
      dotClass: 'bg-emerald-500',
      activeBadgeClass: 'bg-emerald-50 text-emerald-700',
      isActive: (f) => f?.status === 'submitted',
      patch: { status: 'submitted', deadline: 'all', onlineOnly: false, risk: 'all' },
    },
    {
      id: 'online',
      label: 'Online Now',
      count: counts.onlineCount,
      dotClass: 'bg-emerald-500',
      pulse: counts.onlineCount > 0,
      activeBadgeClass: 'bg-emerald-50 text-emerald-700',
      isActive: (f) => Boolean(f?.onlineOnly),
      patch: { onlineOnly: true, status: 'all', deadline: 'all', risk: 'all' },
    },
  ]

  const isMac =
    typeof navigator !== 'undefined' && /Mac|iPhone|iPad|iPod/i.test(navigator.platform)
  const shortcutLabel = isMac ? '⌘K' : 'Ctrl K'

  function renderNavBody(isCompact: boolean, isMobileDrawer: boolean) {
    const handleNav = (section: NavSection) => {
      onSelectSection(section)
      if (isMobileDrawer) onCloseMobile()
    }

    const handleQuick = (patch: Partial<ProjectFilters>) => {
      onQuickFilter(patch)
      if (isMobileDrawer) onCloseMobile()
    }

    const handleNew = () => {
      onOpenNewAudit()
      if (isMobileDrawer) onCloseMobile()
    }

    const handleCmd = () => {
      onOpenCommandPalette()
      if (isMobileDrawer) onCloseMobile()
    }

    const navItemClass = (active: boolean) =>
      `group relative flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40 ${
        isCompact ? 'justify-center px-0' : ''
      } ${
        active
          ? 'bg-emerald-50/90 font-semibold text-emerald-800 ring-1 ring-inset ring-emerald-200/80'
          : 'text-slate-600 hover:bg-slate-100/80 hover:text-slate-900'
      }`

    return (
      <div className="flex h-full flex-col bg-white">
        {/* Brand Header */}
        <div
          className={`flex h-14 shrink-0 items-center border-b border-slate-200/90 ${
            isCompact ? 'justify-center px-2' : 'justify-between px-4'
          }`}
        >
          <button
            type="button"
            onClick={() => handleNav('dashboard')}
            title="SiteCheck · Solar & Site Ops"
            className="flex min-w-0 items-center gap-2.5 rounded-lg text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
          >
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-emerald-600 text-white shadow-xs">
              <Sun className="h-4 w-4" />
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

        {/* Primary CTA + Command Palette Trigger */}
        <div className={`shrink-0 space-y-2 border-b border-slate-100 p-3 ${isCompact ? 'px-2.5' : ''}`}>
          <button
            type="button"
            onClick={handleNew}
            title="New Audit"
            aria-label="Start new audit"
            className={`flex w-full items-center justify-center gap-1.5 rounded-lg bg-emerald-600 py-2 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-emerald-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/50 ${
              isCompact ? 'px-0' : 'px-3'
            }`}
          >
            <Plus className="h-3.5 w-3.5 shrink-0" />
            {!isCompact && <span>New Audit</span>}
          </button>

          <button
            type="button"
            onClick={handleCmd}
            title={`Search & Jump (${shortcutLabel})`}
            aria-label="Open command palette"
            className={`flex w-full items-center rounded-lg border border-slate-200/90 bg-slate-50/80 py-1.5 text-xs text-slate-500 transition-colors hover:border-slate-300 hover:bg-slate-100/70 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40 ${
              isCompact ? 'justify-center px-0' : 'justify-between px-2.5'
            }`}
          >
            <span className="flex items-center gap-2">
              <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              {!isCompact && <span>Search / Jump</span>}
            </span>
            {!isCompact && (
              <kbd className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] font-medium text-slate-400">
                {shortcutLabel}
              </kbd>
            )}
          </button>
        </div>

        {/* Navigation Groups */}
        <nav
          aria-label="Primary navigation"
          className="rsc-scrollbar flex-1 space-y-5 overflow-y-auto px-2.5 py-4"
        >
          {/* Operations */}
          <div className="space-y-1">
            {!isCompact && (
              <p className="px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                Operations
              </p>
            )}

            <button
              type="button"
              onClick={() => handleNav('dashboard')}
              title="Dashboard"
              className={navItemClass(activeSection === 'dashboard')}
            >
              <LayoutDashboard
                className={`h-4 w-4 shrink-0 ${
                  activeSection === 'dashboard'
                    ? 'text-emerald-600'
                    : 'text-slate-400 group-hover:text-slate-600'
                }`}
              />
              {!isCompact && <span className="flex-1 truncate text-left">Dashboard</span>}
            </button>

            <button
              type="button"
              onClick={() => handleNav('projects')}
              title={`Projects (${counts.active} active${counts.overdue > 0 ? `, ${counts.overdue} overdue` : ''})`}
              className={navItemClass(activeSection === 'projects')}
            >
              <MapPin
                className={`h-4 w-4 shrink-0 ${
                  activeSection === 'projects'
                    ? 'text-emerald-600'
                    : 'text-slate-400 group-hover:text-slate-600'
                }`}
              />
              {!isCompact && (
                <>
                  <span className="flex-1 truncate text-left">Projects</span>
                  <span className="flex shrink-0 items-center gap-1">
                    {counts.overdue > 0 && (
                      <span
                        title={`${counts.overdue} overdue`}
                        className="rsc-num rounded-full bg-rose-100 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-rose-700"
                      >
                        {counts.overdue}
                      </span>
                    )}
                    <span className="rsc-num rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-slate-600">
                      {counts.active}
                    </span>
                  </span>
                </>
              )}
              {isCompact && counts.overdue > 0 && (
                <span
                  aria-label={`${counts.overdue} overdue projects`}
                  className="absolute top-1.5 right-2 h-2 w-2 rounded-full bg-rose-500 ring-2 ring-white"
                />
              )}
            </button>

            {/* Quick Filters under Projects (expanded only) */}
            {!isCompact && (
              <div className="mt-1 ml-3 space-y-0.5 border-l border-slate-200/80 pl-2.5 pt-0.5">
                <p className="px-2 pb-0.5 text-[10px] font-medium uppercase tracking-wider text-slate-400">
                  Quick Filters
                </p>
                {quickFilters.map((qf) => {
                  const isActive = activeSection === 'projects' && qf.isActive(activeFilters)
                  return (
                    <button
                      key={qf.id}
                      type="button"
                      onClick={() => handleQuick(qf.patch)}
                      className={`flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-[11px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40 ${
                        isActive
                          ? 'bg-slate-100 font-semibold text-slate-900'
                          : 'font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900'
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        <span className="relative flex h-2 w-2 shrink-0 items-center justify-center">
                          {qf.pulse && (
                            <span
                              className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-60 ${qf.dotClass}`}
                            />
                          )}
                          <span className={`relative inline-flex h-1.5 w-1.5 rounded-full ${qf.dotClass}`} />
                        </span>
                        <span className="truncate">{qf.label}</span>
                      </span>
                      <span
                        className={`rsc-num shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-semibold leading-none ${
                          qf.count > 0 ? qf.activeBadgeClass : 'text-slate-400'
                        }`}
                      >
                        {qf.count}
                      </span>
                    </button>
                  )
                })}
              </div>
            )}
          </div>

          {/* Platform Tools */}
          <div className="space-y-1">
            {!isCompact && (
              <p className="px-2.5 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                Platform Tools
              </p>
            )}

            <button
              type="button"
              onClick={() => handleNav('3d')}
              title="3D Site Tours"
              className={navItemClass(activeSection === '3d')}
            >
              <Box
                className={`h-4 w-4 shrink-0 ${
                  activeSection === '3d'
                    ? 'text-emerald-600'
                    : 'text-slate-400 group-hover:text-slate-600'
                }`}
              />
              {!isCompact && <span className="flex-1 truncate text-left">3D Site Tours</span>}
            </button>

            <button
              type="button"
              onClick={() => handleNav('eval')}
              title="AI Quality Evals"
              className={navItemClass(activeSection === 'eval')}
            >
              <Activity
                className={`h-4 w-4 shrink-0 ${
                  activeSection === 'eval'
                    ? 'text-emerald-600'
                    : 'text-slate-400 group-hover:text-slate-600'
                }`}
              />
              {!isCompact && <span className="flex-1 truncate text-left">AI Quality Evals</span>}
            </button>
          </div>
        </nav>

        {/* Bottom Status & Collapse Controls */}
        <div className="shrink-0 space-y-2 border-t border-slate-200/90 p-2.5">
          {/* Live / Mock Status + Refresh */}
          {!isCompact ? (
            <div className="flex items-center justify-between gap-2 rounded-lg border border-slate-200/80 bg-slate-50/70 px-2.5 py-2">
              <div className="flex min-w-0 items-center gap-2">
                <span className="relative flex h-2 w-2 shrink-0 items-center justify-center">
                  {apiMode === 'live' && wsConnected && (
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-60" />
                  )}
                  <span
                    className={`relative inline-flex h-2 w-2 rounded-full ${
                      apiMode === 'mock'
                        ? 'bg-indigo-500'
                        : wsConnected
                          ? 'bg-emerald-500'
                          : 'bg-amber-400'
                    }`}
                  />
                </span>
                <div className="min-w-0">
                  <p className="truncate text-[11px] font-semibold text-slate-700">
                    {apiMode === 'live' ? 'Live API' : 'Mock Mode'}
                  </p>
                  <p className="truncate text-[10px] text-slate-400">
                    {apiMode === 'mock'
                      ? 'Local demo store'
                      : wsConnected
                        ? 'Stream connected'
                        : 'Polling / syncing'}
                  </p>
                </div>
              </div>

              <div className="flex shrink-0 items-center gap-1">
                {onSwitchApiMode && (
                  <button
                    type="button"
                    onClick={() => onSwitchApiMode(apiMode === 'live' ? 'mock' : 'live')}
                    title={`Switch to ${apiMode === 'live' ? 'Mock' : 'Live'} API`}
                    className="rounded-md border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] font-semibold text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900"
                  >
                    {apiMode === 'live' ? 'Mock' : 'Live'}
                  </button>
                )}
                {onRefresh && (
                  <button
                    type="button"
                    onClick={onRefresh}
                    title="Refresh data"
                    aria-label="Refresh audits"
                    className="inline-flex h-6 w-6 items-center justify-center rounded-md text-slate-500 transition-colors hover:bg-slate-200/70 hover:text-slate-800"
                  >
                    <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
                  </button>
                )}
              </div>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-1.5">
              <span
                title={
                  apiMode === 'mock'
                    ? 'Mock Mode (local demo)'
                    : wsConnected
                      ? 'Live API · Stream connected'
                      : 'Live API · Syncing'
                }
                className="flex h-7 w-7 items-center justify-center rounded-lg border border-slate-200 bg-slate-50"
              >
                <span
                  className={`h-2 w-2 rounded-full ${
                    apiMode === 'mock'
                      ? 'bg-indigo-500'
                      : wsConnected
                        ? 'bg-emerald-500'
                        : 'bg-amber-400'
                  }`}
                />
              </span>
            </div>
          )}

          {/* Homeowner App Preview + Collapse Toggle */}
          <div
            className={`flex items-center ${
              isCompact ? 'flex-col gap-1.5' : 'justify-between gap-1 px-0.5'
            }`}
          >
            <Link
              to="/home/demo-token-becker"
              title="Open Homeowner App Preview"
              className={`inline-flex items-center gap-1.5 rounded-lg py-1.5 text-[11px] font-medium text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-800 ${
                isCompact ? 'justify-center px-2' : 'px-2'
              }`}
            >
              <Smartphone className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              {!isCompact && <span>Homeowner App</span>}
            </Link>

            {!isMobileDrawer && (
              <button
                type="button"
                onClick={onToggleCollapse}
                title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
                aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
                className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40"
              >
                {collapsed ? (
                  <PanelLeftOpen className="h-4 w-4" />
                ) : (
                  <PanelLeftClose className="h-4 w-4" />
                )}
              </button>
            )}
          </div>
        </div>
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
