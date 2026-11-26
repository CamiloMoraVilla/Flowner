// Formato de números del dashboard: es-CO, siempre con cifras tabulares en el CSS.
// Aquí solo se les da formato a números que ya trae el backend; no se calcula nada.

const entero = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 0 })
const decimal = new Intl.NumberFormat('es-CO', { minimumFractionDigits: 1, maximumFractionDigits: 1 })

/** «1.234» */
export function formatInt(n: number): string {
  return entero.format(n)
}

/** «3,5» (un decimal) */
export function formatDecimal(n: number): string {
  return decimal.format(n)
}

/** «86,7 %» */
export function formatPct(n: number): string {
  return `${decimal.format(n)} %`
}

/** Número con un decimal o «—» si el backend no tiene datos (`null`). */
export function formatDecimalOrDash(n: number | null): string {
  return n === null ? '—' : decimal.format(n)
}

/** Pluraliza con el número formateado: `plural(3, 'tarea', 'tareas')` → «3 tareas». */
export function plural(n: number, singular: string, pluralForm: string): string {
  return `${formatInt(n)} ${n === 1 ? singular : pluralForm}`
}

/**
 * Escala «bonita» del eje vertical para conteos enteros: devuelve las marcas de 0 al tope.
 * Es solo ajuste de ejes (ver contrato): no calcula fechas ni cifras de negocio.
 */
export function niceScale(max: number, target = 4): { top: number; ticks: number[] } {
  if (!Number.isFinite(max) || max <= 0) return { top: target, ticks: Array.from({ length: target + 1 }, (_, i) => i) }
  const raw = max / target
  const magnitude = 10 ** Math.floor(Math.log10(raw))
  const normalized = raw / magnitude
  const factor = normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10
  const step = Math.max(1, factor * magnitude)
  const top = Math.ceil(max / step) * step
  const ticks: number[] = []
  for (let value = 0; value <= top; value += step) ticks.push(value)
  return { top, ticks }
}
