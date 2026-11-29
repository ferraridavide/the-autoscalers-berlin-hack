/**
 * API client factory selecting between Mock Mode (parallel frontend dev) and Live Backend Mode.
 *
 * Precedence:
 *  1. URL query param: ?api=mock | ?api=live
 *  2. VITE_API_MODE env var
 *  3. localStorage['rsc_backoffice_api_mode_v2']
 *  4. Default: 'live'
 */

import type { ApiMode, MessagingClient, PlatformClient } from './contracts'
import { LiveMessagingClient } from './live/liveMessagingClient'
import { LivePlatformClient } from './live/livePlatformClient'
import { MockMessagingClient } from './mock/mockMessagingClient'
import { MockPlatformClient } from './mock/mockPlatformClient'

export * from './contracts'
export * from './authClient'
export { mockStore } from './mock/mockStore'

const MODE_STORAGE_KEY = 'rsc_backoffice_api_mode_v2'

export function getApiMode(): ApiMode {
  if (typeof window !== 'undefined') {
    const urlMode = new URLSearchParams(window.location.search).get('api')
    if (urlMode === 'mock' || urlMode === 'live') return urlMode
  }
  const envMode = import.meta.env.VITE_API_MODE as string | undefined
  if (envMode === 'live' || envMode === 'mock') return envMode
  if (typeof window !== 'undefined') {
    try {
      const stored = window.localStorage.getItem(MODE_STORAGE_KEY)
      if (stored === 'mock' || stored === 'live') return stored
    } catch {
      // Ignore storage access errors
    }
  }
  return 'live'
}

export function setApiMode(mode: ApiMode): void {
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(MODE_STORAGE_KEY, mode)
    } catch {
      // Ignore storage access errors
    }
  }
}

function getApiBaseUrl(): string {
  return ((import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '').replace(/\/$/, '')
}

export function createMessagingClient(modeOverride?: ApiMode): MessagingClient {
  const mode = modeOverride ?? getApiMode()
  return mode === 'live' ? new LiveMessagingClient(getApiBaseUrl()) : new MockMessagingClient()
}

export function createPlatformClient(modeOverride?: ApiMode): PlatformClient {
  const mode = modeOverride ?? getApiMode()
  return mode === 'live' ? new LivePlatformClient(getApiBaseUrl()) : new MockPlatformClient()
}
