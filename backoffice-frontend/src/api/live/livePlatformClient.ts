/**
 * Live implementation of PlatformClient (Interface 2: Auditor / Installer Platform).
 * Talks to FastAPI REST (/api/v1/audits/*) and optional WS (/ws/platform).
 */

import { getStoredAuthToken, notifyUnauthorized } from '../authClient'
import type {
  AttachmentRole,
  AuditDetail,
  AuditListQuery,
  AuditListResponse,
  AuditSessionState,
  ChatMessage,
  CreateAuditRequest,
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
  UpdateAuditRequest,
} from '../contracts'

function resolveWsBaseUrl(apiBase: string): string {
  const envWs = import.meta.env.VITE_WS_BASE_URL as string | undefined
  if (envWs) return envWs.replace(/\/$/, '')
  if (apiBase.startsWith('http://')) return apiBase.replace(/^http:\/\//, 'ws://').replace(/\/$/, '')
  if (apiBase.startsWith('https://')) {
    return apiBase.replace(/^https:\/\//, 'wss://').replace(/\/$/, '')
  }
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${window.location.host}`
}

export class LivePlatformClient implements PlatformClient {
  readonly mode = 'live' as const

  private apiBase: string

  constructor(apiBase = '') {
    this.apiBase = apiBase.replace(/\/$/, '')
  }

  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    const token = getStoredAuthToken()
    const authHeader: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {}
    const res = await fetch(`${this.apiBase}${path}`, {
      ...init,
      headers: {
        'Content-Type': 'application/json',
        ...authHeader,
        ...(init?.headers ?? {}),
      },
    })
    if (res.status === 401) {
      notifyUnauthorized()
    }
    if (!res.ok) {
      throw new Error(`API ${init?.method ?? 'GET'} ${path} failed (${res.status}): ${await res.text()}`)
    }
    return (await res.json()) as T
  }

  async listAudits(query: AuditListQuery = {}): Promise<AuditListResponse> {
    const params = new URLSearchParams()
    if (query.status) params.set('status', query.status)
    if (query.sort) params.set('sort', query.sort)
    if (query.search) params.set('search', query.search)
    const qs = params.toString()
    return this.request<AuditListResponse>(`/api/v1/audits${qs ? `?${qs}` : ''}`)
  }

  async createAudit(req: CreateAuditRequest): Promise<AuditDetail> {
    return this.request<AuditDetail>('/api/v1/audits', {
      method: 'POST',
      body: JSON.stringify(req),
    })
  }

  async uploadMedia(
    file: File,
    opts?: { role?: AttachmentRole; uploadedBy?: SenderRole }
  ): Promise<MediaUploadResponse> {
    const token = getStoredAuthToken()
    const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {}
    const form = new FormData()
    form.append('file', file)
    if (opts?.role) form.append('role', opts.role)
    if (opts?.uploadedBy) form.append('uploaded_by', opts.uploadedBy)

    const res = await fetch(`${this.apiBase}/api/v1/media/upload`, {
      method: 'POST',
      headers,
      body: form,
    })
    if (res.status === 401) {
      notifyUnauthorized()
    }
    if (!res.ok) {
      throw new Error(`Upload failed (${res.status}): ${await res.text()}`)
    }
    return (await res.json()) as MediaUploadResponse
  }

  async listOnlinePhones(): Promise<OnlinePhonesResponse> {
    return this.request<OnlinePhonesResponse>('/api/v1/messaging/online-phones')
  }

  async getAudit(auditId: string): Promise<AuditDetail> {
    return this.request<AuditDetail>(`/api/v1/audits/${encodeURIComponent(auditId)}`)
  }

  async getAuditState(auditId: string): Promise<AuditSessionState> {
    return this.request<AuditSessionState>(`/api/v1/audits/${encodeURIComponent(auditId)}/state`)
  }

  async updateAudit(auditId: string, req: UpdateAuditRequest): Promise<AuditDetail> {
    return this.request<AuditDetail>(`/api/v1/audits/${encodeURIComponent(auditId)}`, {
      method: 'PATCH',
      body: JSON.stringify(req),
    })
  }

  async patchItem(auditId: string, itemId: string, req: PatchItemRequest): Promise<AuditDetail> {
    return this.request<AuditDetail>(
      `/api/v1/audits/${encodeURIComponent(auditId)}/items/${encodeURIComponent(itemId)}`,
      {
        method: 'PATCH',
        body: JSON.stringify(req),
      }
    )
  }

  async requestMore(auditId: string, req: RequestMoreRequest): Promise<AuditDetail> {
    return this.request<AuditDetail>(
      `/api/v1/audits/${encodeURIComponent(auditId)}/request-more`,
      {
        method: 'POST',
        body: JSON.stringify(req),
      }
    )
  }

  async sendMessage(auditId: string, req: SendInstallerMessageRequest): Promise<ChatMessage> {
    return this.request<ChatMessage>(`/api/v1/audits/${encodeURIComponent(auditId)}/messages`, {
      method: 'POST',
      body: JSON.stringify(req),
    })
  }

  async nudgeHomeowner(auditId: string, req: NudgeRequest): Promise<{ ok: true }> {
    return this.request<{ ok: true }>(`/api/v1/audits/${encodeURIComponent(auditId)}/nudge`, {
      method: 'POST',
      body: JSON.stringify(req),
    })
  }

  async submitDecision(auditId: string, req: DecisionRequest): Promise<AuditDetail> {
    return this.request<AuditDetail>(`/api/v1/audits/${encodeURIComponent(auditId)}/decision`, {
      method: 'POST',
      body: JSON.stringify(req),
    })
  }

  async revertDecision(auditId: string): Promise<AuditDetail> {
    return this.request<AuditDetail>(
      `/api/v1/audits/${encodeURIComponent(auditId)}/decision/revert`,
      { method: 'POST' }
    )
  }

  subscribe(handler: PlatformEventHandler, auditId?: string): () => void {
    const wsBase = resolveWsBaseUrl(this.apiBase)
    const params = new URLSearchParams()
    if (auditId) params.set('audit_id', auditId)
    const token = getStoredAuthToken()
    if (token) params.set('token', token)
    const qs = params.toString() ? `?${params.toString()}` : ''
    const ws = new WebSocket(`${wsBase}/ws/platform${qs}`)
    ws.onmessage = (ev) => {
      try {
        const parsed = JSON.parse(String(ev.data)) as
          | PlatformServerEvent
          | { type?: string; payload?: { code?: string } }
        if (parsed.type === 'error' && parsed.payload && 'code' in parsed.payload && parsed.payload.code === 'UNAUTHORIZED') {
          notifyUnauthorized()
          return
        }
        handler(parsed as PlatformServerEvent)
      } catch {
        // Ignore malformed frame
      }
    }
    ws.onclose = (ev) => {
      if (ev.code === 4401) {
        notifyUnauthorized()
      }
    }
    return () => ws.close()
  }
}
