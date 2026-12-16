import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Music2, Plus } from 'lucide-react'
import { api, notify, projectLink, type Project } from '../api'
import { Header, SongCard } from '../components'

function daysLeft(expires: string | null): string {
  if (!expires) return ''
  const days = Math.ceil((new Date(expires).getTime() - Date.now()) / 86_400_000)
  return days <= 1 ? 'יימחק היום' : `יימחק בעוד ${days} ימים`
}

export default function Projects() {
  const nav = useNavigate()
  const [projects, setProjects] = useState<Project[] | null>(null)
  const load = () => api<Project[]>('/projects').then(setProjects).catch(() => setProjects([]))
  useEffect(() => { void load() }, [])

  const remove = async (p: Project) => {
    if (!confirm(`למחוק את "${p.name}" ואת כל ההקלטות שלו?`)) return
    try {
      await api(`/projects/${p.id}`, { method: 'DELETE' })
      notify('השיר נמחק')
      void load()
    } catch (e) {
      notify((e as Error).message, 'error')
    }
  }

  return (
    <>
      <Header eyebrow="ספרייה" title="השירים שלי">
        <button className="primary" onClick={() => nav('/new')}><Plus />שיר חדש</button>
      </Header>
      {projects?.length === 0 && (
        <div className="empty"><Music2 /><p>אין עדיין שירים.</p></div>
      )}
      <div className="song-grid">
        {projects?.map((p) => (
          <SongCard key={p.id} project={p} onOpen={() => nav(projectLink(p))} onDelete={() => void remove(p)}
            detail={`${new Date(p.updated_at).toLocaleDateString('he-IL')} · ${daysLeft(p.expires_at)}`} />
        ))}
      </div>
    </>
  )
}
