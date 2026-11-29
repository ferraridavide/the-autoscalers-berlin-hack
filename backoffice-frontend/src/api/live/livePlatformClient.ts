/**
 * Live implementation of PlatformClient (Interface 2: Auditor / Installer Platform).
 * Talks to FastAPI REST (/api/v1/audits/*) and optional WS (/ws/platform).
 */

import { getStoredAuthToken, notifyUnauthorized } from '../authClient'
import type {
  AttachmentRole,
  AuditDetail,
  AuditExportPayload,
  AuditListQuery,
  AuditListResponse,
  AuditSessionState,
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
  ServiceApiKeyListResponse,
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
      credentials: 'same-origin',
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

  async exportAudit(auditId: string): Promise<AuditExportPayload> {
    return this.request<AuditExportPayload>(`/api/v1/audits/${encodeURIComponent(auditId)}/export`)
  }

  async listExportApiKeys(): Promise<ServiceApiKeyListResponse> {
    return this.request<ServiceApiKeyListResponse>('/api/v1/export-api/keys')
  }

  async createExportApiKey(serviceName: string): Promise<CreateServiceApiKeyResponse> {
    return this.request<CreateServiceApiKeyResponse>('/api/v1/export-api/keys', {
      method: 'POST',
      body: JSON.stringify({ service_name: serviceName }),
    })
  }

  async rotateExportApiKey(keyId: string): Promise<CreateServiceApiKeyResponse> {
    return this.request<CreateServiceApiKeyResponse>(
      `/api/v1/export-api/keys/${encodeURIComponent(keyId)}/rotate`,
      {
        method: 'POST',
      }
    )
  }

  async revokeExportApiKey(keyId: string): Promise<{ ok: true; key_id: string }> {
    return this.request<{ ok: true; key_id: string }>(
      `/api/v1/export-api/keys/${encodeURIComponent(keyId)}`,
      {
        method: 'DELETE',
      }
    )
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

  async dismissFlag(auditId: string, flagId: string): Promise<AuditDetail> {
    return this.request<AuditDetail>(
      `/api/v1/audits/${encodeURIComponent(auditId)}/flags/${encodeURIComponent(flagId)}/dismiss`,
      {
        method: 'POST',
      }
    )
  }

  async uploadItemPhoto(
    auditId: string,
    itemId: string,
    req: { media_id: string; note?: string | null }
  ): Promise<AuditDetail> {
    return this.request<AuditDetail>(
      `/api/v1/audits/${encodeURIComponent(auditId)}/items/${encodeURIComponent(itemId)}/photo`,
      {
        method: 'POST',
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
    const qs = params.toString() ? `?${params.toString()}` : ''
    const url = `${wsBase}/ws/platform${qs}`

    let closed = false
    let ws: WebSocket | null = null
    let pingTimer: number | null = null
    let reconnectTimer: number | null = null
    let reconnectAttempt = 0

    const clearTimers = () => {
      if (pingTimer !== null) {
        window.clearInterval(pingTimer)
        pingTimer = null
      }
      if (reconnectTimer !== null) {
        window.clearTimeout(reconnectTimer)
        reconnectTimer = null
      }
    }

    const openSocket = () => {
      if (closed) return
      // Relies on the HttpOnly `rsc_session` cookie (set on login & /auth/me) instead of ?token= query strings.
      const socket = new WebSocket(url)
      ws = socket

      socket.onopen = () => {
        if (ws !== socket || closed) return
        reconnectAttempt = 0
        if (pingTimer !== null) window.clearInterval(pingTimer)
        pingTimer = window.setInterval(() => {
          if (socket.readyState === WebSocket.OPEN) {
            socket.send(
              JSON.stringify({
                id: `evt_${Math.random().toString(36).slice(2, 10)}`,
                type: 'ping',
                ts: new Date().toISOString(),
                payload: {},
              })
            )
          }
        }, 25_000)
      }

      socket.onmessage = (ev) => {
        if (ws !== socket || closed) return
        try {
          const parsed = JSON.parse(String(ev.data)) as
            | PlatformServerEvent
            | { type?: string; payload?: { code?: string } }
          if (parsed.type === 'pong') return
          if (
            parsed.type === 'error' &&
            parsed.payload &&
            'code' in parsed.payload &&
            parsed.payload.code === 'UNAUTHORIZED'
          ) {
            closed = true
            clearTimers()
            notifyUnauthorized()
            socket.close()
            return
          }
          handler(parsed as PlatformServerEvent)
        } catch {
          // Ignore malformed frame
        }
      }

      socket.onclose = (ev) => {
        if (ws !== socket) return
        if (pingTimer !== null) {
          window.clearInterval(pingTimer)
          pingTimer = null
        }
        if (ev.code === 4401) {
          closed = true
          clearTimers()
          notifyUnauthorized()
          return
        }
        if (!closed) {
          const baseDelay = Math.min(30_000, 1000 * Math.pow(2, reconnectAttempt))
          reconnectAttempt = Math.min(reconnectAttempt + 1, 6)
          const jitter = Math.round(Math.random() * 400)
          reconnectTimer = window.setTimeout(openSocket, baseDelay + jitter)
        }
      }
    }

    openSocket()

    return () => {
      closed = true
      clearTimers()
      if (ws) {
        ws.close()
        ws = null
      }
    }
  }
}
