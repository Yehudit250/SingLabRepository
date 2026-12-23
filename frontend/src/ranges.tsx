import { useState } from 'react'
import { Plus, X } from 'lucide-react'
import type { Section } from './api'
import { PartsLane } from './components'
import { formatPrecise, sectionLabels } from './format'

type SongRange = [number, number]
const near = (a: number, b: number) => Math.abs(a - b) < 0.05
const isPart = (r: SongRange, p: Section) => near(r[0], p.start) && near(r[1], p.end)

/** Where in the song something is heard: everywhere (an empty list), or only in the chosen parts. */
export function RangePicker({ label, value, onChange, parts, duration, position }: {
  label: string
  value: SongRange[]
  onChange: (v: SongRange[]) => void
  parts: Section[]
  duration: number
  /** The player's cursor, for choosing a part that is not one of the song's sections. */
  position: number
}) {
  const [choosing, setChoosing] = useState(value.length > 0)
  const [from, setFrom] = useState<number | null>(null)
  const labels = sectionLabels(parts)
  const save = (next: SongRange[]) => onChange([...next].sort((a, b) => a[0] - b[0]))
  const toggle = (p: Section) =>
    save(value.some((r) => isPart(r, p)) ? value.filter((r) => !isPart(r, p)) : [...value, [p.start, p.end]])
  const choruses = parts.filter((p) => p.kind === 'chorus')
  const finish = () => {
    if (from === null) return
    save([...value, [Math.min(from, position), Math.max(from, position)]])
    setFrom(null)
  }
  return (
    <div className="slider range-picker" role="group" aria-label={label}>
      <div className="slider-head"><span>{label}</span></div>
      <div className="segmented">
        <button className={choosing ? '' : 'on'} onClick={() => { setChoosing(false); setFrom(null); onChange([]) }}>בכל השיר</button>
        <button className={choosing ? 'on' : ''} onClick={() => setChoosing(true)}>רק בקטעים שבחרתי</button>
      </div>
      {choosing && (
        <>
          {parts.length > 0 && duration > 0 && (
            <PartsLane parts={parts} duration={duration} onPick={(i) => toggle(parts[i])}
              active={parts.flatMap((p, i) => (value.some((r) => isPart(r, p)) ? [i] : []))} />
          )}
          <div className="range-actions">
            {choruses.length > 0 && <button className="ghost" onClick={() => save(choruses.map((p): SongRange => [p.start, p.end]))}>רק הפזמונים</button>}
            {from === null
              ? <button className="ghost" onClick={() => setFrom(position)}><Plus />קטע חופשי: מתחיל בסמן ({formatPrecise(position)})</button>
              : <button className="ghost" onClick={finish} disabled={Math.abs(position - from) < 0.3}><Plus />מ־{formatPrecise(from)} ועד הסמן ({formatPrecise(position)})</button>}
          </div>
          {value.length > 0 ? (
            <ul className="range-list">
              {value.map((r, i) => {
                const part = parts.findIndex((p) => isPart(r, p))
                return (
                  <li key={`${r[0]}-${r[1]}`}>
                    {part >= 0 && <b>{labels[part]}</b>}
                    <span dir="ltr">{formatPrecise(r[0])} – {formatPrecise(r[1])}</span>
                    <button aria-label="הסרת הקטע" onClick={() => save(value.filter((_, k) => k !== i))}><X /></button>
                  </li>
                )
              })}
            </ul>
          ) : (
            <p className="slider-hint">לוחצים על חלקי השיר שבהם רוצים לשמוע. לקטע חופשי מזיזים את הסמן בנגן שלמעלה. עד שבוחרים קטע, נשמע בכל השיר.</p>
          )}
        </>
      )}
    </div>
  )
}
