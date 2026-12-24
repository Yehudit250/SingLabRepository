import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { AlertTriangle, ArrowLeft, Download, Layers, Mic, Pause, Play, Timer, Wand2, ImageIcon } from 'lucide-react'
import { api, downloadExport, fetchBytes, notify, pollJob, type Job, type ProjectDetail } from '../api'
import { decode, MultiPlayer, peaks } from '../audio/engine'
import { CoverPicker, Header, Spinner, Stepper, TimeField, Waveform } from '../components'
import { SongKey } from '../songkey'
import { WaitingRoom } from '../waiting'
import { entryDescription, formatPrecise, formatTime } from '../format'

export default function Backing() {
  const { id } = useParams()
  const nav = useNavigate()
  const [project, setProject] = useState<ProjectDetail | null>(null)
  const [job, setJob] = useState<Job | null>(null)
  const [wave, setWave] = useState<Float32Array | null>(null)
  const [ready, setReady] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [guide, setGuide] = useState(false)
  const [pos, setPos] = useState(0)
  const [length, setLength] = useState(0)
  const [exporting, setExporting] = useState('')
  const [waiting, setWaiting] = useState(false) // the backing was made during this visit
  const [practising, setPractising] = useState(false) // in the middle of an activity: it is not closed by itself
  const player = useRef<MultiPlayer | null>(null)

  const loadAudio = useCallback(async (p: ProjectDetail) => {
    const backing = p.assets.find((a) => a.kind === 'backing')
    const guideAsset = p.assets.find((a) => a.kind === 'guide')
    if (!backing) return
    const buffers = [await decode(await fetchBytes(backing.data_url))]
    if (guideAsset) buffers.push(await decode(await fetchBytes(guideAsset.data_url)))
    player.current?.dispose()
    const pl = new MultiPlayer(buffers, [1, 0])
    pl.onEnded = () => setPlaying(false)
    player.current = pl
    setLength(pl.duration)
    setWave(peaks(buffers[0], 900))
    setReady(true)
  }, [])

  useEffect(() => {
    const abort = new AbortController()
    const run = async () => {
      let p = await api<ProjectDetail>(`/projects/${id}`)
      setProject(p)
      const last = p.latest_job
      if (last?.kind === 'separate' && (last.status === 'queued' || last.status === 'running')) {
        setWaiting(true)
        const done = await pollJob(last.id, setJob, abort.signal)
        if (done.status !== 'completed') return
        p = await api<ProjectDetail>(`/projects/${id}`)
        setProject(p)
      } else if (last?.kind === 'separate' && last.status === 'failed') {
        setJob(last)
        return
      }
      setJob(null)
      await loadAudio(p)
    }
    run().catch((e) => { if ((e as Error).name !== 'AbortError') notify((e as Error).message, 'error') })
    return () => { abort.abort(); player.current?.dispose() }
  }, [id, loadAudio])

  useEffect(() => {
    if (!playing) return
    let frame = 0
    const tick = () => { setPos(player.current?.position ?? 0); frame = requestAnimationFrame(tick) }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [playing])

  const toggle = () => {
    const p = player.current
    if (!p) return
    if (p.playing) { p.pause(); setPlaying(false) } else { p.play(); setPlaying(true) }
  }
  const playFrom = (t: number) => {
    player.current?.play(Math.max(0, t))
    setPlaying(true)
  }
  const seek = (t: number) => { player.current?.seek(t); setPos(t) }
  const toggleGuide = () => {
    const next = !guide
    setGuide(next)
    player.current?.setLevel(1, next ? 0.7 : 0)
  }
  const fixEntry = async (start: number) => {
    try {
      await api(`/projects/${id}/vocal-entry`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ start }) })
      setProject(await api<ProjectDetail>(`/projects/${id}`))
    } catch (e) {
      notify((e as Error).message, 'error')
    }
  }
  const exportFile = async (format: 'mp3' | 'wav') => {
    setExporting(format)
    try {
      await downloadExport(id!, format, 'backing')
      notify('הפלייבק נשמר במחשב')
    } catch (e) {
      notify((e as Error).message, 'error')
    } finally {
      setExporting('')
    }
  }

  const analysis = project?.analysis
  const entry = analysis?.vocal_entry
  const duration = length || analysis?.duration || 0
  const hasGuide = project?.assets.some((a) => a.kind === 'guide')

  const working = !!job && job.status !== 'completed'
  const rekeyed = (p: ProjectDetail) => {
    setPlaying(false)
    player.current?.pause()
    setReady(false)
    setGuide(false)
    setPos(0)
    setProject(p)
    loadAudio(p).catch((e) => notify((e as Error).message, 'error'))
  }

  if (job && job.status === 'failed') {
    return (
      <div className="narrow">
        <Header eyebrow="יצירת פלייבק" title={project?.name ?? ''} />
        <section className="panel rejected">
          <AlertTriangle />
          <h2>יצירת הפלייבק נכשלה</h2>
          <p>{job.error}</p>
          <button className="primary" onClick={() => nav('/new?from=song')}>ניסיון עם קובץ אחר</button>
        </section>
      </div>
    )
  }

  return (
    <>
      <Header eyebrow="הפלייבק שלך" title={project?.name ?? 'טוען…'}>
        {ready && !working && (
          <div className="header-actions">
            <button className="secondary" onClick={() => nav(`/project/${id}/arrange`)}><Layers />מבנה, קיצור והארכה</button>
            <button className="primary" onClick={() => nav(`/project/${id}/record`)}><Mic />המשך להקלטה<ArrowLeft /></button>
          </div>
        )}
      </Header>
      <Stepper current={0} />

      {working || (waiting && practising) ? (
        <div className="waiting-layout">
        {!working ? (
          <section className="panel waiting-ready" role="status">
            <h2>הפלייבק מוכן!</h2>
            <button className="primary" onClick={() => { setWaiting(false); setPractising(false) }}>להאזנה לפלייבק<ArrowLeft /></button>
          </section>
        ) : (
        <section className="panel process-panel">
          <h2><Wand2 />יוצרים פלייבק מהשיר</h2>
          <div className="progress big"><span style={{ width: `${job!.progress * 100}%` }} /></div>
          <p className="process-message"><Spinner /> {job!.message}</p>
          <p className="hint">האתר מפריד את קול הזמר ומשאיר את הנגינה. זה לוקח כמה דקות, ואפשר לצאת מהדף ולחזור.</p>
        </section>
        )}
        <WaitingRoom onBusy={setPractising} />
        </div>
      ) : (
        <div className="backing-layout">
          {entry ? (
            <section className="entry-card">
              <Timer />
              <div>
                <p>מתחילים לשיר בשנייה</p>
                <div className="entry-time" dir="ltr">{formatPrecise(entry.start)}</div>
                <p>{entryDescription(entry.beats_before)}{analysis?.tempo.bpm ? ` · קצב ${Math.round(analysis.tempo.bpm)}` : ''}</p>
              </div>
            </section>
          ) : analysis ? (
            <section className="entry-card">
              <AlertTriangle />
              <div><p>לא זיהינו שירה בקובץ. ייתכן שהוא כבר פלייבק, ואפשר להמשיך להקלטה כרגיל.</p></div>
            </section>
          ) : null}

          {ready && analysis && (
            <section className="panel entry-fix">
              <span>הכניסה לא מדויקת? מתחילים לשיר ב־</span>
              <TimeField label="תחילת השירה" value={entry?.start ?? 0} max={Math.max(0, duration - 2)} onChange={(t) => void fixEntry(t)} />
              <button type="button" className="ghost" onClick={() => void fixEntry(Math.round((player.current?.position ?? pos) * 100) / 100)}><Timer />בדיוק כאן, במקום שמתנגן</button>
            </section>
          )}
          {analysis?.source?.engine === 'classic' && (
            <section className="panel entry-fix" role="status"><AlertTriangle /><span>ההפרדה המלאה לא הצליחה לפעול בשרת, ולכן השתמשנו בשיטה פשוטה יותר והזמר עלול להישמע. כדאי להעלות את השיר שוב מאוחר יותר.</span></section>
          )}
          {analysis?.source?.stereo === false && analysis.source.engine !== 'model' && (
            <section className="panel entry-fix" role="status"><AlertTriangle /><span>השיר הוקלט במונו (אותו צליל בימין ובשמאל), ולכן ההפרדה חלשה יותר והזמר עלול להישמע. עדיף קובץ סטריאו או פלייבק מוכן.</span></section>
          )}
          <section className="player-card">
            {ready ? (
              <>
                <Waveform data={wave} position={pos} duration={duration} chords={analysis?.chords} sections={entry?.sections} parts={analysis?.structure} onSeek={seek} height={110} />
                <div className="player-row">
                  <button className="round big" onClick={toggle} aria-label={playing ? 'השהיה' : 'ניגון'}>{playing ? <Pause /> : <Play />}</button>
                  <span className="time" dir="ltr">{formatTime(pos)} / {formatTime(duration)}</span>
                  {hasGuide && (
                    <label className="toggle">
                      <input type="checkbox" checked={guide} onChange={toggleGuide} />
                      להשמיע גם את הקול המקורי, בשקט (קול מנחה)
                    </label>
                  )}
                </div>
              </>
            ) : <div className="loading-row"><Spinner />טוענים את הפלייבק…</div>}
            {analysis && (
              <div className="song-facts">
                <span>סולם <b dir="ltr">{analysis.key.name}</b></span>
                {analysis.tempo.bpm && <span>קצב <b>{Math.round(analysis.tempo.bpm)} BPM</b></span>}
              </div>
            )}
          </section>

          {ready && project && analysis && <SongKey project={project} onChanged={rekeyed} />}

          <div className="result-grid">
            {entry && entry.sections.length > 0 && (
              <section className="panel">
                <h2><Mic />מתי שרים</h2>
                <ul className="sections-list">
                  {entry.sections.map((s, i) => (
                    <li key={i}>
                      <span>{i === 0 ? 'כניסה ראשונה' : `כניסה ${i + 1}`}</span>
                      <b dir="ltr">{formatPrecise(s.start)}</b>
                      <span dir="ltr">עד {formatTime(s.end)}</span>
                      <button onClick={() => playFrom(s.start - 3)}><Play />3 שניות לפני</button>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {project && (
              <section className="panel">
                <h2><ImageIcon />עטיפת השיר</h2>
                <CoverPicker project={project} onChange={(c) => setProject((p) => (p ? { ...p, cover_url: c.cover_url } : p))} />
              </section>
            )}
            <section className="panel export">
              <h2><Download />הורדת הפלייבק</h2>
              <div className="export-actions">
                <button className="primary" onClick={() => exportFile('mp3')} disabled={!!exporting || !ready}>{exporting === 'mp3' ? <Spinner /> : <Download />}MP3</button>
                <button className="secondary" onClick={() => exportFile('wav')} disabled={!!exporting || !ready}>{exporting === 'wav' ? <Spinner /> : <Download />}WAV (איכות מלאה)</button>
              </div>
            </section>
          </div>
        </div>
      )}
    </>
  )
}
