import { useEffect, useState, type ReactNode } from 'react'
import { AlertTriangle, Check, Copy, Expand, Info, X } from 'lucide-react'
import type { ContentBlock, PostScreenshot } from '../types'
import { FlowchartDiagram } from './FlowchartDiagram'

/**
 * Lightweight inline formatter supporting `inline code`, **bold**, and *italic* spans
 * without pulling in a markdown parser dependency.
 */
function renderInlineText(text: string): ReactNode[] {
  const tokens = text.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g)
  return tokens.map((token, idx) => {
    if (token.startsWith('`') && token.endsWith('`') && token.length >= 2) {
      return (
        <code
          key={idx}
          className="rounded-md bg-slate-100 px-1.5 py-0.5 font-mono text-[0.84em] font-medium text-slate-800 ring-1 ring-inset ring-slate-200/80"
        >
          {token.slice(1, -1)}
        </code>
      )
    }
    if (token.startsWith('**') && token.endsWith('**') && token.length >= 4) {
      return (
        <strong key={idx} className="font-semibold text-slate-900">
          {token.slice(2, -2)}
        </strong>
      )
    }
    if (token.startsWith('*') && token.endsWith('*') && token.length >= 3) {
      return (
        <em key={idx} className="italic text-slate-800">
          {token.slice(1, -1)}
        </em>
      )
    }
    return <span key={idx}>{token}</span>
  })
}

function CodeBlock({
  language,
  filename,
  code,
}: {
  language: string
  filename?: string
  code: string
}) {
  const [copied, setCopied] = useState(false)

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(code)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1800)
    } catch {
      // Clipboard unavailable in insecure contexts
    }
  }

  return (
    <div className="my-5 overflow-hidden rounded-2xl border border-slate-200 bg-slate-950 shadow-2xs">
      <div className="flex items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/90 px-4 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider text-sky-300">
            {language}
          </span>
          {filename && (
            <span className="truncate font-mono text-xs text-slate-300">{filename}</span>
          )}
        </div>
        <button
          type="button"
          onClick={() => void handleCopy()}
          className="inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-700 bg-slate-800/80 px-2 py-1 text-[11px] font-medium text-slate-300 transition-colors hover:bg-slate-700 hover:text-white cursor-pointer"
        >
          {copied ? (
            <>
              <Check className="h-3 w-3 text-emerald-400" />
              <span>Copied</span>
            </>
          ) : (
            <>
              <Copy className="h-3 w-3" />
              <span>Copy</span>
            </>
          )}
        </button>
      </div>
      <pre className="rsc-scrollbar overflow-x-auto p-4 font-mono text-[12.5px] leading-relaxed text-slate-100">
        <code>{code}</code>
      </pre>
    </div>
  )
}

function ScreenshotFigure({
  screenshot,
  onOpenLightbox,
}: {
  screenshot: PostScreenshot
  onOpenLightbox: (shot: PostScreenshot) => void
}) {
  return (
    <figure className="my-6 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xs">
      <div className="flex items-center justify-between gap-2 border-b border-slate-100 bg-slate-50/80 px-4 py-2">
        <div className="flex items-center gap-1.5">
          <span className="h-2.5 w-2.5 rounded-full bg-slate-300" />
          <span className="h-2.5 w-2.5 rounded-full bg-slate-300" />
          <span className="h-2.5 w-2.5 rounded-full bg-slate-300" />
          {screenshot.routeHint && (
            <span className="ml-2 rounded-md bg-white px-2 py-0.5 font-mono text-[11px] text-slate-500 ring-1 ring-inset ring-slate-200">
              {screenshot.routeHint}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => onOpenLightbox(screenshot)}
          className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-slate-500 transition-colors hover:bg-slate-200/60 hover:text-slate-800 cursor-pointer"
          aria-label={`Inspect ${screenshot.alt} full size`}
        >
          <Expand className="h-3 w-3" />
          <span className="hidden sm:inline">Expand</span>
        </button>
      </div>

      <button
        type="button"
        onClick={() => onOpenLightbox(screenshot)}
        className="group relative block w-full cursor-zoom-in overflow-hidden bg-slate-100 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-900/40"
      >
        <img
          src={screenshot.src}
          alt={screenshot.alt}
          loading="lazy"
          className="block h-auto w-full object-cover transition-transform duration-200 group-hover:scale-[1.005]"
        />
      </button>

      <figcaption className="border-t border-slate-100 bg-white px-4 py-2.5 text-xs text-slate-500">
        {screenshot.caption}
      </figcaption>
    </figure>
  )
}

export function PostRichContent({ blocks }: { blocks: ContentBlock[] }) {
  const [lightboxShot, setLightboxShot] = useState<PostScreenshot | null>(null)

  useEffect(() => {
    if (!lightboxShot) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setLightboxShot(null)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [lightboxShot])

  return (
    <>
      <div className="space-y-4">
        {blocks.map((block, idx) => {
          switch (block.type) {
            case 'paragraph':
              return (
                <p key={idx} className="text-[15px] leading-7 text-slate-700">
                  {renderInlineText(block.text)}
                </p>
              )

            case 'bullets':
              return (
                <ul
                  key={idx}
                  className="list-disc space-y-2 pl-5 text-[15px] leading-7 text-slate-700 marker:text-slate-400"
                >
                  {block.items.map((item, i) => (
                    <li key={i}>{renderInlineText(item)}</li>
                  ))}
                </ul>
              )

            case 'code':
              return (
                <CodeBlock
                  key={idx}
                  language={block.block.language}
                  filename={block.block.filename}
                  code={block.block.code}
                />
              )

            case 'callout': {
              const isWarn = block.tone === 'warning'
              return (
                <div
                  key={idx}
                  className={`my-5 flex gap-3 rounded-xl border p-4 text-sm ${
                    isWarn
                      ? 'border-amber-200 bg-amber-50/70 text-amber-950'
                      : 'border-sky-200 bg-sky-50/70 text-sky-950'
                  }`}
                >
                  {isWarn ? (
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                  ) : (
                    <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-600" />
                  )}
                  <div className="min-w-0 space-y-1">
                    <p className="font-semibold">{block.title}</p>
                    <p className="text-[13.5px] leading-6 opacity-90">
                      {renderInlineText(block.text)}
                    </p>
                  </div>
                </div>
              )
            }

            case 'screenshot':
              return (
                <ScreenshotFigure
                  key={idx}
                  screenshot={block.screenshot}
                  onOpenLightbox={setLightboxShot}
                />
              )

            case 'flowchart':
              return <FlowchartDiagram key={idx} spec={block.flowchart} />
          }
        })}
      </div>

      {lightboxShot && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={lightboxShot.alt}
          onClick={() => setLightboxShot(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/85 p-4 backdrop-blur-xs"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="relative max-h-[92vh] w-full max-w-6xl overflow-hidden rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl"
          >
            <div className="flex items-center justify-between gap-3 border-b border-slate-800 px-4 py-2.5 text-slate-200">
              <div className="min-w-0">
                <p className="truncate text-xs font-semibold">{lightboxShot.alt}</p>
                {lightboxShot.routeHint && (
                  <p className="truncate font-mono text-[11px] text-slate-400">
                    {lightboxShot.routeHint}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => setLightboxShot(null)}
                aria-label="Close image preview"
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-400 hover:bg-slate-800 hover:text-white cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="max-h-[78vh] overflow-auto bg-slate-950 p-2">
              <img
                src={lightboxShot.src}
                alt={lightboxShot.alt}
                className="mx-auto block h-auto max-w-full rounded-lg"
              />
            </div>
            <p className="border-t border-slate-800 px-4 py-2.5 text-xs text-slate-400">
              {lightboxShot.caption}
            </p>
          </div>
        </div>
      )}
    </>
  )
}
