// Red de seguridad: si falla el dibujo de la pantalla, se muestra un mensaje claro en español y un
// botón para recargar. Nunca se muestran detalles técnicos ni datos de la persona.

import { Component } from 'react'
import type { ReactNode } from 'react'

import './ErrorBoundary.css'

interface ErrorBoundaryProps {
  children: ReactNode
}

interface ErrorBoundaryState {
  failed: boolean
}

export default class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { failed: false }

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { failed: true }
  }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <main className="shell-crash">
        <div role="alert" className="card shell-crash-card">
          <h1>Algo salió mal</h1>
          <p>Algo salió mal al mostrar la pantalla. Recarga la página para continuar.</p>
          <button type="button" className="btn btn-primary" onClick={() => location.reload()}>
            Recargar
          </button>
        </div>
      </main>
    )
  }
}
