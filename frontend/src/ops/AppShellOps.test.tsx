// La campana de avisos de copias en la carcasa: solo el líder la ve y solo el líder pide los avisos.

import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return { ...actual, api: { opsStatus: vi.fn(), dueSoon: vi.fn() } }
})

// Las pestañas reales llaman a otras rutas de la API: aquí solo importa la carcasa.
vi.mock('../gantt/GanttView.tsx', () => ({ default: () => <p>Gantt de prueba</p> }))
vi.mock('../testing/TestingBoard.tsx', () => ({ default: () => <p>Tablero de prueba</p> }))
vi.mock('../clients/ClientsPanel.tsx', () => ({ default: () => <p>Clientes de prueba</p> }))
vi.mock('../dashboard/DashboardView.tsx', () => ({ default: () => <p>Dashboard de prueba</p> }))
vi.mock('../closed/ClosedTasksView.tsx', () => ({ default: () => <p>Cerradas de prueba</p> }))

import { api } from '../api/client.ts'
import { AuthContext } from '../auth/AuthContext.tsx'
import AppShell from '../shell/AppShell.tsx'
import { ANA, LEADER, authValue } from '../tasks/taskFixtures.ts'
import type { OpsStatus } from '../types.ts'

const mocked = vi.mocked(api)

function status(warnings: string[]): OpsStatus {
  return {
    backup: { last_at: null, age_hours: null, ok: false, stale: true, message: '' },
    restore_test: { last_at: null, age_days: null, ok: false, stale: true, message: '' },
    warnings,
  }
}

function renderShell(user: typeof LEADER) {
  return render(
    <AuthContext.Provider value={authValue(user)}>
      <AppShell user={user} />
    </AuthContext.Provider>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
  window.history.replaceState(null, '', '#/gantt')
  window.localStorage.clear()
  window.sessionStorage.clear()
})

describe('AppShell: campana de avisos de copias', () => {
  it('el líder ve la campana con insignia y el aviso cuando el servidor lo trae', async () => {
    mocked.opsStatus.mockResolvedValue(status(['No hay ninguna copia de seguridad registrada.']))
    renderShell(LEADER)
    const alerta = await screen.findByRole('alert')
    expect(alerta).toHaveTextContent('No hay ninguna copia de seguridad registrada.')
    expect(screen.getByRole('button', { name: 'Avisos, 1 pendiente' })).toBeInTheDocument()
    expect(mocked.opsStatus).toHaveBeenCalledTimes(1)
  })

  it('el panel de la campana se abre con un clic y se cierra con Escape', async () => {
    const user = userEvent.setup()
    mocked.opsStatus.mockResolvedValue(status(['El disco de copias no está conectado.']))
    renderShell(LEADER)
    const campana = await screen.findByRole('button', { name: 'Avisos, 1 pendiente' })
    await user.click(campana)
    expect(campana).toHaveAttribute('aria-expanded', 'true')
    await user.keyboard('{Escape}')
    expect(campana).toHaveAttribute('aria-expanded', 'false')
    expect(campana).toHaveFocus()
  })

  it('el líder no ve nada si no hay avisos', async () => {
    mocked.opsStatus.mockResolvedValue(status([]))
    renderShell(LEADER)
    await screen.findByText('Gantt de prueba')
    expect(mocked.opsStatus).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Avisos, sin pendientes' })).not.toHaveTextContent(/\d/)
  })

  it('un desarrollador ni lo ve ni lo pide', async () => {
    mocked.opsStatus.mockResolvedValue(status(['No hay ninguna copia de seguridad registrada.']))
    renderShell(ANA)
    await screen.findByText('Gantt de prueba')
    expect(mocked.opsStatus).not.toHaveBeenCalled()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Avisos/ })).not.toBeInTheDocument()
  })

  it('si la llamada falla, la carcasa sigue funcionando', async () => {
    mocked.opsStatus.mockRejectedValue(new Error('sin red'))
    renderShell(LEADER)
    expect(await screen.findByText('Gantt de prueba')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Gantt' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
