import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, Loader2, Mic, Pause, Play, Volume2 } from 'lucide-react'
import type { ChatAttachment } from '../api'

interface VoiceMessageBubbleProps {
  attachment: ChatAttachment
  transcriptText?: string | null
  isOwn: boolean
  autoPlay?: boolean
  onPlaybackStart?: () => void
}

const SPEEDS = [1, 1.25, 1.5, 2] as const
const BAR_COUNT = 28

// Global coordinator so only one voice instruction plays at a time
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

function resolveMediaUrl(url: string): string {
  if (
    url.startsWith('http://') ||
    url.startsWith('https://') ||
    url.startsWith('blob:') ||
    url.startsWith('data:') ||
    url.startsWith('mock-tts://')
  ) {
    return url
  }
  const apiBase = ((import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '').replace(/\/$/, '')
  return `${apiBase}${url.startsWith('/') ? url : `/${url}`}`
}

export function VoiceMessageBubble({
  attachment,
  transcriptText,
  isOwn,
  autoPlay = false,
  onPlaybackStart,
}: VoiceMessageBubbleProps) {
  const isMockTts = attachment.url.startsWith('mock-tts://')
  const resolvedUrl = useMemo(() => resolveMediaUrl(attachment.url), [attachment.url])
  const bars = useMemo(() => generateWaveform(attachment.media_id), [attachment.media_id])

  const audioRef = useRef<HTMLAudioElement | null>(null)
  const mockTimerRef = useRef<number | null>(null)
  const autoPlayAttemptedRef = useRef(false)

  const [isPlaying, setIsPlaying] = useState(false)
  const [isLoading, setIsLoading] = useState(!isMockTts)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState<number>(() => {
    if (typeof attachment.duration_seconds === 'number' && attachment.duration_seconds > 0) {
      return attachment.duration_seconds
    }
    if (!isMockTts) return 0
    const words = (attachment.caption || transcriptText || '').split(/\s+/).filter(Boolean).length
    return Math.max(4, Math.round(words / 2.6))
  })
  const [speedIdx, setSpeedIdx] = useState(1) // Default to 1.25x playback speed
  const [autoplayBlocked, setAutoplayBlocked] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)

  const speed = SPEEDS[speedIdx]

  const isMockTtsRef = useRef(isMockTts)
  isMockTtsRef.current = isMockTts

  const stopPlayback: StopFn = useCallback(() => {
    if (isMockTtsRef.current) {
      if (mockTimerRef.current !== null) {
        window.clearInterval(mockTimerRef.current)
        mockTimerRef.current = null
      }
      if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel()
      }
      setIsPlaying(false)
      releaseAudioFocus(stopPlayback)
      return
    }
    const audio = audioRef.current
    if (audio && !audio.paused) {
      audio.pause()
    }
    setIsPlaying(false)
    releaseAudioFocus(stopPlayback)
  }, [])

  const startMockSpeech = () => {
    const textToSpeak =
      attachment.caption?.trim() ||
      transcriptText?.trim() ||
      decodeURIComponent(attachment.url.replace(/^mock-tts:\/\//, ''))

    claimAudioFocus(stopPlayback)
    setAutoplayBlocked(false)
    setLoadError(null)
    setIsPlaying(true)
    onPlaybackStart?.()

    const totalSec = Math.max(3, duration)
    let elapsed = currentTime >= totalSec - 0.3 ? 0 : currentTime
    setCurrentTime(elapsed)

    if (typeof window !== 'undefined' && 'speechSynthesis' in window && textToSpeak) {
      window.speechSynthesis.cancel()
      const utter = new SpeechSynthesisUtterance(textToSpeak)
      utter.rate = speed
      utter.lang = 'en-US'
      utter.onend = () => {
        if (mockTimerRef.current !== null) {
          window.clearInterval(mockTimerRef.current)
          mockTimerRef.current = null
        }
        setCurrentTime(0)
        setIsPlaying(false)
        releaseAudioFocus(stopPlayback)
      }
      utter.onerror = () => {
        // Keep simulated timer running smoothly if voices aren't installed on Linux VM
      }
      window.speechSynthesis.speak(utter)
    }

    if (mockTimerRef.current !== null) window.clearInterval(mockTimerRef.current)
    mockTimerRef.current = window.setInterval(() => {
      elapsed += 0.1 * speed
      if (elapsed >= totalSec) {
        if (mockTimerRef.current !== null) {
          window.clearInterval(mockTimerRef.current)
          mockTimerRef.current = null
        }
        setCurrentTime(0)
        setIsPlaying(false)
        releaseAudioFocus(stopPlayback)
      } else {
        setCurrentTime(elapsed)
      }
    }, 100)
  }

  const startRealAudio = async (resetToStart = false) => {
    const audio = audioRef.current
    if (!audio) return
    claimAudioFocus(stopPlayback)
    audio.defaultPlaybackRate = speed
    audio.playbackRate = speed
    if (resetToStart) {
      audio.currentTime = 0
      setCurrentTime(0)
    }
    try {
      await audio.play()
      audio.playbackRate = speed
      setIsPlaying(true)
      setAutoplayBlocked(false)
      setLoadError(null)
      onPlaybackStart?.()
    } catch (err) {
      releaseAudioFocus(stopPlayback)
      if (err instanceof DOMException && err.name === 'NotAllowedError') {
        setAutoplayBlocked(true)
      } else {
        setLoadError('Could not play audio')
      }
    }
  }

  const togglePlay = () => {
    if (isPlaying) {
      stopPlayback()
      return
    }
    if (isMockTts) {
      startMockSpeech()
    } else {
      void startRealAudio()
    }
  }

  const cycleSpeed = () => {
    const nextIdx = (speedIdx + 1) % SPEEDS.length
    setSpeedIdx(nextIdx)
    if (audioRef.current) {
      audioRef.current.playbackRate = SPEEDS[nextIdx]
    }
  }

  const seekToRatio = (ratio: number) => {
    const clamped = Math.max(0, Math.min(1, ratio))
    if (isMockTts) {
      setCurrentTime(clamped * duration)
      return
    }
    const audio = audioRef.current
    if (audio && Number.isFinite(audio.duration) && audio.duration > 0) {
      audio.currentTime = clamped * audio.duration
      setCurrentTime(audio.currentTime)
    }
  }

  // Handle auto-play for freshly arrived incoming voice instructions.
  // Wait for audio to be buffered + brief settle so the first syllable is never clipped.
  useEffect(() => {
    if (!autoPlay || isOwn || autoPlayAttemptedRef.current) return

    let cancelled = false
    let settleTimer: number | null = null

    if (isMockTts) {
      autoPlayAttemptedRef.current = true
      settleTimer = window.setTimeout(() => {
        if (!cancelled) startMockSpeech()
      }, 150)
      return () => {
        cancelled = true
        if (settleTimer !== null) window.clearTimeout(settleTimer)
        stopPlayback()
      }
    }

    const audio = audioRef.current
    if (!audio) return

    const triggerBufferedPlay = () => {
      if (cancelled || autoPlayAttemptedRef.current) return
      autoPlayAttemptedRef.current = true
      settleTimer = window.setTimeout(() => {
        if (!cancelled) void startRealAudio(true)
      }, 120)
    }

    if (audio.readyState >= 3) {
      triggerBufferedPlay()
    } else {
      audio.addEventListener('canplaythrough', triggerBufferedPlay, { once: true })
      audio.addEventListener('canplay', triggerBufferedPlay, { once: true })
      audio.load()
    }

    return () => {
      cancelled = true
      if (settleTimer !== null) window.clearTimeout(settleTimer)
      audio.removeEventListener('canplaythrough', triggerBufferedPlay)
      audio.removeEventListener('canplay', triggerBufferedPlay)
      if (!audio.paused) {
        audio.pause()
        audio.currentTime = 0
      }
      releaseAudioFocus(stopPlayback)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoPlay, isOwn, isMockTts])

  // Cleanup on unmount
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

  const progress = duration > 0 ? Math.min(1, currentTime / duration) : 0
  const activeBars = Math.round(progress * BAR_COUNT)

  return (
    <div
      className={`rounded-xl px-2.5 py-2 border min-w-[235px] sm:min-w-[270px] space-y-1.5 ${
        isOwn
          ? 'bg-emerald-700/8 border-emerald-700/15'
          : 'bg-slate-50 border-slate-200/90'
      }`}
    >
      {!isMockTts && (
        <audio
          ref={audioRef}
          src={resolvedUrl}
          preload={isOwn ? 'metadata' : 'auto'}
          onLoadedMetadata={(e) => {
            const el = e.currentTarget
            setIsLoading(false)
            if (Number.isFinite(el.duration) && el.duration > 0) {
              setDuration(el.duration)
            }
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
            isOwn ? 'text-emerald-900/80' : 'text-[#008069]'
          }`}
        >
          {isOwn ? <Mic className="w-3 h-3" /> : <Volume2 className="w-3 h-3" />}
          {isOwn ? 'Voice note' : 'Voice instruction'}
        </span>

        <div className="flex items-center gap-1.5">
          {autoplayBlocked && (
            <span className="rounded-full bg-amber-100 text-amber-800 px-1.5 py-0.5 text-[9px] font-bold animate-pulse">
              Tap to listen
            </span>
          )}
          <button
            type="button"
            onClick={cycleSpeed}
            className="rounded-full bg-black/8 hover:bg-black/15 text-slate-700 px-1.5 py-0.5 text-[10px] font-bold transition-colors cursor-pointer"
            title="Change playback speed"
          >
            {speed}x
          </button>
        </div>
      </div>

      {/* Main player controls + interactive waveform */}
      <div className="flex items-center gap-2.5">
        <button
          type="button"
          onClick={togglePlay}
          className={`w-9 h-9 rounded-full flex items-center justify-center shrink-0 shadow-xs transition-colors cursor-pointer ${
            isOwn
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
                      ? isOwn
                        ? 'bg-[#075e54]'
                        : 'bg-[#00a884]'
                      : isOwn
                        ? 'bg-emerald-900/20'
                        : 'bg-slate-300'
                  }`}
                  style={{ height: `${heightPct}%` }}
                />
              )
            })}
          </div>

          <div className="flex items-center justify-between text-[10px] font-mono text-slate-500">
            <span>{isPlaying || currentTime > 0 ? formatSeconds(currentTime) : formatSeconds(duration)}</span>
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
    </div>
  )
}
