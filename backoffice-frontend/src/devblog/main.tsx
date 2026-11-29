import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './devblog.css'
import DevBlogApp from './DevBlogApp'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <DevBlogApp />
  </StrictMode>
)
