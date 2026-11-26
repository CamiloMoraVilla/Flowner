// Tareas por vencer para el aviso de la carcasa. Se piden una sola vez por ingreso: al montar la
// carcasa, si la marca de «ya salió» (`dueSoonSeen.ts`) no está puesta, se llama a `api.dueSoon()` y
// se marca al recibir la respuesta, con o sin tareas y también si falla. Un fallo no molesta a la
// persona: no sale nada. Las fechas y los días los manda el backend; aquí no se calcula nada.

import { useEffect, useState } from 'react'

import { api } from '../api/client.ts'
import type { DueSoonResponse } from '../types.ts'
import { hasSeenDueSoon, markDueSoonSeen } from './dueSoonSeen.ts'

/** La respuesta del aviso, o `null` si no hay nada que mostrar (ya salió, error o sin tareas). */
export function useDueSoon(): DueSoonResponse | null {
  const [due, setDue] = useState<DueSoonResponse | null>(null)

  useEffect(() => {
    if (hasSeenDueSoon()) return
    let active = true

    async function load() {
      try {
        const response = await api.dueSoon()
        if (!active) return
        markDueSoonSeen()
        if (response && Array.isArray(response.items) && response.items.length > 0) setDue(response)
      } catch {
        // Sin conexión o sin permiso: el aviso es un extra. Igual se marca para no insistir.
        if (active) markDueSoonSeen()
      }
    }

    void load()
    return () => {
      active = false
    }
  }, [])

  return due
}
