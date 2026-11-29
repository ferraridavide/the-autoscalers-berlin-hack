/**
 * Deterministic instant coordinate resolution + optional cached Nominatim
 * refinement for Backoffice Platform v2 interactive cluster map.
 */

import type { GeoPoint } from '../types'

interface KnownPlace {
  lat: number
  lng: number
  city: string
  district?: string
  spread?: number
}

// ---------------------------------------------------------------------------
// Known Exact Street / Fixture Addresses & German Neighborhoods
// ---------------------------------------------------------------------------

const KNOWN_STREETS: Array<{ pattern: RegExp; place: KnownPlace }> = [
  // Exact fixture & mock store properties
  {
    pattern: /birkenweg\s*14|14195/i,
    place: { lat: 52.4567, lng: 13.2856, city: 'Berlin', district: 'Dahlem', spread: 0.002 },
  },
  {
    pattern: /kastanienallee\s*42/i,
    place: { lat: 52.5364, lng: 13.4095, city: 'Berlin', district: 'Prenzlauer Berg', spread: 0.0015 },
  },
  {
    pattern: /lindenstr(aße|asse|\.)?\s*8.*12207|12207/i,
    place: { lat: 52.4267, lng: 13.3208, city: 'Berlin', district: 'Lichterfelde', spread: 0.002 },
  },
  {
    pattern: /sch[öo]nhauser\s*allee\s*118/i,
    place: { lat: 52.5488, lng: 13.4139, city: 'Berlin', district: 'Prenzlauer Berg', spread: 0.0015 },
  },
  // Well-known Berlin streets
  {
    pattern: /torstr(aße|asse|\.)?/i,
    place: { lat: 52.5286, lng: 13.4018, city: 'Berlin', district: 'Mitte', spread: 0.004 },
  },
  {
    pattern: /friedrichstr(aße|asse|\.)?/i,
    place: { lat: 52.517, lng: 13.3889, city: 'Berlin', district: 'Mitte', spread: 0.004 },
  },
  {
    pattern: /kurf[üu]rstendamm|kudamm/i,
    place: { lat: 52.5028, lng: 13.3282, city: 'Berlin', district: 'Charlottenburg', spread: 0.005 },
  },
  {
    pattern: /bergmannstr(aße|asse|\.)?/i,
    place: { lat: 52.489, lng: 13.3936, city: 'Berlin', district: 'Kreuzberg', spread: 0.004 },
  },
  {
    pattern: /sonnenallee/i,
    place: { lat: 52.4785, lng: 13.4436, city: 'Berlin', district: 'Neukölln', spread: 0.005 },
  },
  {
    pattern: /kantstr(aße|asse|\.)?/i,
    place: { lat: 52.5063, lng: 13.3147, city: 'Berlin', district: 'Charlottenburg', spread: 0.004 },
  },
  {
    pattern: /warschauer\s*str/i,
    place: { lat: 52.5082, lng: 13.4494, city: 'Berlin', district: 'Friedrichshain', spread: 0.004 },
  },
  {
    pattern: /kastanienallee/i,
    place: { lat: 52.5364, lng: 13.4095, city: 'Berlin', district: 'Prenzlauer Berg', spread: 0.003 },
  },
  {
    pattern: /sch[öo]nhauser\s*allee/i,
    place: { lat: 52.5445, lng: 13.413, city: 'Berlin', district: 'Prenzlauer Berg', spread: 0.004 },
  },
]

// Berlin 3-digit postal prefixes for neighborhood-accurate placement
const BERLIN_PLZ3: Record<string, KnownPlace> = {
  '101': { lat: 52.52, lng: 13.405, city: 'Berlin', district: 'Mitte', spread: 0.012 },
  '102': { lat: 52.5158, lng: 13.4543, city: 'Berlin', district: 'Friedrichshain', spread: 0.012 },
  '103': { lat: 52.5125, lng: 13.498, city: 'Berlin', district: 'Lichtenberg', spread: 0.015 },
  '104': { lat: 52.5418, lng: 13.418, city: 'Berlin', district: 'Prenzlauer Berg', spread: 0.012 },
  '105': { lat: 52.5256, lng: 13.342, city: 'Berlin', district: 'Moabit', spread: 0.012 },
  '106': { lat: 52.5112, lng: 13.309, city: 'Berlin', district: 'Charlottenburg', spread: 0.012 },
  '107': { lat: 52.4962, lng: 13.337, city: 'Berlin', district: 'Wilmersdorf', spread: 0.013 },
  '108': { lat: 52.484, lng: 13.356, city: 'Berlin', district: 'Schöneberg', spread: 0.012 },
  '109': { lat: 52.497, lng: 13.409, city: 'Berlin', district: 'Kreuzberg', spread: 0.012 },
  '120': { lat: 52.477, lng: 13.438, city: 'Berlin', district: 'Neukölln', spread: 0.014 },
  '121': { lat: 52.463, lng: 13.347, city: 'Berlin', district: 'Steglitz', spread: 0.015 },
  '122': { lat: 52.432, lng: 13.318, city: 'Berlin', district: 'Lichterfelde', spread: 0.015 },
  '123': { lat: 52.426, lng: 13.456, city: 'Berlin', district: 'Rudow', spread: 0.016 },
  '124': { lat: 52.468, lng: 13.491, city: 'Berlin', district: 'Treptow', spread: 0.016 },
  '125': { lat: 52.444, lng: 13.576, city: 'Berlin', district: 'Köpenick', spread: 0.018 },
  '126': { lat: 52.536, lng: 13.575, city: 'Berlin', district: 'Marzahn', spread: 0.018 },
  '130': { lat: 52.559, lng: 13.462, city: 'Berlin', district: 'Weißensee', spread: 0.015 },
  '131': { lat: 52.572, lng: 13.406, city: 'Berlin', district: 'Pankow', spread: 0.016 },
  '133': { lat: 52.551, lng: 13.368, city: 'Berlin', district: 'Wedding', spread: 0.013 },
  '134': { lat: 52.583, lng: 13.329, city: 'Berlin', district: 'Reinickendorf', spread: 0.016 },
  '135': { lat: 52.537, lng: 13.199, city: 'Berlin', district: 'Spandau', spread: 0.018 },
  '140': { lat: 52.514, lng: 13.268, city: 'Berlin', district: 'Westend', spread: 0.014 },
  '141': { lat: 52.447, lng: 13.267, city: 'Berlin', district: 'Zehlendorf', spread: 0.016 },
  '144': { lat: 52.3906, lng: 13.0645, city: 'Potsdam', district: 'Zentrum', spread: 0.018 },
}

// Major German city centroids + 2-digit postal code prefixes
const GERMAN_CITIES: Array<{
  pattern: RegExp
  plz2?: string[]
  place: KnownPlace
}> = [
  {
    pattern: /\bberlin\b/i,
    plz2: ['10', '12', '13', '14'],
    place: { lat: 52.52, lng: 13.405, city: 'Berlin', spread: 0.045 },
  },
  {
    pattern: /\bpotsdam\b/i,
    place: { lat: 52.3906, lng: 13.0645, city: 'Potsdam', spread: 0.022 },
  },
  {
    pattern: /\bm[üu]nchen\b|\bmunich\b/i,
    plz2: ['80', '81', '82', '85'],
    place: { lat: 48.1351, lng: 11.582, city: 'Munich', spread: 0.04 },
  },
  {
    pattern: /\baugsburg\b/i,
    plz2: ['86'],
    place: { lat: 48.3705, lng: 10.8978, city: 'Augsburg', spread: 0.025 },
  },
  {
    pattern: /\bhamburg\b/i,
    plz2: ['20', '21', '22'],
    place: { lat: 53.5511, lng: 9.9937, city: 'Hamburg', spread: 0.04 },
  },
  {
    pattern: /\bfrankfurt\b/i,
    plz2: ['60', '61', '65'],
    place: { lat: 50.1109, lng: 8.6821, city: 'Frankfurt', spread: 0.035 },
  },
  {
    pattern: /\bk[öo]ln\b|\bcologne\b/i,
    plz2: ['50', '51'],
    place: { lat: 50.9375, lng: 6.9603, city: 'Cologne', spread: 0.035 },
  },
  {
    pattern: /\bstuttgart\b/i,
    plz2: ['70', '71'],
    place: { lat: 48.7758, lng: 9.1829, city: 'Stuttgart', spread: 0.03 },
  },
  {
    pattern: /\bd[üu]sseldorf\b/i,
    plz2: ['40', '41'],
    place: { lat: 51.2277, lng: 6.7735, city: 'Düsseldorf', spread: 0.03 },
  },
  {
    pattern: /\bleipzig\b/i,
    plz2: ['04'],
    place: { lat: 51.3397, lng: 12.3731, city: 'Leipzig', spread: 0.03 },
  },
  {
    pattern: /\bdresden\b/i,
    plz2: ['01'],
    place: { lat: 51.0504, lng: 13.7373, city: 'Dresden', spread: 0.03 },
  },
  {
    pattern: /\bhannover\b|\bhanover\b/i,
    plz2: ['30', '31'],
    place: { lat: 52.3759, lng: 9.732, city: 'Hannover', spread: 0.03 },
  },
  {
    pattern: /\bn[üu]rnberg\b|\bnuremberg\b/i,
    plz2: ['90', '91'],
    place: { lat: 49.4521, lng: 11.0767, city: 'Nuremberg', spread: 0.03 },
  },
  {
    pattern: /\bbremen\b/i,
    plz2: ['28'],
    place: { lat: 53.0793, lng: 8.8017, city: 'Bremen', spread: 0.03 },
  },
  {
    pattern: /\bdortmund\b/i,
    plz2: ['44'],
    place: { lat: 51.5136, lng: 7.4653, city: 'Dortmund', spread: 0.03 },
  },
  {
    pattern: /\bessen\b/i,
    plz2: ['45'],
    place: { lat: 51.4556, lng: 7.0116, city: 'Essen', spread: 0.03 },
  },
  {
    pattern: /\bbonn\b/i,
    plz2: ['53'],
    place: { lat: 50.7374, lng: 7.0982, city: 'Bonn', spread: 0.025 },
  },
  {
    pattern: /\bkarlsruhe\b/i,
    plz2: ['76'],
    place: { lat: 49.0069, lng: 8.4037, city: 'Karlsruhe', spread: 0.025 },
  },
  {
    pattern: /\bfreiburg\b/i,
    plz2: ['79'],
    place: { lat: 47.999, lng: 7.8421, city: 'Freiburg', spread: 0.025 },
  },
]

// Default Berlin neighborhoods used when an address has no recognizable city or PLZ
const FALLBACK_BERLIN_DISTRICTS: KnownPlace[] = [
  { lat: 52.536, lng: 13.412, city: 'Berlin', district: 'Prenzlauer Berg', spread: 0.015 },
  { lat: 52.495, lng: 13.415, city: 'Berlin', district: 'Kreuzberg', spread: 0.015 },
  { lat: 52.507, lng: 13.318, city: 'Berlin', district: 'Charlottenburg', spread: 0.015 },
  { lat: 52.458, lng: 13.29, city: 'Berlin', district: 'Dahlem', spread: 0.015 },
  { lat: 52.518, lng: 13.452, city: 'Berlin', district: 'Friedrichshain', spread: 0.015 },
  { lat: 52.435, lng: 13.325, city: 'Berlin', district: 'Lichterfelde', spread: 0.015 },
  { lat: 52.565, lng: 13.405, city: 'Berlin', district: 'Pankow', spread: 0.015 },
  { lat: 52.482, lng: 13.358, city: 'Berlin', district: 'Schöneberg', spread: 0.015 },
]

// ---------------------------------------------------------------------------
// Deterministic FNV-1a Hash & Jitter
// ---------------------------------------------------------------------------

function hashString(input: string): number {
  let hash = 2166136261
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i)
    hash = Math.imul(hash, 16777619)
  }
  return hash >>> 0
}

function deterministicOffset(seed: string, spread: number): { dLat: number; dLng: number } {
  const h1 = hashString(seed)
  const h2 = hashString(`${seed}:lng`)
  // Map uint32 to [-1, 1]
  const u1 = (h1 / 0xffffffff) * 2 - 1
  const u2 = (h2 / 0xffffffff) * 2 - 1
  // Scale longitude slightly wider for Central European latitude (~52 deg)
  return {
    dLat: u1 * spread,
    dLng: u2 * spread * 1.45,
  }
}

// ---------------------------------------------------------------------------
// Local Cache for Async Geocoded Coordinates
// ---------------------------------------------------------------------------

const GEO_CACHE_KEY = 'rsc_geo_cache_v1'
const memoryCache = new Map<string, GeoPoint>()
const inFlightLookups = new Map<string, Promise<GeoPoint | null>>()
let cacheLoaded = false
let nextNominatimSlotMs = 0

function normalizeAddressKey(address: string): string {
  return address.trim().toLowerCase().replace(/\s+/g, ' ')
}

function ensureCacheLoaded(): void {
  if (cacheLoaded) return
  cacheLoaded = true
  try {
    if (typeof localStorage === 'undefined') return
    const raw = localStorage.getItem(GEO_CACHE_KEY)
    if (!raw) return
    const parsed = JSON.parse(raw) as Record<string, GeoPoint>
    for (const [k, v] of Object.entries(parsed)) {
      if (typeof v?.lat === 'number' && typeof v?.lng === 'number') {
        memoryCache.set(k, v)
      }
    }
  } catch {
    // Ignore storage read errors
  }
}

function persistCache(): void {
  try {
    if (typeof localStorage === 'undefined') return
    const obj: Record<string, GeoPoint> = {}
    // Keep cache bounded to most recent 200 addresses
    const entries = Array.from(memoryCache.entries()).slice(-200)
    for (const [k, v] of entries) {
      obj[k] = v
    }
    localStorage.setItem(GEO_CACHE_KEY, JSON.stringify(obj))
  } catch {
    // Ignore storage quota errors
  }
}

export function getCachedGeocode(address: string): GeoPoint | null {
  ensureCacheLoaded()
  return memoryCache.get(normalizeAddressKey(address)) ?? null
}

// ---------------------------------------------------------------------------
// Synchronous Deterministic Coordinate Resolver
// ---------------------------------------------------------------------------

export function resolveAuditCoordinates(auditId: string, address: string): GeoPoint {
  const normalized = normalizeAddressKey(address)
  const seed = `${auditId}:${normalized}`

  // 1. Prefer previously geocoded result if cached, with subtle per-audit spread
  // so multiple projects at the exact same address do not collapse onto one pin.
  const cached = getCachedGeocode(address)
  if (cached) {
    const { dLat, dLng } = deterministicOffset(seed, 0.0008)
    return {
      ...cached,
      lat: Number((cached.lat + dLat).toFixed(6)),
      lng: Number((cached.lng + dLng).toFixed(6)),
    }
  }

  // 2. Exact known streets / fixture addresses
  for (const entry of KNOWN_STREETS) {
    if (entry.pattern.test(normalized)) {
      const { dLat, dLng } = deterministicOffset(seed, entry.place.spread ?? 0.002)
      return {
        lat: Number((entry.place.lat + dLat).toFixed(6)),
        lng: Number((entry.place.lng + dLng).toFixed(6)),
        city: entry.place.city,
        district: entry.place.district,
        source: 'known',
      }
    }
  }

  // 3. Extract 5-digit German postal code (PLZ) if present
  const plzMatch = normalized.match(/\b(\d{5})\b/)
  const plz = plzMatch?.[1]

  if (plz) {
    const plz3 = plz.slice(0, 3)
    const berlinDistrict = BERLIN_PLZ3[plz3]
    if (berlinDistrict) {
      const { dLat, dLng } = deterministicOffset(seed, berlinDistrict.spread ?? 0.012)
      return {
        lat: Number((berlinDistrict.lat + dLat).toFixed(6)),
        lng: Number((berlinDistrict.lng + dLng).toFixed(6)),
        city: berlinDistrict.city,
        district: berlinDistrict.district,
        source: 'known',
      }
    }
  }

  // 4. Match major German city by name
  for (const entry of GERMAN_CITIES) {
    if (entry.pattern.test(normalized)) {
      const { dLat, dLng } = deterministicOffset(seed, entry.place.spread ?? 0.03)
      return {
        lat: Number((entry.place.lat + dLat).toFixed(6)),
        lng: Number((entry.place.lng + dLng).toFixed(6)),
        city: entry.place.city,
        district: entry.place.district,
        source: 'known',
      }
    }
  }

  // 5. Match German city by 2-digit postal code prefix
  if (plz) {
    const plz2 = plz.slice(0, 2)
    for (const entry of GERMAN_CITIES) {
      if (entry.plz2?.includes(plz2)) {
        const { dLat, dLng } = deterministicOffset(seed, entry.place.spread ?? 0.03)
        return {
          lat: Number((entry.place.lat + dLat).toFixed(6)),
          lng: Number((entry.place.lng + dLng).toFixed(6)),
          city: entry.place.city,
          district: entry.place.district,
          source: 'derived',
        }
      }
    }
  }

  // 6. Deterministic fallback across Berlin neighborhoods so unknown addresses plot cleanly
  const idx = hashString(seed) % FALLBACK_BERLIN_DISTRICTS.length
  const fallback = FALLBACK_BERLIN_DISTRICTS[idx]
  const { dLat, dLng } = deterministicOffset(seed, fallback.spread ?? 0.015)

  return {
    lat: Number((fallback.lat + dLat).toFixed(6)),
    lng: Number((fallback.lng + dLng).toFixed(6)),
    city: fallback.city,
    district: fallback.district,
    source: 'derived',
  }
}

// ---------------------------------------------------------------------------
// Optional Async Nominatim Geocoding (Cached & Rate-Limited)
// ---------------------------------------------------------------------------

interface NominatimResult {
  lat: string
  lon: string
  address?: {
    city?: string
    town?: string
    village?: string
    suburb?: string
    city_district?: string
  }
}

export async function geocodeAddressAsync(address: string): Promise<GeoPoint | null> {
  const key = normalizeAddressKey(address)
  if (!key || key.length < 4) return null

  const cached = getCachedGeocode(address)
  if (cached) return cached

  const existing = inFlightLookups.get(key)
  if (existing) return existing

  const task = (async (): Promise<GeoPoint | null> => {
    try {
      // Polite rate limit: at least 1100ms between live Nominatim requests
      const now = Date.now()
      const waitMs = Math.max(0, nextNominatimSlotMs - now)
      nextNominatimSlotMs = Math.max(now, nextNominatimSlotMs) + 1100
      if (waitMs > 0) {
        await new Promise((resolve) => setTimeout(resolve, waitMs))
      }

      const controller = new AbortController()
      const timeoutId = setTimeout(() => controller.abort(), 5000)

      const url = new URL('https://nominatim.openstreetmap.org/search')
      url.searchParams.set('format', 'json')
      url.searchParams.set('addressdetails', '1')
      url.searchParams.set('limit', '1')
      url.searchParams.set('countrycodes', 'de,at,ch')
      url.searchParams.set('q', address)

      const res = await fetch(url.toString(), {
        signal: controller.signal,
        headers: {
          Accept: 'application/json',
          'Accept-Language': 'de,en',
        },
      })
      clearTimeout(timeoutId)

      if (!res.ok) return null
      const rows = (await res.json()) as NominatimResult[]
      const top = rows[0]
      if (!top) return null

      const lat = Number.parseFloat(top.lat)
      const lng = Number.parseFloat(top.lon)
      if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null

      const point: GeoPoint = {
        lat,
        lng,
        city: top.address?.city ?? top.address?.town ?? top.address?.village,
        district: top.address?.suburb ?? top.address?.city_district,
        source: 'geocoded',
      }

      memoryCache.set(key, point)
      persistCache()
      return point
    } catch {
      return null
    } finally {
      inFlightLookups.delete(key)
    }
  })()

  inFlightLookups.set(key, task)
  return task
}
