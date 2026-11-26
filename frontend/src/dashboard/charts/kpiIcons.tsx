// Iconos SVG propios de las tarjetas de cifras (decorativos: el botón ya tiene su nombre).

import type { ReactElement } from 'react'

export type KpiIconName = 'delivered' | 'in-progress' | 'testing' | 'paused' | 'overdue' | 'total'

const PATHS: Record<KpiIconName, ReactElement> = {
  // Círculo con visto
  delivered: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M8 12.5l2.8 2.8L16.2 9.5" />
    </>
  ),
  // Corchetes de código
  'in-progress': (
    <>
      <path d="M9 7l-5 5 5 5" />
      <path d="M15 7l5 5-5 5" />
      <path d="M13.5 5l-3 14" />
    </>
  ),
  // Matraz
  testing: (
    <>
      <path d="M9.5 3h5" />
      <path d="M10.5 3v6L5 18.2A1.8 1.8 0 0 0 6.6 21h10.8a1.8 1.8 0 0 0 1.6-2.8L13.5 9V3" />
      <path d="M7.8 15h8.4" />
    </>
  ),
  // Pausa
  paused: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M10 9v6" />
      <path d="M14 9v6" />
    </>
  ),
  // Reloj de alarma
  overdue: (
    <>
      <circle cx="12" cy="13" r="7.5" />
      <path d="M12 9v4l2.5 1.5" />
      <path d="M4.5 5.5l2.5-2" />
      <path d="M19.5 5.5l-2.5-2" />
    </>
  ),
  // Capas apiladas
  total: (
    <>
      <path d="M12 3l9 4.5-9 4.5-9-4.5z" />
      <path d="M3 12l9 4.5 9-4.5" />
      <path d="M3 16.5l9 4.5 9-4.5" />
    </>
  ),
}

export default function KpiIcon({ name }: { name: KpiIconName }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="22"
      height="22"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      className="dash-kpi-icon-svg"
    >
      {PATHS[name]}
    </svg>
  )
}
