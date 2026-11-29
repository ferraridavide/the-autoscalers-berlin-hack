import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, Loader2, Mic, Pause, Play, Volume2 } from 'lucide-react'
import type { ChatAttachment, SenderRole } from '../../../../../api/contracts'

export interface AudioMessagePlayerProps {
  attachment: ChatAttachment
  senderRole: SenderRole
  messageText?: string | null
  compact?: boolean
}

const SPEEDS = [1, 1.25, 1.5, 2] as const
const BAR_COUNT = 28

// Global coordinator so only one voice clip plays at a time
type StopFn = () => void
let activeStopFn: StopFn | null = null
function claimAudioFocus(stopSelf: StopFn) {
  if (activeStopFn && activeStopFn !== stopSelf) {
    activeStopFn()
  }
  activeStopFn = stopSelf
}
function releaseAudioFocus(stopSelf: StopFn) {
  if (activeStopFn === stopSelf) {
    activeStopFn = null
  }
}

function generateWaveform(seed: string): number[] {
  let hash = 2166136261
  for (let i = 0; i < seed.length; i += 1) {
    hash ^= seed.charCodeAt(i)
    hash = Math.imul(hash, 16777619)
  }
  const bars: number[] = []
  for (let i = 0; i < BAR_COUNT; i += 1) {
    hash ^= i * 31
    hash = Math.imul(hash, 16777619)
    const normalized = ((hash >>> 0) % 75) + 25 // 25..99%
    bars.push(normalized)
  }
  return bars
}

function formatSeconds(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return '0:00'
  const total = Math.floor(sec)
  const mins = Math.floor(total / 60)
  const rem = total % 60
  return `${mins}:${rem.toString().padStart(2, '0')}`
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
}: AudioMessagePlayerProps) {
  const isMockTts = attachment.url.startsWith('mock-tts://')
  const mockText = useMemo(
    () => (isMockTts ? decodeMockTtsText(attachment.url, attachment.caption) : ''),
    [isMockTts, attachment.url, attachment.caption]
  )
  const estimatedMockDuration = useMemo(() => {
    if (typeof attachment.duration_seconds === 'number' && attachment.duration_seconds > 0) {
      return attachment.duration_seconds
    }
    if (!isMockTts) return 0
    const words = (mockText || messageText || '').trim().split(/\s+/).filter(Boolean).length
    return Math.max(4, Math.min(45, Math.round(words / 2.6)))
  }, [isMockTts, mockText, messageText, attachment.duration_seconds])

  const bars = useMemo(() => generateWaveform(attachment.media_id), [attachment.media_id])
  const resolvedSrc = useMemo(
    () => (isMockTts ? '' : resolveAudioUrl(attachment.url, attachment.media_id)),
    [isMockTts, attachment.url, attachment.media_id]
  )

  const audioRef = useRef<HTMLAudioElement | null>(null)
  const mockTimerRef = useRef<number | null>(null)

  const [isPlaying, setIsPlaying] = useState(false)
  const [isLoading, setIsLoading] = useState(!isMockTts)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState<number>(estimatedMockDuration)
  const [speedIdx, setSpeedIdx] = useState(1) // Default to 1.25x playback speed like chatui
  const [loadError, setLoadError] = useState<string | null>(null)

  const speed = SPEEDS[speedIdx]
  const isHomeownerVoice =
    attachment.role === 'homeowner_voice' || senderRole === 'homeowner'
  // Agent bubbles use WhatsApp green (#d9fdd3); homeowner/installer bubbles use white/light indigo
  const isGreenBubble = senderRole === 'agent'

  const showTranscriptCaption = useMemo(() => {
    if (attachment.transcript) return false
    const cap = attachment.caption?.trim()
    if (!cap) return false
    const body = messageText?.trim()
    if (body && (body === cap || cap.startsWith(body) || body.startsWith(cap))) {
      return false
    }
    return true
  }, [attachment.transcript, attachment.caption, messageText])

  useEffect(() => {
    if (estimatedMockDuration > 0 && duration === 0) {
      setDuration(estimatedMockDuration)
    }
  }, [estimatedMockDuration, duration])

  const isMockTtsRef = useRef(isMockTts)
  isMockTtsRef.current = isMockTts

  const stopPlayback: StopFn = useCallback(() => {
    if (mockTimerRef.current !== null) {
      window.clearInterval(mockTimerRef.current)
      mockTimerRef.current = null
    }
    if (isMockTtsRef.current && typeof window !== 'undefined' && 'speechSynthesis' in window) {
      window.speechSynthesis.cancel()
    }
    const audio = audioRef.current
    if (audio && !audio.paused) {
      audio.pause()
    }
    setIsPlaying(false)
    releaseAudioFocus(stopPlayback)
  }, [])

  useEffect(() => {
    return () => {
      if (mockTimerRef.current !== null) {
        window.clearInterval(mockTimerRef.current)
        mockTimerRef.current = null
      }
      if (isMockTtsRef.current && typeof window !== 'undefined' && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel()
      }
      const audio = audioRef.current
      if (audio && !audio.paused) {
        audio.pause()
      }
      releaseAudioFocus(stopPlayback)
    }
  }, [stopPlayback])

  useEffect(() => {
    if (audioRef.current) {
      audioRef.current.playbackRate = speed
    }
  }, [speed])

  const startMockSpeech = (fromSeconds: number) => {
    stopPlayback()
    claimAudioFocus(stopPlayback)
    const total = Math.max(duration || estimatedMockDuration, 3)
    let elapsed = fromSeconds >= total - 0.2 ? 0 : fromSeconds
    setCurrentTime(elapsed)
    setIsPlaying(true)
    setLoadError(null)

    const textToSpeak = mockText || attachment.caption?.trim() || messageText?.trim() || ''
    if (typeof window !== 'undefined' && 'speechSynthesis' in window && textToSpeak) {
      try {
        window.speechSynthesis.cancel()
        const utterance = new SpeechSynthesisUtterance(textToSpeak)
        utterance.rate = speed
        utterance.lang = 'en-US'
        utterance.onend = () => {
          stopPlayback()
          setCurrentTime(0)
        }
        utterance.onerror = () => {
          // Fall back silently to timer progress
        }
        window.speechSynthesis.speak(utterance)
      } catch {
        // Timer continues smoothly if speechSynthesis is blocked
      }
    }

    mockTimerRef.current = window.setInterval(() => {
      elapsed += 0.1 * speed
      if (elapsed >= total) {
        stopPlayback()
        setCurrentTime(0)
      } else {
        setCurrentTime(elapsed)
      }
    }, 100)
  }

  const togglePlay = async () => {
    if (loadError) return
    if (isPlaying) {
      stopPlayback()
      return
    }
    if (isMockTts) {
      startMockSpeech(currentTime)
      return
    }

    const audio = audioRef.current
    if (!audio) return
    claimAudioFocus(stopPlayback)
    audio.defaultPlaybackRate = speed
    audio.playbackRate = speed
    try {
      await audio.play()
      audio.playbackRate = speed
      setIsPlaying(true)
      setLoadError(null)
    } catch {
      releaseAudioFocus(stopPlayback)
      setLoadError('Could not play audio')
      setIsPlaying(false)
    }
  }

  const seekToRatio = (ratio: number) => {
    const clamped = Math.max(0, Math.min(1, ratio))
    const total = duration > 0 ? duration : estimatedMockDuration
    const nextTime = clamped * total
    setCurrentTime(nextTime)

    if (isMockTts) {
      if (isPlaying) startMockSpeech(nextTime)
      return
    }
    const audio = audioRef.current
    if (audio && Number.isFinite(audio.duration) && audio.duration > 0) {
      audio.currentTime = clamped * audio.duration
      setCurrentTime(audio.currentTime)
    }
  }

  const cycleSpeed = () => {
    const nextIdx = (speedIdx + 1) % SPEEDS.length
    setSpeedIdx(nextIdx)
    if (audioRef.current) {
      audioRef.current.playbackRate = SPEEDS[nextIdx]
    }
  }

  const progress = duration > 0 ? Math.min(1, currentTime / duration) : 0
  const activeBars = Math.round(progress * BAR_COUNT)

  return (
    <div
      className={`rounded-xl px-2.5 py-2 border min-w-[235px] sm:min-w-[270px] space-y-1.5 ${
        isGreenBubble
          ? 'bg-emerald-700/8 border-emerald-700/15'
          : 'bg-slate-50 border-slate-200/90'
      }`}
    >
      {!isMockTts && (
        <audio
          ref={audioRef}
          src={resolvedSrc}
          preload="metadata"
          onLoadedMetadata={(e) => {
            const el = e.currentTarget
            setIsLoading(false)
            if (Number.isFinite(el.duration) && el.duration > 0) {
              setDuration(el.duration)
            }
            setLoadError(null)
          }}
          onCanPlay={() => setIsLoading(false)}
          onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
          onEnded={() => {
            setIsPlaying(false)
            setCurrentTime(0)
            releaseAudioFocus(stopPlayback)
          }}
          onPause={() => {
            setIsPlaying(false)
            releaseAudioFocus(stopPlayback)
          }}
          onError={() => {
            setIsLoading(false)
            setIsPlaying(false)
            releaseAudioFocus(stopPlayback)
            setLoadError('Audio unavailable')
          }}
        />
      )}

      {/* Header row */}
      <div className="flex items-center justify-between gap-2 text-[10px] font-semibold uppercase tracking-wide">
        <span
          className={`inline-flex items-center gap-1 ${
            isGreenBubble ? 'text-emerald-900/80' : 'text-[#008069]'
          }`}
        >
          {isHomeownerVoice ? <Mic className="w-3 h-3" /> : <Volume2 className="w-3 h-3" />}
          {isHomeownerVoice ? 'Voice note' : 'Voice instruction'}
        </span>

        <button
          type="button"
          onClick={cycleSpeed}
          className="rounded-full bg-black/8 hover:bg-black/15 text-slate-700 px-1.5 py-0.5 text-[10px] font-bold transition-colors cursor-pointer"
          title="Change playback speed"
        >
          {speed}x
        </button>
      </div>

      {/* Main player controls + interactive waveform */}
      <div className="flex items-center gap-2.5">
        <button
          type="button"
          onClick={() => void togglePlay()}
          disabled={Boolean(loadError)}
          className={`w-9 h-9 rounded-full flex items-center justify-center shrink-0 shadow-xs transition-colors cursor-pointer disabled:cursor-not-allowed disabled:opacity-45 ${
            isGreenBubble
              ? 'bg-[#075e54] hover:bg-[#054c44] text-white'
              : 'bg-[#00a884] hover:bg-[#008f70] text-white'
          }`}
          aria-label={isPlaying ? 'Pause voice message' : 'Play voice message'}
        >
          {isLoading ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : isPlaying ? (
            <Pause className="w-4 h-4 fill-current" />
          ) : (
            <Play className="w-4 h-4 fill-current translate-x-0.5" />
          )}
        </button>

        <div className="flex-1 min-w-0 space-y-1">
          {/* Interactive waveform bars */}
          <div
            className="flex items-center gap-[2px] h-7 cursor-pointer"
            role="slider"
            aria-label="Audio playback position"
            aria-valuemin={0}
            aria-valuemax={Math.round(duration)}
            aria-valuenow={Math.round(currentTime)}
            onClick={(e) => {
              const rect = e.currentTarget.getBoundingClientRect()
              seekToRatio((e.clientX - rect.left) / rect.width)
            }}
          >
            {bars.map((heightPct, i) => {
              const isFilled = i < activeBars
              return (
                <span
                  key={i}
                  className={`flex-1 rounded-full transition-colors ${
                    isFilled
                      ? isGreenBubble
                        ? 'bg-[#075e54]'
                        : 'bg-[#00a884]'
                      : isGreenBubble
                        ? 'bg-emerald-900/20'
                        : 'bg-slate-300'
                  }`}
                  style={{ height: `${heightPct}%` }}
                />
              )
            })}
          </div>

          <div className="flex items-center justify-between text-[10px] font-mono text-slate-500">
            <span>
              {isPlaying || currentTime > 0 ? formatSeconds(currentTime) : formatSeconds(duration)}
            </span>
            {loadError ? (
              <span className="inline-flex items-center gap-1 text-rose-600 font-sans font-medium">
                <AlertCircle className="w-3 h-3" />
                {loadError}
              </span>
            ) : (
              <span>{duration > 0 ? formatSeconds(duration) : 'Audio'}</span>
            )}
          </div>
        </div>
      </div>

      {/* Live Gradium STT transcription status / transcript */}
      {(attachment.transcription_status === 'pending' ||
        attachment.transcription_status === 'processing') && (
        <div className="flex items-center gap-1.5 text-[11px] text-slate-500 pt-1 border-t border-black/5">
          <Loader2 className="w-3 h-3 animate-spin text-[#00a884]" />
          <span>Transcribing voice memo…</span>
        </div>
      )}
      {attachment.transcript && (
        <div className="text-xs text-slate-700 leading-relaxed pt-1 border-t border-black/5 italic">
          “{attachment.transcript}”
        </div>
      )}
      {attachment.transcription_status === 'failed' && !attachment.transcript && (
        <div className="text-[11px] text-amber-700 pt-1 border-t border-black/5">
          Transcription unavailable (audio saved)
        </div>
      )}
      {showTranscriptCaption && (
        <div className="text-xs text-slate-700 leading-relaxed pt-1 border-t border-black/5 italic">
          “{attachment.caption}”
        </div>
      )}
    </div>
  )
}
