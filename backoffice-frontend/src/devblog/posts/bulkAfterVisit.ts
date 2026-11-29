import type { DevBlogPost } from '../types'

export const bulkAfterVisitPost: DevBlogPost = {
  slug: 'bulk-after-visit-ingestion-pipeline',
  title: 'One-Shot Bulk After-Visit Ingestion: Audio Transcription + Parallel Photo Routing',
  date: '2026-11-29',
  summary:
    'Ingesting an entire post-visit audio recording and batch of site photos in one shot — classifying photos across all 12 checklist points in parallel, splitting transcripts by topic, and transitioning straight to review.',
  tags: ['pipeline', 'ai', 'ux'],
  readingTimeMinutes: 5,
  deprecated: true,
  deprecatedReason:
    'Substantially rewritten in commits cbcf83f & a8c35df: bulk_visit.py doubled to 1,387 lines with shared DEFAULT_VISION_MODEL, Q&A transcript routing, slot mapping fixes, and per-item on-site photo corrections.',
  supersededBySlug: 'persistent-flag-dismissal-and-item-photo-corrections',
  coverScreenshot: {
    src: '/devblog/screenshots/bulk-upload-modal.png',
    alt: 'Create New Project modal with Bulk After-Visit Upload mode active',
    caption:
      'NewAuditModal switched into Bulk After-Visit Upload mode, staging a site visit audio recording alongside multiple site photos.',
    routeHint: '/office (New Audit modal)',
  },
  relatedFiles: [
    'backend/app/services/bulk_visit.py',
    'backend/app/routes/audits.py',
    'backoffice-frontend/src/office/v2/components/NewAuditModal.tsx',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'Not every solar or heat pump inspection happens asynchronously via homeowner self-check chat. When a sales consultant or technician visits a house in person, they walk out with a single 10-minute voice recording of the walkthrough and 15–30 unsorted smartphone photos covering the roof, meter cabinet, boiler room, basement hallway, and grid connection box.',
      },
      {
        type: 'paragraph',
        text: 'Forcing an installer to replay that visit point-by-point inside a chat widget or manually drag each photo into 12 separate Reonic checklist slots wastes 15–20 minutes per house after every visit. Unlike interactive homeowner chat — where the agent always knows `current_point_id` — an after-visit dump arrives completely untagged.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/bulk-upload-modal.png',
          alt: 'NewAuditModal in Bulk After-Visit Upload mode with audio and photo dropzones',
          caption:
            'The Create New Project modal offers a toggle between Homeowner Self-Check and Bulk After-Visit Upload so consultants can drop raw field media in one step.',
          routeHint: '/office (New Audit modal)',
        },
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'Added in commit `8f9c421`, `backend/app/services/bulk_visit.py` reuses the exact same checklist schema, OpenCV quality gate, structured extraction (`extract_point_answers`), completeness judge (`judge_point`), cross-checks, and flag engine as the live `SiteCheckSessionAgent` — rather than maintaining a second diverging data model.',
      },
      {
        type: 'bullets',
        items: [
          '**Global photo routing before point extraction:** Instead of asking Gemini Vision to evaluate a photo against one known point, `_BulkPhotoInspectionOut` extends the vision schema with a top-level `point_id` field alongside `slot_part_id`, `visual_issues`, and typed `observations`. All uploaded photos run in parallel via `asyncio`, cutting wall-clock processing time for 20-photo batches.',
          '**Bilingual German/English keyword routing fallback:** `_POINT_KEYWORDS` maps 12 checklist points (including installer-technical points like `pv_roof_pitch_installer`, `hp_wall_penetrations_installer`, and `grid_technical_installer`) to English and German domain terms (`zähler`, `schrank`, `ziegel`, `warmwasser`, `wanddurchbruch`, `§14a`, `steuerbox`). This slices long visit transcripts per point and provides deterministic filename fallback routing when `use_llm=False` or vision fails.',
          '**Trade-off:** Running bulk ingestion synchronously inside project creation gives immediate readiness (`status="submitted"`) when the installer lands on the project workspace, at the cost of a longer submit spinner for large audio + photo payloads.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'bulk-visit-flow',
          title: 'Bulk After-Visit Ingestion Pipeline',
          caption:
            'Raw visit audio and unsorted photos are uploaded, transcribed, classified in parallel across all 12 checklist points, extracted, cross-checked, and landed directly in submitted review state.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'modal',
              label: 'NewAuditModal',
              sublabel: 'audio + N photos staged',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'stt',
              label: 'Audio Transcription',
              sublabel: 'Gradium STT / VoiceMemo',
              col: 1,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'cv',
              label: 'Parallel Vision Router',
              sublabel: 'OpenCV + _BulkPhotoOut',
              col: 2,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'kw',
              label: 'Transcript Slicing',
              sublabel: '_POINT_KEYWORDS (EN/DE)',
              col: 1,
              row: 1,
              tone: 'indigo',
            },
            {
              id: 'bucket',
              label: 'Per-Point Aggregation',
              sublabel: '12 points incl. installer',
              col: 2,
              row: 1,
              tone: 'amber',
            },
            {
              id: 'extract',
              label: 'Extract & Judge',
              sublabel: 'extract_point_answers()',
              col: 3,
              row: 1,
              tone: 'indigo',
            },
            {
              id: 'rules',
              label: 'Mirror + Cross-Check',
              sublabel: 'flags + photo quality',
              col: 3,
              row: 2,
              tone: 'emerald',
            },
            {
              id: 'ready',
              label: 'Audit Submitted',
              sublabel: 'ready for approval UI',
              col: 1,
              row: 2,
              colSpan: 2,
              tone: 'emerald',
              shape: 'pill',
            },
          ],
          edges: [
            { from: 'modal', to: 'stt', label: 'audio', tone: 'sky' },
            { from: 'modal', to: 'cv', label: 'photos[]', tone: 'sky' },
            { from: 'stt', to: 'kw', tone: 'slate' },
            { from: 'kw', to: 'bucket', tone: 'slate' },
            { from: 'cv', to: 'bucket', label: 'point_id', tone: 'emerald' },
            { from: 'bucket', to: 'extract', tone: 'slate' },
            { from: 'extract', to: 'rules', tone: 'emerald' },
            { from: 'rules', to: 'ready', tone: 'emerald' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'On the frontend, `NewAuditModal.tsx` lets an operator stage one visit audio file (`audioFile`) and any number of site photos (`stagedPhotos` with `URL.createObjectURL` previews properly revoked on unmount or reset). On submit, each media asset is uploaded via `onUploadMedia` before dispatching the audit creation request with the uploaded media IDs.',
      },
      {
        type: 'paragraph',
        text: 'On the backend, `backend/app/services/bulk_visit.py` defines `_BulkPhotoInspectionOut` so Gemini Vision assigns each photo to both a checklist `point_id` and its `slot_part_id` in a single multimodal pass, while `_POINT_KEYWORDS` handles bilingual transcript routing and deterministic fallback:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/services/bulk_visit.py',
          code: `class _BulkPhotoInspectionOut(BaseModel):
    point_id: str | None = Field(
        default=None,
        description="Best matching checklist point_id from the provided list, or null if unrelated.",
    )
    slot_part_id: str | None = Field(
        default=None,
        description="Best matching image slot_part_id for that point, or null.",
    )
    slot_confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    on_target: bool = True
    what_is_wrong: str | None = None
    visual_issues: list[str] = Field(default_factory=list)
    clear: bool = True
    observations: list[_BulkVisionObservationOut] = Field(default_factory=list)`,
        },
      },
      {
        type: 'paragraph',
        text: 'Once photos are bucketed and the transcript is sliced, each point runs through `extract_point_answers` and `judge_point`, followed by `mirror_filled_items`, `derive_photo_quality_checkbox`, `run_cross_checks`, and `evaluate_flags`. Because every field lands in the standard `AuditDetail` checklist structure, the engineer immediately gets the unfolded accordion checklist, evidence links, and Approve / Schedule Call / Site Visit actions.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/project-checklist.png',
          alt: 'Unfolded project checklist showing extracted fields, verdicts, and linked evidence',
          caption:
            'After ingestion completes, all extracted items populate the standard Checklist tab with verdicts, confidence badges, and clickable evidence.',
          routeHint: '/office/projects/aud_fischer_sub_002',
        },
      },
      {
        type: 'callout',
        tone: 'warning',
        title: 'Limitations & Next Steps',
        text: 'Very long multi-room recordings (>15 minutes) currently run as a single transcription and keyword-slicing pass inside the request lifecycle. Moving ingestion onto an async background job with WebSocket progress updates (matching the 3DGS job pattern) and speaker diarization between installer and homeowner would improve reliability for large commercial visits.',
      },
    ],
  },
}
