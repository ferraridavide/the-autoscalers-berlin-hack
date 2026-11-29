import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { AuthProvider, RequireBackofficeAuth } from './auth/AuthContext'
import { PhoneLoginPage } from './auth/PhoneLoginPage'
import { DevBlogIndexPage } from './devblog/DevBlogIndexPage'
import { DevBlogPostPage } from './devblog/DevBlogPostPage'
import { HomeCheckPage } from './home/HomeCheckPage'
import { BackofficePlatform } from './office/v2/BackofficePlatform'

function RedirectV2ToOffice() {
  const location = useLocation()
  const nextPath = location.pathname.replace(/^\/v2(?=\/|$)/, '/office') || '/office'
  return <Navigate to={`${nextPath}${location.search}${location.hash}`} replace />
}

function ProtectedBackoffice() {
  return (
    <RequireBackofficeAuth>
      <BackofficePlatform basePath="/office" />
    </RequireBackofficeAuth>
  )
}

export function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/" element={<Navigate to="/office" replace />} />
          <Route path="/login" element={<PhoneLoginPage />} />
          <Route path="/devblog" element={<DevBlogIndexPage />} />
          <Route path="/devblog/:slug" element={<DevBlogPostPage />} />
          <Route path="/home/:token" element={<HomeCheckPage />} />
          <Route path="/office" element={<ProtectedBackoffice />} />
          <Route path="/office/projects" element={<ProtectedBackoffice />} />
          <Route path="/office/projects/:auditId" element={<ProtectedBackoffice />} />
          <Route path="/office/3d" element={<ProtectedBackoffice />} />
          <Route path="/office/eval" element={<ProtectedBackoffice />} />
          <Route path="/v2" element={<RedirectV2ToOffice />} />
          <Route path="/v2/*" element={<RedirectV2ToOffice />} />
          <Route path="*" element={<Navigate to="/office" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  )
}

export default App
