// Tarjeta «Tareas abiertas por tipo»: cuántas tareas abiertas (programadas, en desarrollo, pausadas y
// en pruebas) son Bot, Migración o Fix. Las cifras las calcula el backend (`by_type`); aquí solo se
// muestran, con una barra proporcional (el ancho de cada tramo es su cifra, no un cálculo de negocio).
// Cada tipo lleva su nombre y su número en texto: nunca se distingue solo por el color.

import { useId } from 'react'

import { TYPE_LABEL } from '../format/labels.ts'
import type { DashboardResponse, TaskType } from '../types.ts'
import { formatInt } from './charts/format.ts'
import { CHART_COLORS } from './charts/palette.ts'

const TYPES: { key: TaskType; color: string }[] = [
  { key: 'bot', color: CHART_COLORS[1] },
  { key: 'migration', color: CHART_COLORS[3] },
  { key: 'fix', color: CHART_COLORS[4] },
]

export interface TypeBreakdownCardProps {
  byType: DashboardResponse['by_type']
}

/** «Bot 7, Migración 3, Fix 2» (o «sin tareas abiertas»), para el texto alternativo de la barra. */
function describe(byType: DashboardResponse['by_type']): string {
  const total = TYPES.reduce((acc, item) => acc + byType[item.key], 0)
  if (total === 0) return 'Tareas abiertas por tipo: sin tareas abiertas'
  const parts = TYPES.map((item) => `${TYPE_LABEL[item.key]} ${formatInt(byType[item.key])}`)
  return `Tareas abiertas por tipo: ${parts.join(', ')}`
}

export default function TypeBreakdownCard({ byType }: TypeBreakdownCardProps) {
  const id = useId()
  const total = TYPES.reduce((acc, item) => acc + byType[item.key], 0)
  return (
    <section aria-labelledby={id} className="card dash-card dash-card--types">
      <h2 id={id} className="card-title dash-card-title">
        Tareas abiertas por tipo
      </h2>

      <ul className="dash-types">
        {TYPES.map((item) => (
          <li key={item.key} className="dash-type">
            <span className="dash-type-label">
              <span className="dash-swatch" style={{ background: item.color }} aria-hidden="true" />
              {TYPE_LABEL[item.key]}
            </span>
            <strong className="dash-type-value">{formatInt(byType[item.key])}</strong>
          </li>
        ))}
      </ul>

      <div role="img" aria-label={describe(byType)} className="dash-type-bar">
        {TYPES.filter((item) => byType[item.key] > 0).map((item) => (
          <span
            key={item.key}
            className="dash-bar-segment"
            style={{ flexBasis: `${(byType[item.key] / total) * 100}%`, background: item.color }}
            title={`${TYPE_LABEL[item.key]}: ${formatInt(byType[item.key])}`}
          >
            {formatInt(byType[item.key])}
          </span>
        ))}
      </div>

      {total === 0 && <p className="hint">No hay tareas abiertas.</p>}
    </section>
  )
}
