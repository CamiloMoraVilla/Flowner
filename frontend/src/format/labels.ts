// Etiquetas en español de estados, prioridades y tipos de tarea.

import type { ClosedOutcome, TaskPriority, TaskStatus, TaskType } from '../types.ts'

export const STATUS_LABEL: Record<TaskStatus, string> = {
  scheduled: 'Programada',
  in_progress: 'En desarrollo',
  paused: 'Pausada',
  testing: 'En pruebas',
  closed: 'Cerrada',
}

/** Clase de la insignia de cada estado (colores de la paleta única de estados, `--status-*`). */
export const STATUS_BADGE_CLASS: Record<TaskStatus, string> = {
  scheduled: 'badge badge--scheduled',
  in_progress: 'badge badge--in-progress',
  paused: 'badge badge--paused',
  testing: 'badge badge--testing',
  // Una tarea cerrada lleva además su insignia de resultado (Entregada o Cancelada)
  closed: 'badge',
}

export const PRIORITY_LABEL: Record<TaskPriority, string> = {
  low: 'Baja',
  medium: 'Media',
  high: 'Alta',
}

export const TYPE_LABEL: Record<TaskType, string> = {
  bot: 'Bot',
  migration: 'Migración',
  fix: 'Fix',
}

/** Resultado de una tarea Cerrada (la cancelada nunca cuenta como entregada). */
export const OUTCOME_LABEL: Record<ClosedOutcome, string> = {
  delivered: 'Entregada',
  cancelled: 'Cancelada',
}

/** «1 día hábil», «3 días hábiles». */
export function businessDays(n: number): string {
  return n === 1 ? '1 día hábil' : `${n} días hábiles`
}

/**
 * Plazo de una tarea del aviso «Tareas por vencer», a partir de lo que manda el backend (no calcula
 * fechas): «Vence hoy», «Vence en 1 día hábil», «Vence en 2 días hábiles» (1 es el siguiente día hábil, no «mañana»), «Atrasada 3 días hábiles»; con 0 días de atraso solo «Atrasada».
 */
export function dueSoonLabel(item: {
  state: 'overdue' | 'due'
  business_days_left: number | null
  overdue_business_days: number | null
}): string {
  if (item.state === 'overdue') {
    // 0 = ya pasó su fecha de fin pero aún no hay días hábiles de atraso (fin de semana o festivo en medio).
    const days = item.overdue_business_days
    return days === null || days === 0 ? 'Atrasada' : `Atrasada ${businessDays(days)}`
  }
  if (item.business_days_left === 0) return 'Vence hoy'
  return item.business_days_left === null ? 'Vence pronto' : `Vence en ${businessDays(item.business_days_left)}`
}

interface Tipo {
  type: TaskType
  category: number | null
  fix_days: number | null
}

/** Etiqueta corta para la barra: «cat. 2» (Bot), «Mig. · cat. 2» o «Fix · 4 d». */
export function kindShort({ type, category, fix_days }: Tipo): string {
  if (type === 'fix') return `Fix · ${fix_days ?? '?'} d`
  const cat = `cat. ${category ?? '?'}`
  return type === 'migration' ? `Mig. · ${cat}` : cat
}

/** Etiqueta larga: «Bot · Categoría 2», «Migración · Categoría 2» o «Fix de 4 días hábiles». */
export function kindLong({ type, category, fix_days }: Tipo): string {
  if (type === 'fix') return `Fix de ${businessDays(fix_days ?? 0)}`
  return `${TYPE_LABEL[type]} · Categoría ${category ?? '?'}`
}
