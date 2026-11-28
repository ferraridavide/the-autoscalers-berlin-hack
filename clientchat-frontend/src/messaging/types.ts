import type { ChatMessage, ThreadSummary } from '../api'

export type ConnectionStatus = 'disconnected' | 'connecting' | 'connected' | 'reconnecting'

export interface UiChatMessage extends ChatMessage {
  photo_verdict?: 'accepted' | 'retake_needed' | null
  photo_verdict_reason?: string | null
  /** True only for messages that arrived live over WebSocket during this session */
  isLiveArrival?: boolean
}

export interface AgentTypingState {
  isTyping: boolean
  statusHint?: string | null
}

export interface IncomingToast {
  id: string
  thread: ThreadSummary
  title: string
  body: string
  receivedAt: string
}

export interface StagedAttachment {
  localId: string
  file: File
  previewUrl: string
  caption: string
  status: 'uploading' | 'ready' | 'error'
  mediaId?: string
  error?: string
}
