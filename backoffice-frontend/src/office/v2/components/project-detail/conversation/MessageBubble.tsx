import { type ReactNode, useState } from 'react'
import {
  AlertCircle,
  Bot,
  Camera,
  Check,
  CheckCheck,
  Clock,
  CornerUpLeft,
  ExternalLink,
  FileText,
  ImageOff,
  Loader2,
  ShieldCheck,
  User,
} from 'lucide-react'
import type {
  AttachmentRole,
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

function getImageRoleBadge(role?: AttachmentRole | null): {
  label: string
  className: string
} {
  switch (role) {
    case 'annotated_retake':
      return {
        label: 'Annotated Retake',
        className: 'bg-amber-500/95 text-white',
      }
    case 'reference_example':
      return {
        label: 'Reference Example',
        className: 'bg-indigo-600/90 text-white',
      }
    case 'homeowner_photo':
    default:
      return {
        label: 'Homeowner Photo',
        className: 'bg-slate-900/80 text-white',
      }
  }
}

function DeliveryStatusIndicator({ status }: { status: MessageDeliveryStatus }) {
  switch (status) {
    case 'sending':
      return (
        <span className="inline-flex items-center gap-0.5 text-slate-400" title="Sending">
          <Clock className="h-3 w-3" />
          <span className="text-[10px]">Sending</span>
        </span>
      )
    case 'sent':
      return (
        <span className="inline-flex items-center gap-0.5 text-slate-400" title="Sent">
          <Check className="h-3 w-3" />
          <span className="text-[10px]">Sent</span>
        </span>
      )
    case 'delivered':
      return (
        <span className="inline-flex items-center gap-0.5 text-slate-500" title="Delivered">
          <CheckCheck className="h-3 w-3" />
          <span className="text-[10px]">Delivered</span>
        </span>
      )
    case 'read':
      return (
        <span className="inline-flex items-center gap-0.5 text-sky-600" title="Read">
          <CheckCheck className="h-3 w-3" />
          <span className="text-[10px]">Read</span>
        </span>
      )
    case 'processing':
      return (
        <span className="inline-flex items-center gap-1 text-indigo-600" title="AI Processing">
          <Loader2 className="h-3 w-3 animate-spin" />
          <span className="text-[10px]">Processing</span>
        </span>
      )
    case 'failed':
      return (
        <span className="inline-flex items-center gap-0.5 text-rose-600" title="Delivery failed">
          <AlertCircle className="h-3 w-3" />
          <span className="text-[10px] font-medium">Failed</span>
        </span>
      )
    default:
      return null
  }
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
      <mark key={idx} className="rounded bg-amber-200/80 px-0.5 text-slate-900">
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
  const roleBadge = getImageRoleBadge(attachment.role)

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
      className="group relative flex w-full max-w-[260px] flex-col overflow-hidden rounded-xl border border-slate-200/90 bg-slate-100 text-left transition-all hover:border-slate-300 hover:shadow-sm focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
    >
      <div className="relative aspect-[16/10] w-full overflow-hidden bg-slate-100">
        {imgFailed ? (
          <div className="flex h-full w-full flex-col items-center justify-center gap-1.5 px-3 text-center text-slate-400">
            <ImageOff className="h-5 w-5" />
            <span className="truncate text-[11px] font-medium text-slate-500">
              {attachment.caption || attachment.media_id}
            </span>
          </div>
        ) : (
          <img
            src={src}
            alt={attachment.caption || roleBadge.label}
            loading="lazy"
            onError={() => setImgFailed(true)}
            className="h-full w-full object-cover transition-transform duration-200 group-hover:scale-[1.03]"
          />
        )}

        <span
          className={`absolute top-2 left-2 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold backdrop-blur-xs ${roleBadge.className}`}
        >
          <Camera className="h-2.5 w-2.5" />
          {roleBadge.label}
        </span>

        <span className="absolute right-2 bottom-2 inline-flex items-center gap-1 rounded-full bg-slate-950/75 px-2 py-0.5 text-[10px] font-medium text-white opacity-0 transition-opacity group-hover:opacity-100">
          Inspect
          <ExternalLink className="h-2.5 w-2.5" />
        </span>
      </div>

      {attachment.caption && (
        <div className="border-t border-slate-200/70 bg-white/95 px-2.5 py-1.5 text-[11px] text-slate-600">
          <span className="line-clamp-1">{attachment.caption}</span>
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
  const isAgent = role === 'agent'

  const imageAttachments = message.attachments.filter((a) => a.kind === 'image')
  const audioAttachments = message.attachments.filter((a) => a.kind === 'audio')
  const documentAttachments = message.attachments.filter((a) => a.kind === 'document')

  const bubbleClasses = isInstaller
    ? 'border-emerald-200/90 bg-emerald-50/75 text-slate-900 shadow-[0_1px_2px_rgba(5,150,105,0.06)]'
    : isAgent
      ? 'border-indigo-200/75 bg-indigo-50/55 text-slate-900 shadow-[0_1px_2px_rgba(79,70,229,0.05)]'
      : 'border-slate-200/90 bg-white text-slate-900 shadow-[0_1px_2px_rgba(15,23,42,0.04)]'

  const avatarClasses = isInstaller
    ? 'bg-emerald-600 text-white'
    : isAgent
      ? 'bg-indigo-600 text-white'
      : 'bg-slate-100 text-slate-600 ring-1 ring-inset ring-slate-200'

  return (
    <div
      data-message-id={message.message_id}
      className={`flex w-full gap-2.5 ${isHomeowner ? 'justify-start' : 'justify-end'}`}
    >
      {/* Left avatar for Homeowner */}
      {isHomeowner && (
        <div
          className={`mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${avatarClasses}`}
          title={message.sender.name}
        >
          <User className="h-3.5 w-3.5" />
        </div>
      )}

      <div
        className={`flex max-w-[85%] flex-col sm:max-w-[74%] ${
          isHomeowner ? 'items-start' : 'items-end'
        }`}
      >
        {/* Role & Sender Label */}
        <div
          className={`mb-1 flex flex-wrap items-center gap-1.5 px-1 text-[11px] ${
            isHomeowner ? 'justify-start' : 'justify-end'
          }`}
        >
          <span className="font-semibold text-slate-700">{message.sender.name}</span>
          {isAgent && (
            <span className="inline-flex items-center gap-1 rounded-full bg-indigo-100/90 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700">
              <Bot className="h-2.5 w-2.5" />
              AI Agent
            </span>
          )}
          {isInstaller && (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-800 ring-1 ring-inset ring-emerald-600/20">
              <ShieldCheck className="h-2.5 w-2.5" />
              Installer Intervention
            </span>
          )}
        </div>

        {/* Message Card */}
        <div
          className={`w-full space-y-2.5 rounded-2xl border px-3.5 py-2.5 transition-all duration-300 ${bubbleClasses} ${
            highlighted
              ? 'ring-2 ring-indigo-500 ring-offset-2 ring-offset-slate-50'
              : ''
          }`}
        >
          {/* Quoted reply preview */}
          {replyToMessage && (
            <button
              type="button"
              onClick={() => onJumpToMessage?.(replyToMessage.message_id)}
              className="flex w-full items-start gap-2 rounded-lg border-l-2 border-slate-400/70 bg-white/70 px-2.5 py-1.5 text-left text-[11px] text-slate-600 transition-colors hover:bg-white"
            >
              <CornerUpLeft className="mt-0.5 h-3 w-3 shrink-0 text-slate-400" />
              <div className="min-w-0">
                <span className="font-semibold text-slate-700">{replyToMessage.sender.name}</span>
                <p className="truncate text-slate-500">
                  {replyToMessage.text ||
                    (replyToMessage.attachments.length > 0 ? 'Attachment' : 'Previous message')}
                </p>
              </div>
            </button>
          )}

          {/* Message text */}
          {message.text && (
            <p className="whitespace-pre-wrap text-[13.5px] leading-relaxed text-slate-800">
              {highlightSearchText(message.text, searchQuery)}
            </p>
          )}

          {/* Audio / Voice Note attachments */}
          {audioAttachments.length > 0 && (
            <div className="space-y-2">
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
              className={`grid gap-2 ${
                imageAttachments.length > 1 ? 'grid-cols-1 sm:grid-cols-2' : 'grid-cols-1'
              }`}
            >
              {imageAttachments.map((att) => (
                <InlineImageAttachment
                  key={att.media_id}
                  attachment={att}
                  attachmentsByKey={attachmentsByKey}
                  photoFileLookup={photoFileLookup}
                  onOpenPhoto={(photoFile) =>
                    onNavigateIntent({ tab: 'photos', photoFile })
                  }
                />
              ))}
            </div>
          )}

          {/* Document attachments */}
          {documentAttachments.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {documentAttachments.map((att) => (
                <a
                  key={att.media_id}
                  href={att.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:border-slate-300 hover:text-slate-900"
                >
                  <FileText className="h-3.5 w-3.5 text-slate-400" />
                  <span className="max-w-[180px] truncate">{att.caption || att.media_id}</span>
                  <ExternalLink className="h-3 w-3 text-slate-400" />
                </a>
              ))}
            </div>
          )}

          {/* Quick replies offered by AI agent */}
          {message.quick_replies && message.quick_replies.length > 0 && (
            <div className="border-t border-slate-200/60 pt-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-400">
                  Options offered:
                </span>
                {message.quick_replies.map((qr) => (
                  <span
                    key={qr.id}
                    className="inline-flex items-center rounded-full border border-indigo-200/80 bg-white/90 px-2.5 py-0.5 text-[11px] font-medium text-slate-600"
                  >
                    {qr.label}
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Footer: Timestamp & Delivery Status */}
        <div
          className={`mt-1 flex items-center gap-2 px-1 text-[10.5px] text-slate-400 ${
            isHomeowner ? 'justify-start' : 'justify-end'
          }`}
        >
          <span
            className="font-mono tabular-nums"
            title={formatDateShort(message.created_at)}
          >
            {formatTimeShort(message.created_at)}
          </span>
          {!isHomeowner && <DeliveryStatusIndicator status={message.delivery_status} />}
          {isHomeowner && message.delivery_status === 'processing' && (
            <DeliveryStatusIndicator status="processing" />
          )}
        </div>
      </div>

      {/* Right avatar for Agent / Installer */}
      {!isHomeowner && (
        <div
          className={`mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${avatarClasses}`}
          title={message.sender.name}
        >
          {isInstaller ? (
            <ShieldCheck className="h-3.5 w-3.5" />
          ) : (
            <Bot className="h-3.5 w-3.5" />
          )}
        </div>
      )}
    </div>
  )
}
