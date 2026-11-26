// Barras horizontales apiladas por estado, una por persona, todas con la misma escala. Cada tramo
// lleva su número (un estado nunca se distingue solo por el color), los tramos se separan con 1 px,
// el total y el porcentaje van en texto y la tabla oculta repite todo.

import { formatInt, formatPct } from './format.ts'

export interface BarSegment {
  key: string
  label: string
  value: number
  color: string
}

export interface BarRow {
  id: number
  name: string
  total: number
  pct: number
  segments: BarSegment[]
}

interface StackedBarsProps {
  rows: BarRow[]
  /** Estados de la leyenda, en el orden de los segmentos. */
  legend: { key: string; label: string; color: string }[]
  ariaLabel: string
  groupHeader: string
}

export default function StackedBars({ rows, legend, ariaLabel, groupHeader }: StackedBarsProps) {
  const max = Math.max(1, ...rows.map((row) => row.segments.reduce((acc, seg) => acc + seg.value, 0)))
  const describeRow = (row: BarRow) => {
    const parts = row.segments.filter((seg) => seg.value > 0).map((seg) => `${seg.label} ${formatInt(seg.value)}`)
    return `${row.name}: ${formatInt(row.total)} en total, ${formatPct(row.pct)}${parts.length > 0 ? ` (${parts.join(', ')})` : ''}`
  }
  return (
    <figure className="dash-bars">
      <ul className="dash-legend dash-legend--inline" aria-hidden="true">
        {legend.map((item) => (
          <li key={item.key}>
            <span className="dash-swatch" style={{ background: item.color }} />
            <span className="dash-legend-name">{item.label}</span>
          </li>
        ))}
      </ul>

      <div role="img" aria-label={`${ariaLabel}. ${rows.map(describeRow).join('; ')}`} className="dash-bars-rows">
        {rows.map((row) => (
          <div key={row.id} className="dash-bar-row">
            <span className="dash-bar-name" title={row.name}>
              {row.name}
            </span>
            <span className="dash-bar">
              {row.segments
                .filter((seg) => seg.value > 0)
                .map((seg) => (
                  <span
                    key={seg.key}
                    className="dash-bar-segment"
                    style={{ flexBasis: `${(seg.value / max) * 100}%`, background: seg.color }}
                    title={`${seg.label}: ${formatInt(seg.value)}`}
                  >
                    {formatInt(seg.value)}
                  </span>
                ))}
            </span>
            <span className="dash-bar-stats">
              <strong>{formatInt(row.total)}</strong>
              <span>{formatPct(row.pct)}</span>
            </span>
          </div>
        ))}
      </div>

      <div className="visually-hidden dash-sr">
        <table>
          <caption>{ariaLabel}</caption>
          <thead>
            <tr>
              <th scope="col">{groupHeader}</th>
              {legend.map((item) => (
                <th key={item.key} scope="col">
                  {item.label}
                </th>
              ))}
              <th scope="col">Total</th>
              <th scope="col">Porcentaje</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <th scope="row">{row.name}</th>
                {legend.map((item) => (
                  <td key={item.key}>
                    {formatInt(row.segments.find((seg) => seg.key === item.key)?.value ?? 0)}
                  </td>
                ))}
                <td>{formatInt(row.total)}</td>
                <td>{formatPct(row.pct)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </figure>
  )
}
