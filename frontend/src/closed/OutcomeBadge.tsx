// Etiqueta del resultado de una tarea Cerrada: «Entregada» o «Cancelada» (siempre con texto).

import { OUTCOME_LABEL } from '../format/labels.ts'
import type { ClosedOutcome } from '../types.ts'
import './closed.css'

export default function OutcomeBadge({ outcome }: { outcome: ClosedOutcome }) {
  return (
    <span className={`badge badge--${outcome} closed-outcome closed-outcome--${outcome}`}>
      {OUTCOME_LABEL[outcome]}
    </span>
  )
}
