import type { DevBlogPost } from '../types'

export const publicExportApiKeysPost: DevBlogPost = {
  slug: 'public-export-api-and-service-api-keys',
  title: 'Public Service-to-Service Export API & Rotatable API Key Management',
  date: '2026-11-29',
  summary:
    'Exposing /api/v1/public/audits/{audit_id}/export for headless CRM/ERP integrations with per-service rotatable API keys, format/readiness query flags, and a self-serve ServiceApiKeysModal.',
  tags: ['api', 'security', 'export'],
  readingTimeMinutes: 5,
  coverScreenshot: {
    src: '/devblog/screenshots/service-api-keys-modal.png',
    alt: 'Export API & Service Keys modal displaying newly generated key, curl command, and rotate/revoke actions',
    caption:
      'ServiceApiKeysModal showing show-once secret revelation, ready-to-copy X-API-Key curl snippet, and per-service rotate/revoke controls.',
    routeHint: '/office (Export API & Service Keys)',
  },
  relatedFiles: [
    'backend/app/routes/audits.py',
    'backend/app/store/database.py',
    'backoffice-frontend/src/office/v2/components/ServiceApiKeysModal.tsx',
    'backoffice-frontend/src/office/JsonModal.tsx',
    'backend/tests/test_audit_export.py',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'The first canonical JSON export endpoint (`GET /api/v1/audits/{audit_id}/export`) required an interactive backoffice user session from Vonage SMS 2FA. That works when an engineer clicks **Download JSON** in the browser, but blocks automated downstream systems — such as Reonic CRM sync jobs, ERP webhooks, or CAD importers — that need to fetch completed site audits headlessly without human OTP logins.',
      },
      {
        type: 'paragraph',
        text: 'Minting one scoped token per individual audit ID also proved operationally clunky for server-to-server integrations: an external CRM already tracks `audit_id`s and wants one durable, revocable credential per integrating service rather than managing hundreds of per-project secrets.',
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'Rather than exposing per-audit tokens, `backend/app/routes/audits.py` and `backend/app/store/database.py` shifted to **per-service API keys** (`ServiceApiKeyRecord`) paired with a dedicated external export route (`GET /api/v1/public/audits/{audit_id}/export`).',
      },
      {
        type: 'bullets',
        items: [
          '**One key per external service with show-once reveal:** Creating or rotating a key (`POST /api/v1/export-api/keys`, `POST /api/v1/export-api/keys/{key_id}/rotate`) returns the raw secret exactly once (`CreateServiceApiKeyResponse.api_key`) while persisting only its hash and metadata (`key_id`, `service_name`, prefix/timestamps) in SQLite. Rotating a key immediately invalidates the prior secret in place.',
          '**Flexible credential transport + env fallback:** `_extract_export_api_key` accepts keys via `X-API-Key`, `Authorization: Bearer`, or `?api_key=`, and `_validate_service_api_key` checks both active SQLite service keys and an optional static `RSC_EXPORT_API_KEY` environment variable for quick staging pipelines.',
          '**Format & completeness query controls:** External consumers can request `?format=complete` (full bundle including media SHA-256 metadata, voice transcripts, and 3DGS scenes) or `?format=checklist` (compact normalized items + flags), append `?download=true` for a slugified attachment filename, and pass `?require_complete=true` to reject incomplete audits (including unresolved `installer_todo` fields) before importing partial data into a CRM.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'public-export-api-flow',
          title: 'Service API Key Lifecycle & Public Export Request Flow',
          caption:
            'Backoffice operators mint, rotate, or revoke per-service keys in ServiceApiKeysModal; external CRMs authenticate with X-API-Key against /api/v1/public/audits/{audit_id}/export.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'modal',
              label: 'ServiceApiKeysModal',
              sublabel: 'Create / Rotate / Revoke',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'mgmt',
              label: '/api/v1/export-api/keys',
              sublabel: 'require_backoffice_user',
              col: 1,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'store',
              label: 'SQLite Key Store',
              sublabel: 'ServiceApiKeyRecord',
              col: 2,
              row: 0,
              tone: 'indigo',
            },
            {
              id: 'crm',
              label: 'External CRM / ERP',
              sublabel: 'X-API-Key: rsc_...',
              col: 0,
              row: 2,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'pub',
              label: 'GET /public/audits/{id}',
              sublabel: '_validate_service_api_key',
              col: 1,
              row: 2,
              tone: 'amber',
              shape: 'decision',
            },
            {
              id: 'build',
              label: 'Build Export Payload',
              sublabel: 'complete | checklist',
              col: 2,
              row: 2,
              tone: 'sky',
            },
            {
              id: 'resp',
              label: 'Versioned JSON Response',
              sublabel: 'require_complete + download',
              col: 3,
              row: 2,
              tone: 'emerald',
              shape: 'pill',
            },
          ],
          edges: [
            { from: 'modal', to: 'mgmt', tone: 'slate' },
            { from: 'mgmt', to: 'store', label: 'hash + metadata', tone: 'indigo' },
            { from: 'crm', to: 'pub', label: 'X-API-Key', tone: 'sky' },
            { from: 'store', to: 'pub', label: 'verify hash', dashed: true, tone: 'indigo' },
            { from: 'pub', to: 'build', label: 'valid', tone: 'emerald' },
            { from: 'build', to: 'resp', tone: 'emerald' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'In `backend/app/routes/audits.py`, both the authenticated backoffice route and the external service route share `_build_audit_export_payload` and `_render_audit_export_response` so payload schemas never diverge. The public endpoint validates the service API key upfront and returns `401` with `WWW-Authenticate: Bearer` on invalid or revoked credentials:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/routes/audits.py',
          code: `def public_export_audit_json(
    audit_id: str,
    request: Request,
    download: bool = Query(default=False),
    export_format: Literal["complete", "checklist"] = Query(default="complete", alias="format"),
    require_complete: bool = Query(default=False),
    api_key: str | None = Query(default=None),
    container: AppContainer = Depends(get_container),
) -> Any:
    raw_key = _extract_export_api_key(request, api_key)
    if not _validate_service_api_key(raw_key, container):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing service API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = _build_audit_export_payload(audit_id, request, container)
    return _render_audit_export_response(
        payload,
        download=download,
        export_format=export_format,
        require_complete=require_complete,
    )`,
        },
      },
      {
        type: 'paragraph',
        text: 'On the frontend, `ServiceApiKeysModal.tsx` (wired into `BackofficePlatform.tsx` and the Sidebar) lets engineers provision named keys per external integration, copy an exact `curl -H "X-API-Key: ..." "<origin>/api/v1/public/audits/{audit_id}/export"` snippet, rotate keys in place, or revoke compromised keys immediately — backed by live `LivePlatformClient` methods and full `MockPlatformClient` parity.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/service-api-keys-modal.png',
          alt: 'Export API & Service Keys modal showing a provisioned Reonic CRM Sync key and curl command',
          caption:
            'ServiceApiKeysModal after creating a "Reonic CRM Sync" key, showing the one-time secret reveal, copyable curl command, and Rotate / Revoke actions.',
          routeHint: '/office (ServiceApiKeysModal)',
        },
      },
      {
        type: 'callout',
        tone: 'info',
        title: 'Limitations & Next Steps',
        text: 'Service API keys currently grant read access to any `audit_id` across the instance and do not enforce per-key rate limits or IP allowlists. Adding key scopes (e.g., tenant/installer organization filtering), `last_used_at` telemetry alerts, and optional key expiration timestamps would tighten multi-tenant deployments.',
      },
    ],
  },
}
