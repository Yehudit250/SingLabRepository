import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import './SingLab.css'
import SingLabApp from './SingLabApp.tsx'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <SingLabApp />
  </StrictMode>,
)
