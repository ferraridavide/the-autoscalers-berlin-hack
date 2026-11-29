import { useEffect, useState } from 'react'
import {
  Check,
  Copy,
  KeyRound,
  Loader2,
  Plus,
  RefreshCw,
  ShieldOff,
  Terminal,
  X,
} from 'lucide-react'
import type {
  CreateServiceApiKeyResponse,
  ServiceApiKeyInfo,
  ServiceApiKeyListResponse,
} from '../../../api/contracts'

export interface ServiceApiKeysModalProps {
  open: boolean
  onClose: () => void
  onListKeys: () => Promise<ServiceApiKeyListResponse>
  onCreateKey: (serviceName: string) => Promise<CreateServiceApiKeyResponse>
  onRotateKey: (keyId: string) => Promise<CreateServiceApiKeyResponse>
  onRevokeKey: (keyId: string) => Promise<{ ok: true; key_id: string }>
}

export function ServiceApiKeysModal({
  open,
  onClose,
  onListKeys,
  onCreateKey,
  onRotateKey,
  onRevokeKey,
}: ServiceApiKeysModalProps) {
  const [keys, setKeys] = useState<ServiceApiKeyInfo[]>([])
  const [loading, setLoading] = useState(false)
  const [serviceName, setServiceName] = useState('')
  const [revealedKey, setRevealedKey] = useState<CreateServiceApiKeyResponse | null>(null)
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [copiedField, setCopiedField] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, onClose])

  useEffect(() => {
    if (!open) {
      setRevealedKey(null)
      setError(null)
      return
    }
    let cancelled = false
    setLoading(true)
    setError(null)
    void onListKeys()
      .then((res) => {
        if (!cancelled) setKeys(res.keys)
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to load service API keys')
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, onListKeys])

  if (!open) return null

  const origin =
    typeof window !== 'undefined' ? window.location.origin : 'http://localhost:8000'
  const endpointTemplate = `${origin}/api/v1/public/audits/{audit_id}/export`
  const keyPlaceholder = revealedKey?.api_key ?? '<SERVICE_API_KEY>'
  const curlExample = `curl -H "X-API-Key: ${keyPlaceholder}" "${endpointTemplate}"`

  async function copyText(text: string, field: string) {
    try {
      await navigator.clipboard.writeText(text)
      setCopiedField(field)
      window.setTimeout(() => {
        setCopiedField((prev) => (prev === field ? null : prev))
      }, 1800)
    } catch {
      // Ignore clipboard errors
    }
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault()
    const clean = serviceName.trim()
    if (!clean || busyKey) return
    setBusyKey('create')
    setError(null)
    try {
      const created = await onCreateKey(clean)
      setRevealedKey(created)
      setServiceName('')
      setKeys((prev) => [created.key, ...prev.filter((k) => k.key_id !== created.key.key_id)])
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create service API key')
    } finally {
      setBusyKey(null)
    }
  }

  async function handleRotate(keyId: string) {
    if (busyKey) return
    setBusyKey(`rotate:${keyId}`)
    setError(null)
    try {
      const rotated = await onRotateKey(keyId)
      setRevealedKey(rotated)
      setKeys((prev) => prev.map((k) => (k.key_id === keyId ? rotated.key : k)))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to rotate service API key')
    } finally {
      setBusyKey(null)
    }
  }

  async function handleRevoke(keyId: string) {
    if (busyKey) return
    setBusyKey(`revoke:${keyId}`)
    setError(null)
    try {
      await onRevokeKey(keyId)
      setKeys((prev) => prev.filter((k) => k.key_id !== keyId))
      setRevealedKey((prev) => (prev?.key.key_id === keyId ? null : prev))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to revoke service API key')
    } finally {
      setBusyKey(null)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Service API Keys"
    >
      <div
        className="flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-slate-100 text-slate-700">
              <KeyRound className="h-4 w-4" />
            </span>
            <div>
              <h2 className="text-sm font-bold text-slate-900">Export API &amp; Service Keys</h2>
              <p className="text-[11px] text-slate-500">
                One API key per external service · retrieves any audit by{' '}
                <code className="font-mono">{'{audit_id}'}</code>
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800 cursor-pointer"
            aria-label="Close modal"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto bg-slate-50/70 p-5">
          {/* Endpoint Template */}
          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                <Terminal className="h-3.5 w-3.5" />
                Audit JSON Export Endpoint
              </span>
              <button
                type="button"
                onClick={() => void copyText(curlExample, 'curl')}
                className="inline-flex items-center gap-1 text-[11px] font-semibold text-slate-600 hover:text-slate-900 cursor-pointer"
              >
                {copiedField === 'curl' ? (
                  <Check className="h-3 w-3 text-emerald-600" />
                ) : (
                  <Copy className="h-3 w-3" />
                )}
                {copiedField === 'curl' ? 'Copied' : 'Copy cURL'}
              </button>
            </div>
            <pre className="overflow-x-auto rounded-lg bg-slate-950 p-3 font-mono text-xs text-slate-100">
              {curlExample}
            </pre>
            <p className="text-[11px] text-slate-500">
              Supports <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-slate-700">?format=complete|checklist</code>,{' '}
              <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-slate-700">?require_complete=true</code>, and{' '}
              <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-slate-700">?download=true</code>.
            </p>
          </div>

          {/* Keys Management */}
          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs space-y-3.5">
            <form onSubmit={(e) => void handleCreate(e)} className="flex flex-wrap gap-2">
              <input
                type="text"
                value={serviceName}
                onChange={(e) => setServiceName(e.target.value)}
                placeholder="Consuming service name (e.g. Reonic CRM, ERP Sync)"
                maxLength={120}
                className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none"
              />
              <button
                type="submit"
                disabled={!serviceName.trim() || busyKey !== null}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
              >
                {busyKey === 'create' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Plus className="h-3.5 w-3.5" />
                )}
                Create Key
              </button>
            </form>

            {error && (
              <p className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {error}
              </p>
            )}

            {revealedKey && (
              <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-3.5 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-emerald-900">
                    API key for {revealedKey.key.service_name} — copy now (shown once)
                  </span>
                  <button
                    type="button"
                    onClick={() => void copyText(revealedKey.api_key, 'revealed_key')}
                    className="inline-flex items-center gap-1 rounded-md bg-emerald-700 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-800 cursor-pointer"
                  >
                    {copiedField === 'revealed_key' ? (
                      <Check className="h-3 w-3" />
                    ) : (
                      <Copy className="h-3 w-3" />
                    )}
                    {copiedField === 'revealed_key' ? 'Copied' : 'Copy Key'}
                  </button>
                </div>
                <div className="rounded-lg border border-emerald-200 bg-white px-3 py-2 font-mono text-xs text-slate-900 break-all">
                  {revealedKey.api_key}
                </div>
              </div>
            )}

            {loading ? (
              <div className="flex items-center gap-2 py-2 text-xs text-slate-500">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Loading service keys…
              </div>
            ) : keys.length === 0 ? (
              <p className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-3 py-4 text-center text-xs text-slate-500">
                No active service keys yet. Create one key per external service that consumes audit
                exports.
              </p>
            ) : (
              <div className="divide-y divide-slate-100 rounded-lg border border-slate-200">
                {keys.map((k) => (
                  <div
                    key={k.key_id}
                    className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-semibold text-slate-900">
                          {k.service_name}
                        </span>
                        <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600">
                          {k.key_prefix}…
                        </code>
                      </div>
                      <p className="mt-0.5 text-[11px] text-slate-500">
                        <span className="font-semibold text-slate-700 tabular-nums">
                          {k.access_count}
                        </span>{' '}
                        {k.access_count === 1 ? 'call' : 'calls'}
                        {k.last_used_at
                          ? ` · Last used ${new Date(k.last_used_at).toLocaleString()}`
                          : ' · Never used yet'}
                      </p>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={busyKey !== null}
                        onClick={() => void handleRotate(k.key_id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
                      >
                        {busyKey === `rotate:${k.key_id}` ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <RefreshCw className="h-3 w-3" />
                        )}
                        Rotate
                      </button>
                      <button
                        type="button"
                        disabled={busyKey !== null}
                        onClick={() => void handleRevoke(k.key_id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1 text-[11px] font-semibold text-rose-700 hover:bg-rose-100 disabled:opacity-50 cursor-pointer"
                      >
                        {busyKey === `revoke:${k.key_id}` ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <ShieldOff className="h-3 w-3" />
                        )}
                        Revoke
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
