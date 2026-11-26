// Composición de la aplicación: recupera la sesión, muestra el acceso o la carcasa con el Gantt.

import { useAuth } from './auth/AuthContext.tsx'
import LoginPage from './auth/LoginPage.tsx'
import AppShell from './shell/AppShell.tsx'

export default function App() {
  const { status, user } = useAuth()

  if (status === 'loading') {
    return (
      <p role="status" className="shell-loading">
        Cargando…
      </p>
    )
  }
  if (status === 'anonymous' || !user) return <LoginPage />
  return <AppShell user={user} />
}
