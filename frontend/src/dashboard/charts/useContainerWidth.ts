// Ancho real de un contenedor, para dibujar el SVG a tamaño 1:1 (los rótulos no se escalan con la
// pantalla). Sin ResizeObserver (pruebas) o sin medida se usa `fallback`.

import { useLayoutEffect, useState } from 'react'
import type { RefObject } from 'react'

export function useContainerWidth(ref: RefObject<HTMLElement | null>, fallback: number): number {
  const [width, setWidth] = useState(fallback)
  useLayoutEffect(() => {
    const element = ref.current
    if (!element) return
    const update = () => {
      const measured = Math.round(element.clientWidth)
      setWidth(measured > 0 ? Math.max(320, measured) : fallback)
    }
    update()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(update)
    observer.observe(element)
    return () => observer.disconnect()
  }, [ref, fallback])
  return width
}
