// Tarjeta de cifra grande, con su icono. Es un botón: pulsarla lleva a la vista donde está el detalle.

import { formatInt } from './format.ts'
import KpiIcon from './kpiIcons.tsx'
import type { KpiIconName } from './kpiIcons.tsx'

/**
 * Color de vidrio de la tarjeta (todas son de vidrio translúcido, ninguna de relleno sólido):
 * `success` Entregados (verde), `in-progress` En desarrollo (amarillo), `testing` En pruebas
 * (violeta), `paused` Pausados (gris), `alert` Atrasados (rojo), `primary` Total general (azul de
 * acento) y `default` neutro. Atrasados es rojo siempre, también con cero atrasadas.
 */
export type KpiTone = 'default' | 'primary' | 'success' | 'in-progress' | 'testing' | 'paused' | 'alert'

interface KpiCardProps {
  label: string
  value: number
  /** Línea pequeña bajo la cifra («12 en el periodo»). */
  caption?: string
  tone?: KpiTone
  icon?: KpiIconName
  onClick?: () => void
}

export default function KpiCard({ label, value, caption, tone = 'default', icon, onClick }: KpiCardProps) {
  const text = formatInt(value)
  return (
    <button
      type="button"
      className={`dash-kpi dash-kpi--${tone}`}
      onClick={onClick}
      aria-label={`${label}: ${text}${caption ? `, ${caption}` : ''}`}
    >
      <span className="dash-kpi-label">{label}</span>
      <span className="dash-kpi-value">{text}</span>
      <span className="dash-kpi-caption">{caption ?? ' '}</span>
      {icon && (
        <span className="dash-kpi-icon" aria-hidden="true">
          <KpiIcon name={icon} />
        </span>
      )}
    </button>
  )
}
