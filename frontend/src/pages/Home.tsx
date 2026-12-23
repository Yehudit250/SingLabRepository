import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { BookOpen, Mic, Music2, Sparkles, Upload, Users, Wand2 } from 'lucide-react'
import { api, projectLink, type Project } from '../api'
import { SongCard } from '../components'

const FLOW = [
  { icon: Upload, title: 'מעלים פלייבק', text: 'האתר מזהה לבד את הסולם, האקורדים והקצב.' },
  { icon: Mic, title: 'מקליטים עם הדרכה', text: 'בדיקת חדר, מד עוצמה והנחיות בזמן ההקלטה.' },
  { icon: Wand2, title: 'האתר משפר', text: 'ניקוי רעשים, יישור לקצב ותיקון זיופים ששומר על הקול שלך.' },
  { icon: Sparkles, title: 'הרמוניות ומיקס', text: 'קול שני מהקול שלך, לפי אקורדי השיר, ומיקס מוכן.' },
]

const ORB_COLORS = ['#60a5fa', '#4ade80', '#c084fc', '#fb923c', '#2dd4bf', '#f472b6']

/** Hero art: a round equaliser around a glowing microphone, with glimpses of what the studio does. */
function StudioOrb() {
  const bars = 56
  return (
    <div className="orb" aria-hidden="true">
      <div className="orb-ring" />
      <svg className="orb-bars" viewBox="-100 -100 200 200">
        {Array.from({ length: bars }, (_, i) => {
          const h = 10 + ((i * 37) % 23) + (i % 7 === 0 ? 8 : 0)
          return (
            <g key={i} transform={`rotate(${(i * 360) / bars})`}>
              <rect x={-1.5} y={-(55 + h)} width={3} height={h} rx={1.5} fill={ORB_COLORS[Math.floor((i / bars) * 6)]}
                style={{ animationDelay: `${-((i * 0.13) % 1.4)}s` }} />
            </g>
          )
        })}
      </svg>
      <div className="orb-core"><Mic /></div>
      <span className="float-chip c1">סולם <b dir="ltr">C major</b></span>
      <span className="float-chip c2"><i className="dot-good" />תיקון זיופים</span>
      <span className="float-chip c3">+ הרמוניה מהקול שלך</span>
    </div>
  )
}

export default function Home() {
  const nav = useNavigate()
  const [projects, setProjects] = useState<Project[] | null>(null)
  useEffect(() => {
    api<Project[]>('/projects').then(setProjects).catch(() => setProjects([]))
  }, [])
  return (
    <>
      <section className="hero">
        <div>
          <span className="eyebrow">SingLab</span>
          <h1>אולפן מקצועי<br /><span className="glow">אצלך בבית</span></h1>
          <p>מעלים פלייבק, מקליטים, ומקבלים שיר מוכן. בלי ידע בהפקה ובלי עלות של אולפן.</p>
          <div className="hero-actions">
            <button className="primary big" onClick={() => nav('/new')}><Mic />מתחילים שיר חדש</button>
            <button className="secondary big" onClick={() => nav('/new?from=voice')}><BookOpen />קריינות, סיפור או פודקאסט</button>
          </div>
        </div>
        <StudioOrb />
      </section>

      <section className="flow">
        {FLOW.map(({ icon: Icon, title, text }, i) => (
          <article key={title}>
            <span className="flow-num">{i + 1}</span>
            <Icon />
            <h3>{title}</h3>
            <p>{text}</p>
          </article>
        ))}
      </section>

      <section className="section">
        <div className="section-title">
          <h2>השירים האחרונים</h2>
          {projects && projects.length > 0 && <button className="text-button" onClick={() => nav('/projects')}>לכל השירים</button>}
        </div>
        {projects === null ? null : projects.length === 0 ? (
          <div className="empty">
            <Music2 />
            <p>עדיין אין שירים. זה הזמן להקליט את הראשון!</p>
          </div>
        ) : (
          <div className="song-grid">
            {projects.slice(0, 6).map((p) => <SongCard key={p.id} project={p} onOpen={() => nav(projectLink(p))} />)}
          </div>
        )}
      </section>

      <section className="callout">
        <Users />
        <div>
          <h3>שרים יחד?</h3>
          <p>אחרי שהשיר מוכן, אפשר לשלוח קישור לחברים. כל אחד מקליט אצלו, והאתר מסנכרן ומאחד את הקולות.</p>
        </div>
      </section>
    </>
  )
}
