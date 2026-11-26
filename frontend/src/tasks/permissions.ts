// Qué botones ve cada persona sobre una tarea. Es solo comodidad de pantalla: quien decide es el
// servidor (responde 403 si no corresponde).

import type { TaskOut, UserOut } from '../types.ts'

type TaskLike = Pick<TaskOut, 'assignee' | 'status'>

/** El líder edita cualquier tarea; un desarrollador solo las suyas. */
export function canEditTask(user: UserOut, task: Pick<TaskOut, 'assignee'>): boolean {
  return user.is_admin || task.assignee.id === user.id
}

export interface TaskActions {
  edit: boolean
  pause: boolean
  resume: boolean
  /** Solo el responsable (ni siquiera el líder) pasa la tarea a pruebas. */
  sendToTesting: boolean
}

/** Acciones que se ofrecen según el rol y el estado de la tarea. */
export function taskActions(user: UserOut, task: TaskLike): TaskActions {
  const allowed = canEditTask(user, task)
  return {
    edit: allowed && task.status !== 'closed',
    pause: allowed && task.status === 'in_progress',
    resume: allowed && task.status === 'paused',
    sendToTesting: task.assignee.id === user.id && task.status === 'in_progress',
  }
}

/** Solo el responsable registra el resultado de una prueba (el servidor es quien decide). */
export function canRegisterTestResult(user: UserOut, task: Pick<TaskOut, 'assignee'>): boolean {
  return task.assignee.id === user.id
}
