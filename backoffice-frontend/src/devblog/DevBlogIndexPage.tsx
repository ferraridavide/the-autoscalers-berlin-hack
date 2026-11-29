import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowRight,
  Calendar,
  Clock,
  GitBranch,
  Layers,
  Search,
  Tag,
  X,
} from 'lucide-react'
import { DevBlogLayout } from './DevBlogLayout'
import { DEVBLOG_POSTS } from './posts'
import { usePageMeta } from './usePageMeta'

function formatPostDate(isoDate: string): string {
  const parsed = new Date(`${isoDate}T00:00:00Z`)
  if (Number.isNaN(parsed.getTime())) return isoDate
  return parsed.toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  })
}

export function DevBlogIndexPage() {
  usePageMeta(
    'Dev Blog · Remote Site Check',
    'Engineering notes, architecture flowcharts, and implementation deep dives for Remote Site Check (Solar, Heat Pump & 3DGS Site Visit Copilot).'
  )

  const [selectedTag, setSelectedTag] = useState<string | null>(null)
  const [query, setQuery] = useState('')

  const activeCount = useMemo(
    () => DEVBLOG_POSTS.filter((p) => !p.deprecated).length,
    []
  )
  const deprecatedCount = DEVBLOG_POSTS.length - activeCount

  const allTags = useMemo(() => {
    const counts = new Map<string, number>()
    for (const post of DEVBLOG_POSTS) {
      for (const tag of post.tags) {
        counts.set(tag, (counts.get(tag) ?? 0) + 1)
      }
    }
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  }, [])

  const filteredPosts = useMemo(() => {
    const q = query.trim().toLowerCase()
    return DEVBLOG_POSTS.filter((post) => {
      if (selectedTag && !post.tags.includes(selectedTag)) return false
      if (!q) return true
      return (
        post.title.toLowerCase().includes(q) ||
        post.summary.toLowerCase().includes(q) ||
        post.tags.some((t) => t.toLowerCase().includes(q)) ||
        post.relatedFiles.some((f) => f.toLowerCase().includes(q))
      )
    })
  }, [query, selectedTag])

  return (
    <DevBlogLayout>
      {/* Hero */}
      <section className="mb-8 rounded-2xl border border-slate-200 bg-white p-6 shadow-2xs sm:p-8">
        <div className="flex flex-wrap items-center gap-2 text-xs font-semibold text-slate-500">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-2.5 py-0.5 text-slate-700">
            <GitBranch className="h-3.5 w-3.5" />
            <span>the-autoscalers-berlin-hack</span>
          </span>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-0.5 text-emerald-700 ring-1 ring-inset ring-emerald-600/20">
            <Layers className="h-3.5 w-3.5" />
            <span className="rsc-num">{activeCount} active notes</span>
          </span>
          {deprecatedCount > 0 && (
            <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2.5 py-0.5 text-rose-700 ring-1 ring-inset ring-rose-600/20">
              <AlertTriangle className="h-3 w-3" />
              <span className="rsc-num">{deprecatedCount} deprecated</span>
            </span>
          )}
        </div>

        <h1 className="mt-4 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
          Developer Blog
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-600 sm:text-[15px]">
          Implementation notes covering the real subsystems behind Remote Site Check — from the
          deterministic voice checklist agent and sub-100ms OpenCV photo gate to free German LoD2
          roof geometry, browser 3D Gaussian Splatting, and PII-masked OpenTelemetry.
        </p>

        {/* Search & Tag Filters */}
        <div className="mt-6 flex flex-col gap-3 border-t border-slate-100 pt-5">
          <div className="relative max-w-md">
            <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter by title, tag, or file path..."
              aria-label="Filter developer blog posts"
              className="h-9 w-full rounded-xl border border-slate-200 bg-slate-50/80 pr-8 pl-9 text-xs text-slate-900 placeholder:text-slate-400 transition-colors focus:border-slate-900 focus:bg-white focus:ring-2 focus:ring-slate-900/10 focus:outline-none"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                aria-label="Clear filter"
                className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:bg-slate-200/60 hover:text-slate-700 cursor-pointer"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter by tag">
            <button
              type="button"
              onClick={() => setSelectedTag(null)}
              className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-semibold transition-colors cursor-pointer ${
                selectedTag === null
                  ? 'bg-slate-900 text-white'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200/70'
              }`}
            >
              <span>All</span>
              <span className="rsc-num opacity-75">{DEVBLOG_POSTS.length}</span>
            </button>
            {allTags.map(([tag, count]) => {
              const active = selectedTag === tag
              return (
                <button
                  key={tag}
                  type="button"
                  onClick={() => setSelectedTag(active ? null : tag)}
                  aria-pressed={active}
                  className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer ${
                    active
                      ? 'bg-slate-900 text-white'
                      : 'bg-slate-100 text-slate-600 hover:bg-slate-200/70'
                  }`}
                >
                  <Tag className="h-2.5 w-2.5 opacity-70" />
                  <span>{tag}</span>
                  <span className="rsc-num opacity-70">{count}</span>
                </button>
              )
            })}
          </div>
        </div>
      </section>

      {/* Post List */}
      {filteredPosts.length === 0 ? (
        <div className="rounded-2xl border border-slate-200 bg-white p-10 text-center">
          <p className="text-sm font-semibold text-slate-800">No posts match this filter.</p>
          <button
            type="button"
            onClick={() => {
              setSelectedTag(null)
              setQuery('')
            }}
            className="mt-3 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 cursor-pointer"
          >
            Reset filters
          </button>
        </div>
      ) : (
        <div className="grid gap-5">
          {filteredPosts.map((post) => (
            <article
              key={post.slug}
              className={`group overflow-hidden rounded-2xl border bg-white shadow-2xs transition-all hover:shadow-md ${
                post.deprecated
                  ? 'border-amber-200/90 bg-slate-50/40 hover:border-amber-300'
                  : 'border-slate-200 hover:border-slate-300'
              }`}
            >
              <Link
                to={`/devblog/${post.slug}`}
                className="grid grid-cols-1 gap-0 md:grid-cols-[260px_1fr]"
              >
                {/* Cover Screenshot Thumbnail */}
                <div className="relative aspect-[16/10] overflow-hidden border-b border-slate-100 bg-slate-100 md:aspect-auto md:h-full md:border-r md:border-b-0">
                  <img
                    src={post.coverScreenshot.src}
                    alt={post.coverScreenshot.alt}
                    loading="lazy"
                    className={`h-full w-full object-cover object-top transition-transform duration-300 group-hover:scale-[1.02] ${
                      post.deprecated ? 'opacity-80 grayscale-[20%]' : ''
                    }`}
                  />
                  {post.deprecated && (
                    <span className="absolute top-2.5 left-2.5 inline-flex items-center gap-1 rounded-full bg-rose-600 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white shadow-sm ring-1 ring-inset ring-rose-500/40">
                      <AlertTriangle className="h-3 w-3" />
                      <span>Deprecated</span>
                    </span>
                  )}
                  {post.coverScreenshot.routeHint && (
                    <span className="absolute bottom-2.5 left-2.5 rounded-md bg-slate-900/80 px-2 py-0.5 font-mono text-[10px] font-medium text-white backdrop-blur-xs">
                      {post.coverScreenshot.routeHint}
                    </span>
                  )}
                </div>

                {/* Metadata + Summary */}
                <div className="flex flex-col justify-between p-5 sm:p-6">
                  <div>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-slate-500">
                      {post.deprecated && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2.5 py-0.5 font-mono text-[11px] font-bold text-rose-700 ring-1 ring-inset ring-rose-600/25">
                          <AlertTriangle className="h-3 w-3 text-rose-600" />
                          <span>Deprecated</span>
                        </span>
                      )}
                      <span className="inline-flex items-center gap-1">
                        <Calendar className="h-3.5 w-3.5 text-slate-400" />
                        <time dateTime={post.date}>{formatPostDate(post.date)}</time>
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <Clock className="h-3.5 w-3.5 text-slate-400" />
                        <span className="rsc-num">{post.readingTimeMinutes} min read</span>
                      </span>
                    </div>

                    <h2
                      className={`mt-2 text-lg font-bold tracking-tight transition-colors sm:text-xl ${
                        post.deprecated
                          ? 'text-slate-600 group-hover:text-slate-900'
                          : 'text-slate-900 group-hover:text-slate-700'
                      }`}
                    >
                      {post.title}
                    </h2>

                    <p className="mt-2 text-sm leading-6 text-slate-600">{post.summary}</p>

                    {post.deprecated && post.deprecatedReason && (
                      <p className="mt-2.5 rounded-lg border border-amber-200/80 bg-amber-50/70 px-3 py-1.5 text-xs text-amber-900">
                        <strong className="font-semibold">Superseded:</strong>{' '}
                        {post.deprecatedReason}
                      </p>
                    )}
                  </div>

                  <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3.5">
                    <div className="flex flex-wrap gap-1.5">
                      {post.tags.map((tag) => (
                        <span
                          key={tag}
                          className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-[11px] font-medium text-slate-600"
                        >
                          {tag}
                        </span>
                      ))}
                    </div>

                    <span className="inline-flex items-center gap-1 text-xs font-semibold text-slate-900">
                      <span>Read post</span>
                      <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
                    </span>
                  </div>
                </div>
              </Link>
            </article>
          ))}
        </div>
      )}
    </DevBlogLayout>
  )
}
