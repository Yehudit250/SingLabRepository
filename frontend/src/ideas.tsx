import { useState } from 'react'
import { Lightbulb, Mic, Play, Plus, Square, X } from 'lucide-react'
import { api, fetchBytes, notify, postJson, type Asset, type Section, type Track, type VoiceIdea } from './api'
import { decode } from './audio/engine'
import { Spinner } from './components'
import { formatTime, sectionLabels } from './format'

export type Heard = { key: string; name: string; start: number; end: number; buffer: AudioBuffer }

const LONGEST = 60
const ADVICE: Record<string, string> = {
  chorus: 'בפזמון: טרצה מעל נותנת הרמה. אפשר לשמור אותה רק לפזמון האחרון, כדי שהשיר יגדל לקראת הסוף.',
  verse: 'בבית: עדיף קול עדין מתחת או קול יציב, ואפשר גם רק בסופי המשפטים, כדי שהמילים יישארו ברורות.',
  bridge: 'בגשר: קול יציב ברקע יוצר מתח לפני הפזמון.',
}
const BEST: Record<string, string> = { chorus: 'above', verse: 'below', bridge: 'hold' }

/** Suggestions for a second voice in one part of the song: listen, add as is, or learn and sing it. */
export function SecondVoiceIdeas({ projectId, parts, range, playing, heard, onHear, onStop, onSing, onAdded, disabled }: {
  projectId: string
  parts: Section[]
  /** Chosen on the time line; used when the song has no parts. */
  range: { start: number; end: number }
  playing: boolean
  heard: Heard | null
  onHear: (idea: Heard) => void
  onStop: () => void
  /** Record it oneself, with the idea in the headphones. */
  onSing: (idea: Heard) => void
  onAdded: (track: Track, asset: Asset) => void
  disabled: boolean
}) {
  const [open, setOpen] = useState(false)
  const [found, setFound] = useState<{ start: number; end: number; own: boolean; ideas: VoiceIdea[] } | null>(null)
  const [busy, setBusy] = useState('')
  const [problem, setProblem] = useState('')
  const [part, setPart] = useState<number | null>(null)
  const labels = sectionLabels(parts)
  const sung = parts.map((p, i) => ({ ...p, i })).filter((p) => ['verse', 'chorus', 'bridge'].includes(p.kind))
  const kind = part !== null ? parts[part]?.kind : undefined

  const search = async (start: number, end: number, index: number | null) => {
    onStop()
    setPart(index)
    setFound(null)
    setProblem('')
    setBusy('search')
    const until = Math.min(end, start + LONGEST)
    try {
      const r = await api<{ own: boolean; ideas: VoiceIdea[] }>(`/projects/${projectId}/second-voices?start=${start}&end=${until}`)
      setFound({ start, end: until, ...r })
    } catch (e) {
      setProblem((e as Error).message)
    } finally {
      setBusy('')
    }
  }

  const fetchIdea = async (idea: VoiceIdea): Promise<Heard | null> => {
    if (!found) return null
    if (heard?.key === idea.key && heard.start === found.start && heard.end === found.end) return heard
    setBusy(idea.key)
    try {
      const buffer = await decode(await fetchBytes(`/projects/${projectId}/second-voices/${idea.key}?start=${found.start}&end=${found.end}`))
      return { key: idea.key, name: idea.name, start: found.start, end: found.end, buffer }
    } catch (e) {
      notify((e as Error).message, 'error')
      return null
    } finally {
      setBusy('')
    }
  }
  const listen = async (idea: VoiceIdea) => {
    if (playing && heard?.key === idea.key) return onStop()
    const h = await fetchIdea(idea)
    if (h) onHear(h)
  }
  const sing = async (idea: VoiceIdea) => {
    const h = await fetchIdea(idea)
    if (h) onSing(h)
  }
  const add = async (idea: VoiceIdea) => {
    if (!found) return
    setBusy(`add-${idea.key}`)
    try {
      const r = await postJson<{ track: Track; asset: Asset }>(`/projects/${projectId}/second-voices/${idea.key}`, { start: found.start, end: found.end })
      onAdded(r.track, r.asset)
      notify(`הקול "${idea.name}" נוסף לשיר`)
    } catch (e) {
      notify((e as Error).message, 'error')
    } finally {
      setBusy('')
    }
  }

  if (!open) {
    return <button className="secondary ideas-open" disabled={disabled} onClick={() => setOpen(true)}><Lightbulb />רעיונות לקול שני</button>
  }
  return (
    <section className="ideas" aria-label="רעיונות לקול שני">
      <div className="panel-title-row">
        <h3><Lightbulb />רעיונות לקול שני</h3>
        <button className="ghost" aria-label="סגירה" onClick={() => { onStop(); setOpen(false) }}><X /></button>
      </div>
      <p className="hint">בוחרים חלק בשיר, ושומעים איך יישמעו לידו קולות שונים לפי המנגינה והאקורדים.</p>
      <div className="range-actions">
        {sung.length > 0
          ? sung.map((p) => (
            <button key={p.i} className={`secondary${part === p.i ? ' on' : ''}`} disabled={disabled || !!busy} onClick={() => void search(p.start, p.end, p.i)}>{labels[p.i]}</button>
          ))
          : <button className="secondary" disabled={disabled || !!busy} onClick={() => void search(range.start, range.end, null)}>הקטע שבחרתי ({formatTime(range.start)} עד {formatTime(Math.min(range.end, range.start + LONGEST))})</button>}
      </div>
      {busy === 'search' && <p className="hint" role="status"><Spinner /> מקשיבים למנגינה ומחפשים קולות מתאימים…</p>}
      {problem && <p className="hint" role="alert">{problem}</p>}
      {found && (
        <>
          {kind && ADVICE[kind] && <p className="ideas-advice">{ADVICE[kind]}</p>}
          {!found.own && <p className="hint">כאן עוד לא הקלטת, ולכן הרעיונות מושמעים בקול הזמר המקורי. אפשר ללמוד מהם ולהקליט. כדי להוסיף קול מוכן, צריך קודם להקליט את החלק הזה.</p>}
          <ul>
            {found.ideas.map((idea) => {
              const on = playing && heard?.key === idea.key
              return (
                <li key={idea.key} className={on ? 'on' : ''}>
                  <button className="round" disabled={disabled || !!busy} onClick={() => void listen(idea)} aria-label={on ? 'עצירה' : `האזנה: ${idea.name}`}>{busy === idea.key ? <Spinner /> : on ? <Square /> : <Play />}</button>
                  <div>
                    <b>{idea.name}</b>{kind && BEST[kind] === idea.key && <em>מתאים לכאן</em>}
                    <p>{idea.text}</p>
                    <small>צלילים: <span dir="ltr">{idea.low} – {idea.high}</span></small>
                  </div>
                  <div className="ideas-do">
                    <button className="ghost" disabled={disabled || !!busy} onClick={() => void sing(idea)}><Mic />ללמוד ולהקליט</button>
                    {found.own && <button className="ghost" disabled={disabled || !!busy} onClick={() => void add(idea)}>{busy === `add-${idea.key}` ? <Spinner /> : <Plus />}להוסיף לשיר</button>}
                  </div>
                </li>
              )
            })}
          </ul>
        </>
      )}
    </section>
  )
}
