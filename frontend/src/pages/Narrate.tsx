import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, Download, Eye, FileAudio, Headphones, Lightbulb, Mic, Music2, Pause, Pencil, Play, Plus, RotateCcw, Save, Sparkles, Square, Trash2, Upload, Volume2, VolumeX, Wand2 } from 'lucide-react'
import { api, downloadExport, fetchBytes, notify, pollJob, postJson, upload, type Asset, type Config, type Cue, type Job, type Narration, type ProcessResult, type ProjectDetail, type Sound, type Track } from '../api'
import { activeLevel, audioContext, cutRange, decode, encodeWav, envelopeAt, joinTakes, listMicrophones, Microphone, MultiPlayer, peaks, SongPlayer, toDb, type Layer, type Level, type Segment } from '../audio/engine'
import { Header, LevelMeter, Slider, Spinner, TimeField, Waveform } from '../components'
import { formatPrecise, formatTime } from '../format'
import { CATEGORIES, PRESETS, VOICES, type Preset } from '../narration'
import { Prompter } from '../prompter'
import { useTracks } from '../tracks'

const STEPS = ['טקסט והקלטה', 'קולות ואפקטים', 'הקובץ המוכן']
type Phase = 'idle' | 'countdown' | 'recording' | 'saving' | 'failed' | 'conflict'
type Take = { track: string; start: number; end: number; hintMs: number; playFrom: number; blob: Blob }

/** Time between remarks while recording: long enough to read one without losing the text. */
const GUIDE_MS = 4000
/** What is heard before a recording that continues an earlier one. */
const LEAD_IN = 3
const TAIL_MS = 300
/** The pause left between one recording and the next. */
const GAP = 0.4

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
const json = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
const newId = () => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`

const span = (a: Asset) => ({ start: a.meta?.start ?? 0, end: a.meta?.end ?? a.duration_seconds ?? 0 })

const soundCache = new Map<string, Promise<AudioBuffer>>()
function loadSound(path: string): Promise<AudioBuffer> {
  let p = soundCache.get(path)
  if (!p) {
    p = fetchBytes(path).then(decode)
    p.catch(() => soundCache.delete(path))
    soundCache.set(path, p)
  }
  return p
}

/** The narration's text, sounds and settings: shown at once, saved a moment later. */
function useNarration(id: string | undefined) {
  const [doc, setDoc] = useState<Narration | null>(null)
  const waiting = useRef<Narration | null>(null)
  const latest = useRef<Narration | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const sending = useRef<Promise<unknown>>(Promise.resolve())
  const flush = useCallback(() => {
    clearTimeout(timer.current)
    const body = waiting.current
    waiting.current = null
    if (body) {
      sending.current = sending.current.then(() => api(`/projects/${id}/narration`, json('PUT', body)))
        .catch((e) => {
          waiting.current ??= body // sent again with the next change
          notify(`השמירה נכשלה: ${(e as Error).message}`, 'error')
        })
    }
    return sending.current
  }, [id])
  useEffect(() => () => void flush(), [flush])
  const load = useCallback((d: Narration) => { latest.current = d; setDoc(d) }, [])
  const change = useCallback((patch: Partial<Narration>) => {
    if (!latest.current) return
    latest.current = { ...latest.current, ...patch }
    waiting.current = latest.current
    setDoc(latest.current)
    clearTimeout(timer.current)
    timer.current = setTimeout(() => void flush(), 700)
  }, [flush])
  return { doc, load, change, flush }
}

/** A recording or a sound on the time line. Drag it, or move it with the arrow keys. */
function Block({ start, end, total, label, className, selected, disabled, onSelect, onMove, buffer }: {
  start: number
  end: number
  total: number
  label: string
  className: string
  selected?: boolean
  disabled?: boolean
  onSelect: () => void
  onMove: (start: number) => void
  buffer?: AudioBuffer
}) {
  const [shift, setShift] = useState(0)
  const grab = useRef<{ x: number; width: number } | null>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const c = canvas.current
    if (!c || !buffer) return
    const g = c.getContext('2d')!
    const wave = peaks(buffer, c.width / 3)
    const max = Math.max(0.01, ...wave)
    g.clearRect(0, 0, c.width, c.height)
    g.fillStyle = 'rgba(255,255,255,0.55)'
    wave.forEach((v, i) => {
      const h = Math.max(2, Math.sqrt(v / max) * c.height * 0.9)
      g.fillRect(i * 3, (c.height - h) / 2, 2, h)
    })
  }, [buffer])
  const at = Math.max(0, start + shift)
  const drop = () => {
    if (!grab.current) return
    grab.current = null
    if (Math.abs(shift) > 0.03) onMove(at)
    setShift(0)
  }
  return (
    <button type="button" className={`nar-block ${className}${selected ? ' selected' : ''}`} aria-pressed={!!selected} disabled={disabled}
      style={{ left: `${(at / total) * 100}%`, width: `${((end - start) / total) * 100}%` }}
      title={`${label} · ${formatPrecise(at)}. גוררים כדי להזיז`} aria-label={`${label}, מתחיל ב־${formatPrecise(at)}`}
      onClick={(e) => { e.stopPropagation(); onSelect() }}
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId)
        grab.current = { x: e.clientX, width: e.currentTarget.parentElement!.clientWidth }
      }}
      onPointerMove={(e) => { if (grab.current) setShift(((e.clientX - grab.current.x) / grab.current.width) * total) }}
      onPointerUp={drop} onPointerCancel={() => { grab.current = null; setShift(0) }}
      onKeyDown={(e) => {
        const by = e.key === 'ArrowRight' ? 0.25 : e.key === 'ArrowLeft' ? -0.25 : 0
        if (by) { e.preventDefault(); onMove(Math.max(0, start + by)) }
      }}>
      {buffer && <canvas ref={canvas} width={600} height={40} />}
      <span>{label}</span>
    </button>
  )
}

export default function Narrate() {
  const { id } = useParams()
  const nav = useNavigate()
  const [project, setProject] = useState<ProjectDetail | null>(null)
  const [tracks, setTracks] = useState<Track[]>([])
  const { doc, load: loadDoc, change, flush } = useNarration(id)
  const { update: updateTrack, add: addTrack, remove: removeTrack, flush: flushTracks } = useTracks(id, setTracks)
  const [library, setLibrary] = useState<Sound[]>([])
  const [limit, setLimit] = useState(900)
  const [step, setStep] = useState(0)
  const [stale, setStale] = useState(false) // changes made after the finished file was created

  const [phase, setPhase] = useState<Phase>('idle')
  const [count, setCount] = useState(0)
  const [level, setLevel] = useState<Level>({ peak: 0, rms: 0 })
  const [remark, setRemark] = useState<[string, string]>(['idle', 'מתחילים לדבר…'])
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([])
  const [device, setDevice] = useState('')
  const [leadIn, setLeadIn] = useState(false)
  const [trackId, setTrackId] = useState('')
  const [chosenAt, setChosenAt] = useState<number | null>(null) // null: right after the last recording
  const [time, setTime] = useState(0)
  const [lastTake, setLastTake] = useState('')
  const [pendingTake, setPendingTake] = useState<Take | null>(null) // waiting for the choice where to put it
  const [takeStart, setTakeStart] = useState(0) // of the recording being made

  const [reading, setReading] = useState(false)
  const [word, setWord] = useState(0)
  const [autoScroll, setAutoScroll] = useState(true)

  const [buffers, setBuffers] = useState<Record<string, AudioBuffer>>({}) // recordings by asset id, sounds by key
  const [playing, setPlaying] = useState(false)
  const [selected, setSelected] = useState('') // a recording or a cue
  const [category, setCategory] = useState<string>('music')
  const [sample, setSample] = useState('') // what is being listened to from the library or the voices
  const [zoom, setZoom] = useState(1)

  const [job, setJob] = useState<Job | null>(null)
  const [report, setReport] = useState<ProcessResult | null>(null)
  const [after, setAfter] = useState(true)
  const [wave, setWave] = useState<Float32Array | null>(null)
  const [result, setResult] = useState<MultiPlayer | null>(null)
  const [resultPlaying, setResultPlaying] = useState(false)
  const [resultAt, setResultAt] = useState(0)
  const [exporting, setExporting] = useState('')

  const mic = useRef<Microphone | null>(null)
  const player = useRef<SongPlayer | null>(null)
  const samplePlayer = useRef<MultiPlayer | null>(null)
  const sampleWanted = useRef('')
  const pending = useRef<Take | null>(null)
  const alive = useRef(true)
  const stopping = useRef(false)
  const loading = useRef(new Set<string>())
  const takeInfo = useRef({ track: '', start: 0, from: 0, startedAt: 0 })
  const heard = useRef({ since: 0, peak: 0, rms: 0 })
  const phaseRef = useRef<Phase>('idle')
  useEffect(() => { phaseRef.current = phase }, [phase])

  const recordings = useMemo(() => project?.assets.filter((a) => a.kind === 'recording') ?? [], [project])
  const ownSounds = useMemo(() => project?.assets.filter((a) => a.kind === 'sound') ?? [], [project])
  const cues = useMemo(() => doc?.cues ?? [], [doc])
  const speechEnd = Math.max(0, ...recordings.map((a) => span(a).end))
  const cursor = Math.min(chosenAt ?? (speechEnd ? speechEnd + GAP : 0), limit - 1)
  const track = tracks.find((t) => t.id === trackId) ?? tracks[0]
  const busy = phase !== 'idle'
  const rendering = job?.status === 'queued' || job?.status === 'running'

  const soundInfo = useCallback((key: string) => {
    const lib = library.find((s) => s.key === key)
    if (lib) return { name: lib.name, loops: lib.loops, category: lib.category as string, path: `/sounds/${key}/data`, gain: lib.gain }
    const own = ownSounds.find((a) => `asset:${a.id}` === key)
    return own ? { name: own.original_name.replace(/\.[^.]+$/, ''), loops: false, category: 'own', path: own.data_url, gain: library.find((s) => s.category === 'music')?.gain ?? 0.4 } : null
  }, [library, ownSounds])

  const cueEnd = (c: Cue) => {
    if (c.length) return c.start + c.length
    if (soundInfo(c.sound)?.loops) return Math.max(speechEnd + 2.5, c.start + 4)
    const own = ownSounds.find((a) => `asset:${a.id}` === c.sound)
    return c.start + (own?.duration_seconds ?? buffers[c.sound]?.duration ?? 3)
  }
  const end = Math.min(limit, Math.max(speechEnd, ...cues.map(cueEnd)))
  const total = Math.max(20, end * 1.08, cursor + 5)

  // ---------- loading ----------

  const openResult = useCallback(async (p: ProjectDetail) => {
    const mix = p.assets.find((a) => a.kind === 'out:mix')
    const before = p.assets.find((a) => a.kind === 'out:before')
    if (!mix || !before) return
    const [x, y] = await Promise.all([before, mix].map(async (a) => decode(await fetchBytes(a.data_url))))
    if (!alive.current) return
    const next = new MultiPlayer([x, y], [0, 1])
    next.onEnded = () => { setResultPlaying(false); setResultAt(0) }
    setResult((old) => { old?.dispose(); return next })
    setWave(peaks(y, 900))
    setAfter(true)
    setResultPlaying(false)
    setResultAt(0)
  }, [])

  const refresh = useCallback(async () => {
    const p = await api<ProjectDetail>(`/projects/${id}`)
    if (alive.current) setProject(p)
    return p
  }, [id])

  const follow = useCallback(async (started: Job) => {
    setJob(started)
    const done = await pollJob(started.id, (j) => { if (alive.current) setJob(j) })
    if (!alive.current) return
    if (done.status !== 'completed') return notify(done.error || 'יצירת הקובץ נכשלה', 'error')
    setReport(done.result)
    await openResult(await refresh())
    setStale(false)
    notify('הקובץ מוכן')
  }, [openResult, refresh])

  useEffect(() => {
    alive.current = true
    let here = true
    const load = async () => {
      const [p, sounds, config] = await Promise.all([api<ProjectDetail>(`/projects/${id}`), api<Sound[]>('/sounds'), api<Config>('/config')])
      if (!here) return
      if (!p.narration) return nav(`/project/${id}/record`, { replace: true })
      setLibrary(sounds)
      setLimit(config.max_narration_seconds)
      loadDoc(p.narration)
      setTracks(p.tracks)
      setProject(p)
      const last = p.latest_job
      const finished = p.assets.some((a) => a.kind === 'out:mix')
      const running = last?.status === 'queued' || last?.status === 'running'
      setStep(running || p.status === 'ready' || p.status === 'exported' ? 2 : p.status === 'recorded' ? 1 : 0)
      setStale(finished && p.status === 'recorded')
      if (last?.result) setReport(last.result)
      if (running) await follow(last)
      else if (finished) await openResult(p)
    }
    load().catch((e) => { if (here) notify((e as Error).message, 'error') })
    return () => { here = false; alive.current = false }
  }, [id, nav, loadDoc, follow, openResult])

  useEffect(() => () => {
    player.current?.stop()
    samplePlayer.current?.dispose()
    mic.current?.close()
    mic.current = null
  }, [])
  useEffect(() => () => result?.dispose(), [result])

  // Recordings and placed sounds are decoded once, for listening in the browser.
  useEffect(() => {
    const wanted: [string, string][] = recordings.map((a) => [a.id, a.data_url])
    for (const c of cues) {
      const info = soundInfo(c.sound)
      if (info) wanted.push([c.sound, info.path])
    }
    for (const [key, path] of wanted) {
      if (loading.current.has(key)) continue
      loading.current.add(key)
      loadSound(path).then((b) => setBuffers((all) => ({ ...all, [key]: b })))
        .catch(() => { loading.current.delete(key); notify('טעינת אחד הצלילים נכשלה', 'error') })
    }
  }, [recordings, cues, soundInfo])

  // ---------- changes that the finished file does not have yet ----------

  const edit = (patch: Partial<Narration>) => { change(patch); setStale(true) }
  const editTrack = (tid: string, patch: Partial<Track>) => { updateTrack(tid, patch); if (!('name' in patch)) setStale(true) }
  const editCue = (cid: string, patch: Partial<Cue>) => edit({ cues: cues.map((c) => (c.id === cid ? { ...c, ...patch } : c)) })

  // ---------- listening ----------

  const segmentsOf = (tid: string): Segment[] => joinTakes(recordings.flatMap((a) => {
    const buffer = buffers[a.id]
    if (a.meta?.track !== tid || !buffer) return []
    const { start, end: to } = span(a)
    return [{ buffer, start, end: to, offset: (a.meta.hint_ms ?? 0) / 1000 + start - (a.meta.play_from ?? 0) }]
  }))

  const voiceLayers = (): Layer[] => tracks.map((t) => {
    const segments = segmentsOf(t.id)
    const loud = Math.max(0, ...segments.map((s) => activeLevel(s.buffer)))
    return { id: t.id, level: t.muted ? 0 : t.volume * Math.min(10, loud ? 0.1 / loud : 1), pan: t.pan, segments }
  })

  const cueLayers = (): Layer[] => cues.flatMap((c) => {
    const info = soundInfo(c.sound)
    const buffer = buffers[c.sound]
    if (!info || !buffer || !doc) return []
    const to = Math.min(limit, cueEnd(c))
    const segments: Segment[] = []
    for (let t = c.start; t < to; t += buffer.duration) segments.push({ buffer, start: t, end: Math.min(to, t + buffer.duration), offset: 0 })
    // Fades and stepping back under speech, as in the finished file (there it follows the words themselves).
    const fades: [number, number][] = [[c.start, c.fade_in ? 0 : 1], [c.start + Math.max(0.01, c.fade_in), 1], [Math.max(c.start + c.fade_in + 0.02, to - Math.max(0.01, c.fade_out)), 1], [to + 0.03, c.fade_out ? 0 : 1]]
    const low = c.duck ? 10 ** ((-16 * doc.ducking) / 20) : 1
    const speech: [number, number][] = [[-1, 1]]
    const spoken = recordings.map(span).sort((a, b) => a.start - b.start).reduce<{ start: number; end: number }[]>((all, s) => {
      const last = all[all.length - 1]
      if (last && s.start - last.end < 1.6) last.end = Math.max(last.end, s.end)
      else all.push({ ...s })
      return all
    }, [])
    for (const s of spoken) speech.push([s.start - 0.4, 1], [s.start, low], [s.end + 0.3, low], [s.end + 1, 1])
    const times = [...new Set([...fades, ...speech].map(([t]) => t))].sort((a, b) => a - b)
    const own = info.category === 'own' ? 0.1 / Math.max(0.005, activeLevel(buffer)) : 1
    return [{ id: c.id, level: info.gain * own * c.volume * doc.sounds_volume, segments,
      envelope: times.map((t): [number, number] => [t, envelopeAt(fades, t) * envelopeAt(speech, t)]) }]
  })

  const stopSample = () => {
    sampleWanted.current = ''
    samplePlayer.current?.dispose()
    samplePlayer.current = null
    setSample('')
  }
  const stopListening = () => {
    player.current?.stop()
    setPlaying(false)
    stopSample()
    result?.pause()
    setResultPlaying(false)
  }

  const listenFrom = (from: number, to = end) => {
    stopListening()
    const p = (player.current ??= new SongPlayer())
    p.onEnded = () => { setPlaying(false); setTime(from) }
    p.play([...voiceLayers(), ...cueLayers()], from, Math.max(from + 0.1, to))
    setTime(from)
    setPlaying(true)
  }
  const toggle = () => {
    if (!playing) return listenFrom(time >= end - 0.1 ? 0 : time)
    const at = player.current!.position
    stopListening()
    setTime(at)
  }

  /** Plays one sound from the library, or the narrator's own voice in another character. */
  const listenTo = async (key: string, path: string, gain = 1) => {
    if (sample === key) return stopSample()
    stopListening()
    sampleWanted.current = key
    setSample(key)
    try {
      const buffer = await loadSound(path)
      if (sampleWanted.current !== key || !alive.current) return
      const p = new MultiPlayer([buffer], [gain])
      p.onEnded = stopSample
      samplePlayer.current = p
      p.play(0)
    } catch (e) {
      stopSample()
      notify((e as Error).message, 'error')
    }
  }

  useEffect(() => {
    if (!playing && phase !== 'recording') return
    const t = setInterval(() => { if (player.current?.playing) setTime(player.current.position) }, 100)
    return () => clearInterval(t)
  }, [playing, phase])
  useEffect(() => {
    if (!resultPlaying) return
    const t = setInterval(() => setResultAt(result?.position ?? 0), 80)
    return () => clearInterval(t)
  }, [resultPlaying, result])

  // ---------- recording ----------

  const onLevel = useCallback((l: Level) => {
    setLevel(l)
    if (phaseRef.current !== 'recording') return
    const w = heard.current
    w.peak = Math.max(w.peak, l.peak)
    w.rms = Math.max(w.rms, l.rms)
    if (Date.now() - w.since < GUIDE_MS) return
    const db = toDb(w.rms)
    if (w.peak > 0.97) setRemark(['bad', 'חזק מדי. התרחקו מעט מהמיקרופון'])
    else if (db > -34) setRemark(['good', 'נשמע מצוין, ממשיכים'])
    else if (db > -44) setRemark(['warn', 'קצת חלש. אפשר להתקרב למיקרופון'])
    else setRemark(['idle', 'לא שומעים דיבור'])
    heard.current = { since: Date.now(), peak: 0, rms: 0 }
  }, [])

  const connect = async (deviceId = device) => {
    try {
      mic.current?.close()
      mic.current = null
      const opened = await Microphone.open(deviceId || undefined)
      if (!alive.current) { opened.close(); return false }
      mic.current = opened
      opened.onLevel = onLevel
      setDevices(await listMicrophones())
      return true
    } catch {
      notify('אין גישה למיקרופון. יש לאשר גישה בדפדפן ולוודא שמיקרופון מחובר.', 'error')
      return false
    }
  }

  const save = async (take: Take) => {
    pending.current = take
    setPhase('saving')
    const form = new FormData()
    form.append('file', take.blob, 'take.wav')
    form.append('track', take.track)
    form.append('hint_ms', String(take.hintMs))
    form.append('play_from', String(take.playFrom))
    form.append('start', String(take.start))
    form.append('end', String(take.end))
    try {
      const asset = await upload<Asset>(`/projects/${id}/recordings`, form)
      pending.current = null
      if (!alive.current) return
      await refresh()
      setLastTake(asset.id)
      setChosenAt(null)
      setStale(true)
      setPhase('idle')
    } catch (e) {
      if (!alive.current) return
      setPhase('failed') // the recording stays in memory and can be sent again
      notify((e as Error).message, 'error')
    }
  }

  const stopRecording = async () => {
    const m = mic.current
    const p = player.current
    if (!m || !p || stopping.current) return
    stopping.current = true
    const { track: tid, start, from, startedAt } = takeInfo.current
    const until = p.position
    p.stop()
    await sleep(TAIL_MS)
    const samples = await m.stop()
    if (!alive.current) return
    setTime(start)
    if (until - start < 0.5) {
      setPhase('idle')
      return notify('ההקלטה קצרה מדי ולא נשמרה', 'error')
    }
    const ctx = audioContext()
    const hintMs = (startedAt - m.startTime + (ctx.outputLatency || 0) + (ctx.baseLatency || 0) + m.inputLatency) * 1000
    let loudest = 0
    for (const v of samples) loudest = Math.max(loudest, Math.abs(v))
    if (toDb(loudest) < -36) notify('ההקלטה שקטה מאוד. כדאי לבדוק שנבחר המיקרופון הנכון', 'error')
    const take: Take = { track: tid, start, end: until, hintMs, playFrom: from, blob: encodeWav(samples, ctx.sampleRate) }
    const covers = recordings.some((a) => a.meta?.track === tid && span(a).start < until - 0.05 && span(a).end > start + 0.05)
    if (!covers) return save(take)
    pending.current = take
    setPendingTake(take)
    setPhase('conflict')
  }

  const record = async (at = cursor) => {
    if (!track) return
    stopListening()
    setPhase('countdown')
    setCount(3)
    if (!mic.current && !(await connect())) return setPhase('idle')
    const tid = track.id
    const from = leadIn ? Math.max(0, at - LEAD_IN) : at
    // The microphone opens during the countdown: the quiet moment is what the noise reduction learns from.
    await mic.current!.start()
    for (let n = 3; n > 0; n--) {
      setCount(n)
      await sleep(700)
      if (!alive.current) return
    }
    const p = (player.current ??= new SongPlayer())
    p.onEnded = () => void stopRecording()
    const before = voiceLayers().map((l) => ({ ...l, segments: cutRange(l.segments, at, Infinity) }))
    const startedAt = p.play(before, from, limit, 0.05)
    takeInfo.current = { track: tid, start: at, from, startedAt }
    setTakeStart(at)
    stopping.current = false
    heard.current = { since: Date.now(), peak: 0, rms: 0 }
    setRemark(['idle', 'מתחילים לדבר…'])
    setTime(from)
    setPhase('recording')
  }

  const deleteTake = async (tid: string, ask = true) => {
    if (ask && !confirm('למחוק את ההקלטה הזו?')) return false
    stopListening()
    try {
      await api(`/assets/${tid}`, { method: 'DELETE' })
      setProject((p) => p && { ...p, assets: p.assets.filter((a) => a.id !== tid) })
      setSelected('')
      if (tid === lastTake) setLastTake('')
      setStale(true)
      return true
    } catch (e) {
      notify((e as Error).message, 'error')
      return false
    }
  }

  const again = async () => {
    const old = recordings.find((a) => a.id === lastTake)
    if (!old || !confirm('למחוק את ההקלטה האחרונה ולהקליט אותה מחדש?')) return
    const { start } = span(old)
    if (await deleteTake(old.id, false)) { setChosenAt(start); setTime(start) }
  }

  const moveTake = async (a: Asset, start: number) => {
    stopListening()
    const by = start - span(a).start
    const put = (meta: Asset['meta']) => setProject((p) => p && { ...p, assets: p.assets.map((x) => (x.id === a.id ? { ...x, meta } : x)) })
    put({ ...a.meta, start, end: span(a).end + by, play_from: (a.meta?.play_from ?? 0) + by })
    setStale(true)
    try {
      await api(`/projects/${id}/takes/${a.id}`, json('PATCH', { start }))
    } catch (e) {
      put(a.meta)
      notify((e as Error).message, 'error')
    }
  }

  const closeTrack = async (t: Track) => {
    const takes = recordings.filter((a) => a.meta?.track === t.id)
    if (!(await removeTrack(t, takes.length))) return
    setProject((p) => p && { ...p, assets: p.assets.filter((a) => a.meta?.track !== t.id) })
    if (takes.length) setStale(true)
  }

  // ---------- sounds ----------

  const addSound = (key: string) => {
    const info = soundInfo(key)
    if (!info || cues.length >= 80) return
    const short = info.category === 'effects'
    const cue: Cue = {
      id: newId(), sound: key, start: short || info.category === 'own' ? Math.round(time * 100) / 100 : 0, length: 0, volume: 1,
      fade_in: info.loops ? 2 : 0, fade_out: info.loops ? 3 : 0, duck: !short,
    }
    edit({ cues: [...cues, cue] })
    setSelected(cue.id)
    notify(`"${info.name}" נוסף ${cue.start ? `ב־${formatPrecise(cue.start)}` : 'מההתחלה'}`)
  }

  const uploadOwn = async (file: File | undefined) => {
    if (!file) return
    const form = new FormData()
    form.append('file', file)
    try {
      await upload<Asset>(`/projects/${id}/sounds`, form)
      await refresh()
      notify('הקובץ נוסף ל"הצלילים שלי"')
    } catch (e) {
      notify((e as Error).message, 'error')
    }
  }

  const deleteOwn = async (a: Asset) => {
    if (!confirm(`למחוק את "${a.original_name}"?`)) return
    try {
      await api(`/assets/${a.id}`, { method: 'DELETE' })
      setProject((p) => p && { ...p, assets: p.assets.filter((x) => x.id !== a.id) })
      if (cues.some((c) => c.sound === `asset:${a.id}`)) edit({ cues: cues.filter((c) => c.sound !== `asset:${a.id}`) })
    } catch (e) {
      notify((e as Error).message, 'error')
    }
  }

  const applyPreset = (p: Preset) => {
    if (cues.length && !confirm('להחליף את הצלילים שכבר הוספתם?')) return
    stopListening()
    const place = { start: 0, end: speechEnd + 0.4 }
    edit({ cues: p.cues.map(({ at, ...c }) => ({ id: newId(), length: 0, volume: 1, fade_in: 0, fade_out: 0, duck: true, ...c, start: place[at] })), loudness: p.loudness })
    tracks.forEach((t) => { if (t.voice === 'natural' || tracks.length === 1) editTrack(t.id, { voice: p.voice }) })
    notify(`הסגנון "${p.name}" הוכן. אפשר להאזין ולשנות הכול`)
  }

  const render = async () => {
    stopListening()
    setStep(2)
    setJob({ status: 'queued', progress: 0, message: null } as Job)
    try {
      await Promise.all([flush(), flushTracks()])
      await follow(await postJson<Job>(`/projects/${id}/narration/render`, {}))
    } catch (e) {
      setJob(null)
      notify((e as Error).message, 'error')
    }
  }

  const exportFile = async (format: 'mp3' | 'wav') => {
    setExporting(format)
    try {
      await downloadExport(id!, format)
      notify('הקובץ נשמר במחשב')
    } catch (e) {
      notify((e as Error).message, 'error')
    } finally {
      setExporting('')
    }
  }

  /** Puts the new recording in between: whatever comes later moves along. */
  const insert = async (take: Take) => {
    setPhase('saving')
    try {
      await flush()
      await api(`/projects/${id}/narration/shift`, json('POST', { start: take.start, by: take.end - take.start + GAP }))
      const p = await refresh()
      if (p.narration) loadDoc(p.narration)
    } catch (e) {
      setPhase('conflict')
      return notify((e as Error).message, 'error')
    }
    await save(take)
  }
  const inMiddle = (t: Take) => recordings.some((a) => span(a).start < t.start - 0.05 && span(a).end > t.start + 0.05)

  const markHere = () => {
    const t = playing ? player.current!.position : time
    setTime(t)
    setChosenAt(Math.round(t * 100) / 100)
  }

  const go = (n: number) => { stopListening(); setSelected(''); setStep(n) }

  if (!project || !doc) return <div className="empty"><Spinner /></div>

  const words = doc.script.trim() ? doc.script.trim().split(/\s+/).length : 0
  const selectedCue = cues.find((c) => c.id === selected)
  const selectedTake = recordings.find((a) => a.id === selected)

  const timeline = (withCues: boolean) => (
    <section className="panel nar-timeline">
      <div className="nar-bar">
        <button type="button" className="secondary" onClick={toggle} disabled={busy || end <= 0}>{playing ? <Pause /> : <Play />}{playing ? 'עצירה' : 'האזנה'}</button>
        <time dir="ltr">{formatPrecise(time)} / {formatTime(end)}</time>
        {!withCues && <button type="button" className="ghost nar-mark" onClick={markHere} disabled={busy}><Mic />להקליט בדיוק מכאן</button>}
        <div className="segmented" role="group" aria-label="הגדלת ציר הזמן">
          {[1, 2, 4, 8].map((z) => <button key={z} type="button" className={zoom === z ? 'on' : ''} aria-pressed={zoom === z} onClick={() => setZoom(z)}>×{z}</button>)}
        </div>
      </div>
      <div className="nar-scroll" dir="ltr">
        <div className="nar-lanes" style={{ width: `${zoom * 100}%` }} onClick={(e) => {
          if (busy) return
          const r = e.currentTarget.getBoundingClientRect()
          const t = Math.max(0, Math.min(limit - 1, ((e.clientX - r.left) / r.width) * total))
          setTime(t)
          setChosenAt(t)
          setSelected('')
          if (playing) listenFrom(t)
        }}>
          <div className="nar-ruler">{Array.from({ length: 9 }, (_, i) => <span key={i} style={{ left: `${i * 12.5 * 0.96}%` }}>{formatTime(i * 0.125 * 0.96 * total)}</span>)}</div>
          {tracks.map((t) => (
            <div key={t.id} className={`nar-lane${t.muted ? ' muted' : ''}`}>
              <i>{t.name}</i>
              {recordings.filter((a) => a.meta?.track === t.id).map((a, i) => (
                <Block key={a.id} {...span(a)} total={total} label={`הקלטה ${i + 1}`} className="voice" buffer={buffers[a.id]} disabled={busy}
                  selected={selected === a.id} onSelect={() => setSelected(a.id)} onMove={(s) => void moveTake(a, s)} />
              ))}
            </div>
          ))}
          {withCues && cues.map((c) => {
            const info = soundInfo(c.sound)
            return (
              <div key={c.id} className="nar-lane small">
                <Block start={c.start} end={Math.min(cueEnd(c), total)} total={total} label={info?.name ?? 'צליל שנמחק'} className={info?.category ?? 'own'}
                  selected={selected === c.id} onSelect={() => setSelected(c.id)} onMove={(s) => editCue(c.id, { start: Math.min(s, limit - 1) })} />
              </div>
            )
          })}
          <b className="nar-cursor" style={{ left: `${(time / total) * 100}%` }} />
          {!withCues && !busy && <b className="nar-cursor rec" style={{ left: `${(cursor / total) * 100}%` }} title="כאן תתחיל ההקלטה הבאה" />}
        </div>
      </div>
      {selectedTake && !busy && (
        <div className="nar-edit">
          <b>ההקלטה מתחילה ב־</b>
          <TimeField label="תחילת ההקלטה שנבחרה" value={span(selectedTake).start} max={limit - 1} onChange={(t) => void moveTake(selectedTake, t)} />
          <span>ונגמרת ב־<bdi dir="ltr">{formatPrecise(span(selectedTake).end)}</bdi></span>
          <button type="button" className="ghost" onClick={() => listenFrom(span(selectedTake).start, span(selectedTake).end)}><Play />האזנה</button>
          <button type="button" className="ghost" onClick={() => void deleteTake(selectedTake.id)}><Trash2 />מחיקה</button>
        </div>
      )}
      <p className="hint">לוחצים על הציר כדי לבחור מקום. גוררים קטע כדי להזיז אותו.{!withCues && ' הקו האדום מסמן איפה תתחיל ההקלטה הבאה.'}</p>
    </section>
  )

  return (
    <div className="narrate">
      <Header eyebrow="קריינות" title={project.name} />
      <nav className="segmented nar-steps" aria-label="שלבי הקריינות">
        {STEPS.map((s, i) => (
          <button key={s} type="button" className={step === i ? 'on' : ''} aria-current={step === i ? 'step' : undefined} disabled={busy || rendering || (i > 0 && !recordings.length)} onClick={() => go(i)}>{i + 1}. {s}</button>
        ))}
      </nav>

      {step === 0 && (
        <div className="nar-grid">
          <section className="panel nar-script">
            <div className="panel-title-row">
              <h2><Pencil />הטקסט</h2>
              <button type="button" className="ghost" disabled={busy || !words} onClick={() => setReading((r) => !r)}>{reading ? <><Pencil />עריכה</> : <><Eye />מצב קריאה</>}</button>
            </div>
            {words > 0 && (reading || busy) ? (
              <Prompter script={doc.script} running={phase === 'recording' && autoScroll} wordsPerMinute={doc.words_per_minute} word={word} onWord={setWord} locked={busy} />
            ) : (
              <textarea value={doc.script} maxLength={60000} disabled={busy} aria-label="הטקסט לקריאה" onChange={(e) => { change({ script: e.target.value }); setWord(0) }}
                placeholder="אפשר לכתוב או להדביק כאן את הטקסט, והוא יתגלגל על המסך בזמן ההקלטה. אפשר גם להשאיר ריק ולדבר חופשי." />
            )}
            {words > 0 && (
              <>
                <p className="hint">{words} מילים, בערך {formatTime((words / doc.words_per_minute) * 60)} דקות. {reading && 'לוחצים על מילה כדי להתחיל ממנה.'}</p>
                <Slider label="מהירות הגלילה" value={doc.words_per_minute} min={60} max={220} step={5} onChange={(v) => change({ words_per_minute: v })}
                  format={(v) => `${v} מילים בדקה`} right="מהר" left="לאט" />
                <label className="check"><input type="checkbox" checked={autoScroll} onChange={(e) => setAutoScroll(e.target.checked)} />לגלול את הטקסט לבד בזמן ההקלטה</label>
              </>
            )}
          </section>

          <section className="panel nar-record">
            <h2><Mic />הקלטה</h2>
            <div className="nar-people">
              {tracks.map((t) => (
                <button key={t.id} type="button" className={`nar-person${track?.id === t.id ? ' on' : ''}`} aria-pressed={track?.id === t.id} disabled={busy} onClick={() => setTrackId(t.id)}><Mic />{t.name}</button>
              ))}
              <button type="button" className="ghost" disabled={busy} onClick={() => void addTrack('lead').then((t) => t && setTrackId(t.id))}><Plus />עוד קריין או דמות</button>
            </div>
            {phase === 'countdown' ? <div className="nar-count" role="status">{count}</div>
              : phase === 'recording' ? (
                <>
                  <button type="button" className="record-start stop" onClick={() => void stopRecording()}><Square />סיום ההקלטה</button>
                  <p className={`nar-remark ${remark[0]}`} role="status">{time < takeStart ? 'מאזינים לסוף הקטע הקודם…' : remark[1]}</p>
                  <time dir="ltr">{formatTime(Math.max(0, time - takeStart))}</time>
                </>
              ) : phase === 'saving' ? <p><Spinner /> שומרים את ההקלטה…</p>
              : phase === 'failed' ? (
                <div className="nar-ask">
                  <p>השמירה לא הצליחה. ההקלטה עדיין כאן, אל תסגרו את הדף.</p>
                  <button type="button" className="primary" onClick={() => void save(pending.current!)}><Save />ניסיון נוסף</button>
                </div>
              ) : phase === 'conflict' ? (
                <div className="nar-ask">
                  <p>במקום הזה כבר יש הקלטה של אותו קריין. מה לעשות?</p>
                  <button type="button" className="primary" onClick={() => void save(pending.current!)}>להחליף את הקודמת בחדשה</button>
                  {!inMiddle(pendingTake!) && <button type="button" className="secondary" onClick={() => void insert(pending.current!)}>לשלב כאן, ולהזיז קדימה את מה שאחריו</button>}
                  <button type="button" className="secondary" onClick={() => {
                    const t = pending.current!
                    const by = speechEnd + GAP - t.start
                    void save({ ...t, start: t.start + by, end: t.end + by, playFrom: t.playFrom + by })
                  }}>לשמור את החדשה בסוף</button>
                  <button type="button" className="ghost" onClick={() => { pending.current = null; setPhase('idle') }}>לוותר על החדשה</button>
                </div>
              ) : (
                <>
                  <button type="button" className="record-start" onClick={() => void record()}><span />{recordings.length ? 'להמשיך להקליט' : 'מתחילים להקליט'}</button>
                  <div className="nar-from">
                    <span>מתחילים ב־</span>
                    <TimeField label="תחילת ההקלטה הבאה" value={cursor} max={limit - 1} onChange={(t) => { setChosenAt(t); setTime(t) }} />
                  </div>
                  <p className="hint">{chosenAt !== null ? 'ההקלטה תיכנס בדיוק למקום הזה.' : recordings.length ? 'מיד אחרי הקטע האחרון.' : 'אפשר להקליט הרבה קטעים קצרים, והם יתחברו לקובץ אחד.'}
                    {chosenAt !== null && recordings.length > 0 && <button type="button" className="text-button" onClick={() => setChosenAt(null)}>להמשיך מהסוף</button>}
                  </p>
                  {recordings.some((a) => a.id === lastTake) && (
                    <div className="nar-saved">
                      <span>ההקלטה נשמרה</span>
                      <button type="button" className="ghost" onClick={() => { const s = span(recordings.find((a) => a.id === lastTake)!); listenFrom(s.start, s.end) }}><Play />האזנה</button>
                      <button type="button" className="ghost" onClick={() => void again()}><RotateCcw />להקליט שוב</button>
                    </div>
                  )}
                </>
              )}
            <LevelMeter peak={level.peak} rms={level.rms} />
            {recordings.length > 0 && <label className="check"><input type="checkbox" checked={leadIn} disabled={busy} onChange={(e) => setLeadIn(e.target.checked)} />לשמוע לפני ההקלטה את 3 השניות שקדמו לה (עם אוזניות)</label>}
            {devices.length > 1 && (
              <label className="field-label">מיקרופון
                <select value={device} disabled={busy} onChange={(e) => { setDevice(e.target.value); void connect(e.target.value) }}>
                  <option value="">ברירת המחדל</option>
                  {devices.map((d) => <option key={d.deviceId} value={d.deviceId}>{d.label || 'מיקרופון'}</option>)}
                </select>
              </label>
            )}
            <ul className="nar-tips">
              <li>מיקרופון במרחק של כף יד, מעט בצד ולא מול הפה.</li>
              <li>טעיתם? עוצרים שנייה וחוזרים על המשפט, או מקליטים קטע חדש.</li>
              <li>חדר עם וילונות ושטיח נשמע טוב יותר מחדר ריק.</li>
            </ul>
          </section>
        </div>
      )}
      {step === 0 && recordings.length > 0 && (
        <>
          {timeline(false)}
          <section className="panel">
            <h2><Music2 />כל ההקלטות ({recordings.length}), לפי הסדר</h2>
            <ol className="nar-list">
              {[...recordings].sort((a, b) => span(a).start - span(b).start).map((a) => (
                <li key={a.id} className={selected === a.id ? 'on' : ''}>
                  <button type="button" className="track-btn" aria-label="האזנה" disabled={busy} onClick={() => { setSelected(a.id); listenFrom(span(a).start, span(a).end) }}><Play /></button>
                  <b>{tracks.find((t) => t.id === a.meta?.track)?.name}</b>
                  <TimeField label="מתחילה ב־" value={span(a).start} max={limit - 1} disabled={busy} onChange={(t) => void moveTake(a, t)} />
                  <span>{(span(a).end - span(a).start).toFixed(1)} שניות</span>
                  <button type="button" className="track-btn" aria-label="מחיקת ההקלטה" disabled={busy} onClick={() => void deleteTake(a.id)}><Trash2 /></button>
                </li>
              ))}
            </ol>
          </section>
          <button type="button" className="primary wide" disabled={busy} onClick={() => go(1)}>לקולות ולאפקטים <ArrowLeft /></button>
        </>
      )}

      {step === 1 && (
        <>
          <section className="panel">
            <h2><Sparkles />סגנון מוכן בלחיצה אחת</h2>
            <div className="nar-presets">
              {PRESETS.map((p) => <button key={p.name} type="button" onClick={() => applyPreset(p)}><b>{p.name}</b><small>{p.hint}</small></button>)}
            </div>
          </section>
          {timeline(true)}
          {selectedCue && (
            <section className="panel nar-cue">
              <div className="panel-title-row">
                <h2><Music2 />{soundInfo(selectedCue.sound)?.name ?? 'צליל שנמחק'}</h2>
                <button type="button" className="ghost" onClick={() => { edit({ cues: cues.filter((c) => c.id !== selectedCue.id) }); setSelected('') }}><Trash2 />הסרה</button>
              </div>
              <div className="nar-sliders">
                <Slider label="עוצמה" value={selectedCue.volume} max={2} onChange={(volume) => editCue(selectedCue.id, { volume })} format={(v) => `${Math.round(v * 100)}%`} />
                <Slider label="מתחיל ב־" value={selectedCue.start} max={Math.max(speechEnd + 5, selectedCue.start)} step={0.1} onChange={(start) => editCue(selectedCue.id, { start })} format={formatPrecise} />
                <Slider label="אורך" value={selectedCue.length} max={Math.max(30, Math.ceil(speechEnd + 5), selectedCue.length)} step={0.5} onChange={(length) => editCue(selectedCue.id, { length })}
                  format={(v) => (v ? `${v} שניות` : soundInfo(selectedCue.sound)?.loops ? 'עד הסוף' : 'כל הצליל')} />
                <Slider label="כניסה הדרגתית" value={selectedCue.fade_in} max={10} step={0.5} onChange={(fade_in) => editCue(selectedCue.id, { fade_in })} format={(v) => (v ? `${v} שניות` : 'מיד')} />
                <Slider label="יציאה הדרגתית" value={selectedCue.fade_out} max={10} step={0.5} onChange={(fade_out) => editCue(selectedCue.id, { fade_out })} format={(v) => (v ? `${v} שניות` : 'מיד')} />
              </div>
              <label className="check"><input type="checkbox" checked={selectedCue.duck} onChange={(e) => editCue(selectedCue.id, { duck: e.target.checked })} />להנמיך את הצליל הזה לבד כשמדברים</label>
            </section>
          )}
          <section className="panel">
            <h2><Mic />הקולות</h2>
            {tracks.map((t) => {
              const has = recordings.some((a) => a.meta?.track === t.id)
              const own = `voice:${t.id}:${t.voice}`
              return (
                <div key={t.id} className="nar-voice">
                  <div className="nar-voice-head">
                    <input key={t.name} defaultValue={t.name} maxLength={60} aria-label="שם הקריין" onBlur={(e) => {
                      const name = e.target.value.trim()
                      if (!name) e.target.value = t.name
                      else if (name !== t.name) editTrack(t.id, { name })
                    }} />
                    <button type="button" className={`track-btn${t.muted ? ' on' : ''}`} aria-pressed={t.muted} aria-label="השתקה" title="השתקה" onClick={() => editTrack(t.id, { muted: !t.muted })}>{t.muted ? <VolumeX /> : <Volume2 />}</button>
                    {tracks.length > 1 && <button type="button" className="track-btn" aria-label={`מחיקת ${t.name}`} title="מחיקה" onClick={() => void closeTrack(t)}><Trash2 /></button>}
                  </div>
                  <div className="nar-styles">
                    {VOICES.map((v) => (
                      <button key={v.key} type="button" className={t.voice === v.key ? 'on' : ''} aria-pressed={t.voice === v.key} title={v.hint} onClick={() => editTrack(t.id, { voice: v.key })}>{v.name}</button>
                    ))}
                  </div>
                  <p className="hint">{VOICES.find((v) => v.key === t.voice)?.hint}</p>
                  <button type="button" className="secondary" disabled={!has} onClick={() => {
                    const last = recordings.filter((a) => a.meta?.track === t.id).at(-1)
                    void listenTo(own, `/projects/${id}/tracks/${t.id}/voice-preview?voice=${t.voice}&take=${last?.id}`)
                  }}>{sample === own ? <><Pause />עצירה</> : <><Headphones />לשמוע אותי בקול הזה</>}</button>
                  <div className="nar-sliders">
                    <Slider label="עוצמה" value={t.volume} max={2} onChange={(volume) => editTrack(t.id, { volume })} format={(v) => `${Math.round(v * 100)}%`} />
                    <Slider label="צד" value={t.pan} min={-1} onChange={(pan) => editTrack(t.id, { pan })} right="ימין" left="שמאל" format={(v) => (Math.abs(v) < 0.03 ? 'אמצע' : v < 0 ? 'שמאל' : 'ימין')}
                      hint={tracks.length > 1 ? 'בשיחה בין דמויות, כדאי להעמיד כל אחת מעט בצד אחר.' : undefined} />
                  </div>
                </div>
              )
            })}
          </section>
          <section className="panel">
            <h2><Music2 />ספריית הצלילים</h2>
            <div className="segmented" role="group" aria-label="סוג הצלילים">
              {CATEGORIES.map((c) => <button key={c.key} type="button" className={category === c.key ? 'on' : ''} aria-pressed={category === c.key} onClick={() => setCategory(c.key)}>{c.name}</button>)}
            </div>
            <p className="hint">{CATEGORIES.find((c) => c.key === category)?.hint}</p>
            <div className="nar-sounds">
              {category === 'own' ? ownSounds.map((a) => (
                <div key={a.id}>
                  <button type="button" className="track-btn" aria-label={`האזנה ל${a.original_name}`} onClick={() => void listenTo(`asset:${a.id}`, a.data_url, 0.7)}>{sample === `asset:${a.id}` ? <Pause /> : <Play />}</button>
                  <span>{a.original_name}</span>
                  <button type="button" className="track-btn" aria-label={`מחיקת ${a.original_name}`} onClick={() => void deleteOwn(a)}><Trash2 /></button>
                  <button type="button" className="ghost" onClick={() => addSound(`asset:${a.id}`)}><Plus />הוספה</button>
                </div>
              )) : library.filter((s) => s.category === category).map((s) => (
                <div key={s.key}>
                  <button type="button" className="track-btn" aria-label={`האזנה ל${s.name}`} onClick={() => void listenTo(s.key, `/sounds/${s.key}/data`)}>{sample === s.key ? <Pause /> : <Play />}</button>
                  <span>{s.name}</span>
                  <button type="button" className="ghost" aria-label={`הוספת ${s.name}`} onClick={() => addSound(s.key)}><Plus />הוספה</button>
                </div>
              ))}
            </div>
            {category === 'own' && (
              <label className="secondary"><Upload />העלאת קובץ
                <input type="file" hidden accept=".mp3,.wav,.flac,.ogg" onChange={(e) => { void uploadOwn(e.target.files?.[0]); e.target.value = '' }} />
              </label>
            )}
          </section>
          <section className="panel">
            <h2><Wand2 />ליטוש אוטומטי</h2>
            <div className="nar-sliders">
              <Slider label="הנמכת הרקע בזמן דיבור" value={doc.ducking} onChange={(ducking) => edit({ ducking })} right="הרבה" left="בלי" hint="המוזיקה נחלשת כשמדברים וחוזרת בהפסקות." />
              <Slider label="עוצמת כל הצלילים" value={doc.sounds_volume} max={2} onChange={(sounds_volume) => edit({ sounds_volume })} format={(v) => `${Math.round(v * 100)}%`} hint="משנה יחד את כל המוזיקה והאפקטים." />
              <Slider label="ניקוי רעשים" value={doc.noise_reduction} onChange={(noise_reduction) => edit({ noise_reduction })} hint="מוריד זמזום של מזגן ומחשב. יותר מדי עלול לעמעם את הקול." />
              <Slider label="קיצור שתיקות" value={doc.longest_pause} max={5} step={0.1} onChange={(longest_pause) => edit({ longest_pause })} format={(v) => (v ? `עד ${v.toFixed(1)} שניות` : 'כבוי')} hint="שתיקה ארוכה מזה תתקצר. הצלילים זזים יחד עם הדיבור." />
            </div>
            <span className="field-label">עוצמת הקובץ</span>
            <div className="segmented" role="group" aria-label="עוצמת הקובץ">
              {([['calm', 'רגועה'], ['podcast', 'רגילה'], ['loud', 'חזקה']] as const).map(([k, name]) => (
                <button key={k} type="button" className={doc.loudness === k ? 'on' : ''} aria-pressed={doc.loudness === k} onClick={() => edit({ loudness: k })}>{name}</button>
              ))}
            </div>
          </section>
          <p className="hint">ההאזנה בציר הזמן היא טיוטה: שינויי הקול, הניקוי וקיצור השתיקות נשמעים בקובץ המוכן.</p>
          <button type="button" className="primary wide" disabled={rendering} onClick={() => void render()}><Sparkles />יצירת הקובץ המוכן</button>
        </>
      )}

      {step === 2 && (rendering ? (
        <section className="panel nar-wait" role="status">
          <Spinner />
          <p>{job?.message || 'מתחילים…'}</p>
          <div className="progress"><span style={{ width: `${(job?.progress ?? 0) * 100}%` }} /></div>
        </section>
      ) : !result ? (
        <section className="panel nar-wait">
          <p>עוד לא נוצר קובץ מוכן.</p>
          <button type="button" className="primary" onClick={() => void render()}><Sparkles />יצירת הקובץ המוכן</button>
        </section>
      ) : (
        <>
          {stale && (
            <section className="panel nar-stale" role="status">
              <p>עשיתם שינויים אחרי שהקובץ נוצר. הוא עדיין לא כולל אותם.</p>
              <button type="button" className="primary" onClick={() => void render()}><RotateCcw />עדכון הקובץ</button>
            </section>
          )}
          <section className="panel">
            <Waveform data={wave} position={resultAt} duration={result.duration} onSeek={(t) => { result.seek(t); setResultAt(t) }} />
            <div className="nar-bar">
              <button type="button" className="primary" onClick={() => { if (result.playing) result.pause(); else result.play(); setResultPlaying(result.playing) }}>{resultPlaying ? <Pause /> : <Play />}{resultPlaying ? 'עצירה' : 'האזנה'}</button>
              <time dir="ltr">{formatTime(resultAt)} / {formatTime(result.duration)}</time>
              <div className="ab-switch" role="group" aria-label="השוואה">
                {[false, true].map((v) => <button key={String(v)} type="button" className={after === v ? 'on' : ''} aria-pressed={after === v} onClick={() => { setAfter(v); result.setLevel(0, v ? 0 : 1); result.setLevel(1, v ? 1 : 0) }}>{v ? 'אחרי' : 'לפני'}</button>)}
              </div>
            </div>
          </section>
          <section className="panel">
            <h2><Download />שמירה במחשב</h2>
            <div className="hero-actions">
              <button type="button" className="primary" disabled={!!exporting} onClick={() => void exportFile('mp3')}>{exporting === 'mp3' ? <Spinner /> : <Download />}MP3, לשליחה</button>
              <button type="button" className="secondary" disabled={!!exporting} onClick={() => void exportFile('wav')}>{exporting === 'wav' ? <Spinner /> : <FileAudio />}WAV, איכות מלאה</button>
              <button type="button" className="ghost" onClick={() => go(1)}><Pencil />שינוי קולות ואפקטים</button>
            </div>
          </section>
          {report?.fixes && (
            <section className="panel">
              <h2><Lightbulb />מה עשינו</h2>
              <ul>{report.fixes.map((f) => <li key={f}>{f}</li>)}</ul>
              {report.tips.length > 0 && <><h2>להקלטה הבאה</h2><ul>{report.tips.map((t) => <li key={t}>{t}</li>)}</ul></>}
            </section>
          )}
        </>
      ))}
    </div>
  )
}
