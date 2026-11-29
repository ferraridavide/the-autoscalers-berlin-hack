import { useEffect } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Calendar,
  Clock,
  FileCode2,
  Tag,
} from 'lucide-react'
import { DevBlogLayout } from './DevBlogLayout'
import { PostRichContent } from './components/PostRichContent'
import { DEVBLOG_POSTS, getDevBlogPostBySlug } from './posts'
import { usePageMeta } from './usePageMeta'

function formatPostDate(isoDate: string): string {
  const parsed = new Date(`${isoDate}T00:00:00Z`)
  if (Number.isNaN(parsed.getTime())) return isoDate
  return parsed.toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    timeZone: 'UTC',
  })
}

export function DevBlogPostPage() {
  const { slug } = useParams<{ slug: string }>()
  const post = slug ? getDevBlogPostBySlug(slug) : undefined

  usePageMeta(
    post ? `${post.title} · Dev Blog` : 'Post Not Found · Dev Blog',
    post
      ? post.summary
      : 'The requested developer blog post could not be found in Remote Site Check.'
  )

  useEffect(() => {
    window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior })
  }, [slug])

  if (!post) {
    return (
      <DevBlogLayout>
        <div className="mx-auto max-w-xl rounded-2xl border border-slate-200 bg-white p-8 text-center shadow-2xs">
          <p className="font-mono text-xs font-semibold uppercase tracking-wider text-slate-400">
            404 · Unknown Post Slug
          </p>
          <h1 className="mt-2 text-xl font-bold text-slate-900">Post not found</h1>
          <p className="mt-2 text-sm text-slate-600">
            No developer blog post matches <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs">{slug}</code>.
          </p>
          <Link
            to="/devblog"
            className="mt-5 inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>Back to Dev Blog</span>
          </Link>
        </div>
      </DevBlogLayout>
    )
  }

  const currentIdx = DEVBLOG_POSTS.findIndex((p) => p.slug === post.slug)
  const prevPost = currentIdx > 0 ? DEVBLOG_POSTS[currentIdx - 1] : null
  const nextPost =
    currentIdx >= 0 && currentIdx < DEVBLOG_POSTS.length - 1
      ? DEVBLOG_POSTS[currentIdx + 1]
      : null
  const supersededBy = post.supersededBySlug
    ? getDevBlogPostBySlug(post.supersededBySlug)
    : undefined

  return (
    <DevBlogLayout>
      <div className="mx-auto max-w-3xl">
        {/* Back link */}
        <Link
          to="/devblog"
          className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-600 transition-colors hover:text-slate-900"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>All engineering posts</span>
        </Link>

        {/* Article Card */}
        <article className="mt-4 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xs">
          {/* Header */}
          <header className="border-b border-slate-100 px-5 py-6 sm:px-8 sm:py-8">
            {post.deprecated && (
              <div className="mb-5 flex flex-col gap-2 rounded-xl border border-rose-200 bg-rose-50/80 p-4 text-xs text-rose-950 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-start gap-2.5">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                  <div>
                    <p className="font-bold uppercase tracking-wider text-rose-700">
                      Deprecated Architecture Note
                    </p>
                    <p className="mt-0.5 leading-5 text-rose-900/90">
                      {post.deprecatedReason ??
                        'This feature has changed substantially since this post was written.'}
                    </p>
                  </div>
                </div>
                {supersededBy && (
                  <Link
                    to={`/devblog/${supersededBy.slug}`}
                    className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-rose-700"
                  >
                    <span>Read updated post</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                )}
              </div>
            )}

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-slate-500">
              {post.deprecated && (
                <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2.5 py-0.5 font-mono text-[11px] font-bold text-rose-700 ring-1 ring-inset ring-rose-600/25">
                  <AlertTriangle className="h-3 w-3 text-rose-600" />
                  <span>Deprecated</span>
                </span>
              )}
              <span className="inline-flex items-center gap-1.5">
                <Calendar className="h-3.5 w-3.5 text-slate-400" />
                <time dateTime={post.date}>{formatPostDate(post.date)}</time>
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Clock className="h-3.5 w-3.5 text-slate-400" />
                <span className="rsc-num">{post.readingTimeMinutes} min read</span>
              </span>
            </div>

            <h1 className="mt-3 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
              {post.title}
            </h1>

            <p className="mt-3 text-sm leading-6 text-slate-600 sm:text-base">{post.summary}</p>

            <div className="mt-4 flex flex-wrap gap-1.5">
              {post.tags.map((tag) => (
                <span
                  key={tag}
                  className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-[11px] font-medium text-slate-700"
                >
                  <Tag className="h-2.5 w-2.5 text-slate-400" />
                  <span>{tag}</span>
                </span>
              ))}
            </div>

            {/* Section jump anchors + referenced files */}
            <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
              <nav aria-label="Post sections" className="flex items-center gap-2 text-xs font-semibold">
                <a
                  href="#problem"
                  className="rounded-lg bg-slate-50 px-2.5 py-1 text-slate-700 ring-1 ring-inset ring-slate-200 hover:bg-slate-100"
                >
                  1. Problem
                </a>
                <a
                  href="#reasoning"
                  className="rounded-lg bg-slate-50 px-2.5 py-1 text-slate-700 ring-1 ring-inset ring-slate-200 hover:bg-slate-100"
                >
                  2. Reasoning
                </a>
                <a
                  href="#solution"
                  className="rounded-lg bg-slate-50 px-2.5 py-1 text-slate-700 ring-1 ring-inset ring-slate-200 hover:bg-slate-100"
                >
                  3. Solution
                </a>
              </nav>
            </div>

            {post.relatedFiles.length > 0 && (
              <div className="mt-4 flex flex-wrap items-center gap-1.5">
                <span className="inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  <FileCode2 className="h-3.5 w-3.5" />
                  <span>Files:</span>
                </span>
                {post.relatedFiles.map((file) => (
                  <code
                    key={file}
                    className="rounded bg-slate-50 px-1.5 py-0.5 font-mono text-[11px] text-slate-600 ring-1 ring-inset ring-slate-200/80"
                  >
                    {file}
                  </code>
                ))}
              </div>
            )}
          </header>

          {/* Body — strictly three sections: Problem, Reasoning, Solution */}
          <div className="divide-y divide-slate-100 px-5 sm:px-8">
            <section id="problem" className="scroll-mt-20 py-7">
              <h2 className="mb-4 text-lg font-bold tracking-tight text-slate-900 sm:text-xl">
                Problem
              </h2>
              <PostRichContent blocks={post.sections.problem} />
            </section>

            <section id="reasoning" className="scroll-mt-20 py-7">
              <h2 className="mb-4 text-lg font-bold tracking-tight text-slate-900 sm:text-xl">
                Reasoning
              </h2>
              <PostRichContent blocks={post.sections.reasoning} />
            </section>

            <section id="solution" className="scroll-mt-20 py-7">
              <h2 className="mb-4 text-lg font-bold tracking-tight text-slate-900 sm:text-xl">
                Solution
              </h2>
              <PostRichContent blocks={post.sections.solution} />
            </section>
          </div>
        </article>

        {/* Prev / Next Navigation */}
        <nav
          aria-label="Adjacent posts"
          className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2"
        >
          {prevPost ? (
            <Link
              to={`/devblog/${prevPost.slug}`}
              className="group flex flex-col rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs transition-colors hover:border-slate-300 hover:bg-slate-50/70"
            >
              <span className="inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                <ArrowLeft className="h-3 w-3" />
                <span>Previous post</span>
              </span>
              <span className="mt-1 text-sm font-semibold text-slate-900 group-hover:text-slate-700">
                {prevPost.title}
              </span>
            </Link>
          ) : (
            <div />
          )}

          {nextPost ? (
            <Link
              to={`/devblog/${nextPost.slug}`}
              className="group flex flex-col items-end rounded-2xl border border-slate-200 bg-white p-4 text-right shadow-2xs transition-colors hover:border-slate-300 hover:bg-slate-50/70"
            >
              <span className="inline-flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                <span>Next post</span>
                <ArrowRight className="h-3 w-3" />
              </span>
              <span className="mt-1 text-sm font-semibold text-slate-900 group-hover:text-slate-700">
                {nextPost.title}
              </span>
            </Link>
          ) : (
            <div />
          )}
        </nav>
      </div>
    </DevBlogLayout>
  )
}
