// Geometría PURA del Gantt: convierte la respuesta de `GET /gantt` en posiciones y tamaños (unidades
// del `viewBox` del SVG). No dibuja nada y NO calcula fechas: las columnas salen de `days`, las fechas se
// ubican con un `Map` fecha → índice y los recortes comparan textos ISO («AAAA-MM-DD» ordena igual que
// las fechas). Qué días son hábiles, los tramos y los carriles los entrega el backend.

import type {
  GanttDay,
  GanttResponse,
  GanttRow,
  GanttSegment,
  GanttTask,
  GanttWeeks,
} from '../types.ts'
import { businessDays } from '../format/labels.ts'
import { barKindText } from './ganttText.ts'

// --- Medidas (unidades del viewBox) ---------------------------------------------------------

/** Ancho de la columna fija de nombres (px). */
export const LABEL_WIDTH = 180
export const MONTH_HEIGHT = 20
export const DAY_HEADER_HEIGHT = 38
export const HEADER_HEIGHT = MONTH_HEIGHT + DAY_HEADER_HEIGHT
export const LANE_HEIGHT = 26
export const ROW_PADDING = 12
export const BAR_HEIGHT = 22
export const BAR_RADIUS = 6
/** Separación entre una barra y el borde de su columna, a cada lado. */
export const BAR_INSET = 1
/** Margen interior del texto dentro de un tramo. */
export const TEXT_PADDING = 8
/** Ancho medio estimado por carácter (texto de 12 px); la geometría no mide fuentes. */
export const CHAR_WIDTH = 6.6
export const TAG_CHAR_WIDTH = 7.4
/** Letras mínimas del título para pintar texto en una barra; con menos no se escribe nada. */
export const MIN_TITLE_CHARS = 4
/** Lado del glifo de tipo (Bot, Migración, Fix) y el ancho que reserva delante del texto (glifo + hueco). */
export const TYPE_ICON_SIZE = 14
export const TYPE_ICON_RESERVE = 18
/** Ancho mínimo del tramo para pintar el glifo solo (sin texto) y centrado. */
export const TYPE_ICON_SOLO_MIN = 14
/** Con un tramo más angosto que esto, el glifo solo se dibuja reducido (a 12 px). */
export const TYPE_ICON_SMALL_BELOW = 16
export const TYPE_ICON_SMALL_SIZE = 12

/** Ancho disponible por defecto del contenedor (por ejemplo en jsdom, donde no se puede medir). */
export const DEFAULT_AVAILABLE_WIDTH = 1280
/** Ancho mínimo de día: por debajo de este valor aparece el scroll horizontal. */
export const COLUMN_MIN: Record<GanttWeeks, number> = { 2: 32, 4: 28, 8: 16 }
export const COLUMN_MAX: Record<GanttWeeks, number> = { 2: 72, 4: 56, 8: 36 }

/**
 * Ancho de día = clamp(floor((ancho disponible − columna de nombres) / número de días), mínimo, máximo).
 * `dayCount` es la cantidad de días del rango (`days.length`), no una fecha.
 */
export function columnWidth(
  weeks: number,
  availableWidth: number = DEFAULT_AVAILABLE_WIDTH,
  dayCount: number = weeks * 7,
): number {
  const w = (COLUMN_MIN[weeks as GanttWeeks] ? weeks : 4) as GanttWeeks
  const raw = dayCount > 0 ? Math.floor((availableWidth - LABEL_WIDTH) / dayCount) : COLUMN_MIN[w]
  return Math.min(COLUMN_MAX[w], Math.max(COLUMN_MIN[w], raw))
}

// --- Tipos ---------------------------------------------------------------------------------

export interface ColumnLayout {
  index: number
  date: string
  x: number
  width: number
  weekday: number
  business: boolean
  holiday: string | null
  isToday: boolean
  /** Lunes que no es la primera columna: lleva una línea de semana. */
  isWeekStart: boolean
}

export interface MonthLayout {
  /** «AAAA-MM» */
  key: string
  /** Primera fecha visible del mes (para darle formato). */
  firstDate: string
  startIndex: number
  span: number
  x: number
  width: number
}

export type TagTone = 'overdue' | 'pause'

export interface BarLabel {
  tag: string | null
  tagTone: TagTone | null
  title: string
  /** Resto del texto («· cat. 2»), ya recortado junto con el título. */
  rest: string
}

export interface SegmentLayout {
  kind: GanttSegment['kind']
  /** Extremos ya recortados al rango visible. */
  from: string
  to: string
  x: number
  width: number
  /** Contorno (`d` de un `<path>`) con las esquinas redondeadas solo en los extremos de la barra. */
  path: string
  /** Texto del tramo: «Pausada · N días hábiles» o «Pausada» en pausas, «Atrasada» en el tramo
   *  atrasado; `null` si no cabe o si el texto de la barra va en este tramo. */
  label: string | null
}

/** Glifo de tipo de una barra: esquina superior izquierda, y si va solo (centrado, sin texto). */
export interface TypeIcon {
  x: number
  y: number
  solo: boolean
  /** Lado con el que se dibuja: 14 px, o 12 px si va solo en un tramo de menos de 16 px. */
  size: number
}

export interface OutsideTag {
  text: string
  x: number
  y: number
}

export interface BarLayout {
  task: GanttTask
  x: number
  y: number
  width: number
  height: number
  segments: SegmentLayout[]
  /** La tarea empieza antes del primer día visible. */
  clippedStart: boolean
  /** La tarea sigue después del último día visible. */
  clippedEnd: boolean
  /** Contorno exterior (halo de selección y foco). */
  haloPath: string
  label: BarLabel
  labelX: number
  labelY: number
  /** Tramo que lleva el texto (y el glifo): posición y ancho. */
  textHost: { x: number; width: number }
  /** Ancho disponible para el texto dentro del tramo elegido (en píxeles del viewBox). */
  textMaxPx: number
  /** Glifo del tipo de tarea: delante del texto, solo si no cabe texto, o `null` (no hay sitio o manda la marca «!»). */
  typeIcon: TypeIcon | null
  /** «Atrasada» junto a la barra, cuando dentro no cabe y hay sitio libre a su derecha. */
  outsideTag: OutsideTag | null
}

export interface RowLayout {
  developer: GanttRow['developer']
  y: number
  height: number
  lanes: number
  bars: BarLayout[]
  isEmpty: boolean
  nameY: number
  roleY: number
}

export interface GanttLayout {
  columnWidth: number
  labelWidth: number
  /** Ancho de la zona de línea de tiempo (solo días; la columna de nombres va aparte). */
  width: number
  height: number
  headerHeight: number
  columns: ColumnLayout[]
  months: MonthLayout[]
  rows: RowLayout[]
  /** Índice de «hoy» en `days`, o `null` si no está en el rango. */
  todayIndex: number | null
  todayX: number | null
  dayIndex: Map<string, number>
}

// --- Texto ---------------------------------------------------------------------------------

/** Recorta un texto a un ancho en píxeles con puntos suspensivos (estimación por carácter). */
export function clipText(text: string, maxPx: number, charPx: number = CHAR_WIDTH): string {
  const max = Math.floor(maxPx / charPx)
  if (max <= 0) return ''
  if (text.length <= max) return text
  if (max === 1) return '…'
  return `${text.slice(0, max - 1).trimEnd()}…`
}

export function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

interface FitInput {
  title: string
  kind: string
  tag: string | null
  tagTone: TagTone | null
  maxPx: number
}

const EMPTY_LABEL: BarLabel = { tag: null, tagTone: null, title: '', rest: '' }

/** «título · tipo» recortado al ancho; `null` si no caben al menos 4 letras del título. */
function fitTitle(title: string, kind: string, maxPx: number): { title: string; rest: string } | null {
  const clipped = clipText(`${title} · ${kind}`, maxPx)
  if (clipped === '') return null
  const titlePart = clipped.slice(0, title.length)
  const complete = clipped.startsWith(title)
  if (!complete && titlePart.replace(/…$/, '').length < MIN_TITLE_CHARS) return null
  return { title: titlePart, rest: clipped.slice(titlePart.length) }
}

/**
 * Reparte el ancho entre la etiqueta («Atrasada», «Pausada»), el título y el tipo. Solo la atrasada
 * puede caer a la marca «!». Nunca devuelve texto vacío ni un título de menos de 4 letras: si no cabe,
 * el resultado queda sin texto (el tooltip y el `aria-label` lo dicen todo).
 */
export function fitLabel({ title, kind, tag, tagTone, maxPx }: FitInput): BarLabel {
  let available = maxPx
  let shownTag: string | null = null
  if (tag) {
    const tagPx = tag.length * TAG_CHAR_WIDTH + CHAR_WIDTH
    const markPx = TAG_CHAR_WIDTH + CHAR_WIDTH
    if (available >= tagPx + MIN_TITLE_CHARS * CHAR_WIDTH) {
      shownTag = tag
      available -= tagPx
    } else if (tagTone === 'overdue' && available >= markPx + MIN_TITLE_CHARS * CHAR_WIDTH) {
      shownTag = '!'
      available -= markPx
    }
  }
  const fitted = fitTitle(title, kind, available)
  if (!fitted) {
    // Sin sitio para el título: la atrasada deja al menos su marca.
    if (tagTone === 'overdue' && maxPx >= TAG_CHAR_WIDTH) {
      return { tag: '!', tagTone, title: '', rest: '' }
    }
    return EMPTY_LABEL
  }
  return { tag: shownTag, tagTone: shownTag ? tagTone : null, ...fitted }
}

interface TextPlacement {
  label: BarLabel
  labelX: number
  typeIcon: TypeIcon | null
}

/**
 * Coloca el texto de la barra y su glifo de tipo dentro del tramo `host`:
 * El glifo de tipo tiene prioridad sobre la ETIQUETA de texto («Atrasada»): el atraso ya se indica con
 * el rayado y el contorno rojos, y con «!» o «Atrasada» si caben.
 * - si el título cabe (≥ 4 letras) tras reservar 18 px, glifo + texto (con «!» o «Atrasada» si caben);
 * - si de una atrasada solo cabe la marca «!» (o el título pero no «!»), glifo + «!»;
 * - si no, el glifo solo y centrado (a 12 px si el tramo mide menos de 16 px); la atrasada escribe
 *   «Atrasada» a la derecha de la barra si hay hueco (`placeOutsideTags`);
 * - solo se omite el glifo si el tramo no llega a 14 px.
 */
export function placeText(
  input: Omit<FitInput, 'maxPx'>,
  host: { x: number; width: number },
  barY: number,
): TextPlacement {
  const maxPx = host.width - 2 * TEXT_PADDING
  const plain = fitLabel({ ...input, maxPx })
  const plainPlacement: TextPlacement = { label: plain, labelX: host.x + TEXT_PADDING, typeIcon: null }
  if (host.width < TYPE_ICON_SOLO_MIN) return plainPlacement
  let withIcon = fitLabel({ ...input, maxPx: maxPx - TYPE_ICON_RESERVE })
  // Una atrasada sin sitio para «!» junto al título prefiere glifo + «!» a un título sin marca de atraso
  if (input.tagTone === 'overdue' && withIcon.tag === null && maxPx - TYPE_ICON_RESERVE >= TAG_CHAR_WIDTH) {
    withIcon = { tag: '!', tagTone: 'overdue', title: '', rest: '' }
  }
  // Glifo + texto, o glifo + «!» de una atrasada angosta aunque no quepa el título
  if (withIcon.title !== '' || withIcon.tag === '!') {
    return {
      label: withIcon,
      labelX: host.x + TEXT_PADDING + TYPE_ICON_RESERVE,
      typeIcon: {
        x: host.x + TEXT_PADDING,
        y: barY + (BAR_HEIGHT - TYPE_ICON_SIZE) / 2,
        solo: false,
        size: TYPE_ICON_SIZE,
      },
    }
  }
  const size = host.width >= TYPE_ICON_SMALL_BELOW ? TYPE_ICON_SIZE : TYPE_ICON_SMALL_SIZE
  return {
    label: EMPTY_LABEL,
    labelX: host.x + TEXT_PADDING,
    typeIcon: {
      x: host.x + (host.width - size) / 2,
      y: barY + (BAR_HEIGHT - size) / 2,
      solo: true,
      size,
    },
  }
}

// --- Formas --------------------------------------------------------------------------------

/** Rectángulo con esquinas redondeadas solo a la izquierda y/o a la derecha. */
export function barPath(
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
  roundLeft: boolean,
  roundRight: boolean,
): string {
  const r = Math.max(0, Math.min(radius, width / 2, height / 2))
  const rl = roundLeft ? r : 0
  const rr = roundRight ? r : 0
  const right = x + width
  const bottom = y + height
  const arc = (radiusArc: number, toX: number, toY: number) =>
    radiusArc ? `A${radiusArc} ${radiusArc} 0 0 1 ${toX} ${toY}` : ''
  return [
    `M${x + rl} ${y}`,
    `H${right - rr}`,
    arc(rr, right, y + rr),
    `V${bottom - rr}`,
    arc(rr, right - rr, bottom),
    `H${x + rl}`,
    arc(rl, x, bottom - rl),
    `V${y + rl}`,
    arc(rl, x + rl, y),
    'Z',
  ].join('')
}

// --- Cálculo -------------------------------------------------------------------------------

function buildColumns(
  days: GanttDay[],
  colWidth: number,
  today: string,
): { columns: ColumnLayout[]; dayIndex: Map<string, number>; todayIndex: number | null } {
  const dayIndex = new Map<string, number>()
  const columns = days.map((day, index) => {
    dayIndex.set(day.date, index)
    return {
      index,
      date: day.date,
      x: index * colWidth,
      width: colWidth,
      weekday: day.weekday,
      business: day.business,
      holiday: day.holiday,
      isToday: day.date === today,
      isWeekStart: day.weekday === 0 && index > 0,
    }
  })
  return { columns, dayIndex, todayIndex: dayIndex.get(today) ?? null }
}

function buildMonths(columns: ColumnLayout[], colWidth: number): MonthLayout[] {
  const months: MonthLayout[] = []
  for (const column of columns) {
    const key = column.date.slice(0, 7)
    const last = months[months.length - 1]
    if (last && last.key === key) {
      last.span += 1
      last.width += colWidth
    } else {
      months.push({
        key,
        firstDate: column.date,
        startIndex: column.index,
        span: 1,
        x: column.x,
        width: colWidth,
      })
    }
  }
  return months
}

/** Recorta un tramo al rango visible; `null` si queda totalmente fuera. */
function clipSegment(
  segment: GanttSegment,
  first: string,
  last: string,
): { from: string; to: string } | null {
  if (segment.to < first || segment.from > last) return null
  return {
    from: segment.from < first ? first : segment.from,
    to: segment.to > last ? last : segment.to,
  }
}

/** ¿Cabe `text` (en negrita) dentro de un tramo de ese ancho, con su margen? */
function fits(text: string, width: number): boolean {
  return text.length * TAG_CHAR_WIDTH + 2 * TEXT_PADDING <= width
}

/**
 * Texto de un tramo de pausa: «Pausada · N días hábiles» si cabe, «Pausada» si no, nada si tampoco.
 * Los días son `business_days` de la pausa cuyo `paused_on` coincide con el inicio del tramo (búsqueda
 * en los datos del backend, no un cálculo de fechas).
 */
function pauseLabel(task: GanttTask, sourceFrom: string, width: number): string | null {
  const pause = task.pauses.find((p) => p.paused_on === sourceFrom)
  if (pause) {
    const long = `Pausada · ${businessDays(pause.business_days)}`
    if (fits(long, width)) return long
  }
  return fits('Pausada', width) ? 'Pausada' : null
}

function buildBar(
  task: GanttTask,
  rowY: number,
  columns: ColumnLayout[],
  dayIndex: Map<string, number>,
  colWidth: number,
): BarLayout | null {
  if (columns.length === 0) return null
  const first = columns[0].date
  const last = columns[columns.length - 1].date

  const visible: {
    kind: GanttSegment['kind']
    from: string
    to: string
    /** Inicio original del tramo (sin recortar), para buscar su pausa. */
    sourceFrom: string
    start: number
    end: number
  }[] = []
  for (const segment of task.segments) {
    const clipped = clipSegment(segment, first, last)
    if (!clipped) continue
    const start = dayIndex.get(clipped.from)
    const end = dayIndex.get(clipped.to)
    if (start === undefined || end === undefined) continue
    visible.push({ kind: segment.kind, ...clipped, sourceFrom: segment.from, start, end })
  }
  if (visible.length === 0) return null

  const clippedStart = task.segments[0] !== undefined && task.segments[0].from < first
  const clippedEnd =
    task.segments[task.segments.length - 1] !== undefined &&
    task.segments[task.segments.length - 1].to > last

  const y = rowY + ROW_PADDING / 2 + task.lane * LANE_HEIGHT + (LANE_HEIGHT - BAR_HEIGHT) / 2
  const segments: SegmentLayout[] = visible.map((segment, i) => {
    const x = segment.start * colWidth + BAR_INSET
    const width = (segment.end - segment.start + 1) * colWidth - 2 * BAR_INSET
    return {
      kind: segment.kind,
      from: segment.from,
      to: segment.to,
      x,
      width,
      path: barPath(
        x,
        y,
        width,
        BAR_HEIGHT,
        BAR_RADIUS,
        i === 0 && !clippedStart,
        i === visible.length - 1 && !clippedEnd,
      ),
      label: null,
    }
  })

  const barX = segments[0].x
  const barRight = segments[segments.length - 1].x + segments[segments.length - 1].width

  // El texto va en el tramo de trabajo más ancho; si no hay trabajo visible, en el más ancho de todos.
  const work = segments.filter((segment) => segment.kind === 'work')
  const pool = work.length > 0 ? work : segments
  const host = pool.reduce((best, segment) => (segment.width > best.width ? segment : best))
  const hostIsPause = host.kind === 'pause'

  segments.forEach((segment, i) => {
    if (segment === host || segment.kind === 'work') return
    if (segment.kind === 'pause') {
      segment.label = pauseLabel(task, visible[i].sourceFrom, segment.width)
    } else {
      segment.label = fits('Atrasada', segment.width) ? 'Atrasada' : null
    }
  })

  // Si el tramo atrasado ya dice «Atrasada», la etiqueta del texto no lo repite.
  const overdueLabelled = segments.some((segment) => segment.label === 'Atrasada')
  const needsOverdueTag = task.is_overdue && !overdueLabelled
  const tag = hostIsPause ? 'Pausada' : needsOverdueTag ? 'Atrasada' : null
  const tagTone: TagTone | null = hostIsPause ? 'pause' : needsOverdueTag ? 'overdue' : null
  const textMaxPx = host.width - 2 * TEXT_PADDING
  const textHost = { x: host.x, width: host.width }
  const placement = placeText({ title: task.title, kind: barKindText(task), tag, tagTone }, textHost, y)

  return {
    task,
    x: barX,
    y,
    width: barRight - barX,
    height: BAR_HEIGHT,
    segments,
    clippedStart,
    clippedEnd,
    haloPath: barPath(
      barX - 3,
      y - 3,
      barRight - barX + 6,
      BAR_HEIGHT + 6,
      BAR_RADIUS + 3,
      !clippedStart,
      !clippedEnd,
    ),
    label: placement.label,
    labelX: placement.labelX,
    labelY: y + 15,
    textHost,
    textMaxPx,
    typeIcon: placement.typeIcon,
    outsideTag: null,
  }
}

/** Ancho que necesita la palabra «Atrasada» escrita fuera de la barra (con su margen). */
const OUTSIDE_TAG_WIDTH = 'Atrasada'.length * TAG_CHAR_WIDTH + 12

/**
 * Si «Atrasada» no cabe dentro de una barra atrasada, la escribe a su derecha cuando el hueco hasta la
 * siguiente barra del mismo carril (o el borde del gráfico) lo permite; si no, queda la marca «!».
 */
function placeOutsideTags(bars: BarLayout[], chartWidth: number): void {
  for (const bar of bars) {
    if (!bar.task.is_overdue || bar.label.tag === 'Atrasada' || bar.label.tag === 'Pausada') continue
    if (bar.segments.some((segment) => segment.label === 'Atrasada')) continue
    const right = bar.x + bar.width
    const limit = bars
      .filter((other) => other !== bar && other.task.lane === bar.task.lane && other.x >= right)
      .reduce((min, other) => Math.min(min, other.x), chartWidth)
    if (limit - right < OUTSIDE_TAG_WIDTH) continue
    bar.outsideTag = { text: 'Atrasada', x: right + 8, y: bar.labelY }
    const placement = placeText(
      { title: bar.task.title, kind: barKindText(bar.task), tag: null, tagTone: null },
      bar.textHost,
      bar.y,
    )
    bar.label = placement.label
    bar.labelX = placement.labelX
    bar.typeIcon = placement.typeIcon
  }
}

/** Orden de tabulación: por carril, luego por inicio y luego por id. */
function compareBars(a: GanttTask, b: GanttTask): number {
  if (a.lane !== b.lane) return a.lane - b.lane
  if (a.start_date !== b.start_date) return a.start_date < b.start_date ? -1 : 1
  return a.id - b.id
}

/**
 * `availableWidth` es el ancho del contenedor (se mide con ResizeObserver); de él sale el ancho de día.
 */
export function buildLayout(
  data: GanttResponse,
  availableWidth: number = DEFAULT_AVAILABLE_WIDTH,
): GanttLayout {
  const colWidth = columnWidth(data.range.weeks, availableWidth, data.days.length)
  const { columns, dayIndex, todayIndex } = buildColumns(data.days, colWidth, data.today)
  const months = buildMonths(columns, colWidth)

  let y = HEADER_HEIGHT
  const rows: RowLayout[] = data.rows.map((row) => {
    const lanes = Math.max(1, row.lanes)
    const height = lanes * LANE_HEIGHT + ROW_PADDING
    const bars = [...row.tasks]
      .sort(compareBars)
      .map((task) => buildBar(task, y, columns, dayIndex, colWidth))
      .filter((bar): bar is BarLayout => bar !== null)
    placeOutsideTags(bars, columns.length * colWidth)
    const layout: RowLayout = {
      developer: row.developer,
      y,
      height,
      lanes,
      bars,
      isEmpty: bars.length === 0,
      nameY: y + ROW_PADDING / 2 + 14,
      roleY: y + ROW_PADDING / 2 + 27,
    }
    y += height
    return layout
  })

  return {
    columnWidth: colWidth,
    labelWidth: LABEL_WIDTH,
    width: columns.length * colWidth,
    height: y,
    headerHeight: HEADER_HEIGHT,
    columns,
    months,
    rows,
    todayIndex,
    todayX: todayIndex === null ? null : todayIndex * colWidth + colWidth / 2,
    dayIndex,
  }
}
