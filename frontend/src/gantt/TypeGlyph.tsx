// Glifos de tipo de tarea (Bot, Migración, Fix): SVG propio de 14 px, sin librería de iconos.
// Tres formas distintas, de trazo fino; el color nunca los distingue (los pinta CSS con --text y,
// dentro de una barra, con un halo de --surface para leerse sobre cualquier relleno). Son decorativos
// (`aria-hidden`): el tipo en texto va en el tooltip, en el `aria-label` y en la leyenda.

import type { TaskType } from '../types.ts'
import { TYPE_ICON_SIZE as GLYPH_SIZE } from './ganttLayout.ts'

interface TypeGlyphProps {
  kind: TaskType
  /** Posición dentro de otro <svg> (la barra del Gantt); en HTML (leyenda) no se usa. */
  x?: number
  y?: number
  /** Lado con el que se dibuja (el dibujo es de 14 px y se escala); 14 por omisión. */
  size?: number
  /** Con halo de superficie (sobre las barras); sin él en la leyenda. */
  halo?: boolean
}

/** Las formas de cada glifo; se pintan dos veces (halo y trazo) con la misma geometría. */
function Shapes({ kind }: { kind: TaskType }) {
  if (kind === 'bot') {
    return (
      <>
        <rect x={2.5} y={5} width={9} height={7} rx={2} />
        <path d="M7 5V2.4" />
        <circle className="gantt-glyph-dot" cx={7} cy={1.9} r={0.9} />
        <circle className="gantt-glyph-dot" cx={5.2} cy={8.5} r={0.9} />
        <circle className="gantt-glyph-dot" cx={8.8} cy={8.5} r={0.9} />
      </>
    )
  }
  if (kind === 'migration') {
    return (
      <>
        <path d="M2 4.5H11.5M9 2L11.5 4.5L9 7" />
        <path d="M12 9.5H2.5M5 7L2.5 9.5L5 12" />
      </>
    )
  }
  // Llave inglesa: cabeza abierta arriba a la derecha y mango en diagonal.
  return (
    <path d="M10.6 1.8a3.1 3.1 0 0 0-3.9 4L2.5 10a1.2 1.2 0 0 0 1.7 1.7L8.4 7.5a3.1 3.1 0 0 0 4-3.9L10.5 5.5 8.9 3.9z" />
  )
}

export default function TypeGlyph({ kind, x, y, size = GLYPH_SIZE, halo = false }: TypeGlyphProps) {
  return (
    <svg
      className={`gantt-glyph gantt-glyph-${kind}`}
      data-type={kind}
      x={x}
      y={y}
      width={size}
      height={size}
      viewBox={`0 0 ${GLYPH_SIZE} ${GLYPH_SIZE}`}
      aria-hidden="true"
      focusable="false"
    >
      {halo && (
        <g className="gantt-glyph-halo">
          <Shapes kind={kind} />
        </g>
      )}
      <g className="gantt-glyph-line">
        <Shapes kind={kind} />
      </g>
    </svg>
  )
}
