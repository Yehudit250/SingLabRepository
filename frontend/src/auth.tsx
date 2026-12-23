import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { Outlet } from 'react-router-dom'
import { LogIn, UserPlus } from 'lucide-react'
import { api, postJson } from './api'
import { Header, Spinner } from './components'
import { SessionContext, useSession } from './session'

type Me = { username: string | null }

export function SessionProvider({ children }: { children: ReactNode }) {
  const [username, setUsername] = useState<string | null | undefined>(undefined)
  const [error, setError] = useState('')
  const check = useCallback(() => {
    api<Me>('/auth/me').then((me) => { setUsername(me.username); setError('') }).catch((e) => setError((e as Error).message))
  }, [])
  useEffect(() => {
    check()
    // Sent by api.ts when the server answers that the login has ended.
    const ended = () => setUsername(null)
    window.addEventListener('singlab-logged-out', ended)
    return () => window.removeEventListener('singlab-logged-out', ended)
  }, [check])
  const value = useMemo(() => ({ username, error, setUsername, retry: check }), [username, error, check])
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
}

/** Pages inside this route are shown only after login; the address is kept, so login continues to the same page. */
export function RequireLogin() {
  const { username, error, retry } = useSession()
  if (username) return <Outlet />
  if (username === null) return <Login />
  if (!error) return <div className="empty"><Spinner /></div>
  return (
    <div className="empty" role="alert">
      <p>{error}</p>
      <button className="primary" onClick={retry}>ניסיון נוסף</button>
    </div>
  )
}

const MIN_PASSWORD = 8

function Login() {
  const { setUsername } = useSession()
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const username = name.trim()
    if (creating) {
      if (username.length < 2) return setError('השם צריך להכיל לפחות 2 תווים')
      if (password.length < MIN_PASSWORD) return setError(`הסיסמה צריכה להכיל לפחות ${MIN_PASSWORD} תווים`)
      if (password !== again) return setError('שתי הסיסמאות אינן זהות')
    }
    setError('')
    setBusy(true)
    try {
      const me = await postJson<{ username: string }>(creating ? '/auth/register' : '/auth/login', { username, password })
      setUsername(me.username)
    } catch (err) {
      setError((err as Error).message)
      setBusy(false)
    }
  }

  const switchMode = (value: boolean) => { setCreating(value); setError(''); setAgain('') }

  return (
    <>
      <Header eyebrow="SingLab" title={creating ? 'פתיחת חשבון' : 'כניסה לאולפן'} />
      <form className="panel login-form" onSubmit={submit}>
        <div>
          <label className="field-label" htmlFor="login-name">שם</label>
          <input id="login-name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="username" maxLength={40} required autoFocus />
        </div>
        <div>
          <label className="field-label" htmlFor="login-password">סיסמה</label>
          <input id="login-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
            autoComplete={creating ? 'new-password' : 'current-password'} maxLength={200} required />
        </div>
        {creating && (
          <>
            <div>
              <label className="field-label" htmlFor="login-again">הסיסמה שוב</label>
              <input id="login-again" type="password" value={again} onChange={(e) => setAgain(e.target.value)}
                autoComplete="new-password" maxLength={200} required />
            </div>
            <p className="hint">לפחות {MIN_PASSWORD} תווים. אין צורך במייל, ולכן אי אפשר לשחזר סיסמה שנשכחה. כדאי לשמור אותה.</p>
          </>
        )}
        {error && <p className="login-error" role="alert">{error}</p>}
        <button className="primary wide" disabled={busy}>
          {busy ? <Spinner /> : creating ? <UserPlus /> : <LogIn />}{creating ? 'פתיחת חשבון' : 'כניסה'}
        </button>
        <button type="button" className="ghost" onClick={() => switchMode(!creating)}>
          {creating ? 'כבר יש לי חשבון' : 'אין לי חשבון עדיין'}
        </button>
      </form>
    </>
  )
}
