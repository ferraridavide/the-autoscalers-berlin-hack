import { Link } from 'react-router-dom'
import { AlertTriangle, ArrowLeft, Cpu, Layers, Ruler } from 'lucide-react'
import { fixtureSubmitted } from '../lib/fixtures'
import { HouseTourPanel } from './scene3d/HouseTourPanel'

export function Scene3DPage() {
  const check = fixtureSubmitted

  return (
    <div className="min-h-screen bg-slate-50">
      {/* Top nav matching OfficePage / EvalPage */}
      <header className="bg-white border-b border-slate-200 px-6 py-3 flex items-center justify-between">
        <div className="flex items-center gap-6">
          <span className="font-bold text-slate-900">Remote Site Check · 3D House Tour</span>
          <nav className="flex items-center gap-4 text-sm">
            <Link to="/office" className="text-slate-600 hover:text-slate-900">
              Queue &amp; Review
            </Link>
            <Link to="/office/3d" className="font-semibold text-emerald-700">
              3D House Tour
            </Link>
            <Link to="/office/eval" className="text-slate-600 hover:text-slate-900">
              Eval Tab
            </Link>
            <Link to="/home/demo-token-becker" className="text-slate-600 hover:text-slate-900">
              Homeowner App Preview
            </Link>
          </nav>
        </div>
        <Link
          to="/office"
          className="inline-flex items-center gap-1.5 text-xs font-semibold rounded-full bg-slate-100 hover:bg-slate-200 px-3 py-1 text-slate-700 transition-colors"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          Back to Audit Review
        </Link>
      </header>

      <main className="max-w-7xl mx-auto p-6 space-y-6">
        {/* Active check summary banner */}
        <section className="rounded-2xl bg-white border border-slate-200 p-4 flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-0.5">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Active Remote Site Check
              </span>
              <span className="text-xs font-semibold rounded-full bg-amber-100 text-amber-800 px-2.5 py-0.5">
                {check.status}
              </span>
            </div>
            <h1 className="text-lg font-bold text-slate-900">
              {check.address} · {check.homeowner_name}
            </h1>
          </div>

          <div className="flex flex-wrap items-center gap-3 text-xs">
            <div className="inline-flex items-center gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3 py-1.5 text-rose-800 font-semibold">
              <AlertTriangle className="w-3.5 h-3.5 text-rose-600" />
              <span>Mismatch: {check.mismatch.score.toFixed(1)}</span>
              <span className="uppercase text-[11px] bg-white border border-rose-200 rounded-full px-2 py-0.5">
                {check.mismatch.suggestion}
              </span>
            </div>
            <span className="text-slate-500">
              {check.completed_points}/{check.total_points} checklist points complete
            </span>
          </div>
        </section>

        {/* Full-width 3D House Tour Viewer & Reconstruction Manager */}
        <HouseTourPanel auditId={check.check_id ?? 'demo-audit-becker'} />

        {/* Technical pipeline summary cards */}
        <section className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="rounded-2xl bg-white border border-slate-200 p-4 space-y-1.5">
            <div className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase text-emerald-700">
              <Cpu className="w-4 h-4" />
              <span>Cloud Run GPU · NVIDIA L4</span>
            </div>
            <p className="text-sm font-bold text-slate-900">Two-Tier 3DGS Pipeline</p>
            <p className="text-xs text-slate-600 leading-relaxed">
              Use <strong>AnySplat</strong> (~30s) for instant call-time triage or{' '}
              <strong>DA3 Metric + gsplat</strong> (~6m) for crisp DIN cabinet labels and true
              metric scale.
            </p>
          </div>

          <div className="rounded-2xl bg-white border border-slate-200 p-4 space-y-1.5">
            <div className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase text-emerald-700">
              <Layers className="w-4 h-4" />
              <span>Compact .spz Delivery</span>
            </div>
            <p className="text-sm font-bold text-slate-900">10x Smaller Than Raw .ply</p>
            <p className="text-xs text-slate-600 leading-relaxed">
              Reconstructed Gaussian splats are compressed into Niantic/Spark <code>.spz</code>{' '}
              (~3–8 MB per room) and rendered at 60 FPS directly in the browser via{' '}
              <code>@sparkjsdev/spark</code>.
            </p>
          </div>

          <div className="rounded-2xl bg-white border border-slate-200 p-4 space-y-1.5">
            <div className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase text-emerald-700">
              <Ruler className="w-4 h-4" />
              <span>Remote Clearance Verification</span>
            </div>
            <p className="text-sm font-bold text-slate-900">VDE &amp; Inverter Spacing Checks</p>
            <p className="text-xs text-slate-600 leading-relaxed">
              Toggle <strong>Measure</strong> in the viewport to click any two surfaces and verify
              VDE-AR-N 4100 meter-cabinet depth (&ge;1.20 m) and hybrid inverter airflow clearance
              without dispatching a van.
            </p>
          </div>
        </section>
      </main>
    </div>
  )
}
