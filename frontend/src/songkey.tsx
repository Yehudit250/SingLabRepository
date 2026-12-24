import { useEffect, useState } from 'react'
import { KeyRound, Minus, Plus } from 'lucide-react'
import { api, notify, postJson, type ProjectDetail } from './api'
import { bestShift, savedRange, type VoiceRange } from './audio/voice'
import { Spinner } from './components'
import { RangeTest } from './waiting'

const LIMIT = 6
const steps = (n: number) => (n === 0 ? 'הסולם המקורי' : `${Math.abs(n) === 1 ? 'חצי טון' : `${Math.abs(n)} חצאי טונים`} ${n > 0 ? 'למעלה' : 'למטה'}`)

/** The song's key follows the singer: a recommendation from their range, and any other key by hand. */
export function SongKey({ project, onChanged }: { project: ProjectDetail; onChanged: (p: ProjectDetail) => void }) {
  const current = project.analysis?.transpose ?? 0
  const [chosen, setChosen] = useState(current)
  const [melody, setMelody] = useState<VoiceRange | null | undefined>(undefined)
  const [voice, setVoice] = useState(savedRange)
  const [testing, setTesting] = useState(false)
  const [busy, setBusy] = useState(false)
  const takes = project.assets.filter((a) => a.kind === 'recording').length

  useEffect(() => {
    let here = true
    api<{ melody: VoiceRange | null }>(`/projects/${project.id}/melody-range`)
      .then((r) => { if (here) setMelody(r.melody) }).catch(() => { if (here) setMelody(null) })
    return () => { here = false }
  }, [project.id])

  const advice = melody && voice ? bestShift(melody, voice, LIMIT) : null
  const apply = async (semitones: number) => {
    if (takes && !confirm(`שינוי הסולם מוחק את ההקלטות שכבר יש בשיר (${takes}), כי הן בסולם הקודם. להמשיך?`)) return
    setBusy(true)
    try {
      const r = await postJson<{ project: ProjectDetail }>(`/projects/${project.id}/transpose`, { semitones })
      setChosen(semitones)
      onChanged(r.project)
      notify(`הסולם עודכן: ${steps(semitones)}`)
    } catch (e) {
      notify((e as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="panel song-key">
      <h2><KeyRound />הסולם לפי הקול שלך</h2>
      <p>עכשיו: <b dir="ltr">{project.analysis?.key.name}</b> · {steps(current)}</p>
      {melody === undefined ? <p className="hint"><Spinner /> בודקים כמה גבוה ונמוך השיר…</p>
        : melody === null ? <p className="hint">אין בקובץ שירה שאפשר למדוד, ולכן אי אפשר להמליץ על סולם. אפשר לבחור לבד ולהאזין.</p>
        : advice && (
          <div className="key-advice">
            <p>
              {advice.shift === current ? 'הסולם הנוכחי הוא המתאים ביותר לקול שלך.' : <>מומלץ לך: <b>{steps(advice.shift)}</b>.</>}
              {advice.octave !== 0 && ` נוח לך לשיר את השיר אוקטבה ${advice.octave < 0 ? 'נמוך' : 'גבוה'} יותר מהזמר המקורי.`}
              {advice.strain > 1 && ' השיר רחב יותר מהמנעד שלך, ולכן בקצוות עדיין יידרש מאמץ.'}
            </p>
            {advice.shift !== current && <button className="primary" disabled={busy} onClick={() => void apply(advice.shift)}>{busy ? <Spinner /> : <KeyRound />}להתאים את השיר אליי</button>}
          </div>
        )}
      {melody && (testing || !voice
        ? <RangeTest onDone={(r) => { setVoice(r); setTesting(false) }} />
        : <button className="ghost" onClick={() => setTesting(true)}>בדיקה מחדש של הקול</button>)}
      <div className="range-row key-manual">
        <span>בחירה ידנית</span>
        <button className="step-btn" aria-label="חצי טון למטה" disabled={busy || chosen <= -LIMIT} onClick={() => setChosen(chosen - 1)}><Minus /></button>
        <b>{steps(chosen)}</b>
        <button className="step-btn" aria-label="חצי טון למעלה" disabled={busy || chosen >= LIMIT} onClick={() => setChosen(chosen + 1)}><Plus /></button>
        {chosen !== current && <button className="secondary" disabled={busy} onClick={() => void apply(chosen)}>{busy ? <><Spinner />מעבירים סולם…</> : 'החלה והאזנה'}</button>}
      </div>
    </section>
  )
}
