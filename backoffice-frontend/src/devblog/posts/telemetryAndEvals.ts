import type { DevBlogPost } from '../types'

export const telemetryAndEvalsPost: DevBlogPost = {
  slug: 'otel-clickhouse-pii-telemetry-and-eval-suite',
  title: 'PII-Masked OpenTelemetry/ClickHouse Telemetry & Simulated Homeowner Evals',
  date: '2026-11-29',
  summary:
    'Scrubbing IBANs, German meter serials, dates of birth, and phone numbers before OTLP export to ClickHouse Cloud, paired with 22 point cases and 6 end-to-end simulated homeowner benchmarks.',
  tags: ['observability', 'privacy', 'evals'],
  readingTimeMinutes: 5,
  deprecated: true,
  deprecatedReason:
    'Superseded by commits a8c35df & b4b0249: telemetry now includes ClickHouse Cloud OLAP replication (rsc_audits/rsc_flags/rsc_messages), live /api/v1/eval/latest, and the real-time ClickHouseTelemetryPanel.',
  supersededBySlug: 'hybrid-oltp-clickhouse-olap-and-live-observability',
  coverScreenshot: {
    src: '/devblog/screenshots/eval-suite.png',
    alt: 'AI Quality Evaluations dashboard showing KPI cards, simulated homeowner table, and point-case failures',
    caption:
      'The /office/eval dashboard tracking verdict accuracy, missing-item recall, retake precision, flag recall, simulated homeowner runs, and concrete failure cases.',
    routeHint: '/office/eval',
  },
  relatedFiles: [
    'backend/app/telemetry.py',
    'eval/run_point_cases.py',
    'eval/simulate.py',
    'backoffice-frontend/src/office/EvalPage.tsx',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'A voice-and-vision site check pipeline touches multiple high-latency external APIs on every turn — Gradium STT/TTS, Gemini Vision, Gemini extraction, and Tavily guidance lookups — while processing regulated homeowner data including phone numbers, dates of birth, bank IBANs, and German electricity meter serial numbers (`1ESY…`, `1EBZ…`).',
      },
      {
        type: 'paragraph',
        text: 'Without structured observability, tail latencies and model errors are invisible; without redaction, shipping spans and logs to ClickHouse Cloud leaks PII. Separately, tweaking a vision prompt or extraction rule risks silent regressions on edge cases like mixed porcelain/breaker cabinets or steep ladder roof photos unless there is a repeatable benchmark harness.',
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'We addressed production observability and pre-deploy quality verification as two complementary halves sharing the same domain models:',
      },
      {
        type: 'bullets',
        items: [
          '**Unified OTLP/HTTP + optional SQL dual path (`commit 8c7a968`):** `backend/app/telemetry.py` exports OpenTelemetry traces (`/v1/traces`), logs (`/v1/logs`), and metrics (`/v1/metrics`) over OTLP/HTTP to ClickHouse Cloud (ClickStack) using batched processors (`schedule_delay_millis=2000`, `export_timeout_millis=5000`) so telemetry never blocks API turns.',
          '**Zero-noise test isolation:** `resolve_telemetry_config()` automatically disables exporters whenever `PYTEST_CURRENT_TEST` is present (unless `RSC_TELEMETRY_ALLOW_IN_TESTS=true`), preventing unit tests from polluting production ClickHouse tables or stalling on network timeouts.',
          '**Two-tier eval harness:** `eval/run_point_cases.py` isolates single-point accuracy (including synthetic OpenCV dark/blurry images generated on the fly with `cv2.GaussianBlur`) while `eval/simulate.py` runs the real `SiteCheckSessionAgent` end-to-end across 6 homeowner personas (Becker, Fischer, Hoffmann × accurate/sloppy) to catch multi-turn state machine regressions.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'telemetry-eval-flow',
          title: 'PII-Masked OTel Pipeline & Two-Tier Eval Architecture',
          caption:
            'Runtime FastAPI, agent, and vision spans pass through regex PII redaction before batched OTLP export to ClickHouse, while offline eval scripts publish benchmark snapshots to /office/eval.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'runtime',
              label: 'FastAPI + Agent Spans',
              sublabel: 'agent.handle_turn / vision',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'pii',
              label: 'Regex PII Scrubber',
              sublabel: 'mask_pii() IBAN/meter/DOB',
              col: 1,
              row: 0,
              tone: 'rose',
            },
            {
              id: 'otel',
              label: 'OTel Batch Processors',
              sublabel: 'traces / logs / metrics',
              col: 2,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'ch',
              label: 'ClickHouse Cloud',
              sublabel: 'ClickStack OTLP :4318',
              col: 3,
              row: 0,
              tone: 'emerald',
            },
            {
              id: 'cases',
              label: '22 Point Cases',
              sublabel: 'eval/run_point_cases.py',
              col: 0,
              row: 2,
              tone: 'indigo',
            },
            {
              id: 'sim',
              label: '6 Simulated Homeowners',
              sublabel: 'T1–T3 × Accurate/Sloppy',
              col: 1,
              row: 2,
              tone: 'indigo',
            },
            {
              id: 'json',
              label: 'Benchmark Snapshot',
              sublabel: 'eval/results/latest.json',
              col: 2,
              row: 2,
              tone: 'amber',
            },
            {
              id: 'ui',
              label: 'Eval Dashboard UI',
              sublabel: '/office/eval (EvalPage)',
              col: 3,
              row: 2,
              tone: 'emerald',
            },
          ],
          edges: [
            { from: 'runtime', to: 'pii', tone: 'slate' },
            { from: 'pii', to: 'otel', label: 'redacted', tone: 'rose' },
            { from: 'otel', to: 'ch', label: '2s batch', tone: 'emerald' },
            { from: 'cases', to: 'json', tone: 'slate' },
            { from: 'sim', to: 'json', tone: 'slate' },
            { from: 'json', to: 'ui', tone: 'emerald' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'Every event payload and log text passes through `mask_pii` in `backend/app/telemetry.py` before export. The compiled regular expressions target the exact sensitive categories flagged in the Reonic dataset — European IBANs, German meter serial numbers (`1[A-Z]{3}\\d{8,14}`), numeric or named-month dates of birth, and international phone numbers:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/telemetry.py',
          code: `_RE_IBAN = re.compile(r"\\b[A-Z]{2}\\d{2}(?:\\s?[A-Z0-9]{4}){3,7}\\b", re.IGNORECASE)
_RE_METER = re.compile(r"\\b1[A-Z]{3}\\d{8,14}\\b", re.IGNORECASE)
_RE_DOB = re.compile(
    r"\\b(?:\\d{1,2}[./-]\\d{1,2}[./-](?:19|20)\\d{2}|\\d{1,2}\\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\\s+(?:19|20)\\d{2})\\b",
    re.IGNORECASE,
)
_RE_PHONE = re.compile(r"(?:\\+|00)\\d[\\d\\s\\-]{7,15}\\d")

def mask_pii(text: str | None) -> str:
    """Redact dates of birth, meter serial numbers, IBANs, and phone numbers before logging."""
    if not text:
        return ""
    masked = _RE_IBAN.sub("[REDACTED_IBAN]", text)
    masked = _RE_METER.sub("[REDACTED_METER]", masked)
    masked = _RE_DOB.sub("[REDACTED_DOB]", masked)
    masked = _RE_PHONE.sub("[REDACTED_PHONE]", masked)
    return masked`,
        },
      },
      {
        type: 'paragraph',
        text: 'Instrumented spans across `SiteCheckSessionAgent` (`agent.start_session`, `agent.handle_turn`) and `inspector.py` (`llm.gemini_vision`) record `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `vision.bytes`, and histogram latencies (`turn_latency_hist`, `llm_latency_hist`, `vision_latency_hist`), with live telemetry status exposed directly on `GET /health`.',
      },
      {
        type: 'paragraph',
        text: 'For offline regression testing, `eval/simulate.py` drives `SiteCheckSessionAgent` against scripted `TruthSheet` personas (up to 30 turns per session) and writes combined KPIs — verdict accuracy, missing-item recall, retake precision, flag recall, decision accuracy, median turn seconds, and explicit point-case failure diagnostics — to `eval/results/latest.json`, rendered in the backoffice at `/office/eval` (`EvalPage.tsx`).',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/eval-suite.png',
          alt: 'AI Quality Evaluations view showing 6 KPI cards, 6 simulated homeowner runs, and point-case failure cards',
          caption:
            'EvalPage displaying KPI aggregates (90% verdict accuracy, 100% flag recall, 3.8s median turn), per-persona simulation outcomes, and concrete failure diagnoses.',
          routeHint: '/office/eval',
        },
      },
      {
        type: 'callout',
        tone: 'warning',
        title: 'Limitations & Next Steps',
        text: '`EvalPage.tsx` currently reads the bundled `fixtureEvalLatest` JSON snapshot at build time rather than fetching live historical benchmark runs from ClickHouse or a backend `/api/v1/eval/latest` endpoint. Wiring `EvalPage` to pull run history over time would let the team track prompt and model drift across commits.',
      },
    ],
  },
}
