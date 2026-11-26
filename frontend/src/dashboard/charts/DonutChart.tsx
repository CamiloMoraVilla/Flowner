// Anillo (donut) con el total al centro y su leyenda con nombre, cantidad y porcentaje.
// Los datos (cantidad y porcentaje) llegan del backend; aquí solo se dibujan.

import { formatInt, formatPct } from './format.ts'

export interface DonutSlice {
  key: string | number
  label: string
  value: number
  /** Porcentaje del total que calculó el backend (para «Otros», la suma de los suyos). */
  pct: number
  /** Color CSS (un token de `palette.ts`). */
  color: string
}

interface DonutChartProps {
  slices: DonutSlice[]
  total: number
  /** Rótulo bajo la cifra central («bots»). */
  centerLabel: string
  ariaLabel: string
  /** Encabezados de la tabla oculta: grupo y cantidad. */
  groupHeader: string
  valueHeader: string
}

const RADIUS = 44
const CIRCUMFERENCE = 2 * Math.PI * RADIUS
const GAP = 1.5

export default function DonutChart({
  slices,
  total,
  centerLabel,
  ariaLabel,
  groupHeader,
  valueHeader,
}: DonutChartProps) {
  const sum = slices.reduce((acc, slice) => acc + slice.value, 0)
  const visible = slices.filter((slice) => slice.value > 0)
  const arcs = visible.map((slice, index) => {
    const full = (slice.value / sum) * CIRCUMFERENCE
    const before = visible.slice(0, index).reduce((acc, item) => acc + (item.value / sum) * CIRCUMFERENCE, 0)
    return { slice, length: Math.max(0, slices.length > 1 ? full - GAP : full), offset: before }
  })

  const summary = `${ariaLabel}: ${slices
    .map((slice) => `${slice.label} ${formatInt(slice.value)} (${formatPct(slice.pct)})`)
    .join(', ')}. Total ${formatInt(total)}.`

  return (
    <figure className="dash-donut">
      <svg role="img" aria-label={summary} viewBox="0 0 120 120" className="dash-donut-svg">
        <circle cx="60" cy="60" r={RADIUS} className="dash-donut-track" />
        {arcs.map(({ slice, length, offset: start }) => (
          <circle
            key={slice.key}
            cx="60"
            cy="60"
            r={RADIUS}
            className="dash-donut-arc"
            style={{ stroke: slice.color }}
            strokeDasharray={`${length} ${CIRCUMFERENCE - length}`}
            strokeDashoffset={-start}
            transform="rotate(-90 60 60)"
          />
        ))}
        <text x="60" y="58" textAnchor="middle" className="dash-donut-total">
          {formatInt(total)}
        </text>
        <text x="60" y="73" textAnchor="middle" className="dash-donut-sub">
          {centerLabel}
        </text>
      </svg>

      <ul className="dash-legend" aria-hidden="true">
        {slices.map((slice) => (
          <li key={slice.key}>
            <span className="dash-swatch" style={{ background: slice.color }} />
            <span className="dash-legend-name" title={slice.label}>
              {slice.label}
            </span>
            <span className="dash-legend-value">{formatInt(slice.value)}</span>
            <span className="dash-legend-pct">{formatPct(slice.pct)}</span>
          </li>
        ))}
      </ul>

      <div className="visually-hidden dash-sr">
        <table>
          <caption>{ariaLabel}</caption>
          <thead>
            <tr>
              <th scope="col">{groupHeader}</th>
              <th scope="col">{valueHeader}</th>
              <th scope="col">Porcentaje</th>
            </tr>
          </thead>
          <tbody>
            {slices.map((slice) => (
              <tr key={slice.key}>
                <th scope="row">{slice.label}</th>
                <td>{formatInt(slice.value)}</td>
                <td>{formatPct(slice.pct)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </figure>
  )
}
