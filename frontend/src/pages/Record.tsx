import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, Headphones, Layers, Mic, Minus, Pause, Play, Plus, RotateCcw, Save, Square, Timer, Volume2, X } from 'lucide-react'
import { api, fetchBytes, notify, upload, type Analysis, type Asset, type ProjectDetail, type Section, type Track, type TrackRole, type VocalEntry } from '../api'
import { audioContext, cutRange, decode, encodeWav, joinTakes, listMicrophones, Microphone, peaks, SongPlayer, toDb, type Layer, type Level, type Segment } from '../audio/engine'
import { Header, LevelMeter, PartsLane, Slider, Spinner, Stepper, TimeField, Waveform } from '../components'
import { entryDescription, formatPrecise, formatTime, ROLE_LABEL, sectionLabels } from '../format'
import { TrackRow, useTracks } from '../tracks'

type Phase = 'setup' | 'check-silence' | 'check-sing' | 'ready' | 'countdown' | 'recording' | 'review' | 'saving' | 'done'
type Range = { start: number; end: number }
type Take = Range & { samples: Float32Array; rate: number; hintMs: number; playFrom: number; warnings: string[]; segment: Segment }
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

/** Music heard before the recorded part begins, so the singer can come in on time. */
const LEAD_IN = 4
/** Recording goes on for a moment after the end: the voice reaches the computer with a delay. */
const TAIL_MS = 400
const MIN_RANGE = 0.5
/** Time between remarks while singing: long enough to read one without losing the song. */
const GUIDE_MS = 4000
/** A friend has one channel, kept only on their own page. */
const FRIEND_TRACK: Track = { id: 'me', name: '', role: 'lead', volume: 1, pan: 0, muted: false, tune: true, guest: true, voice: 'natural' }

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

function takeRange(a: Asset): Range {
  const m = a.meta ?? {}
  return { start: m.start ?? 0, end: m.end ?? (m.play_from ?? 0) + (a.duration_seconds ?? 0) - (m.hint_ms ?? 0) / 1000 }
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
  const [take, setTake] = useState<Take | null>(null)
  const [playing, setPlaying] = useState(false)
  const [tracks, setTracks] = useState<Track[]>(friend ? [FRIEND_TRACK] : [])
  const [selectedId, setSelectedId] = useState('')
  const [takes, setTakes] = useState<Record<string, AudioBuffer>>({}) // decoded recordings, by asset id
  const [ownSegments, setOwnSegments] = useState<Segment[]>([]) // what a friend already sent from this page
  const [lastEnd, setLastEnd] = useState<number | null>(null) // where the last saved recording stopped
  const [chosenRange, setRange] = useState<Range | null>(null)
  const { update: updateTrack, add: addTrack, remove: removeTrack } = useTracks(id, setTracks)

  const mic = useRef<Microphone | null>(null)
  const player = useRef<SongPlayer | null>(null)
  const startAt = useRef(0)
  const playFrom = useRef(0)
  const alive = useRef(true)
  const stopping = useRef(false)
  const loading = useRef(new Set<string>())
  const waveBox = useRef<HTMLDivElement>(null)
  const levels = useRef<Level[]>([])
  const heard = useRef({ since: 0, peak: 0, rms: 0 })

  const duration = backing?.duration ?? 0
  const busy = phase !== 'setup' && phase !== 'ready' // recording, checking or reviewing: the choices are locked
  const range = chosenRange ?? { start: 0, end: duration }
  const selected = tracks.find((t) => t.id === selectedId) ?? tracks[0]
  const recordings = useMemo(() => project?.assets.filter((a) => a.kind === 'recording') ?? [], [project])

  // Load project, backing (decoded in memory) and wait for the key/chord analysis.
  useEffect(() => {
    let here = true
    let timer: ReturnType<typeof setTimeout>
    const load = async () => {
      try {
        const p = await api<ProjectDetail>(base)
        if (!here) return
        setProject(p)
        if (!friend) setTracks((now) => (now.length ? now : p.tracks))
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
      if (!here) return
      setBacking(buffer)
      setWave(peaks(buffer, 800))
      const guideAsset = p?.assets.find((a: Asset) => a.kind === 'guide')
      if (guideAsset) {
        const g = await decode(await fetchBytes(guideAsset.data_url))
        if (here) setGuideBuffer(g)
      }
    }).catch(() => notify('טעינת הפלייבק נכשלה', 'error'))
    return () => { here = false; clearTimeout(timer) }
  }, [base, friend])

  // Decode the recordings that are not in memory yet.
  useEffect(() => {
    for (const a of recordings) {
      if (loading.current.has(a.id)) continue
      loading.current.add(a.id)
      fetchBytes(a.data_url).then(decode)
        .then((buffer) => setTakes((all) => ({ ...all, [a.id]: buffer })))
        .catch(() => { loading.current.delete(a.id); notify('טעינת אחת ההקלטות נכשלה', 'error') })
    }
  }, [recordings])

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      player.current?.stop()
      mic.current?.close()
      mic.current = null
    }
  }, [])

  const phaseRef = useRef<Phase>('setup')
  useEffect(() => { phaseRef.current = phase }, [phase])

  const onLevel = useCallback((l: Level) => {
    levels.current.push(l)
    if (levels.current.length > 4000) levels.current.splice(0, 2000)
    setLevel(l)
    if (phaseRef.current !== 'recording') return
    // Live guidance while singing: one calm remark every few seconds, about all that was heard since the last one.
    const w = heard.current
    w.peak = Math.max(w.peak, l.peak)
    w.rms = Math.max(w.rms, l.rms)
    if (Date.now() - w.since < GUIDE_MS) return
    const db = toDb(w.rms)
    if (w.peak > 0.97) setGuide(['bad', 'חזק מדי! התרחקו מעט מהמיקרופון'])
    else if (db > -32) setGuide(['good', 'מצוין, ממשיכים כך'])
    else if (db > -42) setGuide(['warn', 'קצת חלש. אפשר להתקרב למיקרופון'])
    else setGuide(['idle', 'ממתין לשירה'])
    heard.current = { since: Date.now(), peak: 0, rms: 0 }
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

  // ---------- playback ----------

  const segmentsOf = (track: Track): Segment[] => friend ? joinTakes(ownSegments) : joinTakes(recordings.flatMap((a) => {
    const buffer = takes[a.id]
    if (a.meta?.track !== track.id || !buffer) return []
    const { start, end } = takeRange(a)
    return [{ buffer, start, end, offset: (a.meta.hint_ms ?? 0) / 1000 + start - (a.meta.play_from ?? 0) }]
  }))

  /** Everything that is heard. `replace`: this part of the selected channel is about to be sung again, or was just sung. */
  const layers = (replace?: Range, fresh?: Segment): Layer[] => [
    { id: 'backing', level: monitorVol, segments: [{ buffer: backing!, start: 0, end: duration, offset: 0 }] },
    ...(guideBuffer ? [{ id: 'guide', level: guideVol, segments: [{ buffer: guideBuffer, start: 0, end: duration, offset: 0 }] }] : []),
    ...tracks.map((t) => {
      const old = segmentsOf(t)
      const segments = replace && t.id === selected?.id ? [...cutRange(old, replace.start, replace.end), ...(fresh ? [fresh] : [])] : old
      return { id: t.id, level: t.muted ? 0 : t.volume, pan: t.pan, segments }
    }),
  ]

  const songPlayer = () => (player.current ??= new SongPlayer())

  const stopPreview = () => {
    player.current?.stop()
    setPlaying(false)
  }

  const togglePreview = () => {
    if (!backing) return
    if (playing) {
      setTime(player.current!.position)
      return stopPreview()
    }
    const p = songPlayer()
    const from = take ? Math.max(0, take.start - 2) : time >= duration - 0.1 ? 0 : time
    p.onEnded = () => { setPlaying(false); setTime(take ? take.start : 0) }
    p.play(take ? layers(take, take.segment) : layers(), from, take ? Math.min(duration, take.end + 1) : duration)
    setPlaying(true)
  }

  const seek = (t: number) => {
    if (busy || take) return
    const at = Math.max(0, Math.min(duration, t))
    setTime(at)
    if (playing) player.current!.play(layers(), at, duration)
  }

  // ---------- choosing what to record ----------

  const setEdge = (edge: 'start' | 'end', t: number) => setRange((r) => {
    const now = r ?? { start: 0, end: duration }
    return edge === 'start'
      ? { ...now, start: Math.max(0, Math.min(t, now.end - MIN_RANGE)) }
      : { ...now, end: Math.min(duration, Math.max(t, now.start + MIN_RANGE)) }
  })

  const pickRange = (r: Range) => {
    if (busy || take) return
    setRange({ start: Math.max(0, r.start), end: Math.min(duration, r.end) })
    seek(r.start)
  }

  const dragEdge = (edge: 'start' | 'end') => (e: React.PointerEvent) => {
    if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
    const box = waveBox.current!.getBoundingClientRect()
    setEdge(edge, ((e.clientX - box.left) / box.width) * duration)
  }

  const edgeKeys = (edge: 'start' | 'end') => (e: React.KeyboardEvent) => {
    const step = e.key === 'ArrowRight' ? 0.1 : e.key === 'ArrowLeft' ? -0.1 : 0
    if (!step) return
    e.preventDefault()
    setEdge(edge, range[edge] + step)
  }

  const openTrack = async (role: TrackRole) => {
    const track = await addTrack(role)
    if (track) setSelectedId(track.id)
  }

  const takesOf = (t: Track) => recordings.filter((a) => a.meta?.track === t.id)

  const closeTrack = async (t: Track) => {
    if (await removeTrack(t, takesOf(t).length)) setProject((p) => p && { ...p, assets: p.assets.filter((a) => a.meta?.track !== t.id) })
  }

  const removeTake = async (a: Asset) => {
    if (!confirm('למחוק את ההקלטה הזו?')) return
    stopPreview()
    try {
      await api(`/assets/${a.id}`, { method: 'DELETE' })
      setProject((p) => p && { ...p, assets: p.assets.filter((x) => x.id !== a.id) })
    } catch (e) {
      notify((e as Error).message, 'error')
    }
  }

  const roomCheck = async () => {
    if (!mic.current && !(await connect())) return
    stopPreview()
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

  const stopRecording = async () => {
    const m = mic.current
    const p = player.current
    if (!m || !p || stopping.current) return
    stopping.current = true
    const until = p.position
    p.stop()
    await sleep(TAIL_MS)
    if (!alive.current) return
    const samples = await m.stop()
    const ctx = audioContext()
    const rate = ctx.sampleRate
    const end = Math.min(range.end, until)
    setTime(range.start)
    if (end - range.start < MIN_RANGE) {
      setPhase('ready')
      return notify('ההקלטה נעצרה לפני שהתחיל הקטע שנבחר', 'error')
    }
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
    const buffer = ctx.createBuffer(1, Math.max(1, samples.length), rate)
    buffer.copyToChannel(new Float32Array(samples), 0)
    const segment = { buffer, start: range.start, end, offset: hintMs / 1000 + range.start - playFrom.current }
    setTake({ start: range.start, end, samples, rate, hintMs, playFrom: playFrom.current, warnings, segment })
    setPhase('review')
  }

  const record = async () => {
    if (!backing || !selected) return
    stopPreview()
    if (!mic.current && !(await connect())) return
    setTake(null)
    const from = Math.max(0, range.start - LEAD_IN)
    setCountdown(3)
    setPhase('countdown')
    // The microphone opens before the music: the quiet moment is what the noise reduction learns from.
    await mic.current!.start()
    for (let n = range.start - from < 2 ? 3 : 1; n > 0; n--) {
      setCountdown(n)
      await sleep(800)
      if (!alive.current) return
    }
    const p = songPlayer()
    p.onEnded = () => void stopRecording()
    playFrom.current = from
    startAt.current = p.play(layers(range), from, range.end, 0.15)
    stopping.current = false
    heard.current = { since: Date.now(), peak: 0, rms: 0 }
    setGuide(['idle', 'ממתין לשירה'])
    setTime(from)
    setPhase('recording')
  }

  // Live clock.
  useEffect(() => {
    if (phase !== 'recording' && !playing) return
    const t = setInterval(() => { if (player.current?.playing) setTime(player.current.position) }, 100)
    return () => clearInterval(t)
  }, [phase, playing])

  useEffect(() => { player.current?.setLevel('backing', monitorVol) }, [monitorVol])
  useEffect(() => { player.current?.setLevel('guide', guideVol) }, [guideVol])
  useEffect(() => { for (const t of tracks) player.current?.setLevel(t.id, t.muted ? 0 : t.volume, t.pan) }, [tracks])

  const save = async () => {
    if (!take) return
    if (friend && !singer.trim()) return notify('יש לכתוב את השם שלך', 'error')
    stopPreview()
    setPhase('saving')
    try {
      const form = new FormData()
      form.append('file', encodeWav(take.samples, take.rate), 'take.wav')
      form.append('hint_ms', String(take.hintMs))
      form.append('play_from', String(take.playFrom))
      form.append('start', String(take.start))
      form.append('end', String(take.end))
      form.append(friend ? 'singer' : 'track', friend ? singer.trim() : selected!.id)
      const asset = await upload<Asset>(`${base}/recordings`, form)
      if (friend) {
        setOwnSegments((all) => [...all, take.segment])
        setPhase('done')
      } else {
        const fresh = await api<ProjectDetail>(base)
        loading.current.add(asset.id)
        setTakes((all) => ({ ...all, [asset.id]: take.segment.buffer }))
        setProject(fresh)
        notify('ההקלטה נשמרה בערוץ')
        setLastEnd(take.end)
        // Stopped in the middle: the next short recording goes on from exactly there.
        if (take.end < range.end - MIN_RANGE) setRange({ start: take.end, end: range.end })
        setPhase('ready')
      }
      setTake(null)
    } catch (e) {
      notify((e as Error).message || 'שמירת ההקלטה נכשלה', 'error')
      setPhase('review')
    }
  }

  const retake = () => {
    stopPreview()
    setTake(null)
    setPhase('ready')
  }

  const [chord, next] = chordAt(project?.analysis ?? null, time)
  const entry = project?.analysis?.vocal_entry
  const untilStart = range.start - time
  const cue: [string, string] | null = untilStart > 0.05
    ? ['soon', `מקשיבים… ההקלטה מתחילה בעוד ${Math.ceil(untilStart)}`]
    : cueAt(entry, time)
  const parts = project?.analysis?.structure
  const partLabels = parts ? sectionLabels(parts) : []
  const partNow = parts?.findIndex((p) => p.start <= time && time < p.end) ?? -1
  const canStopAt = friend || selected?.role !== 'lead' ? null : enoughAt(parts)
  const verdict = check ? roomVerdict(check) : null
  const singers = tracks.filter((t) => t.role === 'lead')
  const lastSinger = singers[singers.length - 1]
  const whole = range.start < 0.01 && range.end > duration - 0.01
  const activePart = parts?.findIndex((p) => Math.abs(p.start - range.start) < 0.05 && Math.abs(p.end - range.end) < 0.05)
  const recordLabel = friend ? 'התחלת הקלטה' : `הקלטה בערוץ "${selected?.name ?? ''}"`
  const pct = (t: number) => `${(t / (duration || 1)) * 100}%`

  if (phase === 'done') {
    return (
      <div className="narrow center-card">
        <Mic className="big-icon" />
        <h1>תודה, {singer}!</h1>
        <p>ההקלטה שלך נשמרה. מי שהזמין אותך יוכל עכשיו לאחד את הקולות לשיר אחד.</p>
          <button className="secondary" onClick={() => setPhase('ready')}><Mic />הקלטת חלק נוסף</button>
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

          <div className="timeline">
            {parts && parts.length > 0 && duration > 0 && <PartsLane parts={parts} duration={duration} active={activePart} onPick={(i) => pickRange(parts[i])} />}
            <div className="range-wave" ref={waveBox}>
              <Waveform data={wave} position={time} duration={duration} chords={project?.analysis?.chords} sections={entry?.sections} parts={parts} lane={false} onSeek={seek} height={90} />
              {duration > 0 && (
                <div dir="ltr">
                  <div className="range-box" style={{ left: pct(range.start), width: pct(range.end - range.start) }} />
                  {!busy && (['start', 'end'] as const).map((edge) => (
                    <div key={edge} className="range-handle" style={{ left: pct(range[edge]) }} role="slider" tabIndex={0}
                      aria-label={edge === 'start' ? 'תחילת ההקלטה' : 'סיום ההקלטה'} aria-valuemin={0} aria-valuemax={duration}
                      aria-valuenow={range[edge]} aria-valuetext={formatPrecise(range[edge])}
                      onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)} onPointerMove={dragEdge(edge)} onKeyDown={edgeKeys(edge)} />
                  ))}
                </div>
              )}
            </div>
          </div>

          {!busy && backing && (
            <>
              <div className="range-row">
                <button className="round" onClick={togglePreview} aria-label={playing ? 'השהיה' : 'האזנה'}>{playing ? <Pause /> : <Play />}</button>
                {(['start', 'end'] as const).map((edge) => (
                  <span className="range-edge" key={edge}>
                    {edge === 'start' ? 'מתחילים ב' : 'מסיימים ב'}
                    <TimeField label={edge === 'start' ? 'תחילת ההקלטה' : 'סיום ההקלטה'} value={range[edge]} max={duration} onChange={(t) => setEdge(edge, t)} />
                  </span>
                ))}
                <button className="ghost" onClick={() => setEdge('start', time)}>להתחיל מהסמן</button>
                <button className="ghost" onClick={() => setEdge('end', time)}>לסיים בסמן</button>
                {lastEnd !== null && Math.abs(lastEnd - range.start) > 0.05 && lastEnd < duration - MIN_RANGE && (
                  <button className="ghost" onClick={() => pickRange({ start: lastEnd, end: duration })}>להמשיך מסוף ההקלטה האחרונה</button>
                )}
                {!whole && <button className="ghost" onClick={() => pickRange({ start: 0, end: duration })}>כל השיר</button>}
              </div>
              <p className="hint">לוחצים על חלק בשיר (בית, פזמון…) או גוררים את הקווים האדומים כדי לבחור מה להקליט. לחיצה על הגל מזיזה את הסמן. אפשר להקליט כמה קטעים קצרים שרוצים: כל אחד נכנס בדיוק למקום שסימנתם, והכול מתחבר לשיר אחד.</p>
            </>
          )}

          {!friend && phase !== 'recording' && phase !== 'countdown' && (
            <>
              <div className="tracks-bar">
                <h3>ערוצים</h3>
                <span className="stepper-count">
                  מספר הזמרים
                  <button className="step-btn" aria-label="פחות זמר" disabled={busy || singers.length < 2} onClick={() => void closeTrack(lastSinger)}><Minus /></button>
                  <b>{singers.length}</b>
                  <button className="step-btn" aria-label="עוד זמר" disabled={busy} onClick={() => void openTrack('lead')}><Plus /></button>
                </span>
                {(['harmony', 'choir', 'accompaniment'] as const).map((role) => (
                  <button key={role} className="secondary" disabled={busy} onClick={() => void openTrack(role)}><Plus />{ROLE_LABEL[role]}</button>
                ))}
              </div>
              <div className="tracks">
                {tracks.map((t) => (
                  <TrackRow key={t.id} track={t} selected={t.id === selected?.id} disabled={busy} onSelect={() => setSelectedId(t.id)}
                    onUpdate={(patch) => updateTrack(t.id, patch)} onRemove={tracks.length > 1 ? () => void closeTrack(t) : undefined}>
                    <div className="track-lane" dir="ltr">
                      {takesOf(t).map((a) => {
                        const r = takeRange(a)
                        return (
                          <div key={a.id} className="clip" style={{ left: pct(r.start), width: pct(Math.min(duration, r.end) - r.start) }}
                            title={`${formatPrecise(r.start)} - ${formatPrecise(r.end)}`}>
                            <button className="clip-pick" disabled={busy} title="לבחור בדיוק את הקטע הזה, כדי להקליט אותו שוב"
                              onClick={() => { setSelectedId(t.id); pickRange(r) }}>{takes[a.id] ? formatTime(r.start + 0.05) : <Spinner />}</button>
                            {!busy && <button aria-label="מחיקת ההקלטה" onClick={() => void removeTake(a)}><X /></button>}
                          </div>
                        )
                      })}
                      {t.id === selected?.id && <div className="lane-range" style={{ left: pct(range.start), width: pct(range.end - range.start) }} />}
                      <div className="lane-cursor" style={{ left: pct(time) }} />
                    </div>
                  </TrackRow>
                ))}
              </div>
            </>
          )}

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
          {phase === 'recording' && canStopAt !== null && range.start < 1 && time >= canStopAt && (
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
                <button className="round" onClick={togglePreview} aria-label="השמעה">{playing ? <Pause /> : <Play />}</button>
                <span>האזנה להקלטה החדשה יחד עם הפלייבק ושאר הערוצים</span>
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
                <button className="record-start" onClick={record} disabled={!backing || !selected}><span />{recordLabel}</button>
              </>
            )}
            {phase === 'ready' && (
              <>
                <button className="secondary" onClick={roomCheck}><RotateCcw />בדיקה חוזרת</button>
                <button className="record-start" onClick={record} disabled={!backing || !selected}><span />{recordLabel}</button>
              </>
            )}
            {phase === 'recording' && <button className="stop" onClick={() => void stopRecording()}><Square />סיום הקלטה</button>}
            {phase === 'review' && (
              <>
                <button className="secondary" onClick={retake}><RotateCcw />הקלטה מחדש</button>
                <button className="primary" onClick={save}>{friend ? <>שליחת ההקלטה<ArrowLeft /></> : <><Save />שמירה בערוץ</>}</button>
              </>
            )}
            {phase === 'saving' && <button className="primary" disabled><Spinner />שומרים…</button>}
          </div>
          {!friend && !busy && recordings.length > 0 && (
            <div className="record-controls">
              <button className="primary" onClick={() => nav(`/project/${id}/process`)}>סיימתי להקליט, לעיבוד השיר<ArrowLeft /></button>
            </div>
          )}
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
