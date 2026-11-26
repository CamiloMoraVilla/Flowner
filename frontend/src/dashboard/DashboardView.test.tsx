/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { UserOut } from '../types.ts'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return { ...actual, api: { dashboard: vi.fn() } }
})

import { ApiError, api } from '../api/client.ts'
import { formatDateShort } from '../format/dates.ts'
import { ANA, LEADER } from '../tasks/taskFixtures.ts'
import { STATUS_COLORS } from './charts/palette.ts'
import { makeDashboard, makeGroup } from './dashboardFixtures.ts'
import DashboardView from './DashboardView.tsx'
import { clientSlices } from './groups.ts'

const mocked = vi.mocked(api)

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

beforeEach(() => {
  vi.resetAllMocks()
})

function renderView(user: UserOut = ANA, refreshKey = 0) {
  const onNavigate = vi.fn()
  const view = render(<DashboardView user={user} refreshKey={refreshKey} onNavigate={onNavigate} />)
  return { onNavigate, ...view }
}

async function loaded(user: UserOut = ANA) {
  const result = renderView(user)
  await screen.findByRole('button', { name: /^Entregados:/ })
  return result
}

describe('DashboardView: estados', () => {
  it('muestra un esqueleto mientras carga y luego las cifras', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    renderView()
    expect(screen.getByRole('status')).toHaveTextContent('Cargando el dashboard…')
    expect(await screen.findByRole('button', { name: /^Entregados:/ })).toBeInTheDocument()
    expect(screen.queryByText('Cargando el dashboard…')).not.toBeInTheDocument()
    expect(mocked.dashboard).toHaveBeenCalledWith('90d', undefined)
  })

  it('un error se avisa con «Reintentar», que vuelve a consultar', async () => {
    const user = userEvent.setup()
    mocked.dashboard.mockRejectedValueOnce(new ApiError(500, { detail: 'No se pudo cargar el dashboard.' }))
    mocked.dashboard.mockResolvedValue(makeDashboard())
    renderView()
    const alerta = await screen.findByRole('alert')
    expect(alerta).toHaveTextContent('No se pudo cargar el dashboard.')
    await user.click(within(alerta).getByRole('button', { name: 'Reintentar' }))
    // «Reintentar» desaparece al pulsarlo: el foco no cae al <body>, pasa a la propia vista.
    expect(screen.getByRole('region', { name: 'Dashboard' })).toHaveFocus()
    expect(await screen.findByRole('button', { name: /^Entregados:/ })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(mocked.dashboard).toHaveBeenCalledTimes(2)
  })

  it('un fallo que no es de la API muestra el mensaje genérico', async () => {
    mocked.dashboard.mockRejectedValue(new Error('boom'))
    renderView()
    expect(await screen.findByRole('alert')).toHaveTextContent('Ocurrió un error inesperado.')
  })

  it('sin tareas muestra el mensaje de vacío pero deja los filtros', async () => {
    mocked.dashboard.mockResolvedValue(
      makeDashboard({
        totals: {
          all: 0, scheduled: 0, in_progress: 0, paused: 0, testing: 0, delivered: 0,
          cancelled: 0, overdue: 0, active_today: 0,
        },
        by_type: { bot: 0, migration: 0, fix: 0 },
        by_client: [],
        series: [],
      }),
    )
    renderView()
    expect(await screen.findByText(/Todavía no hay tareas para mostrar/)).toBeInTheDocument()
    expect(screen.getByRole('radiogroup', { name: 'Periodo' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Entregados:/ })).not.toBeInTheDocument()
  })

  it('se recarga cuando cambia refreshKey', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    const { rerender, onNavigate } = await loaded()
    mocked.dashboard.mockResolvedValue(makeDashboard({ totals: { ...makeDashboard().totals, delivered: 99 } }))
    rerender(<DashboardView user={ANA} refreshKey={1} onNavigate={onNavigate} />)
    expect(await screen.findByRole('button', { name: /^Entregados: 99/ })).toBeInTheDocument()
    expect(mocked.dashboard).toHaveBeenCalledTimes(2)
  })
})

describe('DashboardView: filtros', () => {
  it('el periodo es un grupo de radios con 90 días por omisión', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    const grupo = screen.getByRole('radiogroup', { name: 'Periodo' })
    expect(within(grupo).getAllByRole('radio').map((r) => (r as HTMLInputElement).labels?.[0].textContent)).toEqual([
      '30 días',
      '90 días',
      'Este año',
      'Todo',
    ])
    expect(within(grupo).getByRole('radio', { name: '90 días' })).toBeChecked()
  })

  it.each([
    ['30 días', '30d'],
    ['Este año', 'year'],
    ['Todo', 'all'],
  ] as const)('elegir «%s» pide el rango %s sin recargar la página', async (etiqueta, clave) => {
    const user = userEvent.setup()
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    await user.click(screen.getByRole('radio', { name: etiqueta }))
    await waitFor(() => expect(mocked.dashboard).toHaveBeenLastCalledWith(clave, undefined))
    expect(screen.getByRole('radio', { name: etiqueta })).toBeChecked()
  })

  it('las flechas cambian de periodo con el teclado', async () => {
    const user = userEvent.setup()
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    screen.getByRole('radio', { name: '90 días' }).focus()
    await user.keyboard('{ArrowRight}')
    await waitFor(() => expect(mocked.dashboard).toHaveBeenLastCalledWith('year', undefined))
  })

  it('muestra el periodo que resolvió el backend', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    expect(screen.getByText('Periodo: del 26 ago al 24 nov')).toBeInTheDocument()
    expect(screen.getByText(`Actualizado el ${formatDateShort('2026-11-24')}`)).toBeInTheDocument()
  })

  it('en «Todo» (sin inicio) lo dice con palabras', async () => {
    mocked.dashboard.mockResolvedValue(
      makeDashboard({ range: { key: 'all', from: null, to: '2026-11-24', granularity: 'month' } }),
    )
    renderView()
    expect(await screen.findByText('Periodo: todo el historial, hasta el 24 nov')).toBeInTheDocument()
  })

  it('si el periodo cruza de año muestra el año en cada extremo', async () => {
    mocked.dashboard.mockResolvedValue(
      makeDashboard({ range: { key: '90d', from: '2025-12-20', to: '2026-03-19', granularity: 'week' } }),
    )
    renderView()
    expect(
      await screen.findByText(`Periodo: del ${formatDateShort('2025-12-20')} al ${formatDateShort('2026-03-19')}`),
    ).toBeInTheDocument()
  })

  it('«Solo las mías» envía developer_id con el id de la persona y se puede quitar', async () => {
    const user = userEvent.setup()
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    const interruptor = screen.getByRole('switch', { name: 'Solo las mías' })
    expect(interruptor).toHaveAttribute('aria-checked', 'false')
    await user.click(interruptor)
    await waitFor(() => expect(mocked.dashboard).toHaveBeenLastCalledWith('90d', ANA.id))
    expect(interruptor).toHaveAttribute('aria-checked', 'true')
    await user.click(interruptor)
    await waitFor(() => expect(mocked.dashboard).toHaveBeenLastCalledWith('90d', undefined))
    expect(interruptor).toHaveAttribute('aria-checked', 'false')
  })

  it('el interruptor y el rango se combinan', async () => {
    const user = userEvent.setup()
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded(LEADER)
    await user.click(screen.getByRole('radio', { name: '30 días' }))
    await user.click(screen.getByRole('switch', { name: 'Solo las mías' }))
    await waitFor(() => expect(mocked.dashboard).toHaveBeenLastCalledWith('30d', LEADER.id))
  })

  it('quien no es desarrollador no ve «Solo las mías»', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded({ ...LEADER, is_developer: false })
    expect(screen.queryByRole('switch')).not.toBeInTheDocument()
  })

  it('conserva las cifras anteriores mientras llegan las nuevas', async () => {
    const user = userEvent.setup()
    mocked.dashboard.mockResolvedValueOnce(makeDashboard())
    await loaded()
    mocked.dashboard.mockReturnValue(new Promise(() => undefined))
    await user.click(screen.getByRole('radio', { name: 'Todo' }))
    expect(screen.getByRole('region', { name: 'Dashboard' })).toHaveAttribute('aria-busy', 'true')
    expect(screen.getByRole('button', { name: /^Entregados:/ })).toBeInTheDocument()
  })
})

describe('DashboardView: tarjetas de cifras', () => {
  it('muestra las cifras del backend con su detalle', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    expect(screen.getByRole('button', { name: 'Entregados: 8, 5 en el periodo' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'En desarrollo: 6, 2 programadas' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'En pruebas: 3, esperan resultado' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Pausados: 1, sin consumir días' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Atrasados: 2, pasaron su fecha de fin' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Total general: 20, sin contar canceladas' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Canceladas: 2' })).toBeInTheDocument()
  })

  it.each([
    [/^Entregados:/, 'closed'],
    [/^En desarrollo:/, 'gantt'],
    [/^En pruebas:/, 'testing'],
    [/^Pausados:/, 'gantt'],
    [/^Atrasados:/, 'gantt'],
    [/^Total general:/, 'gantt'],
    [/^Canceladas:/, 'closed'],
  ] as const)('la tarjeta %s navega a %s', async (nombre, ruta) => {
    const user = userEvent.setup()
    mocked.dashboard.mockResolvedValue(makeDashboard())
    const { onNavigate } = await loaded()
    await user.click(screen.getByRole('button', { name: nombre }))
    expect(onNavigate).toHaveBeenCalledWith(ruta)
    expect(onNavigate).toHaveBeenCalledTimes(1)
  })

  it('la tarjeta «Tareas abiertas por tipo» muestra las cifras del backend y va bajo las cifras principales', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    const { container } = await loaded()
    const tarjeta = screen.getByRole('region', { name: 'Tareas abiertas por tipo' })
    expect(within(tarjeta).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Bot7', 'Migración3', 'Fix2'])
    expect(within(tarjeta).getByRole('img')).toHaveAccessibleName(
      'Tareas abiertas por tipo: Bot 7, Migración 3, Fix 2',
    )
    // Fuera de la rejilla de tarjetas (esa sigue con sus ocho) y después de las cifras principales.
    expect(container.querySelectorAll('.dash-grid > .dash-card--types')).toHaveLength(0)
    const cifras = screen.getByRole('region', { name: 'Cifras principales' })
    expect(cifras.compareDocumentPosition(tarjeta) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('«Solo las mías» pide el filtro y la tarjeta muestra las cifras de la respuesta', async () => {
    const user = userEvent.setup()
    mocked.dashboard.mockResolvedValue(makeDashboard())
    renderView()
    await screen.findByRole('button', { name: /^Entregados:/ })
    mocked.dashboard.mockResolvedValue(makeDashboard({ by_type: { bot: 1, migration: 0, fix: 1 } }))
    await user.click(screen.getByRole('switch', { name: 'Solo las mías' }))
    await waitFor(() =>
      expect(
        within(screen.getByRole('region', { name: 'Tareas abiertas por tipo' })).getByRole('img'),
      ).toHaveAccessibleName('Tareas abiertas por tipo: Bot 1, Migración 0, Fix 1'),
    )
    expect(mocked.dashboard).toHaveBeenLastCalledWith('90d', ANA.id)
  })

  it('la tarjeta de atrasadas es siempre de vidrio rojo, también con cero atrasadas', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard({ totals: { ...makeDashboard().totals, overdue: 0 } }))
    await loaded()
    expect(screen.getByRole('button', { name: /^Atrasados: 0/ })).toHaveClass('dash-kpi--alert')
  })
})

describe('DashboardView: gráficas y listas', () => {
  it('la serie por periodo usa los rótulos del backend', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    const tabla = screen.getByRole('table', { name: /Entregas y tareas creadas por semana/ })
    const filas = within(tabla).getAllByRole('row').slice(1)
    expect(filas.map((fila) => within(fila).getByRole('rowheader').textContent)).toEqual([
      '27 oct',
      '3 nov',
      '10 nov',
      '17 nov',
    ])
  })

  it('la etiqueta del punto semanal dice «Semana del 10 nov» (con el rótulo del backend)', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    const grafica = screen.getByRole('img', { name: /^Entregas y tareas creadas por semana/ })
    expect(grafica).toHaveAccessibleName(/Semana del 10 nov: Entregadas/)
    fireEvent.mouseEnter(screen.getAllByTestId('line-hit')[2])
    expect(screen.getByTestId('line-tooltip')).toHaveTextContent(/^Semana del 10 nov: Entregadas/)
  })

  it('con granularidad mensual la etiqueta del punto no antepone «Semana del»', async () => {
    mocked.dashboard.mockResolvedValue(
      makeDashboard({
        range: { key: 'year', from: '2026-01-01', to: '2026-11-24', granularity: 'month' },
        series: [{ start: '2026-10-01', end: '2026-10-31', label: 'oct 2026', delivered: 2, created: 3 }],
      }),
    )
    renderView()
    await screen.findByRole('button', { name: /^Entregados:/ })
    fireEvent.mouseEnter(screen.getAllByTestId('line-hit')[0])
    expect(screen.getByTestId('line-tooltip')).toHaveTextContent(/^oct 2026: Entregadas 2, Creadas 3/)
  })

  it('«Entregadas» usa el verde de estado y «Creadas» un color categórico; el anillo por cliente solo categóricos', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    const { container } = await loaded()
    const trazos = [...container.querySelectorAll<SVGPathElement>('.dash-line-path')]
    expect(trazos.map((trazo) => trazo.style.stroke)).toEqual(['var(--dash-delivered)', 'var(--dash-c1)'])
    const estados = Object.values(STATUS_COLORS) as string[]
    for (const arco of container.querySelectorAll<SVGCircleElement>('.dash-donut-arc')) {
      expect(estados).not.toContain(arco.style.stroke)
      expect(arco.style.stroke).toMatch(/^var\(--dash-c[1-6]\)$/)
    }
  })

  it('las tarjetas de cifras llevan icono y cada una su color de estado (vidrio, ninguna de relleno sólido)', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    const { container } = await loaded()
    expect(container.querySelectorAll('.dash-kpi .dash-kpi-icon svg')).toHaveLength(6)
    expect(screen.getByRole('button', { name: /^Entregados:/ })).toHaveClass('dash-kpi--success')
    expect(screen.getByRole('button', { name: /^En desarrollo:/ })).toHaveClass('dash-kpi--in-progress')
    expect(screen.getByRole('button', { name: /^En pruebas:/ })).toHaveClass('dash-kpi--testing')
    expect(screen.getByRole('button', { name: /^Pausados:/ })).toHaveClass('dash-kpi--paused')
    expect(screen.getByRole('button', { name: /^Atrasados:/ })).toHaveClass('dash-kpi--alert')
    expect(screen.getByRole('button', { name: /^Total general:/ })).toHaveClass('dash-kpi--primary')
  })

  it('las ocho tarjetas se reparten sin huecos: la línea y «Últimas entregas» llevan su clase de ancho', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    const { container } = await loaded()
    const tarjetas = [...container.querySelectorAll('.dash-grid > .dash-card')]
    expect(tarjetas).toHaveLength(8)
    expect(tarjetas[0]).toHaveClass('dash-card--line')
    expect(tarjetas[7]).toHaveClass('dash-card--recent')
  })

  it('con granularidad mensual lo dice y usa «Mes»', async () => {
    mocked.dashboard.mockResolvedValue(
      makeDashboard({
        range: { key: 'year', from: '2026-01-01', to: '2026-11-24', granularity: 'month' },
        series: [{ start: '2026-10-01', end: '2026-10-31', label: 'oct 2026', delivered: 2, created: 3 }],
      }),
    )
    renderView()
    const tabla = await screen.findByRole('table', { name: /Entregas y tareas creadas por mes/ })
    expect(within(tabla).getByRole('columnheader', { name: 'Mes' })).toBeInTheDocument()
    expect(within(tabla).getByRole('rowheader', { name: 'oct 2026' })).toBeInTheDocument()
  })

  it('bots por cliente: total al centro y leyenda con cantidad y porcentaje', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    const tabla = screen.getByRole('table', { name: 'Bots por cliente' })
    const filas = within(tabla).getAllByRole('row').slice(1)
    expect(filas).toHaveLength(5)
    expect(filas[0].textContent).toBe('Alfa840,0 %')
    const anillo = screen.getByRole('img', { name: /^Bots por cliente/ }) as unknown as HTMLElement
    expect(within(anillo).getByText('20')).toBeInTheDocument()
    expect(anillo).toHaveAccessibleName(/Alfa 8 \(40,0 %\)/)
  })

  it('bots por responsable: una fila por persona con su total y porcentaje', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    const tabla = screen.getByRole('table', { name: 'Bots por responsable y estado' })
    const filas = within(tabla).getAllByRole('row').slice(1)
    expect(filas.map((fila) => within(fila).getByRole('rowheader').textContent)).toEqual([
      'Ana Desarrolladora',
      'Bruno Desarrollador',
      'Lucía Líder',
    ])
    expect(within(filas[0]).getAllByRole('cell').map((c) => c.textContent)).toEqual([
      '4', '3', '1', '1', '0', '9', '45,0 %',
    ])
  })

  it('carga del equipo: un anillo por desarrollador con «2/3» y su estado en texto', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    expect(screen.getByRole('img', { name: 'Ana Desarrolladora: 3/3, Al límite' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Bruno Desarrollador: 2/3, Casi al límite' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Lucía Líder: 1/3, Con cupo' })).toBeInTheDocument()
    const carga = screen.getByRole('region', { name: 'Carga del equipo' })
    const figuras = [...carga.querySelectorAll('.dash-ring')]
    expect(figuras.map((f) => f.className)).toEqual([
      'dash-ring dash-ring--alert',
      'dash-ring dash-ring--warning',
      'dash-ring dash-ring--normal',
    ])
    expect(screen.getByRole('table', { name: 'Tareas activas hoy por desarrollador' })).toBeInTheDocument()
  })

  it('calidad: aprobación a la primera, pruebas y promedios con coma', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    expect(screen.getByRole('img', { name: 'Aprobación a la primera: 75,0 %' })).toBeInTheDocument()
    const valor = (nombre: string) => screen.getByText(nombre).nextElementSibling?.textContent
    expect(valor('Pruebas aprobadas')).toBe('6')
    expect(valor('Pruebas falladas')).toBe('2')
    expect(valor('Días promedio en pruebas')).toBe('1,2')
    expect(valor('Ciclo promedio (días hábiles)')).toBe('7,5')
  })

  it('calidad sin datos muestra «—»', async () => {
    mocked.dashboard.mockResolvedValue(
      makeDashboard({
        quality: {
          avg_cycle_business_days: null,
          avg_testing_business_days: null,
          tests_passed: 0,
          tests_failed: 0,
          first_pass_pct: null,
        },
      }),
    )
    renderView()
    await screen.findByRole('button', { name: /^Entregados:/ })
    const valor = (nombre: string) => screen.getByText(nombre).nextElementSibling?.textContent
    expect(valor('Días promedio en pruebas')).toBe('—')
    expect(valor('Ciclo promedio (días hábiles)')).toBe('—')
    expect(screen.getByRole('img', { name: /^Aprobación a la primera: —/ })).toBeInTheDocument()
  })

  it('próximos vencimientos, atrasadas y últimas entregas', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard())
    await loaded()
    const proximos = screen.getByRole('region', { name: 'Próximos vencimientos' })
    expect(within(proximos).getByText('Bot de conciliación')).toBeInTheDocument()
    // El texto con puntos suspensivos conserva su valor completo en un title.
    expect(within(proximos).getByText('Alfa · Ana Desarrolladora')).toHaveAttribute('title', 'Alfa · Ana Desarrolladora')
    expect(within(proximos).getByText('Bot de conciliación')).toHaveAttribute('title', 'Bot de conciliación')
    expect(within(proximos).getByText(`Vence ${formatDateShort('2026-11-26')}`)).toBeInTheDocument()

    const atrasadas = screen.getByRole('region', { name: 'Atrasadas' })
    expect(within(atrasadas).getByText('4 días hábiles de atraso')).toBeInTheDocument()
    expect(within(atrasadas).getByText('1 día hábil de atraso')).toBeInTheDocument()

    const ultimas = screen.getByRole('region', { name: 'Últimas entregas' })
    expect(within(ultimas).getByText('Entregada')).toHaveClass('badge--delivered')
    expect(within(ultimas).getByText('Cancelada')).toHaveClass('badge--cancelled')
    expect(within(ultimas).getByText(formatDateShort('2026-11-20'))).toBeInTheDocument()
  })

  it('las listas vacías lo dicen', async () => {
    mocked.dashboard.mockResolvedValue(makeDashboard({ upcoming: [], overdue: [], recent: [] }))
    await loaded()
    expect(screen.getByText('No hay tareas por vencer.')).toBeInTheDocument()
    expect(screen.getByText('No hay tareas atrasadas.')).toBeInTheDocument()
    expect(screen.getByText('Todavía no hay tareas cerradas.')).toBeInTheDocument()
  })
})

describe('clientSlices: los 5 mayores y «Otros»', () => {
  it('con 5 o menos clientes no agrega «Otros»', () => {
    const slices = clientSlices([makeGroup({ id: 1 }), makeGroup({ id: 2 })])
    expect(slices.map((s) => s.label)).toEqual(['Alfa', 'Alfa'])
  })

  it('con más suma cantidades y porcentajes del resto', () => {
    const grupos = [10, 9, 8, 7, 6, 5, 4].map((total, index) =>
      makeGroup({ id: index + 1, name: `C${index + 1}`, total, share_pct: total }),
    )
    const slices = clientSlices(grupos)
    expect(slices.map((s) => s.label)).toEqual(['C1', 'C2', 'C3', 'C4', 'C5', 'Otros'])
    expect(slices[5]).toMatchObject({ key: 'others', value: 9, pct: 9 })
  })
})

describe('DashboardView: paleta de estados (CSS)', () => {
  const css = readFileSync(join(process.cwd(), 'src', 'dashboard', 'dashboard.css'), 'utf8')
  const tokens = readFileSync(join(process.cwd(), 'src', 'styles', 'tokens.css'), 'utf8')
  const regla = (selector: string) =>
    [...css.matchAll(new RegExp(`${selector.replace(/[.[\]()]/g, '\\$&')} \\{[^}]*\\}`, 'g'))]
      .map((m) => m[0])
      .join('\n')

  it('las tarjetas son de vidrio: ninguna lleva el relleno sólido amarillo ni su texto de contraste', () => {
    const tarjeta = regla('.dash-kpi')
    expect(tarjeta).toContain('--kpi-tint-start: 34%')
    expect(tarjeta).not.toMatch(/background:\s*var\(--status-in-progress/)
    expect(regla('.dash-kpi--in-progress')).toContain('--kpi-tone: var(--status-in-progress')
    expect(regla('.dash-kpi--paused')).toContain('--kpi-tone: var(--status-paused')
    expect(regla('.dash-kpi--primary')).toContain('--kpi-tone: var(--accent')
  })

  it('los valores de respaldo de --dash-* coinciden con los tokens del tema oscuro', () => {
    const oscuro = (nombre: string) =>
      tokens.match(new RegExp(`--${nombre}: (#[0-9a-fA-F]{6})`))?.[1].toLowerCase()
    for (const [dash, token] of [
      ['--dash-scheduled', 'status-scheduled'],
      ['--dash-in-progress', 'status-in-progress'],
      ['--dash-paused', 'status-paused'],
      ['--dash-testing', 'status-testing'],
      ['--dash-delivered', 'status-delivered'],
      ['--dash-cancelled', 'status-cancelled'],
      ['--dash-c3', 'chart-3'],
    ]) {
      const respaldo = css.match(new RegExp(`${dash}: var\\(--${token}, (#[0-9a-fA-F]{6})\\)`))?.[1].toLowerCase()
      expect(respaldo, dash).toBe(oscuro(token))
    }
  })

  it('los colores de estado de las gráficas salen de variables --dash-* y son seis distintos', () => {
    const valores = Object.values(STATUS_COLORS)
    expect(new Set(valores).size).toBe(valores.length)
    for (const valor of valores) expect(valor).toMatch(/^var\(--dash-[a-z-]+\)$/)
  })
})
