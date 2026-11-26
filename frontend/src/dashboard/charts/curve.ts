// Curva suave de las gráficas de línea: spline cúbica monótona (Fritsch–Carlson). Pasa por todos
// los puntos y nunca se sale del rango de dos puntos consecutivos, así que una serie de conteos
// no «rebota» por debajo de cero ni inventa picos que no están en los datos.

export type Point = readonly [number, number]

function fmt(n: number): string {
  return String(Math.round(n * 100) / 100)
}

/** Tangentes (dy/dx) de cada punto, limitadas para que la curva sea monótona entre puntos. */
function tangents(points: readonly Point[]): number[] {
  const n = points.length
  const secant: number[] = []
  for (let i = 0; i < n - 1; i += 1) {
    const dx = points[i + 1][0] - points[i][0]
    secant.push(dx === 0 ? 0 : (points[i + 1][1] - points[i][1]) / dx)
  }
  const m: number[] = new Array<number>(n)
  m[0] = secant[0]
  m[n - 1] = secant[n - 2]
  for (let i = 1; i < n - 1; i += 1) {
    m[i] = secant[i - 1] * secant[i] <= 0 ? 0 : (secant[i - 1] + secant[i]) / 2
  }
  for (let i = 0; i < n - 1; i += 1) {
    if (secant[i] === 0) {
      m[i] = 0
      m[i + 1] = 0
      continue
    }
    const a = m[i] / secant[i]
    const b = m[i + 1] / secant[i]
    const sum = a * a + b * b
    if (sum > 9) {
      const tau = 3 / Math.sqrt(sum)
      m[i] = tau * a * secant[i]
      m[i + 1] = tau * b * secant[i]
    }
  }
  return m
}

/** Trazo SVG (`d`) de la curva que pasa por los puntos, de izquierda a derecha. */
export function monotonePath(points: readonly Point[]): string {
  const n = points.length
  if (n === 0) return ''
  if (n === 1) return `M${fmt(points[0][0])},${fmt(points[0][1])}`
  const m = tangents(points)
  let d = `M${fmt(points[0][0])},${fmt(points[0][1])}`
  for (let i = 0; i < n - 1; i += 1) {
    const [x0, y0] = points[i]
    const [x1, y1] = points[i + 1]
    const h = (x1 - x0) / 3
    d += ` C${fmt(x0 + h)},${fmt(y0 + m[i] * h)} ${fmt(x1 - h)},${fmt(y1 - m[i + 1] * h)} ${fmt(x1)},${fmt(y1)}`
  }
  return d
}

/** Trazo del área entre la curva y la línea base `baseline` (para el degradado bajo la serie). */
export function monotoneArea(points: readonly Point[], baseline: number): string {
  if (points.length < 2) return ''
  const first = points[0]
  const last = points[points.length - 1]
  return `${monotonePath(points)} L${fmt(last[0])},${fmt(baseline)} L${fmt(first[0])},${fmt(baseline)} Z`
}
