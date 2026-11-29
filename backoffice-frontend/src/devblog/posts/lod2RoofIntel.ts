import type { DevBlogPost } from '../types'

export const lod2RoofIntelPost: DevBlogPost = {
  slug: 'free-3d-lod2-roof-and-property-intelligence',
  title: 'Zero-Cost 3D LoD2 Roof Geometry, Provenance Error Margins & PV Sizing',
  date: '2026-11-28',
  summary:
    'Computing true sloped roof area, pitch, azimuth, and PV kWp capacity from free German LoD2 CityGML polygons, Berlin ALKIS/Umweltatlas WFS, and EU PVGIS — with explicit provenance uncertainty bands.',
  tags: ['geospatial', 'solar', 'architecture'],
  readingTimeMinutes: 6,
  coverScreenshot: {
    src: '/devblog/screenshots/project-solar.png',
    alt: 'Solar & Roof tab showing 3D LoD2 roof pitch, sloped area, PVGIS yield, and error margins',
    caption:
      'Solar & Roof tab displaying measured 34.2° gable pitch, sloped roof area, PV capacity estimate, data provenance chips, and explicit error margins.',
    routeHint: '/office/projects/aud_fischer_sub_002',
  },
  relatedFiles: [
    'backend/app/services/property_intel.py',
    'backend/app/checklist/crosscheck.py',
    'backoffice-frontend/src/office/v2/components/project-detail/SolarPropertyCard.tsx',
  ],
  sections: {
    problem: [
      {
        type: 'paragraph',
        text: 'Homeowners rarely know their roof pitch in degrees, true sloped surface area, or exact distance to the neighbouring building for heat pump acoustic clearance. Asking them to climb a ladder to measure slope is unsafe, while relying solely on paid commercial LiDAR APIs breaks down when API keys are unavailable or coverage is missing.',
      },
      {
        type: 'paragraph',
        text: 'Equally problematic is silent false precision. A PV capacity estimate derived from a 2D building footprint with an assumed 35° slope has vastly wider error bars than one calculated from laser-scanned 3D roof planes. Without tracking data provenance, planners cannot tell whether "14.2 kWp" came from measured 3D geometry or a fallback heuristic.',
      },
    ],
    reasoning: [
      {
        type: 'paragraph',
        text: 'Germany publishes rich official cadastre and 3D building data under open licenses (`dl-de-zero-2.0`). Rather than making Google Solar API a hard dependency, commits `f11bca2` and `2640f71` built a multi-source open-data enrichment pipeline in `backend/app/services/property_intel.py` that uses free German and European geoportals by default and treats Google Solar API as an optional enhancement.',
      },
      {
        type: 'bullets',
        items: [
          '**3D surface normals via Newell’s method:** German LoD2 returns planar 3D WGS84 rings (`[lon, lat, z_m]`, `LOD2_CLASS_ROOF = 712`). Projecting each ring into local East-North-Up metres and computing the Newell normal vector yields exact 3D sloped area, horizontal area, pitch angle (`acos(nz / |n|)`), and compass azimuth (`atan2(nx, ny)`) per roof plane in pure Python — zero GDAL/Shapely native build dependencies.',
          '**Orientation-aware usable PV area:** `_segment_usable_pv_area_m2` excludes steep north-facing slopes (`north_dist < 40°` and `pitch >= 20°`) instead of blindly multiplying total roof area by a flat factor, while applying `0.65` usable ratio for pitched slopes and `0.55` for flat roofs (`KWP_PER_USABLE_M2 = 0.21`).',
          '**Provenance-driven error margins:** `recompute_roof_and_solar_metrics` inspects `metadata.data_sources` and `roof.pitch_is_assumed` to attach honest uncertainty bounds (`±2° / ±5% / ±10%` for Google Solar LiDAR, `±3° / ±8% / ±15%` for German LoD2 3D roofs, and `±15° / ±20% / ±25%` when falling back to a 2D footprint with an assumed `35°` pitch).',
        ],
      },
      {
        type: 'flowchart',
        flowchart: {
          id: 'lod2-roof-flow',
          title: 'Multi-Source Open Geospatial & Solar Enrichment Pipeline',
          caption:
            'Address geocoding fans out across official German open geoportals and EU PVGIS, computes 3D plane geometry via Newell’s method, attaches provenance error bands, and feeds checklist cross-checks.',
          cols: 4,
          rows: 3,
          nodes: [
            {
              id: 'addr',
              label: 'Property Address',
              sublabel: 'OSM Nominatim -> WGS84',
              col: 0,
              row: 0,
              tone: 'dark',
              shape: 'pill',
            },
            {
              id: 'alkis',
              label: 'Berlin ALKIS + Heights',
              sublabel: 'footprint, floors, neighbour',
              col: 1,
              row: 0,
              tone: 'sky',
            },
            {
              id: 'lod2',
              label: 'German LoD2 3D',
              sublabel: 'CityGML class 712 roofs',
              col: 2,
              row: 0,
              tone: 'emerald',
            },
            {
              id: 'pvgis',
              label: 'EU JRC PVGIS v5.3',
              sublabel: 'kWh/kWp & optimal tilt',
              col: 3,
              row: 0,
              tone: 'amber',
            },
            {
              id: 'newell',
              label: 'Newell 3D Geometry',
              sublabel: 'analyze_3d_roof_polygon()',
              col: 2,
              row: 1,
              tone: 'indigo',
            },
            {
              id: 'ortho',
              label: 'Berlin TrueDOP 20cm',
              sublabel: 'WMS -> local object store',
              col: 0,
              row: 1,
              tone: 'sky',
            },
            {
              id: 'bounds',
              label: 'Provenance Error Bands',
              sublabel: '±2°–15° pitch / ±10–25% kWp',
              col: 2,
              row: 2,
              tone: 'emerald',
            },
            {
              id: 'xcheck',
              label: 'Agent & Cross-Check',
              sublabel: 'pre-fill pitch + kWp check',
              col: 3,
              row: 2,
              tone: 'rose',
            },
          ],
          edges: [
            { from: 'addr', to: 'alkis', tone: 'slate' },
            { from: 'addr', to: 'lod2', tone: 'slate' },
            { from: 'addr', to: 'pvgis', tone: 'slate' },
            { from: 'addr', to: 'ortho', tone: 'sky' },
            { from: 'lod2', to: 'newell', tone: 'emerald' },
            { from: 'alkis', to: 'bounds', dashed: true, label: '2D fallback', tone: 'amber' },
            { from: 'newell', to: 'bounds', tone: 'emerald' },
            { from: 'pvgis', to: 'bounds', tone: 'amber' },
            { from: 'bounds', to: 'xcheck', tone: 'rose' },
          ],
        },
      },
    ],
    solution: [
      {
        type: 'paragraph',
        text: 'The core geometry routine `analyze_3d_roof_polygon` in `backend/app/services/property_intel.py` converts each 3D CityGML roof polygon ring into local ENU coordinates and computes the surface normal via Newell’s method, orienting the normal upward (`nz >= 0`) so pitch always lies in `[0..90]` and `(nx, ny)` points down-slope:',
      },
      {
        type: 'code',
        block: {
          language: 'python',
          filename: 'backend/app/services/property_intel.py',
          code: `nx = ny = nz = 0.0
n = len(enu)
for i in range(n):
    x1, y1, z1 = enu[i]
    x2, y2, z2 = enu[(i + 1) % n]
    nx += (y1 - y2) * (z1 + z2)
    ny += (z1 - z2) * (x1 + x2)
    nz += (x1 - x2) * (y1 + y2)

mag = math.sqrt(nx * nx + ny * ny + nz * nz)
if nz < 0:
    nx, ny, nz = -nx, -ny, -nz

area_3d = 0.5 * mag
flat_area = 0.5 * nz
cos_pitch = max(-1.0, min(1.0, nz / mag))
pitch_deg = math.degrees(math.acos(cos_pitch))`,
        },
      },
      {
        type: 'paragraph',
        text: 'Beyond solar sizing, `compute_nearest_neighbour_distance_m` calculates edge-to-edge distance from the target ALKIS building footprint to adjacent polygons (intentionally retaining `0 m` for terraced *Reihenhäuser* because shared walls directly affect heat pump acoustic siting). Those metrics flow directly back into `SiteCheckSessionAgent` — pre-filling `pv_roof_pitch` with derived evidence — and into `run_cross_checks`, which flags whenever a homeowner requests more than `1.25×` the estimated roof kWp or overstates neighbour clearance (`>= 10 m` stated vs `< 5 m` measured).',
      },
      {
        type: 'paragraph',
        text: 'On the frontend, `SolarPropertyCard.tsx` (moved into its own project tab in commit `f0e4cef`, with auto-enrichment and a manual refresh trigger added in `e079df7`) renders a live SVG `RoofPitchDiagram`, per-slope azimuth/area cards, provenance chips (`3D LoD2 Roof`, `Berlin ALKIS`, `EU PVGIS`, `TrueDOP 20cm`), and the ± error margins. The portfolio map view (`ProjectsSplitView` + `ProjectMap.tsx`) plots geocoded audits across Berlin using Leaflet and Supercluster.',
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/project-solar.png',
          alt: 'Solar & Roof tab in backoffice project workspace',
          caption:
            'SolarPropertyCard rendering measured 3D LoD2 roof pitch, sloped vs. usable PV area, PVGIS annual generation, provenance source chips, and explicit error margins.',
          routeHint: '/office/projects/aud_fischer_sub_002',
        },
      },
      {
        type: 'screenshot',
        screenshot: {
          src: '/devblog/screenshots/projects-map.png',
          alt: 'Berlin portfolio map view with Leaflet status pins',
          caption:
            'Portfolio Map view plotting geocoded site checks across Berlin with status-colored markers and sidebar filtering.',
          routeHint: '/office/projects',
        },
      },
      {
        type: 'callout',
        tone: 'info',
        title: 'Limitations & Next Steps',
        text: 'LoD2 roof shells capture main roof planes accurately but omit small dormers, chimneys, and roof windows (which is why `USABLE_ROOF_FRACTION_PITCHED = 0.65` and a `±15%` PV capacity margin are applied). Combining the persisted 20 cm TrueDOP orthophoto with obstacle segmentation would tighten usable-area estimates further.',
      },
    ],
  },
}
