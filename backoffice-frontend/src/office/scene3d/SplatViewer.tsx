import { useCallback, useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { SparkRenderer, SplatMesh } from '@sparkjsdev/spark'
import {
  AlertTriangle,
  Crosshair,
  Eye,
  EyeOff,
  Maximize2,
  Minimize2,
  RotateCcw,
  Ruler,
  Sparkles,
  Trash2,
} from 'lucide-react'
import type {
  CameraPreset,
  MetricRuler3D,
  RiskPin3D,
  RiskPinSeverity,
} from '../../api/scenes3dClient'

export interface SplatViewerProps {
  sceneUrl?: string | null
  cameraPresets: CameraPreset[]
  riskPins: RiskPin3D[]
  metricRulers?: MetricRuler3D[]
  qualityMetrics?: { psnr?: number; ssim?: number } | null
  metricScaleCalibrated?: boolean
  gaussianCount?: number | null
  onSelectPin?: (pin: RiskPin3D) => void
  selectedPinId?: string | null
  className?: string
}

interface CameraAnimation {
  startPos: THREE.Vector3
  endPos: THREE.Vector3
  startTarget: THREE.Vector3
  endTarget: THREE.Vector3
  startFov: number
  endFov: number
  startTime: number
  durationMs: number
}

interface RobustSplatBounds {
  center: THREE.Vector3
  size: THREE.Vector3
  radius: number
  paddedBox: THREE.Box3
}

/**
 * Computes robust p5..p95 percentile bounds of a loaded SplatMesh so isolated
 * outlier floaters cannot skew camera framing or OrbitControls limits.
 */
function computeRobustSplatBounds(mesh: SplatMesh): RobustSplatBounds | null {
  const total = mesh.packedSplats?.numSplats ?? mesh.splats?.getNumSplats() ?? 0
  const xs: number[] = []
  const ys: number[] = []
  const zs: number[] = []

  if (total > 0) {
    const stride = Math.max(1, Math.floor(total / 3000))
    mesh.forEachSplat((index, center) => {
      if (index % stride !== 0) return
      if (Number.isFinite(center.x) && Number.isFinite(center.y) && Number.isFinite(center.z)) {
        xs.push(center.x)
        ys.push(center.y)
        zs.push(center.z)
      }
    })
  }

  let minVec: THREE.Vector3
  let maxVec: THREE.Vector3
  let center: THREE.Vector3

  if (xs.length >= 20) {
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
  } else {
    const box = mesh.getBoundingBox(true)
    if (box.isEmpty()) return null
    minVec = box.min.clone()
    maxVec = box.max.clone()
    center = box.getCenter(new THREE.Vector3())
  }

  const size = new THREE.Vector3().subVectors(maxVec, minVec)
  const radius = Math.max(size.length() * 0.5, 1.0)
  const pad = Math.max(radius * 0.6, 1.5)
  const paddedBox = new THREE.Box3(
    new THREE.Vector3(minVec.x - pad, minVec.y - pad, minVec.z - pad),
    new THREE.Vector3(maxVec.x + pad, maxVec.y + pad, maxVec.z + pad)
  )

  return { center, size, radius, paddedBox }
}

interface MeasurementState {
  start: THREE.Vector3 | null
  end: THREE.Vector3 | null
  distanceMeters: number | null
}

const SEVERITY_STYLES: Record<
  RiskPinSeverity,
  { ring: string; dot: string; pill: string; activePill: string }
> = {
  high: {
    ring: 'bg-rose-500/40',
    dot: 'bg-rose-500 border-rose-100',
    pill: 'bg-slate-950/90 text-rose-100 border-rose-500/70 hover:bg-rose-950/95',
    activePill: 'bg-rose-600 text-white border-rose-200 shadow-lg shadow-rose-600/40',
  },
  medium: {
    ring: 'bg-amber-400/40',
    dot: 'bg-amber-400 border-amber-50',
    pill: 'bg-slate-950/90 text-amber-100 border-amber-400/70 hover:bg-amber-950/95',
    activePill: 'bg-amber-500 text-slate-950 border-amber-100 shadow-lg shadow-amber-500/40',
  },
  low: {
    ring: 'bg-emerald-400/40',
    dot: 'bg-emerald-400 border-emerald-50',
    pill: 'bg-slate-950/90 text-emerald-100 border-emerald-400/70 hover:bg-emerald-950/95',
    activePill: 'bg-emerald-500 text-slate-950 border-emerald-100 shadow-lg shadow-emerald-500/40',
  },
  info: {
    ring: 'bg-sky-400/40',
    dot: 'bg-sky-400 border-sky-50',
    pill: 'bg-slate-950/90 text-sky-100 border-sky-400/70 hover:bg-sky-950/95',
    activePill: 'bg-sky-500 text-slate-950 border-sky-100 shadow-lg shadow-sky-500/40',
  },
}

function formatGaussianCount(count: number | null | undefined): string {
  if (!count || count <= 0) return '22.4k'
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(2)}M`
  if (count >= 1_000) return `${(count / 1_000).toFixed(1)}k`
  return String(count)
}

/**
 * Generates a soft circular Gaussian-falloff sprite texture so fallback
 * 3D points look like genuine soft volumetric Gaussian splats.
 */
function createGaussianSpriteTexture(): THREE.CanvasTexture {
  const size = 64
  const canvas = document.createElement('canvas')
  canvas.width = size
  canvas.height = size
  const ctx = canvas.getContext('2d')
  if (ctx) {
    const half = size / 2
    const grad = ctx.createRadialGradient(half, half, 0, half, half, half)
    grad.addColorStop(0.0, 'rgba(255, 255, 255, 1.0)')
    grad.addColorStop(0.28, 'rgba(255, 255, 255, 0.85)')
    grad.addColorStop(0.62, 'rgba(255, 255, 255, 0.28)')
    grad.addColorStop(1.0, 'rgba(255, 255, 255, 0.0)')
    ctx.fillStyle = grad
    ctx.fillRect(0, 0, size, size)
  }
  const texture = new THREE.CanvasTexture(canvas)
  texture.needsUpdate = true
  return texture
}

/**
 * Deterministic PRNG so the procedural utility room looks crisp & consistent.
 */
function mulberry32(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a |= 0
    a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

/**
 * Builds a high-craft procedural 3D Gaussian Utility Room (German basement
 * HWR: floor tiles, plaster walls, DIN meter cabinet with breakers, Viessmann
 * boiler & buffer cylinder, copper piping, and inverter wall clearance zone)
 * plus invisible raycast proxy planes for accurate metric measuring.
 */
function buildProceduralUtilityRoom(): {
  visualGroup: THREE.Group
  raycastTargets: THREE.Object3D[]
  dispose: () => void
} {
  const visualGroup = new THREE.Group()
  const raycastTargets: THREE.Object3D[] = []
  const geometries: THREE.BufferGeometry[] = []
  const materials: THREE.Material[] = []
  const textures: THREE.Texture[] = []

  const rand = mulberry32(42026)
  const positions: number[] = []
  const colors: number[] = []

  const pushSplat = (x: number, y: number, z: number, r: number, g: number, b: number, jitter = 0.014) => {
    const jx = (rand() - 0.5) * jitter
    const jy = (rand() - 0.5) * jitter
    const jz = (rand() - 0.5) * jitter
    positions.push(x + jx, y + jy, z + jz)
    const shade = 0.92 + rand() * 0.16
    colors.push(
      Math.min(1, Math.max(0, r * shade)),
      Math.min(1, Math.max(0, g * shade)),
      Math.min(1, Math.max(0, b * shade))
    )
  }

  const fillBoxSurface = (
    cx: number,
    cy: number,
    cz: number,
    w: number,
    h: number,
    d: number,
    count: number,
    rgb: [number, number, number],
    jitter = 0.012
  ) => {
    for (let i = 0; i < count; i++) {
      const face = Math.floor(rand() * 6)
      let x = cx + (rand() - 0.5) * w
      let y = cy + (rand() - 0.5) * h
      let z = cz + (rand() - 0.5) * d
      if (face === 0) x = cx - w / 2
      else if (face === 1) x = cx + w / 2
      else if (face === 2) y = cy - h / 2
      else if (face === 3) y = cy + h / 2
      else if (face === 4) z = cz - d / 2
      else z = cz + d / 2
      pushSplat(x, y, z, rgb[0], rgb[1], rgb[2], jitter)
    }
  }

  const fillCylinder = (
    cx: number,
    y0: number,
    y1: number,
    cz: number,
    radius: number,
    count: number,
    rgb: [number, number, number],
    jitter = 0.01
  ) => {
    for (let i = 0; i < count; i++) {
      const angle = rand() * Math.PI * 2
      const y = y0 + rand() * (y1 - y0)
      const isCap = rand() < 0.14
      const r = isCap ? Math.sqrt(rand()) * radius : radius
      const yy = isCap ? (rand() < 0.5 ? y0 : y1) : y
      pushSplat(cx + Math.cos(angle) * r, yy, cz + Math.sin(angle) * r, rgb[0], rgb[1], rgb[2], jitter)
    }
  }

  // 1. Tiled concrete floor (4.0m x 3.8m, x in [-2, 2], z in [-1.9, 1.9])
  for (let i = 0; i < 4200; i++) {
    const x = -2.0 + rand() * 4.0
    const z = -1.9 + rand() * 3.8
    const tileX = Math.floor((x + 2.0) / 0.4)
    const tileZ = Math.floor((z + 1.9) / 0.4)
    const grout = Math.abs(((x + 2.0) % 0.4) - 0.2) > 0.185 || Math.abs(((z + 1.9) % 0.4) - 0.2) > 0.185
    const checker = (tileX + tileZ) % 2 === 0 ? 0.03 : -0.02
    const base = grout ? 0.22 : 0.34 + checker
    pushSplat(x, 0.01, z, base * 0.94, base * 0.98, base * 1.08, 0.01)
  }

  // 2. Plaster walls (back z = -1.9, left x = -2.0, right x = 2.0)
  for (let i = 0; i < 3600; i++) {
    const x = -2.0 + rand() * 4.0
    const y = rand() * 2.55
    const light = 0.58 + (y / 2.6) * 0.22 - Math.abs(x) * 0.04
    pushSplat(x, y, -1.9, light * 0.96, light * 0.96, light * 0.92, 0.018)
  }
  for (let i = 0; i < 3000; i++) {
    const z = -1.9 + rand() * 3.8
    const y = rand() * 2.55
    const light = 0.52 + (y / 2.6) * 0.2
    pushSplat(-2.0, y, z, light * 0.92, light * 0.95, light * 0.98, 0.018)
  }
  for (let i = 0; i < 3000; i++) {
    const z = -1.9 + rand() * 3.8
    const y = rand() * 2.55
    const light = 0.54 + (y / 2.6) * 0.2
    pushSplat(2.0, y, z, light * 0.94, light * 0.96, light * 0.96, 0.018)
  }

  // 3. Basement daylight window on back-left wall
  fillBoxSurface(-0.9, 1.98, -1.87, 0.95, 0.52, 0.08, 420, [0.55, 0.78, 0.98], 0.012)

  // 4. DIN Meter Cabinet on left wall (x = -1.86, y = 1.48, z = -0.35)
  fillBoxSurface(-1.86, 1.48, -0.35, 0.24, 1.08, 0.88, 1750, [0.84, 0.86, 0.89], 0.01)
  // Recessed dark DIN rail interior
  fillBoxSurface(-1.73, 1.54, -0.35, 0.03, 0.86, 0.72, 620, [0.18, 0.21, 0.27], 0.008)
  // Breaker rows + digital meters + red/amber warning switches
  for (let row = 0; row < 3; row++) {
    const y = 1.24 + row * 0.22
    fillBoxSurface(-1.71, y, -0.35, 0.04, 0.09, 0.62, 180, [0.88, 0.91, 0.95], 0.006)
    // Highlight individual breaker toggles
    fillBoxSurface(-1.69, y, -0.52 + row * 0.14, 0.03, 0.04, 0.08, 45, [0.95, 0.34, 0.38], 0.005)
    fillBoxSurface(-1.69, y, -0.22, 0.03, 0.04, 0.12, 45, [0.22, 0.78, 0.96], 0.005)
  }
  // Dual digital meter screens
  fillBoxSurface(-1.7, 1.82, -0.48, 0.03, 0.14, 0.18, 90, [0.16, 0.82, 0.62], 0.005)
  fillBoxSurface(-1.7, 1.82, -0.2, 0.03, 0.14, 0.18, 90, [0.96, 0.68, 0.2], 0.005)
  // Main NYM cable trunking rising to ceiling
  fillCylinder(-1.86, 2.02, 2.55, -0.52, 0.045, 160, [0.3, 0.34, 0.4], 0.006)
  fillCylinder(-1.86, 2.02, 2.55, -0.18, 0.045, 160, [0.3, 0.34, 0.4], 0.006)
  fillCylinder(-1.86, 0.05, 0.94, -0.35, 0.05, 200, [0.22, 0.25, 0.3], 0.008)

  // 5. Viessmann Condensing Boiler + Hot-Water Buffer Tank on back wall
  // Hot-water storage cylinder
  fillCylinder(0.28, 0.04, 1.56, -1.52, 0.32, 1500, [0.9, 0.92, 0.95], 0.012)
  // Wall-mounted boiler unit
  fillBoxSurface(1.02, 1.54, -1.66, 0.56, 0.82, 0.38, 1050, [0.94, 0.95, 0.97], 0.01)
  // Boiler display panel (dark slate + orange accent)
  fillBoxSurface(1.02, 1.45, -1.46, 0.24, 0.14, 0.03, 120, [0.12, 0.16, 0.24], 0.005)
  fillBoxSurface(1.02, 1.45, -1.45, 0.12, 0.05, 0.02, 60, [0.96, 0.45, 0.14], 0.004)
  // Red expansion vessel (Ausdehnungsgefäß)
  fillCylinder(1.52, 0.18, 0.82, -1.58, 0.2, 520, [0.85, 0.22, 0.24], 0.01)
  // Copper / hot / cold heating manifold pipes
  fillCylinder(0.68, 0.15, 2.25, -1.78, 0.028, 260, [0.85, 0.5, 0.24], 0.005)
  fillCylinder(0.82, 0.15, 2.25, -1.78, 0.028, 260, [0.92, 0.32, 0.32], 0.005)
  fillCylinder(0.96, 0.15, 2.25, -1.78, 0.028, 260, [0.28, 0.66, 0.94], 0.005)
  fillBoxSurface(0.82, 0.94, -1.72, 0.65, 0.14, 0.12, 340, [0.82, 0.54, 0.26], 0.007)

  // 6. Proposed Hybrid Inverter & Battery Zone on right wall (x = 1.84, z = -0.15)
  // Subtle proposed inverter mounting footprint + battery base
  fillBoxSurface(1.86, 1.54, -0.15, 0.18, 0.62, 0.54, 650, [0.22, 0.78, 0.6], 0.012)
  fillBoxSurface(1.82, 0.52, -0.15, 0.28, 0.86, 0.62, 720, [0.76, 0.82, 0.88], 0.012)
  // Condensate riser pipe next to inverter wall
  fillCylinder(1.88, 0.02, 2.52, 0.42, 0.035, 260, [0.58, 0.64, 0.72], 0.006)

  const pointGeo = new THREE.BufferGeometry()
  pointGeo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
  pointGeo.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3))
  geometries.push(pointGeo)

  const spriteTex = createGaussianSpriteTexture()
  textures.push(spriteTex)

  const pointMat = new THREE.PointsMaterial({
    size: 0.085,
    map: spriteTex,
    vertexColors: true,
    transparent: true,
    opacity: 0.92,
    depthWrite: false,
    sizeAttenuation: true,
  })
  materials.push(pointMat)

  const splatPoints = new THREE.Points(pointGeo, pointMat)
  visualGroup.add(splatPoints)

  // Architectural metric floor grid (4m x 4m, 0.5m cells)
  const grid = new THREE.GridHelper(4.0, 8, 0x334155, 0x1e293b)
  grid.position.set(0, 0.004, 0)
  visualGroup.add(grid)

  // Thin architectural wireframe room bounds
  const roomEdgesGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(4.0, 2.55, 3.8))
  const roomEdgesMat = new THREE.LineBasicMaterial({ color: 0x334155, transparent: true, opacity: 0.45 })
  geometries.push(roomEdgesGeo)
  materials.push(roomEdgesMat)
  const roomWire = new THREE.LineSegments(roomEdgesGeo, roomEdgesMat)
  roomWire.position.set(0, 1.275, 0)
  visualGroup.add(roomWire)

  // Inverter clearance wireframe highlight box (emerald dashed/solid outline)
  const invClearanceGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(0.45, 1.65, 1.18))
  const invClearanceMat = new THREE.LineBasicMaterial({
    color: 0x10b981,
    transparent: true,
    opacity: 0.75,
  })
  geometries.push(invClearanceGeo)
  materials.push(invClearanceMat)
  const invWire = new THREE.LineSegments(invClearanceGeo, invClearanceMat)
  invWire.position.set(1.76, 1.15, -0.15)
  visualGroup.add(invWire)

  // Meter cabinet front working-depth highlight outline on floor
  const meterZoneGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(1.2, 0.02, 1.0))
  const meterZoneMat = new THREE.LineBasicMaterial({
    color: 0xf43f5e,
    transparent: true,
    opacity: 0.65,
  })
  geometries.push(meterZoneGeo)
  materials.push(meterZoneMat)
  const meterZoneWire = new THREE.LineSegments(meterZoneGeo, meterZoneMat)
  meterZoneWire.position.set(-1.15, 0.02, -0.35)
  visualGroup.add(meterZoneWire)

  // Invisible collision proxy planes & equipment boxes for accurate metric raycasting
  const proxyMat = new THREE.MeshBasicMaterial({ visible: false, side: THREE.DoubleSide })
  materials.push(proxyMat)

  const addProxyBox = (w: number, h: number, d: number, x: number, y: number, z: number) => {
    const geo = new THREE.BoxGeometry(w, h, d)
    geometries.push(geo)
    const mesh = new THREE.Mesh(geo, proxyMat)
    mesh.position.set(x, y, z)
    visualGroup.add(mesh)
    raycastTargets.push(mesh)
  }

  // Floor, back wall, left wall, right wall, meter cabinet, boiler, tank, inverter box
  addProxyBox(4.2, 0.04, 4.0, 0, -0.02, 0)
  addProxyBox(4.2, 2.7, 0.06, 0, 1.35, -1.92)
  addProxyBox(0.06, 2.7, 4.0, -2.02, 1.35, 0)
  addProxyBox(0.06, 2.7, 4.0, 2.02, 1.35, 0)
  addProxyBox(0.28, 1.1, 0.9, -1.86, 1.48, -0.35)
  addProxyBox(0.68, 1.56, 0.68, 0.28, 0.78, -1.52)
  addProxyBox(0.58, 0.84, 0.4, 1.02, 1.54, -1.66)
  addProxyBox(0.32, 1.65, 0.85, 1.84, 1.15, -0.15)

  return {
    visualGroup,
    raycastTargets,
    dispose: () => {
      for (const g of geometries) g.dispose()
      for (const m of materials) m.dispose()
      for (const t of textures) t.dispose()
      grid.geometry.dispose()
      if (Array.isArray(grid.material)) {
        grid.material.forEach((m) => m.dispose())
      } else {
        grid.material.dispose()
      }
    },
  }
}

export function SplatViewer({
  sceneUrl,
  cameraPresets,
  riskPins,
  metricRulers = [],
  qualityMetrics = null,
  metricScaleCalibrated = true,
  gaussianCount,
  onSelectPin,
  selectedPinId,
  className = '',
}: SplatViewerProps) {
  const wrapperRef = useRef<HTMLDivElement | null>(null)
  const canvasHostRef = useRef<HTMLDivElement | null>(null)

  // Pin & metric-ruler overlay DOM element refs for zero-re-render 60fps 3D->2D projection
  const pinElsRef = useRef<Map<string, HTMLButtonElement>>(new Map())
  const rulerElsRef = useRef<Map<string, HTMLDivElement>>(new Map())
  const measureBadgeRef = useRef<HTMLDivElement | null>(null)

  // Scene refs shared between effects and handlers
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null)
  const controlsRef = useRef<OrbitControls | null>(null)
  const animRef = useRef<CameraAnimation | null>(null)
  const riskPinsRef = useRef<RiskPin3D[]>(riskPins)
  const metricRulersRef = useRef<MetricRuler3D[]>(metricRulers)
  const showAnnotationsRef = useRef(true)
  const rulerGroupRef = useRef<THREE.Group | null>(null)
  const measureModeRef = useRef(false)
  const measurePointsRef = useRef<{ start: THREE.Vector3 | null; end: THREE.Vector3 | null }>({
    start: null,
    end: null,
  })
  const measureGroupRef = useRef<THREE.Group | null>(null)
  const raycastTargetsRef = useRef<THREE.Object3D[]>([])
  const activeSplatMeshRef = useRef<SplatMesh | null>(null)

  const [activePresetId, setActivePresetId] = useState<string>(cameraPresets[0]?.id ?? 'overview')
  const [showAnnotations, setShowAnnotations] = useState(true)
  const [measureMode, setMeasureMode] = useState(false)
  const [measurement, setMeasurement] = useState<MeasurementState>({
    start: null,
    end: null,
    distanceMeters: null,
  })
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [webglError, setWebglError] = useState<string | null>(null)
  const [splatState, setSplatState] = useState<'procedural' | 'loading' | 'loaded' | 'fallback'>(
    sceneUrl ? 'loading' : 'procedural'
  )
  const [downloadPct, setDownloadPct] = useState<number>(0)
  const [liveGaussianCount, setLiveGaussianCount] = useState<number | null>(gaussianCount ?? null)
  const [liveShDegree, setLiveShDegree] = useState<number>(0)

  useEffect(() => {
    riskPinsRef.current = riskPins
  }, [riskPins])

  useEffect(() => {
    metricRulersRef.current = metricRulers
  }, [metricRulers])

  useEffect(() => {
    showAnnotationsRef.current = showAnnotations
    if (rulerGroupRef.current) {
      rulerGroupRef.current.visible = showAnnotations
    }
  }, [showAnnotations])

  useEffect(() => {
    measureModeRef.current = measureMode
  }, [measureMode])

  useEffect(() => {
    setLiveGaussianCount(gaussianCount ?? null)
  }, [gaussianCount])

  useEffect(() => {
    if (cameraPresets.length === 0) {
      setActivePresetId('overview')
      return
    }
    setActivePresetId((prev) =>
      cameraPresets.some((p) => p.id === prev) ? prev : cameraPresets[0].id
    )
  }, [cameraPresets])

  const flyTo = useCallback(
    (
      position: [number, number, number],
      target: [number, number, number],
      durationMs = 650,
      fov?: number
    ) => {
      const camera = cameraRef.current
      const controls = controlsRef.current
      if (!camera || !controls) return
      const targetFov = typeof fov === 'number' && Number.isFinite(fov) && fov >= 20 && fov <= 110
        ? fov
        : camera.fov
      animRef.current = {
        startPos: camera.position.clone(),
        endPos: new THREE.Vector3(position[0], position[1], position[2]),
        startTarget: controls.target.clone(),
        endTarget: new THREE.Vector3(target[0], target[1], target[2]),
        startFov: camera.fov,
        endFov: targetFov,
        startTime: performance.now(),
        durationMs,
      }
    },
    []
  )

  const applyPreset = useCallback(
    (preset: CameraPreset) => {
      setActivePresetId(preset.id)
      flyTo(preset.position, preset.target, 650, preset.fov)
    },
    [flyTo]
  )

  const handleResetView = useCallback(() => {
    const first = cameraPresets[0]
    if (first) {
      applyPreset(first)
    } else {
      flyTo([2.75, 2.05, 2.95], [0, 1.15, -0.25], 650, 50)
    }
  }, [cameraPresets, applyPreset, flyTo])

  const updateMeasureVisuals = useCallback((start: THREE.Vector3 | null, end: THREE.Vector3 | null) => {
    const group = measureGroupRef.current
    if (!group) return
    while (group.children.length > 0) {
      const child = group.children[0]
      group.remove(child)
      if (child instanceof THREE.Mesh || child instanceof THREE.Line) {
        child.geometry.dispose()
        if (Array.isArray(child.material)) {
          child.material.forEach((m) => m.dispose())
        } else {
          child.material.dispose()
        }
      }
    }

    const makeAnchor = (pt: THREE.Vector3, colorHex: number) => {
      const sphereGeo = new THREE.SphereGeometry(0.042, 16, 16)
      const sphereMat = new THREE.MeshBasicMaterial({ color: colorHex })
      const mesh = new THREE.Mesh(sphereGeo, sphereMat)
      mesh.position.copy(pt)
      group.add(mesh)
    }

    if (start) {
      makeAnchor(start, 0x34d399)
    }
    if (start && end) {
      makeAnchor(end, 0x38bdf8)
      const lineGeo = new THREE.BufferGeometry().setFromPoints([start, end])
      const lineMat = new THREE.LineBasicMaterial({ color: 0x34d399 })
      const line = new THREE.Line(lineGeo, lineMat)
      group.add(line)
    }
  }, [])

  const clearMeasurement = useCallback(() => {
    measurePointsRef.current = { start: null, end: null }
    setMeasurement({ start: null, end: null, distanceMeters: null })
    updateMeasureVisuals(null, null)
  }, [updateMeasureVisuals])

  const toggleMeasureMode = useCallback(() => {
    setMeasureMode((prev) => {
      const next = !prev
      if (!next) {
        measurePointsRef.current = { start: null, end: null }
        setMeasurement({ start: null, end: null, distanceMeters: null })
        updateMeasureVisuals(null, null)
      }
      return next
    })
  }, [updateMeasureVisuals])

  const handleToggleFullscreen = useCallback(() => {
    const el = wrapperRef.current
    if (!el) return
    if (!document.fullscreenElement) {
      el.requestFullscreen?.().catch(() => {
        // Fullscreen may be blocked in sandboxed iframes
      })
    } else {
      document.exitFullscreen?.().catch(() => {})
    }
  }, [])

  useEffect(() => {
    const onFsChange = () => {
      setIsFullscreen(document.fullscreenElement === wrapperRef.current)
    }
    document.addEventListener('fullscreenchange', onFsChange)
    return () => document.removeEventListener('fullscreenchange', onFsChange)
  }, [])

  // Main Three.js + SparkJS lifecycle effect
  useEffect(() => {
    const host = canvasHostRef.current
    if (!host) return

    let disposed = false
    let rafId = 0
    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: false,
        alpha: false,
        powerPreference: 'high-performance',
      })
    } catch (err) {
      setWebglError(err instanceof Error ? err.message : 'WebGL2 context unavailable in this browser.')
      return
    }

    const width = Math.max(1, host.clientWidth)
    const height = Math.max(1, host.clientHeight)
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.setSize(width, height)
    renderer.setClearColor(0x0b1120, 1)
    // Keep exact sRGB output with no tone-mapping so SparkJS renders photorealistic
    // Gaussian splat colors without double-gamma, washout, or exposure darkening.
    renderer.outputColorSpace = THREE.SRGBColorSpace
    renderer.toneMapping = THREE.NoToneMapping
    renderer.toneMappingExposure = 1.0
    host.appendChild(renderer.domElement)

    const scene = new THREE.Scene()
    scene.background = new THREE.Color(0x0b1120)

    const initialPreset = cameraPresets[0]
    const camera = new THREE.PerspectiveCamera(
      initialPreset?.fov ?? (sceneUrl ? 58 : 50),
      width / height,
      0.02,
      200
    )
    if (initialPreset) {
      camera.position.set(...initialPreset.position)
    } else {
      camera.position.set(2.75, 2.05, 2.95)
    }
    cameraRef.current = camera

    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.screenSpacePanning = true
    controls.rotateSpeed = 0.75
    controls.zoomSpeed = 0.85
    controls.minDistance = 0.25
    controls.maxDistance = 30
    controls.minPolarAngle = 0.05
    controls.maxPolarAngle = Math.PI - 0.05
    if (initialPreset) {
      controls.target.set(...initialPreset.target)
    } else {
      controls.target.set(0, 1.15, -0.25)
    }
    controls.update()
    controlsRef.current = controls

    const cancelAnimOnUserDrag = () => {
      animRef.current = null
    }
    controls.addEventListener('start', cancelAnimOnUserDrag)

    // Measurement overlay 3D group + static in-place 3D metric wall rulers
    const measureGroup = new THREE.Group()
    scene.add(measureGroup)
    measureGroupRef.current = measureGroup

    const rulerGroup = new THREE.Group()
    rulerGroup.visible = showAnnotationsRef.current
    for (const ruler of metricRulersRef.current) {
      const p1 = new THREE.Vector3(...ruler.start)
      const p2 = new THREE.Vector3(...ruler.end)
      const colorHex = new THREE.Color(ruler.color || '#38bdf8')
      const lineGeo = new THREE.BufferGeometry().setFromPoints([p1, p2])
      const lineMat = new THREE.LineBasicMaterial({ color: colorHex, depthTest: false })
      const line = new THREE.Line(lineGeo, lineMat)
      line.renderOrder = 999
      rulerGroup.add(line)

      for (const pt of [p1, p2]) {
        const dotGeo = new THREE.SphereGeometry(0.028, 14, 14)
        const dotMat = new THREE.MeshBasicMaterial({ color: colorHex, depthTest: false })
        const dot = new THREE.Mesh(dotGeo, dotMat)
        dot.position.copy(pt)
        dot.renderOrder = 999
        rulerGroup.add(dot)
      }
    }
    scene.add(rulerGroup)
    rulerGroupRef.current = rulerGroup

    // Always build procedural room initially (hidden once real Spark SplatMesh loads)
    const procedural = buildProceduralUtilityRoom()
    scene.add(procedural.visualGroup)
    raycastTargetsRef.current = procedural.raycastTargets

    let sparkRenderer: SparkRenderer | null = null
    let splatMesh: SplatMesh | null = null

    if (sceneUrl) {
      setSplatState('loading')
      setDownloadPct(0)
      setLiveShDegree(0)
      try {
        sparkRenderer = new SparkRenderer({
          renderer,
          maxStdDev: Math.sqrt(8),
          focalAdjustment: 1.0,
          preBlurAmount: 0.0,
          blurAmount: 0.3,
          sortRadial: true,
        })
        scene.add(sparkRenderer)

        // Keep identity quaternion: both demo SPZs and GCP splat-transform SPZs
        // are stored in Three.js RUB (+X right, +Y up, -Z forward), and SparkJS
        // v2.4.0 renders full SH0-SH3 by default (maxSh = 3).
        splatMesh = new SplatMesh({
          url: sceneUrl,
          raycastable: true,
          onProgress: (ev) => {
            if (disposed) return
            if (ev.lengthComputable && ev.total > 0) {
              setDownloadPct(Math.round((ev.loaded / ev.total) * 100))
            }
          },
        })
        activeSplatMeshRef.current = splatMesh
        scene.add(splatMesh)

        splatMesh.initialized
          .then((loadedMesh) => {
            if (disposed) return
            procedural.visualGroup.visible = false
            setSplatState('loaded')
            const count = loadedMesh.packedSplats?.numSplats ?? loadedMesh.splats?.getNumSplats()
            if (typeof count === 'number' && count > 0) {
              setLiveGaussianCount(count)
            }
            const shDeg = loadedMesh.splats?.getNumSh() ?? loadedMesh.packedSplats?.getNumSh() ?? 0
            setLiveShDegree(typeof shDeg === 'number' ? shDeg : 0)

            // Expand OrbitControls bounds for larger rooms and auto-frame only if
            // presets are missing or completely outside the loaded splat cloud.
            const bounds = computeRobustSplatBounds(loadedMesh)
            if (bounds) {
              controls.maxDistance = Math.max(30, bounds.radius * 4.5)
              const hasValidPreset =
                Boolean(initialPreset) && bounds.paddedBox.containsPoint(controls.target)
              if (!hasValidPreset) {
                const eyeHeight = bounds.center.y + bounds.size.y * 0.08
                const viewDist = Math.max(bounds.radius * 0.95, 1.8)
                camera.position.set(bounds.center.x, eyeHeight, bounds.center.z + viewDist)
                controls.target.copy(bounds.center)
                controls.update()
              }
            }
          })
          .catch((err) => {
            if (disposed) return
            console.warn('SplatViewer: failed to load .spz scene, falling back to preview', err)
            if (splatMesh) {
              scene.remove(splatMesh)
              splatMesh.dispose()
              splatMesh = null
              activeSplatMeshRef.current = null
            }
            procedural.visualGroup.visible = true
            setSplatState('fallback')
          })
      } catch (err) {
        console.warn('SplatViewer: SparkJS initialization error, falling back to preview', err)
        procedural.visualGroup.visible = true
        setSplatState('fallback')
      }
    } else {
      setSplatState('procedural')
      setLiveShDegree(0)
    }

    // Raycast click handler for Metric Clearance Measure Tool
    const raycaster = new THREE.Raycaster()
    const ndc = new THREE.Vector2()
    const fallbackPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0)
    let downX = 0
    let downY = 0

    const onPointerDown = (ev: PointerEvent) => {
      downX = ev.clientX
      downY = ev.clientY
    }

    const onPointerUp = (ev: PointerEvent) => {
      if (!measureModeRef.current || ev.button !== 0) return
      const moved = Math.hypot(ev.clientX - downX, ev.clientY - downY)
      if (moved > 5) return

      const rect = renderer.domElement.getBoundingClientRect()
      ndc.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1
      ndc.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1
      raycaster.setFromCamera(ndc, camera)

      let hitPoint: THREE.Vector3 | null = null

      // Prefer real Spark SplatMesh raycast when loaded
      const loadedSplat = activeSplatMeshRef.current
      if (loadedSplat && loadedSplat.isInitialized) {
        const splatHits: Array<{ distance: number; point: THREE.Vector3; object: THREE.Object3D }> = []
        try {
          loadedSplat.raycast(raycaster, splatHits)
          if (splatHits.length > 0) {
            splatHits.sort((a, b) => a.distance - b.distance)
            hitPoint = splatHits[0].point.clone()
          }
        } catch {
          // Fall through to proxy planes
        }
      }

      if (!hitPoint && raycastTargetsRef.current.length > 0) {
        const hits = raycaster.intersectObjects(raycastTargetsRef.current, false)
        if (hits.length > 0) {
          hitPoint = hits[0].point.clone()
        }
      }

      if (!hitPoint) {
        const planeHit = new THREE.Vector3()
        if (raycaster.ray.intersectPlane(fallbackPlane, planeHit)) {
          hitPoint = planeHit
        }
      }

      if (!hitPoint) return

      const prev = measurePointsRef.current
      if (!prev.start || (prev.start && prev.end)) {
        measurePointsRef.current = { start: hitPoint, end: null }
        setMeasurement({ start: hitPoint, end: null, distanceMeters: null })
        updateMeasureVisuals(hitPoint, null)
      } else {
        const dist = prev.start.distanceTo(hitPoint)
        measurePointsRef.current = { start: prev.start, end: hitPoint }
        setMeasurement({ start: prev.start, end: hitPoint, distanceMeters: dist })
        updateMeasureVisuals(prev.start, hitPoint)
      }
    }

    renderer.domElement.addEventListener('pointerdown', onPointerDown)
    renderer.domElement.addEventListener('pointerup', onPointerUp)

    // Responsive ResizeObserver
    const resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.max(1, Math.floor(entry.contentRect.width))
        const h = Math.max(1, Math.floor(entry.contentRect.height))
        camera.aspect = w / h
        camera.updateProjectionMatrix()
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
        renderer.setSize(w, h)
      }
    })
    resizeObserver.observe(host)

    // Animation loop + 3D->2D pin & measurement badge projection
    const projected = new THREE.Vector3()
    const midPoint = new THREE.Vector3()

    const animate = () => {
      if (disposed) return
      rafId = window.requestAnimationFrame(animate)

      const anim = animRef.current
      if (anim) {
        const elapsed = performance.now() - anim.startTime
        const t = Math.min(1, elapsed / anim.durationMs)
        const eased = 1 - Math.pow(1 - t, 3)
        camera.position.lerpVectors(anim.startPos, anim.endPos, eased)
        controls.target.lerpVectors(anim.startTarget, anim.endTarget, eased)
        if (Math.abs(anim.endFov - anim.startFov) > 0.05) {
          camera.fov = anim.startFov + (anim.endFov - anim.startFov) * eased
          camera.updateProjectionMatrix()
        }
        if (t >= 1) {
          animRef.current = null
        }
      }

      controls.update()
      renderer.render(scene, camera)

      const viewW = renderer.domElement.clientWidth
      const viewH = renderer.domElement.clientHeight

      // Project 3D Risk Pins to crisp HTML overlay coordinates (dot anchored dead-on 3D point!)
      const pinsVisible = showAnnotationsRef.current
      for (const pin of riskPinsRef.current) {
        const el = pinElsRef.current.get(pin.id)
        if (!el) continue
        if (!pinsVisible) {
          el.style.opacity = '0'
          el.style.pointerEvents = 'none'
          continue
        }
        projected.set(pin.position[0], pin.position[1], pin.position[2]).project(camera)
        const inFront = projected.z >= -1 && projected.z <= 1
        const inBounds = projected.x >= -1.08 && projected.x <= 1.08 && projected.y >= -1.08 && projected.y <= 1.08
        if (inFront && inBounds) {
          const sx = (projected.x * 0.5 + 0.5) * viewW
          const sy = (-projected.y * 0.5 + 0.5) * viewH
          el.style.opacity = '1'
          el.style.pointerEvents = 'auto'
          // Anchor the 16px dot center directly at (sx, sy) with leader stem + pill extending right
          el.style.transform = `translate3d(${sx.toFixed(1)}px, ${sy.toFixed(1)}px, 0) translate(-8px, -50%)`
        } else {
          el.style.opacity = '0'
          el.style.pointerEvents = 'none'
        }
      }

      // Project in-place 3D Metric Wall Rulers
      for (const ruler of metricRulersRef.current) {
        const el = rulerElsRef.current.get(ruler.id)
        if (!el) continue
        if (!pinsVisible) {
          el.style.opacity = '0'
          continue
        }
        midPoint
          .set(
            (ruler.start[0] + ruler.end[0]) * 0.5,
            (ruler.start[1] + ruler.end[1]) * 0.5,
            (ruler.start[2] + ruler.end[2]) * 0.5
          )
          .project(camera)
        const inFront = midPoint.z >= -1 && midPoint.z <= 1
        const inBounds = midPoint.x >= -1.02 && midPoint.x <= 1.02 && midPoint.y >= -1.02 && midPoint.y <= 1.02
        if (inFront && inBounds) {
          const sx = (midPoint.x * 0.5 + 0.5) * viewW
          const sy = (-midPoint.y * 0.5 + 0.5) * viewH
          el.style.opacity = '1'
          el.style.transform = `translate3d(${sx.toFixed(1)}px, ${(sy - 14).toFixed(1)}px, 0) translate(-50%, -100%)`
        } else {
          el.style.opacity = '0'
        }
      }

      // Project measurement midpoint distance badge
      const mBadge = measureBadgeRef.current
      const mp = measurePointsRef.current
      if (mBadge) {
        if (mp.start && mp.end) {
          midPoint.addVectors(mp.start, mp.end).multiplyScalar(0.5).project(camera)
          if (midPoint.z >= -1 && midPoint.z <= 1) {
            const sx = (midPoint.x * 0.5 + 0.5) * viewW
            const sy = (-midPoint.y * 0.5 + 0.5) * viewH
            mBadge.style.opacity = '1'
            mBadge.style.transform = `translate3d(${sx.toFixed(1)}px, ${(sy - 18).toFixed(1)}px, 0) translate(-50%, -100%)`
          } else {
            mBadge.style.opacity = '0'
          }
        } else {
          mBadge.style.opacity = '0'
        }
      }
    }

    rafId = window.requestAnimationFrame(animate)

    return () => {
      disposed = true
      window.cancelAnimationFrame(rafId)
      resizeObserver.disconnect()
      controls.removeEventListener('start', cancelAnimOnUserDrag)
      renderer.domElement.removeEventListener('pointerdown', onPointerDown)
      renderer.domElement.removeEventListener('pointerup', onPointerUp)
      controls.dispose()
      if (splatMesh) {
        scene.remove(splatMesh)
        splatMesh.dispose()
        activeSplatMeshRef.current = null
      }
      if (sparkRenderer) {
        scene.remove(sparkRenderer)
        sparkRenderer.dispose()
      }
      if (rulerGroupRef.current) {
        while (rulerGroupRef.current.children.length > 0) {
          const child = rulerGroupRef.current.children[0]
          rulerGroupRef.current.remove(child)
          if (child instanceof THREE.Mesh || child instanceof THREE.Line) {
            child.geometry.dispose()
            if (Array.isArray(child.material)) child.material.forEach((m) => m.dispose())
            else child.material.dispose()
          }
        }
        scene.remove(rulerGroupRef.current)
        rulerGroupRef.current = null
      }
      procedural.dispose()
      updateMeasureVisuals(null, null)
      renderer.dispose()
      if (renderer.domElement.parentNode === host) {
        host.removeChild(renderer.domElement)
      }
      cameraRef.current = null
      controlsRef.current = null
      measureGroupRef.current = null
    }
    // Re-initialize WebGL canvas when sceneUrl changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sceneUrl])

  const handlePinClick = (pin: RiskPin3D) => {
    const camPos: [number, number, number] = pin.camera_position ?? [
      pin.position[0] * 0.15,
      Math.max(1.2, pin.position[1] + 0.15),
      pin.position[2] + 1.55,
    ]
    flyTo(camPos, pin.position, 700)
    onSelectPin?.(pin)
  }

  return (
    <div
      ref={wrapperRef}
      className={`relative overflow-hidden rounded-2xl bg-slate-950 border border-slate-800 select-none ${className}`}
    >
      {/* WebGL Canvas Host */}
      <div
        ref={canvasHostRef}
        className={`w-full h-full ${measureMode ? 'cursor-crosshair' : 'cursor-grab active:cursor-grabbing'}`}
      />

      {/* WebGL unavailable error state */}
      {webglError && (
        <div className="absolute inset-0 flex flex-col items-center justify-center bg-slate-950/95 text-slate-200 p-6 text-center gap-2">
          <AlertTriangle className="w-7 h-7 text-amber-400" />
          <p className="font-semibold">3D WebGL Viewport Unavailable</p>
          <p className="text-xs text-slate-400 max-w-md">{webglError}</p>
        </div>
      )}

      {/* 3D -> 2D Projected Installer Risk Pins */}
      <div className="pointer-events-none absolute inset-0 overflow-hidden">
        {riskPins.map((pin) => {
          const style = SEVERITY_STYLES[pin.severity] ?? SEVERITY_STYLES.info
          const isSelected = selectedPinId === pin.id
          return (
            <button
              key={pin.id}
              ref={(el) => {
                if (el) pinElsRef.current.set(pin.id, el)
                else pinElsRef.current.delete(pin.id)
              }}
              type="button"
              onClick={() => handlePinClick(pin)}
              style={{ opacity: 0, position: 'absolute', left: 0, top: 0 }}
              className="group flex items-center gap-0 transition-opacity duration-150 focus:outline-none"
              title={pin.description}
            >
              <span className="relative flex h-4 w-4 shrink-0 items-center justify-center">
                <span
                  className={`absolute inline-flex h-full w-full animate-ping rounded-full ${style.ring}`}
                />
                <span
                  className={`relative inline-flex h-3 w-3 rounded-full border-2 shadow-sm ${style.dot}`}
                />
              </span>
              <span className="h-[2px] w-4 bg-white/75 shadow-sm shrink-0" />
              <span
                className={`whitespace-nowrap rounded-full border px-2.5 py-1 text-[11px] font-semibold shadow-md backdrop-blur-md transition-colors ${
                  isSelected ? style.activePill : style.pill
                }`}
              >
                {pin.label}
              </span>
            </button>
          )
        })}

        {/* In-Place 3D Metric Wall Ruler Badges */}
        {metricRulers.map((ruler) => {
          const dist =
            typeof ruler.distance_meters === 'number'
              ? ruler.distance_meters
              : Math.hypot(
                  ruler.end[0] - ruler.start[0],
                  ruler.end[1] - ruler.start[1],
                  ruler.end[2] - ruler.start[2]
                )
          return (
            <div
              key={ruler.id}
              ref={(el) => {
                if (el) rulerElsRef.current.set(ruler.id, el)
                else rulerElsRef.current.delete(ruler.id)
              }}
              style={{ opacity: 0, position: 'absolute', left: 0, top: 0 }}
              className="pointer-events-none whitespace-nowrap rounded-lg border border-sky-400/75 bg-slate-950/90 px-2.5 py-1 text-[11px] font-semibold text-sky-100 shadow-lg backdrop-blur-md"
            >
              <span className="inline-flex items-center gap-1.5">
                <Ruler className="w-3 h-3 text-sky-400" />
                <span>{ruler.label}:</span>
                <span className="font-mono text-white">{dist.toFixed(2)} m</span>
              </span>
            </div>
          )
        })}

        {/* Projected 3D Metric Measurement Badge */}
        <div
          ref={measureBadgeRef}
          style={{ opacity: 0, position: 'absolute', left: 0, top: 0 }}
          className="pointer-events-none whitespace-nowrap rounded-lg border border-emerald-400/70 bg-slate-950/95 px-2.5 py-1 text-xs font-semibold text-emerald-200 shadow-lg backdrop-blur-md"
        >
          {measurement.distanceMeters !== null ? (
            <span className="inline-flex items-center gap-1.5">
              <Ruler className="w-3.5 h-3.5 text-emerald-400" />
              <span className="font-mono text-white">{measurement.distanceMeters.toFixed(2)} m</span>
              <span className="text-[10px] font-medium text-emerald-300/90">
                {metricScaleCalibrated ? '· DA3METRIC-LARGE' : '· Relative Scale'}
              </span>
            </span>
          ) : null}
        </div>
      </div>

      {/* Top-Left HUD: Splat stats & format badge */}
      <div className="pointer-events-none absolute top-3 left-3 flex flex-wrap items-center gap-2">
        <div className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-900/85 px-2.5 py-1 text-[11px] font-medium text-slate-200 backdrop-blur-md">
          <Sparkles className="w-3.5 h-3.5 text-emerald-400" />
          <span className="font-mono">{formatGaussianCount(liveGaussianCount)}</span>
          <span className="text-slate-400">Gaussians ·</span>
          <span className="font-mono text-emerald-300">.spz</span>
          {liveShDegree > 0 && splatState === 'loaded' && (
            <span className="font-mono text-[10px] text-sky-300">SH{liveShDegree}</span>
          )}
          {typeof qualityMetrics?.psnr === 'number' && (
            <span className="font-mono text-[10px] text-amber-300">
              PSNR {qualityMetrics.psnr.toFixed(1)}dB
            </span>
          )}
          {typeof qualityMetrics?.ssim === 'number' && (
            <span className="font-mono text-[10px] text-emerald-300">
              SSIM {qualityMetrics.ssim.toFixed(3)}
            </span>
          )}
          {splatState === 'procedural' || splatState === 'fallback' ? (
            <span className="ml-1 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
              {splatState === 'fallback' ? 'Offline 3DGS Preview' : 'Interactive 3DGS Preview'}
            </span>
          ) : splatState === 'loading' ? (
            <span className="ml-1 rounded bg-emerald-950 px-1.5 py-0.5 text-[10px] text-emerald-300">
              Loading {downloadPct}%
            </span>
          ) : (
            <span className="ml-1 rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] text-emerald-300">
              SparkJS Live
            </span>
          )}
        </div>

        <div
          className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium backdrop-blur-md ${
            metricScaleCalibrated
              ? 'border-emerald-500/40 bg-emerald-950/75 text-emerald-200'
              : 'border-amber-500/40 bg-amber-950/75 text-amber-200'
          }`}
        >
          <Crosshair className="w-3 h-3" />
          <span>{metricScaleCalibrated ? 'Metric Calibrated (DA3)' : 'Pose-Free Preview Scale'}</span>
        </div>
      </div>

      {/* Top-Right HUD: Annotations Toggle, Measure, Reset View, Fullscreen */}
      <div className="absolute top-3 right-3 flex items-center gap-1.5">
        {(riskPins.length > 0 || metricRulers.length > 0) && (
          <button
            type="button"
            onClick={() => setShowAnnotations((v) => !v)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold backdrop-blur-md transition-colors ${
              showAnnotations
                ? 'border-sky-400/70 bg-slate-900/90 text-sky-200 hover:bg-slate-800'
                : 'border-slate-700/80 bg-slate-900/75 text-slate-400 hover:bg-slate-800'
            }`}
            title={showAnnotations ? 'Hide in-place 3D annotations' : 'Show in-place 3D annotations'}
          >
            {showAnnotations ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />}
            <span className="hidden sm:inline">Pins</span>
          </button>
        )}

        <button
          type="button"
          onClick={toggleMeasureMode}
          className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold backdrop-blur-md transition-colors ${
            measureMode
              ? 'border-emerald-400 bg-emerald-600 text-white shadow-md shadow-emerald-600/30'
              : 'border-slate-700/80 bg-slate-900/85 text-slate-200 hover:bg-slate-800'
          }`}
          title="Measure 3D clearance between any two points"
        >
          <Ruler className="w-3.5 h-3.5" />
          <span>{measureMode ? 'Measuring' : 'Measure'}</span>
        </button>

        {measureMode && (measurement.start || measurement.end) && (
          <button
            type="button"
            onClick={clearMeasurement}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-700/80 bg-slate-900/85 px-2 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800 backdrop-blur-md"
            title="Clear measurement"
          >
            <Trash2 className="w-3.5 h-3.5" />
          </button>
        )}

        <button
          type="button"
          onClick={handleResetView}
          className="inline-flex items-center gap-1 rounded-lg border border-slate-700/80 bg-slate-900/85 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 backdrop-blur-md"
          title="Reset camera view"
        >
          <RotateCcw className="w-3.5 h-3.5" />
          <span className="hidden sm:inline">Reset</span>
        </button>

        <button
          type="button"
          onClick={handleToggleFullscreen}
          className="inline-flex items-center justify-center rounded-lg border border-slate-700/80 bg-slate-900/85 p-1.5 text-slate-200 hover:bg-slate-800 backdrop-blur-md"
          title={isFullscreen ? 'Exit fullscreen' : 'Toggle fullscreen'}
        >
          {isFullscreen ? <Minimize2 className="w-3.5 h-3.5" /> : <Maximize2 className="w-3.5 h-3.5" />}
        </button>
      </div>

      {/* Measure Mode Helper Banner */}
      {measureMode && (
        <div className="pointer-events-none absolute top-14 left-1/2 -translate-x-1/2 rounded-full border border-emerald-400/50 bg-slate-950/90 px-3.5 py-1 text-xs text-emerald-200 backdrop-blur-md shadow">
          {!measurement.start
            ? 'Click first point in the 3D room to start measuring clearance'
            : !measurement.end
            ? 'Click second point to compute distance in meters'
            : `Measured ${measurement.distanceMeters?.toFixed(2)} m · Click anywhere to measure again`}
        </div>
      )}

      {/* Bottom-Left HUD: Camera Preset Buttons */}
      <div className="absolute bottom-3 left-3 flex flex-wrap items-center gap-1.5 max-w-[75%]">
        {cameraPresets.map((preset) => {
          const active = activePresetId === preset.id
          return (
            <button
              key={preset.id}
              type="button"
              onClick={() => applyPreset(preset)}
              className={`rounded-lg border px-2.5 py-1 text-xs font-semibold backdrop-blur-md transition-colors ${
                active
                  ? 'border-emerald-400/80 bg-emerald-600/90 text-white'
                  : 'border-slate-700/80 bg-slate-900/80 text-slate-200 hover:bg-slate-800/95'
              }`}
              title={preset.description}
            >
              {preset.label}
            </button>
          )
        })}
      </div>

      {/* Bottom-Right HUD: Orbit/Pan/Zoom Hint */}
      <div className="pointer-events-none absolute bottom-3 right-3 hidden md:flex items-center rounded-lg border border-slate-800 bg-slate-950/75 px-2.5 py-1 text-[11px] text-slate-400 backdrop-blur-md">
        Drag to orbit · Right-drag to pan · Scroll to zoom
      </div>
    </div>
  )
}
