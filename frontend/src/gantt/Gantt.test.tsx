/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { makeGanttFixture } from './fixtures.ts'
import Gantt from './Gantt.tsx'

type Observador = (entries: { contentRect: { width: number } }[]) => void

/** ResizeObserver simulado: guarda el callback para poder «medir» el contenedor desde la prueba. */
function simularResizeObserver() {
  const registro: { callback: Observador | null } = { callback: null }
  class FalsoResizeObserver {
    constructor(callback: Observador) {
      registro.callback = callback
    }
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal('ResizeObserver', FalsoResizeObserver)
  return {
    medir(width: number) {
      act(() => registro.callback?.([{ contentRect: { width } }]))
    },
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

/** Lee la hoja de estilos del componente (la prueba no carga CSS, así se revisan sus reglas). */
const css = readFileSync(join(process.cwd(), 'src', 'gantt', 'Gantt.css'), 'utf8')

function setup(overrides: { selectedTaskId?: number | null; data?: ReturnType<typeof makeGanttFixture> } = {}) {
  const onSelectTask = vi.fn()
  const data = overrides.data ?? makeGanttFixture()
  const result = render(
    <Gantt data={data} onSelectTask={onSelectTask} selectedTaskId={overrides.selectedTaskId} />,
  )
  return { onSelectTask, data, ...result }
}

describe('Gantt: estructura y roles', () => {
  it('cada tarea es un botón con su etiqueta accesible completa', () => {
    setup()
    expect(screen.getAllByRole('button')).toHaveLength(10)
    expect(
      screen.getByRole('button', {
        name: 'Bot de cobranzas, Bot · Categoría 1, Carla Mejía, 20 nov – 24 nov 2026, En desarrollo, atrasada desde 25 nov 2026',
      }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: 'Portal de clientes, Bot · Categoría 4, Bruno Salazar, desde 23 nov 2026 (sin fecha de fin), Pausada',
      }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: 'Integración API de facturación, Bot · Categoría 3, Ana Rojas, 17 nov – 27 nov 2026, En desarrollo',
      }),
    ).toBeInTheDocument()
  })

  it('todas las barras se alcanzan con Tab, en orden de fila, carril e inicio', async () => {
    const user = userEvent.setup()
    setup()
    const orden: string[] = []
    for (let i = 0; i < 10; i += 1) {
      await user.tab()
      orden.push(document.activeElement?.getAttribute('data-task-id') ?? '')
    }
    expect(orden).toEqual(['101', '104', '102', '103', '201', '202', '301', '302', '303', '401'])
  })

  it('muestra un desarrollador por fila y «líder» solo bajo el líder', () => {
    const { container } = setup()
    const nombres = [...container.querySelectorAll('.gantt-developer-name')].map((n) => n.textContent)
    expect(nombres).toEqual(['Ana Rojas', 'Bruno Salazar', 'Carla Mejía', 'Diego Torres'])
    const roles = [...container.querySelectorAll('.gantt-developer-role')]
    expect(roles).toHaveLength(1)
    expect(roles[0].textContent).toBe('líder')
  })

  it('«Sin tareas en este periodo» aparece solo en filas vacías', () => {
    const data = makeGanttFixture()
    data.rows[1].tasks = []
    setup({ data })
    expect(screen.getAllByText('Sin tareas en este periodo')).toHaveLength(1)
  })
})

describe('Gantt: dibujo', () => {
  it('sombrea exactamente los días con business: false y nombra el festivo', () => {
    const data = makeGanttFixture()
    const { container } = setup({ data })
    const sombreadas = [...container.querySelectorAll('rect.gantt-off')].map((r) => r.getAttribute('data-date'))
    expect(sombreadas).toEqual(data.days.filter((d) => !d.business).map((d) => d.date))
    expect(screen.getByText('Inmaculada Concepción', { selector: 'rect title' })).toBeInTheDocument()
    expect(container.querySelectorAll('.gantt-holiday-mark')).toHaveLength(1)
  })

  it('la cabecera trae el mes, la letra y el número de cada día', () => {
    const { container } = setup()
    const meses = [...container.querySelectorAll('.gantt-month')].map((m) => m.textContent)
    expect(meses).toEqual(['Noviembre de 2026', 'Diciembre de 2026'])
    const dia = container.querySelector('.gantt-day[data-date="2026-11-26"]')!
    expect(dia.querySelector('.gantt-weekday')?.textContent).toBe('J')
    expect(dia.querySelector('.gantt-daynum')?.textContent).toBe('26')
    expect(container.querySelectorAll('.gantt-day')).toHaveLength(28)
  })

  it('dibuja la línea de hoy solo si hoy está en el rango', () => {
    const { container, unmount } = setup()
    expect(container.querySelectorAll('.gantt-today-line')).toHaveLength(1)
    expect(container.querySelectorAll('.gantt-today-dot')).toHaveLength(1)
    unmount()

    const data = makeGanttFixture()
    data.today = '2027-05-05'
    const fuera = setup({ data })
    expect(fuera.container.querySelector('.gantt-today-line')).toBeNull()
    expect(fuera.container.querySelector('.gantt-today-dot')).toBeNull()
  })

  it('las pausas llevan trazo discontinuo y las de trabajo no', () => {
    const { container } = setup()
    const portal = screen.getByRole('button', { name: /^Portal de clientes/ })
    const pausa = portal.querySelector('path[data-kind="pause"]')!
    const trabajo = portal.querySelector('path[data-kind="work"]')!
    expect(pausa.getAttribute('stroke-dasharray')).toBe('4 3')
    expect(trabajo.getAttribute('stroke-dasharray')).toBeNull()
    expect(container.querySelectorAll('path[data-kind="pause"]')).toHaveLength(2)
  })

  it('una pausa ancha lleva el texto «Pausada» (no solo el color)', () => {
    setup()
    const conciliacion = screen.getByRole('button', { name: /^Conciliación bancaria/ })
    expect(within(conciliacion).getByText('Pausada')).toBeInTheDocument()
  })

  it('la atrasada se marca con clase, con el texto «Atrasada» y con el nombre accesible', () => {
    setup()
    const bot = screen.getByRole('button', { name: /^Bot de cobranzas/ })
    expect(bot).toHaveClass('gantt-bar-overdue')
    expect(within(bot).getByText('Atrasada')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Reporte mensual/ })).not.toHaveClass('gantt-bar-overdue')
  })

  it('el tramo atrasado va rayado, con contorno continuo y sin el trazo discontinuo de la pausa', () => {
    const { container } = setup()
    const bot = screen.getByRole('button', { name: /^Bot de cobranzas/ })
    expect(bot).toHaveClass('gantt-bar-has-overdue')
    const atrasado = bot.querySelector('path[data-kind="overdue"]')!
    expect(atrasado).toHaveClass('gantt-seg-overdue')
    expect(atrasado.getAttribute('data-from')).toBe('2026-11-25')
    expect(atrasado.getAttribute('data-to')).toBe('2026-11-26')
    expect(atrasado.getAttribute('stroke-dasharray')).toBeNull()
    const relleno = atrasado.getAttribute('fill')!
    expect(relleno).toMatch(/^url\(#.+\)$/)
    expect(container.querySelector(`pattern[id="${relleno.slice(5, -1)}"]`)).not.toBeNull()
    // El trabajo anterior conserva su identidad de tarea.
    expect(bot.querySelector('path[data-kind="work"]')).toHaveClass('gantt-seg-work')
    expect(container.querySelectorAll('path[data-kind="overdue"]')).toHaveLength(1)
  })

  it('sin tramo atrasado (respuesta antigua) la atrasada conserva el contorno rojo en el trabajo', () => {
    const data = makeGanttFixture()
    data.rows[2].tasks[1].segments = [{ kind: 'work', from: '2026-11-20', to: '2026-11-24' }]
    setup({ data })
    const bot = screen.getByRole('button', { name: /^Bot de cobranzas/ })
    expect(bot).toHaveClass('gantt-bar-overdue')
    expect(bot).not.toHaveClass('gantt-bar-has-overdue')
    expect(bot.querySelector('path[data-kind="overdue"]')).toBeNull()
    expect(bot.getAttribute('aria-label')).toMatch(/, atrasada$/)
  })

  it('la barra lleva la clase de su estado (no la de su tipo) y el Fix muestra «título · N d»', () => {
    const data = makeGanttFixture()
    data.rows[2].tasks[2].segments = [{ kind: 'work', from: '2026-11-30', to: '2026-12-11' }]
    setup({ data })
    const fix = screen.getByRole('button', { name: /^Error en cierre contable/ })
    expect(fix).toHaveClass('gantt-bar-status-scheduled') // un Fix programado es azul como cualquier programada
    expect(fix.textContent).toBe('Error en cierre contable · 2 d') // sin repetir «Fix»
    const enCurso = screen.getByRole('button', { name: /^Reporte mensual/ })
    expect(enCurso).toHaveClass('gantt-bar-status-in_progress')
    expect(enCurso.textContent).toBe('Reporte mensual de ventas · cat. 2')
    const pausada = screen.getByRole('button', { name: /^Portal de clientes/ })
    expect(pausada).toHaveClass('gantt-bar-status-paused')
    for (const barra of screen.getAllByRole('button')) {
      expect(barra.getAttribute('class')).not.toMatch(/gantt-bar-(task|fix)\b/)
    }
  })

  it('cada barra tiene exactamente una clase de estado, la de su tarea', () => {
    const { data } = setup()
    const estados = new Map(data.rows.flatMap((fila) => fila.tasks).map((t) => [String(t.id), t.status]))
    for (const barra of screen.getAllByRole('button')) {
      const clases = [...barra.classList].filter((c) => c.startsWith('gantt-bar-status-'))
      expect(clases).toEqual([`gantt-bar-status-${estados.get(barra.getAttribute('data-task-id')!)}`])
    }
  })

  it('una Migración se muestra como «título · cat. N»: el tipo lo dice el glifo, no «Mig.»', () => {
    const data = makeGanttFixture()
    data.rows[2].tasks[2].segments = [{ kind: 'work', from: '2026-11-30', to: '2026-12-11' }]
    for (const row of data.rows) {
      for (const task of row.tasks) if (task.title === 'Reporte mensual de ventas') task.type = 'migration'
    }
    setup({ data })
    const migracion = screen.getByRole('button', { name: /^Reporte mensual/ })
    expect(migracion).toHaveClass('gantt-bar-status-in_progress')
    expect(migracion.textContent).toBe('Reporte mensual de ventas · cat. 2')
    expect(migracion.querySelector('svg.gantt-glyph')?.getAttribute('data-type')).toBe('migration')
    // El tipo sigue diciéndose en texto en el nombre accesible.
    expect(migracion.getAttribute('aria-label')).toMatch(/^Reporte mensual de ventas, Migración · Categoría 2, Ana Rojas, /)
  })

  it('el nombre accesible de un Fix dice «Fix de N días hábiles»', () => {
    setup()
    expect(screen.getByRole('button', { name: /^Error en cierre contable, Fix de 2 días hábiles, Carla Mejía, / })).toBeInTheDocument()
  })

  it('recorta con puntos suspensivos el texto que no cabe', () => {
    setup()
    const ajuste = screen.getByRole('button', { name: /^Ajuste de permisos/ })
    expect(ajuste.textContent).toMatch(/…$/)
    expect(ajuste.textContent!.length).toBeLessThan('Ajuste de permisos · cat. 1'.length)
  })

  it('resalta la tarea seleccionada', () => {
    setup({ selectedTaskId: 103 })
    expect(screen.getByRole('button', { name: /^Ajuste de permisos/ })).toHaveClass('gantt-bar-selected')
    expect(screen.getByRole('button', { name: /^Reporte mensual/ })).not.toHaveClass('gantt-bar-selected')
  })

  it('la leyenda tiene los grupos Estado y Tipo, más los días no hábiles', () => {
    setup()
    const leyenda = screen.getByRole('group', { name: 'Leyenda del Gantt' })
    const textos = (nombre: string) =>
      within(within(leyenda).getByRole('list', { name: nombre }))
        .getAllByRole('listitem')
        .map((li) => li.textContent)
    expect(textos('Estado')).toEqual([
      'Programada',
      'En desarrollo',
      'Pausada',
      'Tramo en pausa',
      'Atrasada («!» si la barra es angosta)',
    ])
    expect(textos('Tipo')).toEqual(['Bot', 'Migración', 'Fix'])
    expect(textos('Calendario')).toEqual(['Sábado, domingo o festivo'])
  })

  it('la leyenda de tipo lleva el glifo de cada tipo, decorativo (aria-hidden)', () => {
    setup()
    const tipos = within(screen.getByRole('list', { name: 'Tipo' }))
    const glifos = tipos.getAllByRole('listitem').map((li) => li.querySelector('svg.gantt-glyph'))
    expect(glifos.map((g) => g?.getAttribute('data-type'))).toEqual(['bot', 'migration', 'fix'])
    for (const glifo of glifos) expect(glifo?.getAttribute('aria-hidden')).toBe('true')
    // El glifo de la leyenda no necesita halo.
    expect(glifos[0]?.querySelector('.gantt-glyph-halo')).toBeNull()
  })

  it('los cuadritos de la leyenda de estado usan una clase por estado', () => {
    const { container } = setup()
    for (const estado of ['scheduled', 'in-progress', 'paused', 'pause', 'overdue', 'off']) {
      expect(container.querySelector(`.gantt-legend .gantt-swatch-${estado}`), estado).not.toBeNull()
    }
  })

  it('la línea de tiempo mide días × ancho de día en píxeles reales (viewBox igual, sin escalar)', () => {
    const { container } = setup()
    const svg = container.querySelector('svg.gantt-timeline')!
    // Sin poder medir (jsdom) el contenedor vale 1280: floor((1278 − 180) / 28) = 39 px por día.
    expect(svg.getAttribute('width')).toBe(String(28 * 39))
    expect(svg.getAttribute('viewBox')).toMatch(new RegExp(`^0 0 ${28 * 39} \\d+$`))
  })
})

describe('Gantt: columna fija y ancho por contenedor', () => {
  it('los nombres van en una columna aparte, con la misma altura que la línea de tiempo', () => {
    const { container } = setup()
    const nombres = container.querySelector('svg.gantt-names')!
    const tiempo = container.querySelector('svg.gantt-timeline')!
    expect(nombres.parentElement).toBe(tiempo.parentElement)
    expect(nombres.parentElement).toHaveClass('gantt-canvas')
    expect(nombres.getAttribute('width')).toBe('180')
    expect(nombres.getAttribute('height')).toBe(tiempo.getAttribute('height'))
    expect(nombres.querySelectorAll('.gantt-developer-name')).toHaveLength(4)
    expect(tiempo.querySelectorAll('.gantt-developer-name')).toHaveLength(0)
    // Las filas se alinean: mismos separadores horizontales en ambas columnas.
    const ys = (svg: Element) => [...svg.querySelectorAll('.gantt-line-row')].map((l) => l.getAttribute('y1'))
    expect(ys(nombres)).toEqual(ys(tiempo))
  })

  it('la columna de nombres es sticky a la izquierda con fondo de superficie (CSS)', () => {
    const regla = css.match(/\.gantt-names \{[^}]*\}/)?.[0] ?? ''
    expect(regla).toContain('position: sticky')
    expect(regla).toContain('left: 0')
    expect(regla).toContain('background: var(--surface)')
    expect(css.match(/\.gantt-scroll \{[^}]*\}/)?.[0]).toContain('overflow-x: auto')
  })

  it('el texto de las barras es --text con halo (paint-order: stroke), sin colores atenuados (CSS)', () => {
    const regla = css.match(/\.gantt-bar-text,[^{]*\{[^}]*\}/)?.[0] ?? ''
    expect(regla).toContain('fill: var(--text)')
    expect(regla).toContain('paint-order: stroke')
    expect(regla).toContain('stroke: var(--surface)')
    for (const bloque of css.match(/\.gantt-bar-(title|kind|tag|segment-label)[^{]*\{[^}]*\}/g) ?? []) {
      expect(bloque).not.toMatch(/var\(--(text-muted|pause|overdue)\)/)
    }
    expect(css.match(/\.gantt-tooltip-title \{[^}]*\}/)?.[0]).toContain('overflow-wrap: anywhere')
  })

  it('un nombre largo se recorta por ancho (no a 19 letras) y el nombre completo queda en <title>', () => {
    const data = makeGanttFixture()
    data.rows[2].developer.name = 'Carla Desarrolladora Rodríguez'
    data.rows[3].developer.name = 'Diego Torres Ayala'
    const { container } = setup({ data })
    const nombres = [...container.querySelectorAll('.gantt-developer')]
    const larga = nombres[2]
    expect(larga.querySelector('title')?.textContent).toBe('Carla Desarrolladora Rodríguez')
    const visible = larga.querySelector('.gantt-developer-name')!.textContent!
    expect(visible.endsWith('…')).toBe(true)
    expect(visible.length).toBeGreaterThanOrEqual(20)
    expect(nombres[3].querySelector('.gantt-developer-name')?.textContent).toBe('Diego Torres Ayala')
  })

  it('el ancho de día sale del contenedor medido con ResizeObserver', () => {
    const observador = simularResizeObserver()
    const { container } = setup()
    const tiempo = () => container.querySelector('svg.gantt-timeline')!.getAttribute('width')

    observador.medir(1330) // 1328 útiles → floor(1148 / 28) = 41
    expect(tiempo()).toBe(String(28 * 41))
    observador.medir(1280) // 4 semanas caben en 1280 px sin scroll: 39 × 28 + 180 ≤ 1278
    expect(Number(tiempo()) + 180).toBeLessThanOrEqual(1278)
    expect(tiempo()).toBe(String(28 * 39))
    observador.medir(2000) // máximo 56
    expect(tiempo()).toBe(String(28 * 56))
    observador.medir(500) // por debajo del mínimo (28) se queda en el mínimo y hay scroll
    expect(tiempo()).toBe(String(28 * 28))
  })

  it('con poco ancho no hay texto vacío en las barras y las pausas no escriben nada', () => {
    const observador = simularResizeObserver()
    const { container } = setup()
    observador.medir(500)
    const textos = [...container.querySelectorAll('.gantt-bar text')]
    expect(textos.length).toBeGreaterThan(0)
    for (const texto of textos) {
      expect(texto.textContent!.trim()).not.toBe('')
    }
    expect(container.querySelectorAll('.gantt-bar-segment-label-pause')).toHaveLength(0)
    // Pero cada barra sigue diciéndolo todo por accesibilidad.
    expect(screen.getAllByRole('button')).toHaveLength(10)
  })

  it('con mucho ancho la pausa escribe «Pausada · N días hábiles»', () => {
    const observador = simularResizeObserver()
    const data = makeGanttFixture()
    const tarea = data.rows[2].tasks[0]
    tarea.pauses = [{ id: 10, paused_on: '2026-11-23', resumed_on: '2026-11-27', business_days: 4 }]
    tarea.segments = [
      { kind: 'work', from: '2026-11-19', to: '2026-11-20' },
      { kind: 'pause', from: '2026-11-23', to: '2026-11-26' },
      { kind: 'work', from: '2026-11-27', to: '2026-12-03' },
    ]
    setup({ data })
    observador.medir(2000)
    const conciliacion = screen.getByRole('button', { name: /^Conciliación bancaria/ })
    expect(within(conciliacion).getByText('Pausada · 4 días hábiles')).toBeInTheDocument()
  })
})

describe('Gantt: identidad de las barras', () => {
  it('cada barra lleva data-task-id con el id de la tarea', () => {
    setup()
    const ids = screen.getAllByRole('button').map((b) => b.getAttribute('data-task-id'))
    expect(ids.sort()).toEqual(['101', '102', '103', '104', '201', '202', '301', '302', '303', '401'])
  })

  it('al recargar con datos nuevos los nodos se conservan y el foco no se pierde', () => {
    const data = makeGanttFixture()
    const onSelectTask = vi.fn()
    const { rerender } = render(<Gantt data={data} onSelectTask={onSelectTask} />)
    const barra = screen.getByRole('button', { name: /^Ajuste de permisos/ })
    barra.focus()
    expect(barra).toHaveFocus()

    // Otra respuesta del backend con las mismas tareas (objetos nuevos, mismos ids)
    rerender(<Gantt data={makeGanttFixture()} onSelectTask={onSelectTask} selectedTaskId={103} />)
    const despues = screen.getByRole('button', { name: /^Ajuste de permisos/ })
    expect(despues).toBe(barra)
    expect(despues).toHaveFocus()
    expect(despues.getAttribute('data-task-id')).toBe('103')
  })
})

describe('Gantt: tooltip con pausas', () => {
  it('lista cada pausa con sus fechas y sus días hábiles', async () => {
    const user = userEvent.setup()
    setup()
    await user.hover(screen.getByRole('button', { name: /^Conciliación bancaria/ }))
    const tooltip = await screen.findByRole('tooltip')
    expect(within(tooltip).getByText('Pausa 23 nov – 24 nov 2026 (2 días hábiles)')).toBeInTheDocument()
    await user.unhover(screen.getByRole('button', { name: /^Conciliación bancaria/ }))

    await user.hover(screen.getByRole('button', { name: /^Portal de clientes/ }))
    const abierta = await screen.findByRole('tooltip')
    expect(within(abierta).getByText('desde 25 nov 2026, sigue pausada (2 días hábiles)')).toBeInTheDocument()
  })

  it('con varias pausas lista todas, usando el último día del tramo de cada una', async () => {
    const user = userEvent.setup()
    const data = makeGanttFixture()
    const tarea = data.rows[2].tasks[0]
    tarea.pauses = [
      { id: 10, paused_on: '2026-11-23', resumed_on: '2026-11-27', business_days: 4 },
      { id: 11, paused_on: '2026-12-07', resumed_on: '2026-12-14', business_days: 1 },
    ]
    tarea.paused_business_days = 5
    tarea.segments = [
      { kind: 'work', from: '2026-11-19', to: '2026-11-20' },
      { kind: 'pause', from: '2026-11-23', to: '2026-11-26' },
      { kind: 'work', from: '2026-11-27', to: '2026-12-04' },
      { kind: 'pause', from: '2026-12-07', to: '2026-12-13' },
      { kind: 'work', from: '2026-12-14', to: '2026-12-18' },
    ]
    setup({ data })
    await user.hover(screen.getByRole('button', { name: /^Conciliación bancaria/ }))
    const lista = within(await screen.findByRole('tooltip')).getByRole('list', { name: 'Pausas' })
    expect(within(lista).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'Pausa 23 nov – 26 nov 2026 (4 días hábiles)',
      'Pausa 7 dic – 13 dic 2026 (1 día hábil)',
    ])
  })

  it('una tarea sin pausas no muestra la lista', async () => {
    const user = userEvent.setup()
    setup()
    await user.hover(screen.getByRole('button', { name: /^Ajuste de permisos/ }))
    const tooltip = await screen.findByRole('tooltip')
    expect(within(tooltip).queryByRole('list')).toBeNull()
  })
})

describe('Gantt: interacción', () => {
  it('clic, Enter y Espacio activan onSelectTask con la tarea', async () => {
    const user = userEvent.setup()
    const { onSelectTask } = setup()
    const barra = screen.getByRole('button', { name: /^Ajuste de permisos/ })

    await user.click(barra)
    expect(onSelectTask).toHaveBeenCalledTimes(1)
    expect(onSelectTask.mock.calls[0][0]).toMatchObject({ id: 103, title: 'Ajuste de permisos' })

    barra.focus()
    await user.keyboard('{Enter}')
    await user.keyboard(' ')
    expect(onSelectTask).toHaveBeenCalledTimes(3)
    await user.keyboard('a')
    expect(onSelectTask).toHaveBeenCalledTimes(3)
  })

  it('al enfocar una barra aparece el tooltip enlazado con aria-describedby y Escape lo cierra', async () => {
    const user = userEvent.setup()
    setup()
    expect(screen.queryByRole('tooltip')).toBeNull()

    const barra = screen.getByRole('button', { name: /^Bot de cobranzas/ })
    barra.focus()
    const tooltip = await screen.findByRole('tooltip')
    expect(barra).toHaveAttribute('aria-describedby', tooltip.id)
    expect(within(tooltip).getByText('Bot de cobranzas')).toBeInTheDocument()
    expect(within(tooltip).getByText('Gamma Logística')).toBeInTheDocument()
    expect(within(tooltip).getByText('Bot · Categoría 1')).toBeInTheDocument()
    expect(within(tooltip).getByText('En desarrollo')).toBeInTheDocument()
    expect(within(tooltip).getByText('20 nov 2026')).toBeInTheDocument()
    expect(within(tooltip).getByText('24 nov 2026')).toBeInTheDocument()
    expect(within(tooltip).getByText('Atrasada desde 25 nov 2026')).toBeInTheDocument()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('tooltip')).toBeNull()
    expect(barra).not.toHaveAttribute('aria-describedby')
  })

  it('el tooltip de una pausada muestra los días pausados y que no tiene fecha de fin', async () => {
    const user = userEvent.setup()
    setup()
    await user.hover(screen.getByRole('button', { name: /^Portal de clientes/ }))
    const tooltip = await screen.findByRole('tooltip')
    expect(within(tooltip).getByText('Sin fecha de fin (pausada)')).toBeInTheDocument()
    expect(within(tooltip).getByText('2 días hábiles')).toBeInTheDocument()
  })

  it('el tooltip se oculta al salir con el ratón o al perder el foco', async () => {
    const user = userEvent.setup()
    setup()
    const barra = screen.getByRole('button', { name: /^Ajuste de permisos/ })
    await user.hover(barra)
    expect(await screen.findByRole('tooltip')).toBeInTheDocument()
    await user.unhover(barra)
    expect(screen.queryByRole('tooltip')).toBeNull()

    barra.focus()
    expect(await screen.findByRole('tooltip')).toBeInTheDocument()
    act(() => barra.blur())
    expect(screen.queryByRole('tooltip')).toBeNull()
  })
})

describe('Gantt: glifo de tipo en las barras', () => {
  const glifoDe = (nombre: RegExp) =>
    screen.getByRole('button', { name: nombre }).querySelector('svg.gantt-glyph')

  it('cada barra ancha lleva el glifo de su tipo, decorativo, antes del texto', () => {
    const data = makeGanttFixture()
    data.rows[2].tasks[2].segments = [{ kind: 'work', from: '2026-11-30', to: '2026-12-11' }]
    data.rows[0].tasks[1].type = 'migration'
    setup({ data })
    const bot = glifoDe(/^Integración API/)!
    expect(bot.getAttribute('data-type')).toBe('bot')
    expect(bot.getAttribute('aria-hidden')).toBe('true')
    expect(glifoDe(/^Reporte mensual/)?.getAttribute('data-type')).toBe('migration')
    expect(glifoDe(/^Error en cierre contable/)?.getAttribute('data-type')).toBe('fix')
    // Sobre las barras el glifo lleva halo de superficie, como el texto.
    expect(bot.querySelector('.gantt-glyph-halo')).not.toBeNull()
    expect(bot.querySelector('.gantt-glyph-line')).not.toBeNull()
    // Va antes del texto de la barra en el orden del documento.
    const barra = screen.getByRole('button', { name: /^Reporte mensual/ })
    const texto = barra.querySelector('text.gantt-bar-text')!
    expect(glifoDe(/^Reporte mensual/)!.compareDocumentPosition(texto) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    // El glifo no añade texto a la barra.
    expect(barra.textContent).toBe('Reporte mensual de ventas · cat. 2')
  })

  it('el texto de la barra se desplaza a la derecha del glifo', () => {
    setup()
    const barra = screen.getByRole('button', { name: /^Integración API/ })
    const glifo = barra.querySelector('svg.gantt-glyph')!
    const texto = barra.querySelector('text.gantt-bar-text')!
    expect(Number(texto.getAttribute('x'))).toBe(Number(glifo.getAttribute('x')) + 18)
    expect(Number(glifo.getAttribute('width'))).toBe(14)
  })

  it('una barra angosta (8 semanas, 3 días) muestra solo el glifo y no escribe texto', () => {
    const observador = simularResizeObserver()
    const data = makeGanttFixture()
    data.range.weeks = 8
    const { container } = setup({ data })
    observador.medir(500) // día de 16 px: «Ajuste de permisos» (3 días) mide 46 px
    const barra = screen.getByRole('button', { name: /^Ajuste de permisos/ })
    expect(barra.querySelector('svg.gantt-glyph')).not.toBeNull()
    expect(barra.querySelector('text.gantt-bar-text')).toBeNull()
    // Su nombre accesible lo dice todo.
    expect(barra.getAttribute('aria-label')).toMatch(/^Ajuste de permisos, Bot · Categoría 1, /)
    expect(container.querySelectorAll('svg.gantt-glyph[aria-hidden="true"]').length).toBeGreaterThan(0)
  })

  it('una atrasada angosta lleva el glifo y la marca «!» (el glifo manda sobre la etiqueta)', () => {
    const data = makeGanttFixture()
    data.rows[2].tasks[1].segments = [
      { kind: 'work', from: '2026-11-20', to: '2026-11-24' },
      { kind: 'overdue', from: '2026-11-25', to: '2026-11-25' },
    ]
    data.rows[2].tasks[2].start_date = '2026-11-26'
    data.rows[2].tasks[2].segments = [{ kind: 'work', from: '2026-11-26', to: '2026-12-01' }]
    setup({ data })
    const bot = screen.getByRole('button', { name: /^Bot de cobranzas/ })
    expect(bot.querySelector('.gantt-bar-tag')?.textContent).toMatch(/^!/)
    const glifo = bot.querySelector('svg.gantt-glyph')
    expect(glifo?.getAttribute('data-type')).toBe('bot')
    expect(glifo?.getAttribute('aria-hidden')).toBe('true')
  })

  it('una barra de un día con 8 semanas y tramo de 14 px dibuja el glifo reducido a 12 px', () => {
    const observador = simularResizeObserver()
    const data = makeGanttFixture()
    data.range.weeks = 8
    data.rows[0].tasks[2].segments = [{ kind: 'work', from: '2026-11-26', to: '2026-11-26' }]
    setup({ data })
    observador.medir(500) // día de 16 px: el tramo mide 14 px
    const glifo = screen.getByRole('button', { name: /^Ajuste de permisos/ }).querySelector('svg.gantt-glyph')!
    expect(glifo.getAttribute('width')).toBe('12')
    expect(glifo.getAttribute('height')).toBe('12')
    expect(glifo.getAttribute('viewBox')).toBe('0 0 14 14')
  })

  it('el glifo no recibe foco ni se anuncia: la barra sigue siendo un solo botón por tarea', () => {
    const { container } = setup()
    expect(screen.getAllByRole('button')).toHaveLength(10)
    for (const glifo of container.querySelectorAll('.gantt-bar svg.gantt-glyph')) {
      expect(glifo.getAttribute('focusable')).toBe('false')
      expect(glifo.getAttribute('tabindex')).toBeNull()
    }
  })
})

describe('Gantt: colores por estado (CSS)', () => {
  /** Todas las reglas cuyo selector termina en `selector` (también las agrupadas con comas), unidas. */
  const regla = (selector: string) =>
    [...css.matchAll(new RegExp(selector.replace(/[.[\]()]/g, '\\$&') + ' \\{[^}]*\\}', 'g'))]
      .map((m) => m[0])
      .join('\n')

  it.each([
    ['scheduled', 'status-scheduled'],
    ['in_progress', 'status-in-progress'],
    ['paused', 'status-paused'],
  ])('la barra %s se pinta con --%s', (estado, token) => {
    const bloque = regla(`.gantt-bar-status-${estado} .gantt-seg-work`)
    expect(bloque).toContain(`fill: var(--${token})`)
    expect(bloque).toContain(`stroke: var(--${token})`)
  })

  it('el tramo de pausa es gris (--status-paused), no ámbar', () => {
    const bloque = regla('.gantt-seg-pause')
    expect(bloque).toContain('var(--status-paused)')
    expect(bloque).not.toContain('var(--pause)')
  })

  it('no quedan los colores por tipo del Gantt anterior (--task, --fix)', () => {
    expect(css).not.toMatch(/var\(--(task|fix)\)/)
    expect(css).not.toMatch(/gantt-bar-(task|fix)\b/)
  })

  it('el glifo se pinta con --text y un halo de --surface (CSS)', () => {
    expect(regla('.gantt-glyph-line')).toContain('stroke: var(--text)')
    expect(regla('.gantt-glyph-halo')).toContain('stroke: var(--surface)')
  })

  it('todo color del Gantt sale de variables: sin hexadecimales sueltos', () => {
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b/i)
  })
})
