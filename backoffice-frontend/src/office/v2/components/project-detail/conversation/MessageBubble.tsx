import { type ReactNode, useState } from 'react'
import {
  AlertTriangle,
  Bot,
  Check,
  CheckCheck,
  Clock,
  CornerUpLeft,
  ExternalLink,
  FileText,
  ImageOff,
  Loader2,
  ShieldAlert,
  Sparkles,
  Wrench,
} from 'lucide-react'
import type {
  ChatAttachment,
  ChatMessage,
  MessageDeliveryStatus,
} from '../../../../../api/contracts'
import type { ProjectNavigationIntent } from '../../../types'
import { formatDateShort, formatTimeShort, resolvePhotoSrc } from '../../../utils/formatters'
import { AudioMessagePlayer } from './AudioMessagePlayer'

export interface MessageBubbleProps {
  message: ChatMessage
  attachmentsByKey: Map<string, ChatAttachment>
  photoFileLookup: Map<string, string>
  replyToMessage?: ChatMessage | null
  searchQuery?: string
  highlighted?: boolean
  onNavigateIntent: (intent: ProjectNavigationIntent) => void
  onJumpToMessage?: (messageId: string) => void
}

function DeliveryTick({ status }: { status: MessageDeliveryStatus }) {
  if (status === 'sending') return <Clock className="w-3.5 h-3.5 text-slate-400" />
  if (status === 'failed') return <AlertTriangle className="w-3.5 h-3.5 text-rose-600" />
  if (status === 'processing') return <Loader2 className="w-3.5 h-3.5 animate-spin text-[#008069]" />
  if (status === 'sent') return <Check className="w-3.5 h-3.5 text-slate-500" />
  if (status === 'delivered') return <CheckCheck className="w-3.5 h-3.5 text-slate-500" />
  return <CheckCheck className="w-3.5 h-3.5 text-sky-500" />
}

function isAudioAttachment(att: ChatAttachment): boolean {
  return att.kind === 'audio' || att.mime_type.startsWith('audio/')
}

function isImageAttachment(att: ChatAttachment): boolean {
  return att.kind === 'image' || att.mime_type.startsWith('image/')
}

function highlightSearchText(text: string, query?: string): ReactNode {
  const q = query?.trim()
  if (!q) return text
  const escaped = q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const regex = new RegExp(`(${escaped})`, 'gi')
  const parts = text.split(regex)
  if (parts.length <= 1) return text

  return parts.map((part, idx) =>
    idx % 2 === 1 ? (
      <mark key={idx} className="rounded bg-amber-200/90 px-0.5 text-slate-900">
        {part}
      </mark>
    ) : (
      part
    )
  )
}

function InlineImageAttachment({
  attachment,
  attachmentsByKey,
  photoFileLookup,
  onOpenPhoto,
}: {
  attachment: ChatAttachment
  attachmentsByKey: Map<string, ChatAttachment>
  photoFileLookup: Map<string, string>
  onOpenPhoto: (photoFile: string) => void
}) {
  const [imgFailed, setImgFailed] = useState(false)

  const src =
    attachment.thumbnail_url ||
    attachment.url ||
    resolvePhotoSrc(attachment.caption || attachment.media_id, attachmentsByKey)

  const photoTarget =
    photoFileLookup.get(attachment.media_id) ??
    (attachment.caption ? photoFileLookup.get(attachment.caption) : undefined) ??
    (attachment.caption && /\.(jpe?g|png|webp|gif|svg)$/i.test(attachment.caption)
      ? attachment.caption
      : attachment.media_id)

  return (
    <button
      type="button"
      onClick={() => onOpenPhoto(photoTarget)}
      className="group relative overflow-hidden rounded-xl border border-black/10 bg-slate-100 text-left focus:outline-none focus:ring-2 focus:ring-[#00a884] cursor-pointer"
    >
      {imgFailed ? (
        <div className="flex h-36 w-56 flex-col items-center justify-center gap-1.5 px-3 text-center text-slate-400">
          <ImageOff className="h-5 w-5" />
          <span className="truncate text-[11px] font-medium text-slate-500">
            {attachment.caption || attachment.media_id}
          </span>
        </div>
      ) : (
        <img
          src={src}
          alt={attachment.caption || 'Attached site photo'}
          loading="lazy"
          onError={() => setImgFailed(true)}
          className="w-full max-h-64 object-cover group-hover:scale-[1.02] transition-transform duration-200"
        />
      )}

      {attachment.role === 'reference_example' && (
        <span className="absolute top-2 left-2 inline-flex items-center gap-1 rounded-full bg-slate-900/75 text-white px-2 py-0.5 text-[10px] font-semibold backdrop-blur-xs">
          <Sparkles className="w-2.5 h-2.5 text-emerald-300" />
          Reference Example
        </span>
      )}
      {attachment.role === 'annotated_retake' && (
        <span className="absolute top-2 left-2 inline-flex items-center gap-1 rounded-full bg-amber-600/90 text-white px-2 py-0.5 text-[10px] font-semibold">
          <ShieldAlert className="w-2.5 h-2.5" />
          Retake Guide
        </span>
      )}

      <span className="absolute right-2 bottom-2 inline-flex items-center gap-1 rounded-full bg-slate-950/70 px-2 py-0.5 text-[10px] font-medium text-white opacity-0 transition-opacity group-hover:opacity-100">
        Inspect
        <ExternalLink className="h-2.5 w-2.5" />
      </span>

      {attachment.caption && (
        <div className="px-2.5 py-1.5 bg-white/90 text-[11px] text-slate-700 truncate">
          {attachment.caption}
        </div>
      )}
    </button>
  )
}

export function MessageBubble({
  message,
  attachmentsByKey,
  photoFileLookup,
  replyToMessage,
  searchQuery,
  highlighted = false,
  onNavigateIntent,
  onJumpToMessage,
}: MessageBubbleProps) {
  const role = message.sender.role
  const isHomeowner = role === 'homeowner'
  const isInstaller = role === 'installer'

  const audioAttachments = message.attachments.filter(isAudioAttachment)
  const imageAttachments = message.attachments.filter(
    (a) => !isAudioAttachment(a) && isImageAttachment(a)
  )
  const documentAttachments = message.attachments.filter(
    (a) => !isAudioAttachment(a) && !isImageAttachment(a)
  )

  return (
    <div
      data-message-id={message.message_id}
      className={`flex flex-col ${isHomeowner ? 'items-start' : 'items-end'}`}
    >
      <div
        className={`max-w-[88%] sm:max-w-[74%] rounded-2xl px-3 py-2 shadow-xs space-y-2 transition-all duration-300 ${
          isHomeowner
            ? 'bg-white text-slate-900 rounded-tl-xs'
            : isInstaller
              ? 'bg-[#eef2ff] border border-indigo-200/80 text-slate-900 rounded-tr-xs'
              : 'bg-[#d9fdd3] text-slate-900 rounded-tr-xs'
        } ${highlighted ? 'ring-2 ring-[#00a884] ring-offset-2 ring-offset-[#efeae2]' : ''}`}
      >
        {/* Sender label inside bubble (matches chatui style) */}
        <div className="flex items-center gap-1.5 text-[11px] font-bold">
          {isInstaller ? (
            <span className="inline-flex items-center gap-1 text-indigo-700">
              <Wrench className="w-3 h-3" />
              {message.sender.name} · Installer
            </span>
          ) : isHomeowner ? (
            <span className="text-slate-700">{message.sender.name}</span>
          ) : (
            <span className="inline-flex items-center gap-1 text-[#008069]">
              <Bot className="w-3 h-3" />
              {message.sender.name}
            </span>
          )}
        </div>

        {/* Quoted reply preview */}
        {replyToMessage && (
          <button
            type="button"
            onClick={() => onJumpToMessage?.(replyToMessage.message_id)}
            className="flex w-full items-start gap-2 rounded-lg border-l-[3px] border-[#00a884] bg-black/5 px-2.5 py-1.5 text-left text-[11px] text-slate-600 transition-colors hover:bg-black/8 cursor-pointer"
          >
            <CornerUpLeft className="mt-0.5 h-3 w-3 shrink-0 text-[#008069]" />
            <div className="min-w-0">
              <span className="font-semibold text-slate-800">{replyToMessage.sender.name}</span>
              <p className="truncate text-slate-600">
                {replyToMessage.text ||
                  (replyToMessage.attachments.length > 0 ? 'Attachment' : 'Previous message')}
              </p>
            </div>
          </button>
        )}

        {/* Voice instruction / voice note attachments */}
        {audioAttachments.length > 0 && (
          <div className="space-y-1.5">
            {audioAttachments.map((att) => (
              <AudioMessagePlayer
                key={att.media_id}
                attachment={att}
                senderRole={role}
                messageText={message.text}
              />
            ))}
          </div>
        )}

        {/* Image attachments */}
        {imageAttachments.length > 0 && (
          <div
            className={`grid gap-1.5 ${
              imageAttachments.length > 1 ? 'grid-cols-2' : 'grid-cols-1'
            }`}
          >
            {imageAttachments.map((att) => (
              <InlineImageAttachment
                key={att.media_id}
                attachment={att}
                attachmentsByKey={attachmentsByKey}
                photoFileLookup={photoFileLookup}
                onOpenPhoto={(photoFile) => onNavigateIntent({ tab: 'photos', photoFile })}
              />
            ))}
          </div>
        )}

        {/* Document attachments */}
        {documentAttachments.length > 0 && (
          <div className="space-y-1">
            {documentAttachments.map((att) => (
              <a
                key={att.media_id}
                href={att.url}
                target="_blank"
                rel="noreferrer"
                className="flex items-center gap-2 rounded-lg border border-black/10 bg-black/5 px-2.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-black/10"
              >
                <FileText className="w-4 h-4 text-slate-500 shrink-0" />
                <span className="truncate">{att.caption || att.media_id}</span>
              </a>
            ))}
          </div>
        )}

        {/* Message text / instruction transcript */}
        {message.text && (
          <p className="text-[14px] leading-relaxed whitespace-pre-wrap break-words text-slate-900">
            {highlightSearchText(message.text, searchQuery)}
          </p>
        )}

        {/* Inline bottom-right timestamp + delivery ticks */}
        <div
          className="flex items-center justify-end gap-1 text-[10px] text-slate-500 pt-0.5"
          title={formatDateShort(message.created_at)}
        >
          <span>{formatTimeShort(message.created_at)}</span>
          {!isHomeowner && <DeliveryTick status={message.delivery_status} />}
          {isHomeowner && message.delivery_status === 'processing' && (
            <DeliveryTick status="processing" />
          )}
        </div>
      </div>

      {/* Quick reply pills (matching chatui pill styling below bubble) */}
      {message.quick_replies && message.quick_replies.length > 0 && (
        <div className="flex flex-wrap gap-1.5 mt-1.5">
          {message.quick_replies.map((qr) => (
            <span
              key={qr.id}
              className="rounded-full bg-white text-[#008069] border border-[#00a884]/40 shadow-2xs text-xs font-semibold px-3 py-1"
            >
              {qr.label}
            </span>
          ))}
        </div>
      )}
    </div>
  )
}
