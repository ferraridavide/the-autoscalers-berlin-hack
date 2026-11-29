import { useEffect, useRef, useState } from 'react'
import { AlertCircle, Loader2, Send, Sparkles } from 'lucide-react'

export interface InstallerComposerProps {
  homeownerName?: string | null
  onSendMessage: (text: string) => Promise<void>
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

export function InstallerComposer({
  homeownerName,
  onSendMessage,
}: InstallerComposerProps) {
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState<string | null>(null)
  const [showSnippets, setShowSnippets] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)

  useEffect(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 112)}px`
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

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void handleSubmit()
    }
  }

  const recipient = homeownerName?.trim() || 'homeowner'

  return (
    <footer className="shrink-0 bg-[#f0f2f5] border-t border-slate-200/90">
      {/* Optional quick snippets tray */}
      {showSnippets && (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-200/80 bg-[#f0f2f5] px-3.5 py-2">
          <span className="mr-1 text-[11px] font-medium text-slate-500">Quick replies:</span>
          {QUICK_INTERVENTION_SNIPPETS.map((snippet) => (
            <button
              key={snippet.label}
              type="button"
              onClick={() => {
                setDraft(snippet.text)
                setShowSnippets(false)
                textareaRef.current?.focus()
              }}
              className="rounded-full border border-[#00a884]/35 bg-white px-3 py-1 text-xs font-semibold text-[#008069] shadow-2xs transition-colors hover:bg-emerald-50 cursor-pointer"
            >
              {snippet.label}
            </button>
          ))}
        </div>
      )}

      {/* Error banner */}
      {sendError && (
        <div className="flex items-center gap-1.5 border-b border-rose-200 bg-rose-50 px-3.5 py-1.5 text-xs text-rose-700">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
          <span>{sendError}</span>
        </div>
      )}

      {/* WhatsApp-style bottom input bar */}
      <div className="px-2.5 sm:px-3.5 py-2.5">
        <div className="flex items-end gap-1.5 sm:gap-2">
          <button
            type="button"
            onClick={() => setShowSnippets((prev) => !prev)}
            title="Insert quick installer template"
            aria-label="Quick replies"
            className={`rounded-full p-2.5 transition-colors cursor-pointer shrink-0 ${
              showSnippets
                ? 'bg-[#00a884]/15 text-[#008069]'
                : 'text-slate-600 hover:bg-slate-200/80 hover:text-slate-900'
            }`}
          >
            <Sparkles className="w-5 h-5" />
          </button>

          <div className="flex-1 bg-white rounded-2xl border border-slate-200 px-3.5 py-2 focus-within:border-[#00a884] focus-within:ring-1 focus-within:ring-[#00a884]/30">
            <textarea
              ref={textareaRef}
              rows={1}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={handleKeyDown}
              disabled={sending}
              placeholder={`Type a message to ${recipient}…`}
              className="w-full resize-none bg-transparent text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none max-h-28 leading-5 disabled:opacity-60"
            />
          </div>

          <button
            type="button"
            disabled={sending || !draft.trim()}
            onClick={() => void handleSubmit()}
            aria-label="Send message"
            className="rounded-full w-10 h-10 bg-[#00a884] hover:bg-[#008f70] disabled:bg-slate-300 disabled:cursor-not-allowed text-white flex items-center justify-center shadow-xs transition-colors cursor-pointer shrink-0"
          >
            {sending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
          </button>
        </div>
      </div>
    </footer>
  )
}
