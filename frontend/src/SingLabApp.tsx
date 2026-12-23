import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { RequireLogin, SessionProvider } from './auth'
import { Shell } from './components'
import Arrange from './pages/Arrange'
import Backing from './pages/Backing'
import Home from './pages/Home'
import Narrate from './pages/Narrate'
import NewSong from './pages/NewSong'
import Privacy from './pages/Privacy'
import Process from './pages/Process'
import Projects from './pages/Projects'
import Record from './pages/Record'
import Result from './pages/Result'

export default function SingLabApp() {
  return (
    <BrowserRouter>
      <SessionProvider>
        <Shell>
          <Routes>
            <Route element={<RequireLogin />}>
              <Route path="/" element={<Home />} />
              <Route path="/new" element={<NewSong />} />
              <Route path="/projects" element={<Projects />} />
              <Route path="/narration/:id" element={<Narrate />} />
              <Route path="/project/:id/backing" element={<Backing />} />
              <Route path="/project/:id/arrange" element={<Arrange />} />
              <Route path="/project/:id/record" element={<Record />} />
              <Route path="/project/:id/process" element={<Process />} />
              <Route path="/project/:id/result" element={<Result />} />
            </Route>
            <Route path="/privacy" element={<Privacy />} />
            <Route path="/join/:id" element={<Record friend />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Shell>
      </SessionProvider>
    </BrowserRouter>
  )
}
