export function generateRandomGermanPhone(): string {
  const prefixes = ['151', '152', '157', '160', '170', '171', '176', '179']
  const prefix = prefixes[Math.floor(Math.random() * prefixes.length)]
  const part1 = String(Math.floor(1000 + Math.random() * 9000))
  const part2 = String(Math.floor(1000 + Math.random() * 9000))
  return `+49 ${prefix} ${part1} ${part2}`
}

export function formatMessageTime(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

export function formatThreadTimestamp(iso?: string | null): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const now = new Date()
  const isSameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()
  if (isSameDay) return formatMessageTime(iso)

  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  const isYesterday =
    date.getFullYear() === yesterday.getFullYear() &&
    date.getMonth() === yesterday.getMonth() &&
    date.getDate() === yesterday.getDate()
  if (isYesterday) return 'Yesterday'

  return date.toLocaleDateString([], { day: '2-digit', month: 'short' })
}

export function formatDateDivider(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const now = new Date()
  if (date.toDateString() === now.toDateString()) return 'Today'
  const yesterday = new Date(now)
  yesterday.setDate(now.getDate() - 1)
  if (date.toDateString() === yesterday.toDateString()) return 'Yesterday'
  return date.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })
}

export function formatDeadlineBadge(deadlineIso: string): { label: string; urgent: boolean; overdue: boolean } {
  const diffMs = Date.parse(deadlineIso) - Date.now()
  if (Number.isNaN(diffMs)) return { label: '', urgent: false, overdue: false }
  const diffHours = Math.round(diffMs / 3600_000)
  if (diffMs < 0) {
    const lateHours = Math.max(1, Math.abs(diffHours))
    return {
      label: lateHours >= 24 ? `Overdue ${Math.round(lateHours / 24)}d` : `Overdue ${lateHours}h`,
      urgent: true,
      overdue: true,
    }
  }
  if (diffHours < 1) {
    const mins = Math.max(1, Math.round(diffMs / 60_000))
    return { label: `Due in ${mins}m`, urgent: true, overdue: false }
  }
  if (diffHours < 24) {
    return { label: `Due in ${diffHours}h`, urgent: diffHours <= 8, overdue: false }
  }
  const days = Math.round(diffHours / 24)
  return { label: `Due in ${days}d`, urgent: false, overdue: false }
}

export function getInitials(label: string): string {
  const cleaned = label.replace(/^Site Check\s*[·-]\s*/i, '').trim()
  const parts = cleaned.split(/\s+/).filter(Boolean)
  if (parts.length === 0) return 'SC'
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase()
  return (parts[0][0] + parts[1][0]).toUpperCase()
}
