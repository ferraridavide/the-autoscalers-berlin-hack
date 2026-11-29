import { useEffect } from 'react'

const DEFAULT_TITLE = 'Dev Blog · Remote Site Check'

export function usePageMeta(title: string, description: string): void {
  useEffect(() => {
    const prevTitle = document.title
    document.title = title

    let meta = document.querySelector<HTMLMetaElement>('meta[name="description"]')
    let created = false
    const prevContent = meta?.getAttribute('content') ?? null

    if (!meta) {
      meta = document.createElement('meta')
      meta.setAttribute('name', 'description')
      document.head.appendChild(meta)
      created = true
    }
    meta.setAttribute('content', description)

    return () => {
      document.title = prevTitle || DEFAULT_TITLE
      if (!meta) return
      if (created) {
        meta.remove()
      } else if (prevContent !== null) {
        meta.setAttribute('content', prevContent)
      } else {
        meta.removeAttribute('content')
      }
    }
  }, [title, description])
}
