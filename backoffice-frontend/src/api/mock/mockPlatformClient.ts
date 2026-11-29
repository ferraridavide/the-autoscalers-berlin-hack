/**
 * Mock implementation of PlatformClient (Interface 2: Auditor / Installer Platform).
 * Works completely offline against mockStore and syncs live with MockMessagingClient across tabs.
 */

import type {
  AttachmentRole,
  AuditDetail,
  AuditExportPayload,
  AuditListQuery,
  AuditListResponse,
  AuditSessionState,
  ChatAttachment,
  ChatMessage,
  CreateAuditRequest,
  CreateServiceApiKeyResponse,
  DecisionRequest,
  MediaUploadResponse,
  NudgeRequest,
  OnlinePhonesResponse,
  PatchItemRequest,
  PlatformClient,
  PlatformEventHandler,
  PlatformServerEvent,
  RequestMoreRequest,
  SenderRole,
  SendInstallerMessageRequest,
  ServiceApiKeyInfo,
  ServiceApiKeyListResponse,
  UpdateAuditRequest,
  UploadItemPhotoRequest,
} from '../contracts'
import { normalizePhoneNumber } from '../contracts'
import {
  MOCK_REF_METER_CABINET_SVG,
  computeChecklistSummary,
  mockStore,
  toAuditSummary,
  toThreadSummary,
} from './mockStore'
import { buildCompleteAuditExport } from '../../office/contextJson'

const OPEN_STATUSES = new Set(['pending_contact', 'in_progress', 'submitted', 'more_requested'])
const CLOSED_STATUSES = new Set(['approved', 'call', 'visit'])

function makeEventId(): string {
  return `evt_${Math.random().toString(36).slice(2, 10)}`
}

export class MockPlatformClient implements PlatformClient {
  readonly mode = 'mock' as const

  async listAudits(query: AuditListQuery = {}): Promise<AuditListResponse> {
    const all = Object.values(mockStore.getSnapshot().audits).map(toAuditSummary)
    const counts: Record<string, number> = {}
    for (const item of all) {
      counts[item.status] = (counts[item.status] ?? 0) + 1
    }

    const statusFilter = query.status ?? 'open'
    let filtered = all.filter((item) => {
      if (statusFilter === 'all') return true
      if (statusFilter === 'open') return OPEN_STATUSES.has(item.status)
      if (statusFilter === 'closed') return CLOSED_STATUSES.has(item.status)
      return item.status === statusFilter
    })

    const search = query.search?.trim().toLowerCase()
    if (search) {
      filtered = filtered.filter(
        (item) =>
          item.address.toLowerCase().includes(search) ||
          (item.homeowner_name ?? '').toLowerCase().includes(search) ||
          item.homeowner_phone.toLowerCase().includes(search)
      )
    }

    filtered.sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at))

    return { items: filtered, total: filtered.length, counts_by_status: counts }
  }

  async uploadMedia(
    file: File,
    _opts?: { role?: AttachmentRole; uploadedBy?: SenderRole }
  ): Promise<MediaUploadResponse> {
    const mediaId = `med_${Math.random().toString(36).slice(2, 10)}`
    const url = URL.createObjectURL(file)
    const isAudio = file.type.startsWith('audio/')
    const isImage = file.type.startsWith('image/')
    return {
      media_id: mediaId,
      kind: isAudio ? 'audio' : isImage ? 'image' : 'document',
      mime_type: file.type || 'application/octet-stream',
      url,
      thumbnail_url: isImage ? url : null,
      size_bytes: file.size,
      sha256: `mock_${mediaId}`,
    }
  }

  async createAudit(req: CreateAuditRequest): Promise<AuditDetail> {
    const now = new Date().toISOString()
    const normalizedPhone = normalizePhoneNumber(req.homeowner_phone)
    const idSuffix = Math.random().toString(36).slice(2, 8)
    const auditId = `aud_${idSuffix}`
    const threadId = `thr_${idSuffix}`
    const snapshot = mockStore.getSnapshot()
    const isOnline = Boolean(snapshot.onlinePhones[normalizedPhone])

    const openingMsg: ChatMessage = {
      message_id: `msg_init_${idSuffix}`,
      thread_id: threadId,
      audit_id: auditId,
      sender: { role: 'agent', name: 'Reonic Site Assistant' },
      text: `Hi ${req.homeowner_name || 'there'}! ${req.installer_name || 'Your installer'} started a remote site check for ${req.address}. Please open the door of your meter cabinet (don't touch anything inside) and send a clear photo like the example below.`,
      attachments: [
        {
          media_id: 'med_ref_meter_cabinet',
          kind: 'image',
          url: MOCK_REF_METER_CABINET_SVG,
          thumbnail_url: MOCK_REF_METER_CABINET_SVG,
          mime_type: 'image/svg+xml',
          caption: 'Example: well-lit open meter cabinet',
          role: 'reference_example',
        },
      ],
      point_id: 'pv_meter_cabinet',
      delivery_status: isOnline ? 'delivered' : 'sent',
      quick_replies: [{ id: 'qr_skip', label: "I can't find it", value: 'skip' }],
      created_at: now,
    }

    const detail: AuditDetail = {
      audit_id: auditId,
      thread_id: threadId,
      address: req.address,
      homeowner_name: req.homeowner_name ?? null,
      homeowner_phone: normalizedPhone,
      mode: req.mode ?? 'homeowner',
      status: isOnline ? 'in_progress' : 'pending_contact',
      installer_note: req.initial_note ?? null,
      requested_point_ids: [],
      session: {
        audit_id: auditId,
        thread_id: threadId,
        version: 1,
        status: isOnline ? 'in_progress' : 'pending_contact',
        connection: {
          homeowner_phone: normalizedPhone,
          homeowner_online: isOnline,
          last_seen_at: isOnline ? now : null,
          unread_by_homeowner_count: 1,
        },
        agent: {
          state: isOnline ? 'awaiting_homeowner' : 'queued',
          status_detail: isOnline
            ? 'Opening prompt delivered — waiting for meter cabinet photo.'
            : 'Queued — waiting for homeowner to open messaging app.',
          current_point_id: 'pv_meter_cabinet',
          current_point_title: 'Meter cabinet',
          step_index: 1,
          total_steps: 3,
          attempts_on_current_point: 0,
          last_turn_at: now,
          last_error: null,
        },
        checklist_summary: {
          total_points: 3,
          completed_points: 0,
          needs_more_points: 1,
          conflict_points: 0,
          skipped_points: 0,
          installer_todo_items: 0,
          pending_retakes: 0,
        },
        updated_at: now,
      },
      checklist: {
        template_id: req.checklist_template_id ?? 'reonic_pv_hp_v1',
        total_points: 3,
        completed_points: 0,
        ordered_point_ids: ['pv_meter_cabinet', 'pv_roof_surfaces', 'hp_hot_water'],
        points: {},
      },
      flags: [],
      decision: null,
      messages: [openingMsg],
      created_at: now,
      updated_at: now,
    }

    mockStore.mutate((draft) => {
      draft.audits[auditId] = detail
    })

    const thread = toThreadSummary(detail)
    mockStore.emitMessagingEvent(normalizedPhone, {
      id: makeEventId(),
      type: 'notification.incoming_audit',
      ts: now,
      payload: {
        thread,
        title: 'New Site Check Request',
        body: `Your installer started a site check for ${req.address}.`,
      },
    })
    mockStore.emitMessagingEvent(normalizedPhone, {
      id: makeEventId(),
      type: 'message.received',
      ts: now,
      payload: { message: openingMsg },
    })
    mockStore.emitPlatformEvent({
      id: makeEventId(),
      type: 'audit.created',
      ts: now,
      payload: { audit: toAuditSummary(detail) },
    })

    return structuredClone(detail)
  }

  async listOnlinePhones(): Promise<OnlinePhonesResponse> {
    return { phones: Object.values(mockStore.getSnapshot().onlinePhones) }
  }

  async getAudit(auditId: string): Promise<AuditDetail> {
    const audit = mockStore.getSnapshot().audits[auditId]
    if (!audit) throw new Error(`Audit not found: ${auditId}`)
    return structuredClone(audit)
  }

  private mockServiceKeys = new Map<string, ServiceApiKeyInfo>()

  async exportAudit(auditId: string): Promise<AuditExportPayload> {
    const audit = await this.getAudit(auditId)
    return buildCompleteAuditExport(audit)
  }

  async listExportApiKeys(): Promise<ServiceApiKeyListResponse> {
    return {
      keys: Array.from(this.mockServiceKeys.values()).filter((k) => !k.revoked_at),
      endpoint_template: '/api/v1/public/audits/{audit_id}/export',
      header_name: 'X-API-Key',
    }
  }

  async createExportApiKey(serviceName: string): Promise<CreateServiceApiKeyResponse> {
    const clean = serviceName.trim()
    if (!clean) throw new Error('Service name is required')
    const keyId = `skey_mock_${Math.random().toString(36).slice(2, 10)}`
    const rawKey = `rsc_svc_mock_${Math.random().toString(36).slice(2, 14)}${Date.now().toString(36)}`
    const info: ServiceApiKeyInfo = {
      key_id: keyId,
      service_name: clean,
      key_prefix: rawKey.slice(0, 16),
      created_at: new Date().toISOString(),
      last_used_at: null,
      access_count: 0,
      revoked_at: null,
    }
    this.mockServiceKeys.set(keyId, info)
    return {
      key: info,
      api_key: rawKey,
      header_name: 'X-API-Key',
      endpoint_template: '/api/v1/public/audits/{audit_id}/export',
    }
  }

  async rotateExportApiKey(keyId: string): Promise<CreateServiceApiKeyResponse> {
    const existing = this.mockServiceKeys.get(keyId)
    if (!existing) throw new Error(`Service API key not found: ${keyId}`)
    const rawKey = `rsc_svc_mock_${Math.random().toString(36).slice(2, 14)}${Date.now().toString(36)}`
    const updated: ServiceApiKeyInfo = {
      ...existing,
      key_prefix: rawKey.slice(0, 16),
      last_used_at: null,
      access_count: 0,
    }
    this.mockServiceKeys.set(keyId, updated)
    return {
      key: updated,
      api_key: rawKey,
      header_name: 'X-API-Key',
      endpoint_template: '/api/v1/public/audits/{audit_id}/export',
    }
  }

  async revokeExportApiKey(keyId: string): Promise<{ ok: true; key_id: string }> {
    this.mockServiceKeys.delete(keyId)
    return { ok: true, key_id: keyId }
  }

  async getAuditState(auditId: string): Promise<AuditSessionState> {
    const audit = mockStore.getSnapshot().audits[auditId]
    if (!audit) throw new Error(`Audit not found: ${auditId}`)
    return structuredClone(audit.session)
  }

  async updateAudit(auditId: string, req: UpdateAuditRequest): Promise<AuditDetail> {
    const now = new Date().toISOString()
    mockStore.mutate((draft) => {
      const a = draft.audits[auditId]
      if (!a) throw new Error(`Audit not found: ${auditId}`)
      if (req.installer_note !== undefined) a.installer_note = req.installer_note
      if (req.agent_paused === true) {
        a.session.agent.state = 'paused'
        a.session.agent.status_detail = 'Paused by auditor.'
      } else if (req.agent_paused === false && a.session.agent.state === 'paused') {
        a.session.agent.state = 'awaiting_homeowner'
        a.session.agent.status_detail = 'Resumed by auditor.'
      }
      a.session.version += 1
      a.updated_at = now
      a.session.updated_at = now
    })
    const updated = await this.getAudit(auditId)
    mockStore.emitPlatformEvent({
      id: makeEventId(),
      type: 'audit.state_changed',
      ts: now,
      payload: { state: updated.session },
    })
    return updated
  }

  async patchItem(auditId: string, itemId: string, req: PatchItemRequest): Promise<AuditDetail> {
    const now = new Date().toISOString()
    mockStore.mutate((draft) => {
      const a = draft.audits[auditId]
      if (!a) throw new Error(`Audit not found: ${auditId}`)
      for (const point of Object.values(a.checklist.points)) {
        const item = point.items[itemId]
        if (item) {
          item.value = req.value
          item.display_value = req.display_value ?? String(req.value ?? '')
          item.status = req.status
          item.source = 'installer'
          if (req.note !== undefined) item.note = req.note
          const allComplete = Object.values(point.items).every((it) => it.status === 'complete')
          if (allComplete) point.verdict = 'complete'
        }
      }
      a.session.checklist_summary = computeChecklistSummary(
        a.checklist.points,
        a.checklist.total_points
      )
      a.checklist.completed_points = a.session.checklist_summary.completed_points
      a.session.version += 1
      a.updated_at = now
      a.session.updated_at = now
    })
    return this.getAudit(auditId)
  }

  async dismissFlag(auditId: string, flagId: string): Promise<AuditDetail> {
    const now = new Date().toISOString()
    mockStore.mutate((draft) => {
      const a = draft.audits[auditId]
      if (!a) throw new Error(`Audit not found: ${auditId}`)
      const target = a.flags.find((f) => f.flag_id === flagId)
      if (!target) throw new Error(`Flag not found: ${flagId}`)
      a.flags = a.flags.filter((f) => f.flag_id !== flagId)
      const flaggedItemIds = new Set(target.item_ids)
      for (const point of Object.values(a.checklist.points)) {
        let touched = false
        for (const [itemId, item] of Object.entries(point.items)) {
          if (flaggedItemIds.has(itemId)) {
            item.status = 'complete'
            item.source = 'installer'
            touched = true
          }
        }
        if (
          touched &&
          Object.values(point.items).every((it) =>
            ['complete', 'not_applicable', 'hidden'].includes(it.status)
          )
        ) {
          point.verdict = 'complete'
          point.retake = []
          point.conflicts = []
          point.missing = []
        }
      }
      a.session.checklist_summary = computeChecklistSummary(
        a.checklist.points,
        a.checklist.total_points
      )
      a.checklist.completed_points = a.session.checklist_summary.completed_points
      a.session.version += 1
      a.updated_at = now
      a.session.updated_at = now
    })
    return this.getAudit(auditId)
  }

  async uploadItemPhoto(
    auditId: string,
    itemId: string,
    req: UploadItemPhotoRequest
  ): Promise<AuditDetail> {
    const now = new Date().toISOString()
    const fileLabel = `${req.media_id}.jpg`
    mockStore.mutate((draft) => {
      const a = draft.audits[auditId]
      if (!a) throw new Error(`Audit not found: ${auditId}`)
      for (const point of Object.values(a.checklist.points)) {
        const item = point.items[itemId]
        if (item) {
          const existing = Array.isArray(item.value)
            ? item.value.filter((v): v is string => typeof v === 'string')
            : []
          const nextFiles = existing.includes(fileLabel) ? existing : [...existing, fileLabel]
          item.value = Array.isArray(item.value) ? nextFiles : fileLabel
          item.display_value = Array.isArray(item.value)
            ? nextFiles.join(', ')
            : `Verified via photo (${fileLabel})`
          item.status = 'complete'
          item.source = 'installer'
          item.note = req.note ?? null
          item.evidence = [
            ...item.evidence,
            { type: 'photo', file: fileLabel, quote: 'On-site correction photo' },
          ]
          const allDone = Object.values(point.items).every((it) =>
            ['complete', 'not_applicable', 'hidden'].includes(it.status)
          )
          if (allDone) {
            point.verdict = 'complete'
            point.missing = []
            point.retake = []
          }
        }
      }
      a.session.checklist_summary = computeChecklistSummary(
        a.checklist.points,
        a.checklist.total_points
      )
      a.checklist.completed_points = a.session.checklist_summary.completed_points
      a.session.version += 1
      a.updated_at = now
      a.session.updated_at = now
    })
    return this.getAudit(auditId)
  }

  async requestMore(auditId: string, req: RequestMoreRequest): Promise<AuditDetail> {
    const now = new Date().toISOString()
    const msgId = `msg_more_${Math.random().toString(36).slice(2, 10)}`
    let phone = ''
    let followupMsg: ChatMessage | null = null

    mockStore.mutate((draft) => {
      const a = draft.audits[auditId]
      if (!a) throw new Error(`Audit not found: ${auditId}`)
      phone = a.homeowner_phone
      a.status = 'more_requested'
      a.requested_point_ids = req.point_ids
      a.installer_note = req.note ?? a.installer_note
      a.session.status = 'more_requested'
      a.session.agent.state = 'awaiting_followup'
      a.session.agent.current_point_id = req.point_ids[0] ?? null
      a.session.agent.status_detail = `Installer requested follow-up on ${req.point_ids.join(', ')}.`
      a.session.connection.unread_by_homeowner_count += 1
      a.session.version += 1

      followupMsg = {
        message_id: msgId,
        thread_id: a.thread_id,
        audit_id: a.audit_id,
        sender: { role: 'agent', name: 'Reonic Site Assistant' },
        text: `${req.by} asked for one quick follow-up (${req.point_ids.join(', ')})${
          req.note ? `: ${req.note}` : '.'
        }`,
        attachments: [],
        point_id: req.point_ids[0] ?? null,
        delivery_status: 'delivered',
        created_at: now,
      }
      a.messages.push(followupMsg)
      a.updated_at = now
      a.session.updated_at = now
    })

    if (phone && followupMsg) {
      mockStore.emitMessagingEvent(phone, {
        id: makeEventId(),
        type: 'message.received',
        ts: now,
        payload: { message: followupMsg },
      })
    }
    const updated = await this.getAudit(auditId)
    mockStore.emitPlatformEvent({
      id: makeEventId(),
      type: 'audit.state_changed',
      ts: now,
      payload: { state: updated.session },
    })
    return updated
  }

  async sendMessage(auditId: string, req: SendInstallerMessageRequest): Promise<ChatMessage> {
    const now = new Date().toISOString()
    const snapshot = mockStore.getSnapshot()
    const audit = snapshot.audits[auditId]
    if (!audit) throw new Error(`Audit not found: ${auditId}`)

    const attachments: ChatAttachment[] = (req.attachments ?? []).map((ref) => {
      const m = snapshot.media[ref.media_id]
      return {
        media_id: ref.media_id,
        kind: m?.kind ?? 'image',
        url: m?.url ?? MOCK_REF_METER_CABINET_SVG,
        thumbnail_url: m?.thumbnail_url ?? m?.url ?? MOCK_REF_METER_CABINET_SVG,
        mime_type: m?.mime_type ?? 'image/jpeg',
        caption: ref.caption ?? null,
        role: 'reference_example',
      }
    })

    const msg: ChatMessage = {
      message_id: `msg_inst_${Math.random().toString(36).slice(2, 10)}`,
      thread_id: audit.thread_id,
      audit_id: audit.audit_id,
      sender: { role: 'installer', name: req.by },
      text: req.text ?? null,
      attachments,
      delivery_status: 'delivered',
      created_at: now,
    }

    mockStore.mutate((draft) => {
      const a = draft.audits[auditId]
      if (!a) return
      a.messages.push(msg)
      a.session.connection.unread_by_homeowner_count += 1
      a.session.version += 1
      a.updated_at = now
      a.session.updated_at = now
    })

    mockStore.emitMessagingEvent(audit.homeowner_phone, {
      id: makeEventId(),
      type: 'message.received',
      ts: now,
      payload: { message: msg },
    })
    mockStore.emitPlatformEvent({
      id: makeEventId(),
      type: 'audit.message_added',
      ts: now,
      payload: { audit_id: auditId, message: msg },
    })
    return msg
  }

  async nudgeHomeowner(auditId: string, req: NudgeRequest): Promise<{ ok: true }> {
    await this.sendMessage(auditId, {
      by: req.by,
      text:
        req.custom_text ||
        'Friendly reminder: could you finish the remaining site check items when you have a moment? Thank you!',
    })
    return { ok: true }
  }

  async submitDecision(auditId: string, req: DecisionRequest): Promise<AuditDetail> {
    if (req.choice === 'call') {
      const current = await this.getAudit(auditId)
      const greeting = current.homeowner_name?.trim()
        ? `Hello ${current.homeowner_name.trim()},`
        : 'Hello,'
      await this.sendMessage(auditId, {
        by: req.by,
        text: `${greeting} thank you for your pre-installation submission. One of our engineers will be calling you tomorrow between 9:00 AM and 12:00 PM to clarify a few remaining details regarding your installation. Please keep your phone nearby during this window so we can finalize your assessment smoothly.`,
      })
    }
    const now = new Date().toISOString()
    const mappedStatus = req.choice === 'approve' ? 'approved' : req.choice
    mockStore.mutate((draft) => {
      const a = draft.audits[auditId]
      if (!a) throw new Error(`Audit not found: ${auditId}`)
      a.status = mappedStatus
      a.session.status = mappedStatus
      a.session.agent.state = 'completed'
      a.session.agent.status_detail = `Decision recorded: ${req.choice} by ${req.by}.`
      a.decision = { by: req.by, at: now, choice: req.choice, note: req.note ?? null }
      a.session.version += 1
      a.updated_at = now
      a.session.updated_at = now
    })
    const updated = await this.getAudit(auditId)
    mockStore.emitPlatformEvent({
      id: makeEventId(),
      type: 'audit.state_changed',
      ts: now,
      payload: { state: updated.session },
    })
    return updated
  }

  async revertDecision(auditId: string): Promise<AuditDetail> {
    const now = new Date().toISOString()
    mockStore.mutate((draft) => {
      const a = draft.audits[auditId]
      if (!a) throw new Error(`Audit not found: ${auditId}`)
      const isComplete =
        a.checklist.total_points > 0 && a.checklist.completed_points >= a.checklist.total_points
      const restoredStatus = isComplete ? 'submitted' : 'in_progress'
      a.status = restoredStatus
      a.session.status = restoredStatus
      a.session.agent.state = isComplete ? 'completed' : 'awaiting_homeowner'
      a.session.agent.status_detail = 'Approval reverted by planner.'
      a.decision = null
      a.session.version += 1
      a.updated_at = now
      a.session.updated_at = now
    })
    const updated = await this.getAudit(auditId)
    mockStore.emitPlatformEvent({
      id: makeEventId(),
      type: 'audit.state_changed',
      ts: now,
      payload: { state: updated.session },
    })
    return updated
  }

  subscribe(handler: PlatformEventHandler, auditId?: string): () => void {
    return mockStore.onPlatformEvent((rawEvent) => {
      const event = rawEvent as PlatformServerEvent
      if (!auditId) {
        handler(event)
        return
      }
      const p = event.payload as Record<string, unknown>
      const eventAuditId =
        (p.audit_id as string | undefined) ??
        ((p.audit as { audit_id?: string } | undefined)?.audit_id) ??
        ((p.state as { audit_id?: string } | undefined)?.audit_id)
      if (!eventAuditId || eventAuditId === auditId) {
        handler(event)
      }
    })
  }
}
