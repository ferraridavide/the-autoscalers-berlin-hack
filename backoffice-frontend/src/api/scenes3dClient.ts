/**
 * Client for 3D House Tour (Gaussian Splatting) reconstruction & viewing.
 *
 * Talks to FastAPI endpoints under `/api/v1/scenes3d/...` and
 * `/api/v1/audits/{auditId}/scenes3d`, with a seamless offline/local-demo
 * fallback so the installer UI remains 100% interactive even without the
 * backend or GCP Cloud Run GPU pipeline running.
 */

import { getApiMode } from './index'
import { getStoredAuthToken, notifyUnauthorized } from './authClient'

export type Scene3DStatus =
  | 'awaiting_upload'
  | 'queued'
  | 'extracting_frames'
  | 'reconstructing_3dgs'
  | 'compressing_spz'
  | 'ready'
  | 'failed'

export type Scene3DPreset = 'fast' | 'quality'

export type RiskPinSeverity = 'high' | 'medium' | 'low' | 'info'

export interface CameraPreset {
  id: string
  label: string
  position: [number, number, number]
  target: [number, number, number]
  fov?: number
  description?: string
}

export interface RiskPin3D {
  id: string
  label: string
  severity: RiskPinSeverity
  position: [number, number, number]
  camera_position?: [number, number, number]
  description: string
  clearance_note?: string
  action_hint?: string
  checklist_item_id?: string
}

export interface MetricRuler3D {
  id: string
  label: string
  start: [number, number, number]
  end: [number, number, number]
  distance_meters?: number | null
  color?: string
}

export type Scene3DProgressSource = 'worker_gcs' | 'cloud_run' | 'webhook' | 'local_demo'

export interface Scene3DProgressDetail {
  substage?: string | null
  engine_used?: string | null
  current_step?: number | null
  total_steps?: number | null
  keyframes_extracted?: number | null
  elapsed_seconds?: number | null
  eta_seconds?: number | null
  metrics?: Record<string, unknown>
  source?: Scene3DProgressSource | null
  cloud_run_state?: string | null
  updated_at?: string | null
}

export interface Scene3DJob {
  job_id: string
  audit_id: string
  zone_name: string
  preset: Scene3DPreset
  status: Scene3DStatus
  progress: number
  stage_label?: string
  progress_detail?: Scene3DProgressDetail | null
  error?: string | null
  video_filename?: string | null
  video_url?: string | null
  scene_url?: string | null
  thumbnail_url?: string | null
  format?: string
  gaussian_count?: number | null
  file_size_bytes?: number | null
  metric_scale_calibrated: boolean
  calibration_method?: string | null
  camera_presets: CameraPreset[]
  risk_pins: RiskPin3D[]
  metric_rulers?: MetricRuler3D[]
  gcp_execution_name?: string | null
  created_at: string
  updated_at: string
  estimated_seconds?: number | null
  compute_backend?: string | null
  is_demo?: boolean
}

export interface Scene3DProgressSnapshot {
  job_id: string
  audit_id: string
  zone_name: string
  preset: Scene3DPreset
  execution_mode: 'gcp' | 'local_demo'
  status: Scene3DStatus
  progress_pct: number
  stage_message: string
  is_terminal: boolean
  progress_detail?: Scene3DProgressDetail | null
  gaussian_count?: number | null
  file_size_bytes?: number | null
  scene_url?: string | null
  thumbnail_url?: string | null
  error_message?: string | null
  created_at: string
  updated_at: string
}

export interface Scene3DPresetInfo {
  id: Scene3DPreset
  label: string
  engine: string
  estimated_duration: string
  metric_scale: boolean
  description: string
}

export interface Scene3DConfig {
  mode: 'gcp' | 'local_demo'
  gcp_project?: string | null
  gcp_region?: string | null
  cloud_run_job?: string | null
  gpu_type?: string | null
  gcs_bucket?: string | null
  max_video_mb: number
  supported_formats: string[]
  presets: Scene3DPresetInfo[]
}

export interface UploadUrlRequest {
  zone_name: string
  preset: Scene3DPreset
  filename: string
  content_type: string
  file_size_bytes?: number
}

export interface UploadUrlResponse {
  job: Scene3DJob
  upload_url: string
  upload_method: 'PUT' | 'POST'
  upload_headers: Record<string, string>
  expires_at?: string | null
}

const API_BASE = ((import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '').replace(/\/$/, '')

// ---------------------------------------------------------------------------
// Default camera presets & installer risk pins for the Becker Utility Room
// ---------------------------------------------------------------------------

export const DEFAULT_UTILITY_CAMERA_PRESETS: CameraPreset[] = [
  {
    id: 'overview',
    label: 'Room Overview',
    position: [2.75, 2.05, 2.95],
    target: [0.0, 1.15, -0.25],
    fov: 50,
    description: 'Full utility room layout showing meter cabinet, boiler, and proposed inverter wall.',
  },
  {
    id: 'meter-cabinet',
    label: 'Meter Cabinet',
    position: [-0.25, 1.52, 0.35],
    target: [-1.85, 1.45, -0.35],
    fov: 46,
    description: 'Close-up on existing DIN meter cabinet, breaker rows, and main feed entry.',
  },
  {
    id: 'boiler-piping',
    label: 'Boiler & Piping',
    position: [0.55, 1.42, 0.75],
    target: [0.62, 1.12, -1.62],
    fov: 48,
    description: 'Viessmann boiler, hot-water buffer tank, and DN28 copper heating manifold.',
  },
  {
    id: 'inverter-wall',
    label: 'Inverter Wall',
    position: [0.25, 1.52, 0.45],
    target: [1.85, 1.42, -0.15],
    fov: 46,
    description: 'Proposed hybrid inverter & battery stack mounting clearance zone.',
  },
]

export const DEFAULT_UTILITY_RISK_PINS: RiskPin3D[] = [
  {
    id: 'pin-meter-sls',
    label: 'Meter Cabinet · SLS Switch Missing',
    severity: 'high',
    position: [-1.76, 1.56, -0.35],
    camera_position: [-0.25, 1.54, 0.25],
    description:
      'Existing 1998 DIN distribution cabinet lacks a 35A/50A selective main breaker (SLS) and Type 1+2 surge arrester (SPD) required for PV + heat-pump grid tie-in.',
    clearance_note: 'Measured front working depth: 1.38 m (meets >= 1.20 m VDE-AR-N 4100 minimum).',
    action_hint: 'Quote SLS + SPD retrofit kit or sub-distribution extension; confirm grid operator TAB.',
    checklist_item_id: 'sls_present',
  },
  {
    id: 'pin-inverter-clearance',
    label: 'Inverter Wall · Airflow & Load Check',
    severity: 'medium',
    position: [1.76, 1.46, -0.15],
    camera_position: [0.22, 1.5, 0.45],
    description:
      'Proposed 10 kW hybrid inverter + battery tower sits beside the condensate riser. Clear wall width is adequate, but plasterboard vs. masonry backing must be confirmed.',
    clearance_note: 'Free wall zone: 1.18 m W x 1.65 m H · 0.34 m top thermal clearance verified.',
    action_hint: 'Bring heavy-duty masonry anchors + 20 cm standoff spacers for condensate pipe clearance.',
    checklist_item_id: 'inverter_wall_space',
  },
  {
    id: 'pin-boiler-manifold',
    label: 'Boiler & DN28 Copper Manifold',
    severity: 'low',
    position: [0.62, 1.18, -1.5],
    camera_position: [0.42, 1.38, 0.55],
    description:
      'Existing condensing boiler and 28 mm copper heating flow/return loop are unobstructed and accessible for heat-pump hydraulic tie-in.',
    clearance_note: 'Floor-to-manifold clearance: 0.88 m · Service corridor width: 1.12 m.',
    action_hint: 'Reuse existing DN28 copper risers with magnetic dirt separator on return branch.',
    checklist_item_id: 'heating_distribution',
  },
]

// ---------------------------------------------------------------------------
// Local offline/demo store (used automatically when FastAPI is unavailable)
// ---------------------------------------------------------------------------

const DEMO_CONFIG: Scene3DConfig = {
  mode: 'local_demo',
  gcp_project: 'autoscalers-sitecheck-prod',
  gcp_region: 'europe-west4',
  cloud_run_job: 'sitecheck-3dgs-l4-worker',
  gpu_type: 'NVIDIA L4 (24 GB VRAM)',
  gcs_bucket: 'gs://sitecheck-3dgs-scenes',
  max_video_mb: 350,
  supported_formats: ['.mp4', '.mov', '.webm'],
  presets: [
    {
      id: 'fast',
      label: 'Fast Preview',
      engine: 'AnySplat (Feed-Forward 3DGS)',
      estimated_duration: '~30s on L4',
      metric_scale: false,
      description: 'Pose-free instant 3D Gaussian preview for rapid triage during customer calls.',
    },
    {
      id: 'quality',
      label: 'High Detail',
      engine: 'DA3 Metric + gsplat',
      estimated_duration: '~6m on L4',
      metric_scale: true,
      description: 'Sharpest breaker labels, dense geometry, and DA3METRIC-LARGE calibrated meter scale.',
    },
  ],
}

interface DemoJobRuntime {
  job: Scene3DJob
  startedAtMs?: number
}

const demoStoreByAudit = new Map<string, DemoJobRuntime[]>()
const demoJobsById = new Map<string, DemoJobRuntime>()

function ensureDemoSeed(auditId: string): DemoJobRuntime[] {
  const existing = demoStoreByAudit.get(auditId)
  if (existing) return existing

  const nowIso = new Date().toISOString()
  const seedJob: Scene3DJob = {
    job_id: `scene-demo-utility-${auditId}`,
    audit_id: auditId,
    zone_name: 'Utility & Boiler Room',
    preset: 'quality',
    status: 'ready',
    progress: 100,
    stage_label: 'Ready · .spz compressed',
    error: null,
    video_filename: 'becker_utility_walkthrough.mp4',
    video_url: null,
    scene_url: null,
    format: 'spz',
    gaussian_count: 284600,
    file_size_bytes: 6_420_000,
    metric_scale_calibrated: true,
    calibration_method: 'DA3METRIC-LARGE',
    camera_presets: DEFAULT_UTILITY_CAMERA_PRESETS,
    risk_pins: DEFAULT_UTILITY_RISK_PINS,
    created_at: nowIso,
    updated_at: nowIso,
    estimated_seconds: 340,
    compute_backend: 'Local Demo (Procedural 3DGS)',
    is_demo: true,
  }

  const runtime: DemoJobRuntime = { job: seedJob }
  const list = [runtime]
  demoStoreByAudit.set(auditId, list)
  demoJobsById.set(seedJob.job_id, runtime)
  return list
}

function advanceDemoJob(runtime: DemoJobRuntime): Scene3DJob {
  const { job, startedAtMs } = runtime
  if (!startedAtMs || job.status === 'ready' || job.status === 'failed' || job.status === 'awaiting_upload') {
    return { ...job }
  }

  const elapsedMs = Date.now() - startedAtMs
  const totalMs = job.preset === 'fast' ? 6500 : 9500
  const frac = Math.min(1, elapsedMs / totalMs)
  const elapsedSec = Number((elapsedMs / 1000).toFixed(1))
  const etaSec = Number((Math.max(0, totalMs - elapsedMs) / 1000).toFixed(1))
  const engineUsed = job.preset === 'fast' ? 'anysplat' : 'da3_gsplat'
  const totalSteps = job.preset === 'fast' ? 250 : 1000
  const nowIso = new Date().toISOString()

  if (frac < 0.14) {
    job.status = 'queued'
    job.progress = Math.round(8 + frac * 60)
    job.stage_label = 'Provisioning NVIDIA L4 GPU container on Cloud Run...'
    job.progress_detail = {
      substage: 'provisioning_gpu',
      engine_used: engineUsed,
      elapsed_seconds: elapsedSec,
      eta_seconds: etaSec,
      source: 'local_demo',
      cloud_run_state: 'provisioning',
      updated_at: nowIso,
    }
  } else if (frac < 0.36) {
    const subFrac = (frac - 0.14) / 0.22
    const kfTotal = job.preset === 'fast' ? 48 : 96
    const kfDone = Math.max(1, Math.round(subFrac * kfTotal))
    job.status = 'extracting_frames'
    job.progress = Math.round(18 + subFrac * 22)
    job.stage_label = `Extracting sharpest keyframes (${kfDone}/${kfTotal})`
    job.progress_detail = {
      substage: 'save_keyframes',
      engine_used: engineUsed,
      current_step: kfDone,
      total_steps: kfTotal,
      keyframes_extracted: kfDone,
      elapsed_seconds: elapsedSec,
      eta_seconds: etaSec,
      source: 'local_demo',
      cloud_run_state: 'running',
      updated_at: nowIso,
    }
  } else if (frac < 0.82) {
    const subFrac = (frac - 0.36) / 0.46
    const curStep = Math.max(1, Math.round(subFrac * totalSteps))
    const l1Loss = Number((0.12 - subFrac * 0.088).toFixed(4))
    job.status = 'reconstructing_3dgs'
    job.progress = Math.round(40 + subFrac * 44)
    job.stage_label =
      job.preset === 'fast'
        ? `Running AnySplat feed-forward 3DGS (step ${curStep}/${totalSteps})`
        : `Optimizing 3D Gaussians with gsplat (step ${curStep}/${totalSteps}, L1 loss ${l1Loss.toFixed(4)})`
    job.progress_detail = {
      substage: job.preset === 'fast' ? 'anysplat_inference' : 'gsplat_refinement',
      engine_used: engineUsed,
      current_step: curStep,
      total_steps: totalSteps,
      keyframes_extracted: job.preset === 'fast' ? 48 : 96,
      elapsed_seconds: elapsedSec,
      eta_seconds: etaSec,
      metrics: { l1_loss: l1Loss },
      source: 'local_demo',
      cloud_run_state: 'running',
      updated_at: nowIso,
    }
  } else if (frac < 1.0) {
    job.status = 'compressing_spz'
    job.progress = Math.round(84 + ((frac - 0.82) / 0.18) * 14)
    job.stage_label = 'Quantizing & compressing Gaussian splats to .spz'
    job.progress_detail = {
      substage: 'compress_spz',
      engine_used: engineUsed,
      current_step: totalSteps,
      total_steps: totalSteps,
      keyframes_extracted: job.preset === 'fast' ? 48 : 96,
      elapsed_seconds: elapsedSec,
      eta_seconds: etaSec,
      source: 'local_demo',
      cloud_run_state: 'running',
      updated_at: nowIso,
    }
  } else {
    job.status = 'ready'
    job.progress = 100
    job.stage_label = 'Ready · .spz compressed'
    job.progress_detail = {
      substage: 'complete',
      engine_used: engineUsed,
      current_step: totalSteps,
      total_steps: totalSteps,
      keyframes_extracted: job.preset === 'fast' ? 48 : 96,
      elapsed_seconds: elapsedSec,
      eta_seconds: 0,
      source: 'local_demo',
      cloud_run_state: 'succeeded',
      updated_at: nowIso,
    }
    job.gaussian_count = job.preset === 'fast' ? 142_800 : 318_400
    job.file_size_bytes = job.preset === 'fast' ? 3_150_000 : 7_180_000
    job.metric_scale_calibrated = job.preset === 'quality'
    job.calibration_method = job.preset === 'quality' ? 'DA3METRIC-LARGE' : null
    job.camera_presets = DEFAULT_UTILITY_CAMERA_PRESETS
    job.risk_pins = buildZoneRiskPins(job.zone_name)
  }

  job.updated_at = nowIso
  return { ...job }
}

function buildZoneRiskPins(zoneName: string): RiskPin3D[] {
  const lower = zoneName.toLowerCase()
  if (lower.includes('meter') || lower.includes('cabinet')) {
    return [DEFAULT_UTILITY_RISK_PINS[0], DEFAULT_UTILITY_RISK_PINS[1]]
  }
  if (lower.includes('exterior') || lower.includes('heat') || lower.includes('outdoor')) {
    return [
      {
        id: 'pin-ext-pad',
        label: 'Heat-Pump Concrete Pad & Noise Setback',
        severity: 'medium',
        position: [0.65, 0.55, -1.3],
        camera_position: [1.9, 1.5, 1.4],
        description:
          'Verify 3.0 m setback to neighbor boundary line and frost-free condensate drainage gravel bed.',
        clearance_note: 'Measured wall-to-walkway clearance: 1.42 m · Air intake unobstructed.',
        action_hint: 'Confirm wall core-drill entry point aligns with interior utility room.',
      },
      DEFAULT_UTILITY_RISK_PINS[1],
    ]
  }
  return DEFAULT_UTILITY_RISK_PINS
}

// ---------------------------------------------------------------------------
// HTTP helpers with automatic fallback on network / 404 / 502 / 503
// ---------------------------------------------------------------------------

class BackendUnavailableError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'BackendUnavailableError'
  }
}

async function fetchJsonOrFallback<T>(path: string, init?: RequestInit): Promise<T> {
  if (getApiMode() === 'mock') {
    throw new BackendUnavailableError(`Mock mode active — skipping ${path}`)
  }
  const token = getStoredAuthToken()
  const authHeader: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {}
  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: {
        'Content-Type': 'application/json',
        ...authHeader,
        ...(init?.headers ?? {}),
      },
    })
  } catch (err) {
    throw new BackendUnavailableError(
      `Network error reaching ${path}: ${err instanceof Error ? err.message : String(err)}`
    )
  }

  if (res.status === 401) {
    notifyUnauthorized()
    throw new Error(`Authentication required for ${path} (401)`)
  }

  if (res.status === 404 || res.status === 502 || res.status === 503 || res.status === 504) {
    throw new BackendUnavailableError(`Endpoint ${path} unavailable (${res.status})`)
  }

  const contentType = res.headers.get('content-type') ?? ''
  if (!res.ok) {
    const bodyText = await res.text().catch(() => '')
    throw new Error(`API ${init?.method ?? 'GET'} ${path} failed (${res.status}): ${bodyText}`)
  }

  if (!contentType.includes('application/json')) {
    throw new BackendUnavailableError(`Non-JSON response from ${path} (${contentType})`)
  }

  return (await res.json()) as T
}

type RawBackendRiskPin = Partial<RiskPin3D> & {
  pin_id?: string
  note?: string
}

type RawBackendCameraPreset = Partial<CameraPreset> & {
  name?: string
}

type RawBackendJob = Omit<Partial<Scene3DJob>, 'camera_presets' | 'risk_pins'> & {
  job_id?: string
  id?: string
  progress_pct?: number
  stage_message?: string
  error_message?: string | null
  scene_format?: string
  execution_mode?: 'gcp' | 'local_demo'
  camera_presets?: RawBackendCameraPreset[]
  risk_pins?: RawBackendRiskPin[]
  metric_rulers?: MetricRuler3D[]
}

function resolveSceneAssetUrl(
  rawUrl: string | null | undefined,
  jobId: string,
  assetFilename: string
): string | null {
  if (!rawUrl) return null
  // Backoffice asset endpoints authenticate via the HttpOnly `rsc_session` cookie (never ?token= in URLs).
  if (rawUrl.startsWith('gs://')) {
    return `${API_BASE}/api/v1/scenes3d/jobs/${encodeURIComponent(jobId)}/asset/${assetFilename}`
  }
  if (rawUrl.startsWith('/')) {
    return `${API_BASE}${rawUrl}`
  }
  return rawUrl
}

function normalizeJob(raw: RawBackendJob): Scene3DJob {
  const nowIso = new Date().toISOString()
  const jobId = raw.job_id ?? raw.id ?? `scene-${Date.now()}`
  const rawProgress =
    typeof raw.progress === 'number'
      ? raw.progress
      : typeof raw.progress_pct === 'number'
        ? raw.progress_pct
        : raw.status === 'ready'
          ? 100
          : 0

  const cameraPresets: CameraPreset[] =
    Array.isArray(raw.camera_presets) && raw.camera_presets.length > 0
      ? raw.camera_presets.map((c, idx) => ({
          id: c.id ?? c.name ?? `cam_${idx}`,
          label: c.label ?? c.name ?? `View ${idx + 1}`,
          position: (c.position ?? [0.15, 1.65, 2.55]) as [number, number, number],
          target: (c.target ?? [0, 1.0, -1.0]) as [number, number, number],
          fov: c.fov,
          description: c.description,
        }))
      : DEFAULT_UTILITY_CAMERA_PRESETS

  const riskPins: RiskPin3D[] = Array.isArray(raw.risk_pins)
    ? raw.risk_pins.map((p, idx) => ({
        id: p.id ?? p.pin_id ?? `pin_${idx}`,
        label: p.label ?? 'Inspection Marker',
        severity: p.severity ?? 'medium',
        position: (p.position ?? [0, 1.2, 0]) as [number, number, number],
        camera_position: p.camera_position,
        description: p.description ?? p.note ?? '',
        clearance_note: p.clearance_note,
        action_hint: p.action_hint,
        checklist_item_id: p.checklist_item_id,
      }))
    : []

  const metricRulers: MetricRuler3D[] = Array.isArray(raw.metric_rulers)
    ? raw.metric_rulers.map((r, idx) => ({
        id: r.id ?? `ruler_${idx}`,
        label: r.label ?? 'Clearance',
        start: (r.start ?? [0, 1.5, 0]) as [number, number, number],
        end: (r.end ?? [1, 1.5, 0]) as [number, number, number],
        distance_meters: r.distance_meters ?? null,
        color: r.color ?? '#38bdf8',
      }))
    : []

  return {
    job_id: jobId,
    audit_id: raw.audit_id ?? 'demo-audit-becker',
    zone_name: raw.zone_name ?? 'Utility Room',
    preset: raw.preset === 'fast' ? 'fast' : 'quality',
    status: raw.status ?? 'ready',
    progress: rawProgress,
    stage_label: raw.stage_label ?? raw.stage_message,
    progress_detail: raw.progress_detail ?? null,
    error: raw.error ?? raw.error_message ?? null,
    video_filename: raw.video_filename ?? null,
    video_url: raw.video_url ?? null,
    scene_url: resolveSceneAssetUrl(raw.scene_url, jobId, 'scene.spz'),
    thumbnail_url: resolveSceneAssetUrl(raw.thumbnail_url, jobId, 'thumbnail.jpg'),
    format: raw.format ?? raw.scene_format ?? 'spz',
    gaussian_count: raw.gaussian_count ?? null,
    file_size_bytes: raw.file_size_bytes ?? null,
    metric_scale_calibrated: Boolean(raw.metric_scale_calibrated),
    calibration_method: raw.calibration_method ?? (raw.metric_scale_calibrated ? 'DA3METRIC-LARGE' : null),
    camera_presets: cameraPresets,
    risk_pins: riskPins,
    metric_rulers: metricRulers,
    gcp_execution_name: raw.gcp_execution_name ?? null,
    created_at: raw.created_at ?? nowIso,
    updated_at: raw.updated_at ?? nowIso,
    estimated_seconds: raw.estimated_seconds ?? null,
    compute_backend:
      raw.compute_backend ??
      (raw.execution_mode === 'gcp'
        ? 'Cloud Run Jobs · 1x NVIDIA L4 (24GB)'
        : 'Local Demo Worker'),
    is_demo: raw.is_demo ?? false,
  }
}

// ---------------------------------------------------------------------------
// Public API functions
// ---------------------------------------------------------------------------

type RawBackendConfig = Partial<Scene3DConfig> & {
  project_id?: string | null
  region?: string | null
  job_name?: string | null
  scenes_bucket?: string | null
}

export async function fetchScene3DConfig(): Promise<Scene3DConfig> {
  try {
    const data = await fetchJsonOrFallback<RawBackendConfig>('/api/v1/scenes3d/config')
    return {
      ...DEMO_CONFIG,
      ...data,
      mode: data.mode === 'gcp' ? 'gcp' : 'local_demo',
      gcp_project: data.gcp_project ?? data.project_id ?? DEMO_CONFIG.gcp_project,
      gcp_region: data.gcp_region ?? data.region ?? DEMO_CONFIG.gcp_region,
      cloud_run_job: data.cloud_run_job ?? data.job_name ?? DEMO_CONFIG.cloud_run_job,
      gcs_bucket: data.gcs_bucket ?? data.scenes_bucket ?? DEMO_CONFIG.gcs_bucket,
      presets: Array.isArray(data.presets) && data.presets.length > 0 ? data.presets : DEMO_CONFIG.presets,
    }
  } catch (err) {
    if (err instanceof BackendUnavailableError) {
      return { ...DEMO_CONFIG }
    }
    throw err
  }
}

export async function listAuditScenes3D(auditId: string): Promise<Scene3DJob[]> {
  try {
    const data = await fetchJsonOrFallback<Scene3DJob[] | { scenes?: Scene3DJob[]; jobs?: Scene3DJob[]; items?: Scene3DJob[] }>(
      `/api/v1/audits/${encodeURIComponent(auditId)}/scenes3d`
    )
    const rawList = Array.isArray(data)
      ? data
      : data.scenes ?? data.jobs ?? data.items ?? []
    const normalized = rawList.map(normalizeJob)
    if (normalized.length > 0) {
      return normalized
    }
    return ensureDemoSeed(auditId).map(advanceDemoJob)
  } catch (err) {
    if (err instanceof BackendUnavailableError) {
      return ensureDemoSeed(auditId).map(advanceDemoJob)
    }
    throw err
  }
}

export async function requestSceneUploadUrl(
  auditId: string,
  req: UploadUrlRequest
): Promise<UploadUrlResponse> {
  try {
    const data = await fetchJsonOrFallback<UploadUrlResponse>(
      `/api/v1/audits/${encodeURIComponent(auditId)}/scenes3d/upload-url`,
      {
        method: 'POST',
        body: JSON.stringify(req),
      }
    )
    return {
      ...data,
      job: normalizeJob(data.job),
      upload_method: data.upload_method ?? 'PUT',
      upload_headers: data.upload_headers ?? {},
    }
  } catch (err) {
    if (!(err instanceof BackendUnavailableError)) {
      throw err
    }

    const list = ensureDemoSeed(auditId)
    const nowIso = new Date().toISOString()
    const jobId = `scene-demo-${Date.now().toString(36)}`
    const newJob: Scene3DJob = {
      job_id: jobId,
      audit_id: auditId,
      zone_name: req.zone_name.trim() || 'Utility Room',
      preset: req.preset,
      status: 'awaiting_upload',
      progress: 0,
      stage_label: 'Awaiting video upload',
      error: null,
      video_filename: req.filename,
      video_url: null,
      scene_url: null,
      format: 'spz',
      gaussian_count: null,
      file_size_bytes: req.file_size_bytes ?? null,
      metric_scale_calibrated: req.preset === 'quality',
      calibration_method: req.preset === 'quality' ? 'DA3METRIC-LARGE' : null,
      camera_presets: DEFAULT_UTILITY_CAMERA_PRESETS,
      risk_pins: buildZoneRiskPins(req.zone_name),
      created_at: nowIso,
      updated_at: nowIso,
      estimated_seconds: req.preset === 'fast' ? 30 : 360,
      compute_backend: 'Local Demo Simulator',
      is_demo: true,
    }

    const runtime: DemoJobRuntime = { job: newJob }
    list.unshift(runtime)
    demoJobsById.set(jobId, runtime)

    return {
      job: { ...newJob },
      upload_url: `demo://upload/${jobId}`,
      upload_method: 'PUT',
      upload_headers: { 'Content-Type': req.content_type || 'video/mp4' },
      expires_at: new Date(Date.now() + 15 * 60 * 1000).toISOString(),
    }
  }
}

export function uploadVideoToSignedUrl(
  uploadUrl: string,
  file: File,
  method: 'PUT' | 'POST' = 'PUT',
  headers: Record<string, string> = {},
  onProgress?: (percent: number) => void
): Promise<void> {
  // Simulated upload for offline/demo mode
  if (uploadUrl.startsWith('demo://')) {
    return new Promise((resolve) => {
      let pct = 0
      onProgress?.(0)
      const timer = window.setInterval(() => {
        pct = Math.min(100, pct + 14 + Math.round(Math.random() * 10))
        onProgress?.(pct)
        if (pct >= 100) {
          window.clearInterval(timer)
          resolve()
        }
      }, 140)
    })
  }

  const isLocalBackendUpload = uploadUrl.startsWith('/')
  const resolvedUploadUrl = isLocalBackendUpload ? `${API_BASE}${uploadUrl}` : uploadUrl

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open(method, resolvedUploadUrl, true)

    if (isLocalBackendUpload) {
      const token = getStoredAuthToken()
      if (token) {
        xhr.setRequestHeader('Authorization', `Bearer ${token}`)
      }
    }

    for (const [key, value] of Object.entries(headers)) {
      // Skip forbidden browser headers just in case
      if (key.toLowerCase() === 'host' || key.toLowerCase() === 'content-length') continue
      xhr.setRequestHeader(key, value)
    }

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && ev.total > 0) {
        onProgress?.(Math.min(100, Math.round((ev.loaded / ev.total) * 100)))
      }
    }

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.(100)
        resolve()
      } else {
        reject(new Error(`Video upload failed (${xhr.status}): ${xhr.statusText || xhr.responseText}`))
      }
    }

    xhr.onerror = () => {
      reject(new Error('Network error while uploading video to storage URL'))
    }

    xhr.onabort = () => {
      reject(new Error('Video upload was cancelled'))
    }

    if (method === 'POST') {
      const formData = new FormData()
      formData.append('file', file)
      xhr.send(formData)
    } else {
      xhr.send(file)
    }
  })
}

export async function startSceneReconstruction(jobId: string): Promise<Scene3DJob> {
  const demoRuntime = demoJobsById.get(jobId)
  if (demoRuntime) {
    demoRuntime.job.status = 'queued'
    demoRuntime.job.progress = 8
    demoRuntime.job.stage_label = 'Queued for NVIDIA L4 GPU worker'
    demoRuntime.startedAtMs = Date.now()
    return advanceDemoJob(demoRuntime)
  }

  try {
    const data = await fetchJsonOrFallback<Scene3DJob | { job: Scene3DJob }>(
      `/api/v1/scenes3d/jobs/${encodeURIComponent(jobId)}/start`,
      { method: 'POST' }
    )
    const rawJob = 'job' in data && data.job ? data.job : (data as Scene3DJob)
    return normalizeJob(rawJob)
  } catch (err) {
    if (err instanceof BackendUnavailableError) {
      throw new Error('Backend reconstruction service is unavailable.')
    }
    throw err
  }
}

export async function getScene3DJob(jobId: string): Promise<Scene3DJob> {
  const demoRuntime = demoJobsById.get(jobId)
  if (demoRuntime) {
    return advanceDemoJob(demoRuntime)
  }

  const data = await fetchJsonOrFallback<Scene3DJob | { job: Scene3DJob }>(
    `/api/v1/scenes3d/jobs/${encodeURIComponent(jobId)}`
  )
  const rawJob = 'job' in data && data.job ? data.job : (data as Scene3DJob)
  return normalizeJob(rawJob)
}

export async function getScene3DJobProgress(jobId: string): Promise<Scene3DProgressSnapshot> {
  const demoRuntime = demoJobsById.get(jobId)
  if (demoRuntime) {
    const job = advanceDemoJob(demoRuntime)
    return {
      job_id: job.job_id,
      audit_id: job.audit_id,
      zone_name: job.zone_name,
      preset: job.preset,
      execution_mode: 'local_demo',
      status: job.status,
      progress_pct: job.progress,
      stage_message: job.stage_label ?? job.status,
      is_terminal: job.status === 'ready' || job.status === 'failed',
      progress_detail: job.progress_detail ?? null,
      gaussian_count: job.gaussian_count ?? null,
      file_size_bytes: job.file_size_bytes ?? null,
      scene_url: job.status === 'ready' ? job.scene_url ?? null : null,
      thumbnail_url: job.thumbnail_url ?? null,
      error_message: job.error ?? null,
      created_at: job.created_at,
      updated_at: job.updated_at,
    }
  }

  const snap = await fetchJsonOrFallback<Scene3DProgressSnapshot>(
    `/api/v1/scenes3d/jobs/${encodeURIComponent(jobId)}/progress`
  )
  return {
    ...snap,
    scene_url: resolveSceneAssetUrl(snap.scene_url, snap.job_id || jobId, 'scene.spz'),
    thumbnail_url: resolveSceneAssetUrl(snap.thumbnail_url, snap.job_id || jobId, 'thumbnail.jpg'),
  }
}

/**
 * Subscribe to live 3DGS job progress updates via SSE (`/events`) with automatic
 * fallback to lightweight HTTP polling (`/progress`).
 */
export function subscribeScene3DJobProgress(
  jobId: string,
  onProgress: (snapshot: Scene3DProgressSnapshot) => void,
  options?: { pollIntervalMs?: number; onError?: (err: Error) => void }
): () => void {
  const pollIntervalMs = options?.pollIntervalMs ?? 1500
  let closed = false
  let pollTimer: number | null = null
  let abortController: AbortController | null = null

  const stopAll = () => {
    closed = true
    if (pollTimer !== null) {
      window.clearInterval(pollTimer)
      pollTimer = null
    }
    if (abortController !== null) {
      abortController.abort()
      abortController = null
    }
  }

  const startPolling = () => {
    if (closed || pollTimer !== null) return
    let inFlight = false
    const tick = async () => {
      if (closed || inFlight) return
      inFlight = true
      try {
        const snap = await getScene3DJobProgress(jobId)
        if (!closed) {
          onProgress(snap)
          if (snap.is_terminal) {
            stopAll()
          }
        }
      } catch (err) {
        if (!closed) {
          options?.onError?.(err instanceof Error ? err : new Error(String(err)))
        }
      } finally {
        inFlight = false
      }
    }
    void tick()
    pollTimer = window.setInterval(tick, pollIntervalMs)
  }

  if (demoJobsById.has(jobId) || typeof ReadableStream === 'undefined') {
    startPolling()
    return stopAll
  }

  // Stream SSE over fetch with Authorization header + HttpOnly cookie so tokens never appear in URLs.
  abortController = new AbortController()
  const signal = abortController.signal
  const url = `${API_BASE}/api/v1/scenes3d/jobs/${encodeURIComponent(jobId)}/events?poll_interval=${(
    pollIntervalMs / 1000
  ).toFixed(2)}`
  const token = getStoredAuthToken()
  const headers: Record<string, string> = { Accept: 'text/event-stream' }
  if (token) headers.Authorization = `Bearer ${token}`

  void (async () => {
    try {
      const res = await fetch(url, { headers, credentials: 'same-origin', signal })
      if (res.status === 401) {
        notifyUnauthorized()
        stopAll()
        return
      }
      if (!res.ok || !res.body) {
        if (!closed) startPolling()
        return
      }

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''

      const dispatchEventBlock = (block: string) => {
        let eventName = 'message'
        const dataLines: string[] = []
        for (const rawLine of block.split(/\r?\n/)) {
          if (rawLine.startsWith('event:')) {
            eventName = rawLine.slice(6).trim()
          } else if (rawLine.startsWith('data:')) {
            dataLines.push(rawLine.slice(5).trimStart())
          }
        }
        if (dataLines.length === 0) return
        if (eventName !== 'progress' && eventName !== 'ready' && eventName !== 'failed' && eventName !== 'message') {
          return
        }
        try {
          const rawSnap = JSON.parse(dataLines.join('\n')) as Scene3DProgressSnapshot
          const snap: Scene3DProgressSnapshot = {
            ...rawSnap,
            scene_url: resolveSceneAssetUrl(rawSnap.scene_url, rawSnap.job_id || jobId, 'scene.spz'),
            thumbnail_url: resolveSceneAssetUrl(rawSnap.thumbnail_url, rawSnap.job_id || jobId, 'thumbnail.jpg'),
          }
          onProgress(snap)
          if (snap.is_terminal) {
            stopAll()
          }
        } catch {
          // ignore malformed frames
        }
      }

      while (!closed) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        let boundaryIdx = buffer.search(/\r?\n\r?\n/)
        while (boundaryIdx !== -1 && !closed) {
          const block = buffer.slice(0, boundaryIdx)
          const sepMatch = buffer.slice(boundaryIdx).match(/^\r?\n\r?\n/)
          buffer = buffer.slice(boundaryIdx + (sepMatch ? sepMatch[0].length : 2))
          if (block.trim()) dispatchEventBlock(block)
          boundaryIdx = buffer.search(/\r?\n\r?\n/)
        }
      }
      if (!closed) {
        startPolling()
      }
    } catch {
      if (!closed) {
        startPolling()
      }
    }
  })()

  return stopAll
}
