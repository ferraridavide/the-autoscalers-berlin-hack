import type { DevBlogPost } from '../types'

export const canonicalAuditExportPost: DevBlogPost = {
  slug: 'canonical-complete-audit-json-export',
  title: 'Canonical Complete Audit Export & CRM/ERP Readiness Gating',
  date: '2026-11-29',
  summary:
    'Bundling checklist items, photo/voice evidence, media SHA-256 metadata, transcriptions, and 3DGS scenes into a versioned JSON export contract with strict completeness gating.',
  tags: ['architecture', 'api', 'export'],
  readingTimeMinutes: 5,
  deprecated: true,
  deprecatedReason:
    'Superseded by the Public Export API (/api/v1/public/audits/{audit_id}/export) with per-service rotatable API keys (ServiceApiKeyRecord), X-API-Key auth, format/require_complete flags, and ServiceApiKeysModal.',
  supersededBySlug: 'public-export-api-and-service-api-keys',
  coverScreenshot: {
    src: '/devblog/screenshots/audit-json-export-modal.png',
    alt: 'Audit JSON Export modal displaying Complete Export, Checklist Output, and Raw Audit tabs',
    caption:
      'JsonModal presenting the versioned Complete Export payload alongside Checklist Output and Raw Audit views with one-click copy and slugified JSON download.',
    routeHint: '/office/projects/aud_fischer_sub_002 (Export)',
  },
  relatedFiles: [
    'backend/app/routes/audits.py',
    'backoffice-frontend/src/office/JsonModal.tsx',
    'backoffice-frontend/src/office/contextJson.ts',
    'backend/tests/test_audit_export.py',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'Finishing a remote site check inside the backoffice is only half the workflow — solar and heat pump installers need to push the verified site assessment into downstream CRM, ERP, or CAD planning systems (such as Reonic). Previously, exporting an audit only serialized raw internal `AuditDetail` state, leaving media URLs, SHA-256 hashes, voice transcription records, and reconstructed 3DGS scenes scattered across separate API endpoints.',
      },
      {
        type: 'paragraph',
        text: 'Worse, partial audits looked deceptively export-ready. Because installer-only fields (`installer_todo`) are hidden from homeowners during chat, a homeowner could finish 100% of their interactive turns while mandatory engineering fields (like wall penetrations or §14a grid control box details) remained unanswered.',
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'Commits `a8c35df` and `b4b0249` introduced a single canonical export contract (`AuditExportPayload`, `export_version="1.0"`) served by `GET /api/v1/audits/{audit_id}/export` and mirrored client-side in `contextJson.ts` for offline/mock parity.',
      },
      {
        type: 'bullets',
        items: [
          '**Strict completeness predicate (`are_all_audit_steps_complete`):** Both backend (`audits.py`) and frontend (`contextJson.ts`) implement the exact same completeness check: an audit is marked `all_steps_complete=true` only when every single checklist item — explicitly including `installer_todo` fields — has moved out of `needs_more`, `conflict`, and `installer_todo`, with zero unresolved retakes.',
          '**Three targeted JSON views in one modal:** Engineers debugging raw WebSocket state need different structure than an ERP webhook consumer. `JsonModal.tsx` offers **Complete Export** (the full versioned CRM bundle, defaulted when complete), **Checklist Output** (normalized `items` + `flags` map mapping internal statuses to `filled | missing | conflict | needs human | not_applicable`), and **Raw Audit**.',
          '**Safe slugified downloads + server/client parity:** Passing `?download=true` streams a `Content-Disposition: attachment` response with `_slugify_export_filename`, while `JsonModal` fetches the live server export and gracefully falls back to `buildCompleteAuditExport(audit)` in Mock Mode.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'audit-export-flow',
          title: 'Canonical Audit JSON Export & Completeness Gating',
          caption:
            'GET /api/v1/audits/{id}/export aggregates SQLite audit detail, media SHA-256 metadata, voice transcripts, and 3D scenes into a versioned payload verified by are_all_audit_steps_complete.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'trigger',
              label: 'Export Action / API',
              sublabel: 'JsonModal / GET /export',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'audit',
              label: 'Audit + Checklist',
              sublabel: 'store.get_installation()',
              col: 1,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'media',
              label: 'Media & Transcripts',
              sublabel: 'SHA-256 + voice_transcriptions',
              col: 2,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'scenes',
              label: '3DGS Scenes',
              sublabel: 'scene_service.list_scenes()',
              col: 3,
              row: 0,
              tone: 'indigo',
            },
            {
              id: 'gate',
              label: 'All Steps Complete?',
              sublabel: 'incl. installer_todo',
              col: 1,
              row: 1,
              colSpan: 2,
              tone: 'amber',
              shape: 'decision',
            },
            {
              id: 'bundle',
              label: 'AuditExportPayload v1.0',
              sublabel: 'summary + checklist_output',
              col: 2,
              row: 2,
              tone: 'emerald',
            },
            {
              id: 'download',
              label: 'Modal / File Download',
              sublabel: 'site_audit_<slug>.json',
              col: 3,
              row: 2,
              tone: 'emerald',
              shape: 'pill',
            },
          ],
          edges: [
            { from: 'trigger', to: 'audit', tone: 'slate' },
            { from: 'trigger', to: 'media', tone: 'slate' },
            { from: 'trigger', to: 'scenes', tone: 'slate' },
            { from: 'audit', to: 'gate', tone: 'slate' },
            { from: 'media', to: 'bundle', tone: 'sky' },
            { from: 'scenes', to: 'bundle', tone: 'indigo' },
            { from: 'gate', to: 'bundle', label: 'all_steps_complete', tone: 'emerald' },
            { from: 'bundle', to: 'download', label: '?download=true', tone: 'emerald' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'In `backend/app/routes/audits.py`, `export_audit_json` joins four data sources — the core `AuditDetail`, `list_media_for_installation` (including byte size, dimensions, duration, and `sha256`), `list_voice_transcriptions`, and non-demo `scenes3d` jobs — into an `AuditExportPayload` wrapped with top-level rollup counts (`AuditExportSummary`) and the normalized `_build_checklist_output` map:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/routes/audits.py',
          code: `payload = AuditExportPayload(
    export_version="1.0",
    exported_at=utc_now(),
    audit_id=audit.audit_id,
    mode=audit.mode,
    status=audit.status,
    all_steps_complete=are_all_audit_steps_complete(audit),
    summary=AuditExportSummary(
        address=audit.address,
        homeowner_name=audit.homeowner_name,
        homeowner_phone=audit.homeowner_phone,
        total_points=checklist_summary.total_points,
        completed_points=checklist_summary.completed_points,
        ...
    ),
    audit=audit,
    checklist_output=_build_checklist_output(audit),
    media=export_media,
    voice_transcriptions=voice_transcriptions,
    scenes3d=scenes3d_data,
)`,
        },
      },
      {
        type: 'paragraph',
        text: 'On the frontend, `backoffice-frontend/src/office/contextJson.ts` mirrors the completeness gate (`areAllAuditStepsComplete` and `countUnansweredAuditItems`) so the project header and `Flags & Audit` tab can display exact remaining-item counts before an engineer opens `JsonModal.tsx`:',
      },
      {
        type: 'code',
        block: {
          language: 'typescript',
          filename: 'backoffice-frontend/src/office/contextJson.ts',
          code: `export function areAllAuditStepsComplete(audit: AuditDetail): boolean {
  const points = Object.values(audit.checklist.points)
  if (points.length === 0) return false
  if (audit.checklist.total_points > 0 && points.length < audit.checklist.total_points) {
    return false
  }
  for (const pt of points) {
    if (pt.verdict === 'needs_more' || pt.verdict === 'conflict') return false
    if (pt.verdict !== 'complete' && pt.retake.length > 0) return false
    for (const item of Object.values(pt.items)) {
      if (
        item.status === 'needs_more' ||
        item.status === 'conflict' ||
        item.status === 'installer_todo'
      ) {
        return false
      }
    }
  }
  return true
}`,
        },
      },
      {
        type: 'paragraph',
        text: 'The backend contract is locked down by 356+ lines of API tests in `backend/tests/test_audit_export.py`, covering incomplete vs. fully resolved checklists, `Content-Disposition` filename slugification, and media/transcript inclusion.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/audit-json-export-modal.png',
          alt: 'JsonModal showing Complete Export, Checklist Output, and Raw Audit tabs with copy and download buttons',
          caption:
            'Audit JSON modal inside ProjectWorkspace providing live server export inspection, clipboard copy, and local .json download.',
          routeHint: '/office/projects/aud_fischer_sub_002 (Export)',
        },
      },
      {
        type: 'callout',
        tone: 'info',
        title: 'Limitations & Next Steps',
        text: 'Exported `media[].url` entries currently reference relative backend paths (`/api/v1/media/...`), so external ERP consumers must either fetch them with an authenticated session or use signed export links. Scoped, revocable per-audit export tokens (`AuditExportTokenRecord` in `database.py`) are already being wired to enable secure headless CRM pulls.',
      },
    ],
  },
}
