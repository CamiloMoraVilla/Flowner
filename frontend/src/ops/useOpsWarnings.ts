// Avisos de las copias de seguridad para el líder: se piden al entrar y cada 30 minutos.
//
// Un fallo de red (o cualquier error) no rompe nada: se conservan los avisos anteriores y se
// vuelve a intentar en el siguiente ciclo. Los textos vienen en español del servidor.

import { useEffect, useState } from 'react'

import { api } from '../api/client.ts'

export const OPS_REFRESH_MS = 30 * 60 * 1000

export function useOpsWarnings(): string[] {
  const [warnings, setWarnings] = useState<string[]>([])

  useEffect(() => {
    let active = true

    async function load() {
      try {
        const status = await api.opsStatus()
        if (active && Array.isArray(status?.warnings)) setWarnings(status.warnings)
      } catch {
        // Sin conexión o sin permiso: el aviso es un extra, la aplicación sigue funcionando.
      }
    }

    void load()
    const timer = setInterval(() => void load(), OPS_REFRESH_MS)
    return () => {
      active = false
      clearInterval(timer)
    }
  }, [])

  return warnings
}
