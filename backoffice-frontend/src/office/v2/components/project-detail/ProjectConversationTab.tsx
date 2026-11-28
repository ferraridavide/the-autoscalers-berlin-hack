import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowDown,
  Bot,
  Camera,
  ChevronRight,
  ClipboardList,
  MessageSquare,
  Mic,
  RotateCcw,
  Search,
  ShieldCheck,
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

type MessageFilter = 'all' | 'photos' | 'voice' | 'installer' | 'agent'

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
  onToggleAgentPause,
  onNudgeHomeowner,
  onNavigateIntent,
}: ProjectConversationTabProps) {
  const [filter, setFilter] = useState<MessageFilter>('all')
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
      setFilter('all')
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

  // Counts for filter chips
  const filterCounts = useMemo(() => {
    let photos = 0
    let voice = 0
    let installer = 0
    let agent = 0
    for (const msg of sortedMessages) {
      if (msg.attachments.some((a) => a.kind === 'image')) photos += 1
      if (msg.attachments.some((a) => a.kind === 'audio')) voice += 1
      if (msg.sender.role === 'installer') installer += 1
      if (msg.sender.role === 'agent') agent += 1
    }
    return {
      all: sortedMessages.length,
      photos,
      voice,
      installer,
      agent,
    }
  }, [sortedMessages])

  // Apply filter chip + search query
  const filteredMessages = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    return sortedMessages.filter((msg) => {
      if (filter === 'photos' && !msg.attachments.some((a) => a.kind === 'image')) {
        return false
      }
      if (filter === 'voice' && !msg.attachments.some((a) => a.kind === 'audio')) {
        return false
      }
      if (filter === 'installer' && msg.sender.role !== 'installer') {
        return false
      }
      if (filter === 'agent' && msg.sender.role !== 'agent') {
        return false
      }

      if (!q) return true

      const pointTitle = msg.point_id ? getPointTitle(msg.point_id).toLowerCase() : ''
      const inText = (msg.text ?? '').toLowerCase().includes(q)
      const inSender = msg.sender.name.toLowerCase().includes(q)
      const inCaptions = msg.attachments.some((a) =>
        (a.caption ?? '').toLowerCase().includes(q)
      )
      const inReplies = (msg.quick_replies ?? []).some((qr) =>
        qr.label.toLowerCase().includes(q)
      )
      return inText || inSender || inCaptions || inReplies || pointTitle.includes(q)
    })
  }, [sortedMessages, filter, searchQuery, getPointTitle])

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

    // Ensure the target isn't hidden behind an active filter
    setFilter('all')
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
    if (filter !== 'all' || searchQuery.trim()) {
      setFilter('all')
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

  const filterChips: Array<{
    key: MessageFilter
    label: string
    count: number
    icon?: typeof Camera
  }> = [
    { key: 'all', label: 'All Messages', count: filterCounts.all },
    { key: 'photos', label: 'With Photos', count: filterCounts.photos, icon: Camera },
    { key: 'voice', label: 'Voice Notes', count: filterCounts.voice, icon: Mic },
    { key: 'installer', label: 'Installer Only', count: filterCounts.installer, icon: ShieldCheck },
    { key: 'agent', label: 'Agent Only', count: filterCounts.agent, icon: Bot },
  ]

  const hasActiveFilters = filter !== 'all' || searchQuery.trim().length > 0

  return (
    <div className="flex h-[calc(100vh-14.5rem)] min-h-[560px] max-h-[880px] flex-col overflow-hidden rounded-2xl border border-slate-200/90 bg-white shadow-xs">
      {/* 1. Live Agent Telemetry & Control Header */}
      <AgentStatusBar
        audit={audit}
        onToggleAgentPause={onToggleAgentPause}
        onNudgeHomeowner={onNudgeHomeowner}
        onNavigateIntent={onNavigateIntent}
      />

      {/* 2. Conversation Search & Filter Strip */}
      <div className="shrink-0 space-y-2 border-b border-slate-200/90 bg-slate-50/70 px-4 py-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          {/* Filter Chips */}
          <div className="flex flex-wrap items-center gap-1.5">
            {filterChips.map((chip) => {
              const Icon = chip.icon
              const isActive = filter === chip.key
              return (
                <button
                  key={chip.key}
                  type="button"
                  onClick={() => setFilter(chip.key)}
                  className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition-colors ${
                    isActive
                      ? 'bg-slate-900 text-white shadow-xs'
                      : 'border border-slate-200/90 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-900'
                  }`}
                >
                  {Icon && <Icon className="h-3 w-3 opacity-80" />}
                  <span>{chip.label}</span>
                  <span
                    className={`rounded-full px-1.5 py-0.2 font-mono text-[10px] tabular-nums ${
                      isActive ? 'bg-white/20 text-white' : 'bg-slate-100 text-slate-500'
                    }`}
                  >
                    {chip.count}
                  </span>
                </button>
              )
            })}
          </div>

          {/* Search Input */}
          <div className="relative w-full sm:w-64">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search transcript..."
              className="w-full rounded-lg border border-slate-200 bg-white py-1.5 pr-7 pl-8 text-xs text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/15"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                aria-label="Clear search"
                className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-slate-700"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>

        {/* Quick Point-Jump Pills */}
        {conversationPoints.length > 0 && (
          <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
            <span className="shrink-0 text-[11px] font-medium text-slate-400">
              Jump to point:
            </span>
            {conversationPoints.map((pt) => {
              const isSelected = activeJumpPointId === pt.pointId
              return (
                <button
                  key={pt.pointId}
                  type="button"
                  onClick={() => handleJumpToPoint(pt.pointId, pt.firstMessageId)}
                  className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2 py-0.5 text-[11px] font-medium transition-colors ${
                    isSelected
                      ? 'border-indigo-300 bg-indigo-50 text-indigo-800'
                      : 'border-slate-200/80 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-900'
                  }`}
                >
                  {pt.verdict && (
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${VERDICT_DOT_CLASS[pt.verdict]}`}
                    />
                  )}
                  <span className="max-w-[160px] truncate">{pt.title}</span>
                  <span className="font-mono text-[10px] tabular-nums text-slate-400">
                    {pt.count}
                  </span>
                </button>
              )
            })}
          </div>
        )}
      </div>

      {/* 3. Chronological Message Feed with Context Dividers */}
      <div className="relative min-h-0 flex-1 bg-slate-50/55">
        <div
          ref={feedRef}
          onScroll={handleFeedScroll}
          className="rsc-scrollbar h-full overflow-y-auto px-4 py-5 sm:px-6"
        >
          {sortedMessages.length === 0 ? (
            <div className="flex h-full min-h-[260px] flex-col items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-white/80 p-8 text-center">
              <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-2xl bg-slate-100 text-slate-400">
                <MessageSquare className="h-5 w-5" />
              </div>
              <h3 className="text-sm font-semibold text-slate-900">No messages yet</h3>
              <p className="mt-1 max-w-sm text-xs leading-relaxed text-slate-500">
                Messages between the AI site assistant, homeowner, and installer will appear here in
                real time. Use the composer below or nudge the homeowner to start the thread.
              </p>
            </div>
          ) : filteredMessages.length === 0 ? (
            <div className="flex h-full min-h-[240px] flex-col items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-white/80 p-8 text-center">
              <Search className="mb-2.5 h-8 w-8 text-slate-300" />
              <h3 className="text-sm font-semibold text-slate-800">No matching messages</h3>
              <p className="mt-1 text-xs text-slate-500">
                Try clearing your search or switching back to all messages.
              </p>
              {hasActiveFilters && (
                <button
                  type="button"
                  onClick={() => {
                    setFilter('all')
                    setSearchQuery('')
                  }}
                  className="mt-3 inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Reset Filters
                </button>
              )}
            </div>
          ) : (
            <div className="mx-auto max-w-4xl space-y-4">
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
                  <div key={msg.message_id} className="space-y-4">
                    {/* Calendar Day Divider */}
                    {showDayDivider && (
                      <div className="flex items-center gap-3 py-1">
                        <div className="h-px flex-1 bg-slate-200/80" />
                        <span className="text-[10.5px] font-semibold uppercase tracking-wider text-slate-400">
                          {formatDayDivider(msg.created_at)}
                        </span>
                        <div className="h-px flex-1 bg-slate-200/80" />
                      </div>
                    )}

                    {/* Checklist Point Context Divider */}
                    {showPointDivider && pointId && (
                      <div className="flex items-center gap-3 py-0.5">
                        <div className="h-px flex-1 bg-slate-200/70" />
                        <button
                          type="button"
                          onClick={() =>
                            onNavigateIntent({ tab: 'checklist', pointId })
                          }
                          className="group inline-flex items-center gap-1.5 rounded-full border border-slate-200/90 bg-white px-3 py-1 text-[11px] font-medium text-slate-700 shadow-2xs transition-colors hover:border-indigo-300 hover:bg-indigo-50/60 hover:text-indigo-800"
                          title="Inspect this checklist point"
                        >
                          <ClipboardList className="h-3 w-3 text-slate-400 group-hover:text-indigo-500" />
                          {pointCheck?.verdict && (
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${VERDICT_DOT_CLASS[pointCheck.verdict]}`}
                            />
                          )}
                          <span className="font-semibold">{getPointTitle(pointId)}</span>
                          <ChevronRight className="h-3 w-3 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:text-indigo-600" />
                        </button>
                        <div className="h-px flex-1 bg-slate-200/70" />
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
            </div>
          )}
        </div>

        {/* Floating "Jump to latest" pill when scrolled up */}
        {showScrollLatest && (
          <button
            type="button"
            onClick={scrollToLatest}
            className="rsc-fade-in absolute right-6 bottom-4 inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white shadow-lg transition-colors hover:bg-slate-800"
          >
            <ArrowDown className="h-3.5 w-3.5" />
            <span>New messages</span>
          </button>
        )}
      </div>

      {/* 4. Direct Installer Intervention Composer */}
      <InstallerComposer
        agentState={audit.session.agent.state}
        auditStatus={audit.status}
        homeownerName={audit.homeowner_name}
        currentPointTitle={
          audit.session.agent.current_point_title ||
          (audit.session.agent.current_point_id
            ? getPointTitle(audit.session.agent.current_point_id)
            : null)
        }
        onSendMessage={onSendMessage}
        onToggleAgentPause={onToggleAgentPause}
      />
    </div>
  )
}
