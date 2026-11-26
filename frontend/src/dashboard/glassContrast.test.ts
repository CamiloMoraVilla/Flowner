// Tarjetas de vidrio de la primera fila del dashboard: ninguna de relleno sólido, cada una con el
// color de su estado, y el texto (`--text`) legible en los dos temas. La prueba lee las opacidades y
// el token de cada tarjeta de `dashboard.css` y calcula el peor caso: el color de estado a su máxima
// opacidad (arriba a la izquierda) compuesto sobre cada superficie posible. AA: 4.5:1.

import { describe, expect, it } from 'vitest'

import {
  SURFACES,
  THEMES,
  blend,
  contrast,
  cssDeclarations,
  modifierSelectors,
  percent,
  readCss,
  tokenColor,
  tokenOfVar,
} from '../test/colors.ts'

const css = readCss('dashboard', 'dashboard.css')
const base = cssDeclarations(css, '.dash-kpi')

/** Token de estado que debe usar cada tarjeta (una sola paleta en toda la app). */
const TONE_TOKEN: Record<string, string> = {
  success: 'status-delivered',
  'in-progress': 'status-in-progress',
  testing: 'status-testing',
  paused: 'status-paused',
  alert: 'overdue',
  primary: 'accent',
}

const start = percent(base['--kpi-tint-start'])
const end = percent(base['--kpi-tint-end'])
const iconTint = percent(base['--kpi-icon-tint'])
const borderTint = percent(base['--kpi-border-tint'])
const fallback = Number(/color-mix\(in srgb, var\(--kpi-tone\) (\d+)%, var\(--surface/.exec(base.background)?.[1])

const tones: [string, string][] = [
  ...Object.keys(TONE_TOKEN).map((tone): [string, string] => [
    tone,
    tokenOfVar(cssDeclarations(css, `.dash-kpi--${tone}`)['--kpi-tone']),
  ]),
  ['default', tokenOfVar(base['--kpi-tone'])],
]

describe('tarjetas de vidrio: definición', () => {
  it('cada tarjeta usa el token de su estado', () => {
    for (const [tone, token] of Object.entries(TONE_TOKEN)) {
      expect(tokenOfVar(cssDeclarations(css, `.dash-kpi--${tone}`)['--kpi-tone']), tone).toBe(token)
    }
    // «Pausados» sigue gris y «En pruebas» violeta: el gris no es el violeta.
    expect(TONE_TOKEN.paused).not.toBe(TONE_TOKEN.testing)
  })

  it('no hay otras variantes de color sin probar', () => {
    const variantes = modifierSelectors(css, '.dash-kpi').map((selector) => selector.replace('.dash-kpi--', ''))
    expect(variantes.sort()).toEqual(Object.keys(TONE_TOKEN).sort())
  })

  it('degradado translúcido: cerca del 40 % arriba a la izquierda y más suave abajo a la derecha', () => {
    expect(start).toBeGreaterThanOrEqual(30)
    expect(start).toBeLessThanOrEqual(40)
    expect(end).toBeGreaterThan(0)
    expect(end).toBeLessThan(start)
    expect(fallback).toBeLessThanOrEqual(start)
  })

  it('ninguna tarjeta lleva relleno sólido', () => {
    const regla = css.slice(css.indexOf('.dash-kpi {'), css.indexOf('.dash-chip {'))
    expect(regla).not.toMatch(/background:\s*var\(--status/)
    expect(regla).not.toMatch(/background:\s*var\(--(accent|overdue|danger)\b/)
  })

  it('vidrio: desenfoque del fondo con saturación y respaldo sin backdrop-filter', () => {
    expect(css).toMatch(/backdrop-filter:\s*blur\(14px\) saturate\(160%\)/)
    expect(css).toMatch(/@supports \(backdrop-filter: blur\(1px\)\)/)
    expect(base['border']).toMatch(/color-mix\(in srgb, var\(--kpi-tone\) var\(--kpi-border-tint\), transparent\)/)
    expect(base['box-shadow']).toContain('var(--shadow-glass-inset')
  })

  it('la etiqueta, la cifra y el pie van en --text (no --text-muted)', () => {
    for (const selector of ['.dash-kpi-label', '.dash-kpi-value', '.dash-kpi-caption', '.dash-kpi-icon']) {
      expect(tokenOfVar(cssDeclarations(css, selector).color), selector).toBe('text')
    }
  })
})

describe.each(THEMES)('tarjetas de vidrio: contraste AA en el tema %s', (theme) => {
  const text = tokenColor(theme, 'text')

  it.each(tones)('%s (--%s): --text sobre el color al máximo de opacidad, sobre cada superficie', (tone, token) => {
    for (const surface of SURFACES) {
      const fondo = blend(tokenColor(theme, token), tokenColor(theme, surface), start / 100)
      expect(contrast(text, fondo), `${tone} sobre ${surface}`).toBeGreaterThanOrEqual(4.5)
    }
  })

  it.each(tones)('%s: el respaldo sin backdrop-filter también cumple', (tone, token) => {
    for (const surface of SURFACES) {
      const fondo = blend(tokenColor(theme, token), tokenColor(theme, surface), fallback / 100)
      expect(contrast(text, fondo), `${tone} sobre ${surface}`).toBeGreaterThanOrEqual(4.5)
    }
  })

  // El icono es un gráfico decorativo (el botón ya tiene su nombre): 3:1 (WCAG 1.4.11) en el peor caso,
  // que apila la ficha entera sobre el tinte máximo aunque en la esquina el degradado ya va más suave.
  it.each(tones)('%s: el icono sobre su ficha translúcida (encima del vidrio) se lee', (tone, token) => {
    for (const surface of SURFACES) {
      const vidrio = blend(tokenColor(theme, token), tokenColor(theme, surface), start / 100)
      const ficha = blend(tokenColor(theme, token), vidrio, iconTint / 100)
      expect(contrast(text, ficha), `${tone} sobre ${surface}`).toBeGreaterThanOrEqual(3)
    }
  })

  it.each(tones)('%s: el borde del color de estado se distingue de la superficie', (tone, token) => {
    // Es un adorno (la tarjeta se lee por su texto): solo se exige que no desaparezca.
    const borde = blend(tokenColor(theme, token), tokenColor(theme, 'surface'), borderTint / 100)
    expect(contrast(borde, tokenColor(theme, 'surface')), tone).toBeGreaterThan(1.2)
  })
})

describe('tarjetas de vidrio: etiqueta de la primera fila', () => {
  it('la etiqueta no se parte en dos líneas y la rejilla de 6 columnas deja sitio al texto y al icono', () => {
    const etiqueta = cssDeclarations(css, '.dash-kpi-label')
    expect(etiqueta['white-space']).toBe('nowrap')
    expect(etiqueta['text-overflow']).toBe('ellipsis')
    const reserva = Number.parseInt(etiqueta['padding-right'], 10) // hueco del icono (36 px + margen)
    expect(reserva).toBeGreaterThanOrEqual(40)
    const corte = Number(/@container \(min-width: (\d+)px\)\s*\{\s*\.dash-kpi-row\s*\{\s*grid-template-columns: repeat\(6/.exec(css)?.[1])
    expect(corte).toBeGreaterThanOrEqual(1200)
    // Ancho útil de la etiqueta en el corte: tarjeta (contenedor menos 5 huecos de 16 px, entre 6)
    // menos 2 × 16 px de relleno menos la reserva del icono. «En desarrollo» ronda los 95 px a 13 px.
    const util = (corte - 5 * 16) / 6 - 32 - reserva
    expect(util).toBeGreaterThanOrEqual(100)
  })
})
