// Dibujo del Gantt en SVG, a medida. Toda la geometría sale de `ganttLayout.ts`; aquí solo se pinta
// y se maneja la interacción (clic, teclado y tooltip). No se calcula ninguna fecha.

import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'

import { dayNumber, formatDateLong, formatDateShort, formatMonthYear, weekdayLetter } from '../format/dates.ts'
import { businessDays, kindLong, STATUS_LABEL, TYPE_LABEL } from '../format/labels.ts'
import type { GanttResponse, GanttTask, TaskType } from '../types.ts'
import './Gantt.css'
import {
  buildLayout,
  capitalize,
  clipText,
  CHAR_WIDTH,
  DAY_HEADER_HEIGHT,
  DEFAULT_AVAILABLE_WIDTH,
  LABEL_WIDTH,
  MONTH_HEIGHT,
} from './ganttLayout.ts'
import type { BarLayout, MonthLayout, RowLayout } from './ganttLayout.ts'
import { overdueSince, pauseLines, taskAriaLabel } from './ganttText.ts'
import TypeGlyph from './TypeGlyph.tsx'

export interface GanttProps {
  data: GanttResponse
  onSelectTask: (task: GanttTask) => void
  selectedTaskId?: number | null
}

const TOOLTIP_WIDTH = 288
const TOOLTIP_GAP = 8
/** Ancho medio por carácter del nombre (13 px, seminegrita). */
const NAME_CHAR_WIDTH = 7.2
/** Bordes del contenedor con scroll: no cuentan como ancho útil. */
const SCROLL_BORDER = 2
const TYPE_ORDER: TaskType[] = ['bot', 'migration', 'fix']

interface ActiveTooltip {
  task: GanttTask
  left: number
  top: number
  above: boolean
}

function monthText(month: MonthLayout): string {
  const full = capitalize(formatMonthYear(month.firstDate))
  const available = month.width - 8
  if (full.length * CHAR_WIDTH <= available) return full
  // Si no cabe con el año, solo el nombre del mes (la primera palabra), recortado al ancho.
  return clipText(full.split(' ')[0], available)
}

function Legend() {
  return (
    <div className="gantt-legend" role="group" aria-label="Leyenda del Gantt">
      <div className="gantt-legend-group">
        <span className="gantt-legend-title" aria-hidden="true">
          Estado
        </span>
        <ul aria-label="Estado">
          <li>
            <span className="gantt-swatch gantt-swatch-scheduled" aria-hidden="true" />
            {STATUS_LABEL.scheduled}
          </li>
          <li>
            <span className="gantt-swatch gantt-swatch-in-progress" aria-hidden="true" />
            {STATUS_LABEL.in_progress}
          </li>
          <li>
            <span className="gantt-swatch gantt-swatch-paused" aria-hidden="true" />
            {STATUS_LABEL.paused}
          </li>
          <li>
            <span className="gantt-swatch gantt-swatch-pause" aria-hidden="true" />
            Tramo en pausa
          </li>
          <li>
            <span className="gantt-swatch gantt-swatch-overdue" aria-hidden="true" />
            Atrasada («!» si la barra es angosta)
          </li>
        </ul>
      </div>
      <div className="gantt-legend-group">
        <span className="gantt-legend-title" aria-hidden="true">
          Tipo
        </span>
        <ul aria-label="Tipo">
          {TYPE_ORDER.map((type) => (
            <li key={type}>
              <TypeGlyph kind={type} />
              {TYPE_LABEL[type]}
            </li>
          ))}
        </ul>
      </div>
      <div className="gantt-legend-group">
        <span className="gantt-legend-title" aria-hidden="true">
          Calendario
        </span>
        <ul aria-label="Calendario">
          <li>
            <span className="gantt-swatch gantt-swatch-off" aria-hidden="true" />
            Sábado, domingo o festivo
          </li>
        </ul>
      </div>
    </div>
  )
}

function TaskTooltip({ id, active }: { id: string; active: ActiveTooltip }) {
  const { task } = active
  return (
    <div
      id={id}
      role="tooltip"
      className="gantt-tooltip"
      style={{
        left: active.left,
        top: active.top,
        width: TOOLTIP_WIDTH,
        transform: active.above ? 'translateY(-100%)' : undefined,
      }}
    >
      <strong className="gantt-tooltip-title">{task.title}</strong>
      <dl className="gantt-tooltip-list">
        <dt>Cliente</dt>
        <dd>{task.client.name}</dd>
        <dt>Tipo</dt>
        <dd>{kindLong(task)}</dd>
        <dt>Estado</dt>
        <dd>{STATUS_LABEL[task.status]}</dd>
        <dt>Inicio</dt>
        <dd>{formatDateShort(task.start_date)}</dd>
        <dt>Fin</dt>
        <dd>{task.end_date ? formatDateShort(task.end_date) : 'Sin fecha de fin (pausada)'}</dd>
        {task.paused_business_days > 0 && (
          <>
            <dt>Días pausados</dt>
            <dd>{businessDays(task.paused_business_days)}</dd>
          </>
        )}
      </dl>
      {task.pauses.length > 0 && (
        <ul className="gantt-tooltip-pauses" aria-label="Pausas">
          {pauseLines(task).map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}
      {task.is_overdue && (
        <p className="gantt-tooltip-overdue">
          {overdueSince(task) ? `Atrasada desde ${formatDateShort(overdueSince(task)!)}` : 'Atrasada'}
        </p>
      )}
    </div>
  )
}

interface BarProps {
  bar: BarLayout
  hatchId: string
  selected: boolean
  describedBy: string | undefined
  onSelect: (task: GanttTask) => void
  onShow: (task: GanttTask, element: Element) => void
  onHide: () => void
}

function Bar({ bar, hatchId, selected, describedBy, onSelect, onShow, onHide }: BarProps) {
  const { task, label } = bar

  function onKeyDown(event: KeyboardEvent<SVGGElement>) {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      onSelect(task)
    } else if (event.key === 'Escape') {
      onHide()
    }
  }

  const className = [
    'gantt-bar',
    `gantt-bar-status-${task.status}`,
    task.is_overdue ? 'gantt-bar-overdue' : '',
    bar.segments.some((segment) => segment.kind === 'overdue') ? 'gantt-bar-has-overdue' : '',
    selected ? 'gantt-bar-selected' : '',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <g
      role="button"
      tabIndex={0}
      className={className}
      aria-label={taskAriaLabel(task)}
      aria-describedby={describedBy}
      data-task-id={task.id}
      onClick={() => onSelect(task)}
      onKeyDown={onKeyDown}
      onFocus={(event) => onShow(task, event.currentTarget)}
      onBlur={onHide}
      onMouseEnter={(event) => onShow(task, event.currentTarget)}
      onMouseLeave={onHide}
    >
      <path className="gantt-bar-halo" d={bar.haloPath} />
      {bar.segments.map((segment) => (
        <path
          key={`${segment.kind}-${segment.from}`}
          className={`gantt-seg gantt-seg-${segment.kind}`}
          d={segment.path}
          strokeDasharray={segment.kind === 'pause' ? '4 3' : undefined}
          fill={segment.kind === 'overdue' ? `url(#${hatchId})` : undefined}
          data-kind={segment.kind}
          data-from={segment.from}
          data-to={segment.to}
        />
      ))}
      {bar.typeIcon && (
        <TypeGlyph kind={task.type} x={bar.typeIcon.x} y={bar.typeIcon.y} size={bar.typeIcon.size} halo />
      )}
      {bar.segments.map(
        (segment) =>
          segment.label && (
            <text
              key={`label-${segment.from}`}
              className={`gantt-bar-segment-label gantt-bar-segment-label-${segment.kind}`}
              x={segment.x + segment.width / 2}
              y={bar.labelY}
              textAnchor="middle"
            >
              {segment.label}
            </text>
          ),
      )}
      {(label.tag || label.title) && (
        <text className="gantt-bar-text" x={bar.labelX} y={bar.labelY}>
          {label.tag && (
            <tspan className="gantt-bar-tag">{label.title ? `${label.tag} ` : label.tag}</tspan>
          )}
          {label.title && <tspan className="gantt-bar-title">{label.title}</tspan>}
          {label.title && label.rest && <tspan className="gantt-bar-kind">{label.rest}</tspan>}
        </text>
      )}
      {bar.outsideTag && (
        <text
          className="gantt-bar-tag gantt-bar-outside"
          x={bar.outsideTag.x}
          y={bar.outsideTag.y}
        >
          {bar.outsideTag.text}
        </text>
      )}
    </g>
  )
}

function DeveloperLabel({ row }: { row: RowLayout }) {
  const { developer } = row
  return (
    <g className="gantt-developer">
      <title>{developer.name}</title>
      <text className="gantt-developer-name" x={12} y={row.nameY}>
        {clipText(developer.name, LABEL_WIDTH - 24, NAME_CHAR_WIDTH)}
      </text>
      {developer.is_admin && (
        <text className="gantt-developer-role" x={12} y={row.roleY}>
          líder
        </text>
      )}
    </g>
  )
}

export default function Gantt({ data, onSelectTask, selectedTaskId = null }: GanttProps) {
  const tooltipId = useId()
  const hatchId = useId()
  const wrapRef = useRef<HTMLDivElement>(null)
  const [active, setActive] = useState<ActiveTooltip | null>(null)
  // Ancho del contenedor: de él sale el ancho de día. Sin ResizeObserver (jsdom) queda el valor por defecto.
  const [available, setAvailable] = useState(DEFAULT_AVAILABLE_WIDTH)

  useEffect(() => {
    const wrap = wrapRef.current
    if (!wrap || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width
      if (width && width > 0) setAvailable(Math.floor(width))
    })
    observer.observe(wrap)
    return () => observer.disconnect()
  }, [])

  const layout = useMemo(() => buildLayout(data, available - SCROLL_BORDER), [data, available])

  // Escape cierra el tooltip aunque aparezca por el ratón y el foco esté en otro lugar.
  useEffect(() => {
    if (!active) return
    function onKey(event: globalThis.KeyboardEvent) {
      if (event.key === 'Escape') setActive(null)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [active])

  function show(task: GanttTask, element: Element) {
    const wrap = wrapRef.current
    if (!wrap) return
    const area = wrap.getBoundingClientRect()
    const bar = element.getBoundingClientRect()
    const maxLeft = Math.max(0, area.width - TOOLTIP_WIDTH)
    const left = Math.min(Math.max(0, bar.left - area.left), maxLeft)
    const above = area.height > 0 && bar.top - area.top > area.height / 2
    const top = above ? bar.top - area.top - TOOLTIP_GAP : bar.bottom - area.top + TOOLTIP_GAP
    setActive({ task, left, top, above })
  }

  const hide = () => setActive(null)

  const { width, height, headerHeight, columns, months, rows } = layout
  const label = `Gantt del equipo: ${rows.length} ${rows.length === 1 ? 'fila' : 'filas'} de desarrolladores`

  return (
    <div className="gantt-chart" ref={wrapRef}>
      <div className="gantt-scroll">
        <div className="gantt-canvas">
          {/* Columna fija de nombres: no se desplaza con el scroll horizontal */}
          <svg
            className="gantt-names"
            width={LABEL_WIDTH}
            height={height}
            viewBox={`0 0 ${LABEL_WIDTH} ${height}`}
            role="group"
            aria-label="Desarrolladores"
          >
            <rect className="gantt-bg" x={0} y={0} width={LABEL_WIDTH} height={height} />
            <text className="gantt-corner" x={12} y={MONTH_HEIGHT + DAY_HEADER_HEIGHT - 10}>
              Desarrollador
            </text>
            <line className="gantt-line-header" x1={0} x2={LABEL_WIDTH} y1={headerHeight} y2={headerHeight} />
            {rows.map((row) => (
              <g key={row.developer.id} className="gantt-row" data-developer-id={row.developer.id}>
                <line
                  className="gantt-line-row"
                  x1={0}
                  x2={LABEL_WIDTH}
                  y1={row.y + row.height}
                  y2={row.y + row.height}
                />
                <DeveloperLabel row={row} />
              </g>
            ))}
            <line className="gantt-line-label" x1={LABEL_WIDTH - 0.5} x2={LABEL_WIDTH - 0.5} y1={0} y2={height} />
          </svg>

          {/* Línea de tiempo: esta zona es la que lleva el scroll horizontal */}
          <svg
            className="gantt-timeline"
            width={width}
            height={height}
            viewBox={`0 0 ${width} ${height}`}
            role="group"
            aria-label={label}
          >
            <defs>
              {/* Rayado del tramo atrasado: se distingue de la pausa (discontinuo) sin depender del color */}
              <pattern
                id={hatchId}
                width={6}
                height={6}
                patternUnits="userSpaceOnUse"
                patternTransform="rotate(45)"
              >
                <rect className="gantt-hatch-bg" width={6} height={6} />
                <line className="gantt-hatch-line" x1={0} y1={0} x2={0} y2={6} />
              </pattern>
            </defs>
            <rect className="gantt-bg" x={0} y={0} width={width} height={height} />

            {/* Sábados, domingos y festivos: columna sombreada en toda la altura */}
            {columns
              .filter((column) => !column.business)
              .map((column) => (
                <rect
                  key={`off-${column.date}`}
                  className="gantt-off"
                  data-date={column.date}
                  x={column.x}
                  y={0}
                  width={column.width}
                  height={height}
                >
                  {column.holiday && <title>{column.holiday}</title>}
                </rect>
              ))}

            {/* Líneas de semana (lunes) y de mes */}
            {columns
              .filter((column) => column.isWeekStart)
              .map((column) => (
                <line
                  key={`week-${column.date}`}
                  className="gantt-line-week"
                  x1={column.x}
                  x2={column.x}
                  y1={MONTH_HEIGHT}
                  y2={height}
                />
              ))}
            {months.slice(1).map((month) => (
              <line
                key={`month-${month.key}`}
                className="gantt-line-month"
                x1={month.x}
                x2={month.x}
                y1={0}
                y2={height}
              />
            ))}

            {/* Cabecera: mes, letra y número del día, marca de festivo */}
            <g className="gantt-header">
              {months.map((month) => (
                <text key={month.key} className="gantt-month" x={month.x + 6} y={14}>
                  {monthText(month)}
                </text>
              ))}
              {columns.map((column) => {
                const cx = column.x + column.width / 2
                const dateText = formatDateLong(column.date)
                return (
                  <g
                    key={column.date}
                    className={column.business ? 'gantt-day' : 'gantt-day gantt-day-off'}
                    data-date={column.date}
                  >
                    <title>{column.holiday ? `${dateText} · ${column.holiday}` : dateText}</title>
                    <text className="gantt-weekday" x={cx} y={MONTH_HEIGHT + 12} textAnchor="middle">
                      {weekdayLetter(column.weekday)}
                    </text>
                    {column.isToday && (
                      <circle className="gantt-today-dot" cx={cx} cy={MONTH_HEIGHT + 26} r={11} />
                    )}
                    <text
                      className={column.isToday ? 'gantt-daynum gantt-daynum-today' : 'gantt-daynum'}
                      x={cx}
                      y={MONTH_HEIGHT + 30}
                      textAnchor="middle"
                    >
                      {dayNumber(column.date)}
                    </text>
                    {column.holiday && (
                      <circle
                        className="gantt-holiday-mark"
                        data-holiday={column.holiday}
                        cx={cx}
                        cy={headerHeight - 4}
                        r={2.25}
                      />
                    )}
                  </g>
                )
              })}
            </g>

            <line className="gantt-line-header" x1={0} x2={width} y1={headerHeight} y2={headerHeight} />

            {/* Filas: separadores y aviso de fila vacía */}
            {rows.map((row) => (
              <g key={row.developer.id} className="gantt-row" data-developer-id={row.developer.id}>
                <line
                  className="gantt-line-row"
                  x1={0}
                  x2={width}
                  y1={row.y + row.height}
                  y2={row.y + row.height}
                />
                {row.isEmpty && (
                  <text className="gantt-empty" x={14} y={row.y + row.height / 2 + 4}>
                    Sin tareas en este periodo
                  </text>
                )}
              </g>
            ))}

            {/* Línea de hoy (solo si «hoy» está dentro del rango) */}
            {layout.todayX !== null && (
              <line
                className="gantt-today-line"
                x1={layout.todayX}
                x2={layout.todayX}
                y1={headerHeight}
                y2={height}
              />
            )}

            {/* Barras (encima de todo, en orden de tabulación: fila, carril, inicio). Los grupos por
                fila y las claves por id de tarea mantienen los nodos al recargar, así el foco no se pierde. */}
            {rows.map((row) => (
              <g key={row.developer.id} className="gantt-bars">
                {row.bars.map((bar) => (
                  <Bar
                    key={bar.task.id}
                    bar={bar}
                    hatchId={hatchId}
                    selected={bar.task.id === selectedTaskId}
                    describedBy={active?.task.id === bar.task.id ? tooltipId : undefined}
                    onSelect={onSelectTask}
                    onShow={show}
                    onHide={hide}
                  />
                ))}
              </g>
            ))}
          </svg>
        </div>
      </div>

      {active && <TaskTooltip id={tooltipId} active={active} />}
      <Legend />
    </div>
  )
}
