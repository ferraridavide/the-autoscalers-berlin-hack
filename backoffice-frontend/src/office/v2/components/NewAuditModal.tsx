import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import {
  FileAudio,
  ImagePlus,
  Loader2,
  MapPin,
  Phone,
  Plus,
  Trash2,
  UploadCloud,
  User,
  Wifi,
  X,
} from 'lucide-react'
import type {
  AttachmentRole,
  AuditDetail,
  CheckMode,
  CreateAuditRequest,
  MediaUploadResponse,
  OnlinePhone,
  SenderRole,
} from '../../../api/contracts'

export interface NewAuditModalProps {
  open: boolean
  onClose: () => void
  onlinePhones?: OnlinePhone[]
  onCreate: (req: CreateAuditRequest) => Promise<AuditDetail>
  onUploadMedia: (
    file: File,
    opts?: { role?: AttachmentRole; uploadedBy?: SenderRole }
  ) => Promise<MediaUploadResponse>
}

interface StagedPhoto {
  id: string
  file: File
  previewUrl: string
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function NewAuditModal({
  open,
  onClose,
  onlinePhones = [],
  onCreate,
  onUploadMedia,
}: NewAuditModalProps) {
  const [phone, setPhone] = useState('')
  const [homeownerName, setHomeownerName] = useState('')
  const [address, setAddress] = useState('')
  const [mode, setMode] = useState<CheckMode>('homeowner')
  const [initialNote, setInitialNote] = useState('')

  // Bulk after-visit upload state
  const [audioFile, setAudioFile] = useState<File | null>(null)
  const [stagedPhotos, setStagedPhotos] = useState<StagedPhoto[]>([])
  const [statusMessage, setStatusMessage] = useState<string | null>(null)

  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const audioInputRef = useRef<HTMLInputElement | null>(null)
  const photosInputRef = useRef<HTMLInputElement | null>(null)
  const stagedPhotosRef = useRef<StagedPhoto[]>(stagedPhotos)
  stagedPhotosRef.current = stagedPhotos

  useEffect(() => {
    if (!open) return
    setPhone('')
    setHomeownerName('')
    setAddress('')
    setMode('homeowner')
    setInitialNote('')
    setAudioFile(null)
    setStagedPhotos((prev) => {
      for (const p of prev) URL.revokeObjectURL(p.previewUrl)
      return []
    })
    setStatusMessage(null)
    setError(null)
    setSubmitting(false)
  }, [open])

  useEffect(() => {
    return () => {
      for (const p of stagedPhotosRef.current) {
        URL.revokeObjectURL(p.previewUrl)
      }
    }
  }, [])

  useEffect(() => {
    if (!open) return
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !submitting) {
        e.preventDefault()
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, submitting, onClose])

  if (!open) return null

  const pickOnlinePhone = (item: OnlinePhone) => {
    setPhone(item.phone_number)
    if (item.display_name && !homeownerName.trim()) {
      setHomeownerName(item.display_name)
    }
  }

  const handleAudioChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0] ?? null
    if (file) {
      setAudioFile(file)
      setError(null)
    }
    e.target.value = ''
  }

  const handlePhotosChange = (e: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []).filter((f) =>
      f.type.startsWith('image/') || /\.(jpe?g|png|webp|heic|gif)$/i.test(f.name)
    )
    if (files.length > 0) {
      const additions: StagedPhoto[] = files.map((file) => ({
        id: `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
        file,
        previewUrl: URL.createObjectURL(file),
      }))
      setStagedPhotos((prev) => [...prev, ...additions])
      setError(null)
    }
    e.target.value = ''
  }

  const removePhoto = (id: string) => {
    setStagedPhotos((prev) => {
      const target = prev.find((p) => p.id === id)
      if (target) URL.revokeObjectURL(target.previewUrl)
      return prev.filter((p) => p.id !== id)
    })
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    const trimmedPhone = phone.trim()
    const trimmedAddress = address.trim()

    if (!trimmedPhone) {
      setError('Please enter the homeowner phone number.')
      return
    }
    if (!trimmedAddress) {
      setError('Please enter the property street address.')
      return
    }
    if (mode === 'bulk_upload' && !audioFile && stagedPhotos.length === 0) {
      setError('Please upload a visit audio recording and/or at least one visit photo.')
      return
    }

    setSubmitting(true)
    setError(null)
    setStatusMessage(null)

    try {
      let bulkAudioMediaId: string | null = null
      const bulkPhotoMediaIds: string[] = []

      if (mode === 'bulk_upload') {
        const totalFiles = (audioFile ? 1 : 0) + stagedPhotos.length
        let uploadedCount = 0
        setStatusMessage(`Uploading visit files (0/${totalFiles})…`)

        const tasks: Array<Promise<void>> = []

        if (audioFile) {
          tasks.push(
            onUploadMedia(audioFile, {
              role: 'homeowner_voice',
              uploadedBy: 'installer',
            }).then((res) => {
              bulkAudioMediaId = res.media_id
              uploadedCount += 1
              setStatusMessage(`Uploading visit files (${uploadedCount}/${totalFiles})…`)
            })
          )
        }

        stagedPhotos.forEach((item, idx) => {
          tasks.push(
            onUploadMedia(item.file, {
              role: 'homeowner_photo',
              uploadedBy: 'homeowner',
            }).then((res) => {
              bulkPhotoMediaIds[idx] = res.media_id
              uploadedCount += 1
              setStatusMessage(`Uploading visit files (${uploadedCount}/${totalFiles})…`)
            })
          )
        })

        await Promise.all(tasks)
        setStatusMessage('Transcribing audio & analyzing visit photos…')
      }

      await onCreate({
        homeowner_phone: trimmedPhone,
        homeowner_name: homeownerName.trim() || null,
        address: trimmedAddress,
        mode,
        initial_note: initialNote.trim() || null,
        bulk_audio_media_id: bulkAudioMediaId,
        bulk_photo_media_ids: bulkPhotoMediaIds.filter(Boolean),
      })
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create project')
    } finally {
      setSubmitting(false)
      setStatusMessage(null)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="new-audit-modal-title"
      onClick={() => {
        if (!submitting) onClose()
      }}
    >
      <div
        className="rsc-fade-in flex max-h-[90vh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex shrink-0 items-center justify-between border-b border-slate-200/90 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200/80">
              {mode === 'bulk_upload' ? (
                <UploadCloud className="h-4 w-4" />
              ) : (
                <Plus className="h-4 w-4" />
              )}
            </span>
            <div>
              <h2
                id="new-audit-modal-title"
                className="text-sm font-semibold tracking-tight text-slate-900"
              >
                Create New Project
              </h2>
              <p className="text-[11px] text-slate-500">
                {mode === 'bulk_upload'
                  ? 'Upload the recorded visit conversation and photos to auto-fill the checklist.'
                  : 'Dispatches the AI pre-install checklist directly to the homeowner.'}
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            aria-label="Close modal"
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-600 disabled:opacity-40 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Form */}
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className="rsc-scrollbar flex-1 space-y-4 overflow-y-auto px-5 py-4"
        >
          {error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-800">
              {error}
            </div>
          )}

          {/* Collection Mode */}
          <div className="space-y-1.5">
            <span className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              Collection Mode
            </span>
            <div className="grid grid-cols-2 gap-2.5">
              <button
                type="button"
                disabled={submitting}
                onClick={() => setMode('homeowner')}
                className={`flex items-start gap-2.5 rounded-xl border p-3 text-left transition-colors cursor-pointer ${
                  mode === 'homeowner'
                    ? 'border-slate-900 bg-slate-50 ring-1 ring-inset ring-slate-900/10'
                    : 'border-slate-200 bg-white hover:bg-slate-50'
                }`}
              >
                <User
                  className={`mt-0.5 h-4 w-4 shrink-0 ${
                    mode === 'homeowner' ? 'text-slate-900' : 'text-slate-400'
                  }`}
                />
                <div>
                  <p className="text-xs font-semibold text-slate-900">Homeowner Self-Check</p>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    AI guides homeowner via chat &amp; photos
                  </p>
                </div>
              </button>

              <button
                type="button"
                disabled={submitting}
                onClick={() => setMode('bulk_upload')}
                className={`flex items-start gap-2.5 rounded-xl border p-3 text-left transition-colors cursor-pointer ${
                  mode === 'bulk_upload'
                    ? 'border-slate-900 bg-slate-50 ring-1 ring-inset ring-slate-900/10'
                    : 'border-slate-200 bg-white hover:bg-slate-50'
                }`}
              >
                <UploadCloud
                  className={`mt-0.5 h-4 w-4 shrink-0 ${
                    mode === 'bulk_upload' ? 'text-slate-900' : 'text-slate-400'
                  }`}
                />
                <div>
                  <p className="text-xs font-semibold text-slate-900">Bulk After-Visit Upload</p>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    Upload visit audio recording &amp; all site photos
                  </p>
                </div>
              </button>
            </div>
          </div>

          {/* Homeowner Phone + Online Quick Chips */}
          <div className="space-y-1.5">
            <label
              htmlFor="new-audit-phone"
              className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Homeowner Phone <span className="text-rose-500">*</span>
            </label>
            <div className="relative">
              <Phone className="pointer-events-none absolute top-2.5 left-3 h-3.5 w-3.5 text-slate-400" />
              <input
                id="new-audit-phone"
                type="tel"
                required
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                placeholder="+49 170 1234567"
                className="w-full rounded-lg border border-slate-200 bg-white py-2 pr-3 pl-9 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/15"
              />
            </div>

            {mode === 'homeowner' && onlinePhones.length > 0 && (
              <div className="pt-1">
                <p className="mb-1.5 flex items-center gap-1 text-[11px] font-medium text-emerald-700">
                  <Wifi className="h-3 w-3" />
                  Online now — click to fill:
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {onlinePhones.map((item) => {
                    const selected = phone.trim() === item.phone_number
                    return (
                      <button
                        key={item.phone_number}
                        type="button"
                        onClick={() => pickOnlinePhone(item)}
                        className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer ${
                          selected
                            ? 'border-slate-900 bg-slate-900 text-white'
                            : 'border-slate-200 bg-slate-50 text-slate-700 hover:border-slate-300 hover:bg-slate-100'
                        }`}
                      >
                        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />
                        <span>{item.display_name || item.phone_number}</span>
                        {item.display_name && (
                          <span className={`font-mono text-[10px] ${selected ? 'text-white/70' : 'text-slate-400'}`}>
                            {item.phone_number}
                          </span>
                        )}
                      </button>
                    )
                  })}
                </div>
              </div>
            )}
          </div>

          {/* Homeowner Name & Address */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label
                htmlFor="new-audit-name"
                className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
              >
                Homeowner Name
              </label>
              <div className="relative">
                <User className="pointer-events-none absolute top-2.5 left-3 h-3.5 w-3.5 text-slate-400" />
                <input
                  id="new-audit-name"
                  type="text"
                  value={homeownerName}
                  onChange={(e) => setHomeownerName(e.target.value)}
                  placeholder="e.g. Familie Becker"
                  className="w-full rounded-lg border border-slate-200 bg-white py-2 pr-3 pl-9 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/15"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="new-audit-address"
                className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
              >
                Property Address <span className="text-rose-500">*</span>
              </label>
              <div className="relative">
                <MapPin className="pointer-events-none absolute top-2.5 left-3 h-3.5 w-3.5 text-slate-400" />
                <input
                  id="new-audit-address"
                  type="text"
                  required
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  placeholder="Kastanienallee 14, 10435 Berlin"
                  className="w-full rounded-lg border border-slate-200 bg-white py-2 pr-3 pl-9 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/15"
                />
              </div>
            </div>
          </div>

          {/* Bulk After-Visit Upload Inputs */}
          {mode === 'bulk_upload' && (
            <div className="space-y-3 rounded-xl border border-slate-200/90 bg-slate-50/70 p-3.5">
              {/* Input 1: Bulk Audio Recording */}
              <div className="space-y-1.5">
                <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-600">
                  1. Visit Audio Recording
                </label>
                <p className="text-[11px] text-slate-500">
                  Full conversation recording between the installer and client (MP3, WAV, M4A, OGG, WebM).
                </p>

                <input
                  ref={audioInputRef}
                  type="file"
                  accept="audio/*,.mp3,.wav,.m4a,.ogg,.webm,.aac,.flac"
                  onChange={handleAudioChange}
                  className="hidden"
                />

                {audioFile ? (
                  <div className="flex items-center justify-between gap-2.5 rounded-xl border border-slate-300 bg-white px-3 py-2.5">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-100 text-slate-700">
                        <FileAudio className="h-4 w-4" />
                      </span>
                      <div className="min-w-0">
                        <p className="truncate text-xs font-semibold text-slate-900">
                          {audioFile.name}
                        </p>
                        <p className="text-[11px] text-slate-500">
                          {formatFileSize(audioFile.size)}
                        </p>
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        disabled={submitting}
                        onClick={() => audioInputRef.current?.click()}
                        className="rounded-lg border border-slate-200 px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50 cursor-pointer"
                      >
                        Replace
                      </button>
                      <button
                        type="button"
                        disabled={submitting}
                        onClick={() => setAudioFile(null)}
                        aria-label="Remove audio file"
                        className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600 cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => audioInputRef.current?.click()}
                    className="flex w-full items-center justify-center gap-2 rounded-xl border border-dashed border-slate-300 bg-white px-4 py-3.5 text-xs font-semibold text-slate-700 transition-colors hover:border-slate-400 hover:bg-slate-50 hover:text-slate-900 cursor-pointer"
                  >
                    <FileAudio className="h-4 w-4 text-slate-600" />
                    <span>Select visit audio file</span>
                  </button>
                )}
              </div>

              {/* Input 2: All Visit Photos */}
              <div className="space-y-1.5 border-t border-slate-200/80 pt-3">
                <div className="flex items-center justify-between gap-2">
                  <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-600">
                    2. Visit Photos ({stagedPhotos.length})
                  </label>
                  {stagedPhotos.length > 0 && (
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={() => photosInputRef.current?.click()}
                      className="inline-flex items-center gap-1 text-[11px] font-semibold text-slate-700 hover:text-slate-900 cursor-pointer"
                    >
                      <Plus className="h-3 w-3" />
                      Add more
                    </button>
                  )}
                </div>
                <p className="text-[11px] text-slate-500">
                  Upload all site photos taken during the visit — AI classifies each photo to its checklist point.
                </p>

                <input
                  ref={photosInputRef}
                  type="file"
                  accept="image/*"
                  multiple
                  onChange={handlePhotosChange}
                  className="hidden"
                />

                {stagedPhotos.length === 0 ? (
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => photosInputRef.current?.click()}
                    className="flex w-full items-center justify-center gap-2 rounded-xl border border-dashed border-slate-300 bg-white px-4 py-3.5 text-xs font-semibold text-slate-700 transition-colors hover:border-slate-400 hover:bg-slate-50 hover:text-slate-900 cursor-pointer"
                  >
                    <ImagePlus className="h-4 w-4 text-slate-600" />
                    <span>Select all visit photos</span>
                  </button>
                ) : (
                  <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
                    {stagedPhotos.map((item) => (
                      <div
                        key={item.id}
                        className="group relative overflow-hidden rounded-lg border border-slate-200 bg-white"
                      >
                        <img
                          src={item.previewUrl}
                          alt={item.file.name}
                          className="h-16 w-full object-cover"
                        />
                        <button
                          type="button"
                          disabled={submitting}
                          onClick={() => removePhoto(item.id)}
                          aria-label={`Remove ${item.file.name}`}
                          className="absolute top-1 right-1 flex h-5 w-5 items-center justify-center rounded-full bg-slate-900/75 text-white opacity-90 transition-opacity hover:bg-rose-600 cursor-pointer"
                        >
                          <X className="h-3 w-3" />
                        </button>
                        <p className="truncate px-1.5 py-0.5 text-[10px] text-slate-500">
                          {item.file.name}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Initial Installer Note */}
          <div className="space-y-1.5">
            <label
              htmlFor="new-audit-note"
              className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Initial Installer Note
            </label>
            <textarea
              id="new-audit-note"
              rows={2}
              value={initialNote}
              onChange={(e) => setInitialNote(e.target.value)}
              placeholder="Optional context (e.g., verify meter cabinet space for 12 kWp + wallbox)..."
              className="w-full resize-none rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/15"
            />
          </div>

          {/* Actions */}
          <div className="flex items-center justify-between gap-2 border-t border-slate-100 pt-3">
            <span className="truncate text-[11px] font-medium text-slate-600">
              {statusMessage ?? ''}
            </span>
            <div className="flex shrink-0 items-center gap-2">
              <button
                type="button"
                disabled={submitting}
                onClick={onClose}
                className="rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
              >
                {submitting ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    {mode === 'bulk_upload' ? 'Processing…' : 'Creating…'}
                  </>
                ) : mode === 'bulk_upload' ? (
                  <>
                    <UploadCloud className="h-3.5 w-3.5" />
                    Upload &amp; Process Visit
                  </>
                ) : (
                  <>
                    <Plus className="h-3.5 w-3.5" />
                    Create &amp; Open Audit
                  </>
                )}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  )
}
