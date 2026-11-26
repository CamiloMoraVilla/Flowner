// Mensajes de error para mostrar en pantalla. El servidor ya responde en español: se muestra tal cual.

import { ApiError } from '../api/client.ts'

export const GENERIC_ERROR = 'Ocurrió un error inesperado. Inténtalo de nuevo.'

/** Texto de un error cualquiera: el mensaje de la API o uno genérico si no vino de ella. */
export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : GENERIC_ERROR
}
