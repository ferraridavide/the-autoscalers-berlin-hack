import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import {
  Activity,
  AlertCircle,
  Box,
  Menu,
  Plus,
  RefreshCw,
  Search,
} from 'lucide-react'
import { normalizePhoneNumber } from '../../api'
import type { ApiMode, CreateAuditRequest } from '../../api/contracts'
import { useBackofficeAuth } from '../../auth/AuthContext'
import { EvalPage } from '../EvalPage'
import { Scene3DPage } from '../Scene3DPage'
import { useAuditsWorkspace } from './hooks/useAuditsWorkspace'
import { CommandPalette } from './components/CommandPalette'
import { DashboardView } from './components/DashboardView'
import { NewAuditModal } from './components/NewAuditModal'
import { ProjectsSplitView } from './components/ProjectsSplitView'
import { ProjectWorkspace } from './components/ProjectWorkspace'
import { ServiceApiKeysModal } from './components/ServiceApiKeysModal'
import { Sidebar } from './components/Sidebar'
import { ToastStack } from './components/ToastStack'
import {
  DEFAULT_PROJECT_FILTERS,
  type NavSection,
  type ProjectFilters,
  type ProjectNavigationIntent,
} from './types'

const SIDEBAR_STORAGE_KEY = 'rsc_sidebar_collapsed_v2'

function readInitialCollapsed(): boolean {
  if (typeof window === 'undefined') return false
  try {
    return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === 'true'
  } catch {
    return false
  }
}

export interface BackofficePlatformProps {
  /** URL mount prefix (e.g. '/office'). Defaults to '/office'. */
  basePath?: string
}

function normalizeBasePath(basePath: string): string {
  const trimmed = basePath.trim().replace(/\/+$/, '')
  if (!trimmed) return ''
  return trimmed.startsWith('/') ? trimmed : `/${trimmed}`
}

function resolveSectionFromPath(pathname: string, base: string): NavSection {
  if (pathname.startsWith(`${base}/projects`)) return 'projects'
  if (pathname.startsWith(`${base}/3d`)) return '3d'
  if (pathname.startsWith(`${base}/eval`)) return 'eval'
  return 'dashboard'
}

function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.isContentEditable) return true
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT'
}

export function BackofficePlatform({ basePath = '/office' }: BackofficePlatformProps = {}) {
  const base = normalizeBasePath(basePath)
  const location = useLocation()
  const navigate = useNavigate()
  const { auditId: rawRouteAuditId } = useParams<{ auditId?: string }>()
  const routeAuditId = rawRouteAuditId ? decodeURIComponent(rawRouteAuditId) : null

  const activeSection = resolveSectionFromPath(location.pathname, base)
  const { user, apiMode, switchApiMode, logout } = useBackofficeAuth()

  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(readInitialCollapsed)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false)
  const [newAuditOpen, setNewAuditOpen] = useState(false)
  const [apiKeysModalOpen, setApiKeysModalOpen] = useState(false)
  const [navigationIntent, setNavigationIntent] = useState<ProjectNavigationIntent | null>(null)

  const workspace = useAuditsWorkspace({
    modeOverride: apiMode,
    operatorName: 'SiteCheck Engineer',
    initialAuditId: routeAuditId,
  })

  // Keep workspace selectedAuditId synchronized with URL param
  useEffect(() => {
    if (activeSection === 'projects' && routeAuditId) {
      if (workspace.selectedAuditId !== routeAuditId) {
        workspace.selectAudit(routeAuditId)
      }
    } else if (workspace.selectedAuditId !== null) {
      workspace.selectAudit(null)
    }
  }, [activeSection, routeAuditId, workspace.selectedAuditId, workspace.selectAudit])

  const handleToggleSidebar = useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev
      try {
        window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(next))
      } catch {
        // Ignore storage errors
      }
      return next
    })
  }, [])

  const handleSwitchApiMode = useCallback(
    (nextMode: ApiMode) => {
      switchApiMode(nextMode)
    },
    [switchApiMode]
  )

  const handleSelectSection = useCallback(
    (section: NavSection) => {
      switch (section) {
        case 'dashboard':
          navigate(base || '/')
          break
        case 'projects':
          workspace.resetFilters()
          navigate(`${base}/projects`)
          break
        case '3d':
          navigate(`${base}/3d`)
          break
        case 'eval':
          navigate(`${base}/eval`)
          break
      }
    },
    [base, navigate, workspace.resetFilters]
  )

  const handleQuickFilter = useCallback(
    (patch: Partial<ProjectFilters>) => {
      workspace.setFilters({ ...DEFAULT_PROJECT_FILTERS, ...patch })
      navigate(`${base}/projects`)
    },
    [base, navigate, workspace.setFilters]
  )

  const handleNavigateProjects = useCallback(
    (presetFilters?: Partial<ProjectFilters>) => {
      if (presetFilters) {
        workspace.setFilters({ ...DEFAULT_PROJECT_FILTERS, ...presetFilters })
      } else {
        workspace.resetFilters()
      }
      navigate(`${base}/projects`)
    },
    [base, navigate, workspace.resetFilters, workspace.setFilters]
  )

  const handleOpenProject = useCallback(
    (auditId: string, intent?: ProjectNavigationIntent) => {
      setNavigationIntent(intent ?? null)
      workspace.selectAudit(auditId)
      navigate(`${base}/projects/${encodeURIComponent(auditId)}`)
    },
    [base, navigate, workspace.selectAudit]
  )

  const handleOpenOnMap = useCallback(
    (auditId: string) => {
      const inFiltered = workspace.filteredAudits.some((a) => a.audit_id === auditId)
      if (!inFiltered) {
        workspace.resetFilters()
      }
      navigate(`${base}/projects`)
    },
    [base, navigate, workspace.filteredAudits, workspace.resetFilters]
  )

  const handleCreateAudit = useCallback(
    async (req: CreateAuditRequest) => {
      const created = await workspace.createAudit(req)
      handleOpenProject(created.audit_id)
      return created
    },
    [handleOpenProject, workspace.createAudit]
  )

  const handleRefreshAll = useCallback(() => {
    void workspace.refreshAudits()
    if (routeAuditId) {
      void workspace.refreshSelectedAudit(routeAuditId)
    }
  }, [routeAuditId, workspace.refreshAudits, workspace.refreshSelectedAudit])

  // Normalized set of online phones for fast lookup in CommandPalette
  const onlinePhoneSet = useMemo(() => {
    const set = new Set<string>()
    for (const p of workspace.onlinePhones) {
      set.add(p.phone_number)
      set.add(normalizePhoneNumber(p.phone_number))
    }
    for (const a of workspace.audits) {
      if (a.session_state.homeowner_online) {
        set.add(a.homeowner_phone)
        set.add(normalizePhoneNumber(a.homeowner_phone))
      }
    }
    return set
  }, [workspace.onlinePhones, workspace.audits])

  // Prev / Next project ordering in ProjectWorkspace
  const orderedNavList = useMemo(() => {
    if (!routeAuditId) return workspace.filteredAudits
    const inFiltered = workspace.filteredAudits.some((a) => a.audit_id === routeAuditId)
    return inFiltered ? workspace.filteredAudits : workspace.audits
  }, [routeAuditId, workspace.filteredAudits, workspace.audits])

  const currentProjectIndex = useMemo(() => {
    if (!routeAuditId) return -1
    return orderedNavList.findIndex((a) => a.audit_id === routeAuditId)
  }, [orderedNavList, routeAuditId])

  const hasPrev = currentProjectIndex > 0
  const hasNext =
    currentProjectIndex >= 0 && currentProjectIndex < orderedNavList.length - 1
  const projectPositionLabel =
    currentProjectIndex >= 0
      ? `${currentProjectIndex + 1} of ${orderedNavList.length}`
      : undefined

  const handlePrevProject = useCallback(() => {
    if (!hasPrev) return
    const target = orderedNavList[currentProjectIndex - 1]
    if (target) handleOpenProject(target.audit_id)
  }, [currentProjectIndex, handleOpenProject, hasPrev, orderedNavList])

  const handleNextProject = useCallback(() => {
    if (!hasNext) return
    const target = orderedNavList[currentProjectIndex + 1]
    if (target) handleOpenProject(target.audit_id)
  }, [currentProjectIndex, handleOpenProject, hasNext, orderedNavList])

  // Global keyboard shortcuts: Cmd/Ctrl+K palette + G then D/P/3/E navigation chord
  const gChordTimerRef = useRef<number | null>(null)
  const awaitingGChordRef = useRef(false)

  useEffect(() => {
    const clearChord = () => {
      awaitingGChordRef.current = false
      if (gChordTimerRef.current !== null) {
        window.clearTimeout(gChordTimerRef.current)
        gChordTimerRef.current = null
      }
    }

    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setCommandPaletteOpen((prev) => !prev)
        clearChord()
        return
      }

      if (commandPaletteOpen || newAuditOpen) return
      if (e.metaKey || e.ctrlKey || e.altKey) return
      if (isEditableElement(e.target)) return

      const key = e.key.toLowerCase()

      if (awaitingGChordRef.current) {
        clearChord()
        if (key === 'd') {
          e.preventDefault()
          handleSelectSection('dashboard')
        } else if (key === 'p') {
          e.preventDefault()
          handleSelectSection('projects')
        } else if (key === '3') {
          e.preventDefault()
          handleSelectSection('3d')
        } else if (key === 'e') {
          e.preventDefault()
          handleSelectSection('eval')
        }
        return
      }

      if (key === 'g') {
        awaitingGChordRef.current = true
        gChordTimerRef.current = window.setTimeout(() => {
          awaitingGChordRef.current = false
          gChordTimerRef.current = null
        }, 800)
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      clearChord()
    }
  }, [commandPaletteOpen, newAuditOpen, handleSelectSection])

  const mobileTitle =
    activeSection === 'dashboard'
      ? 'Operations Overview'
      : activeSection === 'projects'
        ? routeAuditId
          ? workspace.selectedAudit?.address ?? 'Project Workspace'
          : 'Projects & Map'
        : activeSection === '3d'
          ? '3D Site Tours'
          : 'AI Quality Evals'

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-slate-50 text-slate-900">
      {/* Persistent Collapsible Sidebar */}
      <Sidebar
        activeSection={activeSection}
        audits={workspace.audits}
        filteredAudits={workspace.filteredAudits}
        filters={workspace.filters}
        onChangeFilters={(patch) => workspace.setFilters(patch)}
        onCreateNewAudit={() => setNewAuditOpen(true)}
        selectedAuditId={routeAuditId}
        collapsed={sidebarCollapsed}
        onToggleCollapse={handleToggleSidebar}
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        onSelectSection={handleSelectSection}
        onSelectProject={handleOpenProject}
        userPhone={user?.phone_number ?? null}
        onLogout={() => void logout()}
        onOpenApiKeys={() => setApiKeysModalOpen(true)}
      />

      {/* Main Content Shell */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* Mobile Top Bar (< md) */}
        <header className="flex h-12 shrink-0 items-center justify-between border-b border-slate-200/90 bg-white px-3 md:hidden">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open navigation menu"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-600 hover:bg-slate-100"
            >
              <Menu className="h-4 w-4" />
            </button>
            <span
              className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-slate-900 text-xs font-bold leading-none text-white"
              style={{ fontFamily: 'ui-rounded, "SF Pro Rounded", system-ui, sans-serif' }}
            >
              R
            </span>
            <span className="truncate text-xs font-semibold text-slate-900">{mobileTitle}</span>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={() => setCommandPaletteOpen(true)}
              aria-label="Search and jump"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50"
            >
              <Search className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setNewAuditOpen(true)}
              aria-label="New audit"
              className="inline-flex h-8 items-center gap-1 rounded-lg bg-slate-900 px-2.5 text-xs font-semibold text-white hover:bg-slate-800"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>New</span>
            </button>
          </div>
        </header>

        {/* Global Error Banner (if live API fails) */}
        {workspace.error && (
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-rose-200 bg-rose-50 px-5 py-2 text-xs text-rose-800">
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
              <span className="font-medium">{workspace.error}</span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleRefreshAll}
                className="inline-flex items-center gap-1 rounded-md border border-rose-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-rose-700 hover:bg-rose-100/60"
              >
                <RefreshCw className="h-3 w-3" />
                Retry
              </button>
              {workspace.apiMode === 'live' && (
                <button
                  type="button"
                  onClick={() => handleSwitchApiMode('mock')}
                  className="rounded-md bg-rose-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-rose-700"
                >
                  Switch to Mock Mode
                </button>
              )}
            </div>
          </div>
        )}

        {/* Active View Area */}
        <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
          {activeSection === 'dashboard' && (
            <div className="rsc-scrollbar flex-1 overflow-y-auto">
              <DashboardView
                audits={workspace.audits}
                onlinePhones={workspace.onlinePhones}
                loading={workspace.loadingList}
                onOpenProject={handleOpenProject}
                onNavigateProjects={handleNavigateProjects}
                onCreateNewAudit={() => setNewAuditOpen(true)}
                onNudgeAudit={async (auditId) => {
                  await workspace.nudgeHomeowner(auditId)
                }}
              />
            </div>
          )}

          {activeSection === 'projects' && !routeAuditId && (
            <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
              <ProjectsSplitView
                audits={workspace.audits}
                filteredAudits={workspace.filteredAudits}
                filters={workspace.filters}
                onChangeFilters={(patch) => workspace.setFilters(patch)}
                onResetFilters={workspace.resetFilters}
                onSelectProject={handleOpenProject}
                onCreateNewAudit={() => setNewAuditOpen(true)}
                onNudgeAudit={async (auditId) => {
                  await workspace.nudgeHomeowner(auditId)
                }}
                loading={workspace.loadingList}
              />
            </div>
          )}

          {activeSection === 'projects' && routeAuditId && (
            <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
              <ProjectWorkspace
                audit={workspace.selectedAudit}
                loading={workspace.loadingDetail}
                hasPrev={hasPrev}
                hasNext={hasNext}
                projectPositionLabel={projectPositionLabel}
                onBackToProjects={() => navigate(`${base}/projects`)}
                onPrevProject={handlePrevProject}
                onNextProject={handleNextProject}
                onOpenOnMap={handleOpenOnMap}
                navigationIntent={navigationIntent}
                onConsumeNavigationIntent={() => setNavigationIntent(null)}
                onSubmitDecision={async (choice, note) => {
                  await workspace.submitDecision(routeAuditId, choice, note)
                }}
                onRevertDecision={async () => {
                  await workspace.revertDecision(routeAuditId)
                }}
                onRequestMore={async (pointIds, note) => {
                  await workspace.requestMore(routeAuditId, pointIds, note)
                }}
                onToggleAgentPause={async (paused) => {
                  await workspace.toggleAgentPause(routeAuditId, paused)
                }}
                onUpdateNote={async (note) => {
                  await workspace.updateInstallerNote(routeAuditId, note)
                }}
                onPatchItem={async (itemId, req) => {
                  await workspace.patchItem(routeAuditId, itemId, req)
                }}
                onDismissFlag={async (flagId) => {
                  await workspace.dismissFlag(routeAuditId, flagId)
                }}
                onUploadItemPhoto={async (itemId, file) => {
                  await workspace.uploadItemPhoto(routeAuditId, itemId, file)
                }}
                onSendMessage={async (text) => {
                  await workspace.sendMessage(routeAuditId, text)
                }}
                onNudgeHomeowner={async (customText) => {
                  await workspace.nudgeHomeowner(routeAuditId, customText)
                }}
                onFetchExportJson={async () => workspace.fetchAuditExport(routeAuditId)}
                onExportCompleteJson={async (targetAudit) => {
                  await workspace.exportAuditJson(targetAudit)
                }}
              />
            </div>
          )}

          {activeSection === '3d' && (
            <div className="rsc-scrollbar flex-1 overflow-y-auto">
              <div className="sticky top-0 z-10 flex items-center justify-between border-b border-slate-200/90 bg-white/95 px-6 py-3 backdrop-blur-xs">
                <div className="flex items-center gap-2.5">
                  <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200/80">
                    <Box className="h-4 w-4" />
                  </span>
                  <div>
                    <h1 className="text-sm font-semibold tracking-tight text-slate-900">
                      3D Site Tours Studio
                    </h1>
                    <p className="text-[11px] text-slate-500">
                      Gaussian Splatting walkthroughs, VDE clearance measurements &amp; risk pins
                    </p>
                  </div>
                </div>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold text-slate-600">
                  SparkJS 3DGS
                </span>
              </div>
              <div className="[&>div]:min-h-0 [&>div>footer]:hidden [&>div>header]:hidden">
                <Scene3DPage />
              </div>
            </div>
          )}

          {activeSection === 'eval' && (
            <div className="rsc-scrollbar flex-1 overflow-y-auto">
              <div className="sticky top-0 z-10 flex items-center justify-between border-b border-slate-200/90 bg-white/95 px-6 py-3 backdrop-blur-xs">
                <div className="flex items-center gap-2.5">
                  <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200/80">
                    <Activity className="h-4 w-4" />
                  </span>
                  <div>
                    <h1 className="text-sm font-semibold tracking-tight text-slate-900">
                      ClickHouse Telemetry &amp; AI Quality Evals
                    </h1>
                    <p className="text-[11px] text-slate-500">
                      Real-time OTLP/SQL latency, token usage, PII redaction, 2FA security events &amp; benchmark suite
                    </p>
                  </div>
                </div>
                <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800 ring-1 ring-inset ring-amber-600/20">
                  ClickHouse Cloud
                </span>
              </div>
              <div className="[&>div]:min-h-0 [&>div>footer]:hidden [&>div>header]:hidden">
                <EvalPage />
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Overlays */}
      <CommandPalette
        open={commandPaletteOpen}
        onClose={() => setCommandPaletteOpen(false)}
        audits={workspace.audits}
        onlinePhoneSet={onlinePhoneSet}
        onOpenProject={handleOpenProject}
        onNavigateSection={handleSelectSection}
        onApplyQuickFilter={handleQuickFilter}
        onOpenNewAudit={() => setNewAuditOpen(true)}
        onRefresh={handleRefreshAll}
        onOpenHomeownerApp={() => navigate('/home/demo-token-becker')}
      />

      <NewAuditModal
        open={newAuditOpen}
        onClose={() => setNewAuditOpen(false)}
        onCreate={handleCreateAudit}
        onUploadMedia={workspace.uploadMedia}
      />

      <ServiceApiKeysModal
        open={apiKeysModalOpen}
        onClose={() => setApiKeysModalOpen(false)}
        onListKeys={workspace.listExportApiKeys}
        onCreateKey={workspace.createExportApiKey}
        onRotateKey={workspace.rotateExportApiKey}
        onRevokeKey={workspace.revokeExportApiKey}
      />

      <ToastStack toasts={workspace.toasts} onDismiss={workspace.dismissToast} />
    </div>
  )
}
