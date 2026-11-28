import { useEffect, useState } from 'react'
import { Download, X, ZoomIn, ZoomOut } from 'lucide-react'
import type { ChatAttachment } from '../api'

interface ImageLightboxProps {
  attachment: ChatAttachment | null
  senderName?: string
  onClose: () => void
}

const ROLE_LABEL: Record<NonNullable<ChatAttachment['role']>, string> = {
  homeowner_photo: 'Uploaded Photo',
  homeowner_voice: 'Voice Note',
  agent_voice: 'Voice Instruction',
  reference_example: 'Reference Example',
  annotated_retake: 'Retake Guide',
}

export function ImageLightbox({ attachment, senderName, onClose }: ImageLightboxProps) {
  const [zoomed, setZoomed] = useState(false)

  useEffect(() => {
    setZoomed(false)
  }, [attachment])

  useEffect(() => {
    if (!attachment) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [attachment, onClose])

  if (!attachment) return null

  return (
    <div
      className="fixed inset-0 z-50 flex flex-col bg-black/90 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-label="Image preview"
      onClick={onClose}
    >
      {/* Top bar */}
      <div
        className="flex items-center justify-between px-4 py-3 text-white bg-black/40"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="min-w-0 flex items-center gap-2.5">
          {attachment.role && (
            <span className="shrink-0 rounded-full bg-emerald-500/20 border border-emerald-400/40 px-2.5 py-0.5 text-xs font-medium text-emerald-200">
              {ROLE_LABEL[attachment.role]}
            </span>
          )}
          <span className="truncate text-sm font-medium text-white/90">
            {senderName ?? 'Image Attachment'}
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setZoomed((z) => !z)}
            className="rounded-full p-2 text-white/80 hover:bg-white/15 hover:text-white transition-colors"
            title={zoomed ? 'Zoom out' : 'Zoom in'}
          >
            {zoomed ? <ZoomOut className="w-5 h-5" /> : <ZoomIn className="w-5 h-5" />}
          </button>
          <a
            href={attachment.url}
            download={attachment.caption || `${attachment.media_id}.jpg`}
            className="rounded-full p-2 text-white/80 hover:bg-white/15 hover:text-white transition-colors"
            title="Download image"
          >
            <Download className="w-5 h-5" />
          </a>
          <button
            type="button"
            onClick={onClose}
            className="rounded-full p-2 text-white/80 hover:bg-white/15 hover:text-white transition-colors"
            aria-label="Close preview"
          >
            <X className="w-5 h-5" />
          </button>
        </div>
      </div>

      {/* Image stage */}
      <div className="flex-1 overflow-auto flex items-center justify-center p-4">
        <img
          src={attachment.url}
          alt={attachment.caption || 'Chat image'}
          onClick={(e) => {
            e.stopPropagation()
            setZoomed((z) => !z)
          }}
          className={`rounded-lg shadow-2xl transition-transform duration-200 select-none ${
            zoomed
              ? 'max-w-none w-auto max-h-none scale-125 cursor-zoom-out'
              : 'max-h-[78vh] max-w-[92vw] object-contain cursor-zoom-in'
          }`}
        />
      </div>

      {/* Caption footer */}
      {attachment.caption && (
        <div
          className="px-6 py-3 text-center text-sm text-white/90 bg-black/50"
          onClick={(e) => e.stopPropagation()}
        >
          {attachment.caption}
        </div>
      )}
    </div>
  )
}
