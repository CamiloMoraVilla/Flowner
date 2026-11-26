import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import DonutChart from './DonutChart.tsx'
import type { DonutSlice } from './DonutChart.tsx'
import { monotoneArea, monotonePath } from './curve.ts'
import { formatDecimal, formatDecimalOrDash, formatInt, formatPct, niceScale, plural } from './format.ts'
import KpiCard from './KpiCard.tsx'
import LineChart from './LineChart.tsx'
import type { LineSeries } from './LineChart.tsx'
import { CHART_COLORS } from './palette.ts'
import RingGauge from './RingGauge.tsx'
import StackedBars from './StackedBars.tsx'
import type { BarRow } from './StackedBars.tsx'

describe('formato de números', () => {
  it('usa es-CO: miles con punto y decimales con coma', () => {
    expect(formatInt(1234)).toBe('1.234')
    expect(formatDecimal(3.5)).toBe('3,5')
    expect(formatPct(86.66)).toBe('86,7 %')
    expect(formatDecimalOrDash(null)).toBe('—')
    expect(formatDecimalOrDash(7)).toBe('7,0')
    expect(plural(1, 'tarea', 'tareas')).toBe('1 tarea')
    expect(plural(3, 'tarea', 'tareas')).toBe('3 tareas')
  })

  it('la escala del eje es de enteros, parte de cero y cubre el máximo', () => {
    expect(niceScale(0).ticks).toEqual([0, 1, 2, 3, 4])
    expect(niceScale(3)).toEqual({ top: 3, ticks: [0, 1, 2, 3] })
    expect(niceScale(7)).toEqual({ top: 8, ticks: [0, 2, 4, 6, 8] })
    expect(niceScale(18)).toEqual({ top: 20, ticks: [0, 5, 10, 15, 20] })
    expect(niceScale(230).top).toBeGreaterThanOrEqual(230)
    for (const max of [1, 2, 5, 9, 13, 47, 120, 999]) {
      const { top, ticks } = niceScale(max)
      expect(top).toBeGreaterThanOrEqual(max)
      expect(ticks[0]).toBe(0)
      expect(ticks.at(-1)).toBe(top)
      expect(ticks.every(Number.isInteger)).toBe(true)
    }
  })
})

describe('KpiCard', () => {
  it('es un botón con nombre accesible que incluye la cifra y su detalle', async () => {
    const user = userEvent.setup()
    const onClick = vi.fn()
    render(<KpiCard label="Entregados" value={1234} caption="12 en el periodo" onClick={onClick} />)
    const boton = screen.getByRole('button', { name: 'Entregados: 1.234, 12 en el periodo' })
    expect(boton).toHaveTextContent('1.234')
    expect(boton).toHaveClass('dash-kpi--default')
    await user.click(boton)
    expect(onClick).toHaveBeenCalledTimes(1)
  })

  it('sin detalle el nombre es solo etiqueta y cifra, y el tono cambia la clase', () => {
    render(<KpiCard label="Atrasados" value={2} tone="alert" />)
    expect(screen.getByRole('button', { name: 'Atrasados: 2' })).toHaveClass('dash-kpi--alert')
  })

  it('lleva un icono SVG decorativo propio si se le da uno, y nada si no', () => {
    const { container, rerender } = render(<KpiCard label="Atrasados" value={2} icon="overdue" />)
    const icono = container.querySelector('.dash-kpi-icon svg')
    expect(icono).toBeInTheDocument()
    expect(icono).toHaveAttribute('aria-hidden', 'true')
    expect(container.querySelector('.dash-kpi-icon svg path, .dash-kpi-icon svg circle')).toBeInTheDocument()
    rerender(<KpiCard label="Atrasados" value={2} />)
    expect(container.querySelector('.dash-kpi-icon')).not.toBeInTheDocument()
  })

  it('se activa con el teclado', async () => {
    const user = userEvent.setup()
    const onClick = vi.fn()
    render(<KpiCard label="En pruebas" value={3} onClick={onClick} />)
    await user.tab()
    expect(screen.getByRole('button')).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(onClick).toHaveBeenCalledTimes(1)
  })
})

const LINE_SERIES: LineSeries[] = [
  { key: 'delivered', name: 'Entregadas', color: CHART_COLORS[0], marker: 'circle', values: [1, 0, 3, 1] },
  { key: 'created', name: 'Creadas', color: CHART_COLORS[1], marker: 'diamond', values: [2, 1, 4, 2] },
]
const LINE_LABELS = ['27 oct', '3 nov', '10 nov', '17 nov']

function renderLine() {
  return render(
    <LineChart labels={LINE_LABELS} series={LINE_SERIES} ariaLabel="Entregas por semana" periodHeader="Semana" />,
  )
}

describe('LineChart', () => {
  it('dibuja un svg con nombre, los rótulos del backend en el eje y una polilínea por serie', () => {
    const { container } = renderLine()
    const svg = screen.getByRole('img', { name: /^Entregas por semana/ })
    for (const label of LINE_LABELS) expect(within(svg as unknown as HTMLElement).getByText(label)).toBeInTheDocument()
    expect(container.querySelectorAll('.dash-line-path')).toHaveLength(2)
    // Un marcador por punto y serie.
    expect(container.querySelectorAll('.dash-line-marker')).toHaveLength(8 + 2) // +2 de la leyenda
  })

  it('la línea es una curva suave y cada serie lleva un área en degradado de baja opacidad', () => {
    const { container } = renderLine()
    for (const trazo of container.querySelectorAll('.dash-line-path')) {
      expect(trazo.getAttribute('d')).toMatch(/^M[\d.,-]+( C[\d.,\s-]+)+$/)
    }
    expect(container.querySelectorAll('polyline')).toHaveLength(0)
    const areas = container.querySelectorAll('.dash-line-area')
    expect(areas).toHaveLength(2)
    for (const area of areas) expect(area.getAttribute('fill')).toMatch(/^url\(#[^:)]+-area-/)
    const gradientes = container.querySelectorAll('linearGradient')
    expect(gradientes).toHaveLength(2)
    const opacidades = [...gradientes[0].querySelectorAll('stop')].map((stop) => Number(stop.getAttribute('stop-opacity')))
    expect(opacidades[0]).toBeGreaterThan(0)
    expect(opacidades[0]).toBeLessThanOrEqual(0.4)
    expect(opacidades[1]).toBe(0)
    // Los marcadores siguen siendo distintos: círculo y rombo.
    expect(container.querySelectorAll('circle.dash-line-marker').length).toBeGreaterThan(0)
    expect(container.querySelectorAll('rect.dash-line-marker').length).toBeGreaterThan(0)
  })

  it('el nombre accesible resume los datos de cada periodo', () => {
    renderLine()
    const svg = screen.getByRole('img', { name: /^Entregas por semana/ })
    expect(svg).toHaveAccessibleName(/10 nov: Entregadas 3, Creadas 4/)
    expect(svg).toHaveAccessibleName(/27 oct: Entregadas 1, Creadas 2/)
  })

  it('el alto es fijo y los rótulos no se escalan: el viewBox mide lo mismo que el svg', () => {
    renderLine()
    const svg = screen.getByRole('img', { name: /^Entregas por semana/ })
    const [, , ancho, alto] = (svg.getAttribute('viewBox') ?? '').split(' ').map(Number)
    expect(Number(svg.getAttribute('width'))).toBe(ancho)
    expect(Number(svg.getAttribute('height'))).toBe(alto)
    expect(alto).toBeLessThanOrEqual(300)
  })

  it('el último rótulo del eje siempre se muestra y cabe en el margen derecho', () => {
    const labels = Array.from({ length: 13 }, (_, i) => `sem ${i}`)
    render(
      <LineChart
        labels={labels}
        series={[{ key: 'a', name: 'A', color: CHART_COLORS[0], marker: 'circle', values: labels.map((_, i) => i) }]}
        ariaLabel="Trece"
        periodHeader="Semana"
      />,
    )
    const svg = screen.getByRole('img', { name: /^Trece/ }) as unknown as HTMLElement
    const ultimo = within(svg).getByText('sem 12')
    const ancho = Number(svg.getAttribute('width'))
    expect(Number(ultimo.getAttribute('x'))).toBeLessThanOrEqual(ancho - 28)
  })

  it('con periodPrefix la etiqueta del punto dice «Semana del 10 nov»', () => {
    render(
      <LineChart
        labels={LINE_LABELS}
        series={LINE_SERIES}
        ariaLabel="Entregas por semana"
        periodHeader="Semana"
        periodPrefix="Semana del"
      />,
    )
    fireEvent.mouseEnter(screen.getAllByTestId('line-hit')[2])
    expect(screen.getByTestId('line-tooltip')).toHaveTextContent('Semana del 10 nov: Entregadas 3, Creadas 4')
    expect(screen.getByRole('status')).toHaveTextContent('Semana del 10 nov')
    // La tabla conserva el rótulo tal cual lo trae el backend.
    expect(within(screen.getByRole('table')).getByRole('rowheader', { name: '10 nov' })).toBeInTheDocument()
  })

  it('la tabla oculta repite los datos de todas las series', () => {
    renderLine()
    const tabla = screen.getByRole('table', { name: 'Entregas por semana' })
    expect(within(tabla).getAllByRole('columnheader').map((th) => th.textContent)).toEqual([
      'Semana',
      'Entregadas',
      'Creadas',
    ])
    const filas = within(tabla).getAllByRole('row').slice(1)
    expect(filas.map((fila) => within(fila).getAllByRole('cell').map((c) => c.textContent))).toEqual([
      ['1', '2'],
      ['0', '1'],
      ['3', '4'],
      ['1', '2'],
    ])
    // La tabla va dentro de un contenedor oculto: una <table> con position:absolute mide su
    // contenido aunque tenga overflow:hidden y ensancharía la página.
    expect(tabla.parentElement).toHaveClass('visually-hidden')
    expect(tabla).not.toHaveClass('visually-hidden')
  })

  it('al pasar el ratón por un periodo resalta el punto con su etiqueta', () => {
    renderLine()
    expect(screen.queryByTestId('line-tooltip')).not.toBeInTheDocument()
    fireEvent.mouseEnter(screen.getAllByTestId('line-hit')[2])
    expect(screen.getByTestId('line-tooltip')).toHaveTextContent('10 nov: Entregadas 3, Creadas 4')
    fireEvent.mouseLeave(screen.getByRole('group'))
    expect(screen.queryByTestId('line-tooltip')).not.toBeInTheDocument()
  })

  it('con el teclado: enfocar resalta el último periodo y las flechas recorren', async () => {
    const user = userEvent.setup()
    renderLine()
    await user.tab()
    const grupo = screen.getByRole('group')
    expect(grupo).toHaveFocus()
    expect(screen.getByTestId('line-tooltip')).toHaveTextContent('17 nov: Entregadas 1, Creadas 2')
    await user.keyboard('{ArrowLeft}')
    expect(screen.getByTestId('line-tooltip')).toHaveTextContent('10 nov')
    await user.keyboard('{Home}')
    expect(screen.getByTestId('line-tooltip')).toHaveTextContent('27 oct')
    await user.keyboard('{ArrowLeft}')
    expect(screen.getByTestId('line-tooltip')).toHaveTextContent('27 oct')
    await user.keyboard('{End}')
    expect(screen.getByTestId('line-tooltip')).toHaveTextContent('17 nov')
    await user.keyboard('{ArrowRight}')
    expect(screen.getByTestId('line-tooltip')).toHaveTextContent('17 nov')
    // El periodo activo también se anuncia a los lectores de pantalla.
    expect(screen.getByRole('status')).toHaveTextContent('17 nov: Entregadas 1, Creadas 2')
    await user.tab()
    expect(screen.queryByTestId('line-tooltip')).not.toBeInTheDocument()
  })

  it('con muchos periodos muestra solo algunas etiquetas del eje, pero todas en la tabla', () => {
    const labels = Array.from({ length: 24 }, (_, i) => `mes ${i}`)
    render(
      <LineChart
        labels={labels}
        series={[{ key: 'a', name: 'A', color: CHART_COLORS[0], marker: 'circle', values: labels.map((_, i) => i) }]}
        ariaLabel="Meses"
        periodHeader="Mes"
      />,
    )
    const svg = screen.getByRole('img', { name: /^Meses/ }) as unknown as HTMLElement
    const enEje = within(svg).queryAllByText(/^mes \d+$/)
    expect(enEje.length).toBeLessThan(24)
    expect(enEje.length).toBeGreaterThan(4)
    expect(within(screen.getByRole('table')).getAllByRole('row')).toHaveLength(25)
  })

  it('sin datos no falla', () => {
    render(<LineChart labels={[]} series={[{ ...LINE_SERIES[0], values: [] }]} ariaLabel="Vacío" periodHeader="Semana" />)
    expect(screen.getByRole('img', { name: /^Vacío/ })).toBeInTheDocument()
  })
})

const SLICES: DonutSlice[] = [
  { key: 1, label: 'Alfa', value: 8, pct: 53.3, color: CHART_COLORS[0] },
  { key: 2, label: 'Beta', value: 6, pct: 40, color: CHART_COLORS[1] },
  { key: 'others', label: 'Otros', value: 1, pct: 6.7, color: CHART_COLORS[5] },
]

describe('DonutChart', () => {
  it('muestra el total al centro, un arco por porción y la leyenda con cantidad y porcentaje', () => {
    const { container } = render(
      <DonutChart slices={SLICES} total={15} centerLabel="bots" ariaLabel="Bots por cliente" groupHeader="Cliente" valueHeader="Bots" />,
    )
    const svg = screen.getByRole('img', { name: /^Bots por cliente/ }) as unknown as HTMLElement
    expect(svg).toHaveAccessibleName('Bots por cliente: Alfa 8 (53,3 %), Beta 6 (40,0 %), Otros 1 (6,7 %). Total 15.')
    expect(within(svg).getByText('15')).toBeInTheDocument()
    expect(within(svg).getByText('bots')).toBeInTheDocument()
    expect(container.querySelectorAll('.dash-donut-arc')).toHaveLength(3)
    const leyenda = container.querySelector('.dash-legend') as HTMLElement
    expect(leyenda).toHaveAttribute('aria-hidden', 'true')
    expect(within(leyenda).getByText('Alfa')).toHaveAttribute('title', 'Alfa')
    expect(within(leyenda).getByText('53,3 %')).toBeInTheDocument()
    expect(within(leyenda).getByText('Otros')).toBeInTheDocument()
  })

  it('los arcos suman toda la circunferencia (menos las separaciones) y no se solapan', () => {
    const { container } = render(
      <DonutChart slices={SLICES} total={15} centerLabel="bots" ariaLabel="Bots" groupHeader="Cliente" valueHeader="Bots" />,
    )
    const arcs = [...container.querySelectorAll('.dash-donut-arc')]
    const largos = arcs.map((arc) => Number(arc.getAttribute('stroke-dasharray')?.split(' ')[0]))
    const desfases = arcs.map((arc) => Number(arc.getAttribute('stroke-dashoffset')))
    const circunferencia = 2 * Math.PI * 44
    expect(largos.reduce((a, b) => a + b, 0)).toBeCloseTo(circunferencia - 1.5 * 3, 5)
    expect(desfases[0]).toBeCloseTo(0, 5)
    expect(-desfases[1]).toBeCloseTo((8 / 15) * circunferencia, 5)
  })

  it('la tabla oculta tiene cada porción con su cantidad y su porcentaje', () => {
    render(
      <DonutChart slices={SLICES} total={15} centerLabel="bots" ariaLabel="Bots por cliente" groupHeader="Cliente" valueHeader="Bots" />,
    )
    const tabla = screen.getByRole('table', { name: 'Bots por cliente' })
    expect(within(tabla).getAllByRole('columnheader').map((th) => th.textContent)).toEqual(['Cliente', 'Bots', 'Porcentaje'])
    const filas = within(tabla).getAllByRole('row').slice(1)
    expect(filas.map((fila) => fila.textContent)).toEqual(['Alfa853,3 %', 'Beta640,0 %', 'Otros16,7 %'])
    expect(tabla.parentElement).toHaveClass('visually-hidden')
  })

  it('con total cero solo dibuja la pista', () => {
    const { container } = render(
      <DonutChart slices={[]} total={0} centerLabel="bots" ariaLabel="Sin datos" groupHeader="Cliente" valueHeader="Bots" />,
    )
    expect(container.querySelectorAll('.dash-donut-arc')).toHaveLength(0)
    expect(container.querySelector('.dash-donut-track')).toBeInTheDocument()
  })
})

const ROWS: BarRow[] = [
  {
    id: 1,
    name: 'Ana',
    total: 9,
    pct: 60,
    segments: [
      { key: 'delivered', label: 'Entregadas', value: 4, color: 'var(--a)' },
      { key: 'in_progress', label: 'En desarrollo', value: 5, color: 'var(--b)' },
    ],
  },
  {
    id: 2,
    name: 'Bruno',
    total: 6,
    pct: 40,
    segments: [
      { key: 'delivered', label: 'Entregadas', value: 6, color: 'var(--a)' },
      { key: 'in_progress', label: 'En desarrollo', value: 0, color: 'var(--b)' },
    ],
  },
]
const LEGEND = [
  { key: 'delivered', label: 'Entregadas', color: 'var(--a)' },
  { key: 'in_progress', label: 'En desarrollo', color: 'var(--b)' },
]

describe('StackedBars', () => {
  it('una fila por persona con su total y su porcentaje en texto', () => {
    const { container } = render(
      <StackedBars rows={ROWS} legend={LEGEND} ariaLabel="Bots por responsable" groupHeader="Responsable" />,
    )
    const grafica = screen.getByRole('img', { name: /^Bots por responsable/ })
    expect(grafica).toHaveAccessibleName(/Ana: 9 en total, 60,0 % \(Entregadas 4, En desarrollo 5\)/)
    expect(grafica).toHaveAccessibleName(/Bruno: 6 en total, 40,0 % \(Entregadas 6\)/)
    expect(within(grafica).getByText('Ana')).toHaveAttribute('title', 'Ana')
    expect(within(grafica).getByText('9')).toBeInTheDocument()
    expect(within(grafica).getByText('60,0 %')).toBeInTheDocument()
    expect(within(grafica).getByText('Bruno')).toBeInTheDocument()
    expect(container.querySelectorAll('.dash-bar-row')).toHaveLength(2)
  })

  it('todas las barras usan la misma escala y omiten los segmentos en cero', () => {
    const { container } = render(
      <StackedBars rows={ROWS} legend={LEGEND} ariaLabel="Bots" groupHeader="Responsable" />,
    )
    const filas = [...container.querySelectorAll('.dash-bar-row')]
    const anchos = (fila: Element) =>
      [...fila.querySelectorAll<HTMLElement>('.dash-bar-segment')].map((tramo) => parseFloat(tramo.style.flexBasis))
    expect(anchos(filas[0])[0]).toBeCloseTo((4 / 9) * 100, 2)
    expect(anchos(filas[0])[1]).toBeCloseTo((5 / 9) * 100, 2)
    expect(anchos(filas[0])).toHaveLength(2)
    expect(anchos(filas[1])).toHaveLength(1)
    expect(anchos(filas[1])[0]).toBeCloseTo((6 / 9) * 100, 2)
  })

  it('cada tramo lleva su número (el estado no se distingue solo por el color) y un título', () => {
    const { container } = render(
      <StackedBars rows={ROWS} legend={LEGEND} ariaLabel="Bots" groupHeader="Responsable" />,
    )
    const tramos = [...container.querySelectorAll('.dash-bar-row')[0].querySelectorAll('.dash-bar-segment')]
    expect(tramos.map((tramo) => tramo.textContent)).toEqual(['4', '5'])
    expect(tramos.map((tramo) => tramo.getAttribute('title'))).toEqual(['Entregadas: 4', 'En desarrollo: 5'])
  })

  it('la tabla oculta tiene una columna por estado', () => {
    render(<StackedBars rows={ROWS} legend={LEGEND} ariaLabel="Bots" groupHeader="Responsable" />)
    const tabla = screen.getByRole('table', { name: 'Bots' })
    expect(within(tabla).getAllByRole('columnheader').map((th) => th.textContent)).toEqual([
      'Responsable',
      'Entregadas',
      'En desarrollo',
      'Total',
      'Porcentaje',
    ])
    const filas = within(tabla).getAllByRole('row').slice(1)
    expect(filas[0].textContent).toBe('Ana459' + '60,0 %')
    expect(filas[1].textContent).toBe('Bruno606' + '40,0 %')
    expect(tabla.parentElement).toHaveClass('visually-hidden')
  })
})

describe('RingGauge', () => {
  it('muestra «2/3» en texto y lo describe en el nombre accesible', () => {
    const { container } = render(
      <RingGauge label="Ana" value={2} max={3} centerText="2/3" tone="warning" caption="Casi al límite" />,
    )
    expect(screen.getByRole('img', { name: 'Ana: 2/3, Casi al límite' })).toBeInTheDocument()
    expect(screen.getByText('Casi al límite')).toBeInTheDocument()
    const arco = container.querySelector('.dash-ring-arc') as Element
    const largo = Number(arco.getAttribute('stroke-dasharray')?.split(' ')[0])
    expect(largo).toBeCloseTo((2 / 3) * 2 * Math.PI * 40, 5)
    expect(container.querySelector('figure')).toHaveClass('dash-ring--warning')
  })

  it('en cero no dibuja arco y por encima del máximo lo limita a la vuelta completa', () => {
    const { container, rerender } = render(<RingGauge label="Bruno" value={0} max={3} centerText="0/3" />)
    expect(container.querySelector('.dash-ring-arc')).not.toBeInTheDocument()
    rerender(<RingGauge label="Bruno" value={5} max={3} centerText="5/3" tone="alert" />)
    const arco = container.querySelector('.dash-ring-arc') as Element
    expect(Number(arco.getAttribute('stroke-dasharray')?.split(' ')[0])).toBeCloseTo(2 * Math.PI * 40, 5)
  })
})

describe('curva monótona', () => {
  const PUNTOS = [
    [0, 100],
    [50, 20],
    [100, 20],
    [150, 90],
    [200, 10],
  ] as const

  it('pasa por todos los puntos, en orden', () => {
    const d = monotonePath(PUNTOS)
    expect(d.startsWith('M0,100')).toBe(true)
    const finales = [...d.matchAll(/ ([\d.-]+),([\d.-]+)(?= C|$)/g)].map((m) => [Number(m[1]), Number(m[2])])
    expect(finales).toEqual(PUNTOS.slice(1).map(([x, y]) => [x, y]))
  })

  it('no se sale del rango de los datos: ni por debajo del mínimo ni por encima del máximo', () => {
    const d = monotonePath(PUNTOS)
    const alturas = [...d.matchAll(/C([\d.-]+),([\d.-]+) ([\d.-]+),([\d.-]+)/g)].flatMap((m) => [Number(m[2]), Number(m[4])])
    expect(alturas.length).toBeGreaterThan(0)
    for (const y of alturas) {
      expect(y).toBeGreaterThanOrEqual(10 - 1e-9)
      expect(y).toBeLessThanOrEqual(100 + 1e-9)
    }
  })

  it('los tramos planos se quedan planos (sin rebote entre dos valores iguales)', () => {
    const plano = monotonePath([
      [0, 50],
      [10, 50],
      [20, 50],
    ])
    expect([...plano.matchAll(/,([\d.-]+)/g)].every((m) => Number(m[1]) === 50)).toBe(true)
  })

  it('casos pequeños: sin puntos, uno y dos', () => {
    expect(monotonePath([])).toBe('')
    expect(monotonePath([[3, 4]])).toBe('M3,4')
    expect(
      monotonePath([
        [0, 0],
        [10, 10],
      ]),
    ).toMatch(/^M0,0 C[\d.,\s-]+ 10,10$/)
  })

  it('el área cierra la curva contra la línea base', () => {
    const d = monotoneArea(PUNTOS, 120)
    expect(d.endsWith('L200,120 L0,120 Z')).toBe(true)
    expect(monotoneArea([[0, 0]], 120)).toBe('')
  })
})
