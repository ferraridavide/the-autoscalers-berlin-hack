import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { fetchLatestEvalReport } from '../api/telemetryClient'
import { useBackofficeAuth } from '../auth/AuthContext'
import { fixtureEvalLatest } from '../lib/fixtures'
import type { EvalResults } from '../types'
import { ClickHouseTelemetryPanel } from './ClickHouseTelemetryPanel'

function pct(value: number): string {
  return `${Math.round(value * 100)}%`
}

export function EvalPage() {
  const { apiMode } = useBackofficeAuth()
  const [data, setData] = useState<EvalResults>(fixtureEvalLatest)

  useEffect(() => {
    let active = true
    void fetchLatestEvalReport(apiMode).then((report) => {
      if (active) setData(report)
    })
    return () => {
      active = false
    }
  }, [apiMode])

  const kpis = [
    { label: 'Verdict accuracy', value: pct(data.point_cases.verdict_accuracy) },
    { label: 'Missing-item recall', value: pct(data.point_cases.missing_recall) },
    { label: 'Retake precision', value: pct(data.point_cases.retake_precision) },
    { label: 'Flag recall', value: pct(data.point_cases.flag_recall) },
    { label: 'Decision accuracy', value: pct(data.simulated_homeowners.decision_accuracy) },
    { label: 'Median turn', value: `${data.point_cases.median_turn_seconds}s` },
  ]

  return (
    <div className="flex min-h-screen flex-col bg-slate-50">
      <header className="flex items-center justify-between border-b border-slate-200 bg-white px-6 py-3.5">
        <div className="flex items-center gap-3">
          <Link to="/office" className="text-lg font-bold tracking-tight text-slate-900 hover:text-slate-700">
            Site Visit Dashboard
          </Link>
          <span className="text-xs font-medium text-slate-400">/</span>
          <span className="text-sm font-semibold text-slate-700">Evaluation</span>
        </div>
        <span className="rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-600">
          {data.is_fixture ? 'Phase 0 Fixture' : `Updated ${data.generated_at}`}
        </span>
      </header>

      <main className="mx-auto w-full max-w-7xl flex-1 space-y-6 p-6">
        {/* Live ClickHouse Real-Time AI Observability & Security */}
        <ClickHouseTelemetryPanel />

        {/* KPI grid */}
        <section className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
          {kpis.map((kpi) => (
            <div key={kpi.label} className="rounded-2xl bg-white border border-slate-200 p-4">
              <p className="text-xs text-slate-500">{kpi.label}</p>
              <p className="text-2xl font-bold text-slate-900 mt-1">{kpi.value}</p>
            </div>
          ))}
        </section>

        {/* Simulated homeowners */}
        <section className="rounded-2xl bg-white border border-slate-200 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-bold text-slate-900">
              Simulated Homeowners (Reonic T1–T3 × Accurate / Sloppy)
            </h2>
            <span className="text-xs text-slate-500">
              {data.simulated_homeowners.runs.length} runs
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="text-xs uppercase text-slate-500 border-b border-slate-200">
                <tr>
                  <th className="py-2 pr-4">Home</th>
                  <th className="py-2 pr-4">Persona</th>
                  <th className="py-2 pr-4">Value Acc</th>
                  <th className="py-2 pr-4">Expected</th>
                  <th className="py-2 pr-4">Suggested</th>
                  <th className="py-2 pr-4">Turns</th>
                  <th className="py-2">Result</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.simulated_homeowners.runs.map((run) => (
                  <tr key={run.case_id}>
                    <td className="py-2.5 pr-4 font-medium text-slate-900">{run.home}</td>
                    <td className="py-2.5 pr-4 capitalize">{run.persona}</td>
                    <td className="py-2.5 pr-4">{pct(run.value_accuracy)}</td>
                    <td className="py-2.5 pr-4 uppercase text-xs font-semibold">
                      {run.expected_decision}
                    </td>
                    <td className="py-2.5 pr-4 uppercase text-xs font-semibold">
                      {run.suggested_decision}
                    </td>
                    <td className="py-2.5 pr-4">{run.turns}</td>
                    <td className="py-2.5">
                      <span
                        className={`text-xs font-semibold px-2 py-0.5 rounded-full ${
                          run.passed
                            ? 'bg-emerald-100 text-emerald-800'
                            : 'bg-rose-100 text-rose-800'
                        }`}
                      >
                        {run.passed ? 'PASS' : 'MISS'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* Known failures */}
        <section className="rounded-2xl bg-white border border-slate-200 p-5 space-y-3">
          <h2 className="text-base font-bold text-slate-900">
            Point-Case Failures ({data.point_cases.failures.length} of {data.point_cases.total})
          </h2>
          <div className="space-y-2">
            {data.point_cases.failures.map((f) => (
              <div
                key={f.case_id}
                className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-sm"
              >
                <div className="flex flex-wrap gap-2 items-center font-medium text-slate-900">
                  <code className="text-xs bg-white px-2 py-0.5 rounded border border-rose-200">
                    {f.case_id}
                  </code>
                  <span>
                    Expected <strong>{f.expected}</strong> · Got <strong>{f.got}</strong>
                  </span>
                </div>
                <p className="text-xs text-slate-700 mt-1">{f.reason}</p>
              </div>
            ))}
          </div>
        </section>
      </main>

      <footer className="flex items-center justify-between border-t border-slate-200 bg-white px-6 py-2.5 text-xs text-slate-500">
        <span>Site Visit Dashboard</span>
        <div className="flex items-center gap-4">
          <Link to="/office" className="font-medium text-slate-600 hover:text-slate-900">
            Dashboard
          </Link>
          <Link to="/office/eval" className="font-semibold text-slate-900">
            Eval Tab
          </Link>
          <Link
            to="/home/demo-token-becker"
            className="font-medium text-slate-600 hover:text-slate-900"
          >
            Homeowner App
          </Link>
        </div>
      </footer>
    </div>
  )
}
