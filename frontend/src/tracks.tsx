import { useCallback, useEffect, useRef, type Dispatch, type ReactNode, type SetStateAction } from 'react'
import { Trash2, Volume2, VolumeX, Wand2 } from 'lucide-react'
import { api, notify, postJson, type Track, type TrackRole } from './api'
import { ROLE_LABEL } from './format'

/** Channel edits show at once; they are sent to the server a moment later, together. */
export function useTracks(projectId: string | undefined, setTracks: Dispatch<SetStateAction<Track[]>>) {
  const pending = useRef(new Map<string, Partial<Track>>())
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const sending = useRef<Promise<unknown>>(Promise.resolve())

  /** Sends what is waiting; resolves when the server has every change. */
  const flush = useCallback(() => {
    clearTimeout(timer.current)
    const batch = [...pending.current]
    pending.current.clear()
    sending.current = sending.current.then(() => Promise.all(batch.map(([id, patch]) =>
      api(`/projects/${projectId}/tracks/${id}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch),
      })))).catch((e) => notify((e as Error).message, 'error'))
    return sending.current
  }, [projectId])

  useEffect(() => () => { if (pending.current.size) void flush() }, [flush])

  const update = (id: string, patch: Partial<Track>) => {
    setTracks((all) => all.map((t) => (t.id === id ? { ...t, ...patch } : t)))
    pending.current.set(id, { ...pending.current.get(id), ...patch })
    clearTimeout(timer.current)
    timer.current = setTimeout(() => void flush(), 400)
  }

  const add = async (role: TrackRole): Promise<Track | null> => {
    try {
      const track = await postJson<Track>(`/projects/${projectId}/tracks`, { role })
      setTracks((all) => [...all, track])
      return track
    } catch (e) {
      notify((e as Error).message, 'error')
      return null
    }
  }

  const remove = async (track: Track, takes: number): Promise<boolean> => {
    if (takes && !confirm(`למחוק את הערוץ "${track.name}" ואת כל ההקלטות שבו?`)) return false
    pending.current.delete(track.id)
    try {
      await api(`/projects/${projectId}/tracks/${track.id}`, { method: 'DELETE' })
      setTracks((all) => all.filter((t) => t.id !== track.id))
      return true
    } catch (e) {
      notify((e as Error).message, 'error')
      return false
    }
  }

  return { update, add, remove, flush }
}

const ROLES = Object.keys(ROLE_LABEL) as TrackRole[]

/** One channel: name, role and mixer controls. `children` is its lane on the song's timeline. */
export function TrackRow({ track, selected, disabled, onSelect, onUpdate, onRemove, children }: {
  track: Track
  selected?: boolean
  disabled?: boolean
  onSelect?: () => void
  onUpdate: (patch: Partial<Track>) => void
  onRemove?: () => void
  children?: ReactNode
}) {
  const rename = (input: HTMLInputElement) => {
    const name = input.value.trim()
    if (!name) input.value = track.name
    else if (name !== track.name) onUpdate({ name })
  }
  return (
    <div className={`track track-${track.role}${selected ? ' selected' : ''}${track.muted ? ' muted' : ''}`}>
      <div className="track-head">
        {onSelect && (
          <button type="button" className="track-arm" onClick={onSelect} disabled={disabled} aria-pressed={!!selected}
            aria-label={`בחירת ${track.name} להקלטה`} title="בחירה להקלטה"><i /></button>
        )}
        <input key={track.name} className="track-name" defaultValue={track.name} maxLength={60} disabled={disabled} aria-label="שם הערוץ"
          onBlur={(e) => rename(e.target)} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }} />
        <select value={track.role} disabled={disabled} aria-label="סוג הערוץ" onChange={(e) => {
          const role = e.target.value as TrackRole
          onUpdate({ role, tune: role !== 'accompaniment' })
        }}>
          {ROLES.map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
        </select>
        <div className="track-mix">
          <button type="button" className={`track-btn${track.muted ? ' on' : ''}`} aria-pressed={track.muted} disabled={disabled}
            title={track.muted ? 'ביטול השתקה' : 'השתקה'} aria-label="השתקה" onClick={() => onUpdate({ muted: !track.muted })}>
            {track.muted ? <VolumeX /> : <Volume2 />}
          </button>
          <label title="עוצמה"><span>עוצמה</span>
            <input type="range" dir="ltr" min={0} max={2} step={0.05} value={track.volume} disabled={disabled} aria-label="עוצמה"
              style={{ '--p': `${track.volume * 50}%` } as React.CSSProperties} onChange={(e) => onUpdate({ volume: +e.target.value })} />
          </label>
          <label title="מיקום בין שמאל לימין"><span>שמאל/ימין</span>
            <input type="range" dir="ltr" min={-1} max={1} step={0.05} value={track.pan} disabled={disabled} aria-label="מיקום בין שמאל לימין"
              style={{ '--p': `${(track.pan + 1) * 50}%` } as React.CSSProperties} onChange={(e) => onUpdate({ pan: +e.target.value })} />
          </label>
          {track.role !== 'accompaniment' && (
            <button type="button" className={`track-btn${track.tune ? ' good' : ''}`} aria-pressed={track.tune} disabled={disabled}
              title="תיקון זיופים אוטומטי. כדאי לכבות כשכמה אנשים שרים יחד למיקרופון אחד" aria-label="תיקון זיופים"
              onClick={() => onUpdate({ tune: !track.tune })}><Wand2 /></button>
          )}
          {onRemove && <button type="button" className="track-btn" onClick={onRemove} disabled={disabled} aria-label={`מחיקת ${track.name}`} title="מחיקת הערוץ"><Trash2 /></button>}
        </div>
      </div>
      {children}
    </div>
  )
}
