// Reparto de los grupos del dashboard para las gráficas. Solo se suman números que ya trae el backend.

import type { DashboardGroup } from '../types.ts'
import type { DonutSlice } from './charts/DonutChart.tsx'
import { CHART_COLORS } from './charts/palette.ts'

const TOP_CLIENTS = 5

/** Los 5 clientes mayores y «Otros» (suma de los demás, con la suma de sus porcentajes). */
export function clientSlices(groups: DashboardGroup[]): DonutSlice[] {
  const top = groups.slice(0, TOP_CLIENTS)
  const slices: DonutSlice[] = top.map((group, index) => ({
    key: group.id,
    label: group.name,
    value: group.total,
    pct: group.share_pct,
    color: CHART_COLORS[index],
  }))
  const rest = groups.slice(TOP_CLIENTS)
  if (rest.length > 0) {
    slices.push({
      key: 'others',
      label: 'Otros',
      value: rest.reduce((acc, group) => acc + group.total, 0),
      pct: Math.round(rest.reduce((acc, group) => acc + group.share_pct, 0) * 10) / 10,
      color: CHART_COLORS[5],
    })
  }
  return slices
}
