import { useRef, type CSSProperties, type KeyboardEvent, type PointerEvent, type WheelEvent } from 'react'
import { AudioWaveform, Flame, Sparkles, Wand2 } from 'lucide-react'
import type { Settings } from './api'
import { Spinner } from './components'
import { EffectsGuide } from './guide'

type FxKey = 'compressor' | 'warmth' | 'eq_low' | 'eq_mid' | 'eq_high' | 'reverb' | 'reverb_type' | 'delay' | 'delay_time'
type Fx = Pick<Settings, FxKey>

const PRESETS: { name: string; hint: string; fx: Fx }[] = [
  { name: 'טבעי', hint: 'נקי וקרוב, כמעט בלי אפקטים',
    fx: { compressor: 0.35, warmth: 0.15, eq_low: 0, eq_mid: 0.5, eq_high: 1, reverb: 0.2, reverb_type: 'room', delay: 0, delay_time: '1/8' } },
  { name: 'חם ועמוק', hint: 'גוף, חום אנלוגי וגבוהים רכים',
    fx: { compressor: 0.55, warmth: 0.8, eq_low: 3, eq_mid: 0, eq_high: -0.5, reverb: 0.3, reverb_type: 'plate', delay: 0.15, delay_time: '1/8.' } },
  { name: 'בהיר ומודרני', hint: 'קול קדמי, נוכחות ואוויר',
    fx: { compressor: 0.75, warmth: 0.2, eq_low: -1, eq_mid: 2.5, eq_high: 4, reverb: 0.25, reverb_type: 'plate', delay: 0.25, delay_time: '1/8' } },
  { name: 'אולם', hint: 'חלל גדול ומלכותי',
    fx: { compressor: 0.5, warmth: 0.4, eq_low: 1, eq_mid: 1, eq_high: 1.5, reverb: 0.6, reverb_type: 'hall', delay: 0.1, delay_time: '1/4' } },
  { name: 'וינטג׳', hint: 'צבע של סרט הקלטה והד קצר',
    fx: { compressor: 0.65, warmth: 1, eq_low: 1.5, eq_mid: 2, eq_high: -2, reverb: 0.25, reverb_type: 'room', delay: 0.35, delay_time: 'slap' } },
]

const DEFAULTS: Fx = { compressor: 0.5, warmth: 0.3, eq_low: 0, eq_mid: 1.5, eq_high: 1.5, reverb: 0.3, reverb_type: 'plate', delay: 0, delay_time: '1/8' }

const same = (a: Fx, b: Fx) =>
  (Object.keys(b) as FxKey[]).every((k) => (typeof b[k] === 'number' ? Math.abs((a[k] as number) - (b[k] as number)) < 0.01 : a[k] === b[k]))

// ---------- rotary knob ----------

const ARC = 270
const polar = (r: number, deg: number) => {
  const a = ((deg - 90) * Math.PI) / 180
  return [50 + r * Math.cos(a), 50 + r * Math.sin(a)]
}
const arcPath = (r: number, from: number, to: number) => {
  const [x1, y1] = polar(r, from)
  const [x2, y2] = polar(r, to)
  return `M ${x1} ${y1} A ${r} ${r} 0 ${Math.abs(to - from) > 180 ? 1 : 0} 1 ${x2} ${y2}`
}

/** Studio knob: drag up/down, mouse wheel, or arrow keys. Double-click returns to the default. */
function Knob({ label, value, min, max, step, onChange, format, color = '#c084fc', bipolar = false, reset }: {
  label: string
  value: number
  min: number
  max: number
  step: number
  onChange: (v: number) => void
  format: (v: number) => string
  color?: string
  bipolar?: boolean
  reset: number
}) {
  const drag = useRef<{ y: number; v: number } | null>(null)
  const clamp = (v: number) => Math.min(max, Math.max(min, Math.round(v / step) * step))
  const set = (v: number) => onChange(Number(clamp(v).toFixed(3)))
  const pos = (value - min) / (max - min)
  const angle = -ARC / 2 + pos * ARC
  const zero = bipolar ? 0 : -ARC / 2
  const onDown = (e: PointerEvent<HTMLDivElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId)
    drag.current = { y: e.clientY, v: value }
  }
  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!drag.current) return
    const range = (max - min) * (e.shiftKey ? 0.25 : 1)
    set(drag.current.v + ((drag.current.y - e.clientY) / 160) * range)
  }
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const big = (max - min) / 10
    const moves: Record<string, number> = { ArrowUp: step, ArrowRight: step, ArrowDown: -step, ArrowLeft: -step, PageUp: big, PageDown: -big }
    if (e.key in moves) { e.preventDefault(); set(value + moves[e.key]) }
    else if (e.key === 'Home') { e.preventDefault(); set(min) }
    else if (e.key === 'End') { e.preventDefault(); set(max) }
  }
  const onWheel = (e: WheelEvent<HTMLDivElement>) => set(value + (e.deltaY < 0 ? step : -step))
  return (
    <div className="knob" style={{ '--knob': color } as CSSProperties}>
      <div className="knob-dial" role="slider" tabIndex={0} aria-label={label} aria-valuemin={min} aria-valuemax={max}
        aria-valuenow={value} aria-valuetext={format(value)} dir="ltr"
        onPointerDown={onDown} onPointerMove={onMove} onPointerUp={() => (drag.current = null)} onPointerCancel={() => (drag.current = null)}
        onKeyDown={onKey} onWheel={onWheel} onDoubleClick={() => set(reset)} title="גוררים למעלה או למטה · לחיצה כפולה מחזירה לברירת המחדל">
        <svg viewBox="0 0 100 100">
          <path d={arcPath(40, -ARC / 2, ARC / 2)} className="knob-track" />
          {Math.abs(angle - zero) > 0.5 && <path d={arcPath(40, Math.min(zero, angle), Math.max(zero, angle))} className="knob-value" />}
          <circle cx="50" cy="50" r="29" className="knob-cap" />
          <line x1={polar(14, angle)[0]} y1={polar(14, angle)[1]} x2={polar(26, angle)[0]} y2={polar(26, angle)[1]} className="knob-pointer" />
        </svg>
      </div>
      <b className="knob-value-text">{format(value)}</b>
      <span className="knob-label">{label}</span>
    </div>
  )
}

// ---------- EQ response (same filters as the server: effects.py) ----------

type Biquad = [number, number, number, number, number, number]
const SR = 44100
function peaking(fc: number, db: number, q: number): Biquad {
  const a = 10 ** (db / 40), w = (2 * Math.PI * fc) / SR, al = Math.sin(w) / (2 * q)
  return [1 + al * a, -2 * Math.cos(w), 1 - al * a, 1 + al / a, -2 * Math.cos(w), 1 - al / a]
}
function shelf(fc: number, db: number, high: boolean): Biquad {
  const a = 10 ** (db / 40), w = (2 * Math.PI * fc) / SR, c = Math.cos(w), sq = 2 * Math.sqrt(a) * (Math.sin(w) / 2) * Math.SQRT2
  return high
    ? [a * (a + 1 + (a - 1) * c + sq), -2 * a * (a - 1 + (a + 1) * c), a * (a + 1 + (a - 1) * c - sq), a + 1 - (a - 1) * c + sq, 2 * (a - 1 - (a + 1) * c), a + 1 - (a - 1) * c - sq]
    : [a * (a + 1 - (a - 1) * c + sq), 2 * a * (a - 1 - (a + 1) * c), a * (a + 1 - (a - 1) * c - sq), a + 1 + (a - 1) * c + sq, -2 * (a - 1 + (a + 1) * c), a + 1 + (a - 1) * c - sq]
}
function highpass(fc: number): Biquad {
  const w = (2 * Math.PI * fc) / SR, al = Math.sin(w) / (2 * Math.SQRT1_2), c = Math.cos(w)
  return [(1 + c) / 2, -(1 + c), (1 + c) / 2, 1 + al, -2 * c, 1 - al]
}
function magnitudeDb(filters: Biquad[], f: number): number {
  const w = (2 * Math.PI * f) / SR
  let db = 0
  for (const [b0, b1, b2, a0, a1, a2] of filters) {
    const re = (b: number[]) => b[0] + b[1] * Math.cos(w) + b[2] * Math.cos(2 * w)
    const im = (b: number[]) => -(b[1] * Math.sin(w) + b[2] * Math.sin(2 * w))
    const num = Math.hypot(re([b0, b1, b2]), im([b0, b1, b2]))
    const den = Math.hypot(re([a0, a1, a2]), im([a0, a1, a2]))
    db += 20 * Math.log10(num / den)
  }
  return db
}

function EqCurve({ fx }: { fx: Fx }) {
  const W = 300, H = 110, RANGE = 12
  const filters: Biquad[] = [highpass(80), peaking(300, -1.5, 1), shelf(160, fx.eq_low, false), peaking(3000, fx.eq_mid, 0.8),
    shelf(10000, fx.eq_high, true), peaking(220, 3.5 * fx.warmth, 0.9), shelf(9000, -2.5 * fx.warmth, true)]
  const x = (f: number) => (Math.log10(f / 20) / Math.log10(1000)) * W
  const y = (db: number) => H / 2 - (Math.max(-RANGE, Math.min(RANGE, db)) / RANGE) * (H / 2 - 6)
  const pts = Array.from({ length: 90 }, (_, i) => 20 * 1000 ** (i / 89)).map((f) => `${x(f).toFixed(1)},${y(magnitudeDb(filters, f)).toFixed(1)}`)
  return (
    <svg className="eq-curve" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-label="עקומת האיקולייזר">
      <defs>
        <linearGradient id="eqfill" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="#d946ef" stopOpacity="0.45" />
          <stop offset="1" stopColor="#7c3aed" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="eqline" x1="0" x2="1">
          <stop offset="0" stopColor="#60a5fa" />
          <stop offset="0.5" stopColor="#c084fc" />
          <stop offset="1" stopColor="#f472b6" />
        </linearGradient>
      </defs>
      {[100, 1000, 10000].map((f) => <line key={f} x1={x(f)} x2={x(f)} y1={0} y2={H} className="eq-grid" />)}
      {[-6, 6].map((d) => <line key={d} x1={0} x2={W} y1={y(d)} y2={y(d)} className="eq-grid" />)}
      <line x1={0} x2={W} y1={y(0)} y2={y(0)} className="eq-zero" />
      <polygon points={`0,${H} ${pts.join(' ')} ${W},${H}`} fill="url(#eqfill)" />
      <polyline points={pts.join(' ')} className="eq-line" stroke="url(#eqline)" />
      {[[100, '100'], [1000, '1k'], [10000, '10k']].map(([f, t]) => <text key={t} x={x(+f) + 3} y={H - 5} className="eq-label">{t}</text>)}
    </svg>
  )
}

// ---------- the rack ----------

const REVERB_TYPES: [Settings['reverb_type'], string][] = [['room', 'חדר'], ['plate', 'פלייט'], ['hall', 'אולם']]
const DELAY_TIMES: [Settings['delay_time'], string][] = [['slap', 'קצר'], ['1/8', 'שמינית'], ['1/8.', 'שמינית מנוקדת'], ['1/4', 'רבע']]
const pct = (v: number) => `${Math.round(v * 100)}%`
const dbText = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(1)} dB`
const strength = (v: number) => (v < 0.05 ? 'כבוי' : v < 0.4 ? `עדין ${pct(v)}` : v < 0.7 ? `בינוני ${pct(v)}` : `חזק ${pct(v)}`)

export function EffectsRack({ settings, onChange, onApply, busy, dirty }: {
  settings: Settings
  onChange: (patch: Partial<Settings>) => void
  onApply: () => void
  busy: string | null
  dirty: boolean
}) {
  const fx: Fx = settings
  const knob = (key: 'compressor' | 'warmth' | 'reverb' | 'delay', label: string, color: string, format = strength) => (
    <Knob label={label} value={settings[key]} min={0} max={1} step={0.01} reset={DEFAULTS[key]} color={color} format={format}
      onChange={(v) => onChange({ [key]: v })} />
  )
  const eq = (key: 'eq_low' | 'eq_mid' | 'eq_high', label: string, color: string) => (
    <Knob label={label} value={settings[key]} min={-6} max={6} step={0.5} reset={DEFAULTS[key]} bipolar color={color} format={dbText}
      onChange={(v) => onChange({ [key]: v })} />
  )
  return (
    <section className="panel rack">
      <div className="rack-head">
        <h2><AudioWaveform />אפקטים לקול</h2>
        <div className="preset-row" role="group" aria-label="סגנונות מוכנים">
          {PRESETS.map((p) => (
            <button key={p.name} className={`preset${same(fx, p.fx) ? ' on' : ''}`} title={p.hint} onClick={() => onChange(p.fx)}>{p.name}</button>
          ))}
        </div>
      </div>

      <div className="rack-units">
        <div className="rack-unit unit-dyn">
          <h3><Flame />דינמיקה וחום</h3>
          <div className="knob-row">
            {knob('compressor', 'קומפרסור', '#60a5fa')}
            {knob('warmth', 'חום ועומק', '#fb923c')}
          </div>
          <p className="unit-hint">הקומפרסור מאזן בין משפטים חלשים לחזקים. החום מוסיף הרמוניות אנלוגיות ו"גוף" לקול.</p>
        </div>

        <div className="rack-unit unit-eq">
          <h3><Sparkles />איקולייזר</h3>
          <EqCurve fx={fx} />
          <div className="knob-row">
            {eq('eq_low', 'נמוכים (גוף)', '#f472b6')}
            {eq('eq_mid', 'אמצע (נוכחות)', '#c084fc')}
            {eq('eq_high', 'גבוהים (אוויר)', '#60a5fa')}
          </div>
          <p className="unit-hint">מחזק או מחליש חלקים בצליל: נמוכים לעומק, אמצע לבהירות המילים, גבוהים לברק. 0 = בלי שינוי.</p>
        </div>

        <div className="rack-unit unit-space">
          <h3><Wand2 />חלל</h3>
          <div className="space-row">
            {knob('reverb', 'ריברב', '#2dd4bf', (v) => (v < 0.02 ? 'כבוי' : pct(v)))}
            <div className="mini-seg" role="group" aria-label="סוג הריברב">
              {REVERB_TYPES.map(([v, t]) => <button key={v} className={settings.reverb_type === v ? 'on' : ''} onClick={() => onChange({ reverb_type: v })}>{t}</button>)}
            </div>
          </div>
          <div className="space-row">
            {knob('delay', 'דילי (הד חוזר)', '#a3e635', (v) => (v < 0.02 ? 'כבוי' : pct(v)))}
            <div className="mini-seg" role="group" aria-label="זמן הדילי">
              {DELAY_TIMES.map(([v, t]) => <button key={v} className={settings.delay_time === v ? 'on' : ''} onClick={() => onChange({ delay_time: v })}>{t}</button>)}
            </div>
          </div>
          <p className="unit-hint">הריברב נותן תחושה של מקום, מחדר קטן ועד אולם. הדילי מסונכרן לקצב השיר, ונחלש בזמן השירה כדי שהמילים יישארו ברורות.</p>
        </div>
      </div>

      <EffectsGuide />

      <div className="rack-foot">
        <p>{dirty ? 'יש שינויים שעוד לא נשמעים בשיר.' : 'כך נשמע השיר עכשיו.'} עדכון אפקטים לוקח שניות ספורות, בלי לעבד מחדש את ההקלטה.</p>
        <button className="primary" onClick={onApply} disabled={!!busy || !dirty}>
          {busy ? <><Spinner />{busy}</> : <><Wand2 />החלת האפקטים</>}
        </button>
      </div>
    </section>
  )
}
