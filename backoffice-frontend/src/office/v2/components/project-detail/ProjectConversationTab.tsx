import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowDown,
  ChevronRight,
  ClipboardList,
  MessageSquare,
  RotateCcw,
  Search,
  X,
} from 'lucide-react'
import type {
  AuditDetail,
  ChatAttachment,
  ChatMessage,
  PointVerdict,
} from '../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../types'
import { AgentStatusBar } from './conversation/AgentStatusBar'
import { InstallerComposer } from './conversation/InstallerComposer'
import { MessageBubble } from './conversation/MessageBubble'

export interface ProjectConversationTabProps {
  audit: AuditDetail
  focusedPointId?: string | null
  focusedMessageId?: string | null
  focusedTurnId?: string | null
  onClearFocus?: () => void
  onSendMessage: (text: string) => Promise<void>
  onToggleAgentPause: (paused: boolean) => Promise<void>
  onNudgeHomeowner: (customText?: string) => Promise<void>
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
}

const WALLPAPER_STYLE = {
  backgroundColor: '#efeae2',
  backgroundImage: `url("data:image/svg+xml,%3Csvg width='60' height='60' viewBox='0 0 60 60' xmlns='http://www.w3.org/2000/svg'%3E%3Cg fill='none' fill-rule='evenodd'%3E%3Cg fill='%23b5aa99' fill-opacity='0.14'%3E%3Cpath d='M36 34v-4h-2v4h-4v2h4v4h2v-4h4v-2h-4zm0-30V0h-2v4h-4v2h4v4h2V6h4V4h-4zM6 34v-4H4v4H0v2h4v4h2v-4h4v-2H6zM6 4V0H4v4H0v2h4v4h2V6h4V4H6z'/%3E%3C/g%3E%3C/g%3E%3C/svg%3E")`,
}

const VERDICT_DOT_CLASS: Record<PointVerdict, string> = {
  complete: 'bg-emerald-500',
  needs_more: 'bg-amber-500',
  conflict: 'bg-rose-500',
  skipped: 'bg-slate-400',
}

function formatPointFallbackTitle(pointId: string): string {
  return pointId
    .replace(/^(pv|hp)_/i, '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())
}

function formatDayDivider(iso: string): string {
  const ts = Date.parse(iso)
  if (Number.isNaN(ts)) return ''
  const d = new Date(ts)
  const now = new Date()
  const isToday =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate()
  if (isToday) return 'Today'

  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  const isYesterday =
    d.getFullYear() === yesterday.getFullYear() &&
    d.getMonth() === yesterday.getMonth() &&
    d.getDate() === yesterday.getDate()
  if (isYesterday) return 'Yesterday'

  return new Intl.DateTimeFormat('en-US', {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
  }).format(d)
}

function getCalendarDayKey(iso: string): string {
  const ts = Date.parse(iso)
  if (Number.isNaN(ts)) return ''
  const d = new Date(ts)
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`
}

export function ProjectConversationTab({
  audit,
  focusedPointId,
  focusedMessageId,
  focusedTurnId,
  onClearFocus,
  onSendMessage,
  onNavigateIntent,
}: ProjectConversationTabProps) {
  const [searchQuery, setSearchQuery] = useState('')
  const [highlightedMessageId, setHighlightedMessageId] = useState<string | null>(null)
  const [activeJumpPointId, setActiveJumpPointId] = useState<string | null>(null)
  const [showScrollLatest, setShowScrollLatest] = useState(false)

  const feedRef = useRef<HTMLDivElement | null>(null)
  const nearBottomRef = useRef(true)
  const prevMessageCountRef = useRef(audit.messages.length)
  const prevAuditIdRef = useRef(audit.audit_id)

  // Reset local filters when switching to a different project
  useEffect(() => {
    if (prevAuditIdRef.current !== audit.audit_id) {
      prevAuditIdRef.current = audit.audit_id
      setSearchQuery('')
      setHighlightedMessageId(null)
      setActiveJumpPointId(null)
      setShowScrollLatest(false)
      nearBottomRef.current = true
      prevMessageCountRef.current = audit.messages.length
    }
  }, [audit.audit_id, audit.messages.length])

  // Chronological messages (preserve stable order if timestamps match)
  const sortedMessages = useMemo(() => {
    return [...audit.messages].sort((a, b) => {
      const ta = Date.parse(a.created_at)
      const tb = Date.parse(b.created_at)
      if (Number.isNaN(ta) || Number.isNaN(tb)) return 0
      return ta - tb
    })
  }, [audit.messages])

  const messageById = useMemo(() => {
    const map = new Map<string, ChatMessage>()
    for (const msg of sortedMessages) {
      map.set(msg.message_id, msg)
    }
    return map
  }, [sortedMessages])

  // Attachment & photo check lookup so clicking inline photos targets the exact gallery item
  const { attachmentsByKey, photoFileLookup } = useMemo(() => {
    const attMap = new Map<string, ChatAttachment>()
    for (const msg of sortedMessages) {
      for (const att of msg.attachments) {
        if (att.kind !== 'image') continue
        attMap.set(att.media_id, att)
        if (att.caption) attMap.set(att.caption, att)
      }
    }

    const fileLookup = new Map<string, string>()
    for (const pt of Object.values(audit.checklist.points)) {
      for (const pc of pt.photo_checks) {
        const stem = pc.file.replace(/\.[^/.]+$/, '')
        fileLookup.set(pc.file, pc.file)
        fileLookup.set(stem, pc.file)
      }
    }
    return { attachmentsByKey: attMap, photoFileLookup: fileLookup }
  }, [sortedMessages, audit.checklist.points])

  // Helper to resolve checklist point display title
  const getPointTitle = useCallback(
    (pointId: string): string => {
      return audit.checklist.points[pointId]?.title || formatPointFallbackTitle(pointId)
    },
    [audit.checklist.points]
  )

  // Distinct checklist points present in the conversation (for quick point-jump pills)
  const conversationPoints = useMemo(() => {
    const counts = new Map<string, number>()
    const firstMsgId = new Map<string, string>()
    const appearanceOrder: string[] = []

    for (const msg of sortedMessages) {
      if (!msg.point_id) continue
      if (!counts.has(msg.point_id)) {
        appearanceOrder.push(msg.point_id)
        firstMsgId.set(msg.point_id, msg.message_id)
      }
      counts.set(msg.point_id, (counts.get(msg.point_id) ?? 0) + 1)
    }

    const orderedSet = new Set(audit.checklist.ordered_point_ids)
    const orderedIds = [
      ...audit.checklist.ordered_point_ids.filter((id) => counts.has(id)),
      ...appearanceOrder.filter((id) => !orderedSet.has(id)),
    ]

    return orderedIds.map((pointId) => ({
      pointId,
      title: getPointTitle(pointId),
      count: counts.get(pointId) ?? 0,
      firstMessageId: firstMsgId.get(pointId) ?? '',
      verdict: audit.checklist.points[pointId]?.verdict,
    }))
  }, [sortedMessages, audit.checklist.ordered_point_ids, audit.checklist.points, getPointTitle])

  // Apply search query
  const filteredMessages = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return sortedMessages
    return sortedMessages.filter((msg) => {
      const pointTitle = msg.point_id ? getPointTitle(msg.point_id).toLowerCase() : ''
      const inText = (msg.text ?? '').toLowerCase().includes(q)
      const inSender = msg.sender.name.toLowerCase().includes(q)
      const inCaptions = msg.attachments.some(
        (a) =>
          (a.caption ?? '').toLowerCase().includes(q) ||
          (a.transcript ?? '').toLowerCase().includes(q)
      )
      const inReplies = (msg.quick_replies ?? []).some((qr) =>
        qr.label.toLowerCase().includes(q)
      )
      return inText || inSender || inCaptions || inReplies || pointTitle.includes(q)
    })
  }, [sortedMessages, searchQuery, getPointTitle])

  const scrollToMessage = useCallback((messageId: string, highlight = true) => {
    const container = feedRef.current
    if (!container) return
    const targetEl = container.querySelector<HTMLElement>(
      `[data-message-id="${CSS.escape(messageId)}"]`
    )
    if (!targetEl) return
    targetEl.scrollIntoView({ behavior: 'smooth', block: 'center' })
    if (highlight) {
      setHighlightedMessageId(messageId)
    }
  }, [])

  // Fade out message highlight cleanly after a few seconds
  useEffect(() => {
    if (!highlightedMessageId) return
    const timer = window.setTimeout(() => {
      setHighlightedMessageId(null)
    }, 3200)
    return () => window.clearTimeout(timer)
  }, [highlightedMessageId])

  // Resolve navigation intent focus (`focusedMessageId` / `focusedTurnId` / `focusedPointId`)
  useEffect(() => {
    if (!focusedMessageId && !focusedTurnId && !focusedPointId) return

    let target: ChatMessage | undefined

    if (focusedMessageId) {
      target = sortedMessages.find((m) => m.message_id === focusedMessageId)
    }
    if (!target && focusedTurnId) {
      target = sortedMessages.find(
        (m) =>
          m.message_id === focusedTurnId ||
          m.message_id.endsWith(`_${focusedTurnId}`)
      )
    }
    if (!target && focusedPointId) {
      target = sortedMessages.find((m) => m.point_id === focusedPointId)
    }

    if (!target) return

    // Ensure the target isn't hidden behind an active search
    setSearchQuery('')
    if (target.point_id) {
      setActiveJumpPointId(target.point_id)
    }

    const targetId = target.message_id
    const raf = window.requestAnimationFrame(() => {
      scrollToMessage(targetId, true)
      onClearFocus?.()
    })
    return () => window.cancelAnimationFrame(raf)
  }, [
    focusedMessageId,
    focusedTurnId,
    focusedPointId,
    sortedMessages,
    scrollToMessage,
    onClearFocus,
  ])

  // Auto-scroll to bottom when new messages arrive while user is near bottom
  useEffect(() => {
    const prevCount = prevMessageCountRef.current
    const currCount = audit.messages.length
    prevMessageCountRef.current = currCount

    if (currCount > prevCount) {
      if (nearBottomRef.current && feedRef.current) {
        feedRef.current.scrollTo({
          top: feedRef.current.scrollHeight,
          behavior: 'smooth',
        })
      } else {
        setShowScrollLatest(true)
      }
    }
  }, [audit.messages.length])

  function handleFeedScroll() {
    const el = feedRef.current
    if (!el) return
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    const isNearBottom = distanceFromBottom < 96
    nearBottomRef.current = isNearBottom
    if (isNearBottom && showScrollLatest) {
      setShowScrollLatest(false)
    }
  }

  function handleJumpToPoint(pointId: string, firstMessageId: string) {
    setActiveJumpPointId(pointId)
    if (searchQuery.trim()) {
      setSearchQuery('')
      window.requestAnimationFrame(() => scrollToMessage(firstMessageId, true))
    } else {
      scrollToMessage(firstMessageId, true)
    }
  }

  function scrollToLatest() {
    const el = feedRef.current
    if (!el) return
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
    setShowScrollLatest(false)
  }

  const hasActiveFilters = searchQuery.trim().length > 0
  const isAgentWorking = audit.session.agent.state === 'analyzing_input'

  return (
    <div className="flex h-[calc(100vh-14.5rem)] min-h-[560px] max-h-[880px] flex-col overflow-hidden rounded-2xl border border-slate-200/90 bg-white shadow-xs">
      {/* 1. WhatsApp-style Teal Chat Header */}
      <AgentStatusBar
        audit={audit}
        onNavigateIntent={onNavigateIntent}
      />

      {/* 2. Expanded Point-Jump & Search Toolbar */}
      <div className="shrink-0 border-b border-slate-200/90 bg-[#f0f2f5] px-4 py-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          {/* Quick Point-Jump Pills (wrapped, full titles, no status dots) */}
          {conversationPoints.length > 0 ? (
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
              <span className="shrink-0 text-xs font-medium text-slate-500">Jump:</span>
              {conversationPoints.map((pt) => {
                const isSelected = activeJumpPointId === pt.pointId
                return (
                  <button
                    key={pt.pointId}
                    type="button"
                    onClick={() => handleJumpToPoint(pt.pointId, pt.firstMessageId)}
                    className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors cursor-pointer ${
                      isSelected
                        ? 'border-[#00a884]/50 bg-emerald-50 text-[#075e54]'
                        : 'border-slate-200/80 bg-white text-slate-700 hover:border-[#00a884]/40 hover:text-slate-900'
                    }`}
                  >
                    <span>{pt.title}</span>
                    <span className="font-mono text-[11px] tabular-nums text-slate-400">
                      {pt.count}
                    </span>
                  </button>
                )
              })}
            </div>
          ) : (
            <div className="flex-1" />
          )}

          {/* Search Input */}
          <div className="relative w-full shrink-0 sm:w-60">
            <Search className="pointer-events-none absolute top-1/2 left-3 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search messages..."
              className="w-full rounded-full border border-slate-200 bg-white py-1.5 pr-7 pl-8 text-xs text-slate-900 placeholder:text-slate-400 focus:border-[#00a884] focus:outline-none focus:ring-1 focus:ring-[#00a884]/30"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                aria-label="Clear search"
                className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-slate-700 cursor-pointer"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>
      </div>

      {/* 3. Scrollable WhatsApp Wallpaper Message Feed */}
      <div className="relative min-h-0 flex-1" style={WALLPAPER_STYLE}>
        <div
          ref={feedRef}
          onScroll={handleFeedScroll}
          className="rsc-scrollbar h-full overflow-y-auto px-3 sm:px-6 py-4"
        >
          {sortedMessages.length === 0 ? (
            <div className="flex h-full min-h-[260px] flex-col items-center justify-center p-8 text-center">
              <div className="rounded-2xl bg-white/95 border border-black/5 px-6 py-6 shadow-xs max-w-sm">
                <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-full bg-emerald-50 text-[#008069]">
                  <MessageSquare className="h-5 w-5" />
                </div>
                <h3 className="text-sm font-semibold text-slate-900">No messages yet</h3>
                <p className="mt-1 text-xs leading-relaxed text-slate-500">
                  Messages between the AI site assistant, homeowner, and installer will appear here
                  in real time.
                </p>
              </div>
            </div>
          ) : filteredMessages.length === 0 ? (
            <div className="flex h-full min-h-[240px] flex-col items-center justify-center p-8 text-center">
              <div className="rounded-2xl bg-white/95 border border-black/5 px-6 py-6 shadow-xs">
                <Search className="mx-auto mb-2.5 h-7 w-7 text-slate-300" />
                <h3 className="text-sm font-semibold text-slate-800">No matching messages</h3>
                <p className="mt-1 text-xs text-slate-500">
                  Try clearing your search or switching back to all messages.
                </p>
                {hasActiveFilters && (
                  <button
                    type="button"
                    onClick={() => {
                      setSearchQuery('')
                    }}
                    className="mt-3 inline-flex items-center gap-1.5 rounded-full bg-[#00a884] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[#008f70] cursor-pointer"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Clear Search
                  </button>
                )}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-4xl space-y-2.5">
              {filteredMessages.map((msg, idx) => {
                const prev = idx > 0 ? filteredMessages[idx - 1] : null
                const currDayKey = getCalendarDayKey(msg.created_at)
                const prevDayKey = prev ? getCalendarDayKey(prev.created_at) : ''
                const showDayDivider = Boolean(currDayKey) && currDayKey !== prevDayKey

                const showPointDivider =
                  Boolean(msg.point_id) && msg.point_id !== (prev?.point_id ?? null)
                const pointId = msg.point_id
                const pointCheck = pointId ? audit.checklist.points[pointId] : undefined

                const replyTo = msg.reply_to_message_id
                  ? messageById.get(msg.reply_to_message_id)
                  : null

                return (
                  <div key={msg.message_id} className="space-y-2">
                    {/* WhatsApp-style Calendar Day Pill */}
                    {showDayDivider && (
                      <div className="flex justify-center py-1">
                        <span className="rounded-lg bg-white/90 px-3 py-0.5 text-[11px] font-medium text-slate-600 shadow-2xs">
                          {formatDayDivider(msg.created_at)}
                        </span>
                      </div>
                    )}

                    {/* WhatsApp-style Warm Info Pill for Checklist Point Transitions */}
                    {showPointDivider && pointId && (
                      <div className="flex justify-center py-0.5">
                        <button
                          type="button"
                          onClick={() => onNavigateIntent({ tab: 'checklist', pointId })}
                          className="group inline-flex items-center gap-1.5 rounded-xl border border-amber-200/70 bg-[#fff8dc] px-3 py-1 text-[11px] font-medium text-amber-900/90 shadow-2xs transition-colors hover:bg-amber-50 cursor-pointer"
                          title="Inspect this checklist point"
                        >
                          <ClipboardList className="h-3 w-3 text-amber-700/75" />
                          {pointCheck?.verdict && (
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${VERDICT_DOT_CLASS[pointCheck.verdict]}`}
                            />
                          )}
                          <span className="font-semibold">{getPointTitle(pointId)}</span>
                          <ChevronRight className="h-3 w-3 text-amber-700/70 transition-transform group-hover:translate-x-0.5" />
                        </button>
                      </div>
                    )}

                    {/* Message Bubble */}
                    <MessageBubble
                      message={msg}
                      attachmentsByKey={attachmentsByKey}
                      photoFileLookup={photoFileLookup}
                      replyToMessage={replyTo}
                      searchQuery={searchQuery}
                      highlighted={highlightedMessageId === msg.message_id}
                      onNavigateIntent={onNavigateIntent}
                      onJumpToMessage={(id) => scrollToMessage(id, true)}
                    />
                  </div>
                )
              })}

              {/* Agent typing / analyzing bubble (matching chatui) */}
              {isAgentWorking && (
                <div className="flex items-end justify-end">
                  <div className="rounded-2xl rounded-tr-xs bg-[#d9fdd3] px-3.5 py-2.5 shadow-xs flex items-center gap-2.5">
                    <div className="flex items-center gap-1">
                      <span className="w-2 h-2 rounded-full bg-[#008069] animate-bounce [animation-delay:-0.2s]" />
                      <span className="w-2 h-2 rounded-full bg-[#008069] animate-bounce [animation-delay:-0.1s]" />
                      <span className="w-2 h-2 rounded-full bg-[#008069] animate-bounce" />
                    </div>
                    <span className="text-xs font-medium text-slate-700">
                      {audit.session.agent.status_detail || 'Analyzing input…'}
                    </span>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Floating "Jump to latest" pill when scrolled up */}
        {showScrollLatest && (
          <button
            type="button"
            onClick={scrollToLatest}
            className="rsc-fade-in absolute right-6 bottom-4 inline-flex items-center gap-1.5 rounded-full bg-[#00a884] px-3.5 py-1.5 text-xs font-semibold text-white shadow-lg transition-colors hover:bg-[#008f70] cursor-pointer"
          >
            <ArrowDown className="h-3.5 w-3.5" />
            <span>New messages</span>
          </button>
        )}
      </div>

      {/* 4. WhatsApp-style Installer Composer */}
      <InstallerComposer
        homeownerName={audit.homeowner_name}
        onSendMessage={onSendMessage}
      />
    </div>
  )
}
