import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  createMessagingClient,
  getApiMode,
  mockStore,
  normalizePhoneNumber,
  setApiMode,
  type ApiMode,
  type ChatAttachment,
  type DemoHomeownerCase,
  type HomeTourVideoUploadResponse,
  type MediaUploadResponse,
  type MessagingClient,
  type MessagingServerEvent,
  type ThreadSummary,
} from '../api'
import type { AgentTypingState, ConnectionStatus, IncomingToast, UiChatMessage } from './types'

const SESSION_STORAGE_KEY = 'rsc_messaging_session_v1'
const AUTOPLAY_STORAGE_KEY = 'rsc_messaging_autoplay_voice_v1'

function loadAutoPlayPref(): boolean {
  try {
    const raw = window.localStorage.getItem(AUTOPLAY_STORAGE_KEY)
    return raw === null ? true : raw === 'true'
  } catch {
    return true
  }
}

function summarizeMessagePreview(msg: {
  text?: string | null
  attachments?: Array<{ kind: string }>
}): string {
  if (msg.text?.trim()) return msg.text.trim()
  const atts = msg.attachments ?? []
  if (atts.some((a) => a.kind === 'audio')) return '🎤 Voice instruction'
  if (atts.some((a) => a.kind === 'image')) return '📷 Photo attachment'
  if (atts.length > 0) return '📎 Attachment'
  return 'New message'
}

interface PersistedSession {
  phoneNumber: string
  displayName: string
  sessionToken: string
  homeownerId: string
}

function loadPersistedSession(): PersistedSession | null {
  try {
    const raw = window.sessionStorage.getItem(SESSION_STORAGE_KEY)
    if (!raw) return null
    return JSON.parse(raw) as PersistedSession
  } catch {
    return null
  }
}

function savePersistedSession(session: PersistedSession | null): void {
  try {
    if (!session) {
      window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
    } else {
      window.sessionStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(session))
    }
  } catch {
    // Ignore storage errors
  }
}

const DELIVERY_STATUS_RANK: Record<string, number> = {
  sending: 0,
  sent: 1,
  processing: 2,
  delivered: 3,
  read: 4,
}

function pickNewerDeliveryStatus(
  existing: UiChatMessage['delivery_status'],
  incoming: UiChatMessage['delivery_status']
): UiChatMessage['delivery_status'] {
  if (incoming === 'failed' || existing === 'failed') return incoming
  const existingRank = DELIVERY_STATUS_RANK[existing] ?? -1
  const incomingRank = DELIVERY_STATUS_RANK[incoming] ?? -1
  return incomingRank >= existingRank ? incoming : existing
}

function mergeHistoryMessages(
  existing: UiChatMessage[],
  serverHistory: UiChatMessage[]
): UiChatMessage[] {
  // Server history is already in canonical DB `seq` order.
  // Preserve that order and append any in-flight optimistic/live messages not yet in history.
  const result: UiChatMessage[] = []
  const seenIds = new Set<string>()
  const seenClientIds = new Set<string>()

  const existingById = new Map<string, UiChatMessage>()
  for (const m of existing) existingById.set(m.message_id, m)

  for (const msg of serverHistory) {
    const prev = existingById.get(msg.message_id)
    result.push(
      prev
        ? {
            ...prev,
            ...msg,
            delivery_status: pickNewerDeliveryStatus(prev.delivery_status, msg.delivery_status),
            photo_verdict: msg.photo_verdict ?? prev.photo_verdict,
            photo_verdict_reason: msg.photo_verdict_reason ?? prev.photo_verdict_reason,
          }
        : msg
    )
    seenIds.add(msg.message_id)
    if (msg.client_msg_id) seenClientIds.add(msg.client_msg_id)
  }

  for (const msg of existing) {
    if (seenIds.has(msg.message_id)) continue
    if (msg.client_msg_id && seenClientIds.has(msg.client_msg_id)) continue
    result.push(msg)
  }
  return result
}

function appendOrUpdateLiveMessage(
  existing: UiChatMessage[],
  incoming: UiChatMessage
): UiChatMessage[] {
  // Update in-place if this message_id or client_msg_id is already present (e.g. STT transcript sync).
  const idx = existing.findIndex(
    (m) =>
      m.message_id === incoming.message_id ||
      (incoming.client_msg_id != null &&
        (m.client_msg_id === incoming.client_msg_id || m.message_id === incoming.client_msg_id))
  )
  if (idx >= 0) {
    const next = [...existing]
    next[idx] = { ...next[idx], ...incoming }
    return next
  }
  // Never re-sort live arrivals by client-vs-server timestamps; append in real arrival order.
  return [...existing, incoming]
}

function upsertThread(list: ThreadSummary[], thread: ThreadSummary): ThreadSummary[] {
  const idx = list.findIndex((t) => t.thread_id === thread.thread_id)
  const next = idx >= 0 ? list.map((t, i) => (i === idx ? { ...t, ...thread } : t)) : [thread, ...list]
  return next.sort((a, b) => {
    const aTime = Date.parse(a.last_message_at ?? '') || 0
    const bTime = Date.parse(b.last_message_at ?? '') || 0
    return bTime - aTime
  })
}

export function useMessagingSession() {
  const [apiMode, setApiModeState] = useState<ApiMode>(() => getApiMode())
  const [session, setSession] = useState<PersistedSession | null>(() => loadPersistedSession())
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>('disconnected')
  const [threads, setThreads] = useState<ThreadSummary[]>([])
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null)
  const [messagesByThread, setMessagesByThread] = useState<Record<string, UiChatMessage[]>>({})
  const [loadingMessagesThreadId, setLoadingMessagesThreadId] = useState<string | null>(null)
  const [typingByThread, setTypingByThread] = useState<Record<string, AgentTypingState>>({})
  const [toasts, setToasts] = useState<IncomingToast[]>([])
  const [errorBanner, setErrorBanner] = useState<string | null>(null)
  const [isRegistering, setIsRegistering] = useState(false)
  const [isStartingAudit, setIsStartingAudit] = useState(false)
  const [demoCases, setDemoCases] = useState<DemoHomeownerCase[]>([])
  const [loadingDemoCases, setLoadingDemoCases] = useState(false)
  const [autoPlayVoice, setAutoPlayVoice] = useState<boolean>(() => loadAutoPlayPref())

  const toggleAutoPlayVoice = useCallback(() => {
    setAutoPlayVoice((prev) => {
      const next = !prev
      try {
        window.localStorage.setItem(AUTOPLAY_STORAGE_KEY, String(next))
      } catch {
        // Ignore storage errors
      }
      return next
    })
  }, [])

  const clientRef = useRef<MessagingClient | null>(null)
  const serverClockOffsetMsRef = useRef<number>(0)
  const activeThreadIdRef = useRef<string | null>(activeThreadId)
  activeThreadIdRef.current = activeThreadId
  const loadSeqRef = useRef<number>(0)
  const latestThreadLoadSeqRef = useRef<Record<string, number>>({})

  const loadThreadMessages = useCallback(async (threadId: string) => {
    const client = clientRef.current
    if (!client) return
    const reqSeq = ++loadSeqRef.current
    latestThreadLoadSeqRef.current[threadId] = reqSeq
    setLoadingMessagesThreadId(threadId)
    try {
      const res = await client.getMessages(threadId)
      if (
        clientRef.current !== client ||
        latestThreadLoadSeqRef.current[threadId] !== reqSeq
      ) {
        return
      }
      setMessagesByThread((prev) => ({
        ...prev,
        [threadId]: mergeHistoryMessages(prev[threadId] ?? [], res.messages),
      }))
      if (activeThreadIdRef.current === threadId) {
        const lastMsg = res.messages[res.messages.length - 1]
        if (lastMsg && lastMsg.sender.role !== 'homeowner') {
          client.markRead(threadId, lastMsg.message_id)
        }
        setThreads((prev) =>
          prev.map((t) => (t.thread_id === threadId ? { ...t, unread_count: 0 } : t))
        )
      }
    } catch (err) {
      if (
        clientRef.current !== client ||
        latestThreadLoadSeqRef.current[threadId] !== reqSeq
      ) {
        return
      }
      setErrorBanner(err instanceof Error ? err.message : 'Failed to load messages')
    } finally {
      if (latestThreadLoadSeqRef.current[threadId] === reqSeq) {
        setLoadingMessagesThreadId((curr) => (curr === threadId ? null : curr))
      }
    }
  }, [])

  // Handle incoming WS events
  const handleServerEvent = useCallback(
    (event: MessagingServerEvent) => {
      switch (event.type) {
        case 'session.connected': {
          const serverMs = Date.parse(event.payload.server_time)
          if (Number.isFinite(serverMs)) {
            serverClockOffsetMsRef.current = serverMs - Date.now()
          }
          setConnectionStatus('connected')
          setTypingByThread({})
          setErrorBanner(null)
          const sorted = [...event.payload.threads].sort((a, b) => {
            const aTime = Date.parse(a.last_message_at ?? '') || 0
            const bTime = Date.parse(b.last_message_at ?? '') || 0
            return bTime - aTime
          })
          setThreads(sorted)
          if (sorted.length > 0 && !activeThreadIdRef.current) {
            const firstId = sorted[0].thread_id
            activeThreadIdRef.current = firstId
            setActiveThreadId(firstId)
            void loadThreadMessages(firstId)
          } else if (activeThreadIdRef.current) {
            void loadThreadMessages(activeThreadIdRef.current)
          }
          break
        }

        case 'notification.incoming_audit': {
          const { thread, title, body } = event.payload
          setThreads((prev) => upsertThread(prev, thread))
          setToasts((prev) => [
            {
              id: event.id,
              thread,
              title,
              body,
              receivedAt: event.ts,
            },
            ...prev.slice(0, 3),
          ])
          break
        }

        case 'message.ack': {
          const { client_msg_id, message_id, thread_id, delivery_status } = event.payload
          setMessagesByThread((prev) => {
            const list = prev[thread_id] ?? []
            const updated = list.map((m) =>
              m.client_msg_id === client_msg_id || m.message_id === client_msg_id
                ? { ...m, message_id, delivery_status, created_at: event.ts || m.created_at }
                : m
            )
            return { ...prev, [thread_id]: updated }
          })
          break
        }

        case 'message.received': {
          const msg: UiChatMessage = { ...event.payload.message, isLiveArrival: true }
          const isActive = activeThreadIdRef.current === msg.thread_id
          setMessagesByThread((prev) => ({
            ...prev,
            [msg.thread_id]: appendOrUpdateLiveMessage(prev[msg.thread_id] ?? [], msg),
          }))
          setThreads((prev) => {
            const existing = prev.find((t) => t.thread_id === msg.thread_id)
            const preview = summarizeMessagePreview(msg)
            if (!existing) return prev
            return upsertThread(prev, {
              ...existing,
              last_message_preview: preview,
              last_message_at: msg.created_at,
              unread_count:
                isActive || msg.sender.role === 'homeowner' ? 0 : (existing.unread_count ?? 0) + 1,
            })
          })
          if (isActive && msg.sender.role !== 'homeowner') {
            clientRef.current?.markRead(msg.thread_id, msg.message_id)
          }
          break
        }

        case 'message.status': {
          const { thread_id, message_id, delivery_status, photo_verdict, reason } = event.payload
          setMessagesByThread((prev) => {
            const list = prev[thread_id] ?? []
            return {
              ...prev,
              [thread_id]: list.map((m) =>
                m.message_id === message_id
                  ? {
                      ...m,
                      delivery_status,
                      photo_verdict: photo_verdict ?? m.photo_verdict,
                      photo_verdict_reason: reason ?? m.photo_verdict_reason,
                    }
                  : m
              ),
            }
          })
          break
        }

        case 'agent.typing': {
          const { thread_id, is_typing, status_hint } = event.payload
          setTypingByThread((prev) => ({
            ...prev,
            [thread_id]: { isTyping: is_typing, statusHint: status_hint },
          }))
          break
        }

        case 'thread.updated': {
          const { thread_id, status, home_tour_status, completed_points, total_points } =
            event.payload
          setThreads((prev) =>
            prev.map((t) =>
              t.thread_id === thread_id
                ? {
                    ...t,
                    status,
                    home_tour_status: home_tour_status ?? t.home_tour_status,
                    completed_points,
                    total_points,
                  }
                : t
            )
          )
          break
        }

        case 'error': {
          setErrorBanner(`${event.payload.code}: ${event.payload.message}`)
          break
        }

        case 'pong':
          break
      }
    },
    [loadThreadMessages]
  )

  // Fetch allowlisted test-case demo accounts when on the login screen
  useEffect(() => {
    if (session) return
    let cancelled = false
    const client = createMessagingClient(apiMode)
    if (!client.listDemoCases) {
      setDemoCases([])
      return
    }
    setLoadingDemoCases(true)
    void client
      .listDemoCases()
      .then((res) => {
        if (!cancelled) {
          setDemoCases(res.enabled ? res.cases : [])
        }
      })
      .catch(() => {
        if (!cancelled) setDemoCases([])
      })
      .finally(() => {
        if (!cancelled) setLoadingDemoCases(false)
      })
    return () => {
      cancelled = true
    }
  }, [session, apiMode])

  // Connect / reconnect when session or apiMode changes
  useEffect(() => {
    if (!session) {
      setConnectionStatus('disconnected')
      return
    }

    const client = createMessagingClient(apiMode)
    clientRef.current = client
    setConnectionStatus('connecting')
    const unsub = client.onEvent(handleServerEvent)
    const unsubStatus = client.onStatusChange?.((status) => {
      setConnectionStatus(status)
    })

    let cancelled = false
    void (async () => {
      try {
        // Ensure registration is valid in the active client (especially after reload or mode switch)
        const reg = await client.register(
          session.phoneNumber,
          session.displayName,
          session.sessionToken
        )
        if (cancelled) return
        setThreads(reg.threads)
        client.connect(reg.phone_number, reg.session_token)
      } catch (err) {
        if (cancelled) return
        setConnectionStatus('disconnected')
        setErrorBanner(
          err instanceof Error
            ? `Connection failed (${apiMode} mode): ${err.message}`
            : 'Failed to connect'
        )
      }
    })()

    return () => {
      cancelled = true
      unsub()
      unsubStatus?.()
      client.disconnect()
      if (clientRef.current === client) {
        clientRef.current = null
      }
    }
  }, [session, apiMode, handleServerEvent])

  const loginWithDemoCase = useCallback(
    async (rawPhone: string) => {
      const normalized = normalizePhoneNumber(rawPhone)
      setIsRegistering(true)
      setErrorBanner(null)
      try {
        const tempClient = createMessagingClient(apiMode)
        const res = tempClient.demoLogin
          ? await tempClient.demoLogin(normalized)
          : await tempClient.register(normalized)
        const nextSession: PersistedSession = {
          phoneNumber: res.phone_number,
          displayName: res.display_name || `Homeowner ${res.phone_number.slice(-4)}`,
          sessionToken: res.session_token,
          homeownerId: res.homeowner_id,
        }
        savePersistedSession(nextSession)
        setThreads(res.threads)
        setActiveThreadId(res.threads[0]?.thread_id ?? null)
        setSession(nextSession)
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : 'Failed to sign in to test case')
      } finally {
        setIsRegistering(false)
      }
    },
    [apiMode]
  )

  const loginWithPhone = useCallback(
    async (rawPhone: string, displayName?: string) => {
      const normalized = normalizePhoneNumber(rawPhone)
      if (!normalized || normalized.length < 4) {
        setErrorBanner('Please enter a valid phone number (at least 4 digits).')
        return
      }
      // If the entered phone matches one of the allowlisted demo test cases, use demoLogin seamlessly.
      if (demoCases.some((c) => normalizePhoneNumber(c.phone_number) === normalized)) {
        await loginWithDemoCase(normalized)
        return
      }
      setIsRegistering(true)
      setErrorBanner(null)
      try {
        const tempClient = createMessagingClient(apiMode)
        const res = await tempClient.register(normalized, displayName?.trim() || undefined)
        const nextSession: PersistedSession = {
          phoneNumber: res.phone_number,
          displayName: res.display_name || displayName?.trim() || `Homeowner ${res.phone_number.slice(-4)}`,
          sessionToken: res.session_token,
          homeownerId: res.homeowner_id,
        }
        savePersistedSession(nextSession)
        setThreads(res.threads)
        setActiveThreadId(res.threads[0]?.thread_id ?? null)
        setSession(nextSession)
      } catch (err) {
        setErrorBanner(err instanceof Error ? err.message : 'Failed to register phone number')
      } finally {
        setIsRegistering(false)
      }
    },
    [apiMode, demoCases, loginWithDemoCase]
  )

  const logout = useCallback(() => {
    loadSeqRef.current += 1
    latestThreadLoadSeqRef.current = {}
    activeThreadIdRef.current = null
    clientRef.current?.disconnect()
    savePersistedSession(null)
    setSession(null)
    setThreads([])
    setActiveThreadId(null)
    setMessagesByThread({})
    setTypingByThread({})
    setToasts([])
    setErrorBanner(null)
    setConnectionStatus('disconnected')
  }, [])

  const switchApiMode = useCallback((nextMode: ApiMode) => {
    loadSeqRef.current += 1
    latestThreadLoadSeqRef.current = {}
    activeThreadIdRef.current = null
    setApiMode(nextMode)
    setApiModeState(nextMode)
    setThreads([])
    setActiveThreadId(null)
    setMessagesByThread({})
    setTypingByThread({})
    setErrorBanner(null)
  }, [])

  const selectThread = useCallback(
    (threadId: string | null) => {
      activeThreadIdRef.current = threadId
      setActiveThreadId(threadId)
      if (threadId) {
        setToasts((prev) => prev.filter((t) => t.thread.thread_id !== threadId))
        void loadThreadMessages(threadId)
      }
    },
    [loadThreadMessages]
  )

  const uploadMedia = useCallback(
    async (file: File, threadId?: string): Promise<MediaUploadResponse> => {
      const client = clientRef.current
      if (!client) throw new Error('Not connected')
      return client.uploadMedia(file, threadId)
    },
    []
  )

  const uploadHomeTourVideo = useCallback(
    async (
      threadId: string,
      file: File,
      opts?: {
        zoneName?: string
        note?: string
        onProgress?: (percent: number) => void
      }
    ): Promise<HomeTourVideoUploadResponse> => {
      const client = clientRef.current
      if (!client) throw new Error('Not connected')
      const res = await client.uploadHomeTourVideo(threadId, file, opts)
      setMessagesByThread((prev) => {
        let next = appendOrUpdateLiveMessage(prev[threadId] ?? [], res.homeowner_message)
        next = appendOrUpdateLiveMessage(next, res.assistant_message)
        return { ...prev, [threadId]: next }
      })
      setThreads((prev) =>
        prev.map((t) =>
          t.thread_id === threadId
            ? {
                ...t,
                home_tour_status: res.home_tour_status,
                last_message_preview: summarizeMessagePreview(res.assistant_message),
                last_message_at: res.assistant_message.created_at,
              }
            : t
        )
      )
      return res
    },
    []
  )

  const sendMessage = useCallback(
    (opts: {
      threadId: string
      text?: string
      attachments?: Array<{ media: MediaUploadResponse; caption?: string; previewUrl?: string }>
      replyToMessageId?: string
    }) => {
      const client = clientRef.current
      if (!client || !session) return
      const trimmed = opts.text?.trim() ?? ''
      const uploaded = opts.attachments ?? []
      if (!trimmed && uploaded.length === 0) return

      const thread = threads.find((t) => t.thread_id === opts.threadId)
      const clientMsgId = `tmp_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`
      const now = new Date(Date.now() + serverClockOffsetMsRef.current).toISOString()

      const optimisticAttachments: ChatAttachment[] = uploaded.map(({ media, caption, previewUrl }) => ({
        media_id: media.media_id,
        kind: media.kind,
        url: previewUrl ?? media.url,
        thumbnail_url: previewUrl ?? media.thumbnail_url ?? media.url,
        mime_type: media.mime_type,
        width: media.width,
        height: media.height,
        caption: caption?.trim() || null,
        role: media.kind === 'audio' ? 'homeowner_voice' : media.kind === 'image' ? 'homeowner_photo' : null,
        transcription_status: media.kind === 'audio' ? 'pending' : null,
      }))

      const optimisticMsg: UiChatMessage = {
        message_id: clientMsgId,
        client_msg_id: clientMsgId,
        thread_id: opts.threadId,
        audit_id: thread?.audit_id ?? '',
        sender: { role: 'homeowner', name: session.displayName },
        text: trimmed || null,
        attachments: optimisticAttachments,
        reply_to_message_id: opts.replyToMessageId ?? null,
        delivery_status: 'sending',
        created_at: now,
      }

      setMessagesByThread((prev) => ({
        ...prev,
        [opts.threadId]: appendOrUpdateLiveMessage(prev[opts.threadId] ?? [], optimisticMsg),
      }))

      setThreads((prev) =>
        prev.map((t) =>
          t.thread_id === opts.threadId
            ? {
                ...t,
                last_message_preview: summarizeMessagePreview({
                  text: trimmed,
                  attachments: optimisticAttachments,
                }),
                last_message_at: now,
              }
            : t
        )
      )

      client.sendMessage({
        client_msg_id: clientMsgId,
        thread_id: opts.threadId,
        text: trimmed || undefined,
        attachments: uploaded.map(({ media, caption }) => ({
          media_id: media.media_id,
          caption: caption?.trim() || undefined,
        })),
        reply_to_message_id: opts.replyToMessageId,
      })
    },
    [session, threads]
  )

  const setTyping = useCallback((threadId: string, isTyping: boolean) => {
    clientRef.current?.setTyping(threadId, isTyping)
  }, [])

  const triggerDemoAudit = useCallback(async () => {
    if (apiMode === 'mock') {
      clientRef.current?.simulateIncomingAudit?.()
      return
    }
    if (!session) return
    setIsStartingAudit(true)
    setErrorBanner(null)
    try {
      const apiBase = (
        (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? ''
      ).replace(/\/$/, '')
      const res = await fetch(`${apiBase}/api/v1/audits`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Homeowner-Token': session.sessionToken,
        },
        body: JSON.stringify({
          homeowner_phone: session.phoneNumber,
          homeowner_name: session.displayName,
          address: 'Birkenweg 14, 14195 Berlin',
          checklist_template_id: 'reonic_pv_hp_v1',
          mode: 'homeowner',
          installer_name: 'Sonne & Wärme Berlin GmbH',
          enrich_property: false,
        }),
      })
      if (!res.ok) {
        throw new Error(`Start audit failed (${res.status}): ${await res.text()}`)
      }
      const created = (await res.json()) as { thread_id?: string }
      if (created.thread_id) {
        setActiveThreadId(created.thread_id)
        void loadThreadMessages(created.thread_id)
      }
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : 'Failed to start live audit on backend'
      )
    } finally {
      setIsStartingAudit(false)
    }
  }, [apiMode, session, loadThreadMessages])

  const resetMockDemo = useCallback(() => {
    if (apiMode !== 'mock') return
    mockStore.reset()
    setThreads([])
    setMessagesByThread({})
    setActiveThreadId(null)
    if (session) {
      // Re-trigger effect cleanly by cloning session object
      setSession({ ...session })
    }
  }, [apiMode, session])

  const dismissToast = useCallback((toastId: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== toastId))
  }, [])

  const activeThread = useMemo(
    () => threads.find((t) => t.thread_id === activeThreadId) ?? null,
    [threads, activeThreadId]
  )

  const activeMessages = useMemo(
    () => (activeThreadId ? messagesByThread[activeThreadId] ?? [] : []),
    [activeThreadId, messagesByThread]
  )

  const activeTyping = useMemo<AgentTypingState>(
    () => (activeThreadId ? typingByThread[activeThreadId] ?? { isTyping: false } : { isTyping: false }),
    [activeThreadId, typingByThread]
  )

  return {
    apiMode,
    switchApiMode,
    session,
    isRegistering,
    connectionStatus,
    threads,
    activeThread,
    activeThreadId,
    activeMessages,
    activeTyping,
    loadingMessages: Boolean(activeThreadId && loadingMessagesThreadId === activeThreadId),
    autoPlayVoice,
    toggleAutoPlayVoice,
    toasts,
    errorBanner,
    clearError: () => setErrorBanner(null),
    demoCases,
    loadingDemoCases,
    loginWithPhone,
    loginWithDemoCase,
    logout,
    selectThread,
    uploadMedia,
    uploadHomeTourVideo,
    sendMessage,
    setTyping,
    isStartingAudit,
    triggerDemoAudit,
    resetMockDemo,
    dismissToast,
  }
}
