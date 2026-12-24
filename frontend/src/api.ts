export const API = '/api'

export type Project = {
  id: string
  name: string
  description: string
  status: string
  created_at: string
  updated_at: string
  expires_at: string | null
  /** The song's cover picture (opaque binary, decoded in the browser), if one was chosen. */
  cover_url: string | null
  kind: 'song' | 'narration'
}

export type Asset = {
  id: string
  project_id: string
  kind: string
  original_name: string
  size_bytes: number
  duration_seconds: number | null
  created_at: string
  data_url: string
  /** Recordings: the channel, and the song range (seconds) this take covers. */
  meta: { hint_ms?: number; track?: string; play_from?: number; start?: number; end?: number; moved?: number; source?: string } | null
}

export type TrackRole = 'lead' | 'harmony' | 'choir' | 'accompaniment'
/** A channel: one singer, second voice, choir or accompaniment, with takes for any parts of the song. */
export type Track = {
  id: string
  name: string
  role: TrackRole
  volume: number
  pan: number
  muted: boolean
  /** Automatic pitch correction. */
  tune: boolean
  /** Recorded by an invited friend. */
  guest: boolean
  /** Narration: the character of the voice. */
  voice: string
}

/** A sound from the library. `gain`: its natural level next to the narrator. */
export type Sound = { key: string; name: string; category: 'music' | 'voices' | 'ambience' | 'effects'; loops: boolean; gain: number }
/** A sound placed on the narration. length 0: the whole sound, or until the end for one that repeats. */
export type Cue = {
  id: string
  /** Library key, or "asset:<id>" for the user's own file. */
  sound: string
  start: number
  length: number
  volume: number
  fade_in: number
  fade_out: number
  /** Steps back while someone speaks. */
  duck: boolean
}
export type Narration = {
  script: string
  words_per_minute: number
  cues: Cue[]
  noise_reduction: number
  longest_pause: number
  ducking: number
  sounds_volume: number
  loudness: 'calm' | 'podcast' | 'loud'
}

export type Chord = { start: number; end: number; name: string; root: number | null; tones: number[] }
export type VocalSection = { start: number; end: number }
export type VocalEntry = { start: number; sections: VocalSection[]; beats_before?: number; beat_seconds?: number }
export type SectionKind = 'intro' | 'verse' | 'chorus' | 'bridge' | 'instrumental' | 'outro'
/** A part of the song (verse, chorus...). `source` = index in source_sections when the song was rearranged. */
export type Section = { start: number; end: number; kind: SectionKind; group?: string | null; source?: number }
type Timeline = {
  chords: Chord[]
  tempo: { bpm: number | null; beats: number[]; confidence: number }
  duration: number
  vocal_entry?: VocalEntry | null
}
export type Analysis = {
  key: { name: string; root: number; mode: string; scale: number[]; confidence: number }
  chords: Chord[]
  tempo: { bpm: number | null; beats: number[]; confidence: number }
  duration: number
  /** Present when the backing was created from a full song: where the singing starts. */
  vocal_entry?: VocalEntry | null
  /** engine "classic": the separation model could not run, so the weaker backup was used. */
  source?: { name: string; stereo?: boolean; engine?: 'model' | 'classic' }
  /** Parts of the song on the current (possibly rearranged) timeline. */
  structure?: Section[]
  /** Parts of the original backing, and the order they are played in. */
  source_sections?: Section[]
  arrangement?: number[]
  /** The original timeline, kept when the backing was shortened or lengthened. */
  original?: Timeline
  /** Semitones from the key the song was uploaded in. */
  transpose?: number
}

export type Settings = {
  tune_strength: number
  tune_speed: number
  timing_strength: number
  noise_reduction: number
  harmony_voices: number
  harmony_volume: number
  /** Parts of the song (seconds) with automatic harmony. Empty: the whole song. */
  harmony_ranges: [number, number][]
  vocal_db: number
  backing_volume: number
  reverb: number
  /** Copy the recorded verse / chorus into the other verses / choruses. */
  fill_sections: 'all' | 'chorus' | 'off'
  /** The user's own decision for single parts: [part start, start of the part to copy, or -1 for no copy]. */
  fill_overrides: [number, number][]
  choir_voices: number
  choir_volume: number
  choir_ranges: [number, number][]
  /** Vocal effects: compressor / warmth 0..1, EQ bands in dB (-6..+6). */
  compressor: number
  warmth: number
  eq_low: number
  eq_mid: number
  eq_high: number
  reverb_type: 'room' | 'plate' | 'hall'
  delay: number
  delay_time: 'slap' | '1/8' | '1/8.' | '1/4'
}

export type QualityReport = {
  level: 'ok' | 'warning' | 'reject'
  noise_floor_db: number
  vocal_level_db: number
  snr_db: number
  problems: string[]
  tips: string[]
}

export type ProcessResult = {
  fixes: string[]
  tips: string[]
  settings: Settings
  singers: { filled?: { start: number; from_start?: number }[]; name: string; quality: QualityReport; offset: { offset_ms: number; method: string } }[]
  cost: { compute_seconds: number; song_seconds: number; realtime_factor: number }
  outputs: Record<string, string>
  rejected?: boolean
  quality?: QualityReport
}

export type Job = {
  id: string
  project_id: string
  kind: 'analysis' | 'process' | 'separate' | 'remix' | 'narrate'
  status: 'queued' | 'running' | 'completed' | 'failed' | 'rejected'
  progress: number
  message: string | null
  error: string | null
  result: ProcessResult | null
  compute_seconds: number | null
}

export type ProjectDetail = Project & {
  assets: Asset[]
  tracks: Track[]
  analysis: Analysis | null
  settings: Settings
  latest_job: Job | null
  narration: Narration | null
}

export type Config = {
  max_song_seconds: number
  max_narration_seconds: number
  retention_days: number
  max_upload_mb: number
  defaults: Settings
}

/** The login ended (or never was): the login page is shown instead of the current one. */
function checkLogin(status: number) {
  if (status === 401) window.dispatchEvent(new Event('singlab-logged-out'))
}

async function errorText(r: Response): Promise<string> {
  checkLogin(r.status)
  try {
    const body = await r.json()
    if (typeof body.detail === 'string') return body.detail
  } catch {
    /* not JSON */
  }
  return `שגיאה ${r.status}`
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const r = await fetch(API + path, options)
  if (!r.ok) throw new Error(await errorText(r))
  if (r.status === 204) return undefined as T
  // A site published without the API server answers every address with its HTML page.
  if (!r.headers.get('Content-Type')?.includes('json')) throw new Error('השרת אינו זמין כרגע')
  return (await r.json()) as T
}

export const postJson = <T,>(path: string, body: unknown) =>
  api<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

/** Upload with progress (fetch has no upload progress). */
export function upload<T>(path: string, form: FormData, onProgress?: (p: number) => void): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', API + path)
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total)
    xhr.onload = () => {
      let body: { detail?: unknown } | null = null
      try { body = JSON.parse(xhr.responseText) } catch { /* ignore */ }
      checkLogin(xhr.status)
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as T)
      else reject(new Error(typeof body?.detail === 'string' ? body.detail : `שגיאה ${xhr.status}`))
    }
    xhr.onerror = () => reject(new Error('אין חיבור לשרת'))
    xhr.send(form)
  })
}

/**
 * Audio arrives as opaque binary data (application/octet-stream) and is decoded in memory.
 * No audio URL is ever handed to an <audio> tag, so content filters do not block new takes.
 */
export async function fetchBytes(path: string): Promise<ArrayBuffer> {
  const r = await fetch(API + path, { cache: 'no-store' })
  if (!r.ok) throw new Error(await errorText(r))
  return r.arrayBuffer()
}

export async function downloadExport(projectId: string, format: 'mp3' | 'wav', which: 'mix' | 'backing' = 'mix'): Promise<void> {
  const r = await fetch(`${API}/projects/${projectId}/export?format=${format}&which=${which}`, { cache: 'no-store' })
  if (!r.ok) throw new Error(await errorText(r))
  const name = decodeURIComponent(r.headers.get('X-Filename') || `singlab.${format}`)
  const blob = new Blob([await r.arrayBuffer()], { type: format === 'mp3' ? 'audio/mpeg' : 'audio/wav' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}

export async function pollJob(id: string, onUpdate: (j: Job) => void, signal?: AbortSignal): Promise<Job> {
  for (;;) {
    if (signal?.aborted) throw new DOMException('aborted', 'AbortError')
    const job = await api<Job>(`/jobs/${id}`)
    onUpdate(job)
    if (job.status === 'completed' || job.status === 'failed' || job.status === 'rejected') return job
    await new Promise((r) => setTimeout(r, 700))
  }
}

export const STATUS_LABEL: Record<string, string> = {
  draft: 'טיוטה',
  separating: 'יוצרים פלייבק',
  backing: 'פלייבק הועלה',
  recorded: 'הוקלט',
  processing: 'בעיבוד',
  ready: 'מוכן',
  exported: 'יוצא',
}

export type ArrangeResult = { removed_recordings: number; project: ProjectDetail }

export const arrangeSong = (projectId: string, sections: Section[], order: number[]) =>
  postJson<ArrangeResult>(`/projects/${projectId}/arrange`, {
    sections: sections.map(({ start, end, kind, group }) => ({ start, end, kind, group: group ?? null })),
    order,
  })

/** An idea for a second voice next to the melody of one part of the song. */
export type VoiceIdea = { key: string; name: string; text: string; low: string; high: string; low_midi: number; high_midi: number }

export const detectStructure = (projectId: string) => postJson<ArrangeResult>(`/projects/${projectId}/structure/detect`, {})

/**
 * Square-crops and shrinks the picture in the browser (max 800x800 JPEG) before upload:
 * small files, and photo metadata such as location is not sent.
 */
async function shrinkImage(file: File, size = 800): Promise<Blob> {
  const bitmap = await createImageBitmap(file).catch(() => {
    throw new Error('לא הצלחנו לקרוא את התמונה. נסו קובץ JPG או PNG')
  })
  const side = Math.min(bitmap.width, bitmap.height)
  const out = Math.min(size, side)
  const canvas = document.createElement('canvas')
  canvas.width = out
  canvas.height = out
  canvas.getContext('2d')!.drawImage(bitmap, (bitmap.width - side) / 2, (bitmap.height - side) / 2, side, side, 0, 0, out, out)
  bitmap.close()
  return new Promise((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('עיבוד התמונה נכשל'))), 'image/jpeg', 0.88))
}

export async function uploadCover(projectId: string, file: File): Promise<Project> {
  const form = new FormData()
  form.append('file', await shrinkImage(file), 'cover.jpg')
  return api<Project>(`/projects/${projectId}/cover`, { method: 'POST', body: form })
}

export const removeCover = (projectId: string) => api<void>(`/projects/${projectId}/cover`, { method: 'DELETE' })

const coverCache = new Map<string, Promise<string>>()

/** The cover as a local blob: URL (the picture is fetched as bytes, like the audio). */
export function coverObjectUrl(url: string): Promise<string> {
  let p = coverCache.get(url)
  if (!p) {
    p = fetchBytes(url).then((b) => URL.createObjectURL(new Blob([b], { type: 'image/jpeg' })))
    p.catch(() => coverCache.delete(url))
    coverCache.set(url, p)
  }
  return p
}

export const notify = (text: string, kind: 'success' | 'error' = 'success') =>
  window.dispatchEvent(new CustomEvent('singlab-toast', { detail: { text, kind } }))

/** Where to continue working on a project, according to how far it got. */
export function projectLink(p: Project): string {
  if (p.kind === 'narration') return `/narration/${p.id}`
  if (['ready', 'exported', 'processing'].includes(p.status)) return `/project/${p.id}/result`
  if (p.status === 'recorded') return `/project/${p.id}/process`
  if (p.status === 'separating') return `/project/${p.id}/backing`
  return `/project/${p.id}/record`
}
