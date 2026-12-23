import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, Headphones, Layers, Mic, Pause, Play, RotateCcw, Square, Timer, Volume2 } from 'lucide-react'
import { api, fetchBytes, notify, upload, type Analysis, type Asset, type ProjectDetail, type Section, type VocalEntry } from '../api'
import { audioContext, decode, encodeWav, listMicrophones, Microphone, MultiPlayer, peaks, toDb, type Level } from '../audio/engine'
import { Header, LevelMeter, Slider, Spinner, Stepper, Waveform } from '../components'
import { entryDescription, formatPrecise, formatTime, sectionLabels } from '../format'

type Phase = 'setup' | 'check-silence' | 'check-sing' | 'ready' | 'countdown' | 'recording' | 'review' | 'saving' | 'done'
type RoomCheck = { noiseDb: number; peakDb: number; singDb: number }

function roomVerdict(c: RoomCheck): { noise: [string, string]; level: [string, string] } {
  const noise: [string, string] =
    c.noiseDb < -60 ? ['great', 'החדר שקט מאוד. מצוין!'] :
    c.noiseDb < -50 ? ['good', 'החדר שקט. מתאים להקלטה.'] :
    c.noiseDb < -42 ? ['warn', 'יש רעש רקע. כדאי לכבות מאוורר או מזגן ולסגור חלון.'] :
    ['bad', 'החדר רועש. מומלץ לעבור לחדר שקט יותר, עם שטיחים ווילונות.']
  const level: [string, string] =
    c.peakDb > -1 ? ['bad', 'הקול חזק מדי ונשמע צרום. התרחקו מעט מהמיקרופון.'] :
    c.singDb < -40 ? ['bad', 'כמעט לא שומעים אתכם. התקרבו למיקרופון.'] :
    c.singDb < -32 ? ['warn', 'הקול קצת חלש. התקרבו מעט, לכ־15 ס"מ.'] :
    ['good', 'עוצמת השירה מצוינת.']
  return { noise, level }
}

function chordAt(a: Analysis | null, t: number): [string, string] {
  if (!a) return ['', '']
  const i = a.chords.findIndex((c) => c.start <= t && t < c.end)
  const name = (k: number) => (a.chords[k] && a.chords[k].name !== 'N' ? a.chords[k].name : '')
  return i < 0 ? ['', ''] : [name(i), name(i + 1)]
}

/** What the singer should do right now, from the detected vocal sections. */
function cueAt(entry: VocalEntry | null | undefined, t: number): [string, string] | null {
  if (!entry?.sections.length) return null
  for (const s of entry.sections) {
    if (t >= s.end) continue
    const wait = s.start - t
    if (wait > 4) return ['wait', `נגינה · שרים בעוד ${Math.ceil(wait)} שניות`]
    if (wait > 0) return ['soon', `מתכוננים… שירו בעוד ${Math.ceil(wait)}`]
    if (wait > -1.2) return ['now', 'עכשיו! שרים']
    return ['sing', 'שרים']
  }
  return ['wait', 'סיום מוזיקלי']
}

/** From this moment one verse and one chorus are recorded: the rest can be completed automatically. */
function enoughAt(parts: Section[] | undefined): number | null {
  if (!parts) return null
  const firstVerse = parts.find((p) => p.kind === 'verse')
  const firstChorus = parts.find((p) => p.kind === 'chorus')
  if (!firstVerse || !firstChorus) return null
  const more = parts.filter((p) => p.kind === 'verse' || p.kind === 'chorus').length > 2
  return more ? Math.max(firstVerse.end, firstChorus.end) : null
}

export default function Record({ friend = false }: { friend?: boolean }) {
  const { id } = useParams()
  const nav = useNavigate()
  const base = friend ? `/join/${id}` : `/projects/${id}` // friends have no account: the invite address is open to them
  const [project, setProject] = useState<ProjectDetail | null>(null)
  const [backing, setBacking] = useState<AudioBuffer | null>(null)
  const [wave, setWave] = useState<Float32Array | null>(null)
  const [phase, setPhase] = useState<Phase>('setup')
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([])
  const [device, setDevice] = useState('')
  const [level, setLevel] = useState<Level>({ peak: 0, rms: 0 })
  const [check, setCheck] = useState<RoomCheck | null>(null)
  const [countdown, setCountdown] = useState(0)
  const [time, setTime] = useState(0)
  const [guide, setGuide] = useState<[string, string]>(['idle', 'ממתין לשירה'])
  const [monitorVol, setMonitorVol] = useState(0.8)
  const [guideBuffer, setGuideBuffer] = useState<AudioBuffer | null>(null)
  const [guideVol, setGuideVol] = useState(0)
  const [singer, setSinger] = useState('')
  const [take, setTake] = useState<{ samples: Float32Array; rate: number; hintMs: number; warnings: string[] } | null>(null)
  const [reviewPlaying, setReviewPlaying] = useState(false)

  const mic = useRef<Microphone | null>(null)
  const backingSource = useRef<AudioBufferSourceNode | null>(null)
  const backingGain = useRef<GainNode | null>(null)
  const guideSource = useRef<AudioBufferSourceNode | null>(null)
  const guideGain = useRef<GainNode | null>(null)
  const startAt = useRef(0)
  const levels = useRef<Level[]>([])
  const hot = useRef(0)
  const reviewPlayer = useRef<MultiPlayer | null>(null)

  // Load project, backing (decoded in memory) and wait for the key/chord analysis.
  useEffect(() => {
    let alive = true
    let timer: ReturnType<typeof setTimeout>
    const load = async () => {
      try {
        const p = await api<ProjectDetail>(base)
        if (!alive) return
        setProject(p)
        if (!p.analysis) timer = setTimeout(load, 1500)
        return p
      } catch (e) {
        notify((e as Error).message, 'error')
      }
    }
    void load().then(async (p) => {
      const asset = p?.assets.find((a: Asset) => a.kind === 'backing')
      if (!asset) return
      const buffer = await decode(await fetchBytes(asset.data_url))
      if (!alive) return
      setBacking(buffer)
      setWave(peaks(buffer, 800))
      const guideAsset = p?.assets.find((a: Asset) => a.kind === 'guide')
      if (guideAsset) {
        const g = await decode(await fetchBytes(guideAsset.data_url))
        if (alive) setGuideBuffer(g)
      }
    }).catch(() => notify('טעינת הפלייבק נכשלה', 'error'))
    return () => { alive = false; clearTimeout(timer) }
  }, [base])

  useEffect(() => () => {
    backingSource.current?.stop()
    guideSource.current?.stop()
    mic.current?.close()
    reviewPlayer.current?.dispose()
  }, [])

  const phaseRef = useRef<Phase>('setup')
  useEffect(() => { phaseRef.current = phase }, [phase])

  const onLevel = useCallback((l: Level) => {
    levels.current.push(l)
    if (levels.current.length > 4000) levels.current.splice(0, 2000)
    setLevel(l)
    if (phaseRef.current !== 'recording') return
    // Live guidance while singing.
    const db = toDb(l.rms)
    if (l.peak > 0.97) hot.current = Date.now()
    if (Date.now() - hot.current < 2000) setGuide(['bad', 'חזק מדי! התרחקו מעט מהמיקרופון'])
    else if (db > -32) setGuide(['good', 'מצוין, ממשיכים כך'])
    else if (db > -42) setGuide(['warn', 'קצת חלש. אפשר להתקרב למיקרופון'])
    else setGuide(['idle', 'ממתין לשירה'])
  }, [])

  const connect = async (deviceId = device) => {
    try {
      mic.current?.close()
      mic.current = await Microphone.open(deviceId || undefined)
      mic.current.onLevel = onLevel
      setDevices(await listMicrophones())
      return true
    } catch {
      notify('אין גישה למיקרופון. יש לאשר גישה בדפדפן ולוודא שמיקרופון מחובר.', 'error')
      return false
    }
  }

  const measure = (ms: number) => new Promise<Level[]>((resolve) => {
    levels.current = []
    setTimeout(() => resolve([...levels.current]), ms)
  })

  const roomCheck = async () => {
    if (!mic.current && !(await connect())) return
    setPhase('check-silence')
    const silent = await measure(4000)
    setPhase('check-sing')
    const sung = await measure(5000)
    const rms = (ls: Level[]) => ls.map((l) => l.rms).sort((a, b) => a - b)
    const s = rms(silent)
    const g = rms(sung)
    setCheck({
      noiseDb: toDb(s[Math.floor(s.length * 0.5)] ?? 0),
      singDb: toDb(g[Math.floor(g.length * 0.9)] ?? 0),
      peakDb: toDb(Math.max(0, ...sung.map((l) => l.peak))),
    })
    setPhase('ready')
  }

  const stopRecording = useCallback(async () => {
    const m = mic.current
    if (!m) return
    backingSource.current?.stop()
    backingSource.current = null
    guideSource.current?.stop()
    guideSource.current = null
    const samples = await m.stop()
    const rate = audioContext().sampleRate
    const ctx = audioContext()
    const latency = (ctx.outputLatency || 0) + (ctx.baseLatency || 0) + m.inputLatency
    const hintMs = (startAt.current - m.startTime + latency) * 1000
    let clipped = 0
    let max = 0
    for (let i = 0; i < samples.length; i++) {
      const a = Math.abs(samples[i])
      if (a > 0.985) clipped++
      if (a > max) max = a
    }
    const warnings: string[] = []
    if (clipped / samples.length > 0.005) warnings.push('חלקים מההקלטה חזקים מדי ועלולים להישמע צרומים.')
    if (toDb(max) < -30) warnings.push('ההקלטה שקטה מאוד. ייתכן שהמיקרופון רחוק או שנבחר מיקרופון לא נכון.')
    setTake({ samples, rate, hintMs, warnings })
    setPhase('review')
  }, [])

  const record = async () => {
    if (!backing) return
    if (!mic.current && !(await connect())) return
    reviewPlayer.current?.dispose()
    setTake(null)
    setPhase('countdown')
    for (let n = 3; n > 0; n--) {
      setCountdown(n)
      await new Promise((r) => setTimeout(r, 800))
    }
    const ctx = audioContext()
    await mic.current!.start()
    const src = ctx.createBufferSource()
    src.buffer = backing
    const gain = ctx.createGain()
    gain.gain.value = monitorVol
    src.connect(gain).connect(ctx.destination)
    const when = ctx.currentTime + 0.15
    src.start(when)
    if (guideBuffer) {
      // Optional guide vocal (the original singer, quietly) - headphones only.
      const gsrc = ctx.createBufferSource()
      gsrc.buffer = guideBuffer
      const ggain = ctx.createGain()
      ggain.gain.value = guideVol
      gsrc.connect(ggain).connect(ctx.destination)
      gsrc.start(when)
      guideSource.current = gsrc
      guideGain.current = ggain
    }
    startAt.current = when
    backingSource.current = src
    backingGain.current = gain
    src.onended = () => { if (backingSource.current === src) void stopRecording() }
    hot.current = 0
    setPhase('recording')
  }

  // Live clock + guidance during recording.
  useEffect(() => {
    if (phase !== 'recording') return
    const ctx = audioContext()
    const t = setInterval(() => {
      setTime(Math.max(0, ctx.currentTime - startAt.current))
    }, 100)
    return () => clearInterval(t)
  }, [phase])

  useEffect(() => { if (backingGain.current) backingGain.current.gain.value = monitorVol }, [monitorVol])
  useEffect(() => { if (guideGain.current) guideGain.current.gain.value = guideVol }, [guideVol])

  const toggleReview = () => {
    if (!take || !backing) return
    if (!reviewPlayer.current) {
      const ctx = audioContext()
      const skip = Math.max(0, Math.round((take.hintMs / 1000) * take.rate))
      const length = Math.max(1, take.samples.length - skip)
      const buf = ctx.createBuffer(1, length, take.rate)
      buf.copyToChannel(new Float32Array(take.samples.subarray(skip, skip + length)), 0)
      reviewPlayer.current = new MultiPlayer([backing, buf], [0.6, 1])
      reviewPlayer.current.onEnded = () => setReviewPlaying(false)
    }
    const p = reviewPlayer.current
    if (p.playing) { p.pause(); setReviewPlaying(false) } else { p.play(); setReviewPlaying(true) }
  }

  const save = async () => {
    if (!take) return
    if (friend && !singer.trim()) return notify('יש לכתוב את השם שלך', 'error')
    reviewPlayer.current?.pause()
    setReviewPlaying(false)
    setPhase('saving')
    try {
      const form = new FormData()
      form.append('file', encodeWav(take.samples, take.rate), 'take.wav')
      form.append('hint_ms', String(take.hintMs))
      form.append('singer', friend ? singer.trim() : '')
      form.append('lead', String(!friend))
      form.append('replace', 'true')
      await upload<Asset>(`${base}/recordings`, form)
      mic.current?.close()
      mic.current = null
      if (friend) setPhase('done')
      else nav(`/project/${id}/process`)
    } catch (e) {
      notify((e as Error).message || 'שמירת ההקלטה נכשלה', 'error')
      setPhase('review')
    }
  }

  const retake = () => {
    reviewPlayer.current?.dispose()
    reviewPlayer.current = null
    setReviewPlaying(false)
    setTake(null)
    setPhase('ready')
  }

  const [chord, next] = chordAt(project?.analysis ?? null, time)
  const entry = project?.analysis?.vocal_entry
  const cue = cueAt(entry, time)
  const parts = project?.analysis?.structure
  const partLabels = parts ? sectionLabels(parts) : []
  const partNow = parts?.findIndex((p) => p.start <= time && time < p.end) ?? -1
  const canStopAt = friend ? null : enoughAt(parts)
  const verdict = check ? roomVerdict(check) : null
  const duration = backing?.duration ?? 0

  if (phase === 'done') {
    return (
      <div className="narrow center-card">
        <Mic className="big-icon" />
        <h1>תודה, {singer}!</h1>
        <p>ההקלטה שלך נשמרה. מי שהזמין אותך יוכל עכשיו לאחד את הקולות לשיר אחד.</p>
      </div>
    )
  }

  return (
    <>
      <Header eyebrow={friend ? 'הזמנה להקלטה משותפת' : 'הקלטה מודרכת'} title={project ? project.name : 'טוען…'} />
      {!friend && <Stepper current={1} />}

      <div className="record-layout">
        <section className="record-card">
          <div className="record-top">
            <div className="song-facts">
              {project?.analysis ? (
                <>
                  <span>סולם <b dir="ltr">{project.analysis.key.name}</b></span>
                  {project.analysis.tempo.bpm && <span>קצב <b>{Math.round(project.analysis.tempo.bpm)}</b></span>}
                </>
              ) : <span><Spinner /> מזהים סולם ואקורדים…</span>}
            </div>
            <time dir="ltr">{formatTime(time)} / {formatTime(duration)}</time>
          </div>

          <Waveform data={wave} position={phase === 'recording' ? time : 0} duration={duration} chords={project?.analysis?.chords} sections={entry?.sections} parts={parts} height={90} />

          {entry && phase !== 'recording' && phase !== 'countdown' && (
            <div className="entry-card compact">
              <Timer />
              <div>
                <p>מתחילים לשיר בשנייה <b className="entry-time" dir="ltr">{formatPrecise(entry.start)}</b></p>
                <p>{entryDescription(entry.beats_before)}. בזמן ההקלטה תופיע ספירה לאחור לפני כל כניסה.</p>
              </div>
            </div>
          )}

          {canStopAt !== null && phase !== 'recording' && phase !== 'countdown' && (
            <div className="entry-card compact structure-hint">
              <Layers />
              <div>
                <p><b>מספיק להקליט בית אחד ופזמון אחד.</b> שאר הבתים והפזמונים יושלמו אוטומטית במקומות שלהם בשיר.</p>
                <p><Link to={`/project/${id}/arrange`}>קיצור, הארכה או תיקון של חלקי השיר</Link></p>
              </div>
            </div>
          )}

          {phase === 'recording' && cue && <div className={`cue cue-${cue[0]}`}>{cue[1]}</div>}
          {phase === 'recording' && canStopAt !== null && time >= canStopAt && (
            <div className="pill pill-good">הקלטת בית ופזמון. אפשר לעצור כאן, והשאר יושלם אוטומטית. אפשר גם להמשיך לשיר עד הסוף.</div>
          )}

          {phase === 'recording' && (
            <div className="live-row">
              {partNow >= 0 && <div className={`chord-now part-now part-${parts![partNow].kind}`}><small>חלק</small><b>{partLabels[partNow]}</b></div>}
              <div className="chord-now"><small>אקורד</small><b dir="ltr">{chord || '—'}</b>{next && <em dir="ltr">← {next}</em>}</div>
              <div className={`guide guide-${guide[0]}`}>{guide[1]}</div>
            </div>
          )}

          {phase === 'countdown' && <div className="countdown">{countdown}</div>}

          <LevelMeter peak={level.peak} rms={level.rms} />

          {(phase === 'check-silence' || phase === 'check-sing') && (
            <div className="room-check-live">
              <Spinner />
              {phase === 'check-silence' ? 'בדיקת חדר: שקט בבקשה… מודדים את רעש הרקע' : 'עכשיו שירו משפט חזק מהשיר, כמו בהקלטה'}
            </div>
          )}

          {verdict && phase !== 'recording' && phase !== 'countdown' && (
            <div className="room-result">
              <div className={`pill pill-${verdict.noise[0]}`}>{verdict.noise[1]}</div>
              <div className={`pill pill-${verdict.level[0]}`}>{verdict.level[1]}</div>
            </div>
          )}

          {phase === 'review' && take && (
            <div className="review">
              {take.warnings.map((w) => <div key={w} className="pill pill-warn">{w}</div>)}
              <div className="review-actions">
                <button className="round" onClick={toggleReview} aria-label="השמעה">{reviewPlaying ? <Pause /> : <Play />}</button>
                <span>האזנה לטייק עם הפלייבק</span>
              </div>
              {friend && (
                <input value={singer} onChange={(e) => setSinger(e.target.value)} placeholder="השם שלך" maxLength={60} />
              )}
            </div>
          )}

          <div className="record-controls">
            {phase === 'setup' && (
              <>
                <button className="secondary" onClick={roomCheck}><Mic />בדיקת חדר (9 שניות)</button>
                <button className="record-start" onClick={record} disabled={!backing}><span />התחלת הקלטה</button>
              </>
            )}
            {phase === 'ready' && (
              <>
                <button className="secondary" onClick={roomCheck}><RotateCcw />בדיקה חוזרת</button>
                <button className="record-start" onClick={record} disabled={!backing}><span />התחלת הקלטה</button>
              </>
            )}
            {phase === 'recording' && <button className="stop" onClick={stopRecording}><Square />סיום הקלטה</button>}
            {phase === 'review' && (
              <>
                <button className="secondary" onClick={retake}><RotateCcw />הקלטה מחדש</button>
                <button className="primary" onClick={save}>{friend ? 'שליחת ההקלטה' : 'שמירה ועיבוד'}<ArrowLeft /></button>
              </>
            )}
            {phase === 'saving' && <button className="primary" disabled><Spinner />שומרים…</button>}
          </div>
        </section>

        <aside className="tips">
          <h3><Headphones />לפני שמתחילים</h3>
          <ul>
            <li><b>אוזניות:</b> הקליטו עם אוזניות, כדי שהפלייבק לא ייכנס למיקרופון.</li>
            <li><b>מרחק:</b> כ־15 עד 20 ס"מ מהמיקרופון, מול הפה.</li>
            <li><b>חדר:</b> חדר קטן עם שטיחים, וילונות או ארון בגדים פתוח מפחית הד.</li>
            <li><b>שקט:</b> כבו מאוורר, מזגן ומכשירים רועשים.</li>
          </ul>
          <label className="field-label">מיקרופון</label>
          <select value={device} onChange={(e) => { setDevice(e.target.value); if (mic.current) void connect(e.target.value) }}>
            <option value="">ברירת המחדל של המחשב</option>
            {devices.map((d, i) => <option key={d.deviceId} value={d.deviceId}>{d.label || `מיקרופון ${i + 1}`}</option>)}
          </select>
          <Slider label="עוצמת הפלייבק באוזניות" value={monitorVol} onChange={setMonitorVol} min={0} max={1} />
          {guideBuffer && (
            <>
              <Slider label="קול מנחה (הזמר המקורי)" value={guideVol} onChange={setGuideVol} min={0} max={0.8}
                format={(v) => (v === 0 ? 'כבוי' : `${Math.round((v / 0.8) * 100)}%`)} />
              <p className="hint">רק עם אוזניות, אחרת הקול המקורי ייכנס להקלטה.</p>
            </>
          )}
          <p className="hint"><Volume2 /> בזמן ההקלטה מופיעים האקורד הנוכחי והבא, והנחיה לגבי עוצמת השירה.</p>
        </aside>
      </div>
    </>
  )
}
