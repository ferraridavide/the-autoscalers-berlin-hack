import { useCallback, useEffect, useRef, useState } from 'react'
import {
  AlertCircle,
  Building2,
  Compass,
  Layers,
  Loader2,
  RefreshCw,
  Ruler,
  Satellite,
  Sparkles,
  Sun,
  Zap,
} from 'lucide-react'
import { getApiMode, getStoredAuthToken, notifyUnauthorized } from '../../../../api'
import type { AuditDetail, PropertyMetadata } from '../../../../api/contracts'

export interface SolarPropertyCardProps {
  auditId?: string
  metadata?: PropertyMetadata | null
  address?: string
}

function formatRoofShape(shape?: string | null): string {
  if (!shape) return 'Unknown'
  return shape
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (char) => char.toUpperCase())
}

function formatCompass(azimuthDeg: number | null | undefined): string {
  if (azimuthDeg == null || !Number.isFinite(azimuthDeg)) return '—'
  const dirs = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']
  const idx = Math.round((((azimuthDeg % 360) + 360) % 360) / 45) % 8
  return `${dirs[idx]} · ${Math.round(azimuthDeg)}°`
}

function formatProviderLabel(provider?: string | null): string {
  if (!provider) return 'Aerial Imagery'
  if (provider === 'berlin_gdi_truedop_2024') return 'Berlin TrueDOP 2024'
  if (provider === 'esri_world_imagery') return 'Esri World Imagery'
  return provider.replace(/_/g, ' ')
}

function formatSourceChip(src: string): string {
  switch (src) {
    case 'germany_lod2_3d_roof':
      return '3D LoD2 Roof'
    case 'berlin_gdi_alkis_wfs':
      return 'Berlin ALKIS'
    case 'berlin_gdi_ua_gebaeudehoehen':
      return 'Berlin Heights'
    case 'berlin_gdi_truedop_2024':
      return 'TrueDOP 20cm'
    case 'eu_jrc_pvgis_v5_3':
      return 'EU PVGIS'
    case 'google_solar_api':
      return 'Google Solar'
    case 'osm_nominatim':
      return 'OSM'
    case 'esri_world_imagery':
      return 'Esri Aerial'
    default:
      return src.replace(/_/g, ' ')
  }
}

function formatNumber(val: number | null | undefined, digits = 0): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return val.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function RoofPitchDiagram({ pitchDeg }: { pitchDeg: number }) {
  const clamped = Math.max(0, Math.min(60, pitchDeg))
  const rad = (clamped * Math.PI) / 180
  const baseX1 = 12
  const baseX2 = 84
  const baseY = 52
  const run = 56
  const rise = Math.tan(rad) * run
  const clampedRise = Math.min(38, rise)
  const apexX = baseX1 + run
  const apexY = baseY - clampedRise

  // Small angle arc from horizontal to roof line
  const arcRadius = 22
  const arcEndX = baseX1 + Math.cos(rad) * arcRadius
  const arcEndY = baseY - Math.sin(rad) * arcRadius

  return (
    <svg
      viewBox="0 0 96 62"
      className="h-14 w-24 shrink-0"
      aria-label={`Roof pitch ${pitchDeg} degrees`}
    >
      {/* Subtle ground/eave baseline */}
      <line
        x1={baseX1 - 4}
        y1={baseY}
        x2={baseX2}
        y2={baseY}
        stroke="#cbd5e1"
        strokeWidth="1.5"
        strokeDasharray="3 2"
      />
      {/* Roof triangle fill */}
      <polygon
        points={`${baseX1},${baseY} ${apexX},${apexY} ${apexX},${baseY}`}
        fill="rgba(16, 185, 129, 0.10)"
      />
      {/* Roof slope beam */}
      <line
        x1={baseX1}
        y1={baseY}
        x2={apexX}
        y2={apexY}
        stroke="#059669"
        strokeWidth="2.5"
        strokeLinecap="round"
      />
      {/* Angle arc */}
      {clamped > 2 && (
        <path
          d={`M ${baseX1 + arcRadius} ${baseY} A ${arcRadius} ${arcRadius} 0 0 0 ${arcEndX} ${arcEndY}`}
          fill="none"
          stroke="#10b981"
          strokeWidth="1.5"
        />
      )}
      {/* Vertex dot */}
      <circle cx={baseX1} cy={baseY} r="2.5" fill="#059669" />
    </svg>
  )
}

export function SolarPropertyCard({ auditId, metadata, address }: SolarPropertyCardProps) {
  const [localMetadata, setLocalMetadata] = useState<PropertyMetadata | null>(metadata ?? null)
  const [enriching, setEnriching] = useState(false)
  const [enrichError, setEnrichError] = useState<string | null>(null)
  const autoTriedIdsRef = useRef<Set<string>>(new Set())

  useEffect(() => {
    setLocalMetadata(metadata ?? null)
    setEnrichError(null)
  }, [auditId, metadata])

  const triggerEnrich = useCallback(async () => {
    if (!auditId || enriching) return
    setEnriching(true)
    setEnrichError(null)
    try {
      const apiBase = ((import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '').replace(
        /\/$/,
        ''
      )
      const token = getStoredAuthToken()
      const res = await fetch(`${apiBase}/api/v1/audits/${encodeURIComponent(auditId)}/property/enrich`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ fetch_imagery: true }),
      })
      if (res.status === 401) {
        notifyUnauthorized()
      }
      if (!res.ok) {
        throw new Error(`Enrichment failed (${res.status})`)
      }
      const updated = (await res.json()) as AuditDetail
      if (updated.property_metadata) {
        setLocalMetadata(updated.property_metadata)
      }
    } catch (err) {
      setEnrichError(err instanceof Error ? err.message : 'Failed to run roof analysis')
    } finally {
      setEnriching(false)
    }
  }, [auditId, enriching])

  const activeMetadata = localMetadata ?? metadata ?? null

  // Automatically enrich older/pending audits once when opened in live mode
  useEffect(() => {
    if (!auditId || enriching) return
    if (getApiMode() !== 'live') return
    if (activeMetadata && activeMetadata.status !== 'pending') return
    if (autoTriedIdsRef.current.has(auditId)) return
    autoTriedIdsRef.current.add(auditId)
    void triggerEnrich()
  }, [activeMetadata, auditId, enriching, triggerEnrich])

  if (!activeMetadata || activeMetadata.status === 'pending') {
    return (
      <section className="rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sun className="h-4 w-4 text-slate-400" />
            <h3 className="text-sm font-semibold text-slate-900">Solar &amp; Roof Intelligence</h3>
          </div>
          {auditId && getApiMode() === 'live' && (
            <button
              type="button"
              onClick={() => void triggerEnrich()}
              disabled={enriching}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-60"
            >
              {enriching ? (
                <Loader2 className="h-3 w-3 animate-spin text-emerald-600" />
              ) : (
                <RefreshCw className="h-3 w-3 text-emerald-600" />
              )}
              {enriching ? 'Analyzing...' : 'Analyze Roof'}
            </button>
          )}
        </div>
        <div className="mt-4 rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-5 text-center">
          <p className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-700">
            {enriching && <Loader2 className="h-3.5 w-3.5 animate-spin text-emerald-600" />}
            {enriching
              ? 'Fetching 3D LoD2 roof geometry, orthophoto & solar yield...'
              : 'Roof geometry & solar potential analysis is pending'}
          </p>
          <p className="mt-1 text-[11px] text-slate-500">
            {address
              ? `Metrics for ${address} will populate automatically from Berlin open data & 3D LoD2.`
              : 'PV capacity, roof pitch, and annual yield will populate once ready.'}
          </p>
          {enrichError && (
            <p className="mt-2 text-[11px] font-medium text-rose-600">{enrichError}</p>
          )}
        </div>
      </section>
    )
  }

  if (activeMetadata.status === 'failed' || (!activeMetadata.roof && !activeMetadata.solar)) {
    return (
      <section className="rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sun className="h-4 w-4 text-slate-400" />
            <h3 className="text-sm font-semibold text-slate-900">Solar &amp; Roof Intelligence</h3>
          </div>
          <div className="flex items-center gap-1.5">
            {auditId && getApiMode() === 'live' && (
              <button
                type="button"
                onClick={() => void triggerEnrich()}
                disabled={enriching}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-60"
              >
                {enriching ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <RefreshCw className="h-3 w-3" />
                )}
                Retry
              </button>
            )}
            <span className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
              <AlertCircle className="h-3 w-3 text-slate-400" />
              Unavailable
            </span>
          </div>
        </div>
        <div className="mt-4 rounded-lg border border-slate-200/80 bg-slate-50 px-3.5 py-3 text-xs text-slate-600">
          Satellite roof and solar irradiance metadata could not be retrieved for this property.
          Verify roof measurements from homeowner photos or during site assessment.
        </div>
      </section>
    )
  }

  const roof = activeMetadata.roof
  const solar = activeMetadata.solar
  const imagery = activeMetadata.imagery

  const trueArea = roof?.true_roof_area_m2 ?? null
  const usableArea = roof?.usable_pv_area_m2 ?? null
  const flatFootprint = roof?.flat_footprint_m2 ?? null
  const pitch = roof?.roof_pitch_deg ?? null
  const pitchIsAssumed = roof?.pitch_is_assumed ?? true
  const dominantAzimuth = roof?.dominant_azimuth_deg ?? null
  const capacityKwp = roof?.estimated_pv_capacity_kwp ?? null
  const maxPanels = roof?.max_panel_count ?? null
  const annualYield = solar?.annual_yield_kwh_per_kwp ?? null
  const annualGenKwh = solar?.estimated_annual_generation_kwh ?? null
  const buildingHeight = roof?.building_height_m ?? null
  const floors = roof?.floors_above_ground ?? null
  const nearestNeighbour = roof?.nearest_neighbour_m ?? null
  const segments = roof?.segments ?? []
  const dataSources = activeMetadata.data_sources ?? []

  // Resolve error margins from backend (with provenance-aware fallback for cached audits)
  const hasGoogleSolar = dataSources.includes('google_solar_api')
  const hasLod2 = dataSources.includes('germany_lod2_3d_roof') || segments.length > 0
  const pitchErrorDeg =
    roof?.pitch_error_deg ??
    (pitchIsAssumed ? 15 : hasGoogleSolar ? 2 : hasLod2 ? 3 : 2)
  const roofAreaErrorPct =
    roof?.roof_area_error_pct ??
    (pitchIsAssumed ? 20 : hasGoogleSolar ? 5 : 8)
  const pvErrorPct =
    roof?.pv_capacity_error_pct ??
    (pitchIsAssumed ? 25 : hasGoogleSolar ? 10 : 15)

  const capacityMin =
    capacityKwp != null ? capacityKwp * (1 - pvErrorPct / 100) : null
  const capacityMax =
    capacityKwp != null ? capacityKwp * (1 + pvErrorPct / 100) : null

  const utilizationPct =
    trueArea != null && usableArea != null && trueArea > 0
      ? Math.min(100, Math.round((usableArea / trueArea) * 100))
      : null

  return (
    <section className="rounded-xl border border-slate-200/90 bg-white p-5 shadow-2xs">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Sun className="h-4 w-4 text-slate-400" />
          <h3 className="text-sm font-semibold text-slate-900">Solar &amp; Roof Intelligence</h3>
        </div>

        <div className="flex items-center gap-1.5">
          {roof?.roof_shape && (
            <span className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-[11px] font-medium text-slate-700">
              <Layers className="h-3 w-3 text-slate-400" />
              {formatRoofShape(roof.roof_shape)}
            </span>
          )}
          <span
            className={`inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
              activeMetadata.status === 'ready'
                ? 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200/80'
                : 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-200/80'
            }`}
          >
            {activeMetadata.status === 'ready' ? 'Modeled' : 'Partial'}
          </span>
          {auditId && getApiMode() === 'live' && (
            <button
              type="button"
              onClick={() => void triggerEnrich()}
              disabled={enriching}
              title="Refresh 3D LoD2 roof & solar analysis"
              className="inline-flex h-6 w-6 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-500 transition-colors hover:bg-slate-50 hover:text-slate-700 disabled:opacity-50"
            >
              {enriching ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <RefreshCw className="h-3 w-3" />
              )}
            </button>
          )}
        </div>
      </div>

      {/* Official Aerial Orthophoto Preview */}
      {imagery?.image_url && (
        <a
          href={imagery.image_url}
          target="_blank"
          rel="noreferrer"
          className="group relative mt-4 block overflow-hidden rounded-lg border border-slate-200/90 bg-slate-900"
          title="Open full-resolution aerial orthophoto"
        >
          <img
            src={imagery.image_url}
            alt={`Aerial rooftop view of ${address ?? 'property'}`}
            className="h-40 w-full object-cover transition-transform duration-300 group-hover:scale-[1.02]"
            loading="lazy"
          />
          <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-slate-950/80 via-slate-950/35 to-transparent px-3 py-2">
            <div className="flex items-center justify-between gap-2 text-[10px] text-white/90">
              <span className="inline-flex items-center gap-1 font-medium">
                <Satellite className="h-3 w-3 text-emerald-300" />
                {formatProviderLabel(imagery.provider)}
                {imagery.resolution_cm != null && ` · ${Math.round(imagery.resolution_cm)} cm`}
              </span>
              <span className="rounded bg-white/15 px-1.5 py-0.5 font-medium backdrop-blur-xs">
                Open ↗
              </span>
            </div>
          </div>
        </a>
      )}

      {/* Primary Solar KPI Grid */}
      <div className="mt-4 grid grid-cols-2 gap-2.5">
        <div className="rounded-lg border border-emerald-200/70 bg-emerald-50/45 px-3 py-2.5">
          <div className="flex items-center justify-between gap-1 text-[11px] font-medium text-emerald-800/80">
            <span className="inline-flex items-center gap-1">
              <Zap className="h-3 w-3 text-emerald-600" />
              Est. PV Capacity
            </span>
            {capacityKwp != null && (
              <span
                className="rounded bg-emerald-100/80 px-1 py-0.25 font-mono text-[10px] font-semibold text-emerald-800 tabular-nums"
                title="Estimated uncertainty margin before obstacle/shading survey"
              >
                ±{formatNumber(pvErrorPct, 0)}%
              </span>
            )}
          </div>
          <p className="mt-1 font-mono text-lg font-bold tracking-tight text-slate-900 tabular-nums">
            {capacityKwp != null ? `${formatNumber(capacityKwp, 1)}` : '—'}
            {capacityKwp != null && (
              <span className="ml-1 text-xs font-medium text-slate-500">kWp</span>
            )}
          </p>
          {capacityMin != null && capacityMax != null && (
            <p className="mt-0.5 font-mono text-[10px] text-slate-500 tabular-nums">
              Range: {formatNumber(capacityMin, 1)}–{formatNumber(capacityMax, 1)} kWp
            </p>
          )}
        </div>

        <div className="rounded-lg border border-slate-200/80 bg-slate-50/60 px-3 py-2.5">
          <div className="flex items-center justify-between gap-1 text-[11px] font-medium text-slate-600">
            <span className="inline-flex items-center gap-1">
              <Sparkles className="h-3 w-3 text-amber-500" />
              Est. Annual Gen
            </span>
            {annualGenKwh != null && (
              <span className="rounded bg-slate-200/70 px-1 py-0.25 font-mono text-[10px] font-semibold text-slate-600 tabular-nums">
                ±{formatNumber(pvErrorPct, 0)}%
              </span>
            )}
          </div>
          <p className="mt-1 font-mono text-lg font-bold tracking-tight text-slate-900 tabular-nums">
            {annualGenKwh != null ? formatNumber(annualGenKwh, 0) : '—'}
            {annualGenKwh != null && (
              <span className="ml-1 text-xs font-medium text-slate-500">kWh/yr</span>
            )}
          </p>
        </div>

        <div className="rounded-lg border border-slate-200/80 bg-white px-3 py-2">
          <p className="text-[11px] font-medium text-slate-500">Max Panel Count</p>
          <p className="mt-0.5 font-mono text-sm font-semibold text-slate-900 tabular-nums">
            {maxPanels != null ? `${formatNumber(maxPanels, 0)} panels` : '—'}
          </p>
        </div>

        <div className="rounded-lg border border-slate-200/80 bg-white px-3 py-2">
          <p className="text-[11px] font-medium text-slate-500">Specific Yield</p>
          <p className="mt-0.5 font-mono text-sm font-semibold text-slate-900 tabular-nums">
            {annualYield != null ? `${formatNumber(annualYield, 0)} kWh/kWp` : '—'}
          </p>
        </div>
      </div>

      {/* Roof Pitch Schematic + Footprint */}
      {pitch != null && (
        <div className="mt-3.5 flex items-center justify-between gap-3 rounded-lg border border-slate-200/80 bg-slate-50/50 px-3.5 py-2.5">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-medium text-slate-500">
              <Compass className="h-3.5 w-3.5 text-slate-400" />
              <span>Roof Angle &amp; Orientation</span>
              <span
                className={`rounded-full px-1.5 py-0.25 text-[9px] font-semibold uppercase tracking-wide ${
                  pitchIsAssumed
                    ? 'bg-amber-100/80 text-amber-800'
                    : 'bg-emerald-100/80 text-emerald-800'
                }`}
              >
                {pitchIsAssumed ? 'Assumed' : '3D Measured'}
              </span>
            </div>
            <div className="flex flex-wrap items-baseline gap-2">
              <span className="font-mono text-base font-bold text-slate-900 tabular-nums">
                {formatNumber(pitch, 1)}°
              </span>
              <span
                className={`font-mono text-xs font-semibold tabular-nums ${
                  pitchIsAssumed ? 'text-amber-700' : 'text-slate-500'
                }`}
                title="Estimated roof angle error margin"
              >
                ±{formatNumber(pitchErrorDeg, 0)}°
              </span>
              <span className="text-xs text-slate-500">
                {pitch <= 10 ? 'Flat / low slope' : pitch <= 38 ? 'Optimal PV pitch' : 'Steep pitch'}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-slate-500 tabular-nums">
              {flatFootprint != null && (
                <span>
                  Footprint:{' '}
                  <strong className="font-medium text-slate-700">
                    {formatNumber(flatFootprint, 1)} m²
                  </strong>
                </span>
              )}
              {dominantAzimuth != null && (
                <span>
                  Facing:{' '}
                  <strong className="font-medium text-slate-700">
                    {formatCompass(dominantAzimuth)}
                  </strong>
                </span>
              )}
            </div>
          </div>
          <RoofPitchDiagram pitchDeg={pitch} />
        </div>
      )}

      {/* Usable PV Area vs True Roof Area Bar */}
      {(trueArea != null || usableArea != null) && (
        <div className="mt-3.5 space-y-1.5">
          <div className="flex items-center justify-between text-xs">
            <span className="font-medium text-slate-700">Usable PV Area vs. True Sloped Roof</span>
            {utilizationPct != null && (
              <span className="font-mono text-[11px] font-semibold text-emerald-700 tabular-nums">
                {utilizationPct}% usable
              </span>
            )}
          </div>
          <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100 ring-1 ring-inset ring-slate-200/70">
            <div
              className="h-full rounded-full bg-gradient-to-r from-emerald-500 to-teal-500 transition-all duration-500"
              style={{ width: `${utilizationPct ?? 0}%` }}
            />
          </div>
          <div className="flex items-center justify-between text-[11px] text-slate-500 tabular-nums">
            <span>
              Usable PV:{' '}
              <strong className="font-semibold text-slate-800">
                {usableArea != null ? `${formatNumber(usableArea, 1)} m²` : '—'}
              </strong>
              {usableArea != null && (
                <span className="ml-1 font-mono text-[10px] text-slate-400">
                  (±{formatNumber(pvErrorPct, 0)}%)
                </span>
              )}
            </span>
            <span>
              True Roof:{' '}
              <strong className="font-semibold text-slate-800">
                {trueArea != null ? `${formatNumber(trueArea, 1)} m²` : '—'}
              </strong>
              {trueArea != null && (
                <span className="ml-1 font-mono text-[10px] text-slate-400">
                  (±{formatNumber(roofAreaErrorPct, 0)}%)
                </span>
              )}
            </span>
          </div>
        </div>
      )}

      {/* 3D LoD2 Roof Planes Breakdown */}
      {segments.length > 0 && (
        <div className="mt-3.5 rounded-lg border border-slate-200/80 bg-slate-50/40 p-3">
          <div className="mb-2 flex items-center justify-between text-[11px] font-semibold text-slate-700">
            <span className="inline-flex items-center gap-1.5">
              <Ruler className="h-3.5 w-3.5 text-emerald-600" />
              3D Roof Planes ({segments.length})
            </span>
            <span className="font-normal text-slate-400">Angle · Facing · Sloped Area</span>
          </div>
          <div className="space-y-1.5">
            {segments.slice(0, 5).map((seg, idx) => (
              <div
                key={seg.segment_id}
                className="flex items-center justify-between rounded-md bg-white px-2.5 py-1.5 text-[11px] ring-1 ring-inset ring-slate-200/70 tabular-nums"
              >
                <span className="font-medium text-slate-700">Plane #{idx + 1}</span>
                <div className="flex items-center gap-3 text-slate-600">
                  <span className="font-mono font-semibold text-slate-900">
                    {formatNumber(seg.pitch_deg, 1)}°
                  </span>
                  <span className="w-16 text-right text-slate-500">
                    {seg.pitch_deg < 3 ? 'Flat' : formatCompass(seg.azimuth_deg)}
                  </span>
                  <span className="w-16 text-right font-mono font-semibold text-emerald-700">
                    {formatNumber(seg.area_m2, 1)} m²
                  </span>
                </div>
              </div>
            ))}
            {segments.length > 5 && (
              <p className="text-center text-[10px] text-slate-400">
                +{segments.length - 5} additional smaller roof plane(s) included in total
              </p>
            )}
          </div>
        </div>
      )}

      {/* Building Context Chips (Height, Floors, Nearest Neighbour) */}
      {(buildingHeight != null || floors != null || nearestNeighbour != null) && (
        <div className="mt-3 flex flex-wrap items-center gap-1.5 text-[11px]">
          {buildingHeight != null && (
            <span className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-slate-600 tabular-nums">
              <Building2 className="h-3 w-3 text-slate-400" />
              Height {formatNumber(buildingHeight, 1)} m
            </span>
          )}
          {floors != null && (
            <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-slate-600 tabular-nums">
              {floors} {floors === 1 ? 'floor' : 'floors'}
            </span>
          )}
          {nearestNeighbour != null && (
            <span
              className={`inline-flex items-center rounded-md border px-2 py-0.5 tabular-nums ${
                nearestNeighbour < 5
                  ? 'border-amber-200 bg-amber-50 font-medium text-amber-800'
                  : 'border-slate-200 bg-slate-50 text-slate-600'
              }`}
              title="Distance to nearest neighbouring building from cadastre footprints"
            >
              Neighbour ~{formatNumber(nearestNeighbour, 1)} m
            </span>
          )}
        </div>
      )}

      {/* Error Margin Summary */}
      <div
        className={`mt-3 rounded-lg border px-3 py-2 text-[11px] leading-snug ${
          pitchIsAssumed
            ? 'border-amber-200/80 bg-amber-50/60 text-amber-900'
            : 'border-slate-200/80 bg-slate-50/70 text-slate-600'
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-1 font-semibold">
          <span>Estimated Error Margin</span>
          <span className="font-mono text-[10px] tabular-nums">
            Angle ±{formatNumber(pitchErrorDeg, 0)}° · Area ±{formatNumber(roofAreaErrorPct, 0)}% · PV ±
            {formatNumber(pvErrorPct, 0)}%
          </span>
        </div>
        <p className="mt-0.5 text-[10px] opacity-85">
          {pitchIsAssumed
            ? 'Default 35° pitch assumed from 2D footprint — confirm actual slope, dormers, and shading during review.'
            : hasGoogleSolar
              ? 'Derived from aerial LiDAR DSM; verify small roof obstructions and shading on site.'
              : 'Derived from generalized German 3D LoD2 laser-scan models; small dormers, chimneys, skylights, and tree shading are not modeled.'}
        </p>
      </div>

      {/* Data Sources & Disclaimer */}
      {dataSources.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-1">
          {dataSources.map((src) => (
            <span
              key={src}
              className="rounded bg-slate-100 px-1.5 py-0.5 text-[9px] font-medium text-slate-500"
            >
              {formatSourceChip(src)}
            </span>
          ))}
        </div>
      )}

      {activeMetadata.disclaimer && (
        <p className="mt-3 border-t border-slate-100 pt-2.5 text-[10px] leading-relaxed text-slate-400">
          {activeMetadata.disclaimer}
        </p>
      )}
    </section>
  )
}
