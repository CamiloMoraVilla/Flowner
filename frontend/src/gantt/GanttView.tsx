// Vista del Gantt: pide los datos al backend, muestra carga y error, y compone barra de herramientas
// y dibujo. `from` y `weeks` se conservan al recargar por `refreshKey`. Sin cálculo de fechas: los
// valores de navegación vienen del backend.

import { useEffect, useState } from 'react'

import { api } from '../api/client.ts'
import type { GanttResponse, GanttTask, GanttWeeks } from '../types.ts'
import Gantt from './Gantt.tsx'
import GanttToolbar from './GanttToolbar.tsx'
import './GanttView.css'

export interface GanttViewProps {
  /** Cambia cuando hay que volver a pedir el Gantt (después de crear, editar, pausar o retomar). */
  refreshKey: number
  /** Se llama al activar una barra (clic, Enter o Espacio). */
  onSelectTask: (task: GanttTask) => void
  /** Id de la tarea abierta en el panel de detalle, para resaltarla. */
  selectedTaskId?: number | null
}

interface Estado {
  /** Petición a la que corresponde `error` (ver `clave` en el componente). */
  clave: string | null
  /** Última respuesta buena: se conserva aunque una petición posterior falle. */
  data: GanttResponse | null
  error: string | null
}

const ERROR_GENERICO = 'No se pudo cargar el Gantt. Inténtalo de nuevo.'

export default function GanttView({ refreshKey, onSelectTask, selectedTaskId = null }: GanttViewProps) {
  const [from, setFrom] = useState<string | undefined>(undefined)
  const [weeks, setWeeks] = useState<GanttWeeks>(4)
  const [attempt, setAttempt] = useState(0)
  const [estado, setEstado] = useState<Estado>({ clave: null, data: null, error: null })

  // Identifica la petición actual: si difiere de la de `estado`, todavía se está cargando.
  const clave = `${from ?? ''}|${weeks}|${refreshKey}|${attempt}`
  const cargando = estado.clave !== clave

  useEffect(() => {
    let cancelled = false
    api
      .gantt(from, weeks)
      .then((data) => {
        if (!cancelled) setEstado({ clave, data, error: null })
      })
      .catch((error: unknown) => {
        if (cancelled) return
        const mensaje = error instanceof Error && error.message ? error.message : ERROR_GENERICO
        // Se conserva el último dibujo bueno para que la barra de herramientas siga a la vista.
        setEstado((previo) => ({ clave, data: previo.data, error: mensaje }))
      })
    return () => {
      cancelled = true
    }
  }, [from, weeks, clave])

  const fallo = !cargando && estado.error !== null
  const reintentar = (
    <div className="gantt-view-error">
      <p role="alert" className="error-text">
        {estado.error}
      </p>
      <button type="button" className="btn" onClick={() => setAttempt((n) => n + 1)}>
        Reintentar
      </button>
    </div>
  )

  // Sin ninguna respuesta todavía no hay valores de navegación: solo el estado de carga o el error.
  if (estado.data === null) {
    return (
      <div className="gantt-view gantt-view-state">
        {fallo ? reintentar : <p role="status">Cargando…</p>}
      </div>
    )
  }

  const { data } = estado
  return (
    <div className="gantt-view" aria-busy={cargando}>
      <GanttToolbar
        range={data.range}
        navigation={data.navigation}
        weeks={weeks}
        busy={cargando}
        onNavigate={setFrom}
        onWeeksChange={setWeeks}
      />
      {fallo ? (
        reintentar
      ) : (
        <div className={cargando ? 'gantt-view-body gantt-view-body-busy' : 'gantt-view-body'}>
          {data.rows.length === 0 ? (
            <p className="hint">No hay desarrolladores para mostrar.</p>
          ) : (
            <Gantt data={data} onSelectTask={onSelectTask} selectedTaskId={selectedTaskId} />
          )}
        </div>
      )}
    </div>
  )
}
