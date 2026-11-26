import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { AuthProvider } from './auth/AuthContext.tsx'
import ErrorBoundary from './shell/ErrorBoundary.tsx'
import { initTheme } from './shell/theme.ts'

// El tema se aplica antes de pintar el primer cuadro (sin parpadeo del otro tema).
initTheme()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary>
      <AuthProvider>
        <App />
      </AuthProvider>
    </ErrorBoundary>
  </StrictMode>,
)
