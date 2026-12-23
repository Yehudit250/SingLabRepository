import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowLeft, BookOpen, Disc3, Music2, Upload, Wand2, X } from 'lucide-react'
import { api, notify, postJson, upload, type Asset, type Config, type Job, type Project } from '../api'
import { decode, peaks } from '../audio/engine'
import { Header, Stepper, Waveform} from '../components'
import { formatTime } from '../format'

const ALLOWED = /\.(mp3|wav|flac|ogg)$/i

export default function NewSong() {
  const nav = useNavigate()
  const [params, setParams] = useSearchParams()
  const fromSong = params.get('from') === 'song'
  const spoken = params.get('from') === 'voice'
  const [config, setConfig] = useState<Config | null>(null)
  const [name, setName] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [wave, setWave] = useState<Float32Array | null>(null)
  const [length, setLength] = useState(0)
  const [progress, setProgress] = useState(-1)
  const [drag, setDrag] = useState(false)

  useEffect(() => { api<Config>('/config').then(setConfig).catch(() => undefined) }, [])

  const pick = async (f?: File) => {
    if (!f) return
    const maxMb = config?.max_upload_mb ?? 100
    if (!ALLOWED.test(f.name)) return notify('יש לבחור קובץ MP3, WAV, FLAC או OGG', 'error')
    if (f.size > maxMb * 1024 * 1024) return notify(`הקובץ גדול מ־${maxMb}MB`, 'error')
    try {
      const buffer = await decode(await f.arrayBuffer())
      const max = config?.max_song_seconds ?? 420
      if (buffer.duration > max) return notify(`השיר ארוך מ־${Math.floor(max / 60)} דקות. אפשר לקצר אותו ולנסות שוב`, 'error')
      setLength(buffer.duration)
      setWave(peaks(buffer, 600))
    } catch {
      return notify('לא הצלחנו לקרוא את הקובץ', 'error')
    }
    setFile(f)
    if (!name) setName(f.name.replace(/\.[^.]+$/, ''))
  }

  const save = async () => {
    if (!name.trim()) return notify(spoken ? 'יש לתת שם לקריינות' : 'יש לתת שם לשיר', 'error')
    if (spoken) {
      setProgress(0)
      try {
        return nav(`/narration/${(await postJson<Project>('/projects', { name: name.trim(), kind: 'narration' })).id}`)
      } catch (e) {
        setProgress(-1)
        return notify((e as Error).message, 'error')
      }
    }
    if (!file) return notify(fromSong ? 'יש לבחור שיר' : 'יש לבחור פלייבק', 'error')
    try {
      setProgress(0)
      const project = await postJson<Project>('/projects', { name: name.trim() })
      const form = new FormData()
      form.append('file', file)
      if (fromSong) {
        await upload<Job>(`/projects/${project.id}/song`, form, setProgress)
        nav(`/project/${project.id}/backing`)
      } else {
        await upload<Asset>(`/projects/${project.id}/backing`, form, setProgress)
        nav(`/project/${project.id}/record`)
      }
    } catch (e) {
      setProgress(-1)
      notify((e as Error).message || 'ההעלאה נכשלה', 'error')
    }
  }

  return (
    <>
      <Header eyebrow={spoken ? 'קריינות חדשה' : 'שיר חדש'} title={spoken ? 'קריינות: מקליטים מיד' : fromSong ? 'יוצרים פלייבק משיר' : 'מעלים את הפלייבק'} />
      {!spoken && <Stepper current={0} />}
      <div className="narrow">
        <div className="mode-switch" role="tablist">
          <button role="tab" className={!fromSong && !spoken ? 'on' : ''} onClick={() => setParams({})}>
            <strong><Disc3 />יש לי פלייבק</strong>
            קובץ נגינה בלי שירה
          </button>
          <button role="tab" className={fromSong ? 'on' : ''}
            onClick={() => setParams({ from: 'song' })}>
            <strong><Wand2 />יש לי שיר מקורי</strong>
            ננמיך ממנו את הזמר, ונסמן מתי להתחיל לשיר
          </button>
          <button role="tab" className={spoken ? 'on' : ''} onClick={() => setParams({ from: 'voice' })}>
            <strong><BookOpen />קריינות</strong>
            סיפור, פודקאסט, שיעור או הודעה. בלי פלייבק
          </button>
        </div>
        <section className="panel">
          <label className="field-label" htmlFor="song-name">{spoken ? 'שם הקריינות' : 'שם השיר'}</label>
          <input id="song-name" value={name} onChange={(e) => setName(e.target.value)} placeholder={spoken ? 'לדוגמה: סיפור לפני השינה' : 'לדוגמה: שיר לשבת'} maxLength={160} />
        </section>
        {!spoken && <section
          className={`dropzone ${drag ? 'drag' : ''}`}
          onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); void pick(e.dataTransfer.files[0]) }}
        >
          {file ? (
            <>
              <div className="file-ready">
                <Music2 />
                <div><strong>{file.name}</strong><span>{formatTime(length)} · {(file.size / 1048576).toFixed(1)}MB</span></div>
                <button aria-label="הסרה" onClick={() => { setFile(null); setWave(null) }}><X /></button>
              </div>
              <Waveform data={wave} height={70} />
            </>
          ) : (
            <>
              <div className="upload-icon"><Upload /></div>
              <h3>{fromSong ? 'גוררים לכאן את השיר המקורי' : 'גוררים לכאן את הפלייבק'}</h3>
              <p>MP3, WAV, FLAC או OGG · עד {config?.max_upload_mb ?? 100}MB · עד {Math.floor((config?.max_song_seconds ?? 420) / 60)} דקות</p>
              <label className="secondary">
                בחירת קובץ
                <input type="file" hidden accept=".mp3,.wav,.flac,.ogg" onChange={(e) => void pick(e.target.files?.[0])} />
              </label>
            </>
          )}
        </section>}
        <p className="hint">
          {spoken
            ? 'לא צריך להעלות כלום. מקליטים ישר, ואחר כך מוסיפים מוזיקה, קולות רקע ואפקטים.'
            : fromSong
            ? 'האתר מנמיך את הזמר שבמרכז ההקלטה ומשאיר את הנגינה, מזהה סולם, אקורדים וקצב, ומסמן מאיזו שנייה להתחיל לשיר. עובד טוב בשיר בסטריאו, ועלול להישאר הד קל של הזמר. אם יש לכם פלייבק מוכן, הוא תמיד עדיף. לשימוש אישי בלבד: השיר המקורי נמחק מהשרת מיד אחרי ההפרדה.'
            : 'אחרי ההעלאה האתר מזהה לבד את הסולם, האקורדים והקצב, כדי לתקן ולהוסיף הרמוניות שמתאימות בדיוק לשיר.'}
        </p>
        {progress >= 0 && <div className="progress"><span style={{ width: `${progress * 100}%` }} /></div>}
        <button className="primary wide" onClick={save} disabled={progress >= 0}>
          {fromSong ? 'יצירת פלייבק' : spoken ? 'להקלטה' : 'המשך להקלטה'} <ArrowLeft />
        </button>
      </div>
    </>
  )
}
