import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import {
  AlertTriangle, ArrowLeft, ChevronLeft, ChevronRight, Combine, Copy, Layers, ListMusic, Mic, Pause, Play, Plus,
  RotateCcw, Save, Scissors, Trash, Wand2,
} from 'lucide-react'
import { api, arrangeSong, detectStructure, fetchBytes, notify, type ProjectDetail, type Section, type SectionKind } from '../api'
import { arrangeBuffer, decode, MultiPlayer, peaks } from '../audio/engine'
import { Header, PartsLane, Spinner, Stepper, Waveform } from '../components'
import { formatTime, KIND_LABEL, KIND_ORDER, sectionLabels } from '../format'

const range = (a: number, b: number) => Array.from({ length: Math.max(0, b - a) }, (_, i) => a + i)
const sameOrder = (a: number[], b: number[]) => a.length === b.length && a.every((v, i) => v === b[i])
const sameBounds = (a: Section[], b: Section[]) =>
  a.length === b.length && a.every((s, i) => Math.abs(s.start - b[i].start) < 0.02 && Math.abs(s.end - b[i].end) < 0.02)
const round3 = (t: number) => Math.round(t * 1000) / 1000

/** Shorter version: up to the end of the first chorus, then straight to the last chorus. */
function presetShort(sections: Section[]): number[] {
  const kinds = sections.map((s) => s.kind)
  const first = kinds.indexOf('chorus')
  const last = kinds.lastIndexOf('chorus')
  if (first >= 0 && last > first) return [...range(0, first + 1), ...range(last, sections.length)]
  const verses = range(0, sections.length).filter((i) => kinds[i] === 'verse')
  if (verses.length > 1) return range(0, sections.length).filter((i) => i !== verses[1])
  return range(0, sections.length)
}

/** Longer version: the last chorus (or last sung part) once more. */
function presetLong(sections: Section[]): number[] {
  const kinds = sections.map((s) => s.kind)
  let k = kinds.lastIndexOf('chorus')
  if (k < 0) k = Math.max(kinds.lastIndexOf('verse'), 0)
  const order = range(0, sections.length)
  order.splice(k + 1, 0, k)
  return order
}

/** A split point on a bar line (every 4 beats from the part's start), nearest to `t`. */
function snapToBar(beats: number[], start: number, end: number, t: number): number | null {
  const nearest = (x: number) => beats.reduce((bi, b, i) => (Math.abs(b - x) < Math.abs(beats[bi] - x) ? i : bi), 0)
  let best: number | null = null
  if (beats.length >= 8) {
    for (let k = nearest(start) + 4; k < beats.length && beats[k] < end - 1; k += 4) {
      if (beats[k] > start + 1 && (best === null || Math.abs(beats[k] - t) < Math.abs(best - t))) best = beats[k]
    }
  }
  if (best === null && t > start + 1 && t < end - 1) best = t
  return best === null ? null : round3(best)
}

type Which = 'source' | 'arranged'

export default function Arrange() {
  const { id } = useParams()
  const nav = useNavigate()
  const [project, setProject] = useState<ProjectDetail | null>(null)
  const [source, setSource] = useState<AudioBuffer | null>(null)
  const [sourceWave, setSourceWave] = useState<Float32Array | null>(null)
  const [sections, setSections] = useState<Section[]>([])
  const [order, setOrder] = useState<number[]>([])
  const [sel, setSel] = useState(0)
  const [chip, setChip] = useState<number | null>(null)
  const [which, setWhich] = useState<Which | null>(null)
  const [pos, setPos] = useState<Record<Which, number>>({ source: 0, arranged: 0 })
  const [busy, setBusy] = useState('')
  const player = useRef<{ which: Which; buffer: AudioBuffer; p: MultiPlayer } | null>(null)
  const stopAt = useRef<number | null>(null)

  const analysis = project?.analysis ?? null
  const timeline = analysis?.original ?? analysis
  const savedSections = useMemo(() => analysis?.source_sections ?? analysis?.structure ?? [], [analysis])
  const savedOrder = useMemo(() => analysis?.arrangement ?? range(0, savedSections.length), [analysis, savedSections])
  const arranged = !!analysis?.original
  const hasRecording = !!project?.assets.some((a) => a.kind === 'recording')

  const adopt = useCallback((p: ProjectDetail) => {
    setProject(p)
    const a = p.analysis
    const secs = a?.source_sections ?? a?.structure ?? []
    setSections(secs.map((s) => ({ start: s.start, end: s.end, kind: s.kind, group: s.group ?? null })))
    setOrder(a?.arrangement ?? range(0, secs.length))
    setChip(null)
  }, [])

  // Load the project; the backing we edit is always the untouched original.
  useEffect(() => {
    let alive = true
    let timer: ReturnType<typeof setTimeout>
    const load = async () => {
      const p = await api<ProjectDetail>(`/projects/${id}`)
      if (!alive) return
      adopt(p)
      if (!p.analysis) { timer = setTimeout(() => void load(), 1500); return }
      const asset = p.assets.find((x) => x.kind === 'backing_original') ?? p.assets.find((x) => x.kind === 'backing')
      if (!asset) return
      const buffer = await decode(await fetchBytes(asset.data_url))
      if (!alive) return
      setSource(buffer)
      setSourceWave(peaks(buffer, 900))
    }
    load().catch((e) => notify((e as Error).message, 'error'))
    return () => { alive = false; clearTimeout(timer); player.current?.p.dispose() }
  }, [id, adopt])

  // Preview of the new version, built in the browser.
  const preview = useMemo(() => {
    if (!source || !sections.length || !order.length) return null
    const buffer = arrangeBuffer(source, sections, order)
    const lengths = order.map((i) => sections[i].end - sections[i].start)
    const starts = lengths.map((_, n) => lengths.slice(0, n).reduce((a, b) => a + b, 0))
    const parts: Section[] = order.map((i, n) => ({ start: starts[n], end: starts[n] + lengths[n], kind: sections[i].kind }))
    const duration = lengths.reduce((a, b) => a + b, 0)
    return { buffer, wave: peaks(buffer, 900), parts, duration }
  }, [source, sections, order])

  useEffect(() => {
    if (!which) return
    let frame = 0
    const tick = () => {
      const cur = player.current
      if (cur) {
        const t = cur.p.position
        setPos((p) => ({ ...p, [cur.which]: t }))
        if (stopAt.current !== null && t >= stopAt.current) {
          cur.p.pause()
          stopAt.current = null
          setWhich(null)
          return
        }
      }
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [which])

  const stop = () => {
    player.current?.p.pause()
    stopAt.current = null
    setWhich(null)
  }

  const play = (w: Which, from?: number, until?: number) => {
    const buffer = w === 'source' ? source : preview?.buffer
    if (!buffer) return
    if (player.current?.buffer !== buffer) {
      player.current?.p.dispose()
      const p = new MultiPlayer([buffer], [1])
      p.onEnded = () => setWhich(null)
      player.current = { which: w, buffer, p }
    }
    stopAt.current = until ?? null
    player.current.p.play(from ?? pos[w])
    setWhich(w)
  }

  const toggle = (w: Which) => (which === w ? stop() : play(w))
  const seek = (w: Which) => (t: number) => {
    setPos((p) => ({ ...p, [w]: t }))
    if (which === w) play(w, t)
  }

  /** Every edit goes through here: the preview changes, so playback of it stops. */
  const edit = (nextSections: Section[], nextOrder: number[]) => {
    if (which === 'arranged') stop()
    setSections(nextSections)
    setOrder(nextOrder)
    setPos((p) => ({ ...p, arranged: 0 }))
  }

  // ----- parts of the original song -----
  const setKind = (i: number, kind: SectionKind) => edit(sections.map((s, k) => (k === i ? { ...s, kind } : s)), order)

  const splitPoint = (i: number): number | null => {
    const s = sections[i]
    if (!s) return null
    const t = pos.source > s.start && pos.source < s.end ? pos.source : (s.start + s.end) / 2
    return snapToBar(timeline?.tempo.beats ?? [], s.start, s.end, t)
  }

  const split = (i: number) => {
    const t = splitPoint(i)
    if (t === null) return
    const s = sections[i]
    const next = [...sections.slice(0, i), { ...s, end: t }, { ...s, start: t }, ...sections.slice(i + 1)]
    edit(next, order.flatMap((k) => (k === i ? [i, i + 1] : [k > i ? k + 1 : k])))
    setSel(i + 1)
  }

  const merge = (i: number) => {
    if (i >= sections.length - 1) return
    const next = [...sections.slice(0, i), { ...sections[i], end: sections[i + 1].end }, ...sections.slice(i + 2)]
    const out: number[] = []
    order.forEach((k, n) => {
      if (k === i + 1 && order[n - 1] === i) return // the two halves played together become one part
      out.push(k === i + 1 ? i : k > i + 1 ? k - 1 : k)
    })
    edit(next, out.length ? out : [0])
    setSel(i)
  }

  // ----- the new order -----
  const addPart = (i: number) => {
    const at = chip === null ? order.length : chip + 1
    edit(sections, [...order.slice(0, at), i, ...order.slice(at)])
    setChip(at)
  }
  const moveChip = (n: number, dir: -1 | 1) => {
    const m = n + dir
    if (m < 0 || m >= order.length) return
    const next = [...order]
    ;[next[n], next[m]] = [next[m], next[n]]
    edit(sections, next)
    setChip(m)
  }
  const duplicateChip = (n: number) => { edit(sections, [...order.slice(0, n + 1), order[n], ...order.slice(n + 1)]); setChip(n + 1) }
  const removeChip = (n: number) => {
    if (order.length <= 1) return
    edit(sections, order.filter((_, k) => k !== n))
    setChip(null)
  }

  // ----- saving -----
  const orderChanged = !sameOrder(order, savedOrder)
  const boundsChanged = !sameBounds(sections, savedSections)
  const kindsChanged = sections.some((s, i) => s.kind !== savedSections[i]?.kind)
  const dirty = orderChanged || boundsChanged || kindsChanged
  const identity = sameOrder(order, range(0, sections.length))
  const timelineChanges = dirty && !(identity && !arranged) && !(!boundsChanged && !orderChanged)

  const save = async () => {
    stop()
    setBusy(timelineChanges ? 'בונים את הפלייבק החדש…' : 'שומרים…')
    try {
      const r = await arrangeSong(id!, sections, order)
      adopt(r.project)
      notify(r.removed_recordings > 0
        ? 'הפלייבק החדש מוכן. ההקלטה הקודמת נמחקה כי התזמון של השיר השתנה'
        : timelineChanges ? 'הפלייבק החדש מוכן' : 'המבנה נשמר')
    } catch (e) {
      notify((e as Error).message, 'error')
    } finally {
      setBusy('')
    }
  }

  const redetect = async () => {
    if (savedSections.length && !confirm('לזהות מחדש את חלקי השיר? השינויים שעשית במבנה ובסדר יימחקו.')) return
    stop()
    setBusy('מזהים את חלקי השיר…')
    try {
      const r = await detectStructure(id!)
      adopt(r.project)
      notify('חלקי השיר זוהו')
    } catch (e) {
      notify((e as Error).message, 'error')
    } finally {
      setBusy('')
    }
  }

  const labels = sectionLabels(sections)
  const sourceDuration = timeline?.duration ?? source?.duration ?? 0
  const newDuration = preview?.duration ?? 0
  const diff = newDuration - sourceDuration

  return (
    <>
      <Header eyebrow="מבנה השיר ועריכה" title={project?.name ?? 'טוען…'}>
        <button className="primary" onClick={() => nav(`/project/${id}/record`)} disabled={dirty || !!busy}>
          <Mic />המשך להקלטה<ArrowLeft />
        </button>
      </Header>
      <Stepper current={0} />

      {!analysis || !source ? (
        <section className="panel narrow"><div className="loading-row"><Spinner />{analysis ? 'טוענים את הפלייבק…' : 'מנתחים את השיר…'}</div></section>
      ) : !sections.length ? (
        <section className="panel narrow center-card">
          <ListMusic className="big-icon" />
          <h2>עוד לא זיהינו את חלקי השיר</h2>
          <p>נזהה איפה הפתיחה, הבתים, הפזמונים והסיום, כדי שאפשר יהיה לקצר, להאריך ולהשלים שירה אוטומטית.</p>
          <button className="primary" onClick={redetect} disabled={!!busy}>{busy ? <Spinner /> : <Wand2 />}זיהוי חלקי השיר</button>
        </section>
      ) : (
        <div className="arrange-layout">
          <section className="panel">
            <div className="panel-title-row">
              <h2><ListMusic />חלקי השיר המקורי</h2>
              <button className="ghost" onClick={redetect} disabled={!!busy}><RotateCcw />זיהוי מחדש</button>
            </div>
            <p className="hint">אפשר לתקן את שם החלק, לפצל אותו או לאחד שני חלקים. מספיק להקליט בית אחד ופזמון אחד, והשאר יושלם לפי המבנה הזה.</p>
            <PartsLane parts={sections} duration={sourceDuration} active={sel} onPick={(i) => { setSel(i); seek('source')(sections[i].start) }} />
            <Waveform data={sourceWave} position={pos.source} duration={sourceDuration} parts={sections} lane={false} onSeek={seek('source')} height={80} />
            <div className="player-row">
              <button className="round" onClick={() => toggle('source')} aria-label={which === 'source' ? 'השהיה' : 'ניגון'}>{which === 'source' ? <Pause /> : <Play />}</button>
              <span className="time" dir="ltr">{formatTime(pos.source)} / {formatTime(sourceDuration)}</span>
            </div>

            <ul className="parts-list">
              {sections.map((s, i) => (
                <li key={`${s.start}-${i}`} className={sel === i ? 'on' : ''} onClick={() => setSel(i)}>
                  <i className={`dot part-${s.kind}`} />
                  <b>{labels[i]}</b>
                  <select value={s.kind} onChange={(e) => setKind(i, e.target.value as SectionKind)} aria-label={`סוג ${labels[i]}`}>
                    {KIND_ORDER.map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
                  </select>
                  <span className="range" dir="ltr">{formatTime(s.start)}–{formatTime(s.end)}</span>
                  <span className="part-actions">
                    <button title="השמעת החלק" onClick={(e) => { e.stopPropagation(); setSel(i); play('source', s.start, s.end) }}><Play /></button>
                    <button title="פיצול בנקודת הניגון (על קו תיבה)" disabled={splitPoint(i) === null} onClick={(e) => { e.stopPropagation(); split(i) }}><Scissors /></button>
                    <button title="איחוד עם החלק הבא" disabled={i === sections.length - 1} onClick={(e) => { e.stopPropagation(); merge(i) }}><Combine /></button>
                    <button title="הוספה לשיר שלך" onClick={(e) => { e.stopPropagation(); addPart(i) }}><Plus /></button>
                  </span>
                </li>
              ))}
            </ul>
          </section>

          <section className="panel">
            <h2><Layers />השיר שלך: קיצור והארכה</h2>
            <div className="segmented presets">
              <button className={identity ? 'on' : ''} onClick={() => edit(sections, range(0, sections.length))}>המבנה המקורי</button>
              <button className={sameOrder(order, presetShort(sections)) && !identity ? 'on' : ''} onClick={() => edit(sections, presetShort(sections))}>גרסה קצרה</button>
              <button className={sameOrder(order, presetLong(sections)) ? 'on' : ''} onClick={() => edit(sections, presetLong(sections))}>גרסה ארוכה</button>
            </div>
            <p className="hint">אפשר גם לבנות סדר משלך: להעתיק חלק, למחוק, להזיז, או להוסיף חלק מהרשימה בעזרת <Plus className="inline" />.</p>

            <ol className="order-chips">
              {order.map((k, n) => (
                <li key={n} className={`chip part-${sections[k].kind}${chip === n ? ' on' : ''}`} onClick={() => setChip(chip === n ? null : n)}>
                  <span className="chip-name">{labels[k]}</span>
                  <small dir="ltr">{formatTime(sections[k].end - sections[k].start)}</small>
                  {chip === n && (
                    <span className="chip-actions" onClick={(e) => e.stopPropagation()}>
                      <button title="להקדים" disabled={n === 0} onClick={() => moveChip(n, -1)}><ChevronRight /></button>
                      <button title="לאחר" disabled={n === order.length - 1} onClick={() => moveChip(n, 1)}><ChevronLeft /></button>
                      <button title="להעתיק" onClick={() => duplicateChip(n)}><Copy /></button>
                      <button title="למחוק" disabled={order.length <= 1} onClick={() => removeChip(n)}><Trash /></button>
                    </span>
                  )}
                </li>
              ))}
            </ol>

            <div className="length-facts">
              <span>אורך מקורי <b dir="ltr">{formatTime(sourceDuration)}</b></span>
              <span>אורך חדש <b dir="ltr">{formatTime(newDuration)}</b></span>
              {Math.abs(diff) >= 1 && <span className={diff < 0 ? 'shorter' : 'longer'}>{diff < 0 ? 'קצר יותר ב־' : 'ארוך יותר ב־'}<b dir="ltr">{formatTime(Math.abs(diff))}</b></span>}
            </div>

            {preview && (
              <>
                <Waveform data={preview.wave} position={pos.arranged} duration={preview.duration} parts={preview.parts} onSeek={seek('arranged')} height={70} />
                <div className="player-row">
                  <button className="round" onClick={() => toggle('arranged')} aria-label="האזנה לגרסה החדשה">{which === 'arranged' ? <Pause /> : <Play />}</button>
                  <span>האזנה לגרסה החדשה</span>
                  <span className="time" dir="ltr">{formatTime(pos.arranged)} / {formatTime(preview.duration)}</span>
                </div>
              </>
            )}

            {timelineChanges && hasRecording && (
              <div className="pill pill-warn warn-row"><AlertTriangle />התזמון של השיר משתנה, ולכן ההקלטה הקיימת תימחק ותצטרכו להקליט מחדש.</div>
            )}
            <button className="primary wide" onClick={save} disabled={!dirty || !!busy}>
              {busy ? <><Spinner />{busy}</> : <><Save />{!dirty ? 'אין שינויים לשמירה' : timelineChanges ? 'שמירה ובניית הפלייבק' : 'שמירת המבנה'}</>}
            </button>
          </section>
        </div>
      )}
    </>
  )
}
