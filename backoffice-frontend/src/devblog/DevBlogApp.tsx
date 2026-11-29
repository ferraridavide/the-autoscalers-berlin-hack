import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { DevBlogIndexPage } from './DevBlogIndexPage'
import { DevBlogPostPage } from './DevBlogPostPage'

export function DevBlogApp() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/devblog" element={<DevBlogIndexPage />} />
        <Route path="/devblog/:slug" element={<DevBlogPostPage />} />
        <Route path="*" element={<Navigate to="/devblog" replace />} />
      </Routes>
    </BrowserRouter>
  )
}

export default DevBlogApp
