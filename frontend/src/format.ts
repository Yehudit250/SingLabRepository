import type { TrackRole } from './api'

export const formatTime = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`

/** m:ss.t - a singer needs tenths of a second for an entry point. */
export const formatPrecise = (s: number) => `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, '0')}`

/** "1:05.3", "65.3" or "65" -> seconds; null when it is not a time. */
export function parseTime(text: string): number | null {
  const m = /^\s*(?:(\d+):)?(\d+(?:[.,]\d+)?)\s*$/.exec(text)
  return m ? +(m[1] ?? 0) * 60 + +m[2].replace(',', '.') : null
}

export function entryDescription(beatsBefore?: number): string {
  if (!beatsBefore) return 'השירה מתחילה כמעט מיד'
  const bars = beatsBefore / 4
  const barsText = Number.isInteger(bars) ? ` (${bars === 1 ? 'תיבה אחת' : `${bars} תיבות`})` : ''
  return `אחרי פתיחה של ${beatsBefore} פעמות${barsText}`
}

export const KIND_LABEL: Record<string, string> = {
  intro: 'פתיחה',
  verse: 'בית',
  chorus: 'פזמון',
  bridge: 'גשר',
  instrumental: 'קטע נגינה',
  outro: 'סיום',
}

export const ROLE_LABEL: Record<TrackRole, string> = {
  lead: 'זמר',
  harmony: 'קול שני',
  choir: 'מקהלה',
  accompaniment: 'ליווי',
}

export const KIND_ORDER = ['intro', 'verse', 'chorus', 'bridge', 'instrumental', 'outro'] as const

/** "בית 1", "פזמון 2"... - numbered per kind; a kind that appears once keeps its plain name. */
export function sectionLabels(sections: { kind: string }[]): string[] {
  const total: Record<string, number> = {}
  for (const s of sections) total[s.kind] = (total[s.kind] ?? 0) + 1
  const seen: Record<string, number> = {}
  return sections.map((s) => {
    seen[s.kind] = (seen[s.kind] ?? 0) + 1
    const name = KIND_LABEL[s.kind] ?? s.kind
    return total[s.kind] > 1 ? `${name} ${seen[s.kind]}` : name
  })
}
