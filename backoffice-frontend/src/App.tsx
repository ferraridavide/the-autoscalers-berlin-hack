import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { HomeCheckPage } from './home/HomeCheckPage'
import { BackofficePlatform } from './office/v2/BackofficePlatform'

function RedirectV2ToOffice() {
  const location = useLocation()
  const nextPath = location.pathname.replace(/^\/v2(?=\/|$)/, '/office') || '/office'
  return <Navigate to={`${nextPath}${location.search}${location.hash}`} replace />
}

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Navigate to="/office" replace />} />
        <Route path="/home/:token" element={<HomeCheckPage />} />
        <Route path="/office" element={<BackofficePlatform basePath="/office" />} />
        <Route path="/office/projects" element={<BackofficePlatform basePath="/office" />} />
        <Route path="/office/projects/:auditId" element={<BackofficePlatform basePath="/office" />} />
        <Route path="/office/3d" element={<BackofficePlatform basePath="/office" />} />
        <Route path="/office/eval" element={<BackofficePlatform basePath="/office" />} />
        <Route path="/v2" element={<RedirectV2ToOffice />} />
        <Route path="/v2/*" element={<RedirectV2ToOffice />} />
        <Route path="*" element={<Navigate to="/office" replace />} />
      </Routes>
    </BrowserRouter>
  )
}

export default App
