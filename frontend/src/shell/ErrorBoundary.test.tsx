import { render, screen, configure } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import ErrorBoundary from './ErrorBoundary.tsx'

function Rota(): never {
  throw new Error('detalle técnico secreto: token-123')
}

afterEach(() => {
  vi.unstubAllGlobals()
})

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

describe('ErrorBoundary', () => {
  it('muestra a sus hijos si no hay fallo', () => {
    render(
      <ErrorBoundary>
        <p>Contenido normal</p>
      </ErrorBoundary>,
    )
    expect(screen.getByText('Contenido normal')).toBeInTheDocument()
  })

  it('si un hijo falla muestra el mensaje en español sin detalles técnicos y recarga con el botón', async () => {
    const user = userEvent.setup()
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    const recargar = vi.fn()
    vi.stubGlobal('location', { ...window.location, reload: recargar })

    render(
      <ErrorBoundary>
        <Rota />
      </ErrorBoundary>,
    )
    const aviso = screen.getByRole('alert')
    expect(aviso).toHaveTextContent(
      'Algo salió mal al mostrar la pantalla. Recarga la página para continuar.',
    )
    expect(document.body).not.toHaveTextContent('token-123')
    expect(document.body).not.toHaveTextContent('detalle técnico')

    await user.click(screen.getByRole('button', { name: 'Recargar' }))
    expect(recargar).toHaveBeenCalledTimes(1)
  })
})
