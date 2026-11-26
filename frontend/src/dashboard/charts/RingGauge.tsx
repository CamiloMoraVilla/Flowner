// Anillo de progreso (por ejemplo la carga de un desarrollador: 2/3). El estado se lee también en
// texto («2/3», «Casi al límite»): el color nunca es el único indicador.

export type GaugeTone = 'normal' | 'warning' | 'alert'

interface RingGaugeProps {
  value: number
  max: number
  tone?: GaugeTone
  /** Texto dentro del anillo («2/3» o «86,7 %»). */
  centerText: string
  /** Nombre de lo que mide («Ana»). */
  label: string
  /** Estado en palabras («Casi al límite»). */
  caption?: string
  size?: number
}

const RADIUS = 40
const CIRCUMFERENCE = 2 * Math.PI * RADIUS

export default function RingGauge({
  value,
  max,
  tone = 'normal',
  centerText,
  label,
  caption,
  size = 96,
}: RingGaugeProps) {
  const ratio = max > 0 ? Math.min(1, Math.max(0, value / max)) : 0
  const length = ratio * CIRCUMFERENCE
  const description = `${label}: ${centerText}${caption ? `, ${caption}` : ''}`
  return (
    <figure className={`dash-ring dash-ring--${tone}`}>
      <svg
        role="img"
        aria-label={description}
        viewBox="0 0 100 100"
        width={size}
        height={size}
        className="dash-ring-svg"
      >
        <circle cx="50" cy="50" r={RADIUS} className="dash-ring-track" />
        {length > 0 && (
          <circle
            cx="50"
            cy="50"
            r={RADIUS}
            className="dash-ring-arc"
            strokeDasharray={`${length} ${CIRCUMFERENCE - length}`}
            transform="rotate(-90 50 50)"
          />
        )}
        <text x="50" y="50" textAnchor="middle" dominantBaseline="central" className="dash-ring-text">
          {centerText}
        </text>
      </svg>
      <figcaption aria-hidden="true" className="dash-ring-caption">
        <span className="dash-ring-label">{label}</span>
        {caption && <span className="dash-ring-state">{caption}</span>}
      </figcaption>
    </figure>
  )
}
