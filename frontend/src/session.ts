import { createContext, useContext } from 'react'

/** undefined = still checking, null = a visitor, string = the logged-in user's name. */
export type Session = {
  username: string | null | undefined
  /** The server could not be reached, so we do not know who is logged in. */
  error: string
  setUsername: (name: string) => void
  retry: () => void
}

export const SessionContext = createContext<Session>({ username: undefined, error: '', setUsername: () => {}, retry: () => {} })
export const useSession = () => useContext(SessionContext)
