// La carcasa nueva: barra lateral, ruta por hash, montaje de las vistas, tema y panel de detalle.

import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return {
    ...actual,
    api: {
      dueSoon: vi.fn().mockResolvedValue({ today: '2026-11-26', window_business_days: 2, total: 0, items: [] }),
      opsStatus: vi.fn().mockResolvedValue({
        backup: { last_at: null, age_hours: null, ok: true, stale: false, message: '' },
        restore_test: { last_at: null, age_days: null, ok: true, stale: false, message: '' },
        warnings: [],
      }),
    },
  }
})

// Las vistas se prueban en sus módulos: aquí solo importa cómo las monta la carcasa.
vi.mock('../gantt/GanttView.tsx', async () => {
  const { useState } = await import('react')
  return {
    default: function GanttDePrueba({ refreshKey }: { refreshKey: number }) {
      const [clics, setClics] = useState(0)
      return (
        <div>
          <p>Gantt de prueba (refreshKey {refreshKey})</p>
          <button type="button" onClick={() => setClics((n) => n + 1)}>
            Clics {clics}
          </button>
        </div>
      )
    },
  }
})
vi.mock('../testing/TestingBoard.tsx', async () => {
  const { useEffect } = await import('react')
  return {
    default: function PruebasDePrueba({
      onCountChange,
      onStale,
    }: {
      onCountChange: (n: number) => void
      onStale: () => void
    }) {
      useEffect(() => onCountChange(3), [onCountChange])
      return (
        <div>
          <p>Tablero de prueba</p>
          <button type="button" onClick={onStale}>
            Recargar todo
          </button>
        </div>
      )
    },
  }
})
vi.mock('../dashboard/DashboardView.tsx', () => ({
  default: function DashboardDePrueba({
    refreshKey,
    onNavigate,
  }: {
    refreshKey: number
    onNavigate: (route: 'closed' | 'gantt') => void
  }) {
    return (
      <div>
        <p>Dashboard de prueba (refreshKey {refreshKey})</p>
        <button type="button" onClick={() => onNavigate('closed')}>
          Ver entregados
        </button>
      </div>
    )
  },
}))
vi.mock('../closed/ClosedTasksView.tsx', async () => {
  const { makeTask } = await import('../tasks/taskFixtures.ts')
  return {
    default: function CerradasDePrueba({
      refreshKey,
      onSelectTask,
      selectedTaskId,
    }: {
      refreshKey: number
      onSelectTask: (task: ReturnType<typeof makeTask>) => void
      selectedTaskId: number | null
    }) {
      return (
        <div>
          <p>Cerradas de prueba (refreshKey {refreshKey}, seleccionada {String(selectedTaskId)})</p>
          <button
            type="button"
            onClick={() => onSelectTask(makeTask({ id: 50, title: 'Bot cerrado', status: 'closed' }))}
          >
            Abrir Bot cerrado
          </button>
        </div>
      )
    },
  }
})
vi.mock('../clients/ClientsPanel.tsx', () => ({ default: () => <p>Clientes de prueba</p> }))

import { api } from '../api/client.ts'
import { AuthContext } from '../auth/AuthContext.tsx'
import { ANA, LEADER, authValue } from '../tasks/taskFixtures.ts'
import AppShell from './AppShell.tsx'
import { DUE_SOON_SEEN_KEY } from './dueSoonSeen.ts'
import { makeDueSoon } from './dueSoonFixtures.ts'
import { THEME_KEY } from './theme.ts'
import { SIDEBAR_KEY } from './useSidebarCollapsed.ts'

function renderShell(user: typeof LEADER = LEADER) {
  return render(
    <AuthContext.Provider value={authValue(user)}>
      <AppShell user={user} />
    </AuthContext.Provider>,
  )
}

function nav() {
  return screen.getByRole('navigation', { name: 'Secciones' })
}

function actual(): string {
  return (
    within(nav())
      .getAllByRole('link')
      .find((enlace) => enlace.getAttribute('aria-current') === 'page')?.textContent ?? ''
  )
}

beforeEach(() => {
  window.history.replaceState(null, '', window.location.pathname)
  window.localStorage.clear()
  window.sessionStorage.clear()
  document.documentElement.removeAttribute('data-theme')
})

describe('AppShell: ruta por hash', () => {
  it('sin hash entra en el Dashboard y deja la dirección en #/dashboard', async () => {
    renderShell()
    expect(screen.getByText(/Dashboard de prueba/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Dashboard')
    expect(actual()).toBe('Dashboard')
    await waitFor(() => expect(window.location.hash).toBe('#/dashboard'))
  })

  it('Gantt y Pruebas están montados y ocultos; Cerradas y Clientes solo al entrar', () => {
    renderShell()
    expect(screen.getByText(/Gantt de prueba/)).not.toBeVisible()
    expect(screen.getByText('Tablero de prueba')).not.toBeVisible()
    expect(screen.queryByText(/Cerradas de prueba/)).not.toBeInTheDocument()
    expect(screen.queryByText('Clientes de prueba')).not.toBeInTheDocument()
  })

  it('recargar conserva la vista (el hash de entrada manda)', () => {
    window.history.replaceState(null, '', '#/closed')
    renderShell()
    expect(screen.getByText(/Cerradas de prueba/)).toBeInTheDocument()
    expect(actual()).toBe('Cerradas')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Tareas cerradas')
  })

  it.each(['#/nada', '#/gantt/otra', '#gantt'])('la ruta desconocida %s cae en el Dashboard', async (hash) => {
    window.history.replaceState(null, '', hash)
    renderShell()
    expect(actual()).toBe('Dashboard')
    await waitFor(() => expect(window.location.hash).toBe('#/dashboard'))
  })

  it('#/clients sin ser líder cae en el Dashboard; el líder sí la ve', async () => {
    window.history.replaceState(null, '', '#/clients')
    const { unmount } = renderShell(ANA)
    expect(actual()).toBe('Dashboard')
    await waitFor(() => expect(window.location.hash).toBe('#/dashboard'))
    unmount()

    window.history.replaceState(null, '', '#/clients')
    renderShell(LEADER)
    expect(actual()).toBe('Clientes')
    expect(screen.getByText('Clientes de prueba')).toBeInTheDocument()
  })

  it('un clic en la barra cambia el hash y la vista; «atrás» regresa', async () => {
    const user = userEvent.setup()
    renderShell()
    await user.click(within(nav()).getByRole('link', { name: 'Gantt' }))
    expect(window.location.hash).toBe('#/gantt')
    expect(actual()).toBe('Gantt')
    expect(screen.getByText(/Gantt de prueba/)).toBeVisible()

    await user.click(within(nav()).getByRole('link', { name: 'Cerradas' }))
    expect(window.location.hash).toBe('#/closed')

    act(() => window.history.back())
    await waitFor(() => expect(actual()).toBe('Gantt'))
    expect(window.location.hash).toBe('#/gantt')
  })

  it('la barra se maneja con el teclado: Tab llega a los enlaces y Enter abre la vista', async () => {
    const user = userEvent.setup()
    renderShell()
    const enlace = within(nav()).getByRole('link', { name: 'Gantt' })
    enlace.focus()
    expect(enlace).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(window.location.hash).toBe('#/gantt')
    expect(enlace).toHaveAttribute('aria-current', 'page')
    // Al cambiar de vista el foco pasa al título de la vista (el enlace sigue vivo, pero la
    // persona viene a leer la vista nueva).
    expect(screen.getByRole('heading', { level: 1 })).toHaveFocus()
  })

  it('el título de la pestaña dice la vista actual y cambia con ella', async () => {
    const user = userEvent.setup()
    renderShell()
    expect(document.title).toBe('Dashboard · Flowner')
    await user.click(within(nav()).getByRole('link', { name: 'Gantt' }))
    expect(document.title).toBe('Gantt · Flowner')
    await user.click(within(nav()).getByRole('link', { name: 'Pruebas (3)' }))
    expect(document.title).toBe('Pruebas · Flowner')
    await user.click(within(nav()).getByRole('link', { name: 'Cerradas' }))
    expect(document.title).toBe('Tareas cerradas · Flowner')
    await user.click(within(nav()).getByRole('link', { name: 'Clientes' }))
    expect(document.title).toBe('Clientes · Flowner')
    act(() => window.history.back())
    await waitFor(() => expect(document.title).toBe('Tareas cerradas · Flowner'))
  })

  it('al cambiar de vista con el hash o con una tarjeta el foco va al <h1>; al entrar, no', async () => {
    const user = userEvent.setup()
    renderShell()
    expect(screen.getByRole('heading', { level: 1 })).not.toHaveFocus()
    await user.click(screen.getByRole('button', { name: 'Ver entregados' }))
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Tareas cerradas')
    expect(screen.getByRole('heading', { level: 1 })).toHaveFocus()
    expect(screen.getByRole('heading', { level: 1 })).toHaveAttribute('tabindex', '-1')
    act(() => {
      window.location.hash = '#/gantt'
    })
    await waitFor(() => expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Gantt'))
    expect(screen.getByRole('heading', { level: 1 })).toHaveFocus()
  })

  it('un solo <h1> por vista: la barra superior (las vistas no repiten el título)', async () => {
    window.history.replaceState(null, '', '#/closed')
    renderShell()
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
  })

  it('onNavigate del Dashboard cambia la vista (tarjetas de cifras)', async () => {
    const user = userEvent.setup()
    renderShell()
    await user.click(screen.getByRole('button', { name: 'Ver entregados' }))
    expect(window.location.hash).toBe('#/closed')
    expect(actual()).toBe('Cerradas')
  })

  it('el Gantt conserva su estado al ir y volver', async () => {
    const user = userEvent.setup()
    window.history.replaceState(null, '', '#/gantt')
    renderShell()
    await user.click(screen.getByRole('button', { name: 'Clics 0' }))
    await user.click(within(nav()).getByRole('link', { name: 'Dashboard' }))
    expect(screen.getByRole('button', { name: 'Clics 1', hidden: true })).not.toBeVisible()
    await user.click(within(nav()).getByRole('link', { name: 'Gantt' }))
    expect(screen.getByRole('button', { name: 'Clics 1' })).toBeVisible()
  })

  it('el refreshKey llega al Dashboard y a Cerradas', async () => {
    const user = userEvent.setup()
    renderShell()
    expect(screen.getByText(/Dashboard de prueba \(refreshKey 0\)/)).toBeInTheDocument()
    await user.click(within(nav()).getByRole('link', { name: /Pruebas/ }))
    await user.click(screen.getByRole('button', { name: 'Recargar todo' }))
    await user.click(within(nav()).getByRole('link', { name: 'Dashboard' }))
    expect(screen.getByText(/Dashboard de prueba \(refreshKey 1\)/)).toBeInTheDocument()
    await user.click(within(nav()).getByRole('link', { name: 'Cerradas' }))
    expect(screen.getByText(/Cerradas de prueba \(refreshKey 1/)).toBeInTheDocument()
  })

  it('el título y el subtítulo de la barra superior siguen a la vista', async () => {
    const user = userEvent.setup()
    renderShell()
    expect(screen.getByText('Resumen del trabajo del equipo')).toBeInTheDocument()
    await user.click(within(nav()).getByRole('link', { name: 'Gantt' }))
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Gantt')
    expect(screen.getByText('Plan de trabajo por desarrollador')).toBeInTheDocument()
    expect(screen.getByRole('main')).toHaveAccessibleName('Gantt')
  })
})

describe('AppShell: panel de detalle', () => {
  it('Cerradas abre el panel con la tarea; navegar lo cierra; el Dashboard nunca lo muestra', async () => {
    const user = userEvent.setup()
    window.history.replaceState(null, '', '#/closed')
    renderShell()
    await user.click(screen.getByRole('button', { name: 'Abrir Bot cerrado' }))
    expect(screen.getByRole('dialog', { name: 'Bot cerrado' })).toBeInTheDocument()
    expect(screen.getByText(/seleccionada 50/)).toBeInTheDocument()

    await user.click(within(nav()).getByRole('link', { name: 'Dashboard' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    await user.click(within(nav()).getByRole('link', { name: 'Cerradas' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByText(/seleccionada null/)).toBeInTheDocument()
  })

  it('«atrás» también cierra el panel', async () => {
    const user = userEvent.setup()
    renderShell()
    await user.click(within(nav()).getByRole('link', { name: 'Cerradas' }))
    await user.click(screen.getByRole('button', { name: 'Abrir Bot cerrado' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    act(() => window.history.back())
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })
})

describe('AppShell: barra lateral', () => {
  it('muestra la marca, las secciones y la tarjeta de la persona con su rol', () => {
    renderShell(LEADER)
    const aside = screen.getByRole('complementary')
    expect(within(aside).getByText('Flowner')).toBeInTheDocument()
    expect(within(nav()).getByRole('list', { name: 'Principal' })).toBeInTheDocument()
    expect(within(nav()).getByRole('list', { name: 'Gestión' })).toBeInTheDocument()
    expect(within(aside).getByText(LEADER.name)).toBeInTheDocument()
    expect(within(aside).getByText('Líder')).toBeInTheDocument()
  })

  it('un desarrollador ve su rol y no ve Clientes', () => {
    renderShell(ANA)
    expect(within(screen.getByRole('complementary')).getByText('Desarrollador')).toBeInTheDocument()
    expect(within(nav()).queryByRole('link', { name: 'Clientes' })).not.toBeInTheDocument()
  })

  it('el contador de Pruebas va en el nombre del enlace', async () => {
    renderShell()
    expect(await screen.findByRole('link', { name: 'Pruebas (3)' })).toBeInTheDocument()
  })

  it('se pliega a solo iconos, lo recuerda y al volver a entrar sigue plegada', async () => {
    const user = userEvent.setup()
    const { unmount } = renderShell()
    const aside = screen.getByRole('complementary')
    expect(aside).toHaveAttribute('data-collapsed', 'false')

    await user.click(screen.getByRole('button', { name: 'Contraer barra lateral' }))
    expect(aside).toHaveAttribute('data-collapsed', 'true')
    expect(window.localStorage.getItem(SIDEBAR_KEY)).toBe('collapsed')
    // Plegada, los enlaces siguen teniendo nombre accesible.
    expect(within(nav()).getByRole('link', { name: 'Gantt' })).toHaveAttribute('title', 'Gantt')
    unmount()

    renderShell()
    expect(screen.getByRole('complementary')).toHaveAttribute('data-collapsed', 'true')
    await user.click(screen.getByRole('button', { name: 'Expandir barra lateral' }))
    expect(screen.getByRole('complementary')).toHaveAttribute('data-collapsed', 'false')
    expect(window.localStorage.getItem(SIDEBAR_KEY)).toBe('expanded')
  })

  it('el botón de plegar anuncia su estado con aria-expanded', async () => {
    const user = userEvent.setup()
    renderShell()
    const boton = screen.getByRole('button', { name: 'Contraer barra lateral' })
    expect(boton).toHaveAttribute('aria-expanded', 'true')
    await user.click(boton)
    expect(screen.getByRole('button', { name: 'Expandir barra lateral' })).toHaveAttribute('aria-expanded', 'false')
  })

  it('sin almacenamiento la barra se pliega igual', async () => {
    const user = userEvent.setup()
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('bloqueado')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('bloqueado')
    })
    renderShell()
    await user.click(screen.getByRole('button', { name: 'Contraer barra lateral' }))
    expect(screen.getByRole('complementary')).toHaveAttribute('data-collapsed', 'true')
  })
})

describe('AppShell: barra superior', () => {
  it('tiene «Nueva tarea», el interruptor de tema y el menú de usuario con iniciales', () => {
    renderShell(ANA)
    expect(screen.getByRole('button', { name: 'Nueva tarea' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tema claro' })).toBeInTheDocument()
    const menu = screen.getByRole('button', { name: ANA.name })
    expect(menu).toHaveAttribute('aria-haspopup', 'menu')
    expect(menu).toHaveTextContent('AD')
  })

  it('el interruptor cambia el tema, lo guarda y lo deja en <html>', async () => {
    const user = userEvent.setup()
    renderShell(ANA)
    const interruptor = screen.getByRole('button', { name: 'Tema claro' })
    await user.click(interruptor)
    expect(document.documentElement.getAttribute('data-theme')).toBe('light')
    expect(interruptor).toHaveAttribute('aria-pressed', 'true')
    expect(window.localStorage.getItem(THEME_KEY)).toBe('light')
    await user.click(interruptor)
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark')
  })
})

describe('AppShell: aviso de tareas por vencer', () => {
  const dueSoon = vi.mocked(api).dueSoon

  it('al entrar pide las tareas por vencer una vez y muestra el aviso', async () => {
    dueSoon.mockClear()
    dueSoon.mockResolvedValueOnce(makeDueSoon())
    renderShell(LEADER)
    const aviso = await screen.findByRole('region', { name: 'Tareas por vencer' })
    expect(within(aviso).getAllByRole('listitem')).toHaveLength(4)
    // El líder ve el responsable de cada tarea.
    expect(within(aviso).getByText('Allianz · Ana Desarrolladora')).toBeInTheDocument()
    expect(dueSoon).toHaveBeenCalledTimes(1)
    expect(window.sessionStorage.getItem(DUE_SOON_SEEN_KEY)).not.toBeNull()
  })

  it('recargar (volver a montar la carcasa en la misma sesión) no repite el aviso', async () => {
    dueSoon.mockClear()
    dueSoon.mockResolvedValue(makeDueSoon())
    const { unmount } = renderShell(ANA)
    await screen.findByRole('region', { name: 'Tareas por vencer' })
    unmount()
    renderShell(ANA)
    await screen.findByRole('navigation', { name: 'Secciones' })
    expect(dueSoon).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('region', { name: 'Tareas por vencer' })).not.toBeInTheDocument()
    dueSoon.mockResolvedValue({ today: '2026-11-26', window_business_days: 2, total: 0, items: [] })
  })

  it('«Ver en el Gantt» lleva al Gantt, cierra el aviso y deja el foco en el título de la vista', async () => {
    const user = userEvent.setup()
    dueSoon.mockResolvedValueOnce(makeDueSoon())
    renderShell(ANA)
    await user.click(await screen.findByRole('button', { name: 'Ver en el Gantt' }))
    expect(window.location.hash).toBe('#/gantt')
    expect(actual()).toBe('Gantt')
    expect(screen.queryByRole('region', { name: 'Tareas por vencer' })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1 })).toHaveFocus()
  })

  it('si ya está en el Gantt, «Ver en el Gantt» deja el foco en la vista y no en el <body>', async () => {
    const user = userEvent.setup()
    window.history.replaceState(null, '', '#/gantt')
    dueSoon.mockResolvedValueOnce(makeDueSoon())
    renderShell(ANA)
    await user.click(await screen.findByRole('button', { name: 'Ver en el Gantt' }))
    expect(window.location.hash).toBe('#/gantt')
    expect(screen.getByRole('heading', { level: 1 })).toHaveFocus()
  })

  it('cerrar el aviso con Escape (foco dentro) devuelve el foco al título de la vista', async () => {
    const user = userEvent.setup()
    dueSoon.mockResolvedValueOnce(makeDueSoon())
    renderShell(ANA)
    await screen.findByRole('region', { name: 'Tareas por vencer' })
    screen.getByRole('button', { name: 'Cerrar aviso de tareas por vencer' }).focus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('region', { name: 'Tareas por vencer' })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1 })).toHaveFocus()
  })

  it('sin tareas por vencer no sale nada', async () => {
    renderShell(ANA)
    await screen.findByRole('navigation', { name: 'Secciones' })
    await waitFor(() => expect(window.sessionStorage.getItem(DUE_SOON_SEEN_KEY)).not.toBeNull())
    expect(screen.queryByRole('region', { name: 'Tareas por vencer' })).not.toBeInTheDocument()
  })
})
