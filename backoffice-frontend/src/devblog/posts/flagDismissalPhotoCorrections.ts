import type { DevBlogPost } from '../types'

export const flagDismissalPhotoCorrectionsPost: DevBlogPost = {
  slug: 'persistent-flag-dismissal-and-item-photo-corrections',
  title: 'Persistent Flag Dismissal, On-Site Item Photo Corrections & Interactive Lightbox',
  date: '2026-11-29',
  summary:
    'Closing the human-in-the-loop review gap with persistent flag dismissal that auto-completes linked checklist items, per-item on-site photo re-inspection, and an overhauled zoom/retake PhotoLightbox.',
  tags: ['workflow', 'vision', 'ux'],
  readingTimeMinutes: 6,
  coverScreenshot: {
    src: '/devblog/screenshots/flags-dismiss-ui.png',
    alt: 'Flags & Audit tab showing refined severity cards and inline dismiss confirmation popover',
    caption:
      'Refined Flags & Audit tab with severity filter pills, collapsible proof disclosures, and an inline confirmation popover that persists flag dismissal.',
    routeHint: '/office/projects/aud_fischer_sub_002',
  },
  relatedFiles: [
    'backend/app/store/database.py',
    'backend/app/routes/audits.py',
    'backend/app/services/bulk_visit.py',
    'backoffice-frontend/src/office/v2/components/project-detail/ProjectFlagsTab.tsx',
    'backoffice-frontend/src/office/v2/components/project-detail/gallery/PhotoLightbox.tsx',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'Early versions of the backoffice treated AI flags and bulk-ingested photos as mostly read-only artifacts. When an engineer verified on a quick call that a flagged "old meter cabinet" or "possible asbestos roof" was actually a false positive — or snapped a single clear replacement photo on site — dismissing a flag only hid it in local React state, leaving the underlying checklist item stuck in `conflict` or `needs_more` and blocking project approval.',
      },
      {
        type: 'paragraph',
        text: 'Meanwhile, the initial bulk after-visit pipeline hardcoded `gemini-2.5-flash` separately from `inspector.py`, struggled with multi-speaker Q&A transcripts, and had no targeted way to upload one corrected photo for a specific checklist item without rerunning the entire audit.',
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'A sequence of five focused commits (`cbcf83f`, `8d1895a`, `0201111`, `b3a439b`, `fcfc981`) unified the human-in-the-loop correction loop across storage, vision re-evaluation, WebSockets, and UI:',
      },
      {
        type: 'bullets',
        items: [
          '**Atomic flag dismissal + linked checklist resolution (`fcfc981`):** Dismissing a flag via `POST /api/v1/audits/{audit_id}/flags/{flag_id}/dismiss` should not leave orphaned `conflict` or `needs_more` items behind. `SQLiteStore.dismiss_flag` acquires the store lock, removes the flag, flips every linked item in `flag.item_ids` to `status="complete"` with `source="installer"`, recalculates each touched point’s verdict, and broadcasts four live WebSocket events (`checklist.point_updated`, `audit.flags_updated`, `audit.state_changed`, and homeowner `thread.updated`).',
          '**Per-item photo correction with sibling re-derivation (`a8c35df` / `cbcf83f`):** `apply_item_photo_correction` in `backend/app/services/bulk_visit.py` lets an installer upload a replacement photo straight onto `POST /api/v1/audits/{audit_id}/items/{item_id}/photo`. It shares `DEFAULT_VISION_MODEL` from `inspector.py`, clears stale slot retakes on acceptance, re-runs deterministic derive rules (`apply_point_derive_rules`) for sibling fields on the same point, and re-executes audit-wide cross-checks, mirroring, and risk flags.',
          '**Inline review ergonomics (`8d1895a`, `0201111`, `b3a439b`):** `ProjectFlagsTab.tsx` replaced noisy expanded blocks with severity filter pills, collapsible proof drawers, and a two-step confirm dismiss popover, while `PhotoLightbox.tsx` was rebuilt with `1× / 1.5× / 2×` click-drag zoom/pan, keyboard navigation, and an inline retake composer pre-filled by `buildDefaultRetakeReason`.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'flag-dismiss-photo-flow',
          title: 'Human-in-the-Loop Flag Dismissal & Item Photo Correction Loop',
          caption:
            'Engineers either dismiss false-positive flags atomically in SQLite or upload targeted replacement photos that re-run vision, sibling derive rules, cross-checks, and WebSocket sync.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'flags_ui',
              label: 'Dismiss Flag Popover',
              sublabel: 'POST /flags/{id}/dismiss',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'db',
              label: 'SQLite dismiss_flag()',
              sublabel: 'mark linked items complete',
              col: 1,
              row: 0,
              tone: 'emerald',
            },
            {
              id: 'ws',
              label: '4-Event WS Fan-Out',
              sublabel: 'platform + homeowner',
              col: 3,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'photo_ui',
              label: 'On-Site Photo Fix',
              sublabel: 'POST /items/{id}/photo',
              col: 0,
              row: 2,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'inspect',
              label: 'inspect_photo()',
              sublabel: 'OpenCV + shared vision model',
              col: 1,
              row: 2,
              tone: 'sky',
            },
            {
              id: 'derive',
              label: 'Sibling Derive + Extract',
              sublabel: 'clear stale slot retakes',
              col: 2,
              row: 2,
              tone: 'indigo',
            },
            {
              id: 'recheck',
              label: 'Cross-Check & Flags',
              sublabel: 'recompute audit verdicts',
              col: 3,
              row: 2,
              tone: 'amber',
            },
          ],
          edges: [
            { from: 'flags_ui', to: 'db', tone: 'emerald' },
            { from: 'db', to: 'ws', label: 'point/flags/state', tone: 'sky' },
            { from: 'photo_ui', to: 'inspect', tone: 'slate' },
            { from: 'inspect', to: 'derive', label: 'clear & on_target', tone: 'emerald' },
            { from: 'derive', to: 'recheck', tone: 'slate' },
            { from: 'recheck', to: 'ws', label: 'updated audit', tone: 'sky' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'Inside `backend/app/store/database.py`, `SQLiteStore.dismiss_flag` updates both the flag list and every checklist point referencing `target_flag.item_ids` inside a single locked transaction, automatically promoting a point to `verdict="complete"` and clearing stale `retake` / `conflicts` lists once all items in that point are resolved:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/store/database.py',
          code: `if flagged_item_ids:
    for point in checklist.points.values():
        touched = False
        for item_id, item in point.items.items():
            if item_id in flagged_item_ids:
                item.status = "complete"
                item.source = "installer"
                touched = True
        if not touched:
            continue
        if point.items and all(
            it.status in ("complete", "not_applicable", "hidden")
            for it in point.items.values()
        ):
            point.verdict = "complete"
            point.retake = []
            point.conflicts = []
            point.missing = []`,
        },
      },
      {
        type: 'paragraph',
        text: 'For photo corrections, `apply_item_photo_correction` in `backend/app/services/bulk_visit.py` runs `inspect_photo` against the target item’s candidate image slots, appends a persisted `"On-Site Installer"` chat attachment so the Photo Gallery resolves thumbnails seamlessly, clears rejected retakes for that slot, and re-runs `apply_point_derive_rules`, `run_cross_checks`, `derive_photo_quality_checkbox`, `mirror_filled_items`, and `evaluate_flags` across the entire audit — emitting an `item_photo_corrected` span and analytics event to ClickHouse.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/flags-dismiss-ui.png',
          alt: 'Flags & Audit tab with dismiss confirmation popover open on a high-severity flag',
          caption:
            'Refined ProjectFlagsTab with severity filter bar, collapsible evidence proof, and persistent dismiss confirmation.',
          routeHint: '/office/projects/aud_fischer_sub_002',
        },
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/photo-lightbox-retake.png',
          alt: 'Overhauled PhotoLightbox displaying zoom controls, observations, and inline retake composer',
          caption:
            'Overhauled PhotoLightbox supporting 1×/1.5×/2× pan-zoom inspection, keyboard navigation, and direct homeowner retake requests.',
          routeHint: '/office/projects/aud_fischer_sub_002 (Photo Lightbox)',
        },
      },
      {
        type: 'callout',
        tone: 'warning',
        title: 'Limitations & Next Steps',
        text: 'Flag dismissal currently deletes the flag row from `audit.flags` rather than storing a soft-deleted `dismissed_at` / `dismissed_by` audit trail, meaning a subsequent full re-evaluation (for example after another photo upload) could re-trigger the same rule. Recording dismissed flag IDs with operator rationale in SQLite would keep dismissals sticky across re-runs while preserving compliance history.',
      },
    ],
  },
}
