import type { Observation } from '../api/contracts'

const OBSERVATION_KEY_LABELS: Record<string, string> = {
  fuse_type: 'Fuse type',
  board_material: 'Board material',
  meter_type: 'Meter type',
  free_meter_space: 'Free meter space',
  cabinet_door_open: 'Cabinet door open',
  cabinet_condition: 'Cabinet condition',
  roof_covering: 'Roof covering',
  possible_asbestos: 'Possible asbestos',
  tile_type: 'Tile type',
  roof_obstacles: 'Roof obstacles',
  existing_pv_panels: 'Existing PV panels',
  solar_thermal_collectors: 'Solar thermal collectors',
  hot_water_tank: 'Hot water tank',
  boiler_type: 'Boiler type',
  main_fuse_rating: 'Main fuse rating',
  connection_box_closed: 'Connection box closed',
  sticker_visible: 'Sticker visible',
  half_timbered: 'Half-timbered exterior',
  wallbox_present: 'EV wallbox present',
  meter_reading_180: 'Meter reading (1.8.0)',
  meter_number: 'Meter number',
  meter_number_visible: 'Meter number visible',
}

const OBSERVATION_VALUE_LABELS: Record<string, string> = {
  screw_in: 'Screw-in fuses',
  breakers: 'Circuit breakers',
  mixed: 'Mixed',
  unknown: 'Unknown',
  wood: 'Wood',
  metal: 'Metal',
  plastic: 'Plastic',
  ferraris: 'Ferraris disc meter',
  digital: 'Digital meter',
  smart: 'Smart meter',
  modern: 'Modern',
  old: 'Old',
  tight: 'Tight',
  corrugated_fibre_cement: 'Corrugated fibre-cement',
  clay_tiles: 'Clay tiles',
  concrete_tiles: 'Concrete tiles',
  flat_gravel: 'Flat gravel',
  slate: 'Slate',
  beaver_tail: 'Beaver tail',
  flat_tile: 'Flat tile',
  pantile: 'Pantile',
  frankfurt_pan_tile: 'Frankfurt pan tile',
  other: 'Other',
  chimney: 'Chimney',
  skylight: 'Skylight',
  dormer: 'Dormer',
  satellite_dish: 'Satellite dish',
  tree_shading: 'Tree shading',
  gas_boiler: 'Gas boiler',
  combi_boiler: 'Combi boiler',
  oil_boiler: 'Oil boiler',
  instantaneous_heater: 'Instantaneous heater',
  heat_pump: 'Heat pump',
}

function humanizeSnakeCase(raw: string): string {
  const spaced = raw.replace(/_/g, ' ').trim()
  if (!spaced) return raw
  return spaced.charAt(0).toUpperCase() + spaced.slice(1)
}

function formatObservationScalar(val: unknown): string {
  if (typeof val === 'boolean') return val ? 'Yes' : 'No'
  if (typeof val === 'string') {
    const mapped = OBSERVATION_VALUE_LABELS[val]
    if (mapped) return mapped
    if (/^[a-z0-9_]+$/.test(val) && val.includes('_')) {
      return humanizeSnakeCase(val)
    }
    return val
  }
  return String(val)
}

export function formatObservationLabel(obs: Observation): { keyLabel: string; valueLabel: string } | null {
  if (obs.value === null || obs.value === undefined || obs.value === '') return null
  if (Array.isArray(obs.value) && obs.value.length === 0) return null

  const keyLabel = OBSERVATION_KEY_LABELS[obs.key] ?? humanizeSnakeCase(obs.key)
  const valueLabel = Array.isArray(obs.value)
    ? obs.value.map((entry) => formatObservationScalar(entry)).join(', ')
    : formatObservationScalar(obs.value)

  return { keyLabel, valueLabel }
}
