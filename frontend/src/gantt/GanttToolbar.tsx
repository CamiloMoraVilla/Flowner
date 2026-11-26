// Barra de herramientas del Gantt: anterior, hoy, siguiente, semanas visibles y etiqueta del rango.
// Los valores de `from` para navegar son los de `navigation` del backend, sin tocarlos.

import { useId } from 'react'
import type { ChangeEvent } from 'react'

import { formatRange } from '../format/dates.ts'
import type { GanttResponse, GanttWeeks } from '../types.ts'
import './GanttToolbar.css'

export interface GanttToolbarProps {
  range: GanttResponse['range']
  navigation: GanttResponse['navigation']
  /** Semanas elegidas por la persona (puede diferir un instante de `range.weeks` mientras carga). */
  weeks: GanttWeeks
  busy?: boolean
  /** Pide el Gantt desde esa fecha (tal cual la dio el backend). */
  onNavigate: (from: string) => void
  onWeeksChange: (weeks: GanttWeeks) => void
}

const OPCIONES: GanttWeeks[] = [2, 4, 8]

export default function GanttToolbar({
  range,
  navigation,
  weeks,
  busy = false,
  onNavigate,
  onWeeksChange,
}: GanttToolbarProps) {
  const selectId = useId()

  function onChange(event: ChangeEvent<HTMLSelectElement>) {
    const value = Number(event.target.value)
    if (value === 2 || value === 4 || value === 8) onWeeksChange(value)
  }

  return (
    <div className="gantt-toolbar" role="toolbar" aria-label="Navegación del Gantt">
      <div className="gantt-toolbar-nav">
        <button type="button" className="btn" onClick={() => onNavigate(navigation.previous)}>
          Anterior
        </button>
        <button type="button" className="btn" onClick={() => onNavigate(navigation.today)}>
          Hoy
        </button>
        <button type="button" className="btn" onClick={() => onNavigate(navigation.next)}>
          Siguiente
        </button>
      </div>

      <p className="gantt-toolbar-range" aria-live="polite" aria-busy={busy}>
        {formatRange(range.from, range.to)}
      </p>

      <div className="gantt-toolbar-weeks">
        <label htmlFor={selectId}>Semanas</label>
        <select id={selectId} className="select" value={weeks} onChange={onChange}>
          {OPCIONES.map((opcion) => (
            <option key={opcion} value={opcion}>
              {opcion} semanas
            </option>
          ))}
        </select>
      </div>
    </div>
  )
}
