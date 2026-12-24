import { useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { AlertTriangle, Check, Mic, RotateCcw } from 'lucide-react'
import { api, pollJob, postJson, type Job, type ProjectDetail } from '../api'
import { Header, Spinner, Stepper } from '../components'
import { WaitingRoom } from '../waiting'

const STAGES: [string, string][] = [
  ['בדיקת איכות', 'בדיקת איכות ההקלטה'],
  ['יישור לפלייבק', 'יישור ההקלטה לפלייבק'],
  ['ניקוי', 'ניקוי רעשים, הד ודליפת פלייבק'],
  ['יישור תזמון', 'יישור התזמון לקצב'],
  ['גובה צליל', 'זיהוי גובה הצליל'],
  ['תיקון זיופים', 'תיקון זיופים לפי הסולם והאקורדים'],
  ['הרמוניה', 'יצירת הרמוניות מהקול שלך'],
  ['מיקס', 'מיקס סופי'],
]

function stageIndex(message: string | null): number {
  if (!message) return -1
  if (message === 'הסתיים') return STAGES.length
  const map: [string, number][] = [['בדיקת איכות', 0], ['יישור לפלייבק', 1], ['ניקוי', 2], ['יישור תזמון', 3],
    ['זיהוי גובה', 4], ['תיקון זיופים', 5], ['הרמוניה', 6], ['מיקס', 7]]
  return map.find(([k]) => message.includes(k))?.[1] ?? -1
}

/** Second voices that were really recorded replace the automatic one, unless the user already chose otherwise. */
function firstSettings(project: ProjectDetail) {
  const processed = project.assets.some((a) => a.kind === 'out:mix')
  const recorded = project.tracks.some((t) => t.role === 'harmony' && project.assets.some((a) => a.meta?.track === t.id))
  return !processed && recorded ? { ...project.settings, harmony_voices: 0 } : project.settings
}

export default function Process() {
  const { id } = useParams()
  const nav = useNavigate()
  const [job, setJob] = useState<Job | null>(null)
  const [error, setError] = useState('')
  const [ready, setReady] = useState(false)
  const [practising, setPractising] = useState(false)
  const jobPromise = useRef<Promise<Job> | null>(null)

  useEffect(() => {
    const abort = new AbortController()
    // Created once per page visit (the ref survives React's dev double-mount), polled by each mount.
    jobPromise.current ??= (async () => {
      const project = await api<ProjectDetail>(`/projects/${id}`)
      const last = project.latest_job
      // Resume a job that is still running instead of starting a new one.
      return last && last.kind === 'process' && (last.status === 'queued' || last.status === 'running')
        ? last
        : postJson<Job>(`/projects/${id}/process`, firstSettings(project))
    })()
    const run = async () => {
      try {
        const current = await jobPromise.current!
        const done = await pollJob(current.id, setJob, abort.signal)
        if (done.status === 'completed') setTimeout(() => setReady(true), 700)
      } catch (e) {
        if ((e as Error).name !== 'AbortError') setError((e as Error).message)
      }
    }
    void run()
    return () => abort.abort()
  }, [id, nav])

  // Not in the middle of an activity: then the user decides when to go on.
  useEffect(() => { if (ready && !practising) nav(`/project/${id}/result`) }, [ready, practising, nav, id])

  const current = stageIndex(job?.message ?? null)
  const quality = job?.status === 'rejected' ? job.result?.quality : null

  return (
    <>
      <Header eyebrow="עיבוד" title="משפרים את השיר" />
      <Stepper current={2} />
      <div className="narrow">
        {quality ? (
          <section className="panel rejected">
            <AlertTriangle />
            <h2>ההקלטה לא מספיק טובה לעיבוד</h2>
            <p>כדי לא להחזיר לך תוצאה שלא תהיה מרוצה ממנה, עצרנו כאן. זה מה שמצאנו:</p>
            <ul>{quality.problems.map((p) => <li key={p}>{p}</li>)}</ul>
            <h3>איך לשפר</h3>
            <ul>{quality.tips.map((t) => <li key={t}>{t}</li>)}</ul>
            <button className="primary" onClick={() => nav(`/project/${id}/record`)}><Mic />הקלטה מחדש</button>
          </section>
        ) : error || job?.status === 'failed' ? (
          <section className="panel rejected">
            <AlertTriangle />
            <h2>העיבוד נכשל</h2>
            <p>{error || job?.error}</p>
            <button className="primary" onClick={() => location.reload()}><RotateCcw />ניסיון חוזר</button>
          </section>
        ) : (
          <>
          {ready && (
            <section className="panel waiting-ready" role="status">
              <h2>השיר מוכן!</h2>
              <button className="primary" onClick={() => setPractising(false)}>לתוצאה</button>
            </section>
          )}
          <section className="panel process-panel">
            <div className="progress big"><span style={{ width: `${(job?.progress ?? 0) * 100}%` }} /></div>
            <p className="process-message">{job?.message ?? 'מתחילים…'}</p>
            {STAGES.map(([key, label], i) => (
              <div key={key} className={`process-row ${i === current ? 'active' : ''} ${i < current ? 'done' : ''}`}>
                <div>{i < current ? <Check /> : i === current ? <Spinner /> : i + 1}</div>
                <span>{label}</span>
              </div>
            ))}
          </section>
          <WaitingRoom onBusy={setPractising} />
          </>
        )}
      </div>
    </>
  )
}
