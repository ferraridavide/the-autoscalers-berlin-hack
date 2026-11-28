import { useState } from 'react'
import { useParams, Link } from 'react-router-dom'
import { Camera, Mic, Volume2, AlertTriangle, CheckCircle2, Send } from 'lucide-react'
import { fixtureInProgress } from '../lib/fixtures'

export function HomeCheckPage() {
  const { token } = useParams<{ token: string }>()
  const [check] = useState(fixtureInProgress)
  const [recording, setRecording] = useState(false)
  const [draftText, setDraftText] = useState('')

  const currentPoint = check.current_point_id ? check.points[check.current_point_id] : undefined
  const lastBotTurn = [...check.turns].reverse().find((t) => t.speaker === 'bot')
  const stepNumber = Math.min(check.completed_points + 1, Math.max(check.total_points, 1))
  const progressPct = Math.round((check.completed_points / Math.max(check.total_points, 1)) * 100)

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col max-w-md mx-auto border-x border-slate-200">
      {/* Top progress header */}
      <header className="bg-white border-b border-slate-200 px-4 py-3">
        <div className="flex items-center justify-between text-xs text-slate-500">
          <span className="font-medium text-slate-700">
            Step {stepNumber} of {check.total_points} · {currentPoint?.title ?? 'Site Check'}
          </span>
          <Link to="/office" className="text-emerald-700 hover:underline">
            Back office →
          </Link>
        </div>
        <div className="mt-2 h-2 w-full rounded-full bg-slate-200 overflow-hidden">
          <div
            className="h-full bg-emerald-600 transition-all"
            style={{ width: `${progressPct}%` }}
          />
        </div>
        <p className="mt-1.5 text-xs text-slate-500 truncate">
          {check.address} · Token: <code className="text-slate-700">{token}</code>
        </p>
      </header>

      {/* Main voice bot card */}
      <main className="flex-1 p-4 space-y-4">
        <section className="rounded-2xl bg-white p-5 shadow-sm border border-slate-200 space-y-3">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-emerald-700">
              <Volume2 className="w-4 h-4" /> Voice Assistant
            </span>
            <button
              type="button"
              className="text-xs font-medium text-slate-600 hover:text-slate-900 px-2.5 py-1 rounded-full border border-slate-200"
            >
              Replay audio
            </button>
          </div>
          <p className="text-base leading-relaxed text-slate-900">
            {lastBotTurn?.text ??
              'Welcome! Tap the microphone and hold to answer, or take a photo when asked.'}
          </p>
        </section>

        {/* Photo thumbnails with pass/retake badges */}
        {currentPoint && currentPoint.photo_checks.length > 0 && (
          <section className="space-y-2">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Photos for this step
            </h2>
            <div className="space-y-2">
              {currentPoint.photo_checks.map((pc) => (
                <div
                  key={pc.file}
                  className={`rounded-xl border p-3 flex items-start gap-3 ${
                    pc.clear && pc.on_target
                      ? 'bg-emerald-50 border-emerald-200'
                      : 'bg-amber-50 border-amber-200'
                  }`}
                >
                  {pc.clear && pc.on_target ? (
                    <CheckCircle2 className="w-5 h-5 text-emerald-600 shrink-0 mt-0.5" />
                  ) : (
                    <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
                  )}
                  <div className="min-w-0 text-sm">
                    <p className="font-medium text-slate-900 truncate">{pc.file}</p>
                    <p className="text-slate-700">
                      {pc.what_is_wrong ??
                        pc.quality.spoken_reasons[0] ??
                        'Photo passed quality checks'}
                    </p>
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        <div className="rounded-lg bg-slate-100 px-3 py-2 text-xs text-slate-600">
          Phase 0 fixture preview — push-to-talk and live camera upload will wire into{' '}
          <code>POST /api/home/{'{token}'}/answer</code> in Phase 1.
        </div>
      </main>

      {/* Bottom controls: Push-to-talk + Camera + Text fallback */}
      <footer className="bg-white border-t border-slate-200 p-4 space-y-3">
        <div className="grid grid-cols-3 gap-3">
          <button
            type="button"
            onPointerDown={() => setRecording(true)}
            onPointerUp={() => setRecording(false)}
            onPointerLeave={() => setRecording(false)}
            className={`col-span-2 flex items-center justify-center gap-2 rounded-2xl py-4 font-semibold text-white transition-colors ${
              recording ? 'bg-rose-600' : 'bg-emerald-600 hover:bg-emerald-700'
            }`}
          >
            <Mic className="w-5 h-5" />
            {recording ? 'Listening… release to send' : 'Hold to talk'}
          </button>
          <label className="flex flex-col items-center justify-center gap-1 rounded-2xl border-2 border-dashed border-slate-300 text-slate-700 hover:border-emerald-500 cursor-pointer py-3 text-xs font-medium">
            <Camera className="w-5 h-5" />
            <span>Take photo</span>
            <input type="file" accept="image/*" capture="environment" className="hidden" />
          </label>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault()
            setDraftText('')
          }}
          className="flex gap-2"
        >
          <input
            type="text"
            value={draftText}
            onChange={(e) => setDraftText(e.target.value)}
            placeholder="Or type an answer (fallback)…"
            className="flex-1 rounded-xl border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-emerald-500"
          />
          <button
            type="submit"
            className="rounded-xl bg-slate-900 text-white px-3.5 py-2 hover:bg-slate-800"
            aria-label="Send text answer"
          >
            <Send className="w-4 h-4" />
          </button>
        </form>
      </footer>
    </div>
  )
}
