import type { ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { ArrowUpRight, BookOpen } from 'lucide-react'

export function DevBlogLayout({ children }: { children: ReactNode }) {
  const location = useLocation()
  const isIndex = location.pathname === '/devblog' || location.pathname === '/devblog/'

  return (
    <div className="flex min-h-screen flex-col bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-30 border-b border-slate-200/90 bg-white/95 backdrop-blur-xs">
        <div className="mx-auto flex h-14 w-full max-w-5xl items-center justify-between gap-4 px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <Link
              to="/devblog"
              className="flex items-center gap-2.5 rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-900/30"
              title="SiteCheck Dev Blog"
            >
              <span
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-900 text-base font-bold leading-none text-white shadow-xs"
                style={{ fontFamily: 'ui-rounded, "SF Pro Rounded", system-ui, sans-serif' }}
              >
                R
              </span>
              <span className="hidden text-sm font-semibold tracking-tight text-slate-900 sm:inline">
                SiteCheck
              </span>
            </Link>

            <span className="text-slate-300">/</span>

            <Link
              to="/devblog"
              className={`inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-semibold transition-colors ${
                isIndex
                  ? 'bg-slate-900 text-white'
                  : 'text-slate-700 hover:bg-slate-100 hover:text-slate-900'
              }`}
            >
              <BookOpen className="h-3.5 w-3.5" />
              <span>Dev Blog</span>
            </Link>
          </div>

          <nav aria-label="Dev Blog navigation" className="flex items-center gap-2">
            <a
              href="/"
              className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900"
            >
              <span>Homeowner App</span>
              <ArrowUpRight className="h-3 w-3 text-slate-400" />
            </a>
            <a
              href="/office"
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 shadow-2xs transition-colors hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900"
            >
              <span>Backoffice</span>
              <ArrowUpRight className="h-3 w-3 text-slate-400" />
            </a>
          </nav>
        </div>
      </header>

      <main className="mx-auto w-full max-w-5xl flex-1 px-4 py-8 sm:px-6 sm:py-10">
        {children}
      </main>

      <footer className="border-t border-slate-200/80 bg-white">
        <div className="mx-auto flex w-full max-w-5xl flex-col items-start justify-between gap-2 px-4 py-5 text-xs text-slate-500 sm:flex-row sm:items-center sm:px-6">
          <p>
            <strong className="font-semibold text-slate-700">Remote Site Check</strong> ·
            Engineering notes from{' '}
            <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[11px] text-slate-700">
              the-autoscalers-berlin-hack
            </code>
          </p>
          <div className="flex items-center gap-4">
            <Link to="/devblog" className="hover:text-slate-900">
              All posts
            </Link>
            <a href="/" className="hover:text-slate-900">
              Homeowner App
            </a>
            <a href="/office" className="hover:text-slate-900">
              Backoffice
            </a>
          </div>
        </div>
      </footer>
    </div>
  )
}
