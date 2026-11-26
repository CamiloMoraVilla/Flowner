// Gráfica de línea con dos o más series: curva suave, área en degradado bajo cada serie, ejes con
// rótulos, malla suave y un punto resaltado con su etiqueta al pasar el ratón o al enfocar con el
// teclado (flechas, Inicio y Fin). Los rótulos de los periodos llegan del backend; aquí solo se
// dibujan. Se dibuja a tamaño real (mide su contenedor) con alto fijo, así los rótulos no crecen
// con la pantalla. La tabla oculta repite los mismos datos.

import { useId, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'

import { monotoneArea, monotonePath } from './curve.ts'
import { formatInt, niceScale } from './format.ts'
import { useContainerWidth } from './useContainerWidth.ts'

export interface LineSeries {
  key: string
  name: string
  /** Color CSS (un token de `palette.ts`). */
  color: string
  /** Forma del marcador: no depender solo del color. */
  marker: 'circle' | 'diamond'
  values: number[]
}

interface LineChartProps {
  /** Rótulo de cada periodo (de `series[].label` del backend). */
  labels: string[]
  series: LineSeries[]
  ariaLabel: string
  /** Encabezado de la primera columna de la tabla oculta («Periodo»). */
  periodHeader: string
  /** Antepuesto al rótulo en la etiqueta del punto («Semana del» → «Semana del 2 nov»). */
  periodPrefix?: string
}

const FALLBACK_WIDTH = 640
const HEIGHT = 280
const MARGIN = { top: 40, right: 32, bottom: 36, left: 44 }
const PLOT_H = HEIGHT - MARGIN.top - MARGIN.bottom
const LABEL_SLOT = 64 // ancho mínimo, en px, que se le deja a cada rótulo del eje X
const CHAR_WIDTH = 7.2 // ancho medio de un carácter de la etiqueta a 13 px

function Marker({
  kind,
  x,
  y,
  size,
  color,
}: {
  kind: LineSeries['marker']
  x: number
  y: number
  size: number
  color: string
}) {
  if (kind === 'circle') {
    return <circle cx={x} cy={y} r={size} className="dash-line-marker" style={{ stroke: color }} />
  }
  const d = size * 1.25
  return (
    <rect
      x={x - d / 2}
      y={y - d / 2}
      width={d}
      height={d}
      className="dash-line-marker"
      style={{ stroke: color }}
      transform={`rotate(45 ${x} ${y})`}
    />
  )
}

export default function LineChart({ labels, series, ariaLabel, periodHeader, periodPrefix }: LineChartProps) {
  const uid = useId().replace(/:/g, '')
  const frameRef = useRef<HTMLDivElement>(null)
  const width = useContainerWidth(frameRef, FALLBACK_WIDTH)
  const [active, setActive] = useState<number | null>(null)
  const count = labels.length
  const plotW = width - MARGIN.left - MARGIN.right
  const max = Math.max(0, ...series.flatMap((item) => item.values))
  const { top, ticks } = niceScale(max)

  const xAt = (index: number) =>
    count <= 1 ? MARGIN.left + plotW / 2 : MARGIN.left + (plotW * index) / (count - 1)
  const yAt = (value: number) => MARGIN.top + PLOT_H - (value / top) * PLOT_H
  const baseline = yAt(0)
  // Con muchos periodos (meses) se muestra una de cada varias etiquetas del eje; siempre la última.
  const slot = count <= 1 ? plotW : plotW / (count - 1)
  const labelStep = Math.max(1, Math.ceil(LABEL_SLOT / slot))

  const periodName = (index: number) => (periodPrefix ? `${periodPrefix} ${labels[index]}` : labels[index])
  const describe = (index: number) =>
    `${periodName(index)}: ${series.map((item) => `${item.name} ${formatInt(item.values[index] ?? 0)}`).join(', ')}`
  const summary = labels.map((_, index) => describe(index)).join('; ')

  function onKeyDown(event: KeyboardEvent) {
    if (count === 0) return
    let next: number | null = null
    if (event.key === 'ArrowRight') next = Math.min(count - 1, (active ?? -1) + 1)
    else if (event.key === 'ArrowLeft') next = Math.max(0, (active ?? count) - 1)
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = count - 1
    if (next === null) return
    event.preventDefault()
    setActive(next)
  }

  const tooltipText = active === null ? '' : describe(active)
  const tooltipWidth = Math.min(width - 8, tooltipText.length * CHAR_WIDTH + 20)
  const tooltipX =
    active === null ? 0 : Math.min(width - tooltipWidth - 4, Math.max(4, xAt(active) - tooltipWidth / 2))

  return (
    <figure className="dash-line">
      <ul className="dash-legend dash-legend--inline" aria-hidden="true">
        {series.map((item) => (
          <li key={item.key}>
            <svg viewBox="0 0 24 10" width="24" height="10" className="dash-legend-line">
              <line x1="0" y1="5" x2="24" y2="5" style={{ stroke: item.color }} strokeWidth="2.5" strokeLinecap="round" />
              <Marker kind={item.marker} x={12} y={5} size={3.2} color={item.color} />
            </svg>
            <span className="dash-legend-name">{item.name}</span>
          </li>
        ))}
      </ul>

      <div
        ref={frameRef}
        role="group"
        tabIndex={0}
        aria-label={`${ariaLabel}. Usa las flechas para recorrer los periodos.`}
        className="dash-line-focus"
        onKeyDown={onKeyDown}
        onFocus={() => setActive((current) => current ?? count - 1)}
        onBlur={() => setActive(null)}
        onMouseLeave={() => setActive(null)}
      >
        <svg
          role="img"
          aria-label={`${ariaLabel}. ${summary}`}
          viewBox={`0 0 ${width} ${HEIGHT}`}
          width={width}
          height={HEIGHT}
          className="dash-line-svg"
        >
          <defs>
            {series.map((item) => (
              <linearGradient key={item.key} id={`${uid}-area-${item.key}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" style={{ stopColor: item.color }} stopOpacity="0.34" />
                <stop offset="100%" style={{ stopColor: item.color }} stopOpacity="0" />
              </linearGradient>
            ))}
          </defs>

          {ticks.map((tick) => (
            <g key={tick}>
              <line
                x1={MARGIN.left}
                x2={width - MARGIN.right}
                y1={yAt(tick)}
                y2={yAt(tick)}
                className="dash-line-grid"
              />
              <text x={MARGIN.left - 10} y={yAt(tick)} textAnchor="end" dominantBaseline="central" className="dash-axis-text">
                {formatInt(tick)}
              </text>
            </g>
          ))}
          {labels.map((label, index) =>
            (count - 1 - index) % labelStep === 0 ? (
              <text key={`${uid}-${index}`} x={xAt(index)} y={HEIGHT - 12} textAnchor="middle" className="dash-axis-text">
                {label}
              </text>
            ) : null,
          )}

          {series.map((item) => {
            const points = item.values.map((value, index) => [xAt(index), yAt(value)] as const)
            return (
              <g key={item.key}>
                <path d={monotoneArea(points, baseline)} className="dash-line-area" fill={`url(#${uid}-area-${item.key})`} />
                <path d={monotonePath(points)} className="dash-line-path" style={{ stroke: item.color }} />
              </g>
            )
          })}
          {series.map((item) =>
            item.values.map((value, index) => (
              <Marker
                key={`${item.key}-${index}`}
                kind={item.marker}
                x={xAt(index)}
                y={yAt(value)}
                size={active === index ? 5 : 3.4}
                color={item.color}
              />
            )),
          )}

          {active !== null && (
            <g data-testid="line-tooltip" aria-hidden="true" className="dash-line-tooltip">
              <line x1={xAt(active)} x2={xAt(active)} y1={MARGIN.top - 6} y2={baseline} className="dash-line-guide" />
              <rect x={tooltipX} y={2} width={tooltipWidth} height={26} rx={7} className="dash-line-tip-box" />
              <text x={tooltipX + tooltipWidth / 2} y={15} textAnchor="middle" dominantBaseline="central" className="dash-line-tip-text">
                {tooltipText}
              </text>
            </g>
          )}

          {labels.map((label, index) => (
            <rect
              key={`hit-${uid}-${label}-${index}`}
              data-testid="line-hit"
              x={xAt(index) - slot / 2}
              y={MARGIN.top}
              width={slot}
              height={PLOT_H}
              fill="transparent"
              onMouseEnter={() => setActive(index)}
            />
          ))}
        </svg>
      </div>

      <p className="visually-hidden dash-sr" role="status" aria-live="polite">
        {tooltipText}
      </p>

      <div className="visually-hidden dash-sr">
        <table>
          <caption>{ariaLabel}</caption>
          <thead>
            <tr>
              <th scope="col">{periodHeader}</th>
              {series.map((item) => (
                <th key={item.key} scope="col">
                  {item.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {labels.map((label, index) => (
              <tr key={`${label}-${index}`}>
                <th scope="row">{label}</th>
                {series.map((item) => (
                  <td key={item.key}>{formatInt(item.values[index] ?? 0)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </figure>
  )
}
