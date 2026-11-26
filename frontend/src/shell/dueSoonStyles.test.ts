// Estilos del aviso «Tareas por vencer»: abajo a la derecha, fijo, por debajo de los diálogos, con
// movimiento reducido respetado y texto legible (--text) sobre el vidrio en los dos temas. La prueba
// lee las opacidades de `DueSoonToast.css` y calcula el peor caso, incluido un fondo extremo detrás
// (blanco o negro) porque el vidrio deja pasar algo de lo que haya debajo.

import { describe, expect, it } from 'vitest'

import { THEMES, blend, contrast, cssDeclarations, percent, readCss, tokenColor } from '../test/colors.ts'

const css = readCss('shell', 'DueSoonToast.css')
const baseCss = readCss('styles', 'base.css')

const live = cssDeclarations(css, '.due-soon-live')
const toast = cssDeclarations(css, '.due-soon')
const glass = percent(toast['--due-soon-glass'])
const tagTint = percent(toast['--due-soon-tag-tint'])
const hatch = percent(toast['--due-soon-hatch'])

describe('aviso de tareas por vencer: estilos', () => {
  it('va fijo abajo a la derecha, por debajo de los diálogos y sin tapar clics fuera de él', () => {
    expect(live.position).toBe('fixed')
    expect(live.right).toBeTruthy()
    expect(live.bottom).toBeTruthy()
    const backdrop = Number(cssDeclarations(baseCss, '.backdrop')['z-index'])
    expect(Number(live['z-index'])).toBeLessThan(backdrop)
    expect(Number(live['z-index'])).toBeGreaterThan(2) // por encima del panel de detalle (z-index 2)
    expect(live['pointer-events']).toBe('none')
    expect(toast['pointer-events']).toBe('auto')
  })

  it('con un panel de detalle abierto se corre a su izquierda usando el ancho compartido (sin literales)', () => {
    const panelCss = readCss('tasks', 'TaskDetailPanel.css')
    const shellCss = readCss('shell', 'AppShell.css')
    // El ancho se define una sola vez (AppShell.css) y los dos CSS lo usan.
    expect(shellCss).toMatch(/:root\s*\{\s*--task-panel-width: 340px/)
    expect(shellCss).toMatch(/min-width: 1440px\)\s*\{\s*:root\s*\{\s*--task-panel-width: 420px/)
    expect(cssDeclarations(panelCss, '.task-panel').width).toBe('var(--task-panel-width)')
    expect(cssDeclarations(css, '.due-soon-live:has(.due-soon--beside-panel)').right).toContain('var(--task-panel-width)')
    expect(css).not.toMatch(/\b(340|420)px/)
    expect(panelCss).not.toMatch(/\b(340|420)px/)
  })

  it('con el panel abierto no ocupa más del 60 % del área libre (1024 px: ventana menos barra y panel)', () => {
    const ancho = cssDeclarations(css, '.due-soon-live:has(.due-soon--beside-panel)').width
    expect(ancho).toBe('min(380px, calc((100vw - var(--sidebar-width) - var(--task-panel-width)) * 0.6))')
    for (const [ventana, panel] of [[1024, 340], [1280, 340], [1440, 420]]) {
      const libre = ventana - 248 - panel
      const usado = Math.min(380, libre * 0.6)
      expect(usado, `${ventana} px`).toBeLessThanOrEqual(libre * 0.6)
      expect(usado, `${ventana} px`).toBeGreaterThanOrEqual(250)
    }
  })

  it('vidrio con respaldo opaco y entrada con deslizamiento corto desactivada con movimiento reducido', () => {
    expect(toast.background).toBe('var(--surface-raised)')
    expect(css).toMatch(/backdrop-filter:\s*blur\(16px\) saturate\(160%\)/)
    expect(css).toMatch(/@keyframes due-soon-in[\s\S]*translateY\(12px\)/)
    expect(css).toMatch(/prefers-reduced-motion: reduce\)\s*\{\s*\.due-soon\s*\{\s*animation: none/)
  })

  it('el texto va en --text y el foco es visible', () => {
    expect(toast.color).toBe('var(--text)')
    expect(css).toMatch(/\.due-soon-close:focus-visible,\s*\.due-soon-gantt:focus-visible\s*\{\s*outline: 2px solid var\(--focus\)/)
  })

  it('no usa colores sueltos (solo tokens)', () => {
    expect(css).not.toMatch(/#[0-9a-f]{3,6}\b/i)
    expect(css).not.toMatch(/\brgba?\(/)
  })
})

describe.each(THEMES)('aviso de tareas por vencer: contraste AA en el tema %s', (theme) => {
  const c = (name: string) => tokenColor(theme, name)
  const text = c('text')
  // Lo que puede haber detrás del vidrio: lo peor es el extremo opuesto al texto.
  const detras = ['#ffffff', '#000000', c('bg'), c('surface')]

  /** Fondo del aviso sobre `detras`: la capa más clara del degradado (--surface-raised o --surface). */
  function vidrio(base: string, fondo: string): string {
    return blend(c(base), fondo, glass / 100)
  }

  it('--text sobre el vidrio, con cualquier fondo detrás', () => {
    for (const fondo of detras) {
      for (const capa of ['surface-raised', 'surface']) {
        expect(contrast(text, vidrio(capa, fondo)), `${capa} sobre ${fondo}`).toBeGreaterThanOrEqual(4.5)
      }
    }
  })

  it('--text sobre el respaldo opaco (sin backdrop-filter)', () => {
    expect(contrast(text, c('surface-raised'))).toBeGreaterThanOrEqual(4.5)
  })

  it('--text sobre la etiqueta de plazo normal y la de atraso con su rayado', () => {
    for (const fondo of detras) {
      for (const capa of ['surface-raised', 'surface']) {
        const base = vidrio(capa, fondo)
        const normal = blend(c('warning'), base, tagTint / 100)
        expect(contrast(text, normal), `plazo normal, ${capa} sobre ${fondo}`).toBeGreaterThanOrEqual(4.5)
        const atraso = blend(c('overdue'), base, tagTint / 100)
        const rayado = blend(c('overdue'), atraso, hatch / 100)
        expect(contrast(text, atraso), `atraso, ${capa} sobre ${fondo}`).toBeGreaterThanOrEqual(4.5)
        expect(contrast(text, rayado), `atraso rayado, ${capa} sobre ${fondo}`).toBeGreaterThanOrEqual(4.5)
      }
    }
  })
})
