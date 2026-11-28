import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { HomeCheckPage } from './home/HomeCheckPage'
import { OfficePage } from './office/OfficePage'
import { EvalPage } from './office/EvalPage'
import { Scene3DPage } from './office/Scene3DPage'

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Navigate to="/office" replace />} />
        <Route path="/home/:token" element={<HomeCheckPage />} />
        <Route path="/office" element={<OfficePage />} />
        <Route path="/office/3d" element={<Scene3DPage />} />
        <Route path="/office/eval" element={<EvalPage />} />
        <Route path="*" element={<Navigate to="/office" replace />} />
      </Routes>
    </BrowserRouter>
  )
}

export default App
