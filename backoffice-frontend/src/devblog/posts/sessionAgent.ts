import type { DevBlogPost } from '../types'

export const sessionAgentPost: DevBlogPost = {
  slug: 'deterministic-session-agent-and-voice-pipeline',
  title: 'Deterministic Checklist State Machine + Voice AI Pipeline',
  date: '2026-11-28',
  summary:
    'Keeping checklist step progression deterministic in Python while scoping Gemini to vision, extraction, and judging — plus Gradium voice turns and safety-gated installer items.',
  tags: ['architecture', 'ai', 'voice'],
  readingTimeMinutes: 5,
  coverScreenshot: {
    src: '/devblog/screenshots/clientchat-homeowner.png',
    alt: 'Homeowner WhatsApp-style voice and photo chat interface',
    caption:
      'Homeowner chat UI guiding Fam. Becker through the meter cabinet retake step with quick replies and voice playback.',
    routeHint: 'clientchat :5174/',
  },
  relatedFiles: [
    'backend/app/agent/session_agent.py',
    'backend/app/checklist/points.yaml',
    'backend/app/agent/extract.py',
    'backend/app/agent/judge.py',
    'backend/app/agent/voice.py',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'Solar PV, battery, and heat pump pre-installation site checks normally require an engineer to drive on site just to gather a structured Reonic checklist: meter cabinet interior photos, roof tile type, hot water tank setup, narrowest basement doorway dimensions, and grid connection box stickers. Asking homeowners to fill out a 30+ field web form produces missing fields, blurry photos, and abandonment.',
      },
      {
        type: 'paragraph',
        text: 'A free-form conversational LLM agent introduces the opposite failure mode. Left to control conversation flow, a model skips required checklist items, drifts off script, or asks homeowners unsafe technical questions such as climbing onto a roof to measure pitch or inspecting §14a grid control relays. At the same time, homeowners reply with messy multi-turn inputs: voice memos, partial answers split across messages, and photos that need immediate retakes.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/clientchat-homeowner.png',
          alt: 'Homeowner WhatsApp-style chat showing voice instructions and retake flow',
          caption:
            'The homeowner client (clientchat-frontend) renders outbound TTS voice instructions, reference photos, and contextual quick-reply pills per checklist point.',
          routeHint: 'clientchat :5174/',
        },
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'Two designs were open: an open-ended tool-calling LLM loop that decides what to ask next, or a deterministic state machine that owns transitions while delegating perceptual and NLP subtasks to LLMs. Commit `97fbc01` and the docstring in `SiteCheckSessionAgent` show an explicit commitment to the second approach: a deterministic state machine always picks the next checklist point, and Gemini only inspects photos, extracts structured field values, and assists completeness judging.',
      },
      {
        type: 'bullets',
        items: [
          '**Predictable progression & eval repeatability:** Driving point order from `backend/app/checklist/points.yaml` guarantees every interactive step is visited in order, supports targeted follow-up rounds (`status == "more_requested"`), and allows the evaluation suite in `eval/simulate.py` to test full sessions offline with `use_llm=False`.',
          '**Hard safety boundary:** Points tagged for installers (`pv_roof_pitch_installer`, `hp_wall_penetrations_installer`, `grid_technical_installer`) are never queued in `homeowner` mode. `_build_installer_todo_points` pre-populates them as `installer_todo` (unless 3D LoD2 aerial geometry already measured a non-assumed `pv_roof_pitch`).',
          '**Trade-off:** A point-by-point machine feels more structured than a completely free-flowing chat. We inferred this was accepted intentionally because Reonic checklist completion and zero missed mandatory items matter more than open-ended small talk.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'session-agent-flow',
          title: 'SiteCheckSessionAgent Turn Execution Flow',
          caption:
            'Each homeowner message flows through audio transcription, parallel photo inspection, cumulative text extraction, completeness judging, and deterministic next-point selection.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'msg',
              label: 'Homeowner Turn',
              sublabel: 'text / voice / photo',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'stt',
              label: 'Gradium STT',
              sublabel: 'transcribe_audio()',
              col: 1,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'vision',
              label: 'Vision Pipeline',
              sublabel: 'inspect_photos_parallel()',
              col: 2,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'extract',
              label: 'Extract + Judge',
              sublabel: 'extract.py / judge.py',
              col: 3,
              row: 0,
              tone: 'indigo',
            },
            {
              id: 'verdict',
              label: 'Point Complete?',
              sublabel: 'complete / skipped / cap',
              col: 3,
              row: 1,
              tone: 'amber',
              shape: 'decision',
            },
            {
              id: 'retake',
              label: 'Follow-up / Retake',
              sublabel: 'build_retake_reply()',
              col: 1,
              row: 1,
              tone: 'rose',
            },
            {
              id: 'next',
              label: 'Deterministic Next',
              sublabel: '_find_next_point()',
              col: 2,
              row: 2,
              tone: 'emerald',
            },
            {
              id: 'finalize',
              label: 'Cross-Check & Flags',
              sublabel: 'mirror + status=submitted',
              col: 0,
              row: 2,
              tone: 'emerald',
            },
          ],
          edges: [
            { from: 'msg', to: 'stt', tone: 'slate' },
            { from: 'stt', to: 'vision', tone: 'slate' },
            { from: 'vision', to: 'extract', tone: 'slate' },
            { from: 'extract', to: 'verdict', tone: 'slate' },
            { from: 'verdict', to: 'retake', label: 'needs_more', tone: 'rose' },
            { from: 'verdict', to: 'next', label: 'done', tone: 'emerald' },
            { from: 'next', to: 'finalize', label: 'no points left', tone: 'emerald' },
            { from: 'next', to: 'msg', label: 'ask next point', dashed: true, tone: 'sky' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'The state machine lives in `backend/app/agent/session_agent.py` inside `SiteCheckSessionAgent`. At session start (`_start_session_inner`), all interactive points from `points.yaml` are pre-seeded with `verdict="needs_more"` alongside installer-only `installer_todo` entries so the installer backoffice renders full progress from step 1. On each homeowner message, `_collect_point_text` concatenates every homeowner message tied to the current `point_id` plus any newly transcribed audio so multi-turn clarifications combine cleanly.',
      },
      {
        type: 'paragraph',
        text: 'Next-step selection in `_find_next_point` is pure Python with zero LLM calls. When an installer sends a project back with `status == "more_requested"`, it walks only `audit.requested_point_ids`; otherwise it scans forward from the current index and wraps around for any remaining unfinished points:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/agent/session_agent.py',
          code: `def _find_next_point(
    self,
    audit: AuditDetail,
    all_points: dict[str, PointCheck],
    current_point_id: str,
    *,
    na_blocks: set[str],
) -> tuple[Point | None, int, int]:
    if audit.status == "more_requested" and audit.requested_point_ids:
        req_points = [
            self._points_by_id[pid]
            for pid in audit.requested_point_ids
            if pid in self._points_by_id
        ]
        total = len(req_points)
        for idx, pt in enumerate(req_points, start=1):
            if pt.point_id == current_point_id:
                continue
            pc = all_points.get(pt.point_id)
            if pc is None or pc.verdict == "needs_more":
                return pt, idx, total
        return None, total, total

    interactive = self._ordered_interactive_points(audit, not_applicable_blocks=na_blocks)
    total = len(interactive)
    done_verdicts = {"complete", "conflict", "skipped"}
    ids = [p.point_id for p in interactive]
    start_pos = ids.index(current_point_id) + 1 if current_point_id in ids else 0
    search_order = list(range(start_pos, total)) + list(range(0, start_pos))
    for pos in search_order:
        pt = interactive[pos]
        pc = all_points.get(pt.point_id)
        if pc is None or pc.verdict not in done_verdicts:
            return pt, pos + 1, total
    return None, total, total`,
        },
      },
      {
        type: 'paragraph',
        text: 'After extraction and judging, `_apply_mirroring_and_photo_quality` mirrors duplicate checklist fields across PV, heat pump, and grid blocks using `mirror_filled_items` and derives `grid_pv_photo_quality` automatically. Follow-up quick replies are generated dynamically in `_followup_quick_replies` based on whichever required `Radio` or `Checkbox` item is still empty, or a `Skip photo for now` pill when a retake is pending (commit `cb04168` added a 1-retry skip cap on photos so homeowners never get trapped in an infinite loop).',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/project-conversation.png',
          alt: 'Backoffice Chat tab monitoring live agent retake state and voice messages',
          caption:
            'In the backoffice Chat tab, engineers monitor the active session state, replay TTS/voice turns, pause the agent, or take over directly.',
          routeHint: '/office/projects/aud_becker_live_001',
        },
      },
      {
        type: 'callout',
        tone: 'info',
        title: 'Limitations & Next Steps',
        text: 'The state machine currently assumes each homeowner reply addresses `current_point_id`. Supporting out-of-order unsolicited answers (e.g., uploading a roof photo during the meter cabinet step) would require lightweight intent routing before extraction, similar to the multi-point classifier already built for bulk after-visit uploads.',
      },
    ],
  },
}
