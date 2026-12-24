import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { Copy, Download, GraduationCap, Layers, Lightbulb, Mic, Pause, Play, RotateCcw, SlidersHorizontal, Users, Wand2, ImageIcon } from 'lucide-react'
import { api, downloadExport, fetchBytes, notify, pollJob, postJson, type Job, type ProcessResult, type Project, type ProjectDetail, type Settings, type Track } from '../api'
import { decode, MultiPlayer, peaks } from '../audio/engine'
import { EffectsRack } from '../effects'
import { CoverPicker, Header, Slider, Spinner, Stepper, Waveform } from '../components'
import { formatTime } from '../format'
import { RangePicker } from '../ranges'
import { FillEditor } from '../fill'
import { TrackRow, useTracks } from '../tracks'

export default function Result() {
  const { id } = useParams()
  const nav = useNavigate()
  const [project, setProject] = useState<ProjectDetail | null>(null)
  const [report, setReport] = useState<ProcessResult | null>(null)
  const [settings, setSettings] = useState<Settings | null>(null)
  const [applied, setApplied] = useState<Settings | null>(null)
  const [wave, setWave] = useState<Float32Array | null>(null)
  const [ready, setReady] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [after, setAfter] = useState(true)
  const [pos, setPos] = useState(0)
  const [duration, setDuration] = useState(0)
  const [busy, setBusy] = useState<Job | null>(null)
  const [exporting, setExporting] = useState('')
  const [restarting, setRestarting] = useState(false)
  const [tracks, setTracks] = useState<Track[]>([])
  const { update: updateTrack, flush: flushTracks } = useTracks(id, setTracks)
  const player = useRef<MultiPlayer | null>(null)
  const afterRef = useRef(true)

  const load = useCallback(async () => {
    const p = await api<ProjectDetail>(`/projects/${id}`)
    setProject(p)
    setTracks(p.tracks)
    setSettings(p.settings)
    setApplied(p.settings)
    const job = p.latest_job
    if (job?.kind === 'process' && (job.status === 'queued' || job.status === 'running')) {
      nav(`/project/${id}/process`)
      return
    }
    if ((job?.kind === 'process' || job?.kind === 'remix') && job.status === 'completed') setReport(job.result)
    const mix = p.assets.find((a) => a.kind === 'out:mix')
    const before = p.assets.find((a) => a.kind === 'out:before')
    if (!mix || !before) {
      nav(`/project/${id}/${p.assets.some((a) => a.kind === 'recording') ? 'process' : 'record'}`)
      return
    }
    const [mixBuf, beforeBuf] = await Promise.all([decode(await fetchBytes(mix.data_url)), decode(await fetchBytes(before.data_url))])
    player.current?.dispose()
    const pl = new MultiPlayer([beforeBuf, mixBuf], afterRef.current ? [0, 1] : [1, 0])
    pl.onEnded = () => setPlaying(false)
    player.current = pl
    setDuration(pl.duration)
    setWave(peaks(mixBuf, 900))
    setPos(0)
    setPlaying(false)
    setReady(true)
  }, [id, nav])

  useEffect(() => {
    load().catch((e) => notify((e as Error).message, 'error'))
    return () => player.current?.dispose()
  }, [load])

  useEffect(() => {
    if (!playing) return
    let frame = 0
    const tick = () => {
      setPos(player.current?.position ?? 0)
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [playing])

  const toggle = () => {
    const p = player.current
    if (!p) return
    if (p.playing) { p.pause(); setPlaying(false) } else { p.play(); setPlaying(true) }
  }

  const setAB = (value: boolean) => {
    afterRef.current = value
    setAfter(value)
    player.current?.setLevel(0, value ? 0 : 1)
    player.current?.setLevel(1, value ? 1 : 0)
  }

  const seek = (t: number) => {
    player.current?.seek(t)
    setPos(t)
  }

  const listen = (t: number) => {
    if (!player.current) return
    player.current.play(t)
    setPos(t)
    setPlaying(true)
  }

  const reprocess = async () => {
    if (!settings) return
    player.current?.pause()
    setPlaying(false)
    try {
      await flushTracks()
      const job = await postJson<Job>(`/projects/${id}/process`, settings)
      setBusy(job)
      setReady(false)
      const done = await pollJob(job.id, setBusy)
      if (done.status === 'completed') {
        await load()
        notify('התוצאה עודכנה')
      } else if (done.status === 'rejected') {
        nav(`/project/${id}/process`)
      } else {
        notify(done.error || 'העיבוד נכשל', 'error')
      }
    } catch (e) {
      notify((e as Error).message, 'error')
    } finally {
      setBusy(null)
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

  const startOver = async () => {
    player.current?.pause()
    setPlaying(false)
    setRestarting(true)
    try {
      const fresh = await postJson<Project>(`/projects/${id}/restart`, {})
      notify('מתחילים מחדש עם אותו פלייבק. השיר המוכן נשמר ב"השירים שלי"')
      nav(`/project/${fresh.id}/record`)
    } catch (e) {
      notify((e as Error).message, 'error')
      setRestarting(false)
    }
  }

  const inviteLink = `${location.origin}/join/${id}`
  const copyInvite = async () => {
    try {
      await navigator.clipboard.writeText(inviteLink)
      notify('הקישור הועתק. שלחו אותו לחברים שישירו איתכם')
    } catch {
      prompt('העתיקו את הקישור:', inviteLink)
    }
  }

  const set = <K extends keyof Settings>(key: K) => (v: Settings[K]) => setSettings((s) => (s ? { ...s, [key]: v } : s))
  const dirty = !!settings && !!applied && JSON.stringify(settings) !== JSON.stringify(applied)
  const analysis = project?.analysis
  const recorded = tracks.filter((t) => project?.assets.some((a) => a.meta?.track === t.id))
  const hasStructure = !!analysis?.structure?.some((p) => p.kind === 'chorus' || p.kind === 'verse')

  return (
    <>
      <Header eyebrow="השיר המוכן" title={project?.name ?? 'טוען…'}>
        <button className="secondary" onClick={() => nav(`/project/${id}/record`)}><Mic />ערוצים והקלטות</button>
        <button className="secondary" onClick={startOver} disabled={restarting || !!busy || !ready} title="אותו פלייבק, בלי ההקלטות. השיר המוכן נשאר שמור">
          {restarting ? <Spinner /> : <RotateCcw />}להתחיל מהתחלה
        </button>
      </Header>
      <Stepper current={3} />

      <section className="player-card">
        <div className="ab-switch" role="group" aria-label="השוואה">
          <button className={!after ? 'on' : ''} onClick={() => setAB(false)}>לפני</button>
          <button className={after ? 'on' : ''} onClick={() => setAB(true)}>אחרי</button>
        </div>
        {ready ? (
          <>
            <Waveform data={wave} position={pos} duration={duration} chords={analysis?.chords} parts={analysis?.structure} onSeek={seek} height={120} />
            <div className="player-row">
              <button className="round big" onClick={toggle} aria-label={playing ? 'השהיה' : 'ניגון'}>{playing ? <Pause /> : <Play />}</button>
              <span className="time" dir="ltr">{formatTime(pos)} / {formatTime(duration)}</span>
              <span className="ab-hint">{after ? 'שומעים את השיר המעובד' : 'שומעים את ההקלטה המקורית, בלי עיבוד'}</span>
            </div>
          </>
        ) : (
          <div className="loading-row"><Spinner />טוענים את השיר…</div>
        )}
        {analysis && (
          <div className="song-facts">
            <span>סולם <b dir="ltr">{analysis.key.name}</b></span>
            {analysis.tempo.bpm && <span>קצב <b>{Math.round(analysis.tempo.bpm)} BPM</b></span>}
            <span>אקורדים <b dir="ltr">{[...new Set(analysis.chords.filter((c) => c.name !== 'N').map((c) => c.name))].slice(0, 8).join(' · ')}</b></span>
          </div>
        )}
      </section>

      {settings && (
        <EffectsRack settings={settings} onChange={(patch) => setSettings((s) => (s ? { ...s, ...patch } : s))}
          onApply={reprocess} dirty={dirty}
          busy={busy ? `${busy.kind === 'remix' ? 'מעדכנים אפקטים' : busy.message ?? 'מעבדים'}… ${Math.round(busy.progress * 100)}%` : null} />
      )}

      {recorded.length > 0 && (
        <section className="panel mixer">
          <h2><Layers />ערוצים</h2>
          <div className="tracks">
            {recorded.map((t) => <TrackRow key={t.id} track={t} disabled={!!busy} onUpdate={(patch) => updateTrack(t.id, patch)} />)}
          </div>
          <div className="rack-foot">
            <p>שינוי עוצמה, מיקום או השתקה מתעדכן תוך שניות. שינוי סוג הערוץ או תיקון הזיופים דורש עיבוד מלא.</p>
            <button className="primary" onClick={reprocess} disabled={!!busy}>{busy ? <Spinner /> : <Wand2 />}עדכון המיקס</button>
          </div>
        </section>
      )}

      <div className="result-grid">
        <section className="panel controls">
          <h2><SlidersHorizontal />התאמה אישית</h2>
          {settings && (
            <>
              <Slider label="עוצמת תיקון הזיופים" value={settings.tune_strength} onChange={set('tune_strength')} left="בלי תיקון" right="תיקון מלא" hint="מקרב כל צליל לצליל הנכון בסולם של השיר. 60% עד 80% נשמע נקי ועדיין טבעי." />
              <Slider label="אופי התיקון" value={settings.tune_speed} onChange={set('tune_speed')} left="טבעי" right="חד" format={(v) => (v < 0.35 ? 'טבעי' : v < 0.7 ? 'מאוזן' : 'חד')} hint="כמה מהר הקול מגיע לצליל הנכון. חד מדי נשמע ממוחשב." />
              <Slider label="יישור לקצב" value={settings.timing_strength} onChange={set('timing_strength')} hint="מזיז משפטים שנכנסו מוקדם או מאוחר, כדי שיישבו על הפעמה." />
              <Slider label="ניקוי רעשים והד" value={settings.noise_reduction} onChange={set('noise_reduction')} hint="מסיר רעש רקע, הד של החדר ופלייבק שדלף למיקרופון. אם הקול נשמע עמום, כדאי להוריד." />
              <div className="slider">
                <div className="slider-head"><span>קולות שניים (הרמוניה)</span></div>
                <p className="slider-hint">קול נוסף שנוצר מהקול הראשי, ושר צליל אחר שמתאים לאקורד.</p>
                <div className="segmented">
                  {[0, 1, 2].map((n) => (
                    <button key={n} className={settings.harmony_voices === n ? 'on' : ''} onClick={() => set('harmony_voices')(n)}>
                      {n === 0 ? 'בלי' : n === 1 ? 'קול אחד' : 'שני קולות'}
                    </button>
                  ))}
                </div>
              </div>
              {settings.harmony_voices > 0 && (
                <>
                  <Slider label="עוצמת ההרמוניה" value={settings.harmony_volume} onChange={set('harmony_volume')} />
                  <RangePicker label="איפה תישמע ההרמוניה" value={settings.harmony_ranges} onChange={set('harmony_ranges')} parts={analysis?.structure ?? []} duration={duration} position={pos} />
                </>
              )}
              <div className="slider">
                <div className="slider-head"><span>מקהלה: הכפלת הקול באותו מקום</span></div>
                <p className="slider-hint">עותקים של הקול באותה מנגינה, עם הבדלים קטנים, כאילו שרים כמה אנשים.</p>
                <div className="segmented">
                  {[0, 4, 8].map((n) => (
                    <button key={n} className={settings.choir_voices === n ? 'on' : ''} onClick={() => set('choir_voices')(n)}>
                      {n === 0 ? 'כבוי' : `${n} קולות`}
                    </button>
                  ))}
                </div>
              </div>
              {settings.choir_voices > 0 && (
                <>
                  <Slider label="עוצמת המקהלה" value={settings.choir_volume} onChange={set('choir_volume')} />
                  <RangePicker label="איפה תישמע המקהלה" value={settings.choir_ranges} onChange={set('choir_ranges')} parts={analysis?.structure ?? []} duration={duration} position={pos} />
                </>
              )}
              {hasStructure && (
                <div className="slider">
                  <div className="slider-head"><span>השלמת בתים ופזמונים שלא הוקלטו</span></div>
                  <div className="segmented">
                    {([['all', 'בתים ופזמונים'], ['chorus', 'רק פזמונים'], ['off', 'בלי השלמה']] as const).map(([v, label]) => (
                      <button key={v} className={settings.fill_sections === v ? 'on' : ''} onClick={() => set('fill_sections')(v)}>{label}</button>
                    ))}
                  </div>
                </div>
              )}
              {hasStructure && (
                <FillEditor parts={analysis!.structure!} value={settings.fill_overrides} onChange={set('fill_overrides')} onListen={listen}
                  filled={report?.singers.flatMap((s) => s.filled ?? []) ?? []} editLink={`/project/${id}/arrange`} />
              )}
              <Slider label="הקול מול הפלייבק" value={settings.vocal_db} onChange={set('vocal_db')} min={-6} max={6} step={0.5} format={(v) => `${v > 0 ? '+' : ''}${v} dB`} left="פלייבק חזק" right="קול חזק" />
              <button className="primary wide" onClick={reprocess} disabled={!!busy}>
                {busy ? <><Spinner />{busy.message ?? 'מעבדים…'} {Math.round(busy.progress * 100)}%</> : <><Wand2 />עדכון התוצאה</>}
              </button>
            </>
          )}
        </section>

        <div className="side-stack">
          {project && (
            <section className="panel">
              <h2><ImageIcon />עטיפת השיר</h2>
              <CoverPicker project={project} onChange={(c) => setProject((p) => (p ? { ...p, cover_url: c.cover_url } : p))} />
            </section>
          )}
          <section className="panel export">
            <h2><Download />הורדת השיר</h2>
            <div className="export-actions">
              <button className="primary" onClick={() => exportFile('mp3')} disabled={!!exporting || !ready}>{exporting === 'mp3' ? <Spinner /> : <Download />}MP3</button>
              <button className="secondary" onClick={() => exportFile('wav')} disabled={!!exporting || !ready}>{exporting === 'wav' ? <Spinner /> : <Download />}WAV (איכות מלאה)</button>
            </div>
          </section>

          {report && (
            <section className="panel report">
              <h2><GraduationCap />מה תיקנו</h2>
              <ul className="checks">{report.fixes.map((f) => <li key={f}>{f}</li>)}</ul>
              <h2><Lightbulb />לפעם הבאה</h2>
              <ul className="tips-list">{report.tips.map((t) => <li key={t}>{t}</li>)}</ul>
              <p className="cost">זמן עיבוד: {report.cost.compute_seconds} שניות לשיר של {formatTime(report.cost.song_seconds)}</p>
            </section>
          )}

          <section className="panel invite">
            <h2><Users />שרים יחד</h2>
            <p>שלחו את הקישור לחברים. כל אחד מקליט אצלו ומקבל ערוץ משלו, ואחרי שהקליטו לוחצים "עדכון התוצאה" כדי לאחד את כל הקולות.</p>
            <div className="invite-row">
              <input readOnly value={inviteLink} dir="ltr" onFocus={(e) => e.target.select()} />
              <button className="secondary" onClick={copyInvite}><Copy />העתקה</button>
            </div>
          </section>
        </div>
      </div>
    </>
  )
}
