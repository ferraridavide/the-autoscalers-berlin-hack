import { useState } from 'react'
import {
  BellPlus,
  Check,
  Copy,
  ExternalLink,
  LogOut,
  MessageSquareDashed,
  RotateCcw,
  Search,
  Wifi,
  WifiOff,
} from 'lucide-react'
import type { ApiMode, ThreadSummary } from '../api'
import { formatThreadTimestamp, getInitials } from './formatters'
import type { ConnectionStatus } from './types'

function resolveBackofficeUrl(): string {
  const configured = import.meta.env.VITE_BACKOFFICE_URL as string | undefined
  if (configured) return configured
  if (typeof window !== 'undefined' && window.location.port === '5174') {
    return `${window.location.protocol}//${window.location.hostname}:5173/office`
  }
  return '/office'
}

const BACKOFFICE_URL = resolveBackofficeUrl()

interface ThreadListProps {
  apiMode: ApiMode
  phoneNumber: string
  displayName: string
  connectionStatus: ConnectionStatus
  threads: ThreadSummary[]
  activeThreadId: string | null
  onSelectThread: (threadId: string) => void
  onSwitchApiMode: (mode: ApiMode) => void
  onLogout: () => void
  isStartingAudit: boolean
  onTriggerDemoAudit: () => void
  onResetMockDemo: () => void
}

const THREAD_STATUS_PILL: Record<ThreadSummary['status'], { label: string; cls: string }> = {
  active: { label: 'Active', cls: 'bg-emerald-100 text-emerald-800' },
  waiting_review: { label: 'In review', cls: 'bg-sky-100 text-sky-800' },
  more_requested: { label: 'Follow-up', cls: 'bg-amber-100 text-amber-800' },
  completed: { label: 'Completed', cls: 'bg-slate-200 text-slate-700' },
}

export function ThreadList({
  apiMode,
  phoneNumber,
  displayName,
  connectionStatus,
  threads,
  activeThreadId,
  onSelectThread,
  onSwitchApiMode,
  onLogout,
  isStartingAudit,
  onTriggerDemoAudit,
  onResetMockDemo,
}: ThreadListProps) {
  const [search, setSearch] = useState('')
  const [copied, setCopied] = useState(false)

  const filtered = threads.filter((t) => {
    const q = search.trim().toLowerCase()
    if (!q) return true
    return (
      t.title.toLowerCase().includes(q) ||
      t.installer_company.toLowerCase().includes(q) ||
      (t.last_message_preview ?? '').toLowerCase().includes(q)
    )
  })

  const copyPhone = async () => {
    try {
      await navigator.clipboard.writeText(phoneNumber)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    } catch {
      // Clipboard unavailable
    }
  }

  return (
    <aside className="flex flex-col h-full bg-white border-r border-slate-200/90">
      {/* WhatsApp-style teal header */}
      <header className="bg-[#075e54] text-white px-4 py-3 space-y-2.5 shrink-0">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-full bg-emerald-400/25 border border-emerald-300/40 flex items-center justify-center font-bold text-sm shrink-0">
              {getInitials(displayName)}
            </div>
            <div className="min-w-0">
              <p className="text-sm font-semibold truncate">{displayName}</p>
              <button
                type="button"
                onClick={() => void copyPhone()}
                className="inline-flex items-center gap-1 text-[11px] font-mono text-emerald-100 hover:text-white cursor-pointer"
                title="Copy phone number to paste into Auditor Platform"
              >
                <span>{phoneNumber}</span>
                {copied ? <Check className="w-3 h-3 text-emerald-300" /> : <Copy className="w-3 h-3 opacity-80" />}
              </button>
            </div>
          </div>

          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => onSwitchApiMode(apiMode === 'mock' ? 'live' : 'mock')}
              className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide border cursor-pointer transition-colors ${
                apiMode === 'mock'
                  ? 'bg-amber-400/20 border-amber-300/50 text-amber-100 hover:bg-amber-400/30'
                  : 'bg-emerald-400/20 border-emerald-300/50 text-emerald-100 hover:bg-emerald-400/30'
              }`}
              title="Toggle between Mock Demo Mode and Live WebSocket API"
            >
              {apiMode}
            </button>
            <button
              type="button"
              onClick={onLogout}
              className="rounded-full p-1.5 text-emerald-100 hover:bg-white/15 hover:text-white transition-colors cursor-pointer"
              title="Switch phone number"
              aria-label="Switch phone number"
            >
              <LogOut className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Live WS connection strip */}
        <div className="flex items-center justify-between text-[11px] text-emerald-100/90">
          <span className="inline-flex items-center gap-1.5">
            {connectionStatus === 'connected' ? (
              <>
                <span className="w-2 h-2 rounded-full bg-[#25d366] animate-pulse" />
                <Wifi className="w-3 h-3" />
                {apiMode === 'mock' ? 'Connected (Mock WS)' : 'Connected (Live WS)'}
              </>
            ) : connectionStatus === 'connecting' ? (
              <>
                <span className="w-2 h-2 rounded-full bg-amber-300 animate-pulse" />
                Connecting…
              </>
            ) : (
              <>
                <WifiOff className="w-3 h-3 text-rose-300" />
                Disconnected
              </>
            )}
          </span>
          <a
            href={BACKOFFICE_URL}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-emerald-100 hover:text-white underline-offset-2 hover:underline"
          >
            Back Office <ExternalLink className="w-3 h-3" />
          </a>
        </div>
      </header>

      {/* Search bar */}
      <div className="p-2.5 bg-[#f0f2f5] border-b border-slate-200/80 shrink-0">
        <div className="relative">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search site checks…"
            className="w-full rounded-lg bg-white pl-9 pr-3 py-1.5 text-sm text-slate-800 placeholder:text-slate-400 border border-slate-200 focus:outline-none focus:border-[#00a884]"
          />
        </div>
      </div>

      {/* Threads list */}
      <div className="flex-1 overflow-y-auto divide-y divide-slate-100">
        {filtered.length === 0 ? (
          <div className="p-6 text-center space-y-3">
            <div className="w-12 h-12 rounded-full bg-emerald-50 text-emerald-600 mx-auto flex items-center justify-center">
              <MessageSquareDashed className="w-6 h-6" />
            </div>
            <div className="space-y-1">
              <p className="text-sm font-semibold text-slate-800">Waiting for installer message</p>
              <p className="text-xs text-slate-500 leading-relaxed">
                Any audit created for{' '}
                <code className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-800 font-mono">
                  {phoneNumber}
                </code>{' '}
                will pop up here automatically.
              </p>
            </div>
            <button
              type="button"
              disabled={isStartingAudit}
              onClick={onTriggerDemoAudit}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#00a884] hover:bg-[#008f70] disabled:opacity-60 text-white text-xs font-semibold px-3.5 py-2 transition-colors cursor-pointer"
            >
              <BellPlus className="w-3.5 h-3.5" />
              {isStartingAudit
                ? 'Starting audit…'
                : apiMode === 'live'
                  ? 'Start live demo audit'
                  : 'Simulate incoming audit'}
            </button>
          </div>
        ) : (
          filtered.map((thread) => {
            const isSelected = thread.thread_id === activeThreadId
            const statusPill = THREAD_STATUS_PILL[thread.status]
            return (
              <button
                key={thread.thread_id}
                type="button"
                onClick={() => onSelectThread(thread.thread_id)}
                className={`w-full text-left px-3.5 py-3 flex items-start gap-3 transition-colors cursor-pointer ${
                  isSelected ? 'bg-[#e7f8f3]' : 'hover:bg-slate-50'
                }`}
              >
                <div className="w-11 h-11 rounded-full bg-gradient-to-br from-emerald-600 to-teal-700 text-white font-bold text-sm flex items-center justify-center shrink-0 mt-0.5">
                  {getInitials(thread.title)}
                </div>

                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-sm font-semibold text-slate-900 truncate">
                      {thread.title.replace(/^Site\s*Check\s*[·-]\s*/i, '')}
                    </p>
                    <span className="text-[11px] text-slate-400 shrink-0">
                      {formatThreadTimestamp(thread.last_message_at)}
                    </span>
                  </div>

                  <div className="flex items-center justify-between gap-2">
                    <p className="text-xs text-slate-600 truncate">
                      {thread.last_message_preview || thread.installer_company}
                    </p>
                    {thread.unread_count > 0 && (
                      <span className="shrink-0 min-w-5 h-5 rounded-full bg-[#25d366] text-white text-[11px] font-bold flex items-center justify-center px-1.5">
                        {thread.unread_count}
                      </span>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                    <span className={`text-[10px] font-semibold px-1.5 py-0.5 rounded-md ${statusPill.cls}`}>
                      {statusPill.label}
                    </span>
                    {thread.home_tour_status === 'prompted' && (
                      <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded-md bg-teal-100 text-teal-800">
                        POV video optional
                      </span>
                    )}
                    {thread.home_tour_status === 'uploaded' && (
                      <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded-md bg-emerald-100 text-emerald-800">
                        POV video sent
                      </span>
                    )}
                    {thread.total_points > 0 && (
                      <span className="text-[10px] font-medium text-slate-500 bg-slate-100 px-1.5 py-0.5 rounded-md">
                        {thread.completed_points}/{thread.total_points} steps
                      </span>
                    )}
                  </div>
                </div>
              </button>
            )
          })
        )}
      </div>

      {/* Demo footer (works in both Live WS and Mock mode) */}
      <div className="p-2.5 bg-slate-50 border-t border-slate-200 flex items-center justify-between gap-2 shrink-0">
        <button
          type="button"
          disabled={isStartingAudit}
          onClick={onTriggerDemoAudit}
          className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg border border-emerald-300 bg-emerald-50 hover:bg-emerald-100 disabled:opacity-60 text-emerald-800 text-xs font-semibold py-1.5 px-2.5 transition-colors cursor-pointer"
        >
          <BellPlus className="w-3.5 h-3.5" />
          {isStartingAudit
            ? 'Starting…'
            : apiMode === 'live'
              ? 'New live audit'
              : 'Simulate audit'}
        </button>
        {apiMode === 'mock' && (
          <button
            type="button"
            onClick={onResetMockDemo}
            className="inline-flex items-center justify-center gap-1 rounded-lg border border-slate-200 bg-white hover:bg-slate-100 text-slate-600 text-xs font-medium py-1.5 px-2.5 transition-colors cursor-pointer"
            title="Reset local mock data"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            Reset
          </button>
        )}
      </div>
    </aside>
  )
}
