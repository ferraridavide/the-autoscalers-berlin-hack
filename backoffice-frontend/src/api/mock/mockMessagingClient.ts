/**
 * Mock implementation of MessagingClient (Interface 1: Homeowner WhatsApp stand-in).
 * Works completely offline in-browser AND syncs live with MockPlatformClient across tabs.
 */

import type {
  AuditDetail,
  ChatAttachment,
  ChatMessage,
  MediaUploadResponse,
  MessageListResponse,
  MessagingClient,
  MessagingEventHandler,
  MessagingServerEvent,
  RegisterMessagingResponse,
  SendMessagePayload,
  ThreadSummary,
} from '../contracts'
import { normalizePhoneNumber } from '../contracts'
import {
  MOCK_REF_METER_CABINET_SVG,
  MOCK_REF_ROOF_SVG,
  mockStore,
  toAuditSummary,
  toThreadSummary,
} from './mockStore'

function makeEventId(): string {
  return `evt_${Math.random().toString(36).slice(2, 10)}`
}

function fileToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error ?? new Error('Failed to read image file'))
    reader.readAsDataURL(file)
  })
}

export class MockMessagingClient implements MessagingClient {
  readonly mode = 'mock' as const

  private handlers = new Set<MessagingEventHandler>()
  private currentPhone: string | null = null
  private currentName = 'Homeowner'
  private unsubBus: (() => void) | null = null
  private timers: number[] = []
  private photoCountByThread = new Map<string, number>()

  private emitLocal(event: MessagingServerEvent): void {
    for (const h of this.handlers) h(event)
  }

  async register(phoneNumber: string, displayName?: string): Promise<RegisterMessagingResponse> {
    const normalized = normalizePhoneNumber(phoneNumber)
    this.currentPhone = normalized
    this.currentName = displayName?.trim() || `Homeowner ${normalized.slice(-4)}`

    const now = new Date().toISOString()
    mockStore.mutate((draft) => {
      draft.onlinePhones[normalized] = {
        phone_number: normalized,
        display_name: this.currentName,
        connected_at: now,
      }
      for (const audit of Object.values(draft.audits)) {
        if (audit.homeowner_phone === normalized) {
          audit.session.connection.homeowner_online = true
          audit.session.connection.last_seen_at = now
        }
      }
    })

    const threads = this.getThreadsForPhone(normalized)
    return {
      homeowner_id: `ho_${normalized.replace(/[^0-9]/g, '').slice(-6) || 'demo'}`,
      phone_number: normalized,
      display_name: this.currentName,
      session_token: `mock_tok_${normalized.replace(/[^0-9]/g, '') || 'demo'}`,
      ws_url: `/ws/messaging?phone=${encodeURIComponent(normalized)}`,
      threads,
    }
  }

  connect(phoneNumber: string, _sessionToken: string): void {
    const normalized = normalizePhoneNumber(phoneNumber)
    this.disconnect()
    this.currentPhone = normalized
    const now = new Date().toISOString()

    mockStore.mutate((draft) => {
      draft.onlinePhones[normalized] = {
        phone_number: normalized,
        display_name: this.currentName,
        connected_at: now,
      }
      for (const audit of Object.values(draft.audits)) {
        if (audit.homeowner_phone === normalized) {
          audit.session.connection.homeowner_online = true
          audit.session.connection.last_seen_at = now
        }
      }
    })

    mockStore.emitPlatformEvent({
      id: makeEventId(),
      type: 'homeowner.presence_changed',
      ts: now,
      payload: { phone_number: normalized, online: true, last_seen_at: now },
    })

    this.unsubBus = mockStore.onMessagingEvent((targetPhone, rawEvent) => {
      if (targetPhone === this.currentPhone) {
        this.emitLocal(rawEvent as MessagingServerEvent)
      }
    })

    const threads = this.getThreadsForPhone(normalized)
    const connectedTimer = window.setTimeout(() => {
      this.emitLocal({
        id: makeEventId(),
        type: 'session.connected',
        ts: new Date().toISOString(),
        payload: {
          homeowner_id: `ho_${normalized.replace(/[^0-9]/g, '').slice(-6) || 'demo'}`,
          phone_number: normalized,
          threads,
          server_time: new Date().toISOString(),
        },
      })

      // If this random phone has no threads yet, auto-simulate an incoming installer audit
      // after a short pause so standalone frontend devs immediately see the WhatsApp flow.
      if (threads.length === 0) {
        const autoTimer = window.setTimeout(() => {
          if (this.currentPhone === normalized && this.getThreadsForPhone(normalized).length === 0) {
            this.simulateIncomingAudit()
          }
        }, 1600)
        this.timers.push(autoTimer)
      }
    }, 120)
    this.timers.push(connectedTimer)
  }

  disconnect(): void {
    for (const id of this.timers) window.clearTimeout(id)
    this.timers = []
    if (this.unsubBus) {
      this.unsubBus()
      this.unsubBus = null
    }
    if (this.currentPhone) {
      const phone = this.currentPhone
      const now = new Date().toISOString()
      mockStore.mutate((draft) => {
        delete draft.onlinePhones[phone]
        for (const audit of Object.values(draft.audits)) {
          if (audit.homeowner_phone === phone) {
            audit.session.connection.homeowner_online = false
            audit.session.connection.last_seen_at = now
          }
        }
      })
      mockStore.emitPlatformEvent({
        id: makeEventId(),
        type: 'homeowner.presence_changed',
        ts: now,
        payload: { phone_number: phone, online: false, last_seen_at: now },
      })
    }
  }

  async getMessages(threadId: string): Promise<MessageListResponse> {
    const audit = this.findAuditByThread(threadId)
    return {
      messages: audit ? structuredClone(audit.messages) : [],
      has_more: false,
    }
  }

  async uploadMedia(file: File, _threadId?: string): Promise<MediaUploadResponse> {
    const dataUrl = await fileToDataUrl(file)
    const mediaId = `med_${Math.random().toString(36).slice(2, 10)}`
    const response: MediaUploadResponse = {
      media_id: mediaId,
      kind: file.type.startsWith('audio/') ? 'audio' : 'image',
      mime_type: file.type || 'image/jpeg',
      url: dataUrl,
      thumbnail_url: dataUrl,
      size_bytes: file.size,
      width: null,
      height: null,
      sha256: `mock_${mediaId}`,
    }
    mockStore.mutate((draft) => {
      draft.media[mediaId] = response
    })
    return response
  }

  sendMessage(payload: SendMessagePayload): void {
    const audit = this.findAuditByThread(payload.thread_id)
    if (!audit) {
      this.emitLocal({
        id: makeEventId(),
        type: 'error',
        ts: new Date().toISOString(),
        payload: {
          code: 'THREAD_NOT_FOUND',
          message: `Unknown thread ${payload.thread_id}`,
          retryable: false,
        },
      })
      return
    }

    const now = new Date().toISOString()
    const messageId = `msg_${Math.random().toString(36).slice(2, 10)}`
    const snapshot = mockStore.getSnapshot()
    const attachments: ChatAttachment[] = (payload.attachments ?? []).map((ref) => {
      const m = snapshot.media[ref.media_id]
      return {
        media_id: ref.media_id,
        kind: m?.kind ?? 'image',
        url: m?.url ?? MOCK_REF_METER_CABINET_SVG,
        thumbnail_url: m?.thumbnail_url ?? m?.url ?? MOCK_REF_METER_CABINET_SVG,
        mime_type: m?.mime_type ?? 'image/jpeg',
        caption: ref.caption ?? null,
        role: m?.kind === 'audio' ? null : 'homeowner_photo',
      }
    })

    const homeownerMsg: ChatMessage = {
      message_id: messageId,
      client_msg_id: payload.client_msg_id,
      thread_id: payload.thread_id,
      audit_id: audit.audit_id,
      sender: { role: 'homeowner', name: audit.homeowner_name || this.currentName },
      text: payload.text ?? null,
      attachments,
      point_id: audit.session.agent.current_point_id ?? null,
      reply_to_message_id: payload.reply_to_message_id ?? null,
      delivery_status: attachments.length > 0 ? 'processing' : 'sent',
      created_at: now,
    }

    mockStore.mutate((draft) => {
      const a = draft.audits[audit.audit_id]
      if (!a) return
      a.messages.push(homeownerMsg)
      a.status = 'in_progress'
      a.session.status = 'in_progress'
      a.session.version += 1
      a.session.agent.state = 'analyzing_input'
      a.session.agent.status_detail =
        attachments.length > 0 ? 'Running photo quality & Gemini vision check...' : 'Extracting answer...'
      a.session.agent.last_turn_at = now
      a.updated_at = now
      a.session.updated_at = now
    })

    this.emitLocal({
      id: makeEventId(),
      type: 'message.ack',
      ts: now,
      payload: {
        client_msg_id: payload.client_msg_id,
        message_id: messageId,
        thread_id: payload.thread_id,
        delivery_status: attachments.length > 0 ? 'processing' : 'sent',
      },
    })

    const updatedAfterSend = mockStore.getSnapshot().audits[audit.audit_id]
    if (updatedAfterSend) {
      mockStore.emitPlatformEvent({
        id: makeEventId(),
        type: 'audit.message_added',
        ts: now,
        payload: { audit_id: audit.audit_id, message: homeownerMsg },
      })
      mockStore.emitPlatformEvent({
        id: makeEventId(),
        type: 'audit.state_changed',
        ts: now,
        payload: { state: updatedAfterSend.session },
      })
    }

    const hadImage = attachments.some((a) => a.kind === 'image')
    // Trigger scripted mock agent reply
    this.scheduleMockAgentReply(audit.audit_id, payload.thread_id, messageId, hadImage)
  }

  markRead(threadId: string, _lastReadMessageId: string): void {
    const audit = this.findAuditByThread(threadId)
    if (!audit) return
    mockStore.mutate((draft) => {
      const a = draft.audits[audit.audit_id]
      if (!a) return
      a.session.connection.unread_by_homeowner_count = 0
      for (const m of a.messages) {
        if (m.sender.role !== 'homeowner') m.delivery_status = 'read'
      }
    })
  }

  setTyping(_threadId: string, _isTyping: boolean): void {
    // No-op in mock mode
  }

  onEvent(handler: MessagingEventHandler): () => void {
    this.handlers.add(handler)
    return () => this.handlers.delete(handler)
  }

  simulateIncomingAudit(overrides?: Partial<ThreadSummary>): void {
    const phone = this.currentPhone ?? '+4915199990000'
    const now = new Date().toISOString()
    const deadlineAt = new Date(Date.now() + 36 * 3600_000).toISOString()
    const idSuffix = Math.random().toString(36).slice(2, 8)
    const auditId = overrides?.audit_id ?? `aud_demo_${idSuffix}`
    const threadId = overrides?.thread_id ?? `thr_demo_${idSuffix}`
    const address = 'Sonnenallee 88, 12045 Berlin'

    const openingText = `Hi ${this.currentName}! Sonne & Wärme Berlin started your remote site check for ${address}. First, please open the door of your meter cabinet without touching anything inside, and send one clear photo like the example below.`
    const openingMsg: ChatMessage = {
      message_id: `msg_open_${idSuffix}`,
      thread_id: threadId,
      audit_id: auditId,
      sender: { role: 'agent', name: 'Reonic Site Assistant' },
      text: openingText,
      attachments: [
        {
          media_id: `med_tts_open_${idSuffix}`,
          kind: 'audio',
          url: `mock-tts://${encodeURIComponent(openingText)}`,
          mime_type: 'audio/wav',
          caption: openingText,
        },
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
      delivery_status: 'delivered',
      quick_replies: [{ id: 'qr_skip', label: "I can't find it", value: 'skip' }],
      created_at: now,
    }

    const newAudit: AuditDetail = {
      audit_id: auditId,
      thread_id: threadId,
      address,
      homeowner_name: this.currentName,
      homeowner_phone: phone,
      mode: 'homeowner',
      status: 'in_progress',
      deadline_at: overrides?.deadline_at ?? deadlineAt,
      is_overdue: false,
      installer_note: null,
      requested_point_ids: [],
      session: {
        audit_id: auditId,
        thread_id: threadId,
        version: 1,
        status: 'in_progress',
        deadline_at: overrides?.deadline_at ?? deadlineAt,
        is_overdue: false,
        connection: {
          homeowner_phone: phone,
          homeowner_online: true,
          last_seen_at: now,
          unread_by_homeowner_count: 1,
        },
        agent: {
          state: 'awaiting_homeowner',
          status_detail: 'Waiting for meter cabinet photo.',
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
        template_id: 'reonic_pv_hp_v1',
        total_points: 3,
        completed_points: 0,
        ordered_point_ids: ['pv_meter_cabinet', 'pv_roof_surfaces', 'hp_hot_water'],
        points: {},
      },
      flags: [],
      mismatch: { score: 0, reasons: [], suggestion: 'approve' },
      decision: null,
      messages: [openingMsg],
      created_at: now,
      updated_at: now,
    }

    mockStore.mutate((draft) => {
      draft.audits[auditId] = newAudit
    })

    const thread = { ...toThreadSummary(newAudit), ...overrides }
    this.emitLocal({
      id: makeEventId(),
      type: 'notification.incoming_audit',
      ts: now,
      payload: {
        thread,
        title: 'New Site Check Request',
        body: `${thread.installer_company} wants to start your site check for ${address}.`,
      },
    })
    this.emitLocal({
      id: makeEventId(),
      type: 'message.received',
      ts: now,
      payload: { message: openingMsg },
    })

    mockStore.emitPlatformEvent({
      id: makeEventId(),
      type: 'audit.created',
      ts: now,
      payload: { audit: toAuditSummary(newAudit) },
    })
  }

  private scheduleMockAgentReply(
    auditId: string,
    threadId: string,
    homeownerMessageId: string,
    hadImage: boolean
  ): void {
    const typingTimer = window.setTimeout(() => {
      this.emitLocal({
        id: makeEventId(),
        type: 'agent.typing',
        ts: new Date().toISOString(),
        payload: {
          thread_id: threadId,
          is_typing: true,
          status_hint: hadImage ? 'Analyzing photo quality & checklist...' : 'Updating checklist...',
        },
      })
    }, 250)
    this.timers.push(typingTimer)

    const replyTimer = window.setTimeout(() => {
      const now = new Date().toISOString()
      this.emitLocal({
        id: makeEventId(),
        type: 'agent.typing',
        ts: now,
        payload: { thread_id: threadId, is_typing: false },
      })

      const prevPhotos = this.photoCountByThread.get(threadId) ?? 0
      const nextPhotos = hadImage ? prevPhotos + 1 : prevPhotos
      this.photoCountByThread.set(threadId, nextPhotos)

      let replyText: string
      let replyAttachments: ChatAttachment[] = []
      let nextAgentState: AuditDetail['session']['agent']['state'] = 'awaiting_homeowner'
      let nextStatus: AuditDetail['status'] = 'in_progress'
      let completedPoints = 0
      let nextPointId: string | null = 'pv_meter_cabinet'
      let nextPointTitle: string | null = 'Meter cabinet'

      if (!hadImage) {
        replyText =
          'Got it — noted! Whenever you are ready, tap the camera icon to send a photo of the open meter cabinet.'
      } else if (nextPhotos === 1) {
        replyText =
          'That first photo looks slightly dim around the fuses. Could you turn on the hallway light and take one clearer shot of the whole open cabinet?'
        nextAgentState = 'waiting_retake'
        this.emitLocal({
          id: makeEventId(),
          type: 'message.status',
          ts: now,
          payload: {
            thread_id: threadId,
            message_id: homeownerMessageId,
            delivery_status: 'read',
            photo_verdict: 'retake_needed',
            reason: 'Too dark around the fuse rail',
          },
        })
      } else if (nextPhotos === 2) {
        replyText =
          'Much better — the meter cabinet is crystal clear! Next, please step outside and send one photo of the roof slope from ground level (see example).'
        replyAttachments = [
          {
            media_id: 'med_ref_roof',
            kind: 'image',
            url: MOCK_REF_ROOF_SVG,
            thumbnail_url: MOCK_REF_ROOF_SVG,
            mime_type: 'image/svg+xml',
            caption: 'Example: roof slope from ground level',
            role: 'reference_example',
          },
        ]
        completedPoints = 1
        nextPointId = 'pv_roof_surfaces'
        nextPointTitle = 'Roof surfaces & covering'
        this.emitLocal({
          id: makeEventId(),
          type: 'message.status',
          ts: now,
          payload: {
            thread_id: threadId,
            message_id: homeownerMessageId,
            delivery_status: 'read',
            photo_verdict: 'accepted',
          },
        })
      } else {
        replyText =
          'Awesome, all required photos are clear! I have submitted your completed site check to your installer for review.'
        nextAgentState = 'ready_for_review'
        nextStatus = 'submitted'
        completedPoints = 3
        nextPointId = null
        nextPointTitle = null
        this.emitLocal({
          id: makeEventId(),
          type: 'message.status',
          ts: now,
          payload: {
            thread_id: threadId,
            message_id: homeownerMessageId,
            delivery_status: 'read',
            photo_verdict: 'accepted',
          },
        })
      }

      const agentMsg: ChatMessage = {
        message_id: `msg_ag_${Math.random().toString(36).slice(2, 10)}`,
        thread_id: threadId,
        audit_id: auditId,
        sender: { role: 'agent', name: 'Reonic Site Assistant' },
        text: replyText,
        attachments: [
          {
            media_id: `med_tts_${Math.random().toString(36).slice(2, 10)}`,
            kind: 'audio',
            url: `mock-tts://${encodeURIComponent(replyText)}`,
            mime_type: 'audio/wav',
            caption: replyText,
          },
          ...replyAttachments,
        ],
        point_id: nextPointId,
        delivery_status: 'delivered',
        created_at: now,
      }

      mockStore.mutate((draft) => {
        const a = draft.audits[auditId]
        if (!a) return
        a.messages.push(agentMsg)
        a.status = nextStatus
        a.session.status = nextStatus
        a.session.version += 1
        a.session.agent.state = nextAgentState
        a.session.agent.status_detail = replyText
        a.session.agent.current_point_id = nextPointId
        a.session.agent.current_point_title = nextPointTitle
        a.session.agent.last_turn_at = now
        if (completedPoints > a.checklist.completed_points) {
          a.checklist.completed_points = completedPoints
          a.session.checklist_summary.completed_points = completedPoints
        }
        a.updated_at = now
        a.session.updated_at = now
      })

      const latest = mockStore.getSnapshot().audits[auditId]
      this.emitLocal({
        id: makeEventId(),
        type: 'message.received',
        ts: now,
        payload: { message: agentMsg },
      })
      if (latest) {
        this.emitLocal({
          id: makeEventId(),
          type: 'thread.updated',
          ts: now,
          payload: {
            thread_id: threadId,
            status: toThreadSummary(latest).status,
            completed_points: latest.checklist.completed_points,
            total_points: latest.checklist.total_points,
            deadline_at: latest.deadline_at,
          },
        })
        mockStore.emitPlatformEvent({
          id: makeEventId(),
          type: 'audit.message_added',
          ts: now,
          payload: { audit_id: auditId, message: agentMsg },
        })
        mockStore.emitPlatformEvent({
          id: makeEventId(),
          type: 'audit.state_changed',
          ts: now,
          payload: { state: latest.session },
        })
      }
    }, 1150)
    this.timers.push(replyTimer)
  }

  private getThreadsForPhone(phone: string): ThreadSummary[] {
    const normalized = normalizePhoneNumber(phone)
    return Object.values(mockStore.getSnapshot().audits)
      .filter((a) => a.homeowner_phone === normalized)
      .map(toThreadSummary)
  }

  private findAuditByThread(threadId: string): AuditDetail | undefined {
    return Object.values(mockStore.getSnapshot().audits).find((a) => a.thread_id === threadId)
  }
}
