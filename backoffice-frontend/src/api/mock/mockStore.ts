/**
 * Shared in-browser mock store with localStorage persistence + BroadcastChannel
 * cross-tab sync so Homeowner Messaging and Auditor Platform can run live
 * together in mock mode without a running backend.
 */

import { fixtureInProgress, fixtureSubmitted } from '../../lib/fixtures'
import type {
  AgentState,
  AuditDetail,
  AuditStatus,
  AuditSummary,
  ChatAttachment,
  ChatMessage,
  Check,
  ChecklistSummary,
  FlagsSummary,
  MediaUploadResponse,
  OnlinePhone,
  PointCheck,
  ThreadSummary,
} from '../contracts'
import { normalizePhoneNumber } from '../contracts'

const STORAGE_KEY = 'rsc_mock_store_v1'
const CHANNEL_NAME = 'reonic-mock-bus'

export const MOCK_REF_METER_CABINET_SVG =
  'data:image/svg+xml;utf8,' +
  encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">
      <rect width="640" height="420" fill="#f1f5f9"/>
      <rect x="140" y="36" width="360" height="348" rx="14" fill="#ffffff" stroke="#334155" stroke-width="6"/>
      <rect x="172" y="72" width="136" height="120" rx="8" fill="#e2e8f0" stroke="#64748b" stroke-width="3"/>
      <text x="240" y="138" text-anchor="middle" font-family="sans-serif" font-size="16" font-weight="bold" fill="#0f172a">kWh Meter</text>
      <rect x="332" y="72" width="136" height="120" rx="8" fill="#ecfdf5" stroke="#059669" stroke-width="3"/>
      <text x="400" y="130" text-anchor="middle" font-family="sans-serif" font-size="15" font-weight="bold" fill="#065f46">Breakers</text>
      <text x="400" y="152" text-anchor="middle" font-family="sans-serif" font-size="12" fill="#047857">Good lighting</text>
      <rect x="172" y="216" width="296" height="132" rx="8" fill="#f8fafc" stroke="#94a3b8" stroke-dasharray="8 6" stroke-width="3"/>
      <text x="320" y="278" text-anchor="middle" font-family="sans-serif" font-size="15" font-weight="bold" fill="#334155">Example: Open outer door only</text>
      <text x="320" y="302" text-anchor="middle" font-family="sans-serif" font-size="13" fill="#64748b">Keep whole cabinet inside frame</text>
    </svg>`
  )

export const MOCK_REF_ROOF_SVG =
  'data:image/svg+xml;utf8,' +
  encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">
      <rect width="640" height="420" fill="#e0f2fe"/>
      <polygon points="80,240 320,80 560,240" fill="#9a3412" stroke="#431407" stroke-width="6"/>
      <rect x="130" y="240" width="380" height="140" fill="#f8fafc" stroke="#334155" stroke-width="5"/>
      <rect x="370" y="110" width="36" height="58" fill="#475569"/>
      <text x="320" y="210" text-anchor="middle" font-family="sans-serif" font-size="17" font-weight="bold" fill="#ffffff">Example: Roof from ground level</text>
      <text x="320" y="316" text-anchor="middle" font-family="sans-serif" font-size="15" fill="#334155">Include chimney, skylights &amp; full slope</text>
    </svg>`
  )

export interface MockStoreSnapshot {
  audits: Record<string, AuditDetail>
  media: Record<string, MediaUploadResponse>
  onlinePhones: Record<string, OnlinePhone>
}

export type MockBusMessage =
  | { kind: 'store.sync'; senderId: string; snapshot: MockStoreSnapshot }
  | { kind: 'messaging.event'; senderId: string; phone: string; event: unknown }
  | { kind: 'platform.event'; senderId: string; event: unknown }

const TAB_ID = `tab_${Math.random().toString(36).slice(2, 10)}`

function isoOffsetHours(hours: number): string {
  return new Date(Date.now() + hours * 3600_000).toISOString()
}

export function computeChecklistSummary(
  points: Record<string, PointCheck>,
  totalOverride?: number
): ChecklistSummary {
  const vals = Object.values(points)
  let completed = 0
  let needsMore = 0
  let conflict = 0
  let skipped = 0
  let installerTodo = 0
  let pendingRetakes = 0

  for (const p of vals) {
    if (p.verdict === 'complete') completed += 1
    else if (p.verdict === 'needs_more') needsMore += 1
    else if (p.verdict === 'conflict') conflict += 1
    else if (p.verdict === 'skipped') skipped += 1
    pendingRetakes += p.retake.length
    for (const item of Object.values(p.items)) {
      if (item.status === 'installer_todo') installerTodo += 1
    }
  }

  return {
    total_points: Math.max(totalOverride ?? vals.length, vals.length),
    completed_points: completed,
    needs_more_points: needsMore,
    conflict_points: conflict,
    skipped_points: skipped,
    installer_todo_items: installerTodo,
    pending_retakes: pendingRetakes,
  }
}

export function computeFlagsSummary(audit: AuditDetail): FlagsSummary {
  let high = 0
  let medium = 0
  let low = 0
  let needsSiteVisit = false
  for (const f of audit.flags) {
    if (f.level === 'high') high += 1
    else if (f.level === 'medium') medium += 1
    else low += 1
    if (f.needs_site_visit) needsSiteVisit = true
  }
  return { high, medium, low, needs_site_visit: needsSiteVisit }
}

export function toAuditSummary(audit: AuditDetail): AuditSummary {
  const now = Date.now()
  const deadlineMs = Date.parse(audit.deadline_at)
  const remaining = Math.round((deadlineMs - now) / 1000)
  const isOverdue = remaining < 0 && !['approved', 'call', 'visit'].includes(audit.status)
  return {
    audit_id: audit.audit_id,
    thread_id: audit.thread_id,
    address: audit.address,
    homeowner_name: audit.homeowner_name,
    homeowner_phone: audit.homeowner_phone,
    status: audit.status,
    deadline_at: audit.deadline_at,
    is_overdue: isOverdue,
    time_remaining_seconds: remaining,
    session_state: {
      homeowner_online: audit.session.connection.homeowner_online,
      agent_state: audit.session.agent.state,
      current_point_id: audit.session.agent.current_point_id,
      current_point_title: audit.session.agent.current_point_title,
      last_activity_at: audit.session.agent.last_turn_at ?? audit.updated_at,
    },
    checklist_summary: audit.session.checklist_summary,
    flags_summary: computeFlagsSummary(audit),
    mismatch: {
      score: audit.mismatch.score,
      suggestion: audit.mismatch.suggestion,
    },
    created_at: audit.created_at,
    updated_at: audit.updated_at,
  }
}

export function toThreadSummary(audit: AuditDetail): ThreadSummary {
  const lastMsg = audit.messages[audit.messages.length - 1]
  let status: ThreadSummary['status'] = 'active'
  if (audit.status === 'submitted') status = 'waiting_review'
  else if (audit.status === 'more_requested') status = 'more_requested'
  else if (['approved', 'call', 'visit'].includes(audit.status)) status = 'completed'

  return {
    thread_id: audit.thread_id,
    audit_id: audit.audit_id,
    title: `Site Check · ${audit.address}`,
    installer_company: 'Sonne & Wärme Berlin GmbH',
    status,
    deadline_at: audit.deadline_at,
    unread_count: audit.session.connection.unread_by_homeowner_count,
    completed_points: audit.checklist.completed_points,
    total_points: audit.checklist.total_points,
    last_message_preview:
      lastMsg?.text ?? (lastMsg?.attachments.length ? '📷 Photo attachment' : null),
    last_message_at: lastMsg?.created_at ?? audit.updated_at,
  }
}

function buildAuditFromFixture(
  check: Check,
  opts: {
    auditId: string
    threadId: string
    phone: string
    deadlineHours: number
    agentState: AgentState
    statusDetail: string
    online: boolean
    status?: AuditStatus
  }
): AuditDetail {
  const nowIso = new Date().toISOString()
  const deadlineAt = isoOffsetHours(opts.deadlineHours)
  const isOverdue = opts.deadlineHours < 0
  const status: AuditStatus = opts.status ?? check.status
  const summary = computeChecklistSummary(check.points, check.total_points)
  summary.completed_points = Math.max(summary.completed_points, check.completed_points)

  const messages: ChatMessage[] = check.turns.map((t, idx) => {
    const attachments: ChatAttachment[] = t.photo_files.map((file, fIdx) => ({
      media_id: `med_fix_${opts.auditId}_${idx}_${fIdx}`,
      kind: 'image',
      url: MOCK_REF_METER_CABINET_SVG,
      thumbnail_url: MOCK_REF_METER_CABINET_SVG,
      mime_type: 'image/svg+xml',
      caption: file,
      role: 'homeowner_photo',
    }))
    if (t.speaker === 'bot' && t.text) {
      attachments.unshift({
        media_id: `med_tts_fix_${opts.auditId}_${idx}`,
        kind: 'audio',
        url: `mock-tts://${encodeURIComponent(t.text)}`,
        mime_type: 'audio/wav',
        caption: t.text,
      })
    }
    return {
      message_id: `msg_${opts.auditId}_${t.turn_id}`,
      thread_id: opts.threadId,
      audit_id: opts.auditId,
      sender:
        t.speaker === 'bot'
          ? { role: 'agent', name: 'Reonic Site Assistant' }
          : { role: 'homeowner', name: check.homeowner_name ?? 'Homeowner' },
      text: t.text,
      attachments,
      point_id: t.point_id,
      delivery_status: 'read',
      created_at: t.at,
    }
  })

  const currentPoint = check.current_point_id ? check.points[check.current_point_id] : undefined

  return {
    audit_id: opts.auditId,
    thread_id: opts.threadId,
    address: check.address,
    homeowner_name: check.homeowner_name ?? null,
    homeowner_phone: normalizePhoneNumber(opts.phone),
    mode: check.mode,
    status,
    deadline_at: deadlineAt,
    is_overdue: isOverdue,
    installer_note: check.installer_note ?? null,
    requested_point_ids: check.requested_point_ids,
    session: {
      audit_id: opts.auditId,
      thread_id: opts.threadId,
      version: 1,
      status,
      deadline_at: deadlineAt,
      is_overdue: isOverdue,
      connection: {
        homeowner_phone: normalizePhoneNumber(opts.phone),
        homeowner_online: opts.online,
        last_seen_at: nowIso,
        unread_by_homeowner_count: 0,
      },
      agent: {
        state: opts.agentState,
        status_detail: opts.statusDetail,
        current_point_id: check.current_point_id ?? null,
        current_point_title: currentPoint?.title ?? null,
        step_index: Math.min(check.completed_points + 1, Math.max(check.total_points, 1)),
        total_steps: check.total_points,
        attempts_on_current_point: currentPoint?.attempts ?? 0,
        last_turn_at: messages[messages.length - 1]?.created_at ?? nowIso,
        last_error: null,
      },
      checklist_summary: summary,
      updated_at: nowIso,
    },
    checklist: {
      template_id: 'reonic_pv_hp_v1',
      total_points: check.total_points,
      completed_points: check.completed_points,
      ordered_point_ids: Object.keys(check.points),
      points: structuredClone(check.points),
    },
    flags: structuredClone(check.flags),
    mismatch: structuredClone(check.mismatch),
    decision: check.decision ? structuredClone(check.decision) : null,
    messages,
    created_at: check.created_at,
    updated_at: nowIso,
  }
}

function createInitialSnapshot(): MockStoreSnapshot {
  const audInProgress = buildAuditFromFixture(fixtureInProgress, {
    auditId: 'aud_becker_live_001',
    threadId: 'thr_becker_live_001',
    phone: '+4915100001001',
    deadlineHours: 28,
    agentState: 'waiting_retake',
    statusDetail: 'Requested brighter photo of open meter cabinet (attempt 1 of 2).',
    online: true,
  })

  const audSubmitted = buildAuditFromFixture(fixtureSubmitted, {
    auditId: 'aud_fischer_sub_002',
    threadId: 'thr_fischer_sub_002',
    phone: '+4915100002002',
    deadlineHours: 6,
    agentState: 'ready_for_review',
    statusDetail: 'Checklist submitted — 2 high-severity flags (possible asbestos, old cabinet).',
    online: false,
  })
  audSubmitted.address = 'Kastanienallee 42, 10435 Berlin'
  audSubmitted.homeowner_name = 'Fam. Fischer'

  const audOverdue: AuditDetail = {
    audit_id: 'aud_hoffmann_003',
    thread_id: 'thr_hoffmann_003',
    address: 'Lindenstraße 8, 12207 Berlin',
    homeowner_name: 'Herr Hoffmann',
    homeowner_phone: '+4915100003003',
    mode: 'homeowner',
    status: 'pending_contact',
    deadline_at: isoOffsetHours(-4),
    is_overdue: true,
    installer_note: 'Oil-to-heat-pump conversion — check narrowest basement passage.',
    requested_point_ids: [],
    session: {
      audit_id: 'aud_hoffmann_003',
      thread_id: 'thr_hoffmann_003',
      version: 1,
      status: 'pending_contact',
      deadline_at: isoOffsetHours(-4),
      is_overdue: true,
      connection: {
        homeowner_phone: '+4915100003003',
        homeowner_online: false,
        last_seen_at: null,
        unread_by_homeowner_count: 1,
      },
      agent: {
        state: 'queued',
        status_detail: 'Invitation sent — waiting for homeowner to open chat.',
        current_point_id: 'pv_meter_cabinet',
        current_point_title: 'Meter cabinet',
        step_index: 1,
        total_steps: 12,
        attempts_on_current_point: 0,
        last_turn_at: isoOffsetHours(-26),
        last_error: null,
      },
      checklist_summary: {
        total_points: 12,
        completed_points: 0,
        needs_more_points: 1,
        conflict_points: 0,
        skipped_points: 0,
        installer_todo_items: 2,
        pending_retakes: 0,
      },
      updated_at: isoOffsetHours(-26),
    },
    checklist: {
      template_id: 'reonic_hp_v1',
      total_points: 12,
      completed_points: 0,
      ordered_point_ids: ['pv_meter_cabinet'],
      points: {},
    },
    flags: [],
    mismatch: { score: 0, reasons: [], suggestion: 'approve' },
    decision: null,
    messages: [
      {
        message_id: 'msg_hoff_001',
        thread_id: 'thr_hoffmann_003',
        audit_id: 'aud_hoffmann_003',
        sender: { role: 'agent', name: 'Reonic Site Assistant' },
        text: 'Hello Herr Hoffmann! Please open this chat to complete your 5-minute remote site check for Lindenstraße 8.',
        attachments: [
          {
            media_id: 'med_tts_hoff_001',
            kind: 'audio',
            url: `mock-tts://${encodeURIComponent('Hello Herr Hoffmann! Please open this chat to complete your 5-minute remote site check for Lindenstraße 8. First, please send a photo of your open meter cabinet.')}`,
            mime_type: 'audio/wav',
            caption: 'Hello Herr Hoffmann! Please open this chat to complete your 5-minute remote site check for Lindenstraße 8. First, please send a photo of your open meter cabinet.',
          },
          {
            media_id: 'med_ref_meter_cabinet',
            kind: 'image',
            url: MOCK_REF_METER_CABINET_SVG,
            thumbnail_url: MOCK_REF_METER_CABINET_SVG,
            mime_type: 'image/svg+xml',
            caption: 'Example: open meter cabinet photo',
            role: 'reference_example',
          },
        ],
        point_id: 'pv_meter_cabinet',
        delivery_status: 'sent',
        created_at: isoOffsetHours(-26),
      },
    ],
    created_at: isoOffsetHours(-28),
    updated_at: isoOffsetHours(-26),
  }

  const audDone = buildAuditFromFixture(fixtureSubmitted, {
    auditId: 'aud_klein_done_004',
    threadId: 'thr_klein_done_004',
    phone: '+4915100004004',
    deadlineHours: -12,
    agentState: 'completed',
    statusDetail: 'Approved by planner for PV installation.',
    online: false,
    status: 'approved',
  })
  audDone.address = 'Schönhauser Allee 118, 10437 Berlin'
  audDone.homeowner_name = 'Frau Klein'
  audDone.is_overdue = false
  audDone.flags = []
  audDone.mismatch = { score: 0.5, reasons: [], suggestion: 'approve' }
  audDone.decision = {
    by: 'Planner (Berlin Office)',
    at: isoOffsetHours(-2),
    choice: 'approve',
    note: 'All photos and meter cabinet verified.',
  }

  return {
    audits: {
      [audInProgress.audit_id]: audInProgress,
      [audSubmitted.audit_id]: audSubmitted,
      [audOverdue.audit_id]: audOverdue,
      [audDone.audit_id]: audDone,
    },
    media: {
      med_ref_meter_cabinet: {
        media_id: 'med_ref_meter_cabinet',
        kind: 'image',
        mime_type: 'image/svg+xml',
        url: MOCK_REF_METER_CABINET_SVG,
        thumbnail_url: MOCK_REF_METER_CABINET_SVG,
        size_bytes: MOCK_REF_METER_CABINET_SVG.length,
        width: 640,
        height: 420,
        sha256: 'mock_ref_meter_cabinet',
      },
      med_ref_roof: {
        media_id: 'med_ref_roof',
        kind: 'image',
        mime_type: 'image/svg+xml',
        url: MOCK_REF_ROOF_SVG,
        thumbnail_url: MOCK_REF_ROOF_SVG,
        size_bytes: MOCK_REF_ROOF_SVG.length,
        width: 640,
        height: 420,
        sha256: 'mock_ref_roof',
      },
    },
    onlinePhones: {
      '+4915100001001': {
        phone_number: '+4915100001001',
        display_name: 'Fam. Becker',
        connected_at: isoOffsetHours(-1),
      },
    },
  }
}

class MockStore {
  private snapshot: MockStoreSnapshot
  private channel: BroadcastChannel | null = null
  private messagingListeners = new Set<(phone: string, event: unknown) => void>()
  private platformListeners = new Set<(event: unknown) => void>()

  constructor() {
    this.snapshot = this.load()
    if (typeof BroadcastChannel !== 'undefined') {
      this.channel = new BroadcastChannel(CHANNEL_NAME)
      this.channel.onmessage = (ev: MessageEvent<MockBusMessage>) => {
        const msg = ev.data
        if (!msg || msg.senderId === TAB_ID) return
        if (msg.kind === 'store.sync') {
          this.snapshot = msg.snapshot
        } else if (msg.kind === 'messaging.event') {
          for (const fn of this.messagingListeners) fn(msg.phone, msg.event)
        } else if (msg.kind === 'platform.event') {
          for (const fn of this.platformListeners) fn(msg.event)
        }
      }
    }
  }

  private load(): MockStoreSnapshot {
    try {
      const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY) : null
      if (raw) {
        return JSON.parse(raw) as MockStoreSnapshot
      }
    } catch {
      // Fallback to fresh seed if storage unavailable or corrupted
    }
    const seed = createInitialSnapshot()
    this.persist(seed, false)
    return seed
  }

  private persist(next: MockStoreSnapshot, broadcast = true): void {
    this.snapshot = next
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
      }
    } catch {
      // Ignore quota errors in demo mode
    }
    if (broadcast && this.channel) {
      const msg: MockBusMessage = { kind: 'store.sync', senderId: TAB_ID, snapshot: next }
      this.channel.postMessage(msg)
    }
  }

  getSnapshot(): MockStoreSnapshot {
    return this.snapshot
  }

  mutate(fn: (draft: MockStoreSnapshot) => void): void {
    const draft = structuredClone(this.snapshot)
    fn(draft)
    this.persist(draft, true)
  }

  reset(): void {
    this.persist(createInitialSnapshot(), true)
  }

  emitMessagingEvent(phone: string, event: unknown): void {
    const normalized = normalizePhoneNumber(phone)
    for (const fn of this.messagingListeners) fn(normalized, event)
    if (this.channel) {
      const msg: MockBusMessage = {
        kind: 'messaging.event',
        senderId: TAB_ID,
        phone: normalized,
        event,
      }
      this.channel.postMessage(msg)
    }
  }

  emitPlatformEvent(event: unknown): void {
    for (const fn of this.platformListeners) fn(event)
    if (this.channel) {
      const msg: MockBusMessage = {
        kind: 'platform.event',
        senderId: TAB_ID,
        event,
      }
      this.channel.postMessage(msg)
    }
  }

  onMessagingEvent(fn: (phone: string, event: unknown) => void): () => void {
    this.messagingListeners.add(fn)
    return () => this.messagingListeners.delete(fn)
  }

  onPlatformEvent(fn: (event: unknown) => void): () => void {
    this.platformListeners.add(fn)
    return () => this.platformListeners.delete(fn)
  }
}

export const mockStore = new MockStore()
