import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Play, RotateCcw, X } from 'lucide-react'
import type { Section } from './api'
import { sectionLabels } from './format'

const near = (a: number, b: number) => Math.abs(a - b) < 0.05
const SUNG = ['verse', 'chorus', 'bridge']

/** What is sung in every part of the song: drag one part onto another to sing it there too. */
export function FillEditor({ parts, value, onChange, filled, onListen, editLink }: {
  parts: Section[]
  /** [part start, start of the part to copy, or -1 for no copy] */
  value: [number, number][]
  onChange: (v: [number, number][]) => void
  /** What the last processing copied. */
  filled: { start: number; from_start?: number }[]
  onListen: (t: number) => void
  editLink: string
}) {
  const labels = sectionLabels(parts)
  const lane = useRef<HTMLDivElement>(null)
  const press = useRef<{ index: number; x: number; y: number; moved: boolean } | null>(null)
  const dragged = useRef(false)
  const [drag, setDrag] = useState<{ index: number; dx: number; over: number | null } | null>(null)
  const [picked, setPicked] = useState<number | null>(null)
  const length = parts[parts.length - 1]?.end ?? 1
  const sung = (i: number | null | undefined): i is number => i != null && i >= 0 && SUNG.includes(parts[i].kind)

  /** The part that is copied here, null: only what was recorded. */
  const sourceOf = (i: number): number | null => {
    const start = parts[i].start
    const choice = value.find(([t]) => near(t, start))?.[1]
    const from = choice ?? filled.find((f) => near(f.start, start))?.from_start ?? -1
    const k = parts.findIndex((p) => near(p.start, from))
    return k >= 0 && k !== i ? k : null
  }
  const choose = (target: number, choice: number | null) => {
    const start = parts[target].start
    const others = value.filter(([t]) => !near(t, start))
    onChange(choice === null ? others : [...others, [start, choice]])
  }
  /** Copying a part that is itself a copy means the part that was really sung. */
  const copy = (from: number, to: number) => {
    if (from === to) return
    const real = sourceOf(from) ?? from
    choose(to, real === to ? -1 : parts[real].start)
    setPicked(null)
  }
  const partUnder = (x: number): number | null => {
    const box = lane.current!.getBoundingClientRect()
    const t = ((x - box.left) / box.width) * length
    const i = parts.findIndex((p) => p.start <= t && t < p.end)
    return sung(i) ? i : null
  }
  const down = (index: number) => (e: React.PointerEvent) => {
    e.currentTarget.setPointerCapture(e.pointerId)
    press.current = { index, x: e.clientX, y: e.clientY, moved: false }
    dragged.current = false
  }
  const move = (e: React.PointerEvent) => {
    const p = press.current
    if (!p) return
    if (!p.moved && Math.hypot(e.clientX - p.x, e.clientY - p.y) < 6) return
    p.moved = dragged.current = true
    setDrag({ index: p.index, dx: e.clientX - p.x, over: partUnder(e.clientX) })
  }
  const up = () => {
    if (press.current?.moved && drag && drag.over !== null) copy(drag.index, drag.over)
    press.current = null
    setDrag(null)
  }
  const cancel = () => { press.current = null; setDrag(null) }
  /** Without dragging (keyboard, small screens): choose a part, then the place for it. */
  const click = (i: number) => {
    if (dragged.current) { dragged.current = false; return }
    if (picked !== null && picked !== i) copy(picked, i)
    else setPicked(picked === i ? null : i)
  }

  const copies = parts.map((_, i) => i).filter((i) => sung(i) && sourceOf(i) !== null)
  const cleared = value.filter(([, from]) => from < 0).map(([t]) => parts.findIndex((p) => near(p.start, t))).filter(sung)

  return (
    <div className="slider fill-editor" role="group" aria-label="העתקת בתים ופזמונים בגרירה">
      <div className="slider-head"><span>מה מושר בכל חלק</span></div>
      <p className="slider-hint">גוררים בית או פזמון אל המקום שבו רוצים לשמוע אותו שוב. אפשר גם ללחוץ על חלק, ואז על היעד שלו. ההעתקה מחליפה את מה שהוקלט שם.</p>
      <div className="fill-lane" dir="ltr" ref={lane}>
        {parts.map((p, i) => {
          const from = sung(i) ? sourceOf(i) : null
          const style = { left: `${(p.start / length) * 100}%`, width: `${((p.end - p.start) / length) * 100}%` }
          if (!sung(i)) return <span key={i} className={`fill-part idle part-${p.kind}`} style={style} title={labels[i]} />
          return (
            <button key={i} type="button" title={from === null ? labels[i] : `${labels[i]}: העתק של ${labels[from]}`}
              className={`fill-part part-${p.kind}${from !== null ? ' copy' : ''}${picked === i ? ' picked' : ''}${drag?.index === i ? ' dragging' : ''}${drag?.over === i && drag.index !== i ? ' over' : ''}`}
              style={{ ...style, transform: drag?.index === i ? `translateX(${drag.dx}px)` : undefined }} aria-pressed={picked === i}
              onPointerDown={down(i)} onPointerMove={move} onPointerUp={up} onPointerCancel={cancel} onClick={() => click(i)}>
              <b dir="rtl">{labels[i]}</b>
              {from !== null && <small dir="rtl">מתוך {labels[from]}</small>}
            </button>
          )
        })}
      </div>
      {drag && <p className="slider-hint" role="status">{drag.over !== null && drag.over !== drag.index ? `${labels[drag.index]} יושר גם ב${labels[drag.over]}` : 'גוררים אל בית או פזמון אחר'}</p>}
      {picked !== null && !drag && (
        <div className="range-actions" role="status">
          <span className="fill-picked">נבחר <b>{labels[picked]}</b>. לוחצים על היעד, או:</span>
          <button className="ghost" onClick={() => onListen(parts[picked].start)}><Play />האזנה</button>
          <button className="ghost" onClick={() => setPicked(null)}><X />ביטול</button>
        </div>
      )}
      {(copies.length > 0 || cleared.length > 0) && (
        <ul>
          {copies.map((i) => (
            <li key={i}>
              <button type="button" className="track-btn" onClick={() => onListen(parts[i].start)} aria-label={`האזנה ל${labels[i]}`} title="האזנה"><Play /></button>
              <span className="fill-name"><b>{labels[i]}</b><small>העתק של {labels[sourceOf(i)!]}</small></span>
              <button type="button" className="ghost" onClick={() => choose(i, -1)}><X />בלי העתק</button>
            </li>
          ))}
          {cleared.map((i) => (
            <li key={i}>
              <span className="fill-name"><b>{labels[i]}</b><small>רק מה שהוקלט שם</small></span>
              <button type="button" className="ghost" onClick={() => choose(i, null)}><RotateCcw />השלמה אוטומטית</button>
            </li>
          ))}
        </ul>
      )}
      <p className="slider-hint">בית סומן כפזמון, או שהגבול לא במקום? <Link to={editLink}>תיקון חלקי השיר</Link>. תיקון שמות לא מוחק הקלטות.</p>
    </div>
  )
}
