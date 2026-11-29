/**
 * Frozen Phase 0 TypeScript API contracts & frontend client interfaces.
 * Mirrors backend/app/models.py for both:
 *  - Interface 1: Backend <-> Homeowner Messaging App (WhatsApp stand-in)
 *  - Interface 2: Backend <-> Auditor / Installer Platform App
 */

import type {
  CheckMode,
  Decision,
  Flag,
  ItemStatus,
  PointCheck,
} from '../types'

export type {
  Audience,
  Check,
  CheckMode,
  CheckStatus,
  Decision,
  DecisionChoice,
  DecisionSuggestion,
  Evidence,
  EvidenceType,
  FilledItem,
  Flag,
  FlagLevel,
  ItemSource,
  ItemStatus,
  Observation,
  PhotoCheck,
  PhotoQuality,
  Point,
  PointCheck,
  PointVerdict,
  RetakeRequest,
} from '../types'

// ---------------------------------------------------------------------------
// Shared helpers
// ---------------------------------------------------------------------------

export function normalizePhoneNumber(phone: string): string {
  let cleaned = phone.trim().replace(/[^0-9+]/g, '')
  if (cleaned.startsWith('00')) {
    cleaned = '+' + cleaned.slice(2)
  }
  return cleaned || phone.trim()
}

// ---------------------------------------------------------------------------
// Interface 1: Homeowner Messaging App (WhatsApp stand-in)
// ---------------------------------------------------------------------------

export type AttachmentKind = 'image' | 'audio' | 'document'
export type AttachmentRole =
  | 'homeowner_photo'
  | 'homeowner_voice'
  | 'agent_voice'
  | 'reference_example'
  | 'annotated_retake'
export type TranscriptionStatus = 'pending' | 'processing' | 'completed' | 'failed'
export type SenderRole = 'homeowner' | 'agent' | 'installer'
export type MessageDeliveryStatus =
  | 'sending'
  | 'sent'
  | 'delivered'
  | 'read'
  | 'processing'
  | 'failed'
export type ThreadStatus = 'active' | 'waiting_review' | 'more_requested' | 'completed'
export type HomeTourStatus = 'locked' | 'prompted' | 'uploaded' | 'skipped'

export interface ChatAttachment {
  media_id: string
  kind: AttachmentKind
  url: string
  thumbnail_url?: string | null
  mime_type: string
  width?: number | null
  height?: number | null
  duration_seconds?: number | null
  caption?: string | null
  role?: AttachmentRole | null
  transcript?: string | null
  transcription_status?: TranscriptionStatus | null
}

export interface AttachmentRef {
  media_id: string
  caption?: string | null
}

export interface MessageSender {
  role: SenderRole
  name: string
  avatar_url?: string | null
}

export interface QuickReply {
  id: string
  label: string
  value: string
}

export interface ChatMessage {
  message_id: string
  client_msg_id?: string | null
  thread_id: string
  audit_id: string
  sender: MessageSender
  text?: string | null
  attachments: ChatAttachment[]
  point_id?: string | null
  reply_to_message_id?: string | null
  delivery_status: MessageDeliveryStatus
  quick_replies?: QuickReply[]
  created_at: string
}

export interface ThreadSummary {
  thread_id: string
  audit_id: string
  title: string
  installer_company: string
  status: ThreadStatus
  home_tour_status?: HomeTourStatus
  unread_count: number
  completed_points: number
  total_points: number
  last_message_preview?: string | null
  last_message_at?: string | null
}

export interface HomeTourVideoUploadResponse {
  thread_id: string
  audit_id: string
  home_tour_status: HomeTourStatus
  scene3d_job_id: string
  scene3d_status: string
  zone_name: string
  filename: string
  size_bytes: number
  homeowner_message: ChatMessage
  assistant_message: ChatMessage
}

// -- Interface 1 REST payloads ----------------------------------------------

export interface RegisterMessagingRequest {
  phone_number: string
  display_name?: string | null
}

export interface RegisterMessagingResponse {
  homeowner_id: string
  phone_number: string
  display_name?: string | null
  session_token: string
  ws_url: string
  threads: ThreadSummary[]
}

export interface DemoHomeownerCase {
  phone_number: string
  display_name: string
  address: string
  mode: CheckMode
  tag: string
  status?: AuditStatus | null
  home_tour_status: HomeTourStatus
  thread_count: number
}

export interface DemoHomeownerCasesResponse {
  enabled: boolean
  cases: DemoHomeownerCase[]
}

export interface MediaUploadResponse {
  media_id: string
  kind: AttachmentKind
  mime_type: string
  url: string
  thumbnail_url?: string | null
  size_bytes: number
  width?: number | null
  height?: number | null
  sha256: string
}

export interface MessageListResponse {
  messages: ChatMessage[]
  has_more: boolean
}

// -- Interface 1 WebSocket frames -------------------------------------------

export interface WsFrame<TType extends string = string, TPayload = unknown> {
  id: string
  type: TType
  ts: string
  payload: TPayload
}

export interface SendMessagePayload {
  client_msg_id: string
  thread_id: string
  text?: string | null
  attachments?: AttachmentRef[]
  reply_to_message_id?: string | null
}

export interface MarkReadPayload {
  thread_id: string
  last_read_message_id: string
}

export interface TypingUpdatePayload {
  thread_id: string
  is_typing: boolean
}

export type MessagingClientEvent =
  | WsFrame<'message.send', SendMessagePayload>
  | WsFrame<'message.read', MarkReadPayload>
  | WsFrame<'typing.update', TypingUpdatePayload>
  | WsFrame<'ping', Record<string, never>>

export type MessagingServerEvent =
  | WsFrame<
      'session.connected',
      {
        homeowner_id: string
        phone_number: string
        threads: ThreadSummary[]
        server_time: string
      }
    >
  | WsFrame<
      'notification.incoming_audit',
      {
        thread: ThreadSummary
        title: string
        body: string
      }
    >
  | WsFrame<
      'message.ack',
      {
        client_msg_id: string
        message_id: string
        thread_id: string
        delivery_status: 'sent' | 'processing'
      }
    >
  | WsFrame<'message.received', { message: ChatMessage }>
  | WsFrame<
      'message.status',
      {
        thread_id: string
        message_id: string
        delivery_status: MessageDeliveryStatus
        photo_verdict?: 'accepted' | 'retake_needed' | null
        reason?: string | null
      }
    >
  | WsFrame<
      'agent.typing',
      {
        thread_id: string
        is_typing: boolean
        status_hint?: string | null
      }
    >
  | WsFrame<
      'thread.updated',
      {
        thread_id: string
        status: ThreadStatus
        home_tour_status?: HomeTourStatus
        completed_points: number
        total_points: number
      }
    >
  | WsFrame<'pong', { server_time: string }>
  | WsFrame<
      'error',
      {
        code: string
        message: string
        ref_event_id?: string | null
        retryable: boolean
      }
    >

// ---------------------------------------------------------------------------
// Interface 2: Auditor / Installer Platform App
// ---------------------------------------------------------------------------

export type AuditStatus =
  | 'pending_contact'
  | 'in_progress'
  | 'submitted'
  | 'more_requested'
  | 'approved'
  | 'call'
  | 'visit'

export type AgentState =
  | 'queued'
  | 'awaiting_homeowner'
  | 'analyzing_input'
  | 'waiting_retake'
  | 'ready_for_review'
  | 'awaiting_followup'
  | 'paused'
  | 'completed'
  | 'error'

export interface AuditConnectionState {
  homeowner_phone: string
  homeowner_online: boolean
  last_seen_at?: string | null
  unread_by_homeowner_count: number
}

export interface AuditAgentState {
  state: AgentState
  status_detail?: string | null
  current_point_id?: string | null
  current_point_title?: string | null
  step_index: number
  total_steps: number
  attempts_on_current_point: number
  last_turn_at?: string | null
  last_error?: string | null
}

export interface ChecklistSummary {
  total_points: number
  completed_points: number
  needs_more_points: number
  conflict_points: number
  skipped_points: number
  installer_todo_items: number
  pending_retakes: number
}

export interface FlagsSummary {
  high: number
  medium: number
  low: number
  needs_site_visit: boolean
}

export interface AuditSessionState {
  audit_id: string
  thread_id: string
  version: number
  status: AuditStatus
  connection: AuditConnectionState
  agent: AuditAgentState
  checklist_summary: ChecklistSummary
  updated_at: string
}

export interface AuditSessionBadge {
  homeowner_online: boolean
  agent_state: AgentState
  current_point_id?: string | null
  current_point_title?: string | null
  last_activity_at?: string | null
}

export interface AuditSummary {
  audit_id: string
  thread_id: string
  address: string
  homeowner_name?: string | null
  homeowner_phone: string
  status: AuditStatus
  session_state: AuditSessionBadge
  checklist_summary: ChecklistSummary
  flags_summary: FlagsSummary
  created_at: string
  updated_at: string
}

export interface AuditChecklist {
  template_id: string
  total_points: number
  completed_points: number
  ordered_point_ids: string[]
  points: Record<string, PointCheck>
}

export interface AuditDetail {
  audit_id: string
  thread_id: string
  address: string
  homeowner_name?: string | null
  homeowner_phone: string
  mode: CheckMode
  status: AuditStatus
  installer_note?: string | null
  requested_point_ids: string[]
  session: AuditSessionState
  checklist: AuditChecklist
  flags: Flag[]
  decision?: Decision | null
  messages: ChatMessage[]
  created_at: string
  updated_at: string
}

export interface AuditListQuery {
  status?: 'open' | 'closed' | 'all' | AuditStatus
  sort?: 'updated_desc'
  search?: string
}

export interface AuditListResponse {
  items: AuditSummary[]
  total: number
  counts_by_status: Record<string, number>
}

export interface OnlinePhone {
  phone_number: string
  display_name?: string | null
  connected_at: string
}

export interface OnlinePhonesResponse {
  phones: OnlinePhone[]
}

export interface CreateAuditRequest {
  homeowner_phone: string
  homeowner_name?: string | null
  address: string
  checklist_template_id?: string
  mode?: CheckMode
  installer_name?: string | null
  initial_note?: string | null
}

export interface UpdateAuditRequest {
  agent_paused?: boolean | null
  installer_note?: string | null
}

export interface PatchItemRequest {
  value: unknown
  display_value?: string | null
  status: ItemStatus
  note?: string | null
}

export interface RequestMoreRequest {
  by: string
  point_ids: string[]
  note?: string | null
}

export interface SendInstallerMessageRequest {
  by: string
  text?: string | null
  attachments?: AttachmentRef[]
}

export interface NudgeRequest {
  by: string
  custom_text?: string | null
}

export interface DecisionRequest {
  by: string
  choice: 'approve' | 'call' | 'visit'
  note?: string | null
}

// -- Interface 2 optional WebSocket frames ----------------------------------

export type PlatformServerEvent =
  | WsFrame<'audit.created', { audit: AuditSummary }>
  | WsFrame<'audit.state_changed', { state: AuditSessionState }>
  | WsFrame<
      'checklist.point_updated',
      {
        audit_id: string
        point_id: string
        point_check: PointCheck
        checklist_summary: ChecklistSummary
      }
    >
  | WsFrame<'audit.message_added', { audit_id: string; message: ChatMessage }>
  | WsFrame<'audit.flags_updated', { audit_id: string; flags: Flag[] }>
  | WsFrame<
      'homeowner.presence_changed',
      { phone_number: string; online: boolean; last_seen_at: string }
    >

// ---------------------------------------------------------------------------
// Frontend Client Interfaces (implemented by both Mock and Live adapters)
// ---------------------------------------------------------------------------

export type ApiMode = 'mock' | 'live'

export type MessagingEventHandler = (event: MessagingServerEvent) => void
export type PlatformEventHandler = (event: PlatformServerEvent) => void

export interface MessagingClient {
  readonly mode: ApiMode
  register(
    phoneNumber: string,
    displayName?: string,
    sessionToken?: string
  ): Promise<RegisterMessagingResponse>
  listDemoCases?(): Promise<DemoHomeownerCasesResponse>
  demoLogin?(phoneNumber: string): Promise<RegisterMessagingResponse>
  connect(phoneNumber: string, sessionToken: string): void
  disconnect(): void
  getMessages(
    threadId: string,
    opts?: { before?: string; limit?: number }
  ): Promise<MessageListResponse>
  uploadMedia(file: File, threadId?: string): Promise<MediaUploadResponse>
  uploadHomeTourVideo(
    threadId: string,
    file: File,
    opts?: {
      zoneName?: string
      note?: string
      onProgress?: (percent: number) => void
    }
  ): Promise<HomeTourVideoUploadResponse>
  sendMessage(payload: SendMessagePayload): void
  markRead(threadId: string, lastReadMessageId: string): void
  setTyping(threadId: string, isTyping: boolean): void
  onEvent(handler: MessagingEventHandler): () => void
  onStatusChange?: (handler: (status: 'connecting' | 'connected' | 'disconnected') => void) => () => void
  /** Mock-only helper to trigger an incoming audit during standalone frontend dev */
  simulateIncomingAudit?: (overrides?: Partial<ThreadSummary>) => void
}

export interface PlatformClient {
  readonly mode: ApiMode
  listAudits(query?: AuditListQuery): Promise<AuditListResponse>
  createAudit(req: CreateAuditRequest): Promise<AuditDetail>
  listOnlinePhones(): Promise<OnlinePhonesResponse>
  getAudit(auditId: string): Promise<AuditDetail>
  getAuditState(auditId: string): Promise<AuditSessionState>
  updateAudit(auditId: string, req: UpdateAuditRequest): Promise<AuditDetail>
  patchItem(auditId: string, itemId: string, req: PatchItemRequest): Promise<AuditDetail>
  requestMore(auditId: string, req: RequestMoreRequest): Promise<AuditDetail>
  sendMessage(auditId: string, req: SendInstallerMessageRequest): Promise<ChatMessage>
  nudgeHomeowner(auditId: string, req: NudgeRequest): Promise<{ ok: true }>
  submitDecision(auditId: string, req: DecisionRequest): Promise<AuditDetail>
  subscribe(handler: PlatformEventHandler, auditId?: string): () => void
}
