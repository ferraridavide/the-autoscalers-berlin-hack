import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import L from 'leaflet'
import Supercluster from 'supercluster'
import {
  AlertTriangle,
  ArrowRight,
  BellRing,
  Camera,
  Check,
  Clock,
  Layers,
  Loader2,
  MapPin,
  Maximize2,
  MessageSquare,
  ScanSearch,
  Sun,
  X,
} from 'lucide-react'
import type { AuditSummary } from '../../../../api/contracts'
import type {
  GeoPoint,
  MapBounds,
  ProjectNavigationIntent,
} from '../../types'
import {
  computeReadinessScore,
  extractCityOrStreet,
  formatDeadlineCountdown,
  getStatusMeta,
  isAuditClosed,
} from '../../utils/formatters'

export type MapTileStyle = 'light' | 'streets' | 'satellite'

export interface MappedProject {
  audit: AuditSummary
  point: GeoPoint
}

export interface ProjectMapProps {
  projects: MappedProject[]
  hoveredAuditId: string | null
  selectedAuditId: string | null
  focusRequest: { auditId: string; seq: number } | null
  filterByMapBounds: boolean
  visibleInBoundsCount: number
  onHoverAudit: (auditId: string | null) => void
  onSelectPin: (auditId: string | null) => void
  onSelectProject: (auditId: string, intent?: ProjectNavigationIntent) => void
  onNudgeAudit: (auditId: string) => Promise<void>
  onToggleFilterByMapBounds: () => void
  onBoundsChange: (bounds: MapBounds) => void
}

interface TileConfig {
  label: string
  url: string
  overlayUrl?: string
  attribution: string
  maxZoom: number
  maxNativeZoom: number
}

const TILE_LAYERS: Record<MapTileStyle, TileConfig> = {
  light: {
    label: 'Light',
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}',
    overlayUrl:
      'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}',
    attribution: 'Tiles &copy; Esri',
    maxZoom: 19,
    maxNativeZoom: 16,
  },
  streets: {
    label: 'Streets',
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}',
    attribution: 'Tiles &copy; Esri',
    maxZoom: 19,
    maxNativeZoom: 18,
  },
  satellite: {
    label: 'Satellite',
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    attribution: 'Tiles &copy; Esri',
    maxZoom: 19,
    maxNativeZoom: 18,
  },
}

function buildTileLayerGroup(cfg: TileConfig): L.LayerGroup {
  const base = L.tileLayer(cfg.url, {
    attribution: cfg.attribution,
    maxZoom: cfg.maxZoom,
    maxNativeZoom: cfg.maxNativeZoom,
  })
  if (cfg.overlayUrl) {
    const labels = L.tileLayer(cfg.overlayUrl, {
      maxZoom: cfg.maxZoom,
      maxNativeZoom: cfg.maxNativeZoom,
      pane: 'overlayPane',
    })
    return L.layerGroup([base, labels])
  }
  return L.layerGroup([base])
}

interface PointFeatureProps {
  auditId: string
  urgencyRank: number
  online: boolean
  hasHighRisk: boolean
}

interface ClusterAccProps {
  maxUrgency: number
  overdueCount: number
  onlineCount: number
  highRiskCount: number
}

const DEFAULT_CENTER: [number, number] = [52.51, 13.39]
const DEFAULT_ZOOM = 11

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function getAuditUrgencyRank(audit: AuditSummary): number {
  const closed = isAuditClosed(audit.status)
  if (closed) {
    return audit.status === 'visit' ? 2 : 0
  }
  const countdown = formatDeadlineCountdown(audit.deadline_at, audit.is_overdue)
  if (
    countdown.urgency === 'overdue' ||
    audit.flags_summary.needs_site_visit ||
    audit.flags_summary.high > 0 ||
    audit.mismatch.score >= 3
  ) {
    return 3
  }
  if (
    countdown.urgency === 'critical' ||
    countdown.urgency === 'soon' ||
    audit.status === 'submitted' ||
    audit.status === 'more_requested' ||
    audit.checklist_summary.pending_retakes > 0
  ) {
    return 2
  }
  return 1
}

function getPinPalette(audit: AuditSummary): {
  fill: string
  stroke: string
  ring: string
} {
  const closed = isAuditClosed(audit.status)
  if (closed) {
    if (audit.status === 'approved') {
      return { fill: '#059669', stroke: '#ffffff', ring: 'rgba(5, 150, 105, 0.25)' }
    }
    if (audit.status === 'call') {
      return { fill: '#4f46e5', stroke: '#ffffff', ring: 'rgba(79, 70, 229, 0.25)' }
    }
    return { fill: '#e11d48', stroke: '#ffffff', ring: 'rgba(225, 29, 72, 0.25)' }
  }

  const countdown = formatDeadlineCountdown(audit.deadline_at, audit.is_overdue)
  if (
    countdown.urgency === 'overdue' ||
    audit.flags_summary.needs_site_visit ||
    audit.flags_summary.high > 0 ||
    audit.mismatch.score >= 3
  ) {
    return { fill: '#e11d48', stroke: '#ffffff', ring: 'rgba(225, 29, 72, 0.28)' }
  }
  if (
    countdown.urgency === 'critical' ||
    countdown.urgency === 'soon' ||
    audit.status === 'submitted' ||
    audit.status === 'more_requested'
  ) {
    return { fill: '#d97706', stroke: '#ffffff', ring: 'rgba(217, 119, 6, 0.28)' }
  }
  if (audit.status === 'in_progress') {
    return { fill: '#0284c7', stroke: '#ffffff', ring: 'rgba(2, 132, 199, 0.28)' }
  }
  return { fill: '#475569', stroke: '#ffffff', ring: 'rgba(71, 85, 105, 0.25)' }
}

function createClusterIcon(
  count: number,
  maxUrgency: number,
  onlineCount: number,
  highlighted: boolean
): L.DivIcon {
  const size = count >= 25 ? 48 : count >= 10 ? 42 : 36
  const palette =
    maxUrgency >= 3
      ? {
          bg: '#fff1f2',
          text: '#be123c',
          border: '#e11d48',
          halo: highlighted ? 'rgba(225, 29, 72, 0.36)' : 'rgba(225, 29, 72, 0.18)',
        }
      : maxUrgency === 2
        ? {
            bg: '#fffbeb',
            text: '#b45309',
            border: '#d97706',
            halo: highlighted ? 'rgba(217, 119, 6, 0.36)' : 'rgba(217, 119, 6, 0.18)',
          }
        : {
            bg: '#ecfdf5',
            text: '#047857',
            border: '#059669',
            halo: highlighted ? 'rgba(5, 150, 105, 0.36)' : 'rgba(5, 150, 105, 0.18)',
          }

  const onlineBadge =
    onlineCount > 0
      ? `<span style="position:absolute;top:-2px;right:-2px;width:10px;height:10px;border-radius:9999px;background:#10b981;border:2px solid #ffffff;box-shadow:0 1px 2px rgba(15,23,42,0.2);"></span>`
      : ''

  const ringWidth = highlighted ? 7 : 5

  const html = `
    <div class="rsc-map-cluster" style="
      position:relative;
      width:${size}px;
      height:${size}px;
      background:${palette.bg};
      color:${palette.text};
      border:2px solid ${palette.border};
      box-shadow:0 0 0 ${ringWidth}px ${palette.halo}, 0 4px 12px rgba(15,23,42,0.14);
      font-size:${count >= 100 ? 11 : 12.5}px;
      transform:${highlighted ? 'scale(1.12)' : 'scale(1)'};
    ">
      <span>${count}</span>
      ${onlineBadge}
    </div>
  `

  return L.divIcon({
    html,
    className: 'rsc-leaflet-icon',
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
  })
}

function createPinIcon(
  audit: AuditSummary,
  isActive: boolean
): L.DivIcon {
  const palette = getPinPalette(audit)
  const isOnline = audit.session_state.homeowner_online
  const street = extractCityOrStreet(audit.address).street
  const shortStreet = street.length > 22 ? `${street.slice(0, 21)}…` : street
  const kwp = audit.property_metadata?.roof?.estimated_pv_capacity_kwp

  const pulseHtml = isOnline
    ? `<span class="rsc-pulse-ring" style="position:absolute;left:50%;top:14px;width:24px;height:24px;margin-left:-12px;margin-top:-12px;border-radius:9999px;background:rgba(16,185,129,0.42);pointer-events:none;"></span>`
    : ''

  const labelHtml = isActive
    ? `<div style="position:absolute;bottom:36px;left:50%;transform:translateX(-50%);white-space:nowrap;background:#0f172a;color:#ffffff;font-size:11px;font-weight:600;padding:3px 8px;border-radius:7px;box-shadow:0 6px 16px rgba(15,23,42,0.22);pointer-events:none;border:1px solid rgba(255,255,255,0.12);">
        ${escapeHtml(shortStreet)}${typeof kwp === 'number' && kwp > 0 ? ` · <span style="color:#6ee7b7">${kwp.toFixed(1)} kWp</span>` : ''}
      </div>`
    : ''

  const activeHalo = isActive
    ? `<span style="position:absolute;left:50%;top:14px;width:30px;height:30px;margin-left:-15px;margin-top:-15px;border-radius:9999px;background:${palette.ring};border:1.5px solid ${palette.fill};pointer-events:none;"></span>`
    : ''

  const onlineDot = isOnline
    ? `<circle cx="15" cy="14" r="4.2" fill="#10b981" stroke="#ffffff" stroke-width="1.6" />`
    : `<circle cx="15" cy="14" r="3.8" fill="#ffffff" fill-opacity="0.92" />`

  const html = `
    <div class="rsc-map-pin ${isActive ? 'rsc-map-pin-active' : ''}" style="position:relative;width:30px;height:36px;">
      ${labelHtml}
      ${pulseHtml}
      ${activeHalo}
      <svg width="30" height="36" viewBox="0 0 30 36" fill="none" xmlns="http://www.w3.org/2000/svg" style="display:block;filter:drop-shadow(0 3px 5px rgba(15,23,42,0.24));">
        <path d="M15 2C8.373 2 3 7.373 3 14C3 22.25 13.4 32.5 14.3 33.36C14.69 33.74 15.31 33.74 15.7 33.36C16.6 32.5 27 22.25 27 14C27 7.373 21.627 2 15 2Z" fill="${palette.fill}" stroke="${palette.stroke}" stroke-width="2" />
        ${onlineDot}
      </svg>
    </div>
  `

  return L.divIcon({
    html,
    className: 'rsc-leaflet-icon',
    iconSize: [30, 36],
    iconAnchor: [15, 34],
  })
}

function resolvePreviewSuggestion(audit: AuditSummary): {
  label: string
  cls: string
} {
  if (audit.mismatch.suggestion === 'visit') {
    return {
      label: 'Site Visit',
      cls: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20',
    }
  }
  if (audit.mismatch.suggestion === 'call') {
    return {
      label: 'Call',
      cls: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-600/20',
    }
  }
  const { total_points, completed_points } = audit.checklist_summary
  const canSuggestApprove =
    audit.status !== 'approved' &&
    total_points > 0 &&
    completed_points >= total_points
  if (canSuggestApprove) {
    return {
      label: 'Approve',
      cls: 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-600/20',
    }
  }
  return {
    label: 'Mismatch',
    cls: 'bg-slate-100 text-slate-600 ring-1 ring-inset ring-slate-500/15',
  }
}

interface PinMarkerRecord {
  marker: L.Marker
  audit: AuditSummary
  urgencyRank: number
  isActive: boolean
}

interface ClusterMarkerRecord {
  marker: L.Marker
  count: number
  maxUrgency: number
  onlineCount: number
  leafAuditIds: Set<string>
  isHighlighted: boolean
}

export function ProjectMap({
  projects,
  hoveredAuditId,
  selectedAuditId,
  focusRequest,
  filterByMapBounds,
  visibleInBoundsCount,
  onHoverAudit,
  onSelectPin,
  onSelectProject,
  onNudgeAudit,
  onToggleFilterByMapBounds,
  onBoundsChange,
}: ProjectMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const mapRef = useRef<L.Map | null>(null)
  const tileLayerRef = useRef<L.LayerGroup | null>(null)
  const markerLayerRef = useRef<L.LayerGroup | null>(null)
  const pinMarkersRef = useRef<Map<string, PinMarkerRecord>>(new Map())
  const clusterMarkersRef = useRef<Map<number, ClusterMarkerRecord>>(new Map())
  const hasAutoFittedRef = useRef(false)

  const hoveredAuditIdRef = useRef<string | null>(hoveredAuditId)
  const selectedAuditIdRef = useRef<string | null>(selectedAuditId)
  hoveredAuditIdRef.current = hoveredAuditId
  selectedAuditIdRef.current = selectedAuditId

  const [tileStyle, setTileStyle] = useState<MapTileStyle>('light')
  const [viewportState, setViewportState] = useState<{
    bbox: [number, number, number, number]
    zoom: number
  }>({
    bbox: [12.9, 52.3, 13.8, 52.7],
    zoom: DEFAULT_ZOOM,
  })
  const [clusterSummary, setClusterSummary] = useState<{
    clusters: number
    pins: number
  }>({ clusters: 0, pins: 0 })
  const [nudgingPreview, setNudgingPreview] = useState(false)
  const [nudgePreviewSent, setNudgePreviewSent] = useState(false)

  // Stable callback refs to avoid rebuilding map listeners
  const onBoundsChangeRef = useRef(onBoundsChange)
  const onSelectPinRef = useRef(onSelectPin)
  const onHoverAuditRef = useRef(onHoverAudit)
  onBoundsChangeRef.current = onBoundsChange
  onSelectPinRef.current = onSelectPin
  onHoverAuditRef.current = onHoverAudit

  const projectById = useMemo(() => {
    const map = new Map<string, MappedProject>()
    for (const p of projects) {
      map.set(p.audit.audit_id, p)
    }
    return map
  }, [projects])

  // Build Supercluster index whenever projects change
  const clusterIndex = useMemo(() => {
    const sc = new Supercluster<PointFeatureProps, ClusterAccProps>({
      radius: 52,
      maxZoom: 16,
      minPoints: 2,
      map: (props) => ({
        maxUrgency: props.urgencyRank,
        overdueCount: props.urgencyRank === 3 ? 1 : 0,
        onlineCount: props.online ? 1 : 0,
        highRiskCount: props.hasHighRisk ? 1 : 0,
      }),
      reduce: (acc, props) => {
        acc.maxUrgency = Math.max(acc.maxUrgency, props.maxUrgency)
        acc.overdueCount += props.overdueCount
        acc.onlineCount += props.onlineCount
        acc.highRiskCount += props.highRiskCount
      },
    })

    const features: Parameters<typeof sc.load>[0] = projects.map(
      ({ audit, point }) => ({
        type: 'Feature',
        properties: {
          auditId: audit.audit_id,
          urgencyRank: getAuditUrgencyRank(audit),
          online: audit.session_state.homeowner_online,
          hasHighRisk:
            audit.mismatch.score >= 3 ||
            audit.flags_summary.high > 0 ||
            audit.flags_summary.needs_site_visit,
        },
        geometry: {
          type: 'Point',
          coordinates: [point.lng, point.lat],
        },
      })
    )

    sc.load(features)
    return sc
  }, [projects])

  const syncViewportFromMap = useCallback((map: L.Map) => {
    const bounds = map.getBounds()
    const south = bounds.getSouth()
    const north = bounds.getNorth()
    const west = bounds.getWest()
    const east = bounds.getEast()
    const zoom = Math.round(map.getZoom())
    setViewportState({ bbox: [west, south, east, north], zoom })
    onBoundsChangeRef.current({ north, south, east, west })
  }, [])

  const fitAllProjects = useCallback(
    (animate = true) => {
      const map = mapRef.current
      if (!map || projects.length === 0) return

      if (projects.length === 1) {
        const { lat, lng } = projects[0].point
        map.setView([lat, lng], 14, { animate })
        return
      }

      const latLngs = projects.map(
        (p): [number, number] => [p.point.lat, p.point.lng]
      )
      const bounds = L.latLngBounds(latLngs)
      map.fitBounds(bounds, {
        padding: [56, 56],
        maxZoom: 14,
        animate,
      })
    },
    [projects]
  )

  // Initialize Leaflet map + ResizeObserver + clean unmount
  useEffect(() => {
    const el = containerRef.current
    if (!el) return

    const map = L.map(el, {
      center: DEFAULT_CENTER,
      zoom: DEFAULT_ZOOM,
      zoomControl: false,
      attributionControl: true,
      preferCanvas: false,
    })

    L.control.zoom({ position: 'bottomright' }).addTo(map)

    const tileLayer = buildTileLayerGroup(TILE_LAYERS.light).addTo(map)

    const markerLayer = L.layerGroup().addTo(map)

    mapRef.current = map
    tileLayerRef.current = tileLayer
    markerLayerRef.current = markerLayer

    const handleMoveOrZoom = () => syncViewportFromMap(map)
    const handleMapClick = () => onSelectPinRef.current(null)

    map.on('moveend', handleMoveOrZoom)
    map.on('zoomend', handleMoveOrZoom)
    map.on('click', handleMapClick)

    // Initial viewport sync
    syncViewportFromMap(map)

    // Handle container resize (Split / Map / List toggle or sidebar collapse)
    let rafId = 0
    const resizeObserver = new ResizeObserver(() => {
      if (rafId) cancelAnimationFrame(rafId)
      rafId = requestAnimationFrame(() => {
        if (mapRef.current) {
          mapRef.current.invalidateSize({ animate: false })
          syncViewportFromMap(mapRef.current)
        }
      })
    })
    resizeObserver.observe(el)

    return () => {
      if (rafId) cancelAnimationFrame(rafId)
      resizeObserver.disconnect()
      map.off('moveend', handleMoveOrZoom)
      map.off('zoomend', handleMoveOrZoom)
      map.off('click', handleMapClick)
      markerLayer.clearLayers()
      pinMarkersRef.current.clear()
      clusterMarkersRef.current.clear()
      map.remove()
      mapRef.current = null
      tileLayerRef.current = null
      markerLayerRef.current = null
      hasAutoFittedRef.current = false
    }
  }, [syncViewportFromMap])

  // Switch map tile layer dynamically
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const cfg = TILE_LAYERS[tileStyle]
    if (tileLayerRef.current) {
      map.removeLayer(tileLayerRef.current)
    }
    const nextLayer = buildTileLayerGroup(cfg).addTo(map)
    tileLayerRef.current = nextLayer
  }, [tileStyle])

  // Auto-fit bounds once when projects first arrive
  useEffect(() => {
    if (projects.length === 0) return
    if (hasAutoFittedRef.current) return
    hasAutoFittedRef.current = true
    fitAllProjects(false)
  }, [projects, fitAllProjects])

  // Fly to explicitly focused project from card "Locate" action
  useEffect(() => {
    if (!focusRequest) return
    const map = mapRef.current
    const target = projectById.get(focusRequest.auditId)
    if (!map || !target) return
    const targetZoom = Math.max(map.getZoom(), 14)
    map.flyTo([target.point.lat, target.point.lng], targetZoom, {
      duration: 0.45,
    })
  }, [focusRequest, projectById])

  // Rebuild Supercluster markers & individual project pins ONLY on data/viewport changes
  useEffect(() => {
    const map = mapRef.current
    const layer = markerLayerRef.current
    if (!map || !layer) return

    layer.clearLayers()
    pinMarkersRef.current.clear()
    clusterMarkersRef.current.clear()

    // Pad bbox slightly so markers near the viewport edge stay visible while panning
    const [west, south, east, north] = viewportState.bbox
    const latPad = Math.max(0.02, (north - south) * 0.18)
    const lngPad = Math.max(0.02, (east - west) * 0.18)
    const paddedBbox: [number, number, number, number] = [
      Math.max(-180, west - lngPad),
      Math.max(-85, south - latPad),
      Math.min(180, east + lngPad),
      Math.min(85, north + latPad),
    ]

    const features = clusterIndex.getClusters(paddedBbox, viewportState.zoom)
    const currentHoverId = hoveredAuditIdRef.current
    const currentSelectedId = selectedAuditIdRef.current
    let clusterCount = 0
    let pinCount = 0

    for (const feature of features) {
      const [lng, lat] = feature.geometry.coordinates
      const props = feature.properties

      if ('cluster' in props) {
        clusterCount += 1
        const clusterId = props.cluster_id
        const leafAuditIds = new Set<string>()
        try {
          const leaves = clusterIndex.getLeaves(clusterId, 100)
          for (const leaf of leaves) {
            leafAuditIds.add(leaf.properties.auditId)
          }
        } catch {
          // Ignore leaf lookup error for edge cluster IDs
        }

        const containsHovered = Boolean(
          currentHoverId && leafAuditIds.has(currentHoverId)
        )

        const icon = createClusterIcon(
          props.point_count,
          props.maxUrgency,
          props.onlineCount,
          containsHovered
        )

        const marker = L.marker([lat, lng], {
          icon,
          zIndexOffset: containsHovered ? 900 : 300 + props.maxUrgency * 50,
        })

        marker.on('click', (ev) => {
          L.DomEvent.stopPropagation(ev)
          const expansionZoom = Math.min(
            clusterIndex.getClusterExpansionZoom(clusterId),
            17
          )
          map.flyTo([lat, lng], expansionZoom, { duration: 0.45 })
        })

        marker.addTo(layer)
        clusterMarkersRef.current.set(clusterId, {
          marker,
          count: props.point_count,
          maxUrgency: props.maxUrgency,
          onlineCount: props.onlineCount,
          leafAuditIds,
          isHighlighted: containsHovered,
        })
      } else {
        pinCount += 1
        const mapped = projectById.get(props.auditId)
        if (!mapped) continue
        const { audit } = mapped
        const isActive =
          currentHoverId === audit.audit_id ||
          currentSelectedId === audit.audit_id

        const icon = createPinIcon(audit, isActive)
        const marker = L.marker([lat, lng], {
          icon,
          zIndexOffset: isActive ? 1100 : props.urgencyRank * 100,
        })

        marker.on('mouseover', () => {
          onHoverAuditRef.current(audit.audit_id)
        })
        marker.on('mouseout', () => {
          onHoverAuditRef.current(null)
        })
        marker.on('click', (ev) => {
          L.DomEvent.stopPropagation(ev)
          onSelectPinRef.current(audit.audit_id)
          if (map.getZoom() < 12) {
            map.flyTo([lat, lng], 13, { duration: 0.4 })
          } else {
            map.panTo([lat, lng], { animate: true, duration: 0.3 })
          }
        })

        marker.addTo(layer)
        pinMarkersRef.current.set(audit.audit_id, {
          marker,
          audit,
          urgencyRank: props.urgencyRank,
          isActive,
        })
      }
    }

    setClusterSummary({ clusters: clusterCount, pins: pinCount })
  }, [clusterIndex, viewportState, projectById])

  // Update hovered/selected marker visuals in-place (no DOM teardown, preserves clicks & pulse animations)
  useEffect(() => {
    for (const [auditId, record] of pinMarkersRef.current) {
      const nextActive =
        hoveredAuditId === auditId || selectedAuditId === auditId
      if (record.isActive !== nextActive) {
        record.isActive = nextActive
        record.marker.setIcon(createPinIcon(record.audit, nextActive))
        record.marker.setZIndexOffset(
          nextActive ? 1100 : record.urgencyRank * 100
        )
      }
    }

    for (const record of clusterMarkersRef.current.values()) {
      const nextHighlighted = Boolean(
        hoveredAuditId && record.leafAuditIds.has(hoveredAuditId)
      )
      if (record.isHighlighted !== nextHighlighted) {
        record.isHighlighted = nextHighlighted
        record.marker.setIcon(
          createClusterIcon(
            record.count,
            record.maxUrgency,
            record.onlineCount,
            nextHighlighted
          )
        )
        record.marker.setZIndexOffset(
          nextHighlighted ? 900 : 300 + record.maxUrgency * 50
        )
      }
    }
  }, [hoveredAuditId, selectedAuditId])

  // Reset preview nudge state when selected pin changes
  useEffect(() => {
    setNudgePreviewSent(false)
    setNudgingPreview(false)
  }, [selectedAuditId])

  const previewProject = selectedAuditId
    ? projectById.get(selectedAuditId) ?? null
    : null

  async function handlePreviewNudge(auditId: string) {
    if (nudgingPreview) return
    setNudgingPreview(true)
    try {
      await onNudgeAudit(auditId)
      setNudgePreviewSent(true)
      window.setTimeout(() => setNudgePreviewSent(false), 2600)
    } finally {
      setNudgingPreview(false)
    }
  }

  return (
    <div className="relative isolate z-0 h-full w-full overflow-hidden bg-slate-100">
      {/* Leaflet Canvas */}
      <div ref={containerRef} className="h-full w-full z-0" />

      {/* Top-Left Floating Controls: Map Bounds Filter Toggle */}
      <div className="pointer-events-none absolute top-3 left-3 z-[400] flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={onToggleFilterByMapBounds}
          aria-pressed={filterByMapBounds}
          className={`pointer-events-auto inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold shadow-sm backdrop-blur-md transition-all ${
            filterByMapBounds
              ? 'border-emerald-500 bg-emerald-600 text-white shadow-emerald-900/15 hover:bg-emerald-700'
              : 'border-slate-200/90 bg-white/95 text-slate-700 hover:border-slate-300 hover:bg-white hover:text-slate-900'
          }`}
        >
          <ScanSearch className="h-3.5 w-3.5" />
          <span>Filter List by Map Area</span>
          {filterByMapBounds && (
            <span className="rsc-num ml-0.5 rounded-full bg-white/20 px-1.5 py-0.25 text-[10px] font-bold">
              {visibleInBoundsCount}
            </span>
          )}
        </button>

        {/* Live map telemetry chip */}
        <div className="pointer-events-auto hidden items-center gap-1.5 rounded-lg border border-slate-200/80 bg-white/90 px-2.5 py-1.5 text-[11px] font-medium text-slate-600 shadow-xs backdrop-blur-md sm:inline-flex">
          <MapPin className="h-3 w-3 text-emerald-600" />
          <span className="rsc-num font-semibold text-slate-800">
            {projects.length}
          </span>
          <span>project{projects.length === 1 ? '' : 's'}</span>
          {clusterSummary.clusters > 0 && (
            <>
              <span className="text-slate-300">·</span>
              <span className="rsc-num text-slate-500">
                {clusterSummary.clusters} cluster{clusterSummary.clusters === 1 ? '' : 's'}
              </span>
            </>
          )}
        </div>
      </div>

      {/* Top-Right Floating Controls: Fit All + Tile Switcher */}
      <div className="pointer-events-none absolute top-3 right-3 z-[400] flex items-center gap-2">
        <button
          type="button"
          onClick={() => fitAllProjects(true)}
          disabled={projects.length === 0}
          title="Fit all filtered projects in view"
          className="pointer-events-auto inline-flex items-center gap-1.5 rounded-lg border border-slate-200/90 bg-white/95 px-2.5 py-1.5 text-xs font-semibold text-slate-700 shadow-sm backdrop-blur-md transition-colors hover:border-slate-300 hover:bg-white hover:text-slate-900 disabled:opacity-45"
        >
          <Maximize2 className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">Fit All</span>
        </button>

        <div
          role="group"
          aria-label="Map tile style"
          className="pointer-events-auto inline-flex items-center rounded-lg border border-slate-200/90 bg-white/95 p-0.5 shadow-sm backdrop-blur-md"
        >
          <Layers className="mx-1.5 h-3.5 w-3.5 text-slate-400 hidden md:block" />
          {(Object.keys(TILE_LAYERS) as MapTileStyle[]).map((styleKey) => {
            const active = tileStyle === styleKey
            return (
              <button
                key={styleKey}
                type="button"
                onClick={() => setTileStyle(styleKey)}
                aria-pressed={active}
                className={`rounded-md px-2 py-1 text-[11px] font-semibold transition-colors ${
                  active
                    ? 'bg-slate-900 text-white'
                    : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                {TILE_LAYERS[styleKey].label}
              </button>
            )
          })}
        </div>
      </div>

      {/* Bottom-Left Rich Floating Preview Card (when a pin is clicked) */}
      {previewProject && (
        <div className="rsc-fade-in absolute bottom-3.5 left-3.5 z-[450] w-[calc(100%-4.5rem)] max-w-[360px] rounded-2xl border border-slate-200/90 bg-white/98 p-4 shadow-xl shadow-slate-900/12 backdrop-blur-md">
          {(() => {
            const { audit, point } = previewProject
            const parsed = extractCityOrStreet(audit.address)
            const statusMeta = getStatusMeta(audit.status, audit.is_overdue)
            const closed = isAuditClosed(audit.status)
            const countdown = formatDeadlineCountdown(
              audit.deadline_at,
              audit.is_overdue
            )
            const readiness = computeReadinessScore(audit)
            const suggestion = resolvePreviewSuggestion(audit)
            const {
              completed_points,
              total_points,
              pending_retakes,
              conflict_points,
            } = audit.checklist_summary
            const pct =
              total_points > 0
                ? Math.min(100, Math.round((completed_points / total_points) * 100))
                : 0
            const roofKwp =
              audit.property_metadata?.roof?.estimated_pv_capacity_kwp
            const isOnline = audit.session_state.homeowner_online

            return (
              <div className="space-y-3">
                {/* Header */}
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span
                        className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${statusMeta.badgeClass}`}
                      >
                        <span
                          className={`h-1.5 w-1.5 rounded-full ${statusMeta.dotClass}`}
                        />
                        {statusMeta.label}
                      </span>
                      {!closed && (
                        <span
                          className={`rsc-num inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                            countdown.urgency === 'overdue'
                              ? 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-600/20'
                              : countdown.urgency === 'critical'
                                ? 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-600/20'
                                : 'bg-slate-100 text-slate-600'
                          }`}
                        >
                          <Clock className="h-2.5 w-2.5" />
                          {countdown.label}
                        </span>
                      )}
                    </div>
                    <h4 className="mt-1.5 truncate text-sm font-bold text-slate-900">
                      {parsed.street}
                    </h4>
                    <p className="truncate text-xs text-slate-500">
                      {[point.district, point.city ?? parsed.city]
                        .filter(Boolean)
                        .join(', ') || audit.address}
                    </p>
                  </div>

                  <button
                    type="button"
                    onClick={() => onSelectPin(null)}
                    aria-label="Close map preview"
                    className="rounded-lg p-1 text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>

                {/* Homeowner row */}
                <div className="flex items-center justify-between gap-2 rounded-lg bg-slate-50 px-2.5 py-1.5 text-xs">
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        isOnline
                          ? 'bg-emerald-500 animate-pulse'
                          : 'bg-slate-300'
                      }`}
                    />
                    <span className="truncate font-semibold text-slate-800">
                      {audit.homeowner_name || 'Homeowner'}
                    </span>
                    <span className="truncate text-slate-500">
                      {audit.homeowner_phone}
                    </span>
                  </div>
                  {isOnline && (
                    <span className="shrink-0 text-[10px] font-semibold text-emerald-700">
                      Online
                    </span>
                  )}
                </div>

                {/* Progress bar + chips */}
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="rsc-num font-semibold text-slate-700">
                      Checklist: {completed_points}/{total_points} ({pct}%)
                    </span>
                    <div className="flex items-center gap-1.5">
                      {pending_retakes > 0 && (
                        <span className="rsc-num inline-flex items-center gap-0.5 text-amber-700 font-semibold">
                          <Camera className="h-3 w-3" />
                          {pending_retakes}
                        </span>
                      )}
                      {conflict_points > 0 && (
                        <span className="rsc-num inline-flex items-center gap-0.5 text-rose-700 font-semibold">
                          <AlertTriangle className="h-3 w-3" />
                          {conflict_points}
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                    <div
                      className={`h-full rounded-full ${
                        conflict_points > 0
                          ? 'bg-rose-500'
                          : pct >= 100
                            ? 'bg-emerald-500'
                            : 'bg-sky-500'
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>

                {/* Metric Chips */}
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="rsc-num inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-800">
                    Readiness {readiness}/100
                  </span>
                  <span
                    className={`rsc-num inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-semibold ${suggestion.cls}`}
                  >
                    {suggestion.label} · {audit.mismatch.score.toFixed(1)}
                  </span>
                  {typeof roofKwp === 'number' && roofKwp > 0 && (
                    <span className="rsc-num inline-flex items-center gap-1 rounded-md bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800 ring-1 ring-inset ring-emerald-600/15">
                      <Sun className="h-3 w-3 text-amber-500" />
                      {roofKwp.toFixed(1)} kWp
                    </span>
                  )}
                </div>

                {/* CTA Footer */}
                <div className="flex items-center gap-2 pt-0.5">
                  <button
                    type="button"
                    onClick={() => onSelectProject(audit.audit_id)}
                    className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-2 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-emerald-700"
                  >
                    <span>Inspect Project</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>

                  <button
                    type="button"
                    onClick={() =>
                      onSelectProject(audit.audit_id, { tab: 'conversation' })
                    }
                    title="Open agent conversation"
                    className="inline-flex items-center justify-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs font-semibold text-slate-700 transition-colors hover:border-slate-300 hover:bg-slate-50"
                  >
                    <MessageSquare className="h-3.5 w-3.5" />
                    <span>Chat</span>
                  </button>

                  {!closed && (
                    <button
                      type="button"
                      disabled={nudgingPreview}
                      onClick={() => void handlePreviewNudge(audit.audit_id)}
                      title="Nudge homeowner"
                      className={`inline-flex items-center justify-center rounded-lg border p-2 text-xs font-semibold transition-colors disabled:opacity-60 ${
                        nudgePreviewSent
                          ? 'border-emerald-300 bg-emerald-50 text-emerald-700'
                          : 'border-slate-200 bg-white text-slate-700 hover:border-amber-300 hover:bg-amber-50 hover:text-amber-800'
                      }`}
                    >
                      {nudgingPreview ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : nudgePreviewSent ? (
                        <Check className="h-3.5 w-3.5" />
                      ) : (
                        <BellRing className="h-3.5 w-3.5" />
                      )}
                    </button>
                  )}
                </div>
              </div>
            )
          })()}
        </div>
      )}

      {/* Bottom-Left Sleek Legend Overlay (hidden while preview card is open) */}
      {!previewProject && (
        <div className="pointer-events-auto absolute bottom-3.5 left-3.5 z-[400] flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-slate-200/90 bg-white/92 px-3 py-1.5 text-[11px] font-medium text-slate-600 shadow-sm backdrop-blur-md">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-rose-600" />
            Overdue / High Risk
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-600" />
            Due Soon / Review
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-sky-600" />
            In Progress
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-600" />
            Approved
          </span>
          <span className="hidden items-center gap-1.5 sm:inline-flex">
            <span className="h-2 w-2 rounded-full bg-emerald-500 animate-pulse" />
            Online
          </span>
        </div>
      )}
    </div>
  )
}
