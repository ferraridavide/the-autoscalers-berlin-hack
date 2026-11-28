import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  Box,
  CheckCircle2,
  Cloud,
  Cpu,
  ExternalLink,
  Film,
  Info,
  Loader2,
  MapPin,
  Plus,
  RefreshCw,
  Ruler,
  Server,
  Upload,
  X,
  Zap,
} from 'lucide-react'
import {
  fetchScene3DConfig,
  getScene3DJob,
  listAuditScenes3D,
  requestSceneUploadUrl,
  startSceneReconstruction,
  uploadVideoToSignedUrl,
  type RiskPin3D,
  type Scene3DConfig,
  type Scene3DJob,
  type Scene3DPreset,
  type Scene3DStatus,
} from '../../api/scenes3dClient'
import { SplatViewer } from './SplatViewer'

export interface HouseTourPanelProps {
  auditId: string
  compact?: boolean
  onSceneReady?: (job: Scene3DJob) => void
}

const ZONE_QUICK_CHIPS = [
  'Utility Room',
  'Meter Cabinet',
  'Exterior Heat-Pump Wall',
  'Attic / Roof',
]

const PIPELINE_STEPS: Array<{
  id: string
  label: string
  shortLabel: string
  statuses: Scene3DStatus[]
}> = [
  { id: 'upload', label: 'Upload to GCS', shortLabel: 'Upload', statuses: ['awaiting_upload'] },
  { id: 'frames', label: 'Extract Sharp Keyframes', shortLabel: 'Keyframes', statuses: ['queued', 'extracting_frames'] },
  { id: 'reconstruct', label: 'L4 GPU 3DGS Reconstruction', shortLabel: '3DGS GPU', statuses: ['reconstructing_3dgs'] },
  { id: 'compress', label: 'Compress to .spz', shortLabel: 'Compress', statuses: ['compressing_spz'] },
  { id: 'ready', label: 'Ready', shortLabel: 'Ready', statuses: ['ready'] },
]

function getPipelineStepIndex(status: Scene3DStatus, isUploading: boolean): number {
  if (isUploading) return 0
  switch (status) {
    case 'awaiting_upload':
      return 0
    case 'queued':
    case 'extracting_frames':
      return 1
    case 'reconstructing_3dgs':
      return 2
    case 'compressing_spz':
      return 3
    case 'ready':
      return 4
    case 'failed':
      return -1
  }
}

function isProcessingStatus(status: Scene3DStatus): boolean {
  return (
    status === 'queued' ||
    status === 'extracting_frames' ||
    status === 'reconstructing_3dgs' ||
    status === 'compressing_spz'
  )
}

function formatFileSize(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return ''
  const mb = bytes / (1024 * 1024)
  return `${mb.toFixed(1)} MB`
}

export function HouseTourPanel({ auditId, compact = false, onSceneReady }: HouseTourPanelProps) {
  const [config, setConfig] = useState<Scene3DConfig | null>(null)
  const [showInfraDetails, setShowInfraDetails] = useState(false)
  const [scenes, setScenes] = useState<Scene3DJob[]>([])
  const [selectedJobId, setSelectedJobId] = useState<string>('')
  const [selectedPinId, setSelectedPinId] = useState<string | null>(null)
  const [loadingInitial, setLoadingInitial] = useState(true)

  // New 3D Scan modal state
  const [modalOpen, setModalOpen] = useState(false)
  const [zoneName, setZoneName] = useState('Utility Room')
  const [preset, setPreset] = useState<Scene3DPreset>('quality')
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [isDragging, setIsDragging] = useState(false)
  const [uploadProgress, setUploadProgress] = useState<number>(0)
  const [isUploading, setIsUploading] = useState(false)
  const [modalJob, setModalJob] = useState<Scene3DJob | null>(null)
  const [modalError, setModalError] = useState<string | null>(null)

  const fileInputRef = useRef<HTMLInputElement | null>(null)

  // Initial load of config + audit scenes
  useEffect(() => {
    let active = true
    setLoadingInitial(true)
    Promise.all([fetchScene3DConfig(), listAuditScenes3D(auditId)])
      .then(([cfg, list]) => {
        if (!active) return
        setConfig(cfg)
        setScenes(list)
        if (list.length > 0) {
          setSelectedJobId(list[0].job_id)
          setSelectedPinId(list[0].risk_pins[0]?.id ?? null)
        }
      })
      .finally(() => {
        if (active) setLoadingInitial(false)
      })
    return () => {
      active = false
    }
  }, [auditId])

  const activeScene = useMemo(
    () => scenes.find((s) => s.job_id === selectedJobId) ?? scenes[0] ?? null,
    [scenes, selectedJobId]
  )

  const selectedPin: RiskPin3D | null = useMemo(() => {
    if (!activeScene || activeScene.risk_pins.length === 0) return null
    return activeScene.risk_pins.find((p) => p.id === selectedPinId) ?? activeScene.risk_pins[0]
  }, [activeScene, selectedPinId])

  // Poll any in-flight reconstruction jobs every 2 seconds
  const hasActiveJobs = useMemo(
    () => scenes.some((s) => isProcessingStatus(s.status)),
    [scenes]
  )

  useEffect(() => {
    if (!hasActiveJobs) return

    const poll = async () => {
      const inFlight = scenes.filter((s) => isProcessingStatus(s.status))
      if (inFlight.length === 0) return
      const updates = await Promise.all(
        inFlight.map(async (job) => {
          try {
            return await getScene3DJob(job.job_id)
          } catch {
            return job
          }
        })
      )
      const byId = new Map(updates.map((u) => [u.job_id, u]))
      setScenes((prev) =>
        prev.map((s) => {
          const updated = byId.get(s.job_id)
          if (updated && s.status !== 'ready' && updated.status === 'ready') {
            onSceneReady?.(updated)
          }
          return updated ?? s
        })
      )
      setModalJob((prev) => (prev ? byId.get(prev.job_id) ?? prev : null))
    }

    const timer = window.setInterval(poll, 2000)
    return () => window.clearInterval(timer)
  }, [hasActiveJobs, scenes, onSceneReady])

  const handleSelectScene = (job: Scene3DJob) => {
    setSelectedJobId(job.job_id)
    setSelectedPinId(job.risk_pins[0]?.id ?? null)
  }

  const handleFileChosen = (file: File | null) => {
    if (!file) return
    setModalError(null)
    const lower = file.name.toLowerCase()
    if (!lower.endsWith('.mp4') && !lower.endsWith('.mov') && !lower.endsWith('.webm')) {
      setModalError('Unsupported file type. Please upload an .mp4, .mov, or .webm walkthrough video.')
      return
    }
    const maxMb = config?.max_video_mb ?? 350
    if (file.size > maxMb * 1024 * 1024) {
      setModalError(`Video exceeds the ${maxMb} MB limit (${formatFileSize(file.size)}).`)
      return
    }
    setSelectedFile(file)
  }

  const handleOpenModal = () => {
    setModalOpen(true)
    setModalError(null)
    setModalJob(null)
    setSelectedFile(null)
    setUploadProgress(0)
    setIsUploading(false)
  }

  const handleStartUploadAndReconstruct = useCallback(async () => {
    if (!selectedFile) {
      setModalError('Select a house tour video (.mp4, .mov, or .webm) first.')
      return
    }
    setModalError(null)
    setIsUploading(true)
    setUploadProgress(0)

    try {
      const uploadRes = await requestSceneUploadUrl(auditId, {
        zone_name: zoneName.trim() || 'Utility Room',
        preset,
        filename: selectedFile.name,
        content_type: selectedFile.type || 'video/mp4',
        file_size_bytes: selectedFile.size,
      })

      setModalJob(uploadRes.job)
      setScenes((prev) => [uploadRes.job, ...prev.filter((j) => j.job_id !== uploadRes.job.job_id)])
      setSelectedJobId(uploadRes.job.job_id)

      await uploadVideoToSignedUrl(
        uploadRes.upload_url,
        selectedFile,
        uploadRes.upload_method,
        uploadRes.upload_headers,
        (pct) => setUploadProgress(pct)
      )

      setIsUploading(false)
      const startedJob = await startSceneReconstruction(uploadRes.job.job_id)
      setModalJob(startedJob)
      setScenes((prev) => prev.map((j) => (j.job_id === startedJob.job_id ? startedJob : j)))
    } catch (err) {
      setIsUploading(false)
      setModalError(err instanceof Error ? err.message : 'Failed to start 3D reconstruction.')
    }
  }, [auditId, preset, selectedFile, zoneName])

  const renderPipelineStepper = (job: Scene3DJob, uploading: boolean, uploadPct: number) => {
    const activeIdx = getPipelineStepIndex(job.status, uploading)
    const overallPct = uploading ? Math.round(uploadPct * 0.15) : job.progress

    return (
      <div className="space-y-3">
        <div className="flex items-center justify-between text-xs">
          <span className="font-semibold text-slate-900 inline-flex items-center gap-1.5">
            {job.status === 'ready' ? (
              <CheckCircle2 className="w-4 h-4 text-emerald-600" />
            ) : job.status === 'failed' ? (
              <AlertTriangle className="w-4 h-4 text-rose-600" />
            ) : (
              <Loader2 className="w-4 h-4 text-emerald-600 animate-spin" />
            )}
            <span>
              {uploading
                ? `Uploading video to GCS (${uploadPct}%)`
                : job.stage_label || job.status.replace(/_/g, ' ')}
            </span>
          </span>
          <span className="font-mono font-semibold text-emerald-700">{overallPct}%</span>
        </div>

        <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
          <div
            className={`h-full rounded-full transition-all duration-300 ${
              job.status === 'failed' ? 'bg-rose-500' : 'bg-emerald-600'
            }`}
            style={{ width: `${Math.max(4, overallPct)}%` }}
          />
        </div>

        <div className="grid grid-cols-5 gap-1.5">
          {PIPELINE_STEPS.map((step, idx) => {
            const done = activeIdx > idx || job.status === 'ready'
            const current = activeIdx === idx && job.status !== 'ready'
            return (
              <div
                key={step.id}
                className={`rounded-lg border px-2 py-1.5 text-[11px] transition-colors ${
                  done
                    ? 'border-emerald-200 bg-emerald-50 text-emerald-800 font-semibold'
                    : current
                    ? 'border-emerald-400 bg-white text-slate-900 font-semibold ring-1 ring-emerald-200'
                    : 'border-slate-200 bg-slate-50 text-slate-400'
                }`}
              >
                <div className="truncate">{step.shortLabel}</div>
              </div>
            )
          })}
        </div>
      </div>
    )
  }

  return (
    <div className="rounded-2xl bg-white border border-slate-200 overflow-hidden shadow-xs">
      {/* Top Bar */}
      <div className="border-b border-slate-200 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-700">
              <Box className="w-4 h-4" />
            </span>
            <div>
              <h2 className="text-sm font-bold text-slate-900 leading-tight">
                3D House Tour (Gaussian Splatting)
              </h2>
              <p className="text-[11px] text-slate-500">
                SparkJS WebGL2 · Inspect clearances &amp; verify risk pins remotely
              </p>
            </div>
          </div>

          {/* GCP Option A Infrastructure Badge */}
          <button
            type="button"
            onClick={() => setShowInfraDetails((v) => !v)}
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors ${
              config?.mode === 'gcp'
                ? 'border-emerald-200 bg-emerald-50 text-emerald-800 hover:bg-emerald-100'
                : 'border-indigo-200 bg-indigo-50 text-indigo-800 hover:bg-indigo-100'
            }`}
            title="Click to inspect GCP Cloud Run GPU reconstruction pipeline status"
          >
            {config?.mode === 'gcp' ? (
              <>
                <Cloud className="w-3.5 h-3.5 text-emerald-600" />
                <span>Cloud Run Jobs · NVIDIA L4</span>
              </>
            ) : (
              <>
                <Server className="w-3.5 h-3.5 text-indigo-600" />
                <span>Local Demo Mode · Ready for GCP</span>
              </>
            )}
            <Info className="w-3 h-3 opacity-70" />
          </button>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleOpenModal}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 transition-colors"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>New 3D Scan from Video</span>
          </button>

          {compact && (
            <Link
              to="/office/3d"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 transition-colors"
            >
              <span>Full 3D View</span>
              <ExternalLink className="w-3 h-3" />
            </Link>
          )}
        </div>
      </div>

      {/* Expandable GCP Option A Status Strip */}
      {showInfraDetails && config && (
        <div className="border-b border-slate-200 bg-slate-50 px-4 py-2.5 text-xs text-slate-700 flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1">
            <span>
              <strong className="text-slate-900">Pipeline:</strong>{' '}
              {config.mode === 'gcp' ? 'GCP Option A (Live)' : 'Offline Simulator (GCP-ready)'}
            </span>
            {config.gpu_type && (
              <span>
                <strong className="text-slate-900">GPU:</strong> {config.gpu_type}
              </span>
            )}
            {config.cloud_run_job && (
              <span>
                <strong className="text-slate-900">Cloud Run Job:</strong>{' '}
                <code className="font-mono text-[11px]">{config.cloud_run_job}</code>
              </span>
            )}
            {config.gcs_bucket && (
              <span>
                <strong className="text-slate-900">Storage:</strong>{' '}
                <code className="font-mono text-[11px]">{config.gcs_bucket}</code>
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={() => setShowInfraDetails(false)}
            className="text-slate-500 hover:text-slate-800"
          >
            Hide
          </button>
        </div>
      )}

      {/* Zone / Scan Switcher Pills */}
      <div className="border-b border-slate-100 bg-slate-50/70 px-4 py-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {loadingInitial ? (
            <span className="inline-flex items-center gap-1.5 text-xs text-slate-500 py-1">
              <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading 3D scans…
            </span>
          ) : (
            scenes.map((job) => {
              const selected = activeScene?.job_id === job.job_id
              const processing = isProcessingStatus(job.status)
              return (
                <button
                  key={job.job_id}
                  type="button"
                  onClick={() => handleSelectScene(job)}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold transition-colors ${
                    selected
                      ? 'border-emerald-500 bg-emerald-600 text-white'
                      : 'border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50'
                  }`}
                >
                  {processing ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : job.status === 'failed' ? (
                    <span className="h-2 w-2 rounded-full bg-rose-500" />
                  ) : (
                    <span
                      className={`h-2 w-2 rounded-full ${
                        selected ? 'bg-emerald-200' : 'bg-emerald-500'
                      }`}
                    />
                  )}
                  <span>{job.zone_name}</span>
                  <span
                    className={`text-[10px] font-mono ${
                      selected ? 'text-emerald-100' : 'text-slate-400'
                    }`}
                  >
                    {processing ? `${job.progress}%` : job.preset === 'quality' ? 'DA3' : 'Fast'}
                  </span>
                </button>
              )
            })
          )}
        </div>

        {activeScene && (
          <div className="flex items-center gap-3 text-[11px] text-slate-500">
            {activeScene.video_filename && (
              <span className="inline-flex items-center gap-1 font-mono">
                <Film className="w-3 h-3" />
                {activeScene.video_filename}
              </span>
            )}
            {activeScene.file_size_bytes ? (
              <span>{formatFileSize(activeScene.file_size_bytes)} .spz</span>
            ) : null}
          </div>
        )}
      </div>

      {/* Main Viewer or Live Pipeline Progress */}
      <div className="p-4 space-y-3">
        {activeScene && isProcessingStatus(activeScene.status) ? (
          <div className="rounded-2xl border border-slate-200 bg-slate-50 p-6 space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-emerald-700">
                  3DGS Reconstruction In Progress
                </p>
                <h3 className="text-base font-bold text-slate-900 mt-0.5">
                  {activeScene.zone_name} ·{' '}
                  {activeScene.preset === 'quality'
                    ? 'High Detail (DA3 Metric + gsplat)'
                    : 'Fast Preview (AnySplat)'}
                </h3>
              </div>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-white border border-slate-200 px-3 py-1 text-xs text-slate-600">
                <RefreshCw className="w-3 h-3 animate-spin text-emerald-600" />
                Polling every 2s
              </span>
            </div>

            {renderPipelineStepper(activeScene, false, 100)}
          </div>
        ) : activeScene ? (
          <SplatViewer
            sceneUrl={activeScene.scene_url}
            cameraPresets={activeScene.camera_presets}
            riskPins={activeScene.risk_pins}
            metricScaleCalibrated={activeScene.metric_scale_calibrated}
            gaussianCount={activeScene.gaussian_count}
            selectedPinId={selectedPin?.id ?? null}
            onSelectPin={(pin) => setSelectedPinId(pin.id)}
            className={compact ? 'h-[400px]' : 'h-[560px]'}
          />
        ) : (
          <div className="h-[360px] rounded-2xl border border-dashed border-slate-300 bg-slate-50 flex flex-col items-center justify-center text-center p-6 gap-2">
            <Box className="w-8 h-8 text-slate-400" />
            <p className="text-sm font-semibold text-slate-700">No 3D House Tour scans yet</p>
            <p className="text-xs text-slate-500 max-w-sm">
              Upload a short smartphone walkthrough video to reconstruct an interactive 3D Gaussian
              Splatting model of the utility room.
            </p>
            <button
              type="button"
              onClick={handleOpenModal}
              className="mt-2 inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
            >
              <Upload className="w-3.5 h-3.5" /> Upload Walkthrough Video
            </button>
          </div>
        )}

        {/* Selected Risk Pin Inspector Strip */}
        {activeScene && activeScene.risk_pins.length > 0 && selectedPin && (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span
                  className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold uppercase ${
                    selectedPin.severity === 'high'
                      ? 'bg-rose-100 text-rose-800'
                      : selectedPin.severity === 'medium'
                      ? 'bg-amber-100 text-amber-800'
                      : 'bg-emerald-100 text-emerald-800'
                  }`}
                >
                  <MapPin className="w-3 h-3" />
                  {selectedPin.severity}
                </span>
                <h3 className="text-sm font-bold text-slate-900">{selectedPin.label}</h3>
              </div>

              {/* Pin switcher pills */}
              <div className="flex flex-wrap items-center gap-1">
                {activeScene.risk_pins.map((pin, idx) => (
                  <button
                    key={pin.id}
                    type="button"
                    onClick={() => setSelectedPinId(pin.id)}
                    className={`rounded-md px-2 py-0.5 text-[11px] font-semibold transition-colors ${
                      pin.id === selectedPin.id
                        ? 'bg-slate-900 text-white'
                        : 'bg-white border border-slate-200 text-slate-600 hover:bg-slate-100'
                    }`}
                  >
                    Pin {idx + 1}
                  </button>
                ))}
              </div>
            </div>

            <p className="text-xs text-slate-700 leading-relaxed">{selectedPin.description}</p>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-xs">
              {selectedPin.clearance_note && (
                <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 flex items-start gap-2">
                  <Ruler className="w-3.5 h-3.5 text-emerald-600 shrink-0 mt-0.5" />
                  <div>
                    <span className="font-semibold text-slate-900">Clearance: </span>
                    <span className="text-slate-700">{selectedPin.clearance_note}</span>
                  </div>
                </div>
              )}
              {selectedPin.action_hint && (
                <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 flex items-start gap-2">
                  <Zap className="w-3.5 h-3.5 text-amber-600 shrink-0 mt-0.5" />
                  <div>
                    <span className="font-semibold text-slate-900">Installer Action: </span>
                    <span className="text-slate-700">{selectedPin.action_hint}</span>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* "New 3D Scan from Video" Modal */}
      {modalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-label="New 3D Scan from Video"
        >
          <div className="w-full max-w-xl rounded-2xl bg-white border border-slate-200 shadow-2xl overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
              <div>
                <h3 className="text-base font-bold text-slate-900">New 3D Scan from Video</h3>
                <p className="text-xs text-slate-500">
                  Upload a 20–90s smartphone walkthrough to reconstruct a 3D Gaussian Splat (.spz)
                </p>
              </div>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-5 space-y-4 max-h-[80vh] overflow-y-auto">
              {/* Zone Name */}
              <div className="space-y-1.5">
                <label className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
                  Room / Zone Name
                </label>
                <input
                  type="text"
                  value={zoneName}
                  onChange={(e) => setZoneName(e.target.value)}
                  placeholder="e.g. Utility & Boiler Room"
                  disabled={isUploading || Boolean(modalJob && isProcessingStatus(modalJob.status))}
                  className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-200 disabled:bg-slate-100"
                />
                <div className="flex flex-wrap gap-1.5 pt-0.5">
                  {ZONE_QUICK_CHIPS.map((chip) => (
                    <button
                      key={chip}
                      type="button"
                      disabled={isUploading || Boolean(modalJob && isProcessingStatus(modalJob.status))}
                      onClick={() => setZoneName(chip)}
                      className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                        zoneName === chip
                          ? 'border-emerald-500 bg-emerald-50 text-emerald-800'
                          : 'border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100'
                      }`}
                    >
                      {chip}
                    </button>
                  ))}
                </div>
              </div>

              {/* Pipeline Preset Radio Cards */}
              <div className="space-y-1.5">
                <label className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
                  Reconstruction Pipeline Preset
                </label>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <button
                    type="button"
                    disabled={isUploading || Boolean(modalJob && isProcessingStatus(modalJob.status))}
                    onClick={() => setPreset('fast')}
                    className={`rounded-xl border p-3 text-left transition-all ${
                      preset === 'fast'
                        ? 'border-emerald-500 bg-emerald-50/70 ring-1 ring-emerald-400'
                        : 'border-slate-200 bg-white hover:border-slate-300'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-bold text-slate-900 inline-flex items-center gap-1.5">
                        <Zap className="w-3.5 h-3.5 text-amber-500" />
                        Fast Preview
                      </span>
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600">
                        ~30s on L4
                      </span>
                    </div>
                    <p className="text-[11px] font-semibold text-emerald-700 mt-1">
                      AnySplat · Pose-free
                    </p>
                    <p className="text-[11px] text-slate-600 mt-0.5">
                      Instant feed-forward preview for quick triage during homeowner calls.
                    </p>
                  </button>

                  <button
                    type="button"
                    disabled={isUploading || Boolean(modalJob && isProcessingStatus(modalJob.status))}
                    onClick={() => setPreset('quality')}
                    className={`rounded-xl border p-3 text-left transition-all ${
                      preset === 'quality'
                        ? 'border-emerald-500 bg-emerald-50/70 ring-1 ring-emerald-400'
                        : 'border-slate-200 bg-white hover:border-slate-300'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-bold text-slate-900 inline-flex items-center gap-1.5">
                        <Cpu className="w-3.5 h-3.5 text-emerald-600" />
                        High Detail
                      </span>
                      <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-800">
                        ~6m on L4
                      </span>
                    </div>
                    <p className="text-[11px] font-semibold text-emerald-700 mt-1">
                      DA3 Metric + gsplat
                    </p>
                    <p className="text-[11px] text-slate-600 mt-0.5">
                      Sharpest breaker labels &amp; DA3METRIC-LARGE calibrated meter scale.
                    </p>
                  </button>
                </div>
              </div>

              {/* Video Dropzone */}
              <div className="space-y-1.5">
                <label className="block text-xs font-semibold uppercase tracking-wide text-slate-600">
                  House Tour Video (.mp4 / .mov / .webm)
                </label>
                <div
                  onDragOver={(e) => {
                    e.preventDefault()
                    setIsDragging(true)
                  }}
                  onDragLeave={() => setIsDragging(false)}
                  onDrop={(e) => {
                    e.preventDefault()
                    setIsDragging(false)
                    handleFileChosen(e.dataTransfer.files?.[0] ?? null)
                  }}
                  onClick={() => fileInputRef.current?.click()}
                  className={`cursor-pointer rounded-xl border-2 border-dashed p-5 text-center transition-colors ${
                    isDragging
                      ? 'border-emerald-500 bg-emerald-50'
                      : selectedFile
                      ? 'border-emerald-300 bg-emerald-50/40'
                      : 'border-slate-300 bg-slate-50 hover:border-slate-400'
                  }`}
                >
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept="video/mp4,video/quicktime,video/webm,.mp4,.mov,.webm"
                    className="hidden"
                    onChange={(e) => handleFileChosen(e.target.files?.[0] ?? null)}
                  />
                  {selectedFile ? (
                    <div className="flex items-center justify-center gap-3">
                      <Film className="w-6 h-6 text-emerald-600 shrink-0" />
                      <div className="text-left">
                        <p className="text-sm font-semibold text-slate-900">{selectedFile.name}</p>
                        <p className="text-xs text-slate-500">
                          {formatFileSize(selectedFile.size)} · Click to choose a different video
                        </p>
                      </div>
                    </div>
                  ) : (
                    <div className="space-y-1">
                      <Upload className="w-6 h-6 text-slate-400 mx-auto" />
                      <p className="text-sm font-semibold text-slate-800">
                        Drop walkthrough video here or click to browse
                      </p>
                      <p className="text-xs text-slate-500">
                        Supports .mp4, .mov, .webm up to {config?.max_video_mb ?? 350} MB
                      </p>
                    </div>
                  )}
                </div>
              </div>

              {/* Error banner */}
              {modalError && (
                <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800 flex items-center gap-2">
                  <AlertTriangle className="w-4 h-4 shrink-0 text-rose-600" />
                  <span>{modalError}</span>
                </div>
              )}

              {/* Live multi-step pipeline tracker */}
              {(isUploading || modalJob) && (
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5">
                  {renderPipelineStepper(
                    modalJob ?? {
                      job_id: 'uploading',
                      audit_id: auditId,
                      zone_name: zoneName,
                      preset,
                      status: 'awaiting_upload',
                      progress: 0,
                      metric_scale_calibrated: preset === 'quality',
                      camera_presets: [],
                      risk_pins: [],
                      created_at: '',
                      updated_at: '',
                    },
                    isUploading,
                    uploadProgress
                  )}
                </div>
              )}
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-slate-200 bg-slate-50 px-5 py-3">
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                {modalJob?.status === 'ready' ? 'Close & Inspect 3D' : 'Cancel'}
              </button>

              {modalJob?.status !== 'ready' && (
                <button
                  type="button"
                  disabled={!selectedFile || isUploading || Boolean(modalJob && isProcessingStatus(modalJob.status))}
                  onClick={handleStartUploadAndReconstruct}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {isUploading || (modalJob && isProcessingStatus(modalJob.status)) ? (
                    <>
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      <span>{isUploading ? `Uploading ${uploadProgress}%` : 'Reconstructing…'}</span>
                    </>
                  ) : (
                    <>
                      <Upload className="w-3.5 h-3.5" />
                      <span>Upload &amp; Reconstruct 3DGS</span>
                    </>
                  )}
                </button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
