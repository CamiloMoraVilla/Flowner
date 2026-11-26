import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { PreviewEndIn, PreviewEndOut } from '../types.ts'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return { ...actual, api: { previewEnd: vi.fn() } }
})

import { ApiError, api } from '../api/client.ts'
import { PREVIEW_DELAY_MS, toPreviewInput, useTaskPreview } from './useTaskPreview.ts'

const previewEnd = vi.mocked(api.previewEnd)

const A: PreviewEndIn = { type: 'bot', category: 2, start_date: '2026-11-17' }
const B: PreviewEndIn = { type: 'bot', category: 3, start_date: '2026-11-17' }

function respuesta(fin: string): PreviewEndOut {
  return { start_date: '2026-11-17', end_date: fin, development_days: 6, conflict_day: null }
}

function diferido<T>() {
  let resolve!: (valor: T) => void
  const promesa = new Promise<T>((res) => {
    resolve = res
  })
  return { promesa, resolve }
}

describe('toPreviewInput', () => {
  const base = {
    type: 'bot' as const,
    category: '2',
    fixDays: '',
    startDate: '2026-11-17',
    assigneeId: null,
  }

  it('arma los datos de una tarea', () => {
    expect(toPreviewInput(base)).toEqual({ type: 'bot', category: 2, start_date: '2026-11-17' })
  })

  it('incluye el responsable solo si se indicó', () => {
    expect(toPreviewInput({ ...base, assigneeId: 3 })).toEqual({
      type: 'bot',
      category: 2,
      start_date: '2026-11-17',
      assignee_id: 3,
    })
  })

  it('incluye task_id solo al editar', () => {
    expect(toPreviewInput({ ...base, taskId: 10 })).toEqual({
      type: 'bot',
      category: 2,
      start_date: '2026-11-17',
      task_id: 10,
    })
    expect(toPreviewInput({ ...base, taskId: null })).not.toHaveProperty('task_id')
  })

  it('una Migración se arma como un Bot: tipo y categoría, sin días', () => {
    expect(toPreviewInput({ ...base, type: 'migration' })).toEqual({
      type: 'migration',
      category: 2,
      start_date: '2026-11-17',
    })
    expect(toPreviewInput({ ...base, type: 'migration', category: '' })).toBeNull()
  })

  it('arma los datos de un Fix con sus días', () => {
    expect(toPreviewInput({ ...base, type: 'fix', category: '', fixDays: '4' })).toEqual({
      type: 'fix',
      fix_days: 4,
      start_date: '2026-11-17',
    })
  })

  it.each([
    ['sin fecha', { startDate: '' }],
    ['fecha a medias', { startDate: '2026-11' }],
    ['fecha fuera de rango', { startDate: '1999-12-31' }],
    ['fecha fuera de rango por arriba', { startDate: '2101-01-01' }],
    ['tarea sin categoría', { category: '' }],
    ['categoría 5', { category: '5' }],
    ['Fix sin días', { type: 'fix' as const, fixDays: '' }],
    ['Fix con 0 días', { type: 'fix' as const, fixDays: '0' }],
    ['Fix con días decimales', { type: 'fix' as const, fixDays: '2.5' }],
    ['Fix con demasiados días', { type: 'fix' as const, fixDays: '3651' }],
  ])('devuelve null: %s', (_nombre, cambio) => {
    expect(toPreviewInput({ ...base, ...cambio })).toBeNull()
  })
})

describe('useTaskPreview', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    previewEnd.mockReset()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('sin datos válidos no pide nada', async () => {
    const { result } = renderHook(() => useTaskPreview(null))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    expect(result.current).toEqual({ status: 'idle' })
    expect(previewEnd).not.toHaveBeenCalled()
  })

  it('espera 350 ms antes de pedir y luego muestra lo que devuelve el backend', async () => {
    previewEnd.mockResolvedValue(respuesta('2026-11-24'))
    const { result } = renderHook(() => useTaskPreview(A))
    expect(result.current).toEqual({ status: 'loading' })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(PREVIEW_DELAY_MS - 1)
    })
    expect(previewEnd).not.toHaveBeenCalled()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    expect(previewEnd).toHaveBeenCalledTimes(1)
    expect(previewEnd).toHaveBeenCalledWith(A)
    expect(result.current).toEqual({ status: 'ready', data: respuesta('2026-11-24') })
  })

  it('si los datos cambian antes del retraso, solo se pide la última versión', async () => {
    previewEnd.mockResolvedValue(respuesta('2026-12-01'))
    const { rerender } = renderHook(({ input }) => useTaskPreview(input), {
      initialProps: { input: A },
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200)
    })
    rerender({ input: B })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PREVIEW_DELAY_MS)
    })
    expect(previewEnd).toHaveBeenCalledTimes(1)
    expect(previewEnd).toHaveBeenCalledWith(B)
  })

  it('descarta la respuesta vieja que llega después de la nueva', async () => {
    const vieja = diferido<PreviewEndOut>()
    const nueva = diferido<PreviewEndOut>()
    previewEnd.mockReturnValueOnce(vieja.promesa).mockReturnValueOnce(nueva.promesa)

    const { result, rerender } = renderHook(({ input }) => useTaskPreview(input), {
      initialProps: { input: A },
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PREVIEW_DELAY_MS)
    })
    rerender({ input: B })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PREVIEW_DELAY_MS)
    })
    expect(previewEnd).toHaveBeenCalledTimes(2)

    await act(async () => {
      nueva.resolve(respuesta('2026-12-02'))
    })
    expect(result.current).toEqual({ status: 'ready', data: respuesta('2026-12-02') })

    await act(async () => {
      vieja.resolve(respuesta('2026-11-24'))
    })
    expect(result.current).toEqual({ status: 'ready', data: respuesta('2026-12-02') })
  })

  it('muestra el mensaje del servidor si la vista previa falla', async () => {
    previewEnd.mockRejectedValue(
      new ApiError(422, { detail: 'La fecha de inicio debe estar entre 2000-01-01 y 2100-12-31.' }),
    )
    const { result } = renderHook(() => useTaskPreview(A))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PREVIEW_DELAY_MS)
    })
    expect(result.current).toEqual({
      status: 'error',
      message: 'La fecha de inicio debe estar entre 2000-01-01 y 2100-12-31.',
    })
  })
})
