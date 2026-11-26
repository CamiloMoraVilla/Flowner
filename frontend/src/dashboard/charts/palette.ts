// Colores de las gráficas: solo tokens de diseño. `.dash` (dashboard.css) define las variables
// `--dash-*` con el token real y un valor de respaldo, para que las gráficas se vean aunque falte alguno.

export const CHART_COLORS = [
  'var(--dash-c1)',
  'var(--dash-c2)',
  'var(--dash-c3)',
  'var(--dash-c4)',
  'var(--dash-c5)',
  'var(--dash-c6)',
] as const

export const STATUS_COLORS = {
  scheduled: 'var(--dash-scheduled)',
  in_progress: 'var(--dash-in-progress)',
  paused: 'var(--dash-paused)',
  testing: 'var(--dash-testing)',
  delivered: 'var(--dash-delivered)',
  cancelled: 'var(--dash-cancelled)',
} as const
