/**
 * Live implementation of MessagingClient (Interface 1: Homeowner WhatsApp stand-in).
 * Talks to FastAPI REST (/api/v1/messaging/*, /api/v1/media/upload) and WS (/ws/messaging).
 */

import type {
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
  private pingInterval: number | null = null
  private reconnectTimer: number | null = null
  private shouldReconnect = false
  private lastConn: { phone: string; token: string } | null = null
  private outboxQueue: MessagingClientEvent[] = []

  constructor(apiBase = '') {
    this.apiBase = apiBase.replace(/\/$/, '')
  }

  async register(phoneNumber: string, displayName?: string): Promise<RegisterMessagingResponse> {
    const res = await fetch(`${this.apiBase}/api/v1/messaging/register`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phone_number: phoneNumber, display_name: displayName ?? null }),
    })
    if (!res.ok) throw new Error(`Register failed (${res.status}): ${await res.text()}`)
    return (await res.json()) as RegisterMessagingResponse
  }

  connect(phoneNumber: string, sessionToken: string): void {
    this.disconnect()
    this.shouldReconnect = true
    this.lastConn = { phone: phoneNumber, token: sessionToken }
    this.openSocket(phoneNumber, sessionToken)
  }

  private openSocket(phoneNumber: string, sessionToken: string): void {
    const wsBase = resolveWsBaseUrl(this.apiBase)
    const params = new URLSearchParams({ phone: phoneNumber, token: sessionToken })
    const ws = new WebSocket(`${wsBase}/ws/messaging?${params.toString()}`)
    this.ws = ws

    ws.onopen = () => {
      // Flush any frames queued while reconnecting (e.g. during backend reload)
      while (this.outboxQueue.length > 0 && ws.readyState === WebSocket.OPEN) {
        const queued = this.outboxQueue.shift()
        if (queued) ws.send(JSON.stringify(queued))
      }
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
      try {
        const parsed = JSON.parse(String(ev.data)) as MessagingServerEvent
        for (const h of this.handlers) h(parsed)
      } catch {
        // Ignore malformed frame
      }
    }

    ws.onclose = () => {
      if (this.pingInterval !== null) {
        window.clearInterval(this.pingInterval)
        this.pingInterval = null
      }
      if (this.shouldReconnect && this.lastConn) {
        const { phone, token } = this.lastConn
        this.reconnectTimer = window.setTimeout(() => this.openSocket(phone, token), 2000)
      }
    }
  }

  disconnect(): void {
    this.shouldReconnect = false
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
      this.ws.close()
      this.ws = null
    }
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
      `${this.apiBase}/api/v1/messaging/threads/${encodeURIComponent(threadId)}/messages${qs ? `?${qs}` : ''}`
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
      body: form,
    })
    if (!res.ok) throw new Error(`Upload failed (${res.status}): ${await res.text()}`)
    return (await res.json()) as MediaUploadResponse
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
