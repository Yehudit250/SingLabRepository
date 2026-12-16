import { useEffect, useState } from 'react'
import { Clock, Lock, ShieldCheck, Trash2 } from 'lucide-react'
import { api, type Config } from '../api'
import { Header } from '../components'

export default function Privacy() {
  const [config, setConfig] = useState<Config | null>(null)
  useEffect(() => { api<Config>('/config').then(setConfig).catch(() => undefined) }, [])
  const days = config?.retention_days ?? 7
  return (
    <>
      <Header eyebrow="פרטיות ותנאי שימוש" title="הקול שלך שייך לך" />
      <div className="info-grid">
        <section className="panel">
          <Clock />
          <h3>שמירה זמנית בלבד</h3>
          <p>ההקלטות והשירים נשמרים {days} ימים מהעדכון האחרון, ואז נמחקים אוטומטית.</p>
        </section>
        <section className="panel">
          <Lock />
          <h3>בלי אימון מודלים</h3>
          <p>לא משתמשים בקול שלך לאימון מודלים, אלא אם תיתנו לכך הסכמה מפורשת.</p>
        </section>
        <section className="panel">
          <Trash2 />
          <h3>מחיקה בכל רגע</h3>
          <p>בעמוד "השירים שלי" אפשר למחוק שיר וכל ההקלטות שלו מיד.</p>
        </section>
        <section className="panel">
          <ShieldCheck />
          <h3>שימוש אישי</h3>
          <p>האתר מיועד לשימוש אישי. השירים אינם מתפרסמים באתר. יש להעלות רק פלייבקים שמותר לכם להשתמש בהם.</p>
        </section>
      </div>
    </>
  )
}
