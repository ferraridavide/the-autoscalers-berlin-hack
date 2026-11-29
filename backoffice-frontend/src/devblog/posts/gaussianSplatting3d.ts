import type { DevBlogPost } from '../types'

export const gaussianSplatting3dPost: DevBlogPost = {
  slug: 'browser-3d-gaussian-splatting-tour-studio',
  title: 'In-Browser 3D Gaussian Splatting (SPZ v2) Tour Studio & VDE Rulers',
  date: '2026-11-28',
  summary:
    'Dual-mode Cloud Run L4 GPU / local Niantic SPZ v2 reconstruction pipeline paired with a SparkJS + Three.js viewer, p5–p95 floater-resistant camera framing, risk pins, and metric VDE clearance rulers.',
  tags: ['3d', 'webgl', 'gcp'],
  readingTimeMinutes: 5,
  coverScreenshot: {
    src: '/devblog/screenshots/scene3d-studio.png',
    alt: '3D Site Tours Studio showing interactive Gaussian Splatting utility room with risk pins',
    caption:
      '3D Site Tours Studio rendering a metric-calibrated utility room splat scene with clickable VDE risk pins, camera presets, and clearance measurement controls.',
    routeHint: '/office/3d',
  },
  relatedFiles: [
    'backend/app/services/scene3d.py',
    'backend/app/routes/scenes3d.py',
    'backoffice-frontend/src/office/scene3d/SplatViewer.tsx',
    'backoffice-frontend/src/office/scene3d/HouseTourPanel.tsx',
    'backoffice-frontend/src/api/scenes3dClient.ts',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'Flat 2D photos of cramped German basement utility rooms (*Hauswirtschaftsraum*) make spatial judgement hard. Installers need to verify VDE-AR-N 4100 working clearance in front of the meter cabinet, confirm wall space and airflow clearances for a hybrid inverter or heat pump buffer tank, and see how copper manifolds route around doorways — all without driving out to the house.',
      },
      {
        type: 'paragraph',
        text: 'Shipping raw 3D Gaussian Splatting (`.ply`) point clouds to a browser is impractical: uncompressed PLY files routinely exceed 100 MB, GPU reconstruction jobs take minutes on cloud accelerators, and floating outlier splats far outside the room frequently wreck Three.js bounding-box framing and `OrbitControls` zoom limits.',
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'We paired Niantic’s compressed SPZ v2 binary format (`SPZ_MAGIC = 0x5053474E`, gzip-compressed quantized Gaussians) with `@sparkjsdev/spark` (`SparkRenderer` + `SplatMesh`) on top of Three.js. SPZ shrinks scenes down to a few megabytes (e.g., `284.6k Gaussians` in `6.1 MB .spz`) so installers can orbit walkthroughs interactively in the browser.',
      },
      {
        type: 'bullets',
        items: [
          '**Dual execution modes (`gcp` vs. `local_demo`):** `backend/app/services/scene3d.py` supports production GCP Cloud Run Jobs (`nvidia-l4` GPU in `europe-west4`, GCS V4 signed upload URLs up to `500 MiB`, and webhook progress callbacks) alongside an out-of-the-box `local_demo` mode that writes spec-compliant Niantic SPZ v2 binaries and OpenCV keyframes with zero GPU setup.',
          '**Percentile bounds over raw `Box3`:** Early 3DGS reconstructions contain sparse outlier floaters metres away from the room. `computeRobustSplatBounds` in `SplatViewer.tsx` samples up to 3,000 splats and takes the `p5..p95` percentile box (`center = p50`) so OrbitControls stay locked cleanly inside the real room.',
          '**Offline/procedural resilience:** If a backend or signed `.spz` URL is unavailable in mock mode, `SplatViewer.tsx` falls back to `buildProceduralUtilityRoom()` — a deterministic (`mulberry32(42026)`) Gaussian utility room with invisible raycast proxy planes so metric measuring and risk-pin camera flights stay 100% interactive.',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'scene3d-flow',
          title: 'Dual-Mode 3DGS Reconstruction & SparkJS Browser Viewer',
          caption:
            'Walkthrough videos upload via signed URLs into either the GCP L4 GPU reconstruction job or local SPZ v2 demo pipeline, producing compressed .spz scenes streamed into SparkJS WebGL2.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'req',
              label: 'Request Upload URL',
              sublabel: 'POST /scenes3d/upload-url',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'mode',
              label: 'Execution Mode?',
              sublabel: 'gcp vs local_demo',
              col: 1,
              row: 0,
              tone: 'amber',
              shape: 'decision',
            },
            {
              id: 'gcp',
              label: 'GCP Cloud Run L4 GPU',
              sublabel: 'GCS V4 PUT + 3DGS worker',
              col: 2,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'local',
              label: 'Local SPZ v2 Pipeline',
              sublabel: 'OpenCV keyframes + NGSP',
              col: 2,
              row: 1,
              tone: 'indigo',
            },
            {
              id: 'spz',
              label: 'Compressed .spz + Meta',
              sublabel: 'presets, risk_pins, rulers',
              col: 3,
              row: 0,
              tone: 'emerald',
            },
            {
              id: 'spark',
              label: 'SparkJS SplatMesh',
              sublabel: 'WebGL2 + Three.js',
              col: 3,
              row: 1,
              tone: 'emerald',
            },
            {
              id: 'bounds',
              label: 'p5..p95 Robust Bounds',
              sublabel: 'computeRobustSplatBounds()',
              col: 2,
              row: 2,
              tone: 'slate',
            },
            {
              id: 'tools',
              label: 'Pins & VDE Rulers',
              sublabel: 'camera flight + 3D raycast',
              col: 3,
              row: 2,
              tone: 'rose',
            },
          ],
          edges: [
            { from: 'req', to: 'mode', tone: 'slate' },
            { from: 'mode', to: 'gcp', label: 'gcp', tone: 'sky' },
            { from: 'mode', to: 'local', label: 'local_demo', tone: 'amber' },
            { from: 'gcp', to: 'spz', label: 'webhook', tone: 'emerald' },
            { from: 'local', to: 'spz', tone: 'emerald' },
            { from: 'spz', to: 'spark', tone: 'emerald' },
            { from: 'spark', to: 'bounds', tone: 'slate' },
            { from: 'bounds', to: 'tools', tone: 'rose' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'Job orchestration in `backend/app/services/scene3d.py` models each reconstruction as a `Scene3DJob` progressing through `awaiting_upload -> queued -> extracting_frames -> reconstructing_3dgs -> compressing_spz -> ready | failed`. Each job persists structured `camera_presets`, `risk_pins` (with severity, 3D coordinates, clearance notes, and action hints), and `metric_rulers`, plus `Scene3DProgressDetail` metrics polled from GCS worker updates, Cloud Run execution status, or authenticated webhooks.',
      },
      {
        type: 'paragraph',
        text: 'In `backoffice-frontend/src/office/scene3d/SplatViewer.tsx`, once `SplatMesh` finishes loading, `computeRobustSplatBounds` strides across up to 3,000 Gaussians and trims the outer 5% tails on each axis before computing the OrbitControls radius and padded camera clamp:',
      },
      {
        type: 'code',
        block: {
          language: 'typescript',
          filename: 'backoffice-frontend/src/office/scene3d/SplatViewer.tsx',
          code: `if (xs.length >= 20) {
  xs.sort((a, b) => a - b)
  ys.sort((a, b) => a - b)
  zs.sort((a, b) => a - b)
  const n = xs.length
  const p5 = Math.floor(n * 0.05)
  const p50 = Math.floor(n * 0.5)
  const p95 = Math.min(n - 1, Math.floor(n * 0.95))
  minVec = new THREE.Vector3(xs[p5], ys[p5], zs[p5])
  maxVec = new THREE.Vector3(xs[p95], ys[p95], zs[p95])
  center = new THREE.Vector3(xs[p50], ys[p50], zs[p50])
}`,
        },
      },
      {
        type: 'paragraph',
        text: 'Clicking any `RiskPin3D` pill smoothly animates camera position, target, and FOV (`CameraAnimation`), while toggling Measure mode lets engineers place two 3D points to compute metric clearances directly in the viewport. The viewer is embedded both in the standalone 3D Site Tours Studio (`/office/3d`) and per-project inside the `3D Site Tour` tab via `HouseTourPanel.tsx`.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/scene3d-studio.png',
          alt: '3D Site Tours Studio viewport showing Gaussian utility room, risk pins, and camera preset buttons',
          caption:
            'The SparkJS WebGL2 viewport inside /office/3d showing 284.6k Gaussians, metric calibration badge (DA3), severity-coded risk pins, and preset camera viewpoints.',
          routeHint: '/office/3d',
        },
      },
      {
        type: 'callout',
        tone: 'warning',
        title: 'Limitations & Next Steps',
        text: 'Metric accuracy depends on upstream depth calibration (`metric_scale_calibrated`, e.g., Depth Anything 3 / ARKit scale). Without a physical scale anchor (such as a known DIN meter cabinet width or LiDAR pose metadata), point-to-point rulers remain relative estimates and should still be double-checked before ordering custom switchgear.',
      },
    ],
  },
}
