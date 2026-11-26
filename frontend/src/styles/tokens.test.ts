// Contraste de los dos temas. La prueba lee styles/tokens.css, resuelve cada par texto/fondo,
// borde/superficie y marca de gráfica, y exige AA (4.5:1 en texto, 3:1 en bordes de controles y
// marcas gráficas). Si se cambia un color, esta prueba dice si el tema sigue cumpliendo.

import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

const THEMES = ['dark', 'light'] as const
type Theme = (typeof THEMES)[number]

const source = readFileSync(join(process.cwd(), 'src', 'styles', 'tokens.css'), 'utf8').replace(
  /\/\*[\s\S]*?\*\//g,
  '',
)

interface Rule {
  selector: string
  declarations: Record<string, string>
}

function parseRules(css: string): Rule[] {
  const rules: Rule[] = []
  for (const match of css.matchAll(/([^{}]+)\{([^}]*)\}/g)) {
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

const rules = parseRules(source)

function themeTokens(theme: Theme): Record<string, string> {
  const tokens: Record<string, string> = {}
  for (const rule of rules) {
    if (rule.selector.includes(`data-theme='${theme}'`)) Object.assign(tokens, rule.declarations)
  }
  return tokens
}

const sharedTokens = Object.assign(
  {},
  ...rules.filter((rule) => rule.selector === ':root').map((rule) => rule.declarations),
) as Record<string, string>

/** Devuelve el color hexadecimal de un token del tema, siguiendo var(--otro) si hace falta. */
function color(theme: Theme, name: string): string {
  const tokens = themeTokens(theme)
  let value = tokens[`--${name}`]
  for (let hops = 0; value !== undefined && hops < 5; hops += 1) {
    const reference = value.match(/^var\(--([\w-]+)\)$/)
    if (!reference) break
    value = tokens[`--${reference[1]}`]
  }
  if (value === undefined) throw new Error(`Falta --${name} en el tema ${theme}`)
  if (!/^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(value)) {
    throw new Error(`--${name} (${theme}) debe ser un color hexadecimal, no «${value}»`)
  }
  return value
}

function rgb(hex: string): [number, number, number] {
  let digits = hex.replace('#', '')
  if (digits.length === 3) digits = [...digits].map((c) => c + c).join('')
  return [0, 2, 4].map((i) => parseInt(digits.slice(i, i + 2), 16)) as [number, number, number]
}

function luminance(hex: string): number {
  const [r, g, b] = rgb(hex).map((v) => {
    const c = v / 255
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrast(a: string, b: string): number {
  const [x, y] = [luminance(a), luminance(b)]
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05)
}

/** Color de `foreground` con opacidad `alpha` sobre `background` (como color-mix al `alpha`%). */
function blend(foreground: string, background: string, alpha: number): string {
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

/** Opacidad del fondo tenue de las insignias de estado (la misma que usa base.css). */
const BADGE_TINT = 0.12

const SURFACES = ['bg', 'surface', 'surface-raised', 'surface-sunken'] as const
const STATUSES = [
  'status-scheduled',
  'status-in-progress',
  'status-paused',
  'status-testing',
  'status-delivered',
  'status-cancelled',
] as const
const CHARTS = ['chart-1', 'chart-2', 'chart-3', 'chart-4', 'chart-5', 'chart-6'] as const

const REQUIRED_COLORS = [
  'bg', 'bg-sidebar', 'surface', 'surface-raised', 'surface-sunken', 'text', 'text-muted',
  'border', 'border-strong', 'grid', 'today', 'pause', 'overdue', 'accent',
  'accent-contrast', 'accent-text', 'accent-soft', 'accent-2', 'info', 'warning', 'danger',
  'danger-contrast', 'success', 'success-soft', 'warning-soft', 'danger-soft', 'focus',
  ...CHARTS, 'chart-grid', 'chart-axis', ...STATUSES,
]

const REQUIRED_SHARED = [
  'radius', 'radius-sm', 'radius-lg', 'radius-pill', 'space-1', 'space-2', 'space-3', 'space-4',
  'space-5', 'space-6', 'sidebar-width', 'sidebar-width-collapsed', 'topbar-height', 'font',
  'font-size', 'font-size-sm',
]

describe('tokens: vocabulario', () => {
  it('lo compartido (forma, ritmo, tipografía) está definido una sola vez', () => {
    for (const name of REQUIRED_SHARED) expect(sharedTokens[`--${name}`], name).toBeTruthy()
    expect(sharedTokens['--sidebar-width']).toBe('248px')
    expect(sharedTokens['--sidebar-width-collapsed']).toBe('76px')
  })

  it('el texto secundario no baja de 13 px', () => {
    expect(parseInt(sharedTokens['--font-size-sm'], 10)).toBeGreaterThanOrEqual(13)
  })

  it('el tema oscuro es el de omisión (aplica también sin atributo) y cada tema declara su color-scheme', () => {
    const oscuro = rules.find((rule) => rule.selector.includes("data-theme='dark'"))
    expect(oscuro?.selector).toMatch(/(^|,)\s*:root\s*(,|$)/)
    expect(oscuro?.declarations['color-scheme']).toBe('dark')
    const claro = rules.find((rule) => rule.selector.includes("data-theme='light'"))
    expect(claro?.declarations['color-scheme']).toBe('light')
  })

  it.each(THEMES)('el tema %s define todos los colores del vocabulario', (theme) => {
    for (const name of REQUIRED_COLORS) expect(() => color(theme, name), name).not.toThrow()
  })

  it('los dos temas definen exactamente los mismos tokens', () => {
    const dark = Object.keys(themeTokens('dark')).sort()
    const light = Object.keys(themeTokens('light')).sort()
    expect(light).toEqual(dark)
  })

  it('ninguna regla de color usa formatos que esta prueba no entiende', () => {
    for (const theme of THEMES) {
      for (const [name, value] of Object.entries(themeTokens(theme))) {
        if (name === 'color-scheme' || name.startsWith('--shadow') || name === '--bar-fill-opacity') continue
        expect(value, `${theme} ${name}`).toMatch(/^#[0-9a-f]{3,6}$/i)
      }
    }
  })
})

describe.each(THEMES)('contraste AA del tema %s', (theme) => {
  const c = (name: string) => color(theme, name)

  describe('texto (4.5:1)', () => {
    const pairs: [string, string][] = []
    for (const surface of [...SURFACES, 'bg-sidebar', 'grid']) {
      pairs.push(['text', surface], ['text-muted', surface])
    }
    for (const surface of [...SURFACES, 'bg-sidebar']) {
      pairs.push(['accent-text', surface])
    }
    pairs.push(['text', 'accent-soft'], ['text-muted', 'accent-soft'], ['accent-text', 'accent-soft'])
    for (const soft of ['success-soft', 'warning-soft', 'danger-soft']) pairs.push(['text', soft], ['text-muted', soft])
    pairs.push(['accent-contrast', 'accent'], ['danger-contrast', 'danger'])
    pairs.push(['success', 'success-soft'], ['warning', 'warning-soft'], ['danger', 'danger-soft'])
    for (const name of ['danger', 'success', 'warning', 'info', 'accent-2', 'overdue', 'pause', 'today', 'chart-axis']) {
      for (const surface of ['bg', 'surface', 'surface-raised', 'surface-sunken']) pairs.push([name, surface])
    }
    // Número del día de hoy: texto de la superficie sobre el punto de «hoy» del Gantt
    pairs.push(['surface', 'today'])
    for (const name of STATUSES) {
      for (const surface of ['surface', 'surface-raised', 'surface-sunken']) pairs.push([name, surface])
    }

    it.each(pairs)('%s sobre %s', (foreground, background) => {
      expect(contrast(c(foreground), c(background))).toBeGreaterThanOrEqual(4.5)
    })

    // Insignias de Cerradas: la fila seleccionada va sobre accent-soft, y «Migración» (accent-2) es una insignia
    it.each(['status-delivered', 'status-cancelled', 'accent-2', 'text-muted'])(
      '%s sobre su fondo tenue en la fila seleccionada (accent-soft)',
      (name) => {
        const fondo = blend(c(name), c('accent-soft'), BADGE_TINT)
        expect(contrast(c(name), fondo)).toBeGreaterThanOrEqual(4.5)
      },
    )

    it.each(['accent-2', 'overdue'])('%s (insignia «Migración» y «Atrasada») sobre su fondo tenue en las superficies', (name) => {
      for (const surface of ['surface', 'surface-raised']) {
        const fondo = blend(c(name), c(surface), BADGE_TINT)
        expect(contrast(c(name), fondo), `${name} sobre ${surface}`).toBeGreaterThanOrEqual(4.5)
      }
    })

    it.each(STATUSES)('%s sobre su propio fondo tenue (insignia)', (status) => {
      for (const surface of ['surface', 'surface-raised', 'surface-sunken']) {
        const fondo = blend(c(status), c(surface), BADGE_TINT)
        expect(contrast(c(status), fondo), `${status} sobre ${surface}`).toBeGreaterThanOrEqual(4.5)
      }
    })
  })

  describe('bordes y marcas (3:1)', () => {
    const pairs: [string, string][] = []
    for (const surface of [...SURFACES, 'bg-sidebar']) {
      pairs.push(['border-strong', surface], ['focus', surface])
    }
    for (const mark of ['accent', 'pause', 'overdue', 'today', 'success', 'danger', 'accent-2', 'info']) {
      for (const surface of ['surface', 'surface-raised']) pairs.push([mark, surface])
    }
    for (const mark of [...CHARTS, ...STATUSES]) {
      for (const surface of ['surface', 'surface-raised', 'surface-sunken']) pairs.push([mark, surface])
    }

    it.each(pairs)('%s sobre %s', (foreground, background) => {
      expect(contrast(c(foreground), c(background))).toBeGreaterThanOrEqual(3)
    })

    // Barras del Gantt: el trazo de cada estado (la barra va con relleno tenue) se lee sobre la
    // superficie del Gantt y sobre las columnas de sábado, domingo y festivo.
    it.each(['status-scheduled', 'status-in-progress', 'status-paused'])('la barra %s sobre la cuadrícula de días no hábiles', (status) => {
      expect(contrast(c(status), c('grid'))).toBeGreaterThanOrEqual(3)
    })

    it('la malla de las gráficas se distingue de la superficie sin competir con los datos', () => {
      const ratio = contrast(c('chart-grid'), c('surface'))
      expect(ratio).toBeGreaterThan(1.1)
      expect(ratio).toBeLessThan(3)
    })
  })

  describe('distinguibles entre sí', () => {
    function distance(a: string, b: string): number {
      const [x, y] = [rgb(a), rgb(b)]
      return Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2])
    }

    it('los seis colores categóricos de las gráficas', () => {
      for (let i = 0; i < CHARTS.length; i += 1) {
        for (let j = i + 1; j < CHARTS.length; j += 1) {
          expect(distance(c(CHARTS[i]), c(CHARTS[j])), `${CHARTS[i]} y ${CHARTS[j]}`).toBeGreaterThanOrEqual(60)
        }
      }
    })

    // Un color de estado nunca se reutiliza como serie categórica (ni se le parece): «verde» en
    // el anillo por cliente no puede significar lo mismo que «verde = Entregada» en la tarjeta vecina.
    it('los colores categóricos no coinciden con los de estado', () => {
      for (const chart of CHARTS) {
        for (const status of STATUSES) {
          expect(distance(c(chart), c(status)), `${chart} y ${status}`).toBeGreaterThanOrEqual(40)
        }
      }
    })

    // El estado «Pausada» es un gris: no se confunde con el texto atenuado ni con los bordes.
    it('«Pausada» (gris) se distingue del texto atenuado y de los bordes', () => {
      expect(distance(c('status-paused'), c('text-muted'))).toBeGreaterThanOrEqual(25)
      expect(distance(c('status-paused'), c('border'))).toBeGreaterThanOrEqual(60)
      expect(distance(c('status-paused'), c('border-strong'))).toBeGreaterThanOrEqual(25)
    })

    it('la paleta de estados del Gantt: Programada azul, En desarrollo amarillo, Pausada gris', () => {
      function hue([r, g, b]: [number, number, number]): number {
        const max = Math.max(r, g, b)
        const min = Math.min(r, g, b)
        const d = max - min
        if (d === 0) return 0
        let h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4
        h *= 60
        return h < 0 ? h + 360 : h
      }
      function saturation([r, g, b]: [number, number, number]): number {
        const max = Math.max(r, g, b)
        return max === 0 ? 0 : (max - Math.min(r, g, b)) / max
      }
      const programada = rgb(c('status-scheduled'))
      expect(hue(programada)).toBeGreaterThanOrEqual(200)
      expect(hue(programada)).toBeLessThanOrEqual(240)
      const desarrollo = rgb(c('status-in-progress'))
      expect(hue(desarrollo)).toBeGreaterThanOrEqual(35)
      expect(hue(desarrollo)).toBeLessThanOrEqual(55)
      expect(saturation(rgb(c('status-paused')))).toBeLessThan(0.25) // gris: casi sin saturación
    })

    it('los seis estados de la tarea', () => {
      for (let i = 0; i < STATUSES.length; i += 1) {
        for (let j = i + 1; j < STATUSES.length; j += 1) {
          expect(distance(c(STATUSES[i]), c(STATUSES[j])), `${STATUSES[i]} y ${STATUSES[j]}`).toBeGreaterThanOrEqual(40)
        }
      }
    })
  })
})
