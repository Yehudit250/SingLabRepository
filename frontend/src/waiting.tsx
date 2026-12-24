import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Activity, Mic, Music, Play, Square, Target } from 'lucide-react'
import { notify } from './api'
import { audioContext, Microphone } from './audio/engine'
import { noteName, savedRange, saveRange, sungNote, type VoiceRange } from './audio/voice'

const hz = (midi: number) => 440 * 2 ** ((midi - 69) / 12)
const USUAL: VoiceRange = { low: 52, high: 67 } // until the singer's own range is known

/** A soft tone. Returns the audio-clock time at which it ends. */
function tone(midi: number, at: number, seconds: number, out: AudioNode): number {
  const ctx = audioContext()
  for (const [partial, level] of [[1, 0.2], [2, 0.07], [3, 0.03]]) {
    const o = ctx.createOscillator()
    const g = ctx.createGain()
    o.frequency.value = hz(midi) * partial
    g.gain.setValueAtTime(0, at)
    g.gain.linearRampToValueAtTime(level, at + 0.03)
    g.gain.setValueAtTime(level, at + seconds - 0.08)
    g.gain.linearRampToValueAtTime(0, at + seconds)
    o.connect(g).connect(out)
    o.start(at)
    o.stop(at + seconds)
  }
  return at + seconds
}

/** The note being sung right now, about 15 times a second, while `on`. */
function useSungNote(on: boolean, onNote: (note: number | null) => void, onFail: () => void) {
  const handler = useRef(onNote)
  const fail = useRef(onFail)
  useEffect(() => { handler.current = onNote; fail.current = onFail })
  useEffect(() => {
    if (!on) return
    let mic: Microphone | null = null
    let timer: ReturnType<typeof setInterval> | undefined
    let gone = false
    Microphone.open().then((m) => {
      if (gone) return m.close()
      mic = m
      const ctx = audioContext()
      const listener = ctx.createAnalyser()
      listener.fftSize = 4096
      ctx.createMediaStreamSource(m.stream).connect(listener)
      const samples = new Float32Array(listener.fftSize)
      timer = setInterval(() => {
        listener.getFloatTimeDomainData(samples)
        handler.current(sungNote(samples, ctx.sampleRate))
      }, 65)
    }).catch(() => {
      if (gone) return
      notify('אין גישה למיקרופון. יש לאשר גישה בדפדפן ולוודא שמיקרופון מחובר.', 'error')
      fail.current()
    })
    return () => { gone = true; clearInterval(timer); mic?.close() }
  }, [on])
}

const HELD = 9 // readings of one steady note (about 0.6 s) before it counts

/** Finds a note that is held steadily, so a cough or a slide is not taken for part of the range. */
function useSteady() {
  const last = useRef<number[]>([])
  return useCallback((note: number | null): number | null => {
    if (note === null) { last.current = []; return null }
    last.current = [...last.current, note].slice(-HELD)
    const l = last.current
    return l.length === HELD && Math.max(...l) - Math.min(...l) < 1.2 ? l.reduce((a, b) => a + b) / HELD : null
  }, [])
}

/** Two steps: the lowest and the highest note that are still comfortable. */
export function RangeTest({ onBusy, onDone }: { onBusy?: (busy: boolean) => void; onDone?: (r: VoiceRange) => void }) {
  const [step, setStep] = useState<'idle' | 'low' | 'high'>('idle')
  const [now, setNow] = useState<number | null>(null)
  const [low, setLow] = useState<number | null>(null)
  const [high, setHigh] = useState<number | null>(null)
  const [range, setRange] = useState(savedRange)
  const steady = useSteady()
  const go = (s: 'idle' | 'low' | 'high') => { setStep(s); setNow(null); onBusy?.(s !== 'idle') }
  useSungNote(step !== 'idle', (note) => {
    setNow(note)
    const held = steady(note)
    if (held === null) return
    if (step === 'low') setLow((v) => (v === null ? held : Math.min(v, held)))
    if (step === 'high') setHigh((v) => (v === null ? held : Math.max(v, held)))
  }, () => go('idle'))

  const start = () => { setLow(null); setHigh(null); go('low') }
  const finish = () => {
    if (low === null || high === null) return
    go('idle')
    if (high - low < 5) return notify('ההפרש בין הצליל הנמוך לגבוה קטן מדי. נסו שוב, ולכו קצת יותר לקצוות.', 'error')
    const r = { low: Math.round(low), high: Math.round(high) }
    saveRange(r)
    setRange(r)
    onDone?.(r)
  }
  const found = step === 'low' ? low : high
  return (
    <div className="game">
      {step === 'idle' ? (
        <>
          <p>{range ? <>המנעד הנוח שלך: מ<b>{noteName(range.low)}</b> הנמוך עד <b>{noteName(range.high)}</b> הגבוה, {range.high - range.low} חצאי טונים.</> : 'שרים את הצליל הכי נמוך ואת הצליל הכי גבוה שנוח לך, ואנחנו נמצא את הסולם שמתאים לקול שלך.'}</p>
          <button className="primary" onClick={start}><Mic />{range ? 'בדיקה מחדש' : 'התחלת הבדיקה'}</button>
        </>
      ) : (
        <>
          <p><b>{step === 'low' ? 'שלב 1 מתוך 2: רדו לאט לצליל הכי נמוך שנוח לך, והחזיקו אותו' : 'שלב 2 מתוך 2: עלו לאט לצליל הכי גבוה שנוח לך, בלי לצעוק, והחזיקו אותו'}</b></p>
          <div className="game-note" role="status">{now === null ? '—' : noteName(now)}</div>
          <p className="hint">{found === null ? 'מחכים לצליל יציב…' : `נשמר: ${noteName(found)}. אפשר להמשיך לנסות, או להתקדם.`}</p>
          <div className="range-actions">
            {step === 'low'
              ? <button className="primary" disabled={low === null} onClick={() => go('high')}>לצליל הגבוה</button>
              : <button className="primary" disabled={high === null} onClick={finish}>סיום</button>}
            <button className="ghost" onClick={() => go('idle')}>ביטול</button>
          </div>
        </>
      )}
    </div>
  )
}

const PATTERN = [0, 2, 4, 5, 7, 5, 4, 2, 0]
const SYLLABLES = ['מָה', 'מֶה', 'מִי', 'מוֹ', 'מוּ']
const BEAT = 0.5

/** Plays five-note scales, each a little higher; the singer repeats after every one. */
function WarmUp({ onBusy }: { onBusy: (busy: boolean) => void }) {
  const [on, setOn] = useState(false)
  const [round, setRound] = useState(0)
  const [mine, setMine] = useState(false)
  const [at, setAt] = useState(-1)
  useEffect(() => {
    if (!on) return
    const ctx = audioContext()
    const out = ctx.createGain()
    out.connect(ctx.destination)
    const r = savedRange() ?? USUAL
    const first = r.low + 2
    const rounds = Math.max(3, Math.min(9, r.high - 7 - first + 1))
    const long = (PATTERN.length + 1) * BEAT
    const begin = ctx.currentTime + 0.3
    for (let k = 0; k < rounds; k++) PATTERN.forEach((n, i) => tone(first + k + n, begin + k * 2 * long + i * BEAT, BEAT * 0.95, out))
    const timer = setInterval(() => {
      const t = ctx.currentTime - begin
      const half = Math.floor(t / long)
      if (half >= rounds * 2) { setOn(false); onBusy(false); return }
      setRound(Math.max(0, Math.floor(half / 2)))
      setMine(half % 2 === 1)
      setAt(Math.floor((t - half * long) / BEAT))
    }, 60)
    return () => { clearInterval(timer); out.disconnect() }
  }, [on, onBusy])
  const toggle = () => { setRound(0); setMine(false); setAt(-1); onBusy(!on); setOn(!on) }
  return (
    <div className="game">
      <p>שומעים סולם קצר, וחוזרים אחריו. בכל סיבוב עולים בחצי טון. שרים ברכות, בלי מאמץ.</p>
      {on && (
        <>
          <div className="game-note" role="status">{mine ? SYLLABLES[round % SYLLABLES.length] : <Music />}</div>
          <div className="game-steps" dir="ltr">{PATTERN.map((n, i) => <i key={i} className={i === at ? 'on' : ''} style={{ height: 14 + n * 6 }} />)}</div>
          <p><b>{mine ? 'עכשיו שרים' : 'מקשיבים'}</b></p>
        </>
      )}
      <button className={on ? 'secondary' : 'primary'} onClick={toggle}>{on ? <><Square />עצירה</> : <><Play />התחלת חימום</>}</button>
    </div>
  )
}

const TARGET_MS = 700

/** A note is played; singing it steadily (in any octave) wins a point. */
function HitTheNote({ onBusy }: { onBusy: (busy: boolean) => void }) {
  const [on, setOn] = useState(false)
  const [target, setTarget] = useState(60)
  const [off, setOff] = useState<number | null>(null) // semitones from the target
  const [score, setScore] = useState(0)
  const [good, setGood] = useState(0)
  const since = useRef(0)
  const deafUntil = useRef(0) // the tone itself must not count as singing

  const play = (note: number) => {
    const ctx = audioContext()
    deafUntil.current = tone(note, ctx.currentTime + 0.05, 1.1, ctx.destination) + 0.25
    since.current = 0
    setGood(0)
    setOff(null)
  }
  const next = () => {
    const r = savedRange() ?? USUAL
    let note = target
    while (note === target) note = r.low + 1 + Math.floor(Math.random() * Math.max(4, r.high - r.low - 2))
    setTarget(note)
    play(note)
  }
  const stop = () => { setOn(false); onBusy(false); setOff(null) }
  useSungNote(on, (note) => {
    if (audioContext().currentTime < deafUntil.current) return
    if (note === null) { since.current = 0; setGood(0); return setOff(null) }
    const d = ((note - target + 6) % 12 + 12) % 12 - 6
    setOff(d)
    if (Math.abs(d) > 0.45) { since.current = 0; return setGood(0) }
    since.current ||= Date.now()
    const held = Date.now() - since.current
    setGood(Math.min(1, held / TARGET_MS))
    if (held >= TARGET_MS) { setScore((s) => s + 1); next() }
  }, stop)
  return (
    <div className="game">
      <p>שומעים צליל, ושרים אותו. מחזיקים אותו יציב רגע, וזוכים בנקודה. כדאי עם אוזניות.</p>
      {on && (
        <>
          <div className="game-score" role="status">נקודות: <b>{score}</b></div>
          <div className="game-meter" dir="ltr">
            <span className="game-goal" />
            {off !== null && <i className={Math.abs(off) <= 0.45 ? 'good' : ''} style={{ left: `${50 + Math.max(-3, Math.min(3, off)) * 16}%` }} />}
          </div>
          <div className="progress"><span style={{ width: `${good * 100}%` }} /></div>
          <p><b>{off === null ? 'שירו את הצליל' : Math.abs(off) <= 0.45 ? 'בול! מחזיקים…' : off < 0 ? 'קצת יותר גבוה' : 'קצת יותר נמוך'}</b></p>
        </>
      )}
      <div className="range-actions">
        {on
          ? <><button className="secondary" onClick={() => play(target)}><Play />לשמוע שוב</button><button className="ghost" onClick={next}>צליל אחר</button><button className="ghost" onClick={stop}><Square />סיום</button></>
          : <button className="primary" onClick={() => { setScore(0); setOn(true); onBusy(true); next() }}><Play />{score ? `משחק חדש (השגת ${score})` : 'התחלת משחק'}</button>}
      </div>
    </div>
  )
}

const TABS: { key: string; name: string; icon: ReactNode }[] = [
  { key: 'range', name: 'הסולם שלי', icon: <Mic /> },
  { key: 'warm', name: 'חימום קול', icon: <Activity /> },
  { key: 'hit', name: 'לפגוע בצליל', icon: <Target /> },
]

/** Something useful to do while the server works. `onBusy`: in the middle of an activity, so do not leave the page. */
export function WaitingRoom({ onBusy }: { onBusy: (busy: boolean) => void }) {
  const [tab, setTab] = useState('range')
  const choose = (key: string) => { onBusy(false); setTab(key) }
  return (
    <section className="panel waiting">
      <h2>בינתיים, מתכוננים לשיר</h2>
      <div className="segmented">
        {TABS.map((t) => <button key={t.key} className={tab === t.key ? 'on' : ''} aria-pressed={tab === t.key} onClick={() => choose(t.key)}>{t.icon}{t.name}</button>)}
      </div>
      {tab === 'range' && <RangeTest onBusy={onBusy} />}
      {tab === 'warm' && <WarmUp onBusy={onBusy} />}
      {tab === 'hit' && <HitTheNote onBusy={onBusy} />}
    </section>
  )
}
