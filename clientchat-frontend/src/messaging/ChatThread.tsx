import {
  useEffect,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type KeyboardEvent,
} from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  Bot,
  Camera,
  Check,
  CheckCheck,
  CheckCircle2,
  Clock,
  FileText,
  ImagePlus,
  Loader2,
  Mic,
  Send,
  ShieldAlert,
  Sparkles,
  Trash2,
  Upload,
  Video,
  Wrench,
  X,
} from 'lucide-react'
import type {
  ChatAttachment,
  HomeTourVideoUploadResponse,
  MediaUploadResponse,
  ThreadSummary,
} from '../api'
import {
  formatDateDivider,
  formatMessageTime,
  getInitials,
} from './formatters'
import type { AgentTypingState, StagedAttachment, UiChatMessage } from './types'
import { VoiceMessageBubble } from './VoiceMessageBubble'

interface ChatThreadProps {
  thread: ThreadSummary
  messages: UiChatMessage[]
  loading: boolean
  agentTyping: AgentTypingState
  autoPlayVoice: boolean
  onBack: () => void
  onUploadMedia: (file: File, threadId: string) => Promise<MediaUploadResponse>
  onUploadHomeTourVideo: (
    threadId: string,
    file: File,
    opts?: {
      zoneName?: string
      note?: string
      onProgress?: (percent: number) => void
    }
  ) => Promise<HomeTourVideoUploadResponse>
  onSendMessage: (opts: {
    threadId: string
    text?: string
    attachments?: Array<{ media: MediaUploadResponse; caption?: string; previewUrl?: string }>
  }) => void
  onTypingChange: (threadId: string, isTyping: boolean) => void
  onOpenLightbox: (attachment: ChatAttachment, senderName: string) => void
}

interface ReadyAttachment extends StagedAttachment {
  media?: MediaUploadResponse
}

const WALLPAPER_STYLE = {
  backgroundColor: '#efeae2',
  backgroundImage: `url("data:image/svg+xml,%3Csvg width='60' height='60' viewBox='0 0 60 60' xmlns='http://www.w3.org/2000/svg'%3E%3Cg fill='none' fill-rule='evenodd'%3E%3Cg fill='%23b5aa99' fill-opacity='0.14'%3E%3Cpath d='M36 34v-4h-2v4h-4v2h4v4h2v-4h4v-2h-4zm0-30V0h-2v4h-4v2h4v4h2V6h4V4h-4zM6 34v-4H4v4H0v2h4v4h2v-4h4v-2H6zM6 4V0H4v4H0v2h4v4h2V6h4V4H6z'/%3E%3C/g%3E%3C/g%3E%3C/svg%3E")`,
}

function DeliveryTick({ status }: { status: UiChatMessage['delivery_status'] }) {
  if (status === 'sending') return <Clock className="w-3.5 h-3.5 text-slate-400" />
  if (status === 'failed') return <AlertTriangle className="w-3.5 h-3.5 text-rose-600" />
  if (status === 'sent') return <Check className="w-3.5 h-3.5 text-slate-500" />
  if (status === 'delivered' || status === 'processing') {
    return <CheckCheck className="w-3.5 h-3.5 text-slate-500" />
  }
  return <CheckCheck className="w-3.5 h-3.5 text-sky-500" />
}

function isAudioAttachment(att: ChatAttachment): boolean {
  return att.kind === 'audio' || att.mime_type.startsWith('audio/')
}

function isImageAttachment(att: ChatAttachment): boolean {
  return att.kind === 'image' || att.mime_type.startsWith('image/')
}

const HOME_TOUR_ZONES = [
  'Solar Installation Room',
  'Utility / Boiler Room',
  'Basement',
  'Garage',
]

function formatRecTime(seconds: number): string {
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return `${m}:${s.toString().padStart(2, '0')}`
}

export function ChatThread({
  thread,
  messages,
  loading,
  agentTyping,
  autoPlayVoice,
  onBack,
  onUploadMedia,
  onUploadHomeTourVideo,
  onSendMessage,
  onTypingChange,
  onOpenLightbox,
}: ChatThreadProps) {
  const [draft, setDraft] = useState('')
  const [staged, setStaged] = useState<ReadyAttachment[]>([])
  const [isDragOver, setIsDragOver] = useState(false)

  // Post-questionnaire optional POV home tour video upload state
  const [homeTourZone, setHomeTourZone] = useState(HOME_TOUR_ZONES[0])
  const [isUploadingTourVideo, setIsUploadingTourVideo] = useState(false)
  const [tourVideoProgress, setTourVideoProgress] = useState(0)
  const [tourVideoName, setTourVideoName] = useState<string | null>(null)
  const [tourVideoError, setTourVideoError] = useState<string | null>(null)

  // Voice note recording state (homeowner reply)
  const [isRecording, setIsRecording] = useState(false)
  const [isUploadingVoice, setIsUploadingVoice] = useState(false)
  const [recordingSec, setRecordingSec] = useState(0)
  const [micError, setMicError] = useState<string | null>(null)

  const bottomRef = useRef<HTMLDivElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const cameraInputRef = useRef<HTMLInputElement | null>(null)
  const videoInputRef = useRef<HTMLInputElement | null>(null)
  const typingTimeoutRef = useRef<number | null>(null)
  const stagedRef = useRef<ReadyAttachment[]>(staged)
  stagedRef.current = staged

  const recorderRef = useRef<MediaRecorder | null>(null)
  const recorderChunksRef = useRef<Blob[]>([])
  const recorderStreamRef = useRef<MediaStream | null>(null)
  const recorderTimerRef = useRef<number | null>(null)
  const shouldSendRecordingRef = useRef(false)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length, agentTyping.isTyping, thread.thread_id])

  const cleanupRecorder = () => {
    if (recorderTimerRef.current !== null) {
      window.clearInterval(recorderTimerRef.current)
      recorderTimerRef.current = null
    }
    if (recorderStreamRef.current) {
      for (const track of recorderStreamRef.current.getTracks()) track.stop()
      recorderStreamRef.current = null
    }
    recorderRef.current = null
    setIsRecording(false)
    setRecordingSec(0)
  }

  useEffect(() => {
    return () => {
      for (const item of stagedRef.current) {
        URL.revokeObjectURL(item.previewUrl)
      }
      shouldSendRecordingRef.current = false
      if (recorderRef.current && recorderRef.current.state !== 'inactive') {
        recorderRef.current.stop()
      }
      cleanupRecorder()
    }
  }, [])

  useEffect(() => {
    setDraft('')
    setMicError(null)
    setTourVideoError(null)
    setTourVideoProgress(0)
    setTourVideoName(null)
    setIsUploadingTourVideo(false)
    setStaged((prev) => {
      for (const item of prev) URL.revokeObjectURL(item.previewUrl)
      return []
    })
  }, [thread.thread_id])

  const handleHomeTourVideoSelected = async (file: File) => {
    setTourVideoError(null)
    const lowerName = file.name.toLowerCase()
    const isVideoFile =
      file.type.startsWith('video/') ||
      /\.(mp4|mov|webm|m4v|mkv|avi|3gp|mpeg|mpg|ogv)$/i.test(lowerName)
    if (!isVideoFile) {
      setTourVideoError('Please select a video file (.mp4, .mov, .webm, or .m4v).')
      return
    }
    if (file.size === 0) {
      setTourVideoError('Selected video file is empty.')
      return
    }
    if (file.size > 500 * 1024 * 1024) {
      setTourVideoError('Video file exceeds the 500 MB limit. Please record a shorter clip.')
      return
    }
    setIsUploadingTourVideo(true)
    setTourVideoProgress(0)
    setTourVideoName(file.name)
    try {
      await onUploadHomeTourVideo(thread.thread_id, file, {
        zoneName: homeTourZone,
        onProgress: (pct) => setTourVideoProgress(pct),
      })
    } catch (err) {
      setTourVideoError(
        err instanceof Error ? err.message : 'Failed to upload POV home tour video.'
      )
    } finally {
      setIsUploadingTourVideo(false)
    }
  }

  const startVoiceRecording = async () => {
    setMicError(null)
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      setMicError('Microphone recording is unavailable in this browser context (requires HTTPS or localhost).')
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const preferredMime =
        typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
          ? 'audio/webm;codecs=opus'
          : typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported('audio/webm')
            ? 'audio/webm'
            : ''
      const recorder = preferredMime
        ? new MediaRecorder(stream, { mimeType: preferredMime })
        : new MediaRecorder(stream)

      recorderChunksRef.current = []
      recorderStreamRef.current = stream
      recorderRef.current = recorder
      shouldSendRecordingRef.current = false

      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) recorderChunksRef.current.push(ev.data)
      }
      recorder.onstop = () => {
        const shouldSend = shouldSendRecordingRef.current
        const mimeType = recorder.mimeType || 'audio/webm'
        const blob = new Blob(recorderChunksRef.current, { type: mimeType })
        cleanupRecorder()

        if (!shouldSend || blob.size === 0) return
        const ext = mimeType.includes('ogg') ? 'ogg' : mimeType.includes('mp4') ? 'm4a' : 'webm'
        const file = new File([blob], `voice-note-${Date.now()}.${ext}`, { type: mimeType })
        const previewUrl = URL.createObjectURL(blob)
        setIsUploadingVoice(true)
        void onUploadMedia(file, thread.thread_id)
          .then((media) => {
            onSendMessage({
              threadId: thread.thread_id,
              attachments: [
                {
                  media,
                  previewUrl: media.url.startsWith('data:') ? media.url : previewUrl,
                },
              ],
            })
          })
          .catch((err) => {
            setMicError(err instanceof Error ? err.message : 'Failed to upload voice note')
          })
          .finally(() => setIsUploadingVoice(false))
      }

      recorder.start()
      setIsRecording(true)
      setRecordingSec(0)
      recorderTimerRef.current = window.setInterval(() => {
        setRecordingSec((s) => s + 1)
      }, 1000)
    } catch (err) {
      cleanupRecorder()
      setMicError(
        err instanceof Error ? `Microphone access denied: ${err.message}` : 'Microphone unavailable'
      )
    }
  }

  const cancelVoiceRecording = () => {
    shouldSendRecordingRef.current = false
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      recorderRef.current.stop()
    } else {
      cleanupRecorder()
    }
  }

  const finishAndSendVoiceRecording = () => {
    shouldSendRecordingRef.current = true
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      recorderRef.current.stop()
    }
  }

  const enqueueFiles = (files: FileList | File[]) => {
    const imageFiles = Array.from(files).filter((f) => f.type.startsWith('image/'))
    if (imageFiles.length === 0) return

    for (const file of imageFiles) {
      const localId = `att_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`
      const previewUrl = URL.createObjectURL(file)
      const entry: ReadyAttachment = {
        localId,
        file,
        previewUrl,
        caption: '',
        status: 'uploading',
      }
      setStaged((prev) => [...prev, entry])

      void onUploadMedia(file, thread.thread_id)
        .then((media) => {
          setStaged((prev) =>
            prev.map((item) =>
              item.localId === localId
                ? { ...item, status: 'ready', mediaId: media.media_id, media }
                : item
            )
          )
        })
        .catch((err) => {
          setStaged((prev) =>
            prev.map((item) =>
              item.localId === localId
                ? {
                    ...item,
                    status: 'error',
                    error: err instanceof Error ? err.message : 'Upload failed',
                  }
                : item
            )
          )
        })
    }
  }

  const removeStaged = (localId: string) => {
    setStaged((prev) => {
      const target = prev.find((i) => i.localId === localId)
      if (target) URL.revokeObjectURL(target.previewUrl)
      return prev.filter((i) => i.localId !== localId)
    })
  }

  const hasUploading = staged.some((s) => s.status === 'uploading')
  const readyAttachments = staged.filter((s) => s.status === 'ready' && s.media)
  const canSend = !hasUploading && (draft.trim().length > 0 || readyAttachments.length > 0)

  const handleSend = () => {
    if (!canSend) return
    onSendMessage({
      threadId: thread.thread_id,
      text: draft.trim() || undefined,
      attachments: readyAttachments.map((att) => ({
        media: att.media!,
        caption: att.caption || undefined,
        previewUrl: att.media!.url.startsWith('data:') ? att.media!.url : att.previewUrl,
      })),
    })
    setDraft('')
    setStaged([])
    onTypingChange(thread.thread_id, false)
  }

  const handleDraftChange = (val: string) => {
    setDraft(val)
    onTypingChange(thread.thread_id, val.trim().length > 0)
    if (typingTimeoutRef.current !== null) window.clearTimeout(typingTimeoutRef.current)
    typingTimeoutRef.current = window.setTimeout(() => {
      onTypingChange(thread.thread_id, false)
    }, 2000)
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  const handlePaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const items = e.clipboardData?.files
    if (items && items.length > 0) {
      const imgs = Array.from(items).filter((f) => f.type.startsWith('image/'))
      if (imgs.length > 0) {
        e.preventDefault()
        enqueueFiles(imgs)
      }
    }
  }

  const handleDragOver = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    if (!isDragOver) setIsDragOver(true)
  }

  const handleDragLeave = (e: DragEvent<HTMLDivElement>) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
      setIsDragOver(false)
    }
  }

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setIsDragOver(false)
    if (e.dataTransfer.files?.length) {
      enqueueFiles(e.dataTransfer.files)
    }
  }

  const lastMessageId = messages[messages.length - 1]?.message_id

  return (
    <section
      className="relative flex flex-col h-full min-w-0"
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
    >
      {/* Drag-and-drop overlay */}
      {isDragOver && (
        <div className="absolute inset-0 z-30 bg-emerald-900/60 backdrop-blur-[2px] flex items-center justify-center p-6 pointer-events-none">
          <div className="rounded-3xl bg-white/95 border-2 border-dashed border-[#00a884] px-8 py-6 text-center shadow-2xl space-y-2">
            <ImagePlus className="w-10 h-10 text-[#00a884] mx-auto" />
            <p className="text-base font-bold text-slate-900">Drop photos to attach</p>
            <p className="text-xs text-slate-500">Images will upload immediately for review</p>
          </div>
        </div>
      )}

      {/* Chat header */}
      <header className="bg-[#075e54] text-white px-3 sm:px-4 py-2.5 shrink-0 shadow-xs z-10">
        <div className="flex items-center gap-2.5 min-w-0">
          <button
            type="button"
            onClick={onBack}
            className="md:hidden rounded-full p-1.5 -ml-1 hover:bg-white/15 transition-colors cursor-pointer"
            aria-label="Back to chats"
          >
            <ArrowLeft className="w-5 h-5" />
          </button>
          <div className="relative shrink-0">
            <div className="w-10 h-10 rounded-full bg-emerald-400/25 border border-emerald-200/40 flex items-center justify-center font-bold text-sm">
              {getInitials(thread.title)}
            </div>
            <span className="absolute bottom-0 right-0 w-2.5 h-2.5 rounded-full bg-[#25d366] ring-2 ring-[#075e54]" />
          </div>
          <div className="min-w-0">
            <h2 className="text-sm sm:text-base font-semibold leading-tight truncate">
              {thread.title.replace(/^Site\s*Check\s*[·-]\s*/i, '')}
            </h2>
            <p className="text-xs text-emerald-100/90 truncate">
              {agentTyping.isTyping
                ? agentTyping.statusHint || 'typing…'
                : `${thread.installer_company} · SiteCheck Assistant online`}
            </p>
          </div>
        </div>
      </header>

      {/* Scrollable chat wallpaper area */}
      <div className="flex-1 overflow-y-auto px-3 sm:px-6 py-4 space-y-2.5" style={WALLPAPER_STYLE}>
        <div className="flex justify-center">
          <div className="rounded-xl bg-[#fff8dc] border border-amber-200/70 px-3.5 py-1.5 text-[11px] text-amber-900/90 shadow-2xs text-center max-w-md">
            Listen to voice instructions from your site assistant and reply with photos, text, or
            voice notes.
          </div>
        </div>

        {loading && messages.length === 0 ? (
          <div className="flex items-center justify-center py-12 text-slate-500 text-sm gap-2">
            <Loader2 className="w-4 h-4 animate-spin" />
            Loading conversation…
          </div>
        ) : (
          messages.map((msg, idx) => {
            const prevMsg = messages[idx - 1]
            const currDay = new Date(msg.created_at).toDateString()
            const prevDay = prevMsg ? new Date(prevMsg.created_at).toDateString() : null
            const showDateDivider = currDay !== prevDay

            const isOwn = msg.sender.role === 'homeowner'
            const isInstaller = msg.sender.role === 'installer'
            const showQuickReplies =
              !isOwn &&
              msg.message_id === lastMessageId &&
              Boolean(msg.quick_replies && msg.quick_replies.length > 0)

            const audioAttachments = msg.attachments.filter(isAudioAttachment)
            const imageAttachments = msg.attachments.filter(
              (a) => !isAudioAttachment(a) && isImageAttachment(a)
            )
            const otherAttachments = msg.attachments.filter(
              (a) => !isAudioAttachment(a) && !isImageAttachment(a)
            )

            return (
              <div key={msg.message_id} className="space-y-2">
                {showDateDivider && (
                  <div className="flex justify-center py-1">
                    <span className="rounded-lg bg-white/90 px-3 py-0.5 text-[11px] font-medium text-slate-600 shadow-2xs">
                      {formatDateDivider(msg.created_at)}
                    </span>
                  </div>
                )}

                <div className={`flex flex-col ${isOwn ? 'items-end' : 'items-start'}`}>
                  <div
                    className={`max-w-[88%] sm:max-w-[74%] rounded-2xl px-3 py-2 shadow-xs space-y-2 ${
                      isOwn
                        ? 'bg-[#d9fdd3] text-slate-900 rounded-tr-xs'
                        : isInstaller
                          ? 'bg-[#eef2ff] border border-indigo-200/80 text-slate-900 rounded-tl-xs'
                          : 'bg-white text-slate-900 rounded-tl-xs'
                    }`}
                  >
                    {/* Incoming sender label */}
                    {!isOwn && (
                      <div className="flex items-center gap-1.5 text-[11px] font-bold">
                        {isInstaller ? (
                          <span className="inline-flex items-center gap-1 text-indigo-700">
                            <Wrench className="w-3 h-3" />
                            {msg.sender.name} · Installer
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-[#008069]">
                            <Bot className="w-3 h-3" />
                            {msg.sender.name}
                          </span>
                        )}
                      </div>
                    )}

                    {/* Voice instruction / voice note attachments */}
                    {audioAttachments.length > 0 && (
                      <div className="space-y-1.5">
                        {audioAttachments.map((att, aIdx) => (
                          <VoiceMessageBubble
                            key={att.media_id}
                            attachment={att}
                            transcriptText={msg.text}
                            isOwn={isOwn}
                            autoPlay={autoPlayVoice && !isOwn && Boolean(msg.isLiveArrival) && aIdx === 0}
                          />
                        ))}
                      </div>
                    )}

                    {/* Image attachments (sent OR received) */}
                    {imageAttachments.length > 0 && (
                      <div
                        className={`grid gap-1.5 ${
                          imageAttachments.length > 1 ? 'grid-cols-2' : 'grid-cols-1'
                        }`}
                      >
                        {imageAttachments.map((att) => (
                          <button
                            key={att.media_id}
                            type="button"
                            onClick={() => onOpenLightbox(att, msg.sender.name)}
                            className="group relative overflow-hidden rounded-xl border border-black/10 bg-slate-100 text-left focus:outline-none focus:ring-2 focus:ring-[#00a884] cursor-pointer"
                          >
                            <img
                              src={att.thumbnail_url || att.url}
                              alt={att.caption || 'Attached site photo'}
                              className="w-full max-h-64 object-cover group-hover:scale-[1.02] transition-transform duration-200"
                            />
                            {att.role === 'reference_example' && (
                              <span className="absolute top-2 left-2 inline-flex items-center gap-1 rounded-full bg-slate-900/75 text-white px-2 py-0.5 text-[10px] font-semibold backdrop-blur-xs">
                                <Sparkles className="w-2.5 h-2.5 text-emerald-300" />
                                Reference Example
                              </span>
                            )}
                            {att.role === 'annotated_retake' && (
                              <span className="absolute top-2 left-2 inline-flex items-center gap-1 rounded-full bg-amber-600/90 text-white px-2 py-0.5 text-[10px] font-semibold">
                                <ShieldAlert className="w-2.5 h-2.5" />
                                Retake Guide
                              </span>
                            )}
                            {att.caption && (
                              <div className="px-2.5 py-1.5 bg-white/90 text-[11px] text-slate-700 truncate">
                                {att.caption}
                              </div>
                            )}
                          </button>
                        ))}
                      </div>
                    )}

                    {/* Other document attachments */}
                    {otherAttachments.length > 0 && (
                      <div className="space-y-1">
                        {otherAttachments.map((att) => (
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
                    {msg.text && (
                      <p className="text-[14px] leading-relaxed whitespace-pre-wrap break-words">
                        {msg.text}
                      </p>
                    )}

                    {/* Photo verification badge */}
                    {msg.photo_verdict === 'accepted' && (
                      <div className="inline-flex items-center gap-1 rounded-lg bg-emerald-600/12 text-emerald-800 px-2 py-0.5 text-[11px] font-semibold">
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600" />
                        Photo verified
                      </div>
                    )}
                    {msg.photo_verdict === 'retake_needed' && (
                      <div className="flex items-start gap-1.5 rounded-lg bg-amber-100/90 border border-amber-300/70 text-amber-900 px-2 py-1 text-[11px] font-medium">
                        <AlertTriangle className="w-3.5 h-3.5 text-amber-600 shrink-0 mt-0.5" />
                        <span>
                          Retake requested
                          {msg.photo_verdict_reason ? `: ${msg.photo_verdict_reason}` : ''}
                        </span>
                      </div>
                    )}

                    {/* Timestamp + delivery ticks */}
                    <div className="flex items-center justify-end gap-1 text-[10px] text-slate-500 pt-0.5">
                      <span>{formatMessageTime(msg.created_at)}</span>
                      {isOwn && <DeliveryTick status={msg.delivery_status} />}
                    </div>
                  </div>

                  {/* Quick reply pills */}
                  {showQuickReplies && (
                    <div className="flex flex-wrap gap-1.5 mt-1.5">
                      {msg.quick_replies!.map((qr) => {
                        const isAccept = qr.id === 'qr_accept_scheduled_call'
                        const isReject = qr.id === 'qr_reject_scheduled_call'
                        const isHomeTourUpload = qr.id === 'qr_home_tour_upload'
                        const isHomeTourSkip = qr.id === 'qr_home_tour_skip'
                        return (
                          <button
                            key={qr.id}
                            type="button"
                            disabled={isHomeTourUpload && isUploadingTourVideo}
                            onClick={() => {
                              if (isHomeTourUpload) {
                                videoInputRef.current?.click()
                                return
                              }
                              onSendMessage({
                                threadId: thread.thread_id,
                                text: qr.value || qr.label,
                              })
                            }}
                            className={`rounded-full shadow-2xs text-xs font-semibold px-3.5 py-1.5 transition-colors cursor-pointer border inline-flex items-center gap-1.5 disabled:opacity-60 ${
                              isAccept || isHomeTourUpload
                                ? 'bg-[#00a884] hover:bg-[#008f70] text-white border-[#00a884]'
                                : isReject
                                  ? 'bg-white hover:bg-rose-50 text-rose-700 border-rose-300'
                                  : isHomeTourSkip
                                    ? 'bg-white hover:bg-slate-50 text-slate-600 border-slate-300'
                                    : 'bg-white hover:bg-emerald-50 text-[#008069] border-[#00a884]/40'
                            }`}
                          >
                            {isHomeTourUpload && <Video className="w-3.5 h-3.5" />}
                            {qr.label}
                          </button>
                        )
                      })}
                    </div>
                  )}
                </div>
              </div>
            )
          })
        )}

        {/* Agent typing / analyzing bubble */}
        {agentTyping.isTyping && (
          <div className="flex items-start">
            <div className="rounded-2xl rounded-tl-xs bg-white px-3.5 py-2.5 shadow-xs flex items-center gap-2.5">
              <div className="flex items-center gap-1">
                <span className="w-2 h-2 rounded-full bg-emerald-500 animate-bounce [animation-delay:-0.2s]" />
                <span className="w-2 h-2 rounded-full bg-emerald-500 animate-bounce [animation-delay:-0.1s]" />
                <span className="w-2 h-2 rounded-full bg-emerald-500 animate-bounce" />
              </div>
              {agentTyping.statusHint && (
                <span className="text-xs font-medium text-slate-600">{agentTyping.statusHint}</span>
              )}
            </div>
          </div>
        )}

        <div ref={bottomRef} />
      </div>

      {/* Post-questionnaire optional POV Home Tour Video Task (ONLY shown once all questionnaires are completed) */}
      <input
        ref={videoInputRef}
        type="file"
        accept="video/*,.mp4,.mov,.webm,.m4v"
        className="hidden"
        onChange={(e) => {
          const picked = e.target.files?.[0]
          if (picked) void handleHomeTourVideoSelected(picked)
          e.target.value = ''
        }}
      />

      {thread.home_tour_status === 'prompted' && (
        <div className="bg-gradient-to-r from-emerald-50 to-teal-50 border-t border-emerald-200/90 px-3 sm:px-4 py-3 shrink-0 space-y-2.5">
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-start gap-2.5 min-w-0">
              <div className="w-8 h-8 rounded-xl bg-[#00a884]/15 text-[#008069] flex items-center justify-center shrink-0 mt-0.5">
                <Video className="w-4 h-4" />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <h3 className="text-xs sm:text-sm font-bold text-slate-900">
                    Optional Task: POV Home Tour Video
                  </h3>
                  <span className="rounded-full bg-emerald-100 border border-emerald-200 px-2 py-0.5 text-[10px] font-semibold text-emerald-800">
                    If possible
                  </span>
                </div>
                <p className="text-[11px] sm:text-xs text-slate-600 leading-relaxed mt-0.5">
                  All questionnaires are complete! If possible, upload a short POV video of your
                  house showing all views of the room where you want to install the solar component
                  (walls, inverter / meter cabinet area, floor, and ceiling clearance).
                </p>
              </div>
            </div>
          </div>

          {/* Room selector chips */}
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-500 mr-0.5">
              Room:
            </span>
            {HOME_TOUR_ZONES.map((zone) => (
              <button
                key={zone}
                type="button"
                disabled={isUploadingTourVideo}
                onClick={() => setHomeTourZone(zone)}
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium border transition-colors cursor-pointer ${
                  homeTourZone === zone
                    ? 'bg-[#075e54] text-white border-[#075e54]'
                    : 'bg-white text-slate-600 border-slate-200 hover:border-emerald-300'
                }`}
              >
                {zone}
              </button>
            ))}
          </div>

          {isUploadingTourVideo ? (
            <div className="rounded-xl bg-white border border-emerald-200 px-3 py-2 space-y-1.5">
              <div className="flex items-center justify-between text-xs font-medium text-slate-700">
                <span className="inline-flex items-center gap-1.5 truncate">
                  <Loader2 className="w-3.5 h-3.5 animate-spin text-[#00a884] shrink-0" />
                  <span className="truncate">
                    Uploading {tourVideoName || 'POV home tour video'}…
                  </span>
                </span>
                <span className="font-mono text-[11px] text-[#008069] shrink-0 ml-2">
                  {tourVideoProgress}%
                </span>
              </div>
              <div className="w-full h-1.5 rounded-full bg-emerald-100 overflow-hidden">
                <div
                  className="h-full bg-[#00a884] transition-all duration-200"
                  style={{ width: `${Math.max(5, tourVideoProgress)}%` }}
                />
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => videoInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-full bg-[#00a884] hover:bg-[#008f70] text-white text-xs font-semibold px-3.5 py-1.5 shadow-2xs transition-colors cursor-pointer"
              >
                <Upload className="w-3.5 h-3.5" />
                Upload POV Video
              </button>
              <button
                type="button"
                onClick={() =>
                  onSendMessage({
                    threadId: thread.thread_id,
                    text: 'Skip home tour video for now',
                  })
                }
                className="inline-flex items-center gap-1 rounded-full bg-white hover:bg-slate-100 text-slate-600 border border-slate-200 text-xs font-medium px-3 py-1.5 transition-colors cursor-pointer"
              >
                Skip for now
              </button>
            </div>
          )}

          {tourVideoError && (
            <div className="rounded-lg bg-rose-50 border border-rose-200 px-2.5 py-1.5 text-[11px] text-rose-800 flex items-center justify-between gap-2">
              <span>{tourVideoError}</span>
              <button
                type="button"
                onClick={() => setTourVideoError(null)}
                className="text-rose-600 hover:text-rose-900 p-0.5 cursor-pointer"
              >
                <X className="w-3 h-3" />
              </button>
            </div>
          )}
        </div>
      )}

      {thread.home_tour_status === 'uploaded' && (
        <div className="bg-emerald-50 border-t border-emerald-200/80 px-3 sm:px-4 py-2 shrink-0 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs text-emerald-900 min-w-0">
            <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
            <span className="font-medium truncate">
              POV home tour video uploaded — building 3D room view for your installer.
            </span>
          </div>
          <button
            type="button"
            disabled={isUploadingTourVideo}
            onClick={() => videoInputRef.current?.click()}
            className="text-[11px] font-semibold text-[#008069] hover:text-[#075e54] underline underline-offset-2 cursor-pointer disabled:opacity-50"
          >
            {isUploadingTourVideo ? `Uploading (${tourVideoProgress}%)…` : 'Add another angle'}
          </button>
        </div>
      )}

      {thread.home_tour_status === 'skipped' && (
        <div className="bg-slate-50 border-t border-slate-200/80 px-3 sm:px-4 py-2 shrink-0 flex flex-wrap items-center justify-between gap-2">
          <span className="text-[11px] text-slate-600">
            Optional POV home tour video skipped. You can still upload one anytime.
          </span>
          <button
            type="button"
            disabled={isUploadingTourVideo}
            onClick={() => videoInputRef.current?.click()}
            className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#008069] hover:text-[#075e54] cursor-pointer disabled:opacity-50"
          >
            <Video className="w-3.5 h-3.5" />
            {isUploadingTourVideo ? `Uploading (${tourVideoProgress}%)…` : 'Upload POV video'}
          </button>
        </div>
      )}

      {/* Mic error bar */}
      {micError && (
        <div className="bg-amber-50 border-t border-amber-200 px-3 py-1.5 text-xs text-amber-900 flex items-center justify-between gap-2 shrink-0">
          <span>{micError}</span>
          <button
            type="button"
            onClick={() => setMicError(null)}
            className="text-amber-700 hover:text-amber-950 p-0.5 cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Staged photo attachment tray */}
      {staged.length > 0 && (
        <div className="bg-[#f0f2f5] border-t border-slate-200 px-3 py-2.5 flex items-center gap-2.5 overflow-x-auto shrink-0">
          {staged.map((item) => (
            <div
              key={item.localId}
              className="relative shrink-0 w-24 rounded-xl overflow-hidden border border-slate-300 bg-white shadow-2xs"
            >
              <img
                src={item.previewUrl}
                alt={item.file.name}
                className="w-24 h-20 object-cover"
              />
              {item.status === 'uploading' && (
                <div className="absolute inset-0 bg-black/45 flex items-center justify-center text-white">
                  <Loader2 className="w-5 h-5 animate-spin" />
                </div>
              )}
              {item.status === 'error' && (
                <div className="absolute inset-0 bg-rose-900/75 flex flex-col items-center justify-center text-white p-1 text-center">
                  <AlertTriangle className="w-4 h-4" />
                  <span className="text-[9px] leading-tight mt-0.5">Upload failed</span>
                </div>
              )}
              <button
                type="button"
                onClick={() => removeStaged(item.localId)}
                className="absolute top-1 right-1 w-5 h-5 rounded-full bg-black/70 text-white flex items-center justify-center hover:bg-black cursor-pointer"
                aria-label="Remove attachment"
              >
                <X className="w-3 h-3" />
              </button>
              <p className="px-1.5 py-0.5 text-[10px] text-slate-600 truncate bg-white">
                {item.file.name}
              </p>
            </div>
          ))}
        </div>
      )}

      {/* WhatsApp-style bottom composer */}
      <footer className="bg-[#f0f2f5] border-t border-slate-200/90 px-2.5 sm:px-3.5 py-2.5 shrink-0">
        {isRecording ? (
          <div className="flex items-center justify-between gap-3 bg-white rounded-2xl border border-rose-200 px-3.5 py-2">
            <div className="flex items-center gap-2.5">
              <span className="w-2.5 h-2.5 rounded-full bg-rose-600 animate-pulse" />
              <span className="text-sm font-mono font-semibold text-rose-700">
                {formatRecTime(recordingSec)}
              </span>
              <span className="text-xs text-slate-500">Recording voice reply…</span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={cancelVoiceRecording}
                className="rounded-full p-2 text-slate-500 hover:bg-slate-100 hover:text-rose-600 transition-colors cursor-pointer"
                title="Cancel recording"
                aria-label="Cancel voice recording"
              >
                <Trash2 className="w-4 h-4" />
              </button>
              <button
                type="button"
                onClick={finishAndSendVoiceRecording}
                className="rounded-full px-3.5 py-1.5 bg-[#00a884] hover:bg-[#008f70] text-white text-xs font-semibold inline-flex items-center gap-1.5 shadow-xs cursor-pointer"
              >
                <Send className="w-3.5 h-3.5" />
                Send voice
              </button>
            </div>
          </div>
        ) : (
          <div className="flex items-end gap-1.5 sm:gap-2">
            {/* Hidden file inputs */}
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              multiple
              className="hidden"
              onChange={(e) => {
                if (e.target.files) enqueueFiles(e.target.files)
                e.target.value = ''
              }}
            />
            <input
              ref={cameraInputRef}
              type="file"
              accept="image/*"
              capture="environment"
              className="hidden"
              onChange={(e) => {
                if (e.target.files) enqueueFiles(e.target.files)
                e.target.value = ''
              }}
            />

            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              className="rounded-full p-2.5 text-slate-600 hover:bg-slate-200/80 hover:text-slate-900 transition-colors cursor-pointer shrink-0"
              title="Attach photo(s)"
              aria-label="Attach photo"
            >
              <ImagePlus className="w-5 h-5" />
            </button>

            <button
              type="button"
              onClick={() => cameraInputRef.current?.click()}
              className="rounded-full p-2.5 text-slate-600 hover:bg-slate-200/80 hover:text-slate-900 transition-colors cursor-pointer shrink-0"
              title="Take photo with camera"
              aria-label="Take photo"
            >
              <Camera className="w-5 h-5" />
            </button>

            <div className="flex-1 bg-white rounded-2xl border border-slate-200 px-3.5 py-2 focus-within:border-[#00a884] focus-within:ring-1 focus-within:ring-[#00a884]/30">
              <textarea
                rows={1}
                value={draft}
                onChange={(e) => handleDraftChange(e.target.value)}
                onKeyDown={handleKeyDown}
                onPaste={handlePaste}
                placeholder={
                  staged.length > 0 ? 'Add a caption or press Send…' : 'Type a message or drop a photo…'
                }
                className="w-full resize-none bg-transparent text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none max-h-28 leading-5"
              />
            </div>

            {canSend || hasUploading ? (
              <button
                type="button"
                disabled={!canSend}
                onClick={handleSend}
                className="rounded-full w-10 h-10 bg-[#00a884] hover:bg-[#008f70] disabled:bg-slate-300 disabled:cursor-not-allowed text-white flex items-center justify-center shadow-xs transition-colors cursor-pointer shrink-0"
                aria-label="Send message"
              >
                {hasUploading ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Send className="w-4 h-4" />
                )}
              </button>
            ) : (
              <button
                type="button"
                disabled={isUploadingVoice}
                onClick={() => void startVoiceRecording()}
                className="rounded-full w-10 h-10 bg-[#00a884] hover:bg-[#008f70] disabled:bg-slate-300 text-white flex items-center justify-center shadow-xs transition-colors cursor-pointer shrink-0"
                title="Record voice note reply"
                aria-label="Record voice note"
              >
                {isUploadingVoice ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Mic className="w-5 h-5" />
                )}
              </button>
            )}
          </div>
        )}
      </footer>
    </section>
  )
}
