import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { MessagingPage } from './messaging/MessagingPage'

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<MessagingPage />} />
        <Route path="/messaging" element={<MessagingPage />} />
        <Route path="/chat" element={<MessagingPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  )
}

export default App
