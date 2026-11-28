import { useEffect, useRef, useState } from 'react'
import {
  AlertCircle,
  Bot,
  CornerDownLeft,
  Loader2,
  Pause,
  Play,
  Send,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import type { AgentState, AuditStatus } from '../../../../../api/contracts'

export interface InstallerComposerProps {
  agentState: AgentState
  auditStatus: AuditStatus
  homeownerName?: string | null
  currentPointTitle?: string | null
  onSendMessage: (text: string) => Promise<void>
  onToggleAgentPause: (paused: boolean) => Promise<void>
}

const QUICK_INTERVENTION_SNIPPETS: Array<{ label: string; text: string }> = [
  {
    label: 'Request clearer photo',
    text: 'Hi! Could you please send one more well-lit photo showing the full area clearly?',
  },
  {
    label: 'Taking over manually',
    text: 'Hi! This is your solar installer stepping in directly to help you wrap up the remaining item.',
  },
  {
    label: 'Confirming site detail',
    text: 'Quick question from our technical team: could you confirm whether there is clear wall space next to the meter cabinet?',
  },
]

const DONE_STATUSES = new Set<AuditStatus>(['approved', 'call', 'visit'])

export function InstallerComposer({
  agentState,
  auditStatus,
  homeownerName,
  currentPointTitle,
  onSendMessage,
  onToggleAgentPause,
}: InstallerComposerProps) {
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [togglingPause, setTogglingPause] = useState(false)
  const [sendError, setSendError] = useState<string | null>(null)
  const [showSnippets, setShowSnippets] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)

  const isPaused = agentState === 'paused'
  const isCompleted = agentState === 'completed' || DONE_STATUSES.has(auditStatus)
  const isAgentActive = !isPaused && !isCompleted && agentState !== 'error'

  useEffect(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 132)}px`
  }, [draft])

  async function handleSubmit() {
    const trimmed = draft.trim()
    if (!trimmed || sending) return
    setSending(true)
    setSendError(null)
    try {
      await onSendMessage(trimmed)
      setDraft('')
      setShowSnippets(false)
    } catch (err) {
      setSendError(err instanceof Error ? err.message : 'Failed to send message')
    } finally {
      setSending(false)
      textareaRef.current?.focus()
    }
  }

  async function handleTogglePause(nextPaused: boolean) {
    if (togglingPause) return
    setTogglingPause(true)
    setSendError(null)
    try {
      await onToggleAgentPause(nextPaused)
    } catch (err) {
      setSendError(err instanceof Error ? err.message : 'Failed to update AI agent state')
    } finally {
      setTogglingPause(false)
    }
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void handleSubmit()
    }
  }

  const recipient = homeownerName?.trim() || 'homeowner'

  return (
    <div className="shrink-0 border-t border-slate-200 bg-white">
      {/* Agent takeover status strip */}
      <div
        className={`flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2 text-xs ${
          isPaused
            ? 'border-emerald-200/80 bg-emerald-50/70 text-emerald-900'
            : isCompleted
              ? 'border-slate-200/80 bg-slate-50 text-slate-600'
              : 'border-slate-200/70 bg-slate-50/80 text-slate-600'
        }`}
      >
        <div className="flex min-w-0 items-center gap-2">
          {isPaused ? (
            <>
              <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-emerald-700">
                <ShieldCheck className="h-3.5 w-3.5" />
              </span>
              <span className="font-semibold text-emerald-900">Manual Takeover Active</span>
              <span className="hidden text-emerald-700/90 sm:inline">
                · AI agent is paused — your messages go directly to {recipient}
              </span>
            </>
          ) : isCompleted ? (
            <>
              <Bot className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              <span>
                Audit session is closed — direct messages will still deliver to {recipient}.
              </span>
            </>
          ) : (
            <>
              <span className="relative flex h-2 w-2 shrink-0">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-indigo-400 opacity-75" />
                <span className="relative inline-flex h-2 w-2 rounded-full bg-indigo-500" />
              </span>
              <span className="truncate">
                <strong className="font-semibold text-slate-800">AI Agent active</strong>
                {currentPointTitle ? (
                  <span className="text-slate-500"> on {currentPointTitle}</span>
                ) : null}
                <span className="hidden text-slate-500 md:inline">
                  {' '}
                  — pause first to avoid overlapping replies
                </span>
              </span>
            </>
          )}
        </div>

        <div className="flex items-center gap-2">
          {isAgentActive && (
            <button
              type="button"
              disabled={togglingPause}
              onClick={() => void handleTogglePause(true)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-300/90 bg-amber-50 px-2.5 py-1 text-[11px] font-semibold text-amber-900 transition-colors hover:bg-amber-100 disabled:opacity-50"
            >
              {togglingPause ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <Pause className="h-3 w-3" />
              )}
              Pause Agent &amp; Take Over
            </button>
          )}
          {isPaused && (
            <button
              type="button"
              disabled={togglingPause}
              onClick={() => void handleTogglePause(false)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-emerald-800 transition-colors hover:bg-emerald-50 disabled:opacity-50"
            >
              {togglingPause ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <Play className="h-3 w-3" />
              )}
              Resume AI Agent
            </button>
          )}
        </div>
      </div>

      {/* Optional quick snippets tray */}
      {showSnippets && (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-100 bg-slate-50/50 px-4 py-2">
          <span className="mr-1 text-[11px] font-medium text-slate-400">Quick replies:</span>
          {QUICK_INTERVENTION_SNIPPETS.map((snippet) => (
            <button
              key={snippet.label}
              type="button"
              onClick={() => {
                setDraft(snippet.text)
                setShowSnippets(false)
                textareaRef.current?.focus()
              }}
              className="rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 transition-colors hover:border-emerald-300 hover:bg-emerald-50/60 hover:text-emerald-900"
            >
              {snippet.label}
            </button>
          ))}
        </div>
      )}

      {/* Composer input area */}
      <div className="px-4 py-3">
        {sendError && (
          <div className="mb-2 flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs text-rose-700">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" />
            <span>{sendError}</span>
          </div>
        )}

        <div className="flex items-end gap-2.5">
          <div className="relative flex-1">
            <textarea
              ref={textareaRef}
              rows={1}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={handleKeyDown}
              disabled={sending}
              placeholder={`Send direct installer message to ${recipient}...`}
              className="block max-h-32 min-h-[40px] w-full resize-none rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 pr-10 text-sm text-slate-900 placeholder:text-slate-400 transition-colors focus:border-emerald-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-emerald-500/15 disabled:opacity-60"
            />
            <button
              type="button"
              onClick={() => setShowSnippets((prev) => !prev)}
              title="Insert quick installer template"
              className={`absolute right-2 bottom-2 flex h-7 w-7 items-center justify-center rounded-lg transition-colors ${
                showSnippets
                  ? 'bg-emerald-100 text-emerald-700'
                  : 'text-slate-400 hover:bg-slate-200/70 hover:text-slate-700'
              }`}
            >
              <Sparkles className="h-3.5 w-3.5" />
            </button>
          </div>

          <button
            type="button"
            disabled={sending || !draft.trim()}
            onClick={() => void handleSubmit()}
            className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-xl bg-emerald-600 px-4 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400"
          >
            {sending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Send className="h-3.5 w-3.5" />
            )}
            <span>Send</span>
          </button>
        </div>

        <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-400">
          <span className="inline-flex items-center gap-1">
            <ShieldCheck className="h-3 w-3 text-emerald-600" />
            Delivered as <strong className="font-medium text-slate-600">Installer Intervention</strong>
          </span>
          <span className="hidden items-center gap-1 sm:inline-flex">
            <CornerDownLeft className="h-3 w-3" />
            Enter to send · Shift+Enter for new line
          </span>
        </div>
      </div>
    </div>
  )
}
