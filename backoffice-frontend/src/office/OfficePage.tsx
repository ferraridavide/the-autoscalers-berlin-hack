import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  CheckCircle2,
  PhoneCall,
  Car,
  RotateCcw,
  ExternalLink,
  Camera,
  Mic,
} from 'lucide-react'
import { fixtureSubmitted } from '../lib/fixtures'
import type { FilledItem, ItemStatus } from '../types'
import { HouseTourPanel } from './scene3d/HouseTourPanel'

const STATUS_BADGE: Record<ItemStatus, string> = {
  complete: 'bg-emerald-100 text-emerald-800',
  needs_more: 'bg-amber-100 text-amber-800',
  conflict: 'bg-rose-100 text-rose-800',
  installer_todo: 'bg-indigo-100 text-indigo-800',
  not_applicable: 'bg-slate-100 text-slate-600',
  hidden: 'bg-slate-100 text-slate-400',
}

export function OfficePage() {
  const check = fixtureSubmitted

  const allItems = useMemo(() => {
    const list: Array<{ pointId: string; pointTitle: string; item: FilledItem }> = []
    for (const [pointId, point] of Object.entries(check.points)) {
      for (const item of Object.values(point.items)) {
        list.push({ pointId, pointTitle: point.title || pointId, item })
      }
    }
    return list
  }, [check])

  const [selectedItemId, setSelectedItemId] = useState<string>(allItems[0]?.item.item_id ?? '')
  const selectedEntry = allItems.find((e) => e.item.item_id === selectedItemId) ?? allItems[0]

  const allPhotos = useMemo(
    () =>
      Object.values(check.points).flatMap((p) =>
        p.photo_checks.map((pc) => ({ pointTitle: p.title || p.point_id, photo: pc }))
      ),
    [check]
  )

  return (
    <div className="min-h-screen bg-slate-50">
      {/* Top nav */}
      <header className="bg-white border-b border-slate-200 px-6 py-3 flex items-center justify-between">
        <div className="flex items-center gap-6">
          <span className="font-bold text-slate-900">Remote Site Check · Back Office</span>
          <nav className="flex items-center gap-4 text-sm">
            <Link to="/office" className="font-semibold text-emerald-700">
              Queue &amp; Review
            </Link>
            <Link to="/office/3d" className="text-slate-600 hover:text-slate-900">
              3D House Tour
            </Link>
            <Link to="/office/eval" className="text-slate-600 hover:text-slate-900">
              Eval Tab
            </Link>
            <Link
              to="/home/demo-token-becker"
              className="text-slate-600 hover:text-slate-900"
            >
              Homeowner App Preview
            </Link>
          </nav>
        </div>
        <span className="text-xs rounded-full bg-slate-100 px-3 py-1 text-slate-600">
          Phase 0 Fixture
        </span>
      </header>

      <main className="max-w-7xl mx-auto p-6 space-y-6">
        {/* Queue summary + Mismatch & Manual Decision banner */}
        <section className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="rounded-2xl bg-white border border-slate-200 p-4 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase text-slate-500">Submitted Check</span>
              <span className="text-xs font-semibold rounded-full bg-amber-100 text-amber-800 px-2.5 py-0.5">
                {check.status}
              </span>
            </div>
            <h1 className="text-lg font-bold text-slate-900">{check.address}</h1>
            <p className="text-sm text-slate-600">
              {check.homeowner_name} · {check.completed_points}/{check.total_points} points complete
            </p>
          </div>

          <div className="lg:col-span-2 rounded-2xl bg-white border border-rose-200 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <AlertTriangle className="w-5 h-5 text-rose-600" />
                <span className="font-semibold text-slate-900">
                  Mismatch score: {check.mismatch.score.toFixed(1)}
                </span>
                <span className="text-xs font-semibold uppercase rounded-full bg-rose-100 text-rose-800 px-2.5 py-0.5">
                  Suggested: {check.mismatch.suggestion}
                </span>
              </div>
              <div className="flex flex-wrap gap-2">
                <button className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 text-white px-3 py-1.5 text-xs font-semibold hover:bg-emerald-700">
                  <CheckCircle2 className="w-3.5 h-3.5" /> Approve
                </button>
                <button className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 text-white px-3 py-1.5 text-xs font-semibold hover:bg-amber-700">
                  <PhoneCall className="w-3.5 h-3.5" /> Approve after call
                </button>
                <button className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 text-white px-3 py-1.5 text-xs font-semibold hover:bg-rose-700">
                  <Car className="w-3.5 h-3.5" /> Physical visit needed
                </button>
                <button className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white text-slate-800 px-3 py-1.5 text-xs font-semibold hover:bg-slate-50">
                  <RotateCcw className="w-3.5 h-3.5" /> Ask homeowner for more
                </button>
              </div>
            </div>
            <ul className="text-xs text-slate-700 space-y-1">
              {check.mismatch.reasons.map((r, idx) => (
                <li key={idx} className="flex items-center justify-between">
                  <span>• {r.text}</span>
                  <span className="font-mono text-rose-700">+{r.weight.toFixed(1)}</span>
                </li>
              ))}
            </ul>
          </div>
        </section>

        {/* Flags row */}
        <section className="space-y-2">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Domain Flags ({check.flags.length})
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {check.flags.map((flag) => (
              <div
                key={flag.flag_id}
                className={`rounded-xl border p-3.5 text-sm space-y-1.5 ${
                  flag.level === 'high'
                    ? 'bg-rose-50 border-rose-200'
                    : 'bg-amber-50 border-amber-200'
                }`}
              >
                <div className="flex items-center justify-between text-xs font-semibold uppercase">
                  <span className={flag.level === 'high' ? 'text-rose-700' : 'text-amber-700'}>
                    {flag.level} {flag.needs_site_visit ? '· Site visit required' : ''}
                  </span>
                  {flag.guidance_url && (
                    <a
                      href={flag.guidance_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-slate-700 hover:underline normal-case"
                    >
                      Guidance <ExternalLink className="w-3 h-3" />
                    </a>
                  )}
                </div>
                <p className="text-slate-900">{flag.text}</p>
              </div>
            ))}
          </div>
        </section>

        {/* 3D House Tour (Gaussian Splatting) */}
        <section>
          <HouseTourPanel auditId={check.check_id ?? 'demo-audit-becker'} compact />
        </section>

        {/* 3-column detail: Left photo slots · Middle checklist · Right evidence pane */}
        <section className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Photo slots */}
          <div className="lg:col-span-3 rounded-2xl bg-white border border-slate-200 p-4 space-y-3">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Photo Slots ({allPhotos.length})
            </h2>
            <div className="space-y-2.5">
              {allPhotos.map(({ pointTitle, photo }) => (
                <div
                  key={photo.file}
                  className="rounded-xl border border-slate-200 p-3 text-xs space-y-1.5 bg-slate-50"
                >
                  <div className="flex items-center justify-between font-medium text-slate-900">
                    <span className="inline-flex items-center gap-1.5">
                      <Camera className="w-3.5 h-3.5 text-slate-500" />
                      {pointTitle}
                    </span>
                    <span className="text-emerald-700">{Math.round(photo.slot_confidence * 100)}%</span>
                  </div>
                  <p className="font-mono text-slate-600">{photo.file}</p>
                  <div className="flex flex-wrap gap-1">
                    {photo.observations.map((obs) => (
                      <span
                        key={`${obs.key}-${String(obs.value)}`}
                        className="rounded bg-white border border-slate-200 px-1.5 py-0.5 text-[11px] text-slate-700"
                      >
                        {obs.key}: {String(obs.value)}
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Checklist */}
          <div className="lg:col-span-5 rounded-2xl bg-white border border-slate-200 p-4 space-y-2">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Checklist Items ({allItems.length})
            </h2>
            <div className="divide-y divide-slate-100">
              {allItems.map(({ pointTitle, item }) => {
                const isSelected = selectedEntry?.item.item_id === item.item_id
                return (
                  <button
                    key={item.item_id}
                    type="button"
                    onClick={() => setSelectedItemId(item.item_id)}
                    className={`w-full text-left p-3 rounded-xl transition-colors ${
                      isSelected ? 'bg-emerald-50 ring-1 ring-emerald-300' : 'hover:bg-slate-50'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs text-slate-500">{pointTitle}</span>
                      <span
                        className={`text-[11px] font-semibold px-2 py-0.5 rounded-full ${STATUS_BADGE[item.status]}`}
                      >
                        {item.status}
                      </span>
                    </div>
                    <p className="text-sm font-semibold text-slate-900 mt-0.5">{item.title}</p>
                    <p className="text-sm text-slate-700 mt-0.5">
                      {item.display_value ?? (item.value ? String(item.value) : '—')}
                    </p>
                  </button>
                )
              })}
            </div>
          </div>

          {/* Evidence pane */}
          <div className="lg:col-span-4 rounded-2xl bg-white border border-slate-200 p-4 space-y-3">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Evidence &amp; Provenance
            </h2>
            {selectedEntry ? (
              <div className="space-y-3 text-sm">
                <div>
                  <p className="font-semibold text-slate-900">{selectedEntry.item.title}</p>
                  <p className="text-xs text-slate-500">
                    Confidence: {Math.round(selectedEntry.item.confidence * 100)}% · Source:{' '}
                    {selectedEntry.item.source}
                  </p>
                </div>
                {selectedEntry.item.note && (
                  <p className="rounded-lg bg-amber-50 border border-amber-200 p-2.5 text-xs text-amber-900">
                    {selectedEntry.item.note}
                  </p>
                )}
                <div className="space-y-2">
                  {selectedEntry.item.evidence.length === 0 ? (
                    <p className="text-xs text-slate-500">No homeowner evidence recorded yet.</p>
                  ) : (
                    selectedEntry.item.evidence.map((ev, idx) => (
                      <div
                        key={idx}
                        className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1 text-xs"
                      >
                        <div className="flex items-center gap-1.5 font-semibold uppercase text-slate-600">
                          {ev.type === 'voice' ? (
                            <Mic className="w-3.5 h-3.5" />
                          ) : (
                            <Camera className="w-3.5 h-3.5" />
                          )}
                          <span>{ev.type}</span>
                          {ev.file && <span className="font-mono normal-case">· {ev.file}</span>}
                        </div>
                        {ev.quote && (
                          <blockquote className="text-slate-800 italic">“{ev.quote}”</blockquote>
                        )}
                      </div>
                    ))
                  )}
                </div>
              </div>
            ) : null}
          </div>
        </section>
      </main>
    </div>
  )
}
