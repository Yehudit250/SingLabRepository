import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import '@fontsource-variable/rubik'
import './SingLab.css'
import './studio.css'
import SingLabApp from './SingLabApp.tsx'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <SingLabApp />
  </StrictMode>,
)
