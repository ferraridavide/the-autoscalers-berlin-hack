import type { DevBlogPost } from '../types'

export const visionQualityGatePost: DevBlogPost = {
  slug: 'two-stage-vision-quality-gate-and-risk-flags',
  title: 'Sub-100ms OpenCV Quality Gate, Cached Gemini Vision & Cross-Check Risk Engine',
  date: '2026-11-28',
  summary:
    'Rejecting unusable phone photos locally with OpenCV before calling Gemini Vision, caching results by SHA-256, and surfacing domain risk flags with cross-point contradiction checks.',
  tags: ['vision', 'performance', 'domain-rules'],
  readingTimeMinutes: 5,
  coverScreenshot: {
    src: '/devblog/screenshots/project-flags.png',
    alt: 'Backoffice Flags & Audit tab showing high-severity asbestos and meter cabinet flags',
    caption:
      'High-severity domain risk flags (possible asbestos roof, outdated meter cabinet) linked to exact photo evidence and authoritative guidance URLs.',
    routeHint: '/office/projects/aud_fischer_sub_002',
  },
  relatedFiles: [
    'backend/app/vision/quality.py',
    'backend/app/vision/inspector.py',
    'backend/app/checklist/crosscheck.py',
    'backend/app/checklist/flags.py',
    'backend/app/checklist/rules.yaml',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'Field photos taken by homeowners in dim basements or from street level frequently arrive dark, motion-blurred, clipped by flash glare, or low-resolution. Sending every upload straight to a multimodal LLM adds multi-second latency and token spend just to tell the homeowner to turn on the hallway light.',
      },
      {
        type: 'paragraph',
        text: 'Even when photos are sharp, single-turn extraction misses dangerous discrepancies across a site check. A homeowner might say they have "instantaneous electric hot water only" while their boiler-room photo clearly shows a hot water storage tank, or claim "no existing PV" while panels are visible on the roof. Installers also cannot afford to miss high-severity blockers like corrugated fibre-cement (possible asbestos) roofs or wooden meter boards with porcelain screw-in fuses.',
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'We split image inspection into two stages: a deterministic OpenCV gate (`backend/app/vision/quality.py`) followed by structured Gemini Vision inspection (`backend/app/vision/inspector.py`). Local pixel statistics run in under 100 ms per image and short-circuit severely unreadable uploads via `is_severely_unreadable` without making a network round-trip.',
      },
      {
        type: 'bullets',
        items: [
          '**Resolution-normalized blur:** Resizing the grayscale image to a maximum 800 px edge before computing `cv2.Laplacian(resized, cv2.CV_64F).var()` keeps the `BLUR_LAPLACIAN_THRESHOLD = 55.0` metric consistent between 48 MP phone cameras and compressed messaging uploads.',
          '**Avoiding false blur alerts on dark frames:** Pitch-black photos naturally have near-zero Laplacian variance, so `blurry` is only appended when `brightness >= DARK_BRIGHTNESS_THRESHOLD (55.0)`.',
          '**SHA-256 caching:** Hashing uploaded bytes (`compute_sha256`) and caching `PhotoCheck` payloads in memory (`_MEM_CACHE`) and on disk (`cache/vision/{sha[:24]}_{point_id}.json`) avoids re-paying for repeated photos across eval runs and retries.',
          '**Deterministic rules over LLM verdicts:** Cross-point contradictions (`crosscheck.py`) and safety risk flags (`flags.py` + `rules.yaml`) run deterministically over normalized observation tokens from `vocab.py`. Keeping flags rule-based makes recall auditable and ensures `flag_asbestos_roof` or `flag_old_meter_cabinet` always emit exact photo evidence.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'vision-risk-flow',
          title: 'Two-Stage Vision Gate & Risk Flag Pipeline',
          caption:
            'Severely dark, tiny, or ultra-blurry photos fail fast in <100 ms; passing photos hit the SHA-256 cache or Gemini Vision, then feed deterministic cross-checks and Tavily-enriched flags.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'upload',
              label: 'Photo Upload',
              sublabel: 'compute_sha256()',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'cv',
              label: 'OpenCV Gate (<100ms)',
              sublabel: 'blur / brightness / dims',
              col: 1,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'severe',
              label: 'Severely Unreadable?',
              sublabel: 'brightness<42 | blur<18',
              col: 2,
              row: 0,
              tone: 'amber',
              shape: 'decision',
            },
            {
              id: 'instant',
              label: 'Instant Retake Prompt',
              sublabel: '0 Vision tokens spent',
              col: 3,
              row: 0,
              tone: 'rose',
            },
            {
              id: 'cache',
              label: 'SHA-256 Cache',
              sublabel: '_MEM_CACHE + disk JSON',
              col: 1,
              row: 1,
              tone: 'indigo',
            },
            {
              id: 'gemini',
              label: 'Gemini Vision JSON',
              sublabel: '_VisionInspectionOut',
              col: 2,
              row: 1,
              tone: 'sky',
            },
            {
              id: 'crosscheck',
              label: 'Cross-Checks (C5)',
              sublabel: 'run_cross_checks()',
              col: 2,
              row: 2,
              tone: 'amber',
            },
            {
              id: 'flags',
              label: 'Risk Flag Engine',
              sublabel: 'rules.yaml + Tavily URL',
              col: 3,
              row: 2,
              tone: 'emerald',
            },
          ],
          edges: [
            { from: 'upload', to: 'cv', tone: 'slate' },
            { from: 'cv', to: 'severe', tone: 'slate' },
            { from: 'severe', to: 'instant', label: 'yes', tone: 'rose' },
            { from: 'severe', to: 'cache', label: 'pass', tone: 'emerald' },
            { from: 'cache', to: 'gemini', label: 'miss', tone: 'sky' },
            { from: 'cache', to: 'crosscheck', label: 'hit', dashed: true, tone: 'emerald' },
            { from: 'gemini', to: 'crosscheck', tone: 'slate' },
            { from: 'crosscheck', to: 'flags', tone: 'emerald' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'In `backend/app/vision/quality.py`, `check_photo_quality` loads the image via OpenCV (falling back to Pillow for formats OpenCV rejects), normalizes the longest edge to 800 px, and computes mean brightness, highlight clipping ratio (`resized >= 248`), and Laplacian variance. `is_severely_unreadable` triggers an immediate retake when brightness drops below `42.0`, minimum dimension is under `320` px, or blur variance falls below `18.0`:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/vision/quality.py',
          code: `DARK_BRIGHTNESS_THRESHOLD = 55.0
SEVERE_DARK_THRESHOLD = 42.0
OVEREXPOSED_BRIGHTNESS_THRESHOLD = 232.0
CLIPPED_HIGHLIGHT_RATIO_THRESHOLD = 0.35
BLUR_LAPLACIAN_THRESHOLD = 55.0
MIN_DIMENSION_PX = 320

def is_severely_unreadable(quality: PhotoQuality) -> bool:
    """True when code-only checks alone decisively warrant an instant retake without spending a vision call."""
    if quality.brightness < SEVERE_DARK_THRESHOLD:
        return True
    if "too_small" in quality.issues:
        return True
    if "blurry" in quality.issues and quality.blur < 18.0:
        return True
    return False`,
        },
      },
      {
        type: 'paragraph',
        text: 'Photos that survive the gate are passed to `_call_gemini_vision_sync` in `backend/app/vision/inspector.py` with `response_schema=_VisionInspectionOut` and `temperature=0.1`. Code-level metrics are injected into the prompt so Gemini can combine them with semantic checks (`door_closed`, `finger_in_frame`, `glare`, `wrong_subject`) and emit typed `observations` (`fuse_type="screw_in"`, `board_material="wood"`, `possible_asbestos=true`, `hot_water_tank`, `tile_type`). `_merge_quality_and_vision` unions both issue sets and computes `clear` and `on_target`.',
      },
      {
        type: 'paragraph',
        text: 'Next, `run_cross_checks` (`backend/app/checklist/crosscheck.py`) compares homeowner statements against clear photo observations across all points — catching six contradiction classes including hot-water tank mismatch, undisclosed existing PV or solar thermal collectors, tile-type mismatch, desired kWp exceeding 3D roof capacity by >25%, and heat-pump neighbour distance conflicts. Finally, `evaluate_flags` (`backend/app/checklist/flags.py`) emits structured `Flag` objects and enriches high-severity items with cached Tavily guidance URLs (`resolve_guidance_url`, falling back to curated static URLs from `rules.yaml`).',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/project-flags.png',
          alt: 'Flags & Audit tab with high and medium severity domain risk flags',
          caption:
            'Flags & Audit tab surfacing two high-severity flags (possible asbestos roof and outdated meter cabinet) alongside a medium-severity unknown main fuse warning.',
          routeHint: '/office/projects/aud_fischer_sub_002',
        },
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/project-photos.png',
          alt: 'Photo Gallery tab displaying inspected homeowner photos and quality metadata',
          caption:
            'The Photo Gallery tab aggregates all inspected photos per project with quality metrics and observation pills linked back to checklist items.',
          routeHint: '/office/projects/aud_fischer_sub_002',
        },
      },
      {
        type: 'callout',
        tone: 'warning',
        title: 'Limitations & Next Steps',
        text: 'Global Laplacian variance can penalize intentionally shallow-depth-of-field smartphone shots where a meter sticker is crisp but the wall behind it is blurred. Cropping or weighting variance on central regions — or letting borderline blur (`18.0–55.0`) always defer to Gemini Vision as currently done — reduces false rejections.',
      },
    ],
  },
}
