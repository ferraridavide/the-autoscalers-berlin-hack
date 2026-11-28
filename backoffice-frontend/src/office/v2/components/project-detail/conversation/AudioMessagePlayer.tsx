import { useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, Mic, Pause, Play, Volume2 } from 'lucide-react'
import type { AttachmentRole, ChatAttachment, SenderRole } from '../../../../../api/contracts'

export interface AudioMessagePlayerProps {
  attachment: ChatAttachment
  senderRole: SenderRole
  messageText?: string | null
  compact?: boolean
}

const WAVEFORM_BARS = [
  28, 52, 74, 44, 88, 62, 38, 92, 68, 48, 82, 56, 34, 76, 94, 60, 42, 72, 50, 84, 64, 36, 58, 40,
]

function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '0:00'
  const rounded = Math.floor(seconds)
  const mins = Math.floor(rounded / 60)
  const secs = rounded % 60
  return `${mins}:${secs.toString().padStart(2, '0')}`
}

function getAudioRoleLabel(role: AttachmentRole | null | undefined, senderRole: SenderRole): string {
  if (role === 'homeowner_voice') return 'Homeowner Voice'
  if (role === 'agent_voice') return 'AI Voice'
  if (senderRole === 'homeowner') return 'Homeowner Voice'
  if (senderRole === 'agent') return 'AI Voice'
  return 'Installer Voice'
}

function decodeMockTtsText(url: string, fallbackCaption?: string | null): string {
  if (!url.startsWith('mock-tts://')) return fallbackCaption ?? ''
  try {
    return decodeURIComponent(url.slice('mock-tts://'.length))
  } catch {
    return fallbackCaption ?? ''
  }
}

function resolveAudioUrl(url: string, mediaId: string): string {
  if (
    url.startsWith('/') ||
    url.startsWith('http://') ||
    url.startsWith('https://') ||
    url.startsWith('data:') ||
    url.startsWith('blob:')
  ) {
    return url
  }
  if (mediaId.startsWith('med_')) {
    return `/api/v1/media/${encodeURIComponent(mediaId)}`
  }
  return url
}

export function AudioMessagePlayer({
  attachment,
  senderRole,
  messageText,
  compact = false,
}: AudioMessagePlayerProps) {
  const isMockTts = attachment.url.startsWith('mock-tts://')
  const mockText = useMemo(
    () => (isMockTts ? decodeMockTtsText(attachment.url, attachment.caption) : ''),
    [isMockTts, attachment.url, attachment.caption]
  )
  const estimatedMockDuration = useMemo(() => {
    if (!isMockTts) return 0
    const words = mockText.trim().split(/\s+/).filter(Boolean).length
    return Math.max(3, Math.min(45, Math.round(words / 2.6)))
  }, [isMockTts, mockText])

  const audioRef = useRef<HTMLAudioElement | null>(null)
  const mockTimerRef = useRef<number | null>(null)

  const [isPlaying, setIsPlaying] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState<number>(isMockTts ? estimatedMockDuration : 0)
  const [playbackRate, setPlaybackRate] = useState<1 | 1.5 | 2>(1)
  const [loadError, setLoadError] = useState(false)

  const resolvedSrc = useMemo(
    () => (isMockTts ? '' : resolveAudioUrl(attachment.url, attachment.media_id)),
    [isMockTts, attachment.url, attachment.media_id]
  )

  const roleLabel = getAudioRoleLabel(attachment.role, senderRole)

  const showTranscriptCaption = useMemo(() => {
    const cap = attachment.caption?.trim()
    if (!cap) return false
    const body = messageText?.trim()
    if (body && (body === cap || cap.startsWith(body) || body.startsWith(cap))) {
      return false
    }
    return true
  }, [attachment.caption, messageText])

  useEffect(() => {
    if (isMockTts) {
      setDuration(estimatedMockDuration)
    }
  }, [isMockTts, estimatedMockDuration])

  // Clean up mock timer and speech synthesis on unmount
  useEffect(() => {
    return () => {
      if (mockTimerRef.current !== null) {
        window.clearInterval(mockTimerRef.current)
        mockTimerRef.current = null
      }
      if (isMockTts && typeof window !== 'undefined' && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel()
      }
    }
  }, [isMockTts])

  // Keep HTMLAudioElement playbackRate synced
  useEffect(() => {
    if (audioRef.current) {
      audioRef.current.playbackRate = playbackRate
    }
  }, [playbackRate])

  function stopMockPlayback(resetTime = false) {
    if (mockTimerRef.current !== null) {
      window.clearInterval(mockTimerRef.current)
      mockTimerRef.current = null
    }
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      window.speechSynthesis.cancel()
    }
    setIsPlaying(false)
    if (resetTime) setCurrentTime(0)
  }

  function startMockPlayback(fromSeconds: number) {
    stopMockPlayback(false)
    const total = Math.max(estimatedMockDuration, 1)
    const startOffset = fromSeconds >= total - 0.15 ? 0 : fromSeconds
    setCurrentTime(startOffset)
    setIsPlaying(true)

    if (typeof window !== 'undefined' && 'speechSynthesis' in window && mockText) {
      try {
        const utterance = new SpeechSynthesisUtterance(mockText)
        utterance.rate = playbackRate
        utterance.onend = () => {
          stopMockPlayback(false)
          setCurrentTime(total)
        }
        utterance.onerror = () => {
          // Fall back silently to timer progress
        }
        window.speechSynthesis.speak(utterance)
      } catch {
        // Timer continues smoothly if speechSynthesis is blocked
      }
    }

    const startedAt = Date.now()
    mockTimerRef.current = window.setInterval(() => {
      const elapsed = ((Date.now() - startedAt) / 1000) * playbackRate
      const next = startOffset + elapsed
      if (next >= total) {
        setCurrentTime(total)
        stopMockPlayback(false)
      } else {
        setCurrentTime(next)
      }
    }, 100)
  }

  async function togglePlay() {
    if (loadError) return
    if (isMockTts) {
      if (isPlaying) {
        stopMockPlayback(false)
      } else {
        startMockPlayback(currentTime)
      }
      return
    }

    const audio = audioRef.current
    if (!audio) return
    if (isPlaying) {
      audio.pause()
      setIsPlaying(false)
    } else {
      try {
        audio.playbackRate = playbackRate
        await audio.play()
        setIsPlaying(true)
      } catch {
        setLoadError(true)
        setIsPlaying(false)
      }
    }
  }

  function handleSeek(nextFraction: number) {
    const clamped = Math.max(0, Math.min(1, nextFraction))
    const targetDuration = duration > 0 ? duration : estimatedMockDuration
    const nextTime = clamped * targetDuration
    setCurrentTime(nextTime)

    if (isMockTts) {
      if (isPlaying) {
        startMockPlayback(nextTime)
      }
      return
    }
    if (audioRef.current && Number.isFinite(audioRef.current.duration)) {
      audioRef.current.currentTime = clamped * audioRef.current.duration
    }
  }

  function cyclePlaybackRate() {
    setPlaybackRate((prev) => (prev === 1 ? 1.5 : prev === 1.5 ? 2 : 1))
  }

  const progress = duration > 0 ? Math.min(1, currentTime / duration) : 0
  const isHomeowner = senderRole === 'homeowner'
  const isInstaller = senderRole === 'installer'

  const containerTone = isInstaller
    ? 'border-emerald-200/80 bg-white/80'
    : isHomeowner
      ? 'border-slate-200/90 bg-slate-50/80'
      : 'border-indigo-200/70 bg-white/80'

  const playButtonTone = isInstaller
    ? 'bg-emerald-600 text-white hover:bg-emerald-700'
    : isHomeowner
      ? 'bg-slate-900 text-white hover:bg-slate-800'
      : 'bg-indigo-600 text-white hover:bg-indigo-700'

  const activeBarTone = isInstaller
    ? 'bg-emerald-600'
    : isHomeowner
      ? 'bg-slate-800'
      : 'bg-indigo-600'

  const inactiveBarTone = isInstaller
    ? 'bg-emerald-200/90'
    : isHomeowner
      ? 'bg-slate-300/80'
      : 'bg-indigo-200/90'

  return (
    <div
      className={`rounded-xl border transition-colors ${containerTone} ${
        compact ? 'px-2.5 py-2' : 'px-3 py-2.5'
      }`}
    >
      {!isMockTts && (
        <audio
          ref={audioRef}
          src={resolvedSrc}
          preload="metadata"
          onLoadedMetadata={(e) => {
            const d = e.currentTarget.duration
            if (Number.isFinite(d) && d > 0) setDuration(d)
            setLoadError(false)
          }}
          onTimeUpdate={(e) => {
            setCurrentTime(e.currentTarget.currentTime)
          }}
          onEnded={() => {
            setIsPlaying(false)
            if (audioRef.current) {
              setCurrentTime(audioRef.current.duration || duration)
            }
          }}
          onError={() => {
            setLoadError(true)
            setIsPlaying(false)
          }}
        />
      )}

      <div className="flex items-center gap-2.5">
        <button
          type="button"
          onClick={() => void togglePlay()}
          disabled={loadError}
          aria-label={isPlaying ? `Pause ${roleLabel}` : `Play ${roleLabel}`}
          className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full shadow-xs transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${playButtonTone}`}
        >
          {isPlaying ? (
            <Pause className="h-3.5 w-3.5 fill-current" />
          ) : (
            <Play className="ml-0.5 h-3.5 w-3.5 fill-current" />
          )}
        </button>

        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
              {senderRole === 'homeowner' ? (
                <Mic className="h-3 w-3 text-slate-400" />
              ) : (
                <Volume2 className="h-3 w-3 text-indigo-500" />
              )}
              {roleLabel}
              {isMockTts && (
                <span className="rounded bg-slate-200/70 px-1 py-0.2 text-[9px] font-medium normal-case text-slate-600">
                  TTS preview
                </span>
              )}
            </span>

            <div className="flex items-center gap-1.5">
              <span className="font-mono text-[11px] tabular-nums text-slate-500">
                {formatDuration(currentTime)} / {duration > 0 ? formatDuration(duration) : '--:--'}
              </span>
              <button
                type="button"
                onClick={cyclePlaybackRate}
                title="Change playback speed"
                className="rounded border border-slate-200 bg-white px-1.5 py-0.5 font-mono text-[10px] font-semibold tabular-nums text-slate-600 transition-colors hover:border-slate-300 hover:text-slate-900"
              >
                {playbackRate}x
              </button>
            </div>
          </div>

          {loadError ? (
            <div className="flex items-center gap-1.5 py-1 text-[11px] text-rose-600">
              <AlertCircle className="h-3.5 w-3.5 shrink-0" />
              <span>Audio clip unavailable</span>
            </div>
          ) : (
            <div className="relative flex h-6 items-center">
              {/* Visual waveform bars */}
              <div className="pointer-events-none flex h-full w-full items-center gap-[3px]">
                {WAVEFORM_BARS.map((heightPct, idx) => {
                  const barFraction = (idx + 0.5) / WAVEFORM_BARS.length
                  const isPlayed = barFraction <= progress
                  return (
                    <span
                      key={idx}
                      style={{ height: `${Math.max(20, Math.round(heightPct * 0.85))}%` }}
                      className={`flex-1 rounded-full transition-colors duration-150 ${
                        isPlayed ? activeBarTone : inactiveBarTone
                      }`}
                    />
                  )
                })}
              </div>

              {/* Accessible invisible range input overlay for smooth scrubbing */}
              <input
                type="range"
                min={0}
                max={1000}
                value={Math.round(progress * 1000)}
                onChange={(e) => handleSeek(Number(e.target.value) / 1000)}
                aria-label={`Seek ${roleLabel}`}
                className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
              />
            </div>
          )}
        </div>
      </div>

      {showTranscriptCaption && (
        <p className="mt-2 border-t border-slate-200/60 pt-1.5 text-[11px] leading-relaxed italic text-slate-500">
          “{attachment.caption}”
        </p>
      )}
    </div>
  )
}
