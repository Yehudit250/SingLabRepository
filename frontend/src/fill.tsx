import { Link } from 'react-router-dom'
import { Play } from 'lucide-react'
import type { Section } from './api'
import { formatTime, sectionLabels } from './format'

const near = (a: number, b: number) => Math.abs(a - b) < 0.05

/** The user's control over copied verses and choruses: automatic, no copy, or a copy of a chosen part. */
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
  const sung = parts.map((part, i) => ({ part, label: labels[i] })).filter(({ part }) => ['verse', 'chorus', 'bridge'].includes(part.kind))
  const choose = (start: number, choice: string) => {
    const others = value.filter(([t]) => !near(t, start))
    onChange(choice === 'auto' ? others : [...others, [start, Number(choice)]])
  }
  return (
    <div className="slider fill-editor" role="group" aria-label="העתקת בתים ופזמונים">
      <div className="slider-head"><span>מה מושר בכל חלק</span></div>
      <p className="slider-hint">משהו הועתק למקום הלא נכון? בחרו לכל חלק מה יושר בו. בחירה בחלק אחר מחליפה גם שירה שכבר הוקלטה שם.</p>
      <ul>
        {sung.map(({ part, label }) => {
          const choice = value.find(([t]) => near(t, part.start))?.[1]
          const copied = filled.find((f) => near(f.start, part.start))
          const from = copied && sung.find((s) => near(s.part.start, copied.from_start ?? -1))
          const source = choice === undefined ? undefined : sung.find((s) => near(s.part.start, choice))
          return (
            <li key={part.start}>
              <button type="button" className="track-btn" onClick={() => onListen(part.start)} aria-label={`האזנה ל${label}`} title="האזנה"><Play /></button>
              <span className="fill-name"><b>{label}</b><small>{formatTime(part.start)}{copied && ` · עכשיו: העתק${from ? ` של ${from.label}` : ''}`}</small></span>
              <select value={choice === undefined ? 'auto' : source ? String(source.part.start) : '-1'} aria-label={`מה מושר ב${label}`}
                onChange={(e) => choose(part.start, e.target.value)}>
                <option value="auto">אוטומטי</option>
                <option value="-1">רק מה שהוקלט</option>
                {sung.filter((s) => s.part !== part).map((s) => <option key={s.part.start} value={s.part.start}>העתקה של {s.label}</option>)}
              </select>
            </li>
          )
        })}
      </ul>
      <p className="slider-hint">בית סומן כפזמון, או שהגבול לא במקום? <Link to={editLink}>תיקון חלקי השיר</Link>. תיקון שמות לא מוחק הקלטות.</p>
    </div>
  )
}
