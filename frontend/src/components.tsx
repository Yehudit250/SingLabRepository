import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { NavLink } from 'react-router-dom'
import { AudioLines, Check, FolderOpen, Home, ImagePlus, LogOut, Minus, Music2, Play, Plus, ShieldCheck, Trash2, X } from 'lucide-react'
import { api, coverObjectUrl, notify, removeCover, STATUS_LABEL, uploadCover, type Chord, type Project, type Section, type VocalSection } from './api'
import { toDb } from './audio/engine'
import { formatPrecise, parseTime, sectionLabels } from './format'
import { useSession } from './session'

type Toast = { text: string; kind: 'success' | 'error' }

export function Shell({ children }: { children: ReactNode }) {
  const { username } = useSession()
  const logout = async () => {
    try {
      await api('/auth/logout', { method: 'POST' })
      location.assign('/') // a full reload also clears songs and pictures kept in memory
    } catch (e) {
      notify((e as Error).message, 'error')
    }
  }
  const [toast, setToast] = useState<Toast | null>(null)
  useEffect(() => {
    const fn = (e: Event) => setToast((e as CustomEvent<Toast>).detail)
    window.addEventListener('singlab-toast', fn)
    return () => window.removeEventListener('singlab-toast', fn)
  }, [])
  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(null), 4500)
    return () => clearTimeout(t)
  }, [toast])
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <NavLink to="/" className="brand">
          <div className="brand-mark" aria-hidden="true"><i /><i /><i /><i /></div>
          <div><strong>SingLab</strong><span>אולפן מקצועי אצלך בבית</span></div>
        </NavLink>
        <nav>
          <NavLink to="/" end><Home />ראשי</NavLink>
          <NavLink to="/new"><Plus />שיר חדש</NavLink>
          <NavLink to="/projects"><FolderOpen />השירים שלי</NavLink>
          <NavLink to="/privacy"><ShieldCheck />פרטיות</NavLink>
        </nav>
        {username && (
          <div className="account">
            <b title={username}>{username}</b>
            <button type="button" className="ghost" onClick={() => void logout()}><LogOut />יציאה</button>
          </div>
        )}
        <div className="sidebar-note">
          <AudioLines />
          <p>הקול שלך נשאר שלך. לא משמש לאימון, ונמחק אוטומטית אחרי 7 ימים.</p>
        </div>
      </aside>
      <main>{children}</main>
      {toast && (
        <div className={`toast ${toast.kind}`} role="status">
          {toast.text}
          <button aria-label="סגירה" onClick={() => setToast(null)}><X /></button>
        </div>
      )}
    </div>
  )
}

export function Header({ title, eyebrow, children }: { title: string; eyebrow?: string; children?: ReactNode }) {
  return (
    <header className="page-header">
      <div>
        {eyebrow && <span className="eyebrow">{eyebrow}</span>}
        <h1>{title}</h1>
      </div>
      {children}
    </header>
  )
}

const STEPS = ['פלייבק', 'הקלטה', 'עיבוד', 'השיר המוכן']

export function Stepper({ current }: { current: number }) {
  return (
    <ol className="stepper">
      {STEPS.map((s, i) => (
        <li key={s} className={i < current ? 'done' : i === current ? 'active' : ''}>
          <span>{i < current ? <Check /> : i + 1}</span>
          {s}
        </li>
      ))}
    </ol>
  )
}

/** Vertical-style level meter: green zone -30..-6 dBFS, red above -3. */
export function LevelMeter({ peak, rms }: { peak: number; rms: number }) {
  const pct = (db: number) => Math.max(0, Math.min(100, ((db + 60) / 60) * 100))
  const peakDb = toDb(peak)
  return (
    <div className="meter" dir="ltr" aria-label="מד עוצמה">
      <div className="meter-zones"><i className="z-low" /><i className="z-good" /><i className="z-hot" /></div>
      <div className="meter-fill" style={{ width: `${pct(toDb(rms * 1.6))}%` }} />
      <div className={`meter-peak ${peakDb > -3 ? 'hot' : ''}`} style={{ left: `${pct(peakDb)}%` }} />
    </div>
  )
}

/** Coloured strip of song parts (intro, verse, chorus...). */
export function PartsLane({ parts, duration, active, onPick }: {
  parts: Section[]
  duration: number
  active?: number | number[]
  onPick?: (index: number) => void
}) {
  const labels = sectionLabels(parts)
  const chosen = Array.isArray(active) ? active : [active]
  return (
    <div className="parts-lane" dir="ltr">
      {parts.map((p, i) => (
        <button key={i} type="button" className={`part part-${p.kind}${chosen.includes(i) ? ' active' : ''}`} aria-pressed={onPick && chosen.includes(i)}
          style={{ left: `${(p.start / duration) * 100}%`, width: `${((p.end - p.start) / duration) * 100}%` }}
          title={labels[i]} onClick={(e) => { e.stopPropagation(); onPick?.(i) }} tabIndex={onPick ? 0 : -1}>
          <span>{labels[i]}</span>
        </button>
      ))}
    </div>
  )
}

const PART_COLORS: Record<string, string> = {
  intro: '#94a3b8',
  verse: '#a78bfa',
  chorus: '#f472b6',
  bridge: '#2dd4bf',
  instrumental: '#38bdf8',
  outro: '#94a3b8',
}
const WAVE_DEFAULT = '#a78bfa'

export function Waveform({ data, position, duration, chords, sections, parts, lane = true, onSeek, height = 110 }: {
  data: Float32Array | null
  position?: number
  duration?: number
  chords?: Chord[]
  /** Sung sections: shaded, with an entry marker at each start. */
  sections?: VocalSection[]
  /** Song parts (verse, chorus...) shown as a coloured strip above the wave. */
  parts?: Section[]
  /** Show the parts strip (false: only colour the wave, when the page draws its own strip). */
  lane?: boolean
  onSeek?: (t: number) => void
  height?: number
}) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const c = ref.current
    if (!c || !data) return
    const dpr = window.devicePixelRatio || 1
    const w = c.clientWidth
    c.width = w * dpr
    c.height = height * dpr
    const g = c.getContext('2d')!
    g.scale(dpr, dpr)
    g.clearRect(0, 0, w, height)
    let max = 0.01
    for (const v of data) if (v > max) max = v
    const step = 3
    const bars = Math.min(data.length, Math.floor(w / step))
    const played = duration && position !== undefined ? position / duration : 0
    const mid = height / 2
    // Each bar takes the colour of the song part it belongs to (verse, chorus...), mirrored around
    // the centre line, with a soft glow on what was already played.
    for (let i = 0; i < bars; i++) {
      const v = data[Math.floor((i / bars) * data.length)] / max
      const h = Math.max(2, Math.sqrt(v) * (height - 10))
      const t = (i / bars) * (duration || 0)
      const part = parts?.find((p) => p.start <= t && t < p.end)
      const color = PART_COLORS[part?.kind ?? ''] ?? WAVE_DEFAULT
      const done = i / bars < played
      g.globalAlpha = done ? 1 : 0.6
      g.shadowColor = color
      g.shadowBlur = done ? 9 : 3
      const grad = g.createLinearGradient(0, mid - h / 2, 0, mid + h / 2)
      grad.addColorStop(0, color)
      grad.addColorStop(0.5, '#ffffff')
      grad.addColorStop(1, color)
      g.fillStyle = done ? grad : color
      g.fillRect(i * step, mid - h / 2, 2, h)
    }
    g.globalAlpha = 1
    g.shadowBlur = 0
    if (played > 0 && played < 1) {
      g.fillStyle = '#fff'
      g.fillRect(Math.round(played * bars * step), 4, 1.5, height - 8)
    }
  }, [data, position, duration, height, parts])
  const pct = (t: number) => `${(t / (duration || 1)) * 100}%`
  const click = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!onSeek || !duration) return
    const r = e.currentTarget.getBoundingClientRect()
    onSeek(((e.clientX - r.left) / r.width) * duration)
  }
  return (
    <div className="waveform" dir="ltr" onClick={click}>
      {lane && parts && parts.length > 0 && duration ? <PartsLane parts={parts} duration={duration} /> : null}
      {sections && duration ? sections.map((s, i) => (
        <div key={i} className="sung-region" style={{ left: pct(s.start), width: pct(s.end - s.start) }}>
          <span>{i === 0 ? 'מתחילים לשיר' : 'כניסה'}</span>
        </div>
      )) : null}
      <canvas ref={ref} style={{ height }} />
      {chords && duration ? (
        <div className="chord-lane">
          {chords.filter((c) => c.name !== 'N' && c.end - c.start > 0.6).map((c, i) => (
            <span key={i} style={{ left: `${(c.start / duration) * 100}%`, width: `${((c.end - c.start) / duration) * 100}%` }}>{c.name}</span>
          ))}
        </div>
      ) : null}
    </div>
  )
}

export function Slider({ label, value, onChange, min = 0, max = 1, step = 0.05, left, right, format, hint }: {
  label: string
  value: number
  onChange: (v: number) => void
  min?: number
  max?: number
  step?: number
  left?: string
  right?: string
  format?: (v: number) => string
  hint?: string
}) {
  return (
    <label className="slider" style={{ '--p': `${((value - min) / (max - min)) * 100}%` } as CSSProperties}>
      <div className="slider-head">
        <span>{label}</span>
        <b>{format ? format(value) : `${Math.round(((value - min) / (max - min)) * 100)}%`}</b>
      </div>
      <input type="range" dir="ltr" min={min} max={max} step={step} value={value} onChange={(e) => onChange(+e.target.value)} />
      {(left || right) && <div className="slider-ends"><span>{right}</span><span>{left}</span></div>}
      {hint && <p className="slider-hint">{hint}</p>}
    </label>
  )
}

/** An exact moment: typed (1:05.3), or moved by a tenth of a second. */
export function TimeField({ label, value, max, onChange, disabled }: {
  label: string
  value: number
  max: number
  onChange: (t: number) => void
  disabled?: boolean
}) {
  const set = (t: number) => onChange(Math.max(0, Math.min(max, Math.round(t * 100) / 100)))
  const commit = (input: HTMLInputElement) => {
    const t = parseTime(input.value)
    if (t !== null && Math.abs(t - value) > 0.04) set(t)
    else input.value = formatPrecise(value)
  }
  return (
    <span className="time-field" dir="ltr">
      <button type="button" className="step-btn" aria-label={`${label}: עשירית שנייה קודם`} disabled={disabled} onClick={() => set(value - 0.1)}><Minus /></button>
      <input key={value} defaultValue={formatPrecise(value)} aria-label={label} title="אפשר להקליד זמן, למשל 1:05.3" disabled={disabled}
        onBlur={(e) => commit(e.target)} onKeyDown={(e) => { if (e.key === 'Enter') commit(e.currentTarget) }} />
      <button type="button" className="step-btn" aria-label={`${label}: עשירית שנייה אחר כך`} disabled={disabled} onClick={() => set(value + 0.1)}><Plus /></button>
    </span>
  )
}

export function Spinner() {
  return <span className="spinner" aria-hidden="true" />
}

/** Colour of a song card, stable per project. */
const CARD_COLORS = ['#3b82f6', '#22c55e', '#a855f7', '#f97316', '#14b8a6', '#ec4899']
function cardColor(seed: string): string {
  let h = 0
  for (const ch of seed) h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return CARD_COLORS[h % CARD_COLORS.length]
}

/** Decorative glowing wave for a song card (stable shape per project). */
export function GlowWave({ seed, color, bars = 72 }: { seed: string; color: string; bars?: number }) {
  let x = 0
  for (const ch of seed) x = (x * 33 + ch.charCodeAt(0)) >>> 0
  const rand = () => ((x = (x * 1664525 + 1013904223) >>> 0) / 4294967296)
  const heights = Array.from({ length: bars }, (_, i) => {
    const env = 0.35 + 0.65 * Math.abs(Math.sin((i / bars) * Math.PI * (1.5 + (x % 3))))
    return Math.max(0.06, env * (0.35 + 0.65 * rand()))
  })
  return (
    <svg className="glow-wave" viewBox={`0 0 ${bars * 4} 100`} preserveAspectRatio="none" aria-hidden="true" style={{ color }}>
      {heights.map((h, i) => <rect key={i} x={i * 4} y={50 - h * 46} width={2.2} height={h * 92} rx={1.1} />)}
    </svg>
  )
}

/** The song's cover picture, or a coloured placeholder. */
export function CoverArt({ url, seed, size }: { url: string | null | undefined; seed: string; size?: number }) {
  const [src, setSrc] = useState<{ url: string; blob: string } | null>(null)
  useEffect(() => {
    if (!url) return
    let alive = true
    coverObjectUrl(url).then((blob) => alive && setSrc({ url, blob })).catch(() => {})
    return () => { alive = false }
  }, [url])
  const color = cardColor(seed)
  const style = size ? { width: size, height: size } : undefined
  return url && src?.url === url ? (
    <img className="cover-art" src={src.blob} alt="עטיפת השיר" style={style} />
  ) : (
    <div className="cover-art placeholder" style={{ ...style, background: `linear-gradient(135deg, ${color}, #1e1b4b)` }}><Music2 /></div>
  )
}

/** Choose / replace / remove the cover picture. */
export function CoverPicker({ project, onChange }: { project: Project; onChange: (p: Project) => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  const pick = async (file: File | undefined) => {
    if (!file) return
    setBusy(true)
    try {
      onChange(await uploadCover(project.id, file))
      notify('העטיפה נשמרה')
    } catch (e) {
      notify((e as Error).message, 'error')
    } finally {
      setBusy(false)
      if (input.current) input.current.value = ''
    }
  }
  const remove = async () => {
    setBusy(true)
    try {
      await removeCover(project.id)
      onChange({ ...project, cover_url: null })
    } catch (e) {
      notify((e as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="cover-picker">
      <button type="button" className="cover-drop" onClick={() => input.current?.click()} disabled={busy} aria-label="בחירת תמונת עטיפה">
        <CoverArt url={project.cover_url} seed={project.id} />
        <span className="cover-overlay">{busy ? <Spinner /> : <ImagePlus />}{project.cover_url ? 'החלפת תמונה' : 'הוספת תמונה'}</span>
      </button>
      <input ref={input} type="file" accept="image/jpeg,image/png,image/webp" hidden onChange={(e) => void pick(e.target.files?.[0])} />
      <div className="cover-side">
        <p>התמונה תופיע ברשימת השירים, וגם בתוך קובץ ה־MP3, כך שנגני מוזיקה יציגו אותה.</p>
        <p className="hint">התמונה נחתכת לריבוע ומוקטנת אוטומטית.</p>
        {project.cover_url && <button type="button" className="ghost" onClick={remove} disabled={busy}><Trash2 />הסרת התמונה</button>}
      </div>
    </div>
  )
}

/** A song in the library: glowing wave in the song's colour, cover, name and status. */
export function SongCard({ project, detail, onOpen, onDelete }: {
  project: Project
  detail?: string
  onOpen: () => void
  onDelete?: () => void
}) {
  return (
    <article className="song-card" style={{ '--card': cardColor(project.id) } as CSSProperties}>
      <button type="button" className="song-card-open" onClick={onOpen} aria-label={`פתיחת ${project.name}`}>
        <div className="song-card-top">
          <span className="tag">{project.kind === 'narration' && 'קריינות · '}{STATUS_LABEL[project.status] ?? project.status}</span>
          <GlowWave seed={project.id} color={cardColor(project.id)} />
        </div>
        <div className="song-card-body">
          <CoverArt url={project.cover_url} seed={project.id} size={54} />
          <div>
            <h3>{project.name}</h3>
            <p>{detail ?? new Date(project.updated_at).toLocaleDateString('he-IL')}</p>
          </div>
          <span className="card-play"><Play /></span>
        </div>
      </button>
      {onDelete && <button type="button" className="card-delete" aria-label="מחיקה" onClick={onDelete}><Trash2 /></button>}
    </article>
  )
}
