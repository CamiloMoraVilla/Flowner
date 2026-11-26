// Ayudas de las pruebas de contraste de las tarjetas de vidrio y del aviso: leen `styles/tokens.css`
// (los dos temas) y los CSS de cada componente, y calculan el contraste WCAG con el color compuesto.

import { readFileSync } from 'node:fs'
import { join } from 'node:path'

export const THEMES = ['dark', 'light'] as const
export type Theme = (typeof THEMES)[number]

/** Superficies sobre las que puede quedar una tarjeta o el aviso. */
export const SURFACES = ['bg', 'surface', 'surface-raised', 'surface-sunken'] as const

export function readCss(...parts: string[]): string {
  return readFileSync(join(process.cwd(), 'src', ...parts), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
}

interface Rule {
  selector: string
  declarations: Record<string, string>
}

function parseRules(css: string): Rule[] {
  const rules: Rule[] = []
  for (const match of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const declarations: Record<string, string> = {}
    for (const declaration of match[2].split(';')) {
      const colon = declaration.indexOf(':')
      if (colon < 0) continue
      declarations[declaration.slice(0, colon).trim()] = declaration.slice(colon + 1).trim()
    }
    rules.push({ selector: match[1].trim(), declarations })
  }
  return rules
}

const tokenRules = parseRules(readCss('styles', 'tokens.css'))

function themeTokens(theme: Theme): Record<string, string> {
  const tokens: Record<string, string> = {}
  for (const rule of tokenRules) {
    if (rule.selector.includes(`data-theme='${theme}'`)) Object.assign(tokens, rule.declarations)
  }
  return tokens
}

/** Color hexadecimal de un token (`--text`, `--status-delivered`…) en un tema. */
export function tokenColor(theme: Theme, name: string): string {
  const tokens = themeTokens(theme)
  let value = tokens[`--${name.replace(/^--/, '')}`]
  for (let hops = 0; value !== undefined && hops < 5; hops += 1) {
    const reference = value.match(/^var\(--([\w-]+)\)$/)
    if (!reference) break
    value = tokens[`--${reference[1]}`]
  }
  if (value === undefined || !/^#[0-9a-f]{6}$/i.test(value)) {
    throw new Error(`--${name} (${theme}) debe ser un color hexadecimal de 6 dígitos, no «${value}»`)
  }
  return value
}

/** Declaraciones de la primera regla cuyo selector es exactamente `selector` (en un CSS ya sin comentarios). */
export function cssDeclarations(css: string, selector: string): Record<string, string> {
  const rule = parseRules(css).find((candidate) => candidate.selector === selector)
  if (!rule) throw new Error(`No hay una regla ${selector}`)
  return rule.declarations
}

/** Todas las clases `.prefijo--algo` con una regla propia. */
export function modifierSelectors(css: string, prefix: string): string[] {
  return parseRules(css)
    .map((rule) => rule.selector)
    .filter((selector) => selector.startsWith(`${prefix}--`) && !selector.includes(' '))
}

/** Nombre del token de una declaración `var(--token, #respaldo)`. */
export function tokenOfVar(value: string): string {
  const match = value.match(/^var\(--([\w-]+)/)
  if (!match) throw new Error(`«${value}» no es un var(--token)`)
  return match[1]
}

/** Porcentaje de una declaración como `34%`. */
export function percent(value: string): number {
  const match = value.match(/^(\d+(?:\.\d+)?)%$/)
  if (!match) throw new Error(`«${value}» no es un porcentaje`)
  return Number(match[1])
}

function rgb(hex: string): [number, number, number] {
  const digits = hex.replace('#', '')
  return [0, 2, 4].map((i) => parseInt(digits.slice(i, i + 2), 16)) as [number, number, number]
}

function luminance(hex: string): number {
  const [r, g, b] = rgb(hex).map((v) => {
    const c = v / 255
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

export function contrast(a: string, b: string): number {
  const [x, y] = [luminance(a), luminance(b)]
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05)
}

/** `foreground` con opacidad `alpha` (0 a 1) sobre `background`: lo que hace `color-mix(…, transparent)`. */
export function blend(foreground: string, background: string, alpha: number): string {
  const f = rgb(foreground)
  const b = rgb(background)
  return (
    '#' +
    f
      .map((v, i) => Math.round(v * alpha + b[i] * (1 - alpha)))
      .map((v) => v.toString(16).padStart(2, '0'))
      .join('')
  )
}
