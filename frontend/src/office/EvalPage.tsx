import { Link } from 'react-router-dom'
import { fixtureEvalLatest } from '../lib/fixtures'

function pct(value: number): string {
  return `${Math.round(value * 100)}%`
}

export function EvalPage() {
  const data = fixtureEvalLatest

  const kpis = [
    { label: 'Verdict accuracy', value: pct(data.point_cases.verdict_accuracy) },
    { label: 'Missing-item recall', value: pct(data.point_cases.missing_recall) },
    { label: 'Retake precision', value: pct(data.point_cases.retake_precision) },
    { label: 'Flag recall', value: pct(data.point_cases.flag_recall) },
    { label: 'Decision accuracy', value: pct(data.simulated_homeowners.decision_accuracy) },
    { label: 'Median turn', value: `${data.point_cases.median_turn_seconds}s` },
  ]

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="bg-white border-b border-slate-200 px-6 py-3 flex items-center justify-between">
        <div className="flex items-center gap-6">
          <span className="font-bold text-slate-900">Remote Site Check · Evaluation</span>
          <nav className="flex items-center gap-4 text-sm">
            <Link to="/office" className="text-slate-600 hover:text-slate-900">
              Queue &amp; Review
            </Link>
            <Link to="/office/eval" className="font-semibold text-emerald-700">
              Eval Tab
            </Link>
            <Link to="/home/demo-token-becker" className="text-slate-600 hover:text-slate-900">
              Homeowner App Preview
            </Link>
          </nav>
        </div>
        <span className="text-xs rounded-full bg-slate-100 px-3 py-1 text-slate-600">
          {data.is_fixture ? 'Phase 0 Fixture' : `Updated ${data.generated_at}`}
        </span>
      </header>

      <main className="max-w-7xl mx-auto p-6 space-y-6">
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
                  <th className="py-2 pr-4">Mismatch</th>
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
                    <td className="py-2.5 pr-4 font-mono">{run.mismatch_score.toFixed(1)}</td>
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
    </div>
  )
}
