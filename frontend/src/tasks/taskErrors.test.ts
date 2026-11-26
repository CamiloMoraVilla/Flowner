import { describe, expect, it } from 'vitest'

import { ApiError } from '../api/client.ts'
import { GENERIC_ERROR } from '../shell/errors.ts'
import { describeTaskError } from './taskErrors.ts'

describe('describeTaskError', () => {
  it('el 409 del límite conserva el detalle y el día en conflicto', () => {
    const vista = describeTaskError(
      new ApiError(409, {
        detail: 'Ana ya tiene 3 tareas activas el miércoles 18 de noviembre de 2026.',
        conflict_day: '2026-11-18',
      }),
    )
    expect(vista.general).toBe('Ana ya tiene 3 tareas activas el miércoles 18 de noviembre de 2026.')
    expect(vista.conflictDay).toBe('2026-11-18')
  })

  it('si el detalle no nombra el día, se agrega con formato largo', () => {
    const vista = describeTaskError(
      new ApiError(409, { detail: 'Ana ya tiene 3 tareas activas.', conflict_day: '2026-11-18' }),
    )
    expect(vista.general).toBe(
      'Ana ya tiene 3 tareas activas. Día en conflicto: miércoles 18 de noviembre de 2026.',
    )
  })

  it('el 422 reparte los mensajes por campo y deja el resto arriba', () => {
    const vista = describeTaskError(
      new ApiError(422, {
        detail: 'Título: Es demasiado corto.',
        errors: [
          { field: 'title', message: 'Título: Es demasiado corto.' },
          {
            field: 'start_date',
            message: 'Fecha de inicio: Fecha no válida; usa el formato AAAA-MM-DD.',
          },
          {
            field: 'body',
            message: 'Una tarea necesita una categoría de 1 a 4 y no lleva días de Fix.',
          },
        ],
      }),
    )
    expect(vista.fields.title).toBe('Título: Es demasiado corto.')
    expect(vista.fields.start_date).toContain('Fecha no válida')
    expect(vista.general).toBe('Una tarea necesita una categoría de 1 a 4 y no lleva días de Fix.')
  })

  it('403, 404 y otros muestran el detalle', () => {
    expect(describeTaskError(new ApiError(403, { detail: 'No tienes permiso.' })).general).toBe(
      'No tienes permiso.',
    )
    expect(describeTaskError(new ApiError(404, { detail: 'Tarea no encontrada.' })).general).toBe(
      'Tarea no encontrada.',
    )
  })

  it('un error que no viene de la API es genérico', () => {
    expect(describeTaskError(new Error('x')).general).toBe(GENERIC_ERROR)
  })
})
