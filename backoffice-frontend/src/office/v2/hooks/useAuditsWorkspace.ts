/**
 * Centralized workspace state, real-time WebSocket synchronization, and
 * action handlers for the Backoffice Platform v2 UI.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPlatformClient, normalizePhoneNumber } from '../../../api'
import type {
  ApiMode,
  AttachmentRole,
  AuditDetail,
  AuditExportPayload,
  AuditSummary,
  ChatMessage,
  CreateAuditRequest,
  CreateServiceApiKeyResponse,
  DecisionRequest,
  FlagsSummary,
  MediaUploadResponse,
  OnlinePhone,
  PatchItemRequest,
  PlatformServerEvent,
  SenderRole,
  ServiceApiKeyListResponse,
} from '../../../api/contracts'
import type {
  DashboardMetrics,
  PriorityAlert,
  ProjectFilters,
  ToastItem,
  ToastTone,
} from '../types'
import { DEFAULT_PROJECT_FILTERS } from '../types'
import {
  buildPriorityAlerts,
  computeDashboardMetrics,
  filterAndSortAudits,
} from '../utils/analytics'
import {
  buildAuditExportFilename,
  buildCompleteAuditExport,
  downloadJsonFile,
} from '../../contextJson'

const DEFAULT_OPERATOR_NAME = 'SiteCheck Engineer'
const FALLBACK_POLL_INTERVAL_MS = 15_000
const MAX_VISIBLE_TOASTS = 5

export interface PushToastInput {
  id?: string
  tone: ToastTone
  title: string
  detail?: string
  durationMs?: number
}

export interface UseAuditsWorkspaceOptions {
  /** Optional explicit API mode override ('live' | 'mock'); defaults to getApiMode(). */
  modeOverride?: ApiMode
  /** Default operator display name sent with installer actions. */
  operatorName?: string
  /** Optional initial audit ID to load immediately. */
  initialAuditId?: string | null
  /** Fallback silent sync interval in ms (set 0 to disable). Default: 15000. */
  fallbackPollMs?: number
}

export interface UseAuditsWorkspaceResult {
  // Core data
  audits: AuditSummary[]
  filteredAudits: AuditSummary[]
  metrics: DashboardMetrics
  priorityAlerts: PriorityAlert[]
  loadingList: boolean
  error: string | null
  selectedAuditId: string | null
  selectedAudit: AuditDetail | null
  loadingDetail: boolean
  actionBusy: boolean
  onlinePhones: OnlinePhone[]
  wsConnected: boolean
  apiMode: ApiMode

  // Filter state
  filters: ProjectFilters
  setFilters: (
    patch: Partial<ProjectFilters> | ((prev: ProjectFilters) => ProjectFilters)
  ) => void
  resetFilters: () => void

  // Notifications
  toasts: ToastItem[]
  pushToast: (toast: PushToastInput) => string
  dismissToast: (id: string) => void

  // Navigation & refresh
  selectAudit: (auditId: string | null) => void
  refreshAudits: (opts?: { silent?: boolean }) => Promise<void>
  refreshSelectedAudit: (
    auditId?: string,
    opts?: { silent?: boolean }
  ) => Promise<void>

  // Mutations
  createAudit: (req: CreateAuditRequest) => Promise<AuditDetail>
  uploadMedia: (
    file: File,
    opts?: { role?: AttachmentRole; uploadedBy?: SenderRole }
  ) => Promise<MediaUploadResponse>
  toggleAgentPause: (auditId: string, paused: boolean) => Promise<AuditDetail>
  updateInstallerNote: (
    auditId: string,
    note: string | null
  ) => Promise<AuditDetail>
  patchItem: (
    auditId: string,
    itemId: string,
    req: PatchItemRequest
  ) => Promise<AuditDetail>
  dismissFlag: (auditId: string, flagId: string) => Promise<AuditDetail>
  uploadItemPhoto: (
    auditId: string,
    itemId: string,
    file: File,
    note?: string | null
  ) => Promise<AuditDetail>
  requestMore: (
    auditId: string,
    pointIds: string[],
    note?: string,
    by?: string
  ) => Promise<AuditDetail>
  sendMessage: (
    auditId: string,
    text: string,
    by?: string
  ) => Promise<ChatMessage>
  nudgeHomeowner: (
    auditId: string,
    customText?: string,
    by?: string
  ) => Promise<void>
  submitDecision: (
    auditId: string,
    choice: DecisionRequest['choice'],
    note?: string,
    by?: string
  ) => Promise<AuditDetail>
  revertDecision: (auditId: string) => Promise<AuditDetail>
  fetchAuditExport: (auditId: string) => Promise<AuditExportPayload>
  exportAuditJson: (audit: AuditDetail) => Promise<AuditExportPayload>
  listExportApiKeys: () => Promise<ServiceApiKeyListResponse>
  createExportApiKey: (serviceName: string) => Promise<CreateServiceApiKeyResponse>
  rotateExportApiKey: (keyId: string) => Promise<CreateServiceApiKeyResponse>
  revokeExportApiKey: (keyId: string) => Promise<{ ok: true; key_id: string }>
}

function summarizeFlags(flags: AuditDetail['flags']): FlagsSummary {
  let high = 0
  let medium = 0
  let low = 0
  let needsSiteVisit = false
  for (const flag of flags) {
    if (flag.level === 'high') high += 1
    else if (flag.level === 'medium') medium += 1
    else low += 1
    if (flag.needs_site_visit) needsSiteVisit = true
  }
  return { high, medium, low, needs_site_visit: needsSiteVisit }
}

function detailToSummary(detail: AuditDetail): AuditSummary {
  return {
    audit_id: detail.audit_id,
    thread_id: detail.thread_id,
    address: detail.address,
    homeowner_name: detail.homeowner_name,
    homeowner_phone: detail.homeowner_phone,
    mode: detail.mode,
    status: detail.status,
    session_state: {
      homeowner_online: detail.session.connection.homeowner_online,
      agent_state: detail.session.agent.state,
      current_point_id: detail.session.agent.current_point_id,
      current_point_title: detail.session.agent.current_point_title,
      last_activity_at: detail.session.agent.last_turn_at ?? detail.updated_at,
    },
    checklist_summary: detail.session.checklist_summary,
    flags_summary: summarizeFlags(detail.flags),
    property_metadata: detail.property_metadata ?? null,
    created_at: detail.created_at,
    updated_at: detail.updated_at,
  }
}

function upsertAuditSummary(
  list: AuditSummary[],
  summary: AuditSummary
): AuditSummary[] {
  const idx = list.findIndex((item) => item.audit_id === summary.audit_id)
  if (idx === -1) return [summary, ...list]
  const next = [...list]
  next[idx] = {
    ...list[idx],
    ...summary,
    mode: summary.mode ?? list[idx].mode,
    property_metadata:
      summary.property_metadata !== undefined
        ? summary.property_metadata
        : list[idx].property_metadata,
  }
  return next
}

function getErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message) return err.message
  return fallback
}

export function useAuditsWorkspace(
  options: UseAuditsWorkspaceOptions = {}
): UseAuditsWorkspaceResult {
  const {
    modeOverride,
    operatorName = DEFAULT_OPERATOR_NAME,
    initialAuditId = null,
    fallbackPollMs = FALLBACK_POLL_INTERVAL_MS,
  } = options

  const client = useMemo(
    () => createPlatformClient(modeOverride),
    [modeOverride]
  )

  const [audits, setAudits] = useState<AuditSummary[]>([])
  const [onlinePhones, setOnlinePhones] = useState<OnlinePhone[]>([])
  const [loadingList, setLoadingList] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [selectedAuditId, setSelectedAuditId] = useState<string | null>(
    initialAuditId
  )
  const [selectedAudit, setSelectedAudit] = useState<AuditDetail | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [actionBusyCount, setActionBusyCount] = useState(0)
  const [wsConnected, setWsConnected] = useState(false)

  const [filters, setFiltersState] = useState<ProjectFilters>(
    DEFAULT_PROJECT_FILTERS
  )
  const [toasts, setToasts] = useState<ToastItem[]>([])

  const selectedAuditIdRef = useRef<string | null>(selectedAuditId)
  selectedAuditIdRef.current = selectedAuditId

  const detailReqSeqRef = useRef(0)
  const pendingDetailSyncRef = useRef<number | null>(null)
  const toastTimersRef = useRef<Map<string, number>>(new Map())

  // Clean up timers on unmount
  useEffect(() => {
    const timers = toastTimersRef.current
    return () => {
      for (const timer of timers.values()) {
        window.clearTimeout(timer)
      }
      timers.clear()
      if (pendingDetailSyncRef.current !== null) {
        window.clearTimeout(pendingDetailSyncRef.current)
      }
    }
  }, [])

  // -------------------------------------------------------------------------
  // Toasts
  // -------------------------------------------------------------------------

  const dismissToast = useCallback((id: string) => {
    const timer = toastTimersRef.current.get(id)
    if (timer !== undefined) {
      window.clearTimeout(timer)
      toastTimersRef.current.delete(id)
    }
    setToasts((prev) => prev.filter((item) => item.id !== id))
  }, [])

  const pushToast = useCallback(
    (input: PushToastInput): string => {
      const id =
        input.id ??
        `toast_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`
      const durationMs =
        input.durationMs ?? (input.tone === 'error' ? 5500 : 4000)

      const item: ToastItem = {
        id,
        tone: input.tone,
        title: input.title,
        detail: input.detail,
      }

      setToasts((prev) => {
        const withoutDup = prev.filter((t) => t.id !== id)
        return [...withoutDup, item].slice(-MAX_VISIBLE_TOASTS)
      })

      const existingTimer = toastTimersRef.current.get(id)
      if (existingTimer !== undefined) {
        window.clearTimeout(existingTimer)
      }
      if (durationMs > 0) {
        const timer = window.setTimeout(() => {
          toastTimersRef.current.delete(id)
          setToasts((prev) => prev.filter((t) => t.id !== id))
        }, durationMs)
        toastTimersRef.current.set(id, timer)
      }

      return id
    },
    []
  )

  // -------------------------------------------------------------------------
  // Filters
  // -------------------------------------------------------------------------

  const setFilters = useCallback(
    (
      patch: Partial<ProjectFilters> | ((prev: ProjectFilters) => ProjectFilters)
    ) => {
      setFiltersState((prev) =>
        typeof patch === 'function' ? patch(prev) : { ...prev, ...patch }
      )
    },
    []
  )

  const resetFilters = useCallback(() => {
    setFiltersState(DEFAULT_PROJECT_FILTERS)
  }, [])

  // -------------------------------------------------------------------------
  // Data Loading
  // -------------------------------------------------------------------------

  const refreshAudits = useCallback(
    async (opts?: { silent?: boolean }) => {
      const silent = opts?.silent ?? false
      if (!silent) {
        setLoadingList(true)
        setError(null)
      }
      const fetchOnce = () =>
        Promise.all([
          client.listAudits({ status: 'all', sort: 'updated_desc' }),
          client.listOnlinePhones().catch(() => ({ phones: [] as OnlinePhone[] })),
        ])
      try {
        let result: Awaited<ReturnType<typeof fetchOnce>>
        try {
          result = await fetchOnce()
        } catch (firstErr) {
          const firstMsg = getErrorMessage(firstErr, '')
          if (silent || firstMsg.includes('(401)')) {
            throw firstErr
          }
          await new Promise((r) => window.setTimeout(r, 400))
          result = await fetchOnce()
        }
        const [auditsRes, phonesRes] = result
        setAudits(auditsRes.items)
        setOnlinePhones(phonesRes.phones)
        setError(null)
      } catch (err) {
        const message = getErrorMessage(err, 'Failed to load site audits')
        if (client.mode === 'live') {
          setWsConnected(false)
        }
        if (!silent && !message.includes('(401)')) {
          setError(message)
        }
      } finally {
        if (!silent) {
          setLoadingList(false)
        }
      }
    },
    [client]
  )

  const refreshSelectedAudit = useCallback(
    async (auditIdOverride?: string, opts?: { silent?: boolean }) => {
      const targetId = auditIdOverride ?? selectedAuditIdRef.current
      if (!targetId) {
        setSelectedAudit(null)
        return
      }

      const silent = opts?.silent ?? false
      const seq = ++detailReqSeqRef.current
      if (!silent) {
        setLoadingDetail(true)
      }
      try {
        const detail = await client.getAudit(targetId)
        if (seq !== detailReqSeqRef.current) return
        if (selectedAuditIdRef.current !== targetId) return
        setSelectedAudit(detail)
        setError(null)
        setAudits((prev) => upsertAuditSummary(prev, detailToSummary(detail)))
      } catch (err) {
        if (seq !== detailReqSeqRef.current) return
        if (!silent) {
          const message = getErrorMessage(err, 'Failed to load project details')
          setError(message)
          pushToast({
            tone: 'error',
            title: 'Could not load project',
            detail: message,
          })
        }
      } finally {
        if (!silent && seq === detailReqSeqRef.current) {
          setLoadingDetail(false)
        }
      }
    },
    [client, pushToast]
  )

  const scheduleSelectedDetailSync = useCallback(
    (auditId: string) => {
      if (selectedAuditIdRef.current !== auditId) return
      if (pendingDetailSyncRef.current !== null) {
        window.clearTimeout(pendingDetailSyncRef.current)
      }
      pendingDetailSyncRef.current = window.setTimeout(() => {
        pendingDetailSyncRef.current = null
        if (selectedAuditIdRef.current === auditId) {
          void refreshSelectedAudit(auditId, { silent: true })
        }
      }, 250)
    },
    [refreshSelectedAudit]
  )

  const selectAudit = useCallback((auditId: string | null) => {
    setError(null)
    setSelectedAuditId(auditId)
    if (!auditId) {
      detailReqSeqRef.current += 1
      setSelectedAudit(null)
      setLoadingDetail(false)
      return
    }
    setSelectedAudit((prev) => (prev?.audit_id === auditId ? prev : null))
  }, [])

  // Initial load
  useEffect(() => {
    void refreshAudits()
  }, [refreshAudits])

  // Load detail whenever selectedAuditId changes
  useEffect(() => {
    if (!selectedAuditId) {
      setSelectedAudit(null)
      return
    }
    void refreshSelectedAudit(selectedAuditId)
  }, [selectedAuditId, refreshSelectedAudit])

  // -------------------------------------------------------------------------
  // Real-Time Subscription + Gentle Fallback Refresh
  // -------------------------------------------------------------------------

  const handlePlatformEvent = useCallback(
    (event: PlatformServerEvent) => {
      setWsConnected(true)

      switch (event.type) {
        case 'audit.created': {
          const created = event.payload.audit
          setAudits((prev) => upsertAuditSummary(prev, created))
          break
        }

        case 'audit.state_changed': {
          const { state } = event.payload

          setAudits((prev) =>
            prev.map((item) => {
              if (item.audit_id !== state.audit_id) return item
              return {
                ...item,
                status: state.status,
                checklist_summary: state.checklist_summary,
                session_state: {
                  homeowner_online: state.connection.homeowner_online,
                  agent_state: state.agent.state,
                  current_point_id: state.agent.current_point_id,
                  current_point_title: state.agent.current_point_title,
                  last_activity_at: state.agent.last_turn_at ?? state.updated_at,
                },
                updated_at: state.updated_at,
              }
            })
          )

          setSelectedAudit((prev) => {
            if (!prev || prev.audit_id !== state.audit_id) return prev
            return {
              ...prev,
              status: state.status,
              session: state,
              checklist: {
                ...prev.checklist,
                total_points: state.checklist_summary.total_points,
                completed_points: state.checklist_summary.completed_points,
              },
              updated_at: state.updated_at,
            }
          })

          // Sync any decision / requested_point_ids changes from server
          scheduleSelectedDetailSync(state.audit_id)
          break
        }

        case 'checklist.point_updated': {
          const { audit_id, point_id, point_check, checklist_summary } =
            event.payload

          setAudits((prev) =>
            prev.map((item) =>
              item.audit_id === audit_id
                ? {
                    ...item,
                    checklist_summary,
                    updated_at: event.ts,
                  }
                : item
            )
          )

          setSelectedAudit((prev) => {
            if (!prev || prev.audit_id !== audit_id) return prev
            const hasPointId = prev.checklist.ordered_point_ids.includes(point_id)
            return {
              ...prev,
              checklist: {
                ...prev.checklist,
                total_points: checklist_summary.total_points,
                completed_points: checklist_summary.completed_points,
                ordered_point_ids: hasPointId
                  ? prev.checklist.ordered_point_ids
                  : [...prev.checklist.ordered_point_ids, point_id],
                points: {
                  ...prev.checklist.points,
                  [point_id]: point_check,
                },
              },
              session: {
                ...prev.session,
                checklist_summary,
                updated_at: event.ts,
              },
              updated_at: event.ts,
            }
          })
          break
        }

        case 'audit.message_added': {
          const { audit_id, message } = event.payload

          setAudits((prev) =>
            prev.map((item) =>
              item.audit_id === audit_id
                ? {
                    ...item,
                    session_state: {
                      ...item.session_state,
                      last_activity_at: message.created_at,
                    },
                    updated_at: message.created_at,
                  }
                : item
            )
          )

          setSelectedAudit((prev) => {
            if (!prev || prev.audit_id !== audit_id) return prev
            const exists = prev.messages.some(
              (m) => m.message_id === message.message_id
            )
            if (exists) return prev
            return {
              ...prev,
              messages: [...prev.messages, message],
              updated_at: message.created_at,
            }
          })
          break
        }

        case 'audit.flags_updated': {
          const { audit_id, flags } = event.payload
          const flagsSummary = summarizeFlags(flags)

          setAudits((prev) =>
            prev.map((item) =>
              item.audit_id === audit_id
                ? {
                    ...item,
                    flags_summary: flagsSummary,
                    updated_at: event.ts,
                  }
                : item
            )
          )

          setSelectedAudit((prev) => {
            if (!prev || prev.audit_id !== audit_id) return prev
            return {
              ...prev,
              flags,
              updated_at: event.ts,
            }
          })
          break
        }

        case 'homeowner.presence_changed': {
          const { phone_number, online, last_seen_at } = event.payload
          const normalized = normalizePhoneNumber(phone_number)

          setOnlinePhones((prev) => {
            const without = prev.filter(
              (p) => normalizePhoneNumber(p.phone_number) !== normalized
            )
            if (!online) return without
            const existing = prev.find(
              (p) => normalizePhoneNumber(p.phone_number) === normalized
            )
            return [
              ...without,
              {
                phone_number: normalized,
                display_name: existing?.display_name ?? null,
                connected_at: existing?.connected_at ?? last_seen_at,
              },
            ]
          })

          setAudits((prev) =>
            prev.map((item) => {
              if (normalizePhoneNumber(item.homeowner_phone) !== normalized) {
                return item
              }
              return {
                ...item,
                session_state: {
                  ...item.session_state,
                  homeowner_online: online,
                },
              }
            })
          )

          setSelectedAudit((prev) => {
            if (
              !prev ||
              normalizePhoneNumber(prev.homeowner_phone) !== normalized
            ) {
              return prev
            }
            return {
              ...prev,
              session: {
                ...prev.session,
                connection: {
                  ...prev.session.connection,
                  homeowner_online: online,
                  last_seen_at,
                },
              },
            }
          })
          break
        }
      }
    },
    [scheduleSelectedDetailSync]
  )

  useEffect(() => {
    let unsubscribe: (() => void) | undefined
    try {
      unsubscribe = client.subscribe(handlePlatformEvent)
      setWsConnected(client.mode === 'mock')
    } catch {
      setWsConnected(false)
    }

    return () => {
      setWsConnected(false)
      unsubscribe?.()
    }
  }, [client, handlePlatformEvent])

  // Gentle fallback sync while tab is visible (keeps live state fresh)
  useEffect(() => {
    if (fallbackPollMs <= 0) return
    const interval = window.setInterval(() => {
      if (typeof document !== 'undefined' && document.visibilityState !== 'visible') {
        return
      }
      void refreshAudits({ silent: true })
      if (selectedAuditIdRef.current) {
        void refreshSelectedAudit(selectedAuditIdRef.current, { silent: true })
      }
    }, fallbackPollMs)

    return () => window.clearInterval(interval)
  }, [fallbackPollMs, refreshAudits, refreshSelectedAudit])

  // -------------------------------------------------------------------------
  // Mutation Helpers
  // -------------------------------------------------------------------------

  const applyUpdatedDetail = useCallback(
    (detail: AuditDetail) => {
      setAudits((prev) => upsertAuditSummary(prev, detailToSummary(detail)))
      setSelectedAudit((prev) =>
        prev?.audit_id === detail.audit_id ||
        selectedAuditIdRef.current === detail.audit_id
          ? detail
          : prev
      )
    },
    []
  )

  const runAction = useCallback(async <T,>(fn: () => Promise<T>): Promise<T> => {
    setActionBusyCount((n) => n + 1)
    try {
      return await fn()
    } finally {
      setActionBusyCount((n) => Math.max(0, n - 1))
    }
  }, [])

  const uploadMedia = useCallback(
    async (
      file: File,
      opts?: { role?: AttachmentRole; uploadedBy?: SenderRole }
    ): Promise<MediaUploadResponse> => {
      return client.uploadMedia(file, opts)
    },
    [client]
  )

  const createAudit = useCallback(
    async (req: CreateAuditRequest): Promise<AuditDetail> => {
      return runAction(async () => {
        try {
          const created = await client.createAudit({
            ...req,
            installer_name: req.installer_name ?? operatorName,
          })
          applyUpdatedDetail(created)
          pushToast({
            tone: 'success',
            title:
              req.mode === 'bulk_upload'
                ? 'After-visit upload processed'
                : 'Site audit created',
            detail: created.address,
          })
          void refreshAudits({ silent: true })
          return created
        } catch (err) {
          const message = getErrorMessage(err, 'Failed to create audit')
          pushToast({
            tone: 'error',
            title: 'Could not create audit',
            detail: message,
          })
          throw err
        }
      })
    },
    [applyUpdatedDetail, client, operatorName, pushToast, refreshAudits, runAction]
  )

  const toggleAgentPause = useCallback(
    async (auditId: string, paused: boolean): Promise<AuditDetail> => {
      return runAction(async () => {
        try {
          const updated = await client.updateAudit(auditId, {
            agent_paused: paused,
          })
          applyUpdatedDetail(updated)
          pushToast({
            tone: paused ? 'warning' : 'success',
            title: paused ? 'AI agent paused' : 'AI agent resumed',
            detail: paused
              ? 'You now have manual control of the homeowner thread.'
              : 'Autonomous homeowner follow-up is active again.',
          })
          return updated
        } catch (err) {
          const message = getErrorMessage(err, 'Failed to update agent state')
          pushToast({
            tone: 'error',
            title: 'Agent toggle failed',
            detail: message,
          })
          throw err
        }
      })
    },
    [applyUpdatedDetail, client, pushToast, runAction]
  )

  const updateInstallerNote = useCallback(
    async (auditId: string, note: string | null): Promise<AuditDetail> => {
      return runAction(async () => {
        try {
          const updated = await client.updateAudit(auditId, {
            installer_note: note,
          })
          applyUpdatedDetail(updated)
          pushToast({
            tone: 'success',
            title: 'Installer note saved',
          })
          return updated
        } catch (err) {
          const message = getErrorMessage(err, 'Failed to save installer note')
          pushToast({
            tone: 'error',
            title: 'Could not save note',
            detail: message,
          })
          throw err
        }
      })
    },
    [applyUpdatedDetail, client, pushToast, runAction]
  )

  const patchItem = useCallback(
    async (
      auditId: string,
      itemId: string,
      req: PatchItemRequest
    ): Promise<AuditDetail> => {
      return runAction(async () => {
        try {
          const updated = await client.patchItem(auditId, itemId, req)
          applyUpdatedDetail(updated)
          pushToast({
            tone: 'success',
            title: 'Checklist item updated',
            detail: req.display_value || undefined,
          })
          return updated
        } catch (err) {
          const message = getErrorMessage(err, 'Failed to update checklist item')
          pushToast({
            tone: 'error',
            title: 'Item override failed',
            detail: message,
          })
          throw err
        }
      })
    },
    [applyUpdatedDetail, client, pushToast, runAction]
  )

  const dismissFlag = useCallback(
    async (auditId: string, flagId: string): Promise<AuditDetail> => {
      return runAction(async () => {
        try {
          const updated = await client.dismissFlag(auditId, flagId)
          applyUpdatedDetail(updated)
          pushToast({
            tone: 'success',
            title: 'Flag dismissed',
            detail: 'Linked checklist items marked as complete.',
          })
          void refreshAudits({ silent: true })
          return updated
        } catch (err) {
          const message = getErrorMessage(err, 'Failed to dismiss flag')
          pushToast({
            tone: 'error',
            title: 'Dismiss flag failed',
            detail: message,
          })
          throw err
        }
      })
    },
    [applyUpdatedDetail, client, pushToast, refreshAudits, runAction]
  )

  const uploadItemPhoto = useCallback(
    async (
      auditId: string,
      itemId: string,
      file: File,
      note?: string | null
    ): Promise<AuditDetail> => {
      return runAction(async () => {
        try {
          const uploaded = await client.uploadMedia(file, {
            role: 'homeowner_photo',
            uploadedBy: 'installer',
          })
          const updated = await client.uploadItemPhoto(auditId, itemId, {
            media_id: uploaded.media_id,
            note: note ?? null,
          })
          applyUpdatedDetail(updated)
          void refreshAudits({ silent: true })

          let updatedItemStatus: string | null = null
          let updatedItemNote: string | null = null
          for (const pt of Object.values(updated.checklist.points)) {
            const found = pt.items[itemId]
            if (found) {
              updatedItemStatus = found.status
              updatedItemNote = found.note ?? null
              break
            }
          }

          if (updatedItemStatus === 'complete') {
            pushToast({
              tone: 'success',
              title: 'Correction photo verified',
              detail: file.name,
            })
          } else {
            pushToast({
              tone: 'warning',
              title: 'Photo uploaded — retake recommended',
              detail: updatedItemNote ?? 'Photo quality check flagged an issue.',
            })
          }
          return updated
        } catch (err) {
          const message = getErrorMessage(err, 'Failed to upload correction photo')
          pushToast({
            tone: 'error',
            title: 'Photo upload failed',
            detail: message,
          })
          throw err
        }
      })
    },
    [applyUpdatedDetail, client, pushToast, refreshAudits, runAction]
  )

  const requestMore = useCallback(
    async (
      auditId: string,
      pointIds: string[],
      note?: string,
      by?: string
    ): Promise<AuditDetail> => {
      return runAction(async () => {
        try {
          const updated = await client.requestMore(auditId, {
            by: by ?? operatorName,
            point_ids: pointIds,
            note: note ?? null,
          })
          applyUpdatedDetail(updated)
          pushToast({
            tone: 'info',
            title: 'Follow-up requested',
            detail: `Sent homeowner request for ${pointIds.length} checklist point${pointIds.length === 1 ? '' : 's'}.`,
          })
          void refreshAudits({ silent: true })
          return updated
        } catch (err) {
          const message = getErrorMessage(
            err,
            'Failed to request more information'
          )
          pushToast({
            tone: 'error',
            title: 'Request more failed',
            detail: message,
          })
          throw err
        }
      })
    },
    [applyUpdatedDetail, client, operatorName, pushToast, refreshAudits, runAction]
  )

  const sendMessage = useCallback(
    async (
      auditId: string,
      text: string,
      by?: string
    ): Promise<ChatMessage> => {
      return runAction(async () => {
        try {
          const msg = await client.sendMessage(auditId, {
            by: by ?? operatorName,
            text,
          })
          setSelectedAudit((prev) => {
            if (!prev || prev.audit_id !== auditId) return prev
            if (prev.messages.some((m) => m.message_id === msg.message_id)) {
              return prev
            }
            return {
              ...prev,
              messages: [...prev.messages, msg],
              updated_at: msg.created_at,
            }
          })
          pushToast({
            tone: 'success',
            title: 'Message sent to homeowner',
          })
          return msg
        } catch (err) {
          const message = getErrorMessage(err, 'Failed to send message')
          pushToast({
            tone: 'error',
            title: 'Message failed',
            detail: message,
          })
          throw err
        }
      })
    },
    [client, operatorName, pushToast, runAction]
  )

  const nudgeHomeowner = useCallback(
    async (
      auditId: string,
      customText?: string,
      by?: string
    ): Promise<void> => {
      return runAction(async () => {
        try {
          await client.nudgeHomeowner(auditId, {
            by: by ?? operatorName,
            custom_text: customText ?? null,
          })
          pushToast({
            tone: 'success',
            title: 'Homeowner nudged',
            detail: customText
              ? 'Custom reminder sent to homeowner.'
              : 'Reminder sent to complete remaining audit items.',
          })
          if (selectedAuditIdRef.current === auditId) {
            void refreshSelectedAudit(auditId, { silent: true })
          }
        } catch (err) {
          const message = getErrorMessage(err, 'Failed to nudge homeowner')
          pushToast({
            tone: 'error',
            title: 'Nudge failed',
            detail: message,
          })
          throw err
        }
      })
    },
    [client, operatorName, pushToast, refreshSelectedAudit, runAction]
  )

  const submitDecision = useCallback(
    async (
      auditId: string,
      choice: DecisionRequest['choice'],
      note?: string,
      by?: string
    ): Promise<AuditDetail> => {
      return runAction(async () => {
        try {
          const updated = await client.submitDecision(auditId, {
            by: by ?? operatorName,
            choice,
            note: note ?? null,
          })
          applyUpdatedDetail(updated)
          const labels: Record<DecisionRequest['choice'], string> = {
            approve: 'Project approved for install',
            call: 'Homeowner call scheduled',
            visit: 'On-site visit requested',
          }
          pushToast({
            tone: choice === 'approve' ? 'success' : 'info',
            title: labels[choice],
            detail:
              choice === 'call'
                ? `${updated.address} · Homeowner notified of tomorrow's 9:00 AM–12:00 PM call.`
                : updated.address,
          })
          void refreshAudits({ silent: true })
          return updated
        } catch (err) {
          const message = getErrorMessage(err, 'Failed to submit decision')
          pushToast({
            tone: 'error',
            title: 'Decision failed',
            detail: message,
          })
          throw err
        }
      })
    },
    [applyUpdatedDetail, client, operatorName, pushToast, refreshAudits, runAction]
  )

  const revertDecision = useCallback(
    async (auditId: string): Promise<AuditDetail> => {
      return runAction(async () => {
        try {
          const updated = await client.revertDecision(auditId)
          applyUpdatedDetail(updated)
          pushToast({
            tone: 'info',
            title: 'Decision reverted',
            detail: `${updated.address} returned to review.`,
          })
          void refreshAudits({ silent: true })
          return updated
        } catch (err) {
          const message = getErrorMessage(err, 'Failed to revert decision')
          pushToast({
            tone: 'error',
            title: 'Revert failed',
            detail: message,
          })
          throw err
        }
      })
    },
    [applyUpdatedDetail, client, pushToast, refreshAudits, runAction]
  )

  const fetchAuditExport = useCallback(
    async (auditId: string): Promise<AuditExportPayload> => {
      return client.exportAudit(auditId)
    },
    [client]
  )

  const listExportApiKeys = useCallback(async (): Promise<ServiceApiKeyListResponse> => {
    return client.listExportApiKeys()
  }, [client])

  const createExportApiKey = useCallback(
    async (serviceName: string): Promise<CreateServiceApiKeyResponse> => {
      const created = await client.createExportApiKey(serviceName)
      pushToast({
        tone: 'success',
        title: `Service API key created`,
        detail: `${created.key.service_name} (${created.key.key_prefix}…)`,
      })
      return created
    },
    [client, pushToast]
  )

  const rotateExportApiKey = useCallback(
    async (keyId: string): Promise<CreateServiceApiKeyResponse> => {
      const rotated = await client.rotateExportApiKey(keyId)
      pushToast({
        tone: 'success',
        title: 'Service API key rotated',
        detail: `${rotated.key.service_name} (${rotated.key.key_prefix}…)`,
      })
      return rotated
    },
    [client, pushToast]
  )

  const revokeExportApiKey = useCallback(
    async (keyId: string): Promise<{ ok: true; key_id: string }> => {
      const res = await client.revokeExportApiKey(keyId)
      pushToast({
        tone: 'info',
        title: 'Service API key revoked',
        detail: keyId,
      })
      return res
    },
    [client, pushToast]
  )

  const exportAuditJson = useCallback(
    async (audit: AuditDetail): Promise<AuditExportPayload> => {
      let payload: AuditExportPayload
      try {
        payload = await client.exportAudit(audit.audit_id)
      } catch {
        // Fallback to complete client-side export bundle if backend export endpoint is unreachable
        payload = buildCompleteAuditExport(audit)
      }
      const filename = buildAuditExportFilename(audit)
      downloadJsonFile(payload, filename)
      pushToast({
        tone: 'success',
        title: 'Complete audit JSON exported',
        detail: filename,
      })
      return payload
    },
    [client, pushToast]
  )

  // -------------------------------------------------------------------------
  // Derived Analytics & Filtered List
  // -------------------------------------------------------------------------

  const filteredAudits = useMemo(
    () => filterAndSortAudits(audits, filters),
    [audits, filters]
  )

  const metrics = useMemo(
    () => computeDashboardMetrics(audits, onlinePhones),
    [audits, onlinePhones]
  )

  const priorityAlerts = useMemo(() => buildPriorityAlerts(audits), [audits])

  return {
    audits,
    filteredAudits,
    metrics,
    priorityAlerts,
    loadingList,
    error,
    selectedAuditId,
    selectedAudit,
    loadingDetail,
    actionBusy: actionBusyCount > 0,
    onlinePhones,
    wsConnected,
    apiMode: client.mode,

    filters,
    setFilters,
    resetFilters,

    toasts,
    pushToast,
    dismissToast,

    selectAudit,
    refreshAudits,
    refreshSelectedAudit,

    createAudit,
    uploadMedia,
    toggleAgentPause,
    updateInstallerNote,
    patchItem,
    dismissFlag,
    uploadItemPhoto,
    requestMore,
    sendMessage,
    nudgeHomeowner,
    submitDecision,
    revertDecision,
    fetchAuditExport,
    exportAuditJson,
    listExportApiKeys,
    createExportApiKey,
    rotateExportApiKey,
    revokeExportApiKey,
  }
}
