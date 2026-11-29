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
  | 'call_confirmed'
  | 'call_rejected'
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

export interface RoofSegmentEstimate {
  segment_id: string
  pitch_deg: number
  azimuth_deg: number
  area_m2: number
  usable_area_m2?: number | null
  sunshine_hours_year?: number | null
}

export interface SatelliteImagery {
  provider: string
  license?: string | null
  resolution_cm?: number | null
  media_id?: string | null
  image_url?: string | null
  thumbnail_url?: string | null
  bbox?: number[]
  captured_at?: string | null
}

export interface PropertyMetadata {
  status: 'pending' | 'ready' | 'partial' | 'failed'
  roof?: {
    flat_footprint_m2?: number | null
    roof_pitch_deg?: number | null
    pitch_is_assumed?: boolean
    pitch_error_deg?: number | null
    true_roof_area_m2?: number | null
    roof_area_error_pct?: number | null
    usable_pv_area_m2?: number | null
    estimated_pv_capacity_kwp?: number | null
    pv_capacity_error_pct?: number | null
    dominant_azimuth_deg?: number | null
    roof_shape?: string | null
    building_function?: string | null
    floors_above_ground?: number | null
    building_height_m?: number | null
    nearest_neighbour_m?: number | null
    cadastre_id?: string | null
    segments?: RoofSegmentEstimate[]
    max_panel_count?: number | null
  }
  solar?: {
    annual_yield_kwh_per_kwp?: number | null
    estimated_annual_generation_kwh?: number | null
    optimal_tilt_deg?: number | null
    optimal_azimuth_deg?: number | null
    radiation_db?: string | null
  }
  imagery?: SatelliteImagery | null
  data_sources?: string[]
  disclaimer?: string
  agent_context_summary?: string | null
  enriched_at?: string | null
}

export interface AuditSummary {
  audit_id: string
  thread_id: string
  address: string
  homeowner_name?: string | null
  homeowner_phone: string
  mode?: CheckMode
  status: AuditStatus
  session_state: AuditSessionBadge
  checklist_summary: ChecklistSummary
  flags_summary: FlagsSummary
  property_metadata?: PropertyMetadata | null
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
  property_metadata?: PropertyMetadata | null
  session: AuditSessionState
  checklist: AuditChecklist
  flags: Flag[]
  decision?: Decision | null
  messages: ChatMessage[]
  created_at: string
  updated_at: string
}

export interface ExportMediaItem {
  media_id: string
  kind: AttachmentKind
  role?: AttachmentRole | null
  uploaded_by: SenderRole
  original_filename?: string | null
  mime_type: string
  url: string
  thumbnail_url?: string | null
  size_bytes: number
  width?: number | null
  height?: number | null
  duration_seconds?: number | null
  sha256: string
  created_at: string
}

export interface AuditExportSummary {
  address: string
  homeowner_name?: string | null
  homeowner_phone: string
  total_points: number
  completed_points: number
  skipped_points: number
  needs_more_points: number
  conflict_points: number
  pending_retakes: number
  flags_count: number
  high_flags_count: number
  messages_count: number
  media_count: number
  voice_transcriptions_count: number
  scenes3d_count: number
}

export interface AuditExportPayload {
  export_version: string
  exported_at: string
  audit_id: string
  mode: CheckMode
  status: AuditStatus
  all_steps_complete: boolean
  summary: AuditExportSummary
  audit: AuditDetail
  checklist_output: Record<string, unknown>
  media: ExportMediaItem[]
  voice_transcriptions: Array<Record<string, unknown>>
  scenes3d: Array<Record<string, unknown>>
}

export interface ServiceApiKeyInfo {
  key_id: string
  service_name: string
  key_prefix: string
  created_at: string
  last_used_at?: string | null
  access_count: number
  revoked_at?: string | null
}

export interface CreateServiceApiKeyResponse {
  key: ServiceApiKeyInfo
  api_key: string
  header_name: string
  endpoint_template: string
}

export interface ServiceApiKeyListResponse {
  keys: ServiceApiKeyInfo[]
  endpoint_template: string
  header_name: string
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
  bulk_audio_media_id?: string | null
  bulk_photo_media_ids?: string[]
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

export interface UploadItemPhotoRequest {
  media_id: string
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
  register(phoneNumber: string, displayName?: string): Promise<RegisterMessagingResponse>
  connect(phoneNumber: string, sessionToken: string): void
  disconnect(): void
  getMessages(
    threadId: string,
    opts?: { before?: string; limit?: number }
  ): Promise<MessageListResponse>
  uploadMedia(file: File, threadId?: string): Promise<MediaUploadResponse>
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
  uploadMedia(
    file: File,
    opts?: { role?: AttachmentRole; uploadedBy?: SenderRole }
  ): Promise<MediaUploadResponse>
  listOnlinePhones(): Promise<OnlinePhonesResponse>
  getAudit(auditId: string): Promise<AuditDetail>
  exportAudit(auditId: string): Promise<AuditExportPayload>
  listExportApiKeys(): Promise<ServiceApiKeyListResponse>
  createExportApiKey(serviceName: string): Promise<CreateServiceApiKeyResponse>
  rotateExportApiKey(keyId: string): Promise<CreateServiceApiKeyResponse>
  revokeExportApiKey(keyId: string): Promise<{ ok: true; key_id: string }>
  getAuditState(auditId: string): Promise<AuditSessionState>
  updateAudit(auditId: string, req: UpdateAuditRequest): Promise<AuditDetail>
  patchItem(auditId: string, itemId: string, req: PatchItemRequest): Promise<AuditDetail>
  dismissFlag(auditId: string, flagId: string): Promise<AuditDetail>
  uploadItemPhoto(
    auditId: string,
    itemId: string,
    req: UploadItemPhotoRequest
  ): Promise<AuditDetail>
  requestMore(auditId: string, req: RequestMoreRequest): Promise<AuditDetail>
  sendMessage(auditId: string, req: SendInstallerMessageRequest): Promise<ChatMessage>
  nudgeHomeowner(auditId: string, req: NudgeRequest): Promise<{ ok: true }>
  submitDecision(auditId: string, req: DecisionRequest): Promise<AuditDetail>
  revertDecision(auditId: string): Promise<AuditDetail>
  subscribe(handler: PlatformEventHandler, auditId?: string): () => void
}

// ---------------------------------------------------------------------------
// Backoffice Phone-Only Accounts & Vonage Verify 2FA Contracts
// ---------------------------------------------------------------------------

export interface AuthUser {
  user_id: string
  phone_number: string
  created_at: string
  last_login_at?: string | null
}

export interface AuthOtpStartRequest {
  phone_number: string
}

export interface AuthOtpStartResponse {
  challenge_id: string
  phone_number: string
  channel: 'sms'
  code_length: number
  expires_in_seconds: number
  resend_after_seconds: number
}

export interface AuthOtpVerifyRequest {
  challenge_id: string
  phone_number: string
  code: string
}

export interface AuthSessionResponse {
  access_token: string
  token_type: 'bearer'
  expires_at: string
  is_new_account: boolean
  user: AuthUser
}

export interface AuthMeResponse {
  user: AuthUser
  expires_at: string
}
