/**
 * Live implementation of MessagingClient (Interface 1: Homeowner WhatsApp stand-in).
 * Talks to FastAPI REST (/api/v1/messaging/*, /api/v1/media/upload) and WS (/ws/messaging).
 */

import type {
  DemoHomeownerCasesResponse,
  HomeTourVideoUploadResponse,
  MediaUploadResponse,
  MessageListResponse,
  MessagingClient,
  MessagingClientEvent,
  MessagingEventHandler,
  MessagingServerEvent,
  RegisterMessagingResponse,
  SendMessagePayload,
} from '../contracts'

function makeEventId(): string {
  return `evt_${Math.random().toString(36).slice(2, 10)}`
}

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

export class LiveMessagingClient implements MessagingClient {
  readonly mode = 'live' as const

  private apiBase: string
  private ws: WebSocket | null = null
  private handlers = new Set<MessagingEventHandler>()
  private statusHandlers = new Set<(status: 'connecting' | 'connected' | 'disconnected') => void>()
  private pingInterval: number | null = null
  private reconnectTimer: number | null = null
  private reconnectAttempt = 0
  private shouldReconnect = false
  private lastConn: { phone: string; token: string } | null = null
  private sessionToken: string | null = null
  private outboxQueue: MessagingClientEvent[] = []

  constructor(apiBase = '') {
    this.apiBase = apiBase.replace(/\/$/, '')
  }

  private emitStatus(status: 'connecting' | 'connected' | 'disconnected'): void {
    for (const h of this.statusHandlers) h(status)
  }

  onStatusChange(handler: (status: 'connecting' | 'connected' | 'disconnected') => void): () => void {
    this.statusHandlers.add(handler)
    return () => this.statusHandlers.delete(handler)
  }

  async register(
    phoneNumber: string,
    displayName?: string,
    sessionToken?: string
  ): Promise<RegisterMessagingResponse> {
    const tokenToSend = sessionToken ?? this.sessionToken
    const headers: Record<string, string> = { 'Content-Type': 'application/json' }
    if (tokenToSend) headers['X-Homeowner-Token'] = tokenToSend
    const res = await fetch(`${this.apiBase}/api/v1/messaging/register`, {
      method: 'POST',
      credentials: 'same-origin',
      headers,
      body: JSON.stringify({ phone_number: phoneNumber, display_name: displayName ?? null }),
    })
    if (!res.ok) throw new Error(`Register failed (${res.status}): ${await res.text()}`)
    const data = (await res.json()) as RegisterMessagingResponse
    this.sessionToken = data.session_token
    return data
  }

  async listDemoCases(): Promise<DemoHomeownerCasesResponse> {
    const res = await fetch(`${this.apiBase}/api/v1/messaging/demo-cases`, {
      credentials: 'same-origin',
    })
    if (!res.ok) {
      return { enabled: false, cases: [] }
    }
    return (await res.json()) as DemoHomeownerCasesResponse
  }

  async demoLogin(phoneNumber: string): Promise<RegisterMessagingResponse> {
    const res = await fetch(`${this.apiBase}/api/v1/messaging/demo-login`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phone_number: phoneNumber }),
    })
    if (!res.ok) {
      let detail = await res.text()
      try {
        const parsed = JSON.parse(detail) as { detail?: string }
        if (parsed.detail) detail = parsed.detail
      } catch {
        // Keep raw body
      }
      throw new Error(`Demo login failed (${res.status}): ${detail}`)
    }
    const data = (await res.json()) as RegisterMessagingResponse
    this.sessionToken = data.session_token
    return data
  }

  connect(phoneNumber: string, sessionToken: string): void {
    this.disconnect()
    this.shouldReconnect = true
    this.reconnectAttempt = 0
    this.sessionToken = sessionToken
    this.lastConn = { phone: phoneNumber, token: sessionToken }
    this.openSocket(phoneNumber, sessionToken)
  }

  private openSocket(phoneNumber: string, sessionToken: string): void {
    this.emitStatus('connecting')
    const wsBase = resolveWsBaseUrl(this.apiBase)
    const params = new URLSearchParams({ phone: phoneNumber, token: sessionToken })
    const ws = new WebSocket(`${wsBase}/ws/messaging?${params.toString()}`)
    this.ws = ws

    ws.onopen = () => {
      if (this.ws !== ws) return
      this.reconnectAttempt = 0
      // Flush any frames queued while reconnecting (e.g. during backend reload)
      while (this.outboxQueue.length > 0 && ws.readyState === WebSocket.OPEN) {
        const queued = this.outboxQueue.shift()
        if (queued) ws.send(JSON.stringify(queued))
      }
      if (this.pingInterval !== null) window.clearInterval(this.pingInterval)
      this.pingInterval = window.setInterval(() => {
        this.sendFrame({
          id: makeEventId(),
          type: 'ping',
          ts: new Date().toISOString(),
          payload: {},
        })
      }, 25_000)
    }

    ws.onmessage = (ev) => {
      if (this.ws !== ws) return
      try {
        const parsed = JSON.parse(String(ev.data)) as MessagingServerEvent
        if (parsed.type === 'error' && parsed.payload.code === 'UNAUTHORIZED') {
          this.shouldReconnect = false
        }
        for (const h of this.handlers) h(parsed)
      } catch {
        // Ignore malformed frame
      }
    }

    ws.onclose = (ev) => {
      if (this.ws !== ws) return
      if (this.pingInterval !== null) {
        window.clearInterval(this.pingInterval)
        this.pingInterval = null
      }
      if (ev.code === 4401) {
        this.shouldReconnect = false
        this.emitStatus('disconnected')
        return
      }
      if (this.shouldReconnect && this.lastConn) {
        this.emitStatus('connecting')
        const { phone, token } = this.lastConn
        const baseDelay = Math.min(30_000, 1000 * Math.pow(2, this.reconnectAttempt))
        this.reconnectAttempt = Math.min(this.reconnectAttempt + 1, 6)
        const jitter = Math.round(Math.random() * 400)
        this.reconnectTimer = window.setTimeout(() => this.openSocket(phone, token), baseDelay + jitter)
      } else {
        this.emitStatus('disconnected')
      }
    }
  }

  disconnect(): void {
    this.shouldReconnect = false
    this.reconnectAttempt = 0
    this.outboxQueue = []
    if (this.pingInterval !== null) {
      window.clearInterval(this.pingInterval)
      this.pingInterval = null
    }
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    if (this.ws) {
      const socket = this.ws
      this.ws = null
      socket.close()
    }
    this.emitStatus('disconnected')
  }

  private authHeaders(): Record<string, string> {
    return this.sessionToken ? { 'X-Homeowner-Token': this.sessionToken } : {}
  }

  async getMessages(
    threadId: string,
    opts?: { before?: string; limit?: number }
  ): Promise<MessageListResponse> {
    const params = new URLSearchParams()
    if (opts?.before) params.set('before', opts.before)
    if (opts?.limit) params.set('limit', String(opts.limit))
    const qs = params.toString()
    const res = await fetch(
      `${this.apiBase}/api/v1/messaging/threads/${encodeURIComponent(threadId)}/messages${qs ? `?${qs}` : ''}`,
      {
        credentials: 'same-origin',
        headers: this.authHeaders(),
      }
    )
    if (!res.ok) throw new Error(`Fetch messages failed (${res.status})`)
    return (await res.json()) as MessageListResponse
  }

  async uploadMedia(file: File, threadId?: string): Promise<MediaUploadResponse> {
    const form = new FormData()
    form.append('file', file)
    if (threadId) form.append('thread_id', threadId)
    const res = await fetch(`${this.apiBase}/api/v1/media/upload`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: this.authHeaders(),
      body: form,
    })
    if (!res.ok) throw new Error(`Upload failed (${res.status}): ${await res.text()}`)
    return (await res.json()) as MediaUploadResponse
  }

  uploadHomeTourVideo(
    threadId: string,
    file: File,
    opts?: {
      zoneName?: string
      note?: string
      onProgress?: (percent: number) => void
    }
  ): Promise<HomeTourVideoUploadResponse> {
    const url = `${this.apiBase}/api/v1/messaging/threads/${encodeURIComponent(threadId)}/home-tour-video`
    const form = new FormData()
    form.append('file', file)
    form.append('zone_name', opts?.zoneName?.trim() || 'Solar Installation Room')
    if (opts?.note?.trim()) {
      form.append('note', opts.note.trim())
    }

    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open('POST', url, true)
      xhr.withCredentials = true
      if (this.sessionToken) {
        xhr.setRequestHeader('X-Homeowner-Token', this.sessionToken)
      }

      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && ev.total > 0) {
          opts?.onProgress?.(Math.min(100, Math.round((ev.loaded / ev.total) * 100)))
        }
      }

      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          opts?.onProgress?.(100)
          try {
            resolve(JSON.parse(xhr.responseText) as HomeTourVideoUploadResponse)
          } catch {
            reject(new Error('Invalid response from home tour video upload'))
          }
          return
        }
        let detail = xhr.responseText || `Upload failed (${xhr.status})`
        try {
          const parsed = JSON.parse(xhr.responseText) as { detail?: string }
          if (parsed.detail) detail = parsed.detail
        } catch {
          // Keep raw error text
        }
        reject(new Error(detail))
      }

      xhr.onerror = () => {
        reject(new Error('Network error while uploading home tour video'))
      }

      xhr.send(form)
    })
  }

  sendMessage(payload: SendMessagePayload): void {
    this.sendFrame({
      id: makeEventId(),
      type: 'message.send',
      ts: new Date().toISOString(),
      payload,
    })
  }

  markRead(threadId: string, lastReadMessageId: string): void {
    this.sendFrame({
      id: makeEventId(),
      type: 'message.read',
      ts: new Date().toISOString(),
      payload: { thread_id: threadId, last_read_message_id: lastReadMessageId },
    })
  }

  setTyping(threadId: string, isTyping: boolean): void {
    this.sendFrame({
      id: makeEventId(),
      type: 'typing.update',
      ts: new Date().toISOString(),
      payload: { thread_id: threadId, is_typing: isTyping },
    })
  }

  onEvent(handler: MessagingEventHandler): () => void {
    this.handlers.add(handler)
    return () => this.handlers.delete(handler)
  }

  private sendFrame(frame: MessagingClientEvent): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(frame))
      return
    }
    // Queue user messages so they are never silently dropped during a brief WS reconnect.
    if (frame.type === 'message.send' || frame.type === 'message.read') {
      this.outboxQueue.push(frame)
    }
  }
}
