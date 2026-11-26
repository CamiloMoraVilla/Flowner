import { describe, expect, it } from 'vitest'

import type { GanttResponse, GanttTask } from '../types.ts'
import { makeGanttFixture } from './fixtures.ts'
import {
  BAR_HEIGHT,
  barPath,
  buildLayout,
  CHAR_WIDTH,
  clipText,
  columnWidth,
  fitLabel,
  HEADER_HEIGHT,
  DEFAULT_AVAILABLE_WIDTH,
  LABEL_WIDTH,
  LANE_HEIGHT,
  placeText,
  ROW_PADDING,
  TAG_CHAR_WIDTH,
  TEXT_PADDING,
  TYPE_ICON_RESERVE,
  TYPE_ICON_SIZE,
  TYPE_ICON_SMALL_BELOW,
  TYPE_ICON_SMALL_SIZE,
  TYPE_ICON_SOLO_MIN,
} from './ganttLayout.ts'

/** Ancho disponible con el que el día de 4 semanas mide 41: 180 + 28 × 41. */
const W4 = 1328

function build(data: GanttResponse, availableWidth: number = W4) {
  return buildLayout(data, availableWidth)
}

function taskById(data: GanttResponse, id: number): GanttTask {
  const found = data.rows.flatMap((row) => row.tasks).find((task) => task.id === id)
  if (!found) throw new Error(`Tarea ${id} no existe en el fixture`)
  return found
}

describe('columnas', () => {
  it('una columna por día, con el mapa fecha → índice', () => {
    const data = makeGanttFixture()
    const layout = build(data)
    expect(layout.columns).toHaveLength(data.days.length)
    expect(layout.dayIndex.get('2026-11-23')).toBe(0)
    expect(layout.dayIndex.get('2026-12-20')).toBe(27)
    expect(layout.dayIndex.get('2030-01-01')).toBeUndefined()
    expect(layout.columns[3].x).toBe(3 * 41)
  })

  it('el ancho de día es clamp(floor((disponible − 180) / días), mínimo, máximo)', () => {
    expect(LABEL_WIDTH).toBe(180)
    expect(columnWidth(4, 1328, 28)).toBe(41)
    expect(columnWidth(4, 1280, 28)).toBe(39) // 4 semanas caben en 1280 px sin scroll
    expect(columnWidth(4, 600, 28)).toBe(28) // mínimo: por debajo hay scroll
    expect(columnWidth(4, 4000, 28)).toBe(56) // máximo
    expect(columnWidth(2, 1328, 14)).toBe(72)
    expect(columnWidth(2, 600, 14)).toBe(32)
    expect(columnWidth(8, 1328, 56)).toBe(20)
    expect(columnWidth(8, 800, 56)).toBe(16)
    expect(columnWidth(4)).toBe(columnWidth(4, DEFAULT_AVAILABLE_WIDTH, 28))
  })

  it('el layout toma el ancho de día del ancho disponible y la línea de tiempo no incluye los nombres', () => {
    const data = makeGanttFixture()
    const ancho = build(data, 1000)
    expect(ancho.columnWidth).toBe(29) // floor(820 / 28)
    expect(ancho.width).toBe(28 * 29)
    expect(build(data, 300).columnWidth).toBe(28) // mínimo
    expect(build(data, 300).width).toBe(28 * 28)
    expect(ancho.labelWidth).toBe(180)
  })

  it('las columnas no hábiles son exactamente los días con business: false', () => {
    const data = makeGanttFixture()
    const layout = build(data)
    const noHabiles = layout.columns.filter((c) => !c.business).map((c) => c.date)
    expect(noHabiles).toEqual(data.days.filter((d) => !d.business).map((d) => d.date))
    // 4 fines de semana + el festivo del 8 de diciembre
    expect(noHabiles).toHaveLength(9)
    expect(layout.columns.find((c) => c.date === '2026-12-08')?.holiday).toBe('Inmaculada Concepción')
  })

  it('las semanas empiezan donde el backend dice weekday = 0 (salvo la primera columna)', () => {
    const layout = build(makeGanttFixture())
    expect(layout.columns.filter((c) => c.isWeekStart).map((c) => c.date)).toEqual([
      '2026-11-30',
      '2026-12-07',
      '2026-12-14',
    ])
  })

  it('agrupa la cabecera por mes sin aritmética de fechas', () => {
    const layout = build(makeGanttFixture())
    expect(layout.months.map((m) => [m.key, m.span, m.startIndex])).toEqual([
      ['2026-11', 8, 0],
      ['2026-12', 20, 8],
    ])
    expect(layout.months[1].x).toBe(8 * 41)
    expect(layout.months[1].width).toBe(20 * 41)
  })
})

describe('línea de hoy', () => {
  it('está solo si «hoy» cae dentro del rango', () => {
    const data = makeGanttFixture()
    const dentro = build(data)
    expect(dentro.todayIndex).toBe(3)
    expect(dentro.todayX).toBe(3 * 41 + 41 / 2)
    expect(dentro.columns.filter((c) => c.isToday).map((c) => c.date)).toEqual(['2026-11-26'])

    data.today = '2027-02-01'
    const fuera = build(data)
    expect(fuera.todayIndex).toBeNull()
    expect(fuera.todayX).toBeNull()
    expect(fuera.columns.some((c) => c.isToday)).toBe(false)
  })
})

describe('filas y carriles', () => {
  it('cada fila mide carriles × 26 + 12 y las filas se apilan bajo la cabecera', () => {
    const layout = build(makeGanttFixture())
    expect(layout.rows.map((r) => r.height)).toEqual([3 * 26 + 12, 38, 2 * 26 + 12, 38])
    expect(layout.rows[0].y).toBe(HEADER_HEIGHT)
    expect(layout.rows[1].y).toBe(HEADER_HEIGHT + layout.rows[0].height)
    const ultima = layout.rows[layout.rows.length - 1]
    expect(layout.height).toBe(ultima.y + ultima.height)
  })

  it('una fila sin tareas queda marcada como vacía y mide un carril', () => {
    const data = makeGanttFixture()
    data.rows[3].tasks = []
    const layout = build(data)
    expect(layout.rows[3].isEmpty).toBe(true)
    expect(layout.rows[3].height).toBe(LANE_HEIGHT + ROW_PADDING)
    expect(layout.rows[0].isEmpty).toBe(false)
  })

  it('las barras de un mismo carril nunca se solapan', () => {
    const layout = build(makeGanttFixture())
    for (const row of layout.rows) {
      for (const bar of row.bars) {
        for (const otra of row.bars) {
          if (bar === otra || bar.task.lane !== otra.task.lane) continue
          const separadas = bar.x + bar.width <= otra.x || otra.x + otra.width <= bar.x
          expect(separadas, `${bar.task.title} y ${otra.task.title}`).toBe(true)
        }
      }
    }
  })

  it('las barras de carriles distintos quedan a alturas distintas dentro de la fila', () => {
    const layout = build(makeGanttFixture())
    const ana = layout.rows[0]
    const ys = ana.bars.map((b) => [b.task.lane, b.y])
    const porCarril = new Map<number, number>(ys as [number, number][])
    expect(porCarril.size).toBe(3)
    expect(porCarril.get(1)! - porCarril.get(0)!).toBe(LANE_HEIGHT)
    expect(porCarril.get(2)! - porCarril.get(1)!).toBe(LANE_HEIGHT)
    expect(ana.bars.every((b) => b.height === BAR_HEIGHT)).toBe(true)
    expect(ana.bars.every((b) => b.y >= ana.y && b.y + b.height <= ana.y + ana.height)).toBe(true)
  })

  it('el orden de las barras es el de tabulación: carril y luego inicio', () => {
    const layout = build(makeGanttFixture())
    expect(layout.rows[0].bars.map((b) => b.task.id)).toEqual([101, 104, 102, 103])
    expect(layout.rows[2].bars.map((b) => b.task.id)).toEqual([301, 302, 303])
  })
})

describe('barras recortadas al rango', () => {
  it('una tarea que empieza antes del rango se recorta al primer día visible', () => {
    const layout = build(makeGanttFixture())
    const bar = layout.rows[0].bars.find((b) => b.task.id === 101)!
    expect(bar.clippedStart).toBe(true)
    expect(bar.clippedEnd).toBe(false)
    expect(bar.segments[0].from).toBe('2026-11-23')
    expect(bar.x).toBe(1)
    // 23 a 27 de nov = 5 columnas
    expect(bar.width).toBe(5 * 41 - 2)
  })

  it('una tarea que termina después del rango se recorta al último día visible', () => {
    const data = makeGanttFixture()
    taskById(data, 401).segments = [{ kind: 'work', from: '2026-12-18', to: '2027-01-10' }]
    const bar = build(data).rows[3].bars[0]
    expect(bar.clippedEnd).toBe(true)
    expect(bar.segments[0].to).toBe('2026-12-20')
    expect(bar.x + bar.width).toBe(28 * 41 - 1)
  })

  it('los tramos totalmente fuera del rango se descartan y la tarea sin tramos visibles no se dibuja', () => {
    const data = makeGanttFixture()
    const conciliacion = taskById(data, 301)
    const layoutConciliacion = build(data).rows[2].bars.find((b) => b.task.id === 301)!
    // El primer trabajo (19 y 20 de nov) queda antes del rango; quedan la pausa y el segundo trabajo.
    expect(conciliacion.segments).toHaveLength(3)
    expect(layoutConciliacion.segments.map((s) => s.kind)).toEqual(['pause', 'work'])
    expect(layoutConciliacion.clippedStart).toBe(true)

    taskById(data, 401).segments = [{ kind: 'work', from: '2027-03-01', to: '2027-03-03' }]
    expect(build(data).rows[3].bars).toHaveLength(0)
    expect(build(data).rows[3].isEmpty).toBe(true)
  })

  it('los segmentos de pausa quedan donde los manda el backend, contiguos con los de trabajo', () => {
    const layout = build(makeGanttFixture())
    const portal = layout.rows[1].bars.find((b) => b.task.id === 201)!
    expect(portal.segments.map((s) => [s.kind, s.from, s.to])).toEqual([
      ['work', '2026-11-23', '2026-11-24'],
      ['pause', '2026-11-25', '2026-11-26'],
    ])
    const [trabajo, pausa] = portal.segments
    expect(trabajo.x + trabajo.width + 2).toBe(pausa.x)
    expect(pausa.width).toBe(2 * 41 - 2)
  })

  it('redondea solo los extremos reales de la barra', () => {
    const layout = build(makeGanttFixture())
    const portal = layout.rows[1].bars.find((b) => b.task.id === 201)!
    const [trabajo, pausa] = portal.segments
    // El trabajo redondea a la izquierda (hay arco A) y la pausa a la derecha; el borde común es recto.
    expect(trabajo.path).toContain('A')
    expect(pausa.path).toContain('A')
    const recortada = layout.rows[0].bars.find((b) => b.task.id === 101)!
    expect(recortada.segments[0].path.match(/A/g)).toHaveLength(2) // solo el extremo derecho
  })

  it('el texto va en el tramo de trabajo más ancho y «Pausada» solo en pausas anchas', () => {
    const layout = build(makeGanttFixture())
    const conciliacion = layout.rows[2].bars.find((b) => b.task.id === 301)!
    const trabajo = conciliacion.segments.find((s) => s.kind === 'work')!
    expect(conciliacion.typeIcon?.x).toBe(trabajo.x + 8) // el glifo abre el texto
    expect(conciliacion.labelX).toBe(trabajo.x + 8 + 18)
    const pausa = conciliacion.segments.find((s) => s.kind === 'pause')!
    expect(pausa.label).toBe('Pausada') // 80 px: cabe «Pausada», no «Pausada · 2 días hábiles»
    // Con día de 28 px la pausa mide 54 px: no cabe nada y no se escribe nada (ni «!»).
    const angosta = build(makeGanttFixture(), 300)
    const pausaAngosta = angosta.rows[2].bars.find((b) => b.task.id === 301)!.segments.find((s) => s.kind === 'pause')!
    expect(pausaAngosta.label).toBeNull()
  })

  it('la pausa escribe «Pausada · N días hábiles» con los días de SU pausa, aunque haya varias', () => {
    const data = makeGanttFixture()
    const conciliacion = taskById(data, 301)
    conciliacion.pauses = [
      { id: 10, paused_on: '2026-11-23', resumed_on: '2026-11-27', business_days: 4 },
      { id: 11, paused_on: '2026-12-07', resumed_on: '2026-12-14', business_days: 1 },
    ]
    conciliacion.segments = [
      { kind: 'work', from: '2026-11-19', to: '2026-11-20' },
      { kind: 'pause', from: '2026-11-23', to: '2026-11-26' },
      { kind: 'work', from: '2026-11-27', to: '2026-12-04' },
      { kind: 'pause', from: '2026-12-07', to: '2026-12-13' },
      { kind: 'work', from: '2026-12-14', to: '2026-12-18' },
    ]
    const bar = build(data, 180 + 28 * 56).rows[2].bars.find((b) => b.task.id === 301)!
    const etiquetas = bar.segments.filter((s) => s.kind === 'pause').map((s) => s.label)
    expect(etiquetas).toEqual(['Pausada · 4 días hábiles', 'Pausada · 1 día hábil'])
    // Con menos ancho solo cabe la palabra «Pausada».
    const media = build(data, 1328).rows[2].bars.find((b) => b.task.id === 301)!
    expect(media.segments.filter((s) => s.kind === 'pause').map((s) => s.label)).toEqual(['Pausada', 'Pausada · 1 día hábil'])
  })

  it('una pausa recortada por la izquierda sigue encontrando sus días por el inicio original', () => {
    const data = makeGanttFixture()
    const conciliacion = taskById(data, 301)
    conciliacion.pauses = [{ id: 12, paused_on: '2026-11-20', resumed_on: '2026-12-01', business_days: 3 }]
    conciliacion.segments = [
      { kind: 'work', from: '2026-11-19', to: '2026-11-19' },
      { kind: 'pause', from: '2026-11-20', to: '2026-11-30' },
      { kind: 'work', from: '2026-12-01', to: '2026-12-10' },
    ]
    const bar = build(data, 180 + 28 * 56).rows[2].bars.find((b) => b.task.id === 301)!
    expect(bar.segments[0].kind).toBe('pause')
    expect(bar.segments[0].from).toBe('2026-11-23') // recortado
    expect(bar.segments[0].label).toBe('Pausada · 3 días hábiles')
  })

  it('una pausa sin su registro en pauses cae a «Pausada»', () => {
    const data = makeGanttFixture()
    taskById(data, 301).pauses = []
    const bar = build(data, 180 + 28 * 56).rows[2].bars.find((b) => b.task.id === 301)!
    expect(bar.segments.find((s) => s.kind === 'pause')!.label).toBe('Pausada')
  })

  it('un Fix escribe «título · 2 d», sin repetir «Fix»', () => {
    const data = makeGanttFixture()
    taskById(data, 303).segments = [{ kind: 'work', from: '2026-11-30', to: '2026-12-11' }]
    const bar = build(data).rows[2].bars.find((b) => b.task.id === 303)!
    expect(bar.label.title).toBe('Error en cierre contable')
    expect(bar.label.rest).toBe(' · 2 d')
  })

  it('nunca hay texto vacío, ni títulos de menos de 4 letras, ni «!» en una pausa, a ningún ancho', () => {
    for (const weeks of [2, 4, 8] as const) {
      for (const disponible of [200, 400, 800, 1000, 1328, 2000]) {
        const data = makeGanttFixture()
        data.range.weeks = weeks
        for (const row of build(data, disponible).rows) {
          for (const bar of row.bars) {
            const { label } = bar
            const contexto = `${weeks} sem, ${disponible}px, ${bar.task.title}`
            if (label.title === '') {
              expect(label.rest, contexto).toBe('')
              expect([null, '!'], contexto).toContain(label.tag)
              if (label.tag === '!') expect(bar.task.is_overdue, contexto).toBe(true)
            } else {
              const completo = label.title === bar.task.title
              expect(completo || label.title.replace('…', '').length >= 4, contexto).toBe(true)
            }
            if (label.tag === '!') expect(label.tagTone, contexto).toBe('overdue')
            for (const segment of bar.segments) {
              if (segment.kind === 'pause') {
                expect(segment.label === null || segment.label.startsWith('Pausada'), contexto).toBe(true)
              }
              expect(segment.label, contexto).not.toBe('')
              expect(segment.label, contexto).not.toBe('!')
            }
          }
        }
      }
    }
  })

  it('el tramo atrasado del backend se dibuja a continuación del trabajo y lleva «Atrasada»', () => {
    const layout = build(makeGanttFixture())
    const bot = layout.rows[2].bars.find((b) => b.task.id === 302)!
    expect(bot.segments.map((s) => [s.kind, s.from, s.to])).toEqual([
      ['work', '2026-11-23', '2026-11-24'], // recortado al primer día visible
      ['overdue', '2026-11-25', '2026-11-26'],
    ])
    const [trabajo, atrasado] = bot.segments
    expect(trabajo.x + trabajo.width + 2).toBe(atrasado.x)
    expect(atrasado.width).toBe(2 * 41 - 2)
    expect(atrasado.label).toBe('Atrasada') // 80 ≥ 60
    // El texto de la barra no repite «Atrasada» ni la escribe fuera.
    expect(bot.label.tag).toBeNull()
    expect(bot.outsideTag).toBeNull()
    // Extremo derecho redondeado (la barra termina ahí); el borde con el trabajo es recto.
    expect(atrasado.path.match(/A/g)).toHaveLength(2)
    expect(trabajo.path.match(/A/g)).toBeNull() // recortado a la izquierda y recto a la derecha
  })

  it('los tramos de una misma barra son contiguos y no se solapan', () => {
    const layout = build(makeGanttFixture())
    for (const row of layout.rows) {
      for (const bar of row.bars) {
        bar.segments.slice(1).forEach((segmento, i) => {
          const previo = bar.segments[i]
          expect(previo.x + previo.width + 2, bar.task.title).toBe(segmento.x)
        })
      }
    }
  })

  it('el tramo atrasado se recorta al último día visible y se descarta si queda fuera', () => {
    const data = makeGanttFixture()
    const bot = taskById(data, 302)
    bot.segments = [
      { kind: 'work', from: '2026-12-14', to: '2026-12-18' },
      { kind: 'overdue', from: '2026-12-19', to: '2027-01-03' },
    ]
    bot.start_date = '2026-12-14'
    const barra = build(data).rows[2].bars.find((b) => b.task.id === 302)!
    const atrasado = barra.segments[1]
    expect(barra.clippedEnd).toBe(true)
    expect(atrasado.to).toBe('2026-12-20')
    expect(atrasado.path.match(/A/g)).toBeNull()

    bot.segments = [
      { kind: 'work', from: '2026-12-14', to: '2026-12-18' },
      { kind: 'overdue', from: '2027-01-05', to: '2027-01-07' },
    ]
    expect(build(data).rows[2].bars.find((b) => b.task.id === 302)!.segments).toHaveLength(1)
  })

  it('un tramo atrasado angosto escribe «Atrasada» junto a la barra si hay sitio', () => {
    const data = makeGanttFixture()
    taskById(data, 302).segments = [
      { kind: 'work', from: '2026-11-20', to: '2026-11-24' },
      { kind: 'overdue', from: '2026-11-25', to: '2026-11-25' },
    ]
    const layout = build(data)
    const bot = layout.rows[2].bars.find((b) => b.task.id === 302)!
    expect(bot.segments[1].label).toBeNull() // 39 < 60
    expect(bot.outsideTag?.text).toBe('Atrasada')
    expect(bot.outsideTag!.x).toBeGreaterThan(bot.x + bot.width)
    // No pisa a la siguiente barra de su carril (el Fix del 30 de nov).
    const fix = layout.rows[2].bars.find((b) => b.task.id === 303)!
    expect(bot.outsideTag!.x + 'Atrasada'.length * 7.4).toBeLessThan(fix.x)
  })

  it('si tampoco hay sitio a la derecha queda la marca corta «!» dentro de la barra', () => {
    const data = makeGanttFixture()
    taskById(data, 302).segments = [
      { kind: 'work', from: '2026-11-20', to: '2026-11-24' },
      { kind: 'overdue', from: '2026-11-25', to: '2026-11-25' },
    ]
    // La siguiente barra de su carril empieza justo después.
    taskById(data, 303).start_date = '2026-11-26'
    taskById(data, 303).segments = [{ kind: 'work', from: '2026-11-26', to: '2026-12-01' }]
    const bot = build(data).rows[2].bars.find((b) => b.task.id === 302)!
    expect(bot.outsideTag).toBeNull()
    expect(bot.label.tag).toBe('!')
    expect(bot.label.tagTone).toBe('overdue')
  })

  it('una atrasada sin tramo atrasado (respuesta antigua) lleva «Atrasada» dentro si cabe', () => {
    const data = makeGanttFixture()
    taskById(data, 302).segments = [{ kind: 'work', from: '2026-11-23', to: '2026-12-04' }]
    const barra = build(data).rows[2].bars.find((b) => b.task.id === 302)!
    expect(barra.label.tag).toBe('Atrasada')
    expect(barra.outsideTag).toBeNull()
  })

  it('una tarea que empieza pausada pone «Pausada» como etiqueta del texto', () => {
    const data = makeGanttFixture()
    taskById(data, 201).segments = [{ kind: 'pause', from: '2026-11-23', to: '2026-11-26' }]
    const bar = build(data).rows[1].bars.find((b) => b.task.id === 201)!
    expect(bar.label.tag).toBe('Pausada')
    expect(bar.label.tagTone).toBe('pause')
    expect(bar.segments[0].label).toBeNull()
  })
})

describe('texto', () => {
  it('clipText recorta con puntos suspensivos', () => {
    expect(clipText('Hola', 100)).toBe('Hola')
    expect(clipText('Integración API de facturación', 70, 6.6)).toBe('Integraci…')
    expect(clipText('Hola', 5)).toBe('')
    expect(clipText('Hola', 6.6)).toBe('…')
  })

  it('fitLabel conserva título y tipo si caben, y recorta el final si no', () => {
    const base = { title: 'Reporte de ventas', kind: 'cat. 2', tag: null, tagTone: null }
    expect(fitLabel({ ...base, maxPx: 300 })).toEqual({
      tag: null,
      tagTone: null,
      title: 'Reporte de ventas',
      rest: ' · cat. 2',
    })
    const recortado = fitLabel({ ...base, maxPx: 110 })
    expect(recortado.title).toBe('Reporte de vent…')
    expect(recortado.rest).toBe('')
  })

  it('fitLabel no pinta un título de menos de 4 letras: si no caben, no hay texto', () => {
    const base = { title: 'Reporte de ventas', kind: 'cat. 2', tag: null, tagTone: null }
    expect(fitLabel({ ...base, maxPx: 34 }).title).toBe('Repo…') // 4 letras: es el mínimo
    expect(fitLabel({ ...base, maxPx: 27 })).toEqual({ tag: null, tagTone: null, title: '', rest: '' }) // 3 letras
    expect(fitLabel({ ...base, maxPx: 20 })).toEqual({ tag: null, tagTone: null, title: '', rest: '' })
    expect(fitLabel({ ...base, maxPx: 5 })).toEqual({ tag: null, tagTone: null, title: '', rest: '' })
    // Un título corto completo sí se escribe.
    expect(fitLabel({ title: 'Bot', kind: 'cat. 1', tag: null, tagTone: null, maxPx: 300 }).title).toBe('Bot')
  })

  it('fitLabel reserva sitio para «Atrasada» y cae a «!» o a la marca sola; «Pausada» nunca cae a «!»', () => {
    const base = { title: 'Reporte de ventas', kind: 'cat. 2', tag: 'Atrasada', tagTone: 'overdue' as const }
    expect(fitLabel({ ...base, maxPx: 300 }).tag).toBe('Atrasada')
    const marca = fitLabel({ ...base, maxPx: 80 })
    expect(marca.tag).toBe('!')
    expect(marca.title.length).toBeGreaterThan(0)
    expect(fitLabel({ ...base, maxPx: 20 })).toEqual({ tag: '!', tagTone: 'overdue', title: '', rest: '' })
    expect(fitLabel({ ...base, maxPx: 5 })).toEqual({ tag: null, tagTone: null, title: '', rest: '' })
    const pausa = { ...base, tag: 'Pausada', tagTone: 'pause' as const }
    expect(fitLabel({ ...pausa, maxPx: 300 }).tag).toBe('Pausada')
    expect(fitLabel({ ...pausa, maxPx: 80 }).tag).toBeNull()
    expect(fitLabel({ ...pausa, maxPx: 20 }).title).toBe('')
  })

  it('barPath arma un contorno cerrado con o sin esquinas redondas', () => {
    expect(barPath(0, 0, 10, 10, 4, false, false)).toBe('M0 0H10V10H0V0Z')
    expect(barPath(0, 0, 40, 22, 6, true, true).match(/A/g)).toHaveLength(4)
    expect(barPath(0, 0, 4, 22, 6, true, true)).toContain('A2 2') // el radio se acota a la mitad del ancho
  })
})

describe('glifo de tipo', () => {
  /** Ancho estimado del texto de una barra (la misma estimación que usa fitLabel). */
  function textWidth(label: { tag: string | null; title: string; rest: string }): number {
    const tag = label.tag ? label.tag.length * TAG_CHAR_WIDTH + (label.title ? CHAR_WIDTH : 0) : 0
    return tag + (label.title + label.rest).length * CHAR_WIDTH
  }

  it('las medidas del glifo: 14 px (12 px solo en tramos de menos de 16) y 18 px reservados delante del texto', () => {
    expect(TYPE_ICON_SIZE).toBe(14)
    expect(TYPE_ICON_RESERVE).toBe(18)
    expect(TYPE_ICON_SOLO_MIN).toBe(14)
    expect(TYPE_ICON_SMALL_BELOW).toBe(16)
    expect(TYPE_ICON_SMALL_SIZE).toBe(12)
  })

  it('con sitio para el texto, el glifo va al inicio y el texto se corre 18 px', () => {
    const bar = build(makeGanttFixture()).rows[0].bars.find((b) => b.task.id === 102)!
    expect(bar.typeIcon).not.toBeNull()
    expect(bar.typeIcon!.solo).toBe(false)
    expect(bar.typeIcon!.size).toBe(14)
    expect(bar.typeIcon!.x).toBe(bar.textHost.x + TEXT_PADDING)
    expect(bar.labelX).toBe(bar.textHost.x + TEXT_PADDING + TYPE_ICON_RESERVE)
    expect(bar.label.title).toBe('Reporte mensual de ventas')
    // Centrado en vertical dentro de la barra
    expect(bar.typeIcon!.y).toBe(bar.y + (BAR_HEIGHT - TYPE_ICON_SIZE) / 2)
  })

  it('si el texto ya no cabe con el glifo, queda el glifo solo y centrado en el tramo', () => {
    const data = makeGanttFixture()
    // «Ajuste de permisos»: 3 días × 16 px (8 semanas, con scroll) = 46 px; con el glifo el texto no cabe
    data.range.weeks = 8
    const bar = build(data, 500).rows[0].bars.find((b) => b.task.id === 103)!
    expect(bar.width).toBe(3 * 16 - 2)
    expect(bar.label).toEqual({ tag: null, tagTone: null, title: '', rest: '' })
    expect(bar.typeIcon).toEqual({
      x: bar.textHost.x + (bar.textHost.width - TYPE_ICON_SIZE) / 2,
      y: bar.y + (BAR_HEIGHT - TYPE_ICON_SIZE) / 2,
      solo: true,
      size: 14,
    })
  })

  it('una barra de un día con 8 semanas lleva su glifo: a 14 px con tramo de 16 o más, a 12 px con tramo de 14', () => {
    const data = makeGanttFixture()
    data.range.weeks = 8
    taskById(data, 103).segments = [{ kind: 'work', from: '2026-11-26', to: '2026-11-26' }]
    // Día de 19 px (el que da un contenedor de unos 1280 px con 56 días): el tramo mide 17 px
    const con = build(data, LABEL_WIDTH + 19 * 28).rows[0].bars.find((b) => b.task.id === 103)!
    expect(con.width).toBe(17)
    expect(con.typeIcon?.solo).toBe(true)
    expect(con.typeIcon?.size).toBe(14)
    expect(con.typeIcon!.x).toBeCloseTo(con.textHost.x + (17 - 14) / 2)
    // Con el día en su mínimo (16 px) el tramo mide 14 px: glifo reducido a 12 px, centrado
    const chico = build(data, 500).rows[0].bars.find((b) => b.task.id === 103)!
    expect(chico.width).toBe(14)
    expect(chico.typeIcon).toEqual({
      x: chico.textHost.x + 1,
      y: chico.y + (BAR_HEIGHT - 12) / 2,
      solo: true,
      size: 12,
    })
    expect(chico.label.title).toBe('')
  })

  it('una atrasada angosta lleva el glifo y la marca «!» (el glifo manda sobre la etiqueta)', () => {
    const data = makeGanttFixture()
    taskById(data, 302).segments = [
      { kind: 'work', from: '2026-11-20', to: '2026-11-24' },
      { kind: 'overdue', from: '2026-11-25', to: '2026-11-25' },
    ]
    taskById(data, 303).start_date = '2026-11-26'
    taskById(data, 303).segments = [{ kind: 'work', from: '2026-11-26', to: '2026-12-01' }]
    const bot = build(data).rows[2].bars.find((b) => b.task.id === 302)!
    expect(bot.label.tag).toBe('!')
    expect(bot.label.tagTone).toBe('overdue')
    expect(bot.typeIcon).not.toBeNull()
    expect(bot.typeIcon!.solo).toBe(false)
    expect(bot.labelX).toBe(bot.typeIcon!.x + TYPE_ICON_RESERVE)
  })

  it('«Atrasada» escrita fuera de la barra no quita el glifo', () => {
    const data = makeGanttFixture()
    taskById(data, 302).segments = [
      { kind: 'work', from: '2026-11-20', to: '2026-11-24' },
      { kind: 'overdue', from: '2026-11-25', to: '2026-11-25' },
    ]
    const bot = build(data).rows[2].bars.find((b) => b.task.id === 302)!
    expect(bot.outsideTag?.text).toBe('Atrasada')
    expect(bot.typeIcon).not.toBeNull()
    expect(bot.labelX).toBe(bot.textHost.x + TEXT_PADDING + (bot.typeIcon!.solo ? 0 : TYPE_ICON_RESERVE))
  })

  it('placeText: glifo + texto, glifo solo (14 o 12 px), o nada según el ancho del tramo', () => {
    const input = { title: 'Reporte de ventas', kind: 'cat. 2', tag: null, tagTone: null }
    const host = (width: number) => ({ x: 100, width })
    const ancho = placeText(input, host(300), 40)
    expect(ancho.typeIcon).toEqual({ x: 108, y: 44, solo: false, size: 14 })
    expect(ancho.labelX).toBe(126)
    // 60 px: sin glifo cabrían 4 letras (44 px), con glifo no (26 px) → glifo solo
    const justo = placeText(input, host(60), 40)
    expect(justo.label.title).toBe('')
    expect(justo.typeIcon).toEqual({ x: 123, y: 44, solo: true, size: 14 })
    // Entre 14 y 16 px: glifo reducido a 12 px
    expect(placeText(input, host(15), 40).typeIcon).toEqual({ x: 101.5, y: 45, solo: true, size: 12 })
    expect(placeText(input, host(14), 40).typeIcon).toEqual({ x: 101, y: 45, solo: true, size: 12 })
    expect(placeText(input, host(16), 40).typeIcon?.size).toBe(14)
    // Menos de 14 px: nada
    const minimo = placeText(input, host(13), 40)
    expect(minimo.typeIcon).toBeNull()
    expect(minimo.label.title).toBe('')
  })

  describe('placeText con una atrasada (el glifo manda sobre la etiqueta)', () => {
    const input = { title: 'Reporte de ventas', kind: 'cat. 2', tag: 'Atrasada', tagTone: 'overdue' as const }
    const colocar = (width: number) => placeText(input, { x: 100, width }, 40)

    it('con menos de 14 px no hay glifo; de 14 a 41 px va solo', () => {
      expect(colocar(13).typeIcon).toBeNull()
      for (let width = 14; width <= 41; width += 1) {
        const r = colocar(width)
        expect(r.typeIcon?.solo, String(width)).toBe(true)
        expect(r.label.title, String(width)).toBe('')
      }
    })

    it('de 42 a 74 px (tramos de 49–56 incluidos): glifo + «!», sin título', () => {
      for (let width = 42; width <= 74; width += 1) {
        const r = colocar(width)
        expect(r.typeIcon?.solo, String(width)).toBe(false)
        expect(r.label.tag, String(width)).toBe('!')
        expect(r.label.title, String(width)).toBe('')
        expect(r.labelX, String(width)).toBe(r.typeIcon!.x + TYPE_ICON_RESERVE)
      }
    })

    it('de 75 a 132 px: siempre glifo y, detrás, título y/o «!» (nunca «Atrasada»)', () => {
      for (let width = 75; width <= 132; width += 1) {
        const r = colocar(width)
        expect(r.typeIcon?.solo, String(width)).toBe(false)
        expect(r.label.tag === null || r.label.tag === '!', String(width)).toBe(true)
        expect(r.label.title !== '' || r.label.tag === '!', String(width)).toBe(true)
      }
    })

    it('desde 133 px caben el glifo, «Atrasada» y el título', () => {
      for (const width of [133, 160, 300]) {
        const r = colocar(width)
        expect(r.typeIcon?.solo, String(width)).toBe(false)
        expect(r.label.tag, String(width)).toBe('Atrasada')
        expect(r.label.title.length, String(width)).toBeGreaterThanOrEqual(4)
      }
    })

    it('nada se sale del tramo en ningún ancho', () => {
      for (let width = 14; width <= 320; width += 1) {
        const r = colocar(width)
        const derecha = 100 + width
        expect(r.typeIcon, String(width)).not.toBeNull()
        expect(r.typeIcon!.x, String(width)).toBeGreaterThanOrEqual(100)
        expect(r.typeIcon!.x + r.typeIcon!.size, String(width)).toBeLessThanOrEqual(derecha + 0.001)
        if (r.label.title !== '' || r.label.tag !== null) {
          expect(r.labelX + textWidth(r.label), String(width)).toBeLessThanOrEqual(derecha - TEXT_PADDING + 0.001)
        }
      }
    })
  })

  // Con 2, 4 y 8 semanas y distintos anchos de contenedor, ni el glifo ni el texto se salen del
  // tramo que los lleva (el texto, además, respeta su margen de 8 px a cada lado) y toda barra con
  // un tramo de 14 px o más lleva glifo.
  it('a 2, 4 y 8 semanas ni el glifo ni el texto se salen de la barra, y no falta ningún glifo', () => {
    for (const weeks of [2, 4, 8] as const) {
      for (const disponible of [200, 400, 600, 800, 1000, 1100, 1280, 1328, 1920, 2400]) {
        const data = makeGanttFixture()
        data.range.weeks = weeks
        // Tareas de un solo día para probar también los tramos más angostos
        taskById(data, 103).segments = [{ kind: 'work', from: '2026-11-26', to: '2026-11-26' }]
        taskById(data, 303).segments = [{ kind: 'work', from: '2026-12-01', to: '2026-12-01' }]
        for (const row of build(data, disponible).rows) {
          for (const bar of row.bars) {
            const contexto = `${weeks} sem, ${disponible}px, ${bar.task.title}`
            const host = bar.textHost
            const derecha = host.x + host.width
            expect(host.x, contexto).toBeGreaterThanOrEqual(bar.x)
            expect(derecha, contexto).toBeLessThanOrEqual(bar.x + bar.width + 0.001)
            if (host.width >= TYPE_ICON_SOLO_MIN) expect(bar.typeIcon, contexto).not.toBeNull()
            if (bar.typeIcon) {
              const lado = bar.typeIcon.size
              expect([TYPE_ICON_SIZE, TYPE_ICON_SMALL_SIZE], contexto).toContain(lado)
              expect(bar.typeIcon.x, contexto).toBeGreaterThanOrEqual(host.x - 0.001)
              expect(bar.typeIcon.x + lado, contexto).toBeLessThanOrEqual(derecha + 0.001)
              expect(bar.typeIcon.y, contexto).toBeGreaterThanOrEqual(bar.y)
              expect(bar.typeIcon.y + lado, contexto).toBeLessThanOrEqual(bar.y + BAR_HEIGHT)
              expect(host.width, contexto).toBeGreaterThanOrEqual(TYPE_ICON_SOLO_MIN)
              if (bar.typeIcon.solo) {
                expect(bar.label.title, contexto).toBe('')
                expect(bar.label.tag, contexto).toBeNull()
                if (lado === TYPE_ICON_SMALL_SIZE) expect(host.width, contexto).toBeLessThan(TYPE_ICON_SMALL_BELOW)
              } else {
                // Glifo + texto: el texto empieza justo después del glifo
                expect(bar.labelX, contexto).toBe(bar.typeIcon.x + TYPE_ICON_RESERVE)
                expect(lado, contexto).toBe(TYPE_ICON_SIZE)
              }
            }
            if (bar.label.title !== '' || bar.label.tag !== null) {
              expect(bar.labelX, contexto).toBeGreaterThanOrEqual(host.x + TEXT_PADDING - 0.001)
              expect(bar.labelX + textWidth(bar.label), contexto).toBeLessThanOrEqual(derecha - TEXT_PADDING + 0.001)
            }
          }
        }
      }
    }
  })
})
