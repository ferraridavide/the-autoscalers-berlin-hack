import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Box,
  Camera,
  ClipboardList,
  Flag as FlagIcon,
  Loader2,
  MessageSquare,
  Sun,
} from 'lucide-react'
import type { AuditDetail, AuditExportPayload, PatchItemRequest } from '../../../api/contracts'
import { areAllAuditStepsComplete, countUnansweredAuditItems } from '../../contextJson'
import { JsonModal } from '../../JsonModal'
import { HouseTourPanel } from '../../scene3d/HouseTourPanel'
import type { ProjectNavigationIntent, ProjectTab } from '../types'
import { getAgentStateMeta, getEffectiveChecklistTotal } from '../utils/formatters'
import { ProjectChecklistTab } from './project-detail/ProjectChecklistTab'
import { ProjectConversationTab } from './project-detail/ProjectConversationTab'
import { ProjectFlagsTab } from './project-detail/ProjectFlagsTab'
import { ProjectHeader } from './project-detail/ProjectHeader'
import { ProjectPhotoGalleryTab } from './project-detail/ProjectPhotoGalleryTab'
import { SolarPropertyCard } from './project-detail/SolarPropertyCard'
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
  onUpdateNote: (note: string) => Promise<void>
  onPatchItem: (itemId: string, req: PatchItemRequest) => Promise<void>
  onDismissFlag?: (flagId: string) => Promise<void>
  onUploadItemPhoto?: (itemId: string, file: File) => Promise<void>
  onSendMessage: (text: string) => Promise<void>
  onNudgeHomeowner: (customText?: string) => Promise<void>
  onFetchExportJson?: () => Promise<AuditExportPayload>
  onExportCompleteJson?: (audit: AuditDetail) => Promise<void>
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
  onUpdateNote: _onUpdateNote,
  onPatchItem,
  onDismissFlag,
  onUploadItemPhoto,
  onSendMessage,
  onNudgeHomeowner,
  onFetchExportJson,
  onExportCompleteJson,
}: ProjectWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<ProjectTab>('checklist')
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
        setActiveTab('checklist')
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
        solarBadge: undefined as string | undefined,
        totalFlags: 0,
        highFlags: 0,
      }
    }

    const totalPhotos = aggregateAuditPhotos(audit).length
    const agentMeta = getAgentStateMeta(audit.session.agent.state)
    const highFlags = audit.flags.filter((f) => f.level === 'high').length
    const totalPts = getEffectiveChecklistTotal(audit.session.checklist_summary)
    const completedPts = audit.checklist.completed_points
    const solarKwp = audit.property_metadata?.roof?.estimated_pv_capacity_kwp
    const solarBadge =
      solarKwp != null && Number.isFinite(solarKwp)
        ? `${solarKwp.toFixed(1)} kWp`
        : undefined

    return {
      checklistLabel: `${completedPts}/${totalPts}`,
      checklistComplete: totalPts > 0 && completedPts >= totalPts,
      totalPhotos,
      pendingRetakes: audit.session.checklist_summary.pending_retakes,
      messageCount: audit.messages.length,
      agentActive: agentMeta.pulse,
      solarBadge,
      totalFlags: audit.flags.length,
      highFlags,
    }
  }, [audit])

  const allStepsComplete = useMemo(
    () => (audit ? areAllAuditStepsComplete(audit) : false),
    [audit]
  )
  const unansweredItemsCount = useMemo(
    () => (audit ? countUnansweredAuditItems(audit) : 0),
    [audit]
  )

  const handleExportComplete = useCallback(async () => {
    if (!audit || !onExportCompleteJson) return
    await onExportCompleteJson(audit)
  }, [audit, onExportCompleteJson])

  if (loading && !audit) {
    return (
      <div className="flex min-h-[420px] flex-1 flex-col items-center justify-center gap-2.5 bg-slate-50 p-8 text-slate-500">
        <Loader2 className="h-6 w-6 animate-spin text-slate-900" />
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
    label: string
    icon: typeof ClipboardList
    badge?: string | number
    badgeClass?: string
    extraBadge?: string
    extraBadgeClass?: string
    liveDot?: boolean
  }> = [
    {
      id: 'checklist',
      label: 'Checklist',
      icon: ClipboardList,
      badge: tabCounts.checklistLabel,
      badgeClass: 'bg-slate-100 text-slate-600',
    },
    {
      id: 'photos',
      label: 'Photo Gallery',
      icon: Camera,
      badge: tabCounts.totalPhotos,
      badgeClass: 'bg-slate-100 text-slate-600',
      extraBadge: tabCounts.pendingRetakes > 0 ? `${tabCounts.pendingRetakes} retake` : undefined,
      extraBadgeClass: 'bg-amber-100 text-amber-800',
    },
    {
      id: 'conversation',
      label: 'Chat',
      icon: MessageSquare,
      badge: tabCounts.messageCount,
      badgeClass: 'bg-slate-100 text-slate-600',
      liveDot: tabCounts.agentActive,
    },
    {
      id: 'solar',
      label: 'Solar & Roof',
      icon: Sun,
      badge: tabCounts.solarBadge,
      badgeClass: 'bg-emerald-50 text-emerald-700',
    },
    {
      id: 'tour3d',
      label: '3D Site Tour',
      icon: Box,
      badge: '3DGS',
      badgeClass: 'bg-slate-100 text-slate-600',
    },
    {
      id: 'flags',
      label: 'Flags & Audit',
      icon: FlagIcon,
      badge: tabCounts.totalFlags,
      badgeClass:
        tabCounts.highFlags > 0
          ? 'bg-rose-100 text-rose-700'
          : tabCounts.totalFlags > 0
            ? 'bg-amber-100 text-amber-800'
            : 'bg-slate-100 text-slate-600',
    },
  ]

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden bg-slate-50/70">
      {/* Project Command Header */}
      <div className="shrink-0">
        <ProjectHeader
          audit={audit}
          hasPrev={hasPrev}
          hasNext={hasNext}
          projectPositionLabel={projectPositionLabel}
          onBackToProjects={onBackToProjects}
          onPrevProject={onPrevProject}
          onNextProject={onNextProject}
          onOpenOnMap={onOpenOnMap}
          onSubmitDecision={onSubmitDecision}
          onRevertDecision={onRevertDecision}
          onRequestMore={onRequestMore}
          onOpenJsonModal={() => setJsonModalOpen(true)}
          allStepsComplete={allStepsComplete}
          unansweredItemsCount={unansweredItemsCount}
          onExportCompleteJson={onExportCompleteJson ? handleExportComplete : undefined}
        />
      </div>

      {/* Tab Navigation Strip */}
      <div className="shrink-0 border-b border-slate-200/90 bg-white">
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
                      active ? 'text-white' : 'text-slate-400 group-hover:text-slate-600'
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
                </button>
              )
            })}
          </nav>
        </div>
      </div>

      {/* Active Tab Content (independently scrollable with stable gutter; chat fills viewport without outer scroll) */}
      <div
        className={
          activeTab === 'conversation'
            ? 'flex min-h-0 flex-1 flex-col overflow-hidden'
            : 'rsc-scrollbar min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]'
        }
      >
        <div
          className={
            activeTab === 'conversation'
              ? 'mx-auto flex min-h-0 w-full max-w-[1440px] flex-1 flex-col px-5 py-5'
              : 'mx-auto w-full max-w-[1440px] px-5 py-5'
          }
        >
        {activeTab === 'checklist' && (
          <ProjectChecklistTab
            audit={audit}
            focusedPointId={focusedPointId}
            onClearFocus={handleClearFocus}
            onPatchItem={onPatchItem}
            onUploadItemPhoto={onUploadItemPhoto}
            onRequestMore={onRequestMore}
            allStepsComplete={allStepsComplete}
            onExportCompleteJson={onExportCompleteJson ? handleExportComplete : undefined}
            onOpenJsonModal={() => setJsonModalOpen(true)}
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

        {activeTab === 'solar' && (
          <SolarPropertyCard
            auditId={audit.audit_id}
            metadata={audit.property_metadata}
            address={audit.address}
          />
        )}

        {activeTab === 'tour3d' && (
          <HouseTourPanel auditId={audit.audit_id} compact />
        )}

        {activeTab === 'flags' && (
          <ProjectFlagsTab
            audit={audit}
            onNavigateIntent={handleNavigateIntent}
            onOpenJsonModal={() => setJsonModalOpen(true)}
            onExportCompleteJson={onExportCompleteJson ? handleExportComplete : undefined}
            allStepsComplete={allStepsComplete}
            unansweredItemsCount={unansweredItemsCount}
            onRevertDecision={onRevertDecision}
            onDismissFlag={onDismissFlag}
          />
        )}
        </div>
      </div>

      {/* Existing Raw JSON Inspector Modal */}
      {jsonModalOpen && (
        <JsonModal
          audit={audit}
          onFetchExportJson={onFetchExportJson}
          onClose={() => setJsonModalOpen(false)}
        />
      )}
    </div>
  )
}
