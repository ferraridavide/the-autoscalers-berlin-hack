import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Box,
  Camera,
  ClipboardList,
  Flag as FlagIcon,
  LayoutDashboard,
  Loader2,
  MessageSquare,
} from 'lucide-react'
import type { AuditDetail, PatchItemRequest } from '../../../api/contracts'
import { JsonModal } from '../../JsonModal'
import { HouseTourPanel } from '../../scene3d/HouseTourPanel'
import type { ProjectNavigationIntent, ProjectTab } from '../types'
import { getAgentStateMeta } from '../utils/formatters'
import { ProjectChecklistTab } from './project-detail/ProjectChecklistTab'
import { ProjectConversationTab } from './project-detail/ProjectConversationTab'
import { ProjectFlagsTab } from './project-detail/ProjectFlagsTab'
import { ProjectHeader } from './project-detail/ProjectHeader'
import { ProjectOverviewTab } from './project-detail/ProjectOverviewTab'
import { ProjectPhotoGalleryTab } from './project-detail/ProjectPhotoGalleryTab'
import { aggregateAuditPhotos } from './project-detail/gallery/photoAggregation'

export interface ProjectWorkspaceProps {
  audit: AuditDetail | null
  loading?: boolean
  hasPrev?: boolean
  hasNext?: boolean
  projectPositionLabel?: string
  onBackToProjects: () => void
  onPrevProject?: () => void
  onNextProject?: () => void
  onOpenOnMap?: (auditId: string) => void
  navigationIntent?: ProjectNavigationIntent | null
  onConsumeNavigationIntent?: () => void
  onSubmitDecision: (choice: 'approve' | 'call' | 'visit', note?: string) => Promise<void>
  onRevertDecision: () => Promise<void>
  onRequestMore: (pointIds: string[], note?: string) => Promise<void>
  onToggleAgentPause: (paused: boolean) => Promise<void>
  onUpdateDeadline: (deadlineAt: string) => Promise<void>
  onUpdateNote: (note: string) => Promise<void>
  onPatchItem: (itemId: string, req: PatchItemRequest) => Promise<void>
  onSendMessage: (text: string) => Promise<void>
  onNudgeHomeowner: (customText?: string) => Promise<void>
}

const ORDERED_TABS: ProjectTab[] = [
  'overview',
  'checklist',
  'photos',
  'conversation',
  'tour3d',
  'flags',
]

function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName.toLowerCase()
  return (
    tag === 'input' ||
    tag === 'textarea' ||
    tag === 'select' ||
    target.isContentEditable
  )
}

export function ProjectWorkspace({
  audit,
  loading = false,
  hasPrev = false,
  hasNext = false,
  projectPositionLabel,
  onBackToProjects,
  onPrevProject,
  onNextProject,
  onOpenOnMap,
  navigationIntent,
  onConsumeNavigationIntent,
  onSubmitDecision,
  onRevertDecision,
  onRequestMore,
  onToggleAgentPause,
  onUpdateDeadline,
  onUpdateNote,
  onPatchItem,
  onSendMessage,
  onNudgeHomeowner,
}: ProjectWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<ProjectTab>('overview')
  const [focusedPointId, setFocusedPointId] = useState<string | null>(null)
  const [focusedPhotoFile, setFocusedPhotoFile] = useState<string | null>(null)
  const [focusedMessageId, setFocusedMessageId] = useState<string | null>(null)
  const [focusedTurnId, setFocusedTurnId] = useState<string | null>(null)
  const [jsonModalOpen, setJsonModalOpen] = useState(false)

  // Reset tab & focus state only when switching between two different loaded projects
  const currentAuditId = audit?.audit_id ?? null
  const lastLoadedAuditIdRef = useRef<string | null>(null)
  useEffect(() => {
    if (!currentAuditId) return
    const prev = lastLoadedAuditIdRef.current
    lastLoadedAuditIdRef.current = currentAuditId
    if (prev !== null && prev !== currentAuditId) {
      setFocusedPointId(null)
      setFocusedPhotoFile(null)
      setFocusedMessageId(null)
      setFocusedTurnId(null)
      setJsonModalOpen(false)
      if (!navigationIntent) {
        setActiveTab('overview')
      }
    }
  }, [currentAuditId, navigationIntent])

  const handleNavigateIntent = useCallback((intent: ProjectNavigationIntent) => {
    if (intent.tab) {
      setActiveTab(intent.tab)
    } else if (intent.photoFile) {
      setActiveTab('photos')
    } else if (intent.messageId || intent.turnId) {
      setActiveTab('conversation')
    } else if (intent.pointId) {
      setActiveTab('checklist')
    }

    setFocusedPhotoFile(intent.photoFile ?? null)
    setFocusedPointId(intent.pointId ?? null)
    setFocusedMessageId(intent.messageId ?? null)
    setFocusedTurnId(intent.turnId ?? null)
  }, [])

  // Apply external navigation intent once the project detail is loaded
  useEffect(() => {
    if (!navigationIntent || !audit) return
    handleNavigateIntent(navigationIntent)
    onConsumeNavigationIntent?.()
  }, [navigationIntent, audit, handleNavigateIntent, onConsumeNavigationIntent])

  const handleClearFocus = useCallback(() => {
    setFocusedPhotoFile(null)
    setFocusedPointId(null)
    setFocusedMessageId(null)
    setFocusedTurnId(null)
  }, [])

  // Keyboard shortcuts: 1-6 switch tabs, J/K navigate next/prev project
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (jsonModalOpen || document.querySelector('[role="dialog"][aria-modal="true"]')) return
      if (e.metaKey || e.ctrlKey || e.altKey) return
      if (isEditableElement(e.target)) return

      const key = e.key.toLowerCase()
      if (key >= '1' && key <= '6') {
        const idx = Number(key) - 1
        const nextTab = ORDERED_TABS[idx]
        if (nextTab) {
          e.preventDefault()
          setActiveTab(nextTab)
        }
        return
      }

      if (key === 'j' && hasNext && onNextProject) {
        e.preventDefault()
        onNextProject()
        return
      }

      if (key === 'k' && hasPrev && onPrevProject) {
        e.preventDefault()
        onPrevProject()
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [hasNext, hasPrev, jsonModalOpen, onNextProject, onPrevProject])

  // Compute live tab badges
  const tabCounts = useMemo(() => {
    if (!audit) {
      return {
        checklistLabel: '0/0',
        checklistComplete: false,
        totalPhotos: 0,
        pendingRetakes: 0,
        messageCount: 0,
        agentActive: false,
        totalFlags: 0,
        highFlags: 0,
      }
    }

    const totalPhotos = aggregateAuditPhotos(audit).length
    const agentMeta = getAgentStateMeta(audit.session.agent.state)
    const highFlags = audit.flags.filter((f) => f.level === 'high').length
    const totalPts = audit.checklist.total_points
    const completedPts = audit.checklist.completed_points

    return {
      checklistLabel: `${completedPts}/${totalPts}`,
      checklistComplete: totalPts > 0 && completedPts >= totalPts,
      totalPhotos,
      pendingRetakes: audit.session.checklist_summary.pending_retakes,
      messageCount: audit.messages.length,
      agentActive: agentMeta.pulse,
      totalFlags: audit.flags.length,
      highFlags,
    }
  }, [audit])

  if (loading && !audit) {
    return (
      <div className="flex min-h-[420px] flex-1 flex-col items-center justify-center gap-2.5 bg-slate-50 p-8 text-slate-500">
        <Loader2 className="h-6 w-6 animate-spin text-emerald-600" />
        <p className="text-xs font-medium">Loading project workspace…</p>
      </div>
    )
  }

  if (!audit) {
    return (
      <div className="flex min-h-[420px] flex-1 flex-col items-center justify-center gap-3 bg-slate-50 p-8 text-center">
        <ClipboardList className="h-9 w-9 text-slate-300" />
        <div>
          <p className="text-sm font-semibold text-slate-800">No project selected</p>
          <p className="mt-0.5 text-xs text-slate-500">
            Select a site audit from Projects or the Dashboard to inspect its full dossier.
          </p>
        </div>
        <button
          type="button"
          onClick={onBackToProjects}
          className="rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800"
        >
          Back to Projects
        </button>
      </div>
    )
  }

  const tabs: Array<{
    id: ProjectTab
    shortcut: string
    label: string
    icon: typeof LayoutDashboard
    badge?: string | number
    badgeClass?: string
    extraBadge?: string
    extraBadgeClass?: string
    liveDot?: boolean
  }> = [
    {
      id: 'overview',
      shortcut: '1',
      label: 'Overview',
      icon: LayoutDashboard,
    },
    {
      id: 'checklist',
      shortcut: '2',
      label: 'Checklist',
      icon: ClipboardList,
      badge: tabCounts.checklistLabel,
      badgeClass: tabCounts.checklistComplete
        ? 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200'
        : 'bg-slate-100 text-slate-600',
    },
    {
      id: 'photos',
      shortcut: '3',
      label: 'Photo Gallery',
      icon: Camera,
      badge: tabCounts.totalPhotos,
      badgeClass: 'bg-slate-100 text-slate-600',
      extraBadge: tabCounts.pendingRetakes > 0 ? `${tabCounts.pendingRetakes} retake` : undefined,
      extraBadgeClass: 'bg-amber-100 text-amber-800',
    },
    {
      id: 'conversation',
      shortcut: '4',
      label: 'Agent Conversation',
      icon: MessageSquare,
      badge: tabCounts.messageCount,
      badgeClass: 'bg-slate-100 text-slate-600',
      liveDot: tabCounts.agentActive,
    },
    {
      id: 'tour3d',
      shortcut: '5',
      label: '3D Site Tour',
      icon: Box,
      badge: '3DGS',
      badgeClass: 'bg-emerald-50 text-emerald-700',
    },
    {
      id: 'flags',
      shortcut: '6',
      label: 'Flags & Audit',
      icon: FlagIcon,
      badge: tabCounts.totalFlags,
      badgeClass:
        tabCounts.highFlags > 0
          ? 'bg-rose-100 text-rose-700 ring-1 ring-inset ring-rose-200'
          : tabCounts.totalFlags > 0
            ? 'bg-amber-100 text-amber-800'
            : 'bg-slate-100 text-slate-600',
    },
  ]

  return (
    <div className="flex min-h-full flex-col bg-slate-50/70">
      {/* Sticky Project Command Header */}
      <ProjectHeader
        audit={audit}
        hasPrev={hasPrev}
        hasNext={hasNext}
        projectPositionLabel={projectPositionLabel}
        onBackToProjects={onBackToProjects}
        onPrevProject={onPrevProject}
        onNextProject={onNextProject}
        onSubmitDecision={onSubmitDecision}
        onRevertDecision={onRevertDecision}
        onRequestMore={onRequestMore}
        onToggleAgentPause={onToggleAgentPause}
        onUpdateDeadline={onUpdateDeadline}
        onNudgeHomeowner={onNudgeHomeowner}
        onOpenJsonModal={() => setJsonModalOpen(true)}
      />

      {/* Tab Navigation Strip */}
      <div className="border-b border-slate-200/90 bg-white">
        <div className="mx-auto max-w-[1440px] px-5">
          <nav
            className="flex items-center gap-1 overflow-x-auto py-1.5"
            aria-label="Project sections"
            role="tablist"
          >
            {tabs.map((tab) => {
              const Icon = tab.icon
              const active = activeTab === tab.id
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setActiveTab(tab.id)}
                  className={`group relative inline-flex shrink-0 items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium transition-colors ${
                    active
                      ? 'bg-slate-900 text-white shadow-2xs'
                      : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                  }`}
                >
                  <Icon
                    className={`h-3.5 w-3.5 shrink-0 ${
                      active ? 'text-emerald-400' : 'text-slate-400 group-hover:text-slate-600'
                    }`}
                  />
                  <span>{tab.label}</span>

                  {tab.liveDot && (
                    <span
                      className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400"
                      title="AI agent active"
                    />
                  )}

                  {tab.badge !== undefined && (
                    <span
                      className={`rounded-full px-1.5 py-0.5 font-mono text-[10px] font-semibold leading-none tabular-nums ${
                        active ? 'bg-white/15 text-white' : tab.badgeClass ?? 'bg-slate-100 text-slate-600'
                      }`}
                    >
                      {tab.badge}
                    </span>
                  )}

                  {tab.extraBadge && (
                    <span
                      className={`rounded-full px-1.5 py-0.5 text-[10px] font-semibold leading-none ${
                        active ? 'bg-amber-400/25 text-amber-200' : tab.extraBadgeClass
                      }`}
                    >
                      {tab.extraBadge}
                    </span>
                  )}

                  <kbd
                    className={`hidden rounded border px-1 font-mono text-[9px] xl:inline ${
                      active
                        ? 'border-white/20 bg-white/10 text-white/70'
                        : 'border-slate-200 bg-slate-50 text-slate-400'
                    }`}
                  >
                    {tab.shortcut}
                  </kbd>
                </button>
              )
            })}
          </nav>
        </div>
      </div>

      {/* Active Tab Content */}
      <div className="mx-auto w-full max-w-[1440px] flex-1 px-5 py-5">
        {activeTab === 'overview' && (
          <ProjectOverviewTab
            audit={audit}
            onUpdateNote={onUpdateNote}
            onNavigateIntent={handleNavigateIntent}
            onOpenOnMap={onOpenOnMap}
            onRevertDecision={onRevertDecision}
          />
        )}

        {activeTab === 'checklist' && (
          <ProjectChecklistTab
            audit={audit}
            focusedPointId={focusedPointId}
            onClearFocus={handleClearFocus}
            onPatchItem={onPatchItem}
            onRequestMore={onRequestMore}
            onNavigateIntent={handleNavigateIntent}
          />
        )}

        {activeTab === 'photos' && (
          <ProjectPhotoGalleryTab
            audit={audit}
            focusedPhotoFile={focusedPhotoFile}
            onClearFocus={handleClearFocus}
            onRequestMore={onRequestMore}
            onNavigateIntent={handleNavigateIntent}
          />
        )}

        {activeTab === 'conversation' && (
          <ProjectConversationTab
            audit={audit}
            focusedPointId={focusedPointId}
            focusedMessageId={focusedMessageId}
            focusedTurnId={focusedTurnId}
            onClearFocus={handleClearFocus}
            onSendMessage={onSendMessage}
            onToggleAgentPause={onToggleAgentPause}
            onNudgeHomeowner={onNudgeHomeowner}
            onNavigateIntent={handleNavigateIntent}
          />
        )}

        {activeTab === 'tour3d' && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-slate-900">
                  Interactive 3D Site Tour &amp; Spatial Inspection
                </h2>
                <p className="text-xs text-slate-500">
                  Orbit Gaussian Splat scans, measure clearances, and inspect 3D risk pins for{' '}
                  {audit.address}.
                </p>
              </div>
            </div>
            <HouseTourPanel auditId={audit.audit_id} compact />
          </div>
        )}

        {activeTab === 'flags' && (
          <ProjectFlagsTab
            audit={audit}
            onNavigateIntent={handleNavigateIntent}
            onOpenJsonModal={() => setJsonModalOpen(true)}
            onRevertDecision={onRevertDecision}
          />
        )}
      </div>

      {/* Existing Raw JSON Inspector Modal */}
      {jsonModalOpen && (
        <JsonModal audit={audit} onClose={() => setJsonModalOpen(false)} />
      )}
    </div>
  )
}
