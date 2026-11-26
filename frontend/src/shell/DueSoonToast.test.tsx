// Aviso «Tareas por vencer»: aparece una vez por ingreso, se oculta solo a los 12 s (con pausa al
// poner el ratón o el foco encima), se cierra, resume «y N más», dice el plazo con texto y el líder
// ve el responsable. Los tiempos se prueban con reloj simulado.

import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Mock } from 'vitest'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return { ...actual, api: { dueSoon: vi.fn() } }
})

import { ApiError, api } from '../api/client.ts'
import { ANA, LEADER } from '../tasks/taskFixtures.ts'
import type { DueSoonResponse, UserOut } from '../types.ts'
import DueSoonToast, { DUE_SOON_HIDE_MS, DUE_SOON_MAX_ROWS } from './DueSoonToast.tsx'
import { DUE_SOON_SEEN_KEY } from './dueSoonSeen.ts'
import { makeDueSoon, makeDueSoonItem, makeManyDueSoon } from './dueSoonFixtures.ts'

const mocked = vi.mocked(api)

interface Handlers {
  onViewGantt: Mock<() => void>
  onRestoreFocus: Mock<() => void>
}

async function renderToast(
  response: DueSoonResponse | Error | null,
  user: UserOut = ANA,
  options: { panelOpen?: boolean } = {},
) {
  if (response instanceof Error) mocked.dueSoon.mockRejectedValue(response)
  else mocked.dueSoon.mockResolvedValue(response as DueSoonResponse)
  const handlers: Handlers = { onViewGantt: vi.fn<() => void>(), onRestoreFocus: vi.fn<() => void>() }
  const view = render(
    <DueSoonToast user={user} panelOpen={options.panelOpen ?? false} {...handlers} />,
  )
  // Deja que la respuesta de la API llegue y se pinte.
  await act(async () => {})
  return { ...view, ...handlers }
}

async function advance(ms: number) {
  await act(async () => {
    vi.advanceTimersByTime(ms)
  })
}

const AVISO = 'Tareas por vencer'

beforeEach(() => {
  vi.useFakeTimers()
  vi.resetAllMocks()
  window.sessionStorage.clear()
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('DueSoonToast: aparece', () => {
  it('muestra el título, una fila por tarea con cliente y el plazo en texto', async () => {
    await renderToast(makeDueSoon())
    const aviso = screen.getByRole('region', { name: AVISO })
    expect(within(aviso).getByRole('heading', { name: AVISO })).toBeInTheDocument()
    const filas = within(aviso).getAllByRole('listitem')
    expect(filas).toHaveLength(4)
    expect(filas[0]).toHaveTextContent('Bot de facturas')
    expect(filas[0]).toHaveTextContent('Atrasada 3 días hábiles')
    expect(filas[1]).toHaveTextContent('Vence hoy')
    expect(filas[2]).toHaveTextContent('Vence en 1 día hábil')
    expect(filas[3]).toHaveTextContent('Vence en 2 días hábiles')
    expect(filas[0]).toHaveTextContent('Alfa')
    expect(mocked.dueSoon).toHaveBeenCalledTimes(1)
  })

  it('el atraso nunca va solo en color: lleva texto y su variante con rayado', async () => {
    await renderToast(
      makeDueSoon({
        items: [
          makeDueSoonItem({ id: 1, state: 'overdue', business_days_left: null, overdue_business_days: 1 }),
        ],
        total: 1,
      }),
    )
    const etiqueta = screen.getByText('Atrasada 1 día hábil')
    expect(etiqueta).toHaveClass('due-soon-tag--overdue')
  })

  it.each([
    [0, 'Atrasada'],
    [1, 'Atrasada 1 día hábil'],
    [4, 'Atrasada 4 días hábiles'],
  ])('una atrasada con %i días hábiles de atraso dice «%s»', async (dias, texto) => {
    await renderToast(
      makeDueSoon({
        items: [makeDueSoonItem({ id: 1, state: 'overdue', business_days_left: null, overdue_business_days: dias })],
        total: 1,
      }),
    )
    const etiqueta = screen.getByText(texto)
    expect(etiqueta).toHaveClass('due-soon-tag--overdue')
    expect(etiqueta.textContent).toBe(texto)
  })

  it('el desarrollador ve solo el cliente; el líder ve también el responsable', async () => {
    const { unmount } = await renderToast(makeDueSoon(), ANA)
    expect(screen.queryByText(/Ana Desarrolladora/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Bruno Desarrollador/)).not.toBeInTheDocument()
    unmount()

    window.sessionStorage.clear()
    await renderToast(makeDueSoon(), LEADER)
    expect(screen.getByText('Allianz · Ana Desarrolladora')).toBeInTheDocument()
    expect(screen.getByText('Gamma · Bruno Desarrollador')).toBeInTheDocument()
  })

  it('es una región en vivo cortés que no roba el foco', async () => {
    await renderToast(makeDueSoon())
    const region = screen.getByRole('status')
    expect(region).toHaveAttribute('aria-live', 'polite')
    expect(region).toContainElement(screen.getByRole('region', { name: AVISO }))
    expect(document.body).toHaveFocus()
  })

  it('el botón de cerrar tiene nombre accesible', async () => {
    await renderToast(makeDueSoon())
    expect(screen.getByRole('button', { name: 'Cerrar aviso de tareas por vencer' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Ver en el Gantt' })).toBeInTheDocument()
  })

  it('un título con marcas HTML se pinta como texto, no como HTML', async () => {
    const { container } = await renderToast(
      makeDueSoon({
        items: [makeDueSoonItem({ title: '<img src=x onerror=alert(1)>' })],
        total: 1,
      }),
    )
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument()
    expect(container.querySelector('img')).toBeNull()
  })

  it('se corre a la izquierda del panel de detalle cuando hay uno abierto', async () => {
    await renderToast(makeDueSoon(), ANA, { panelOpen: true })
    expect(screen.getByRole('region', { name: AVISO })).toHaveClass('due-soon--beside-panel')
  })
})

describe('DueSoonToast: «y N más»', () => {
  it(`muestra hasta ${DUE_SOON_MAX_ROWS} filas y dice cuántas faltan según el total real`, async () => {
    await renderToast(makeManyDueSoon(8, 23))
    expect(within(screen.getByRole('region', { name: AVISO })).getAllByRole('listitem')).toHaveLength(5)
    expect(screen.getByText('Tarea 5')).toBeInTheDocument()
    expect(screen.queryByText('Tarea 6')).not.toBeInTheDocument()
    expect(screen.getByText('y 18 más')).toBeInTheDocument()
  })

  it('con 5 o menos no dice «y N más»', async () => {
    await renderToast(makeManyDueSoon(5))
    expect(screen.queryByText(/más$/)).not.toBeInTheDocument()
  })
})

describe('DueSoonToast: no sale', () => {
  it('sin tareas por vencer no sale nada, pero sí queda marcado como visto', async () => {
    await renderToast(makeDueSoon({ items: [], total: 0 }))
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
    expect(window.sessionStorage.getItem(DUE_SOON_SEEN_KEY)).not.toBeNull()
  })

  it('si la llamada falla no sale nada ni se molesta a la persona, y se marca igual', async () => {
    await renderToast(new ApiError(500, { detail: 'Falló.' }))
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText('Falló.')).not.toBeInTheDocument()
    expect(window.sessionStorage.getItem(DUE_SOON_SEEN_KEY)).not.toBeNull()
  })

  it('si la respuesta es inválida (sin lista) tampoco sale', async () => {
    await renderToast(null)
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
  })
})

describe('DueSoonToast: una vez por ingreso', () => {
  it('al responder la API queda marcado y no vuelve a pedirse al volver a montar', async () => {
    const primero = await renderToast(makeDueSoon())
    expect(window.sessionStorage.getItem(DUE_SOON_SEEN_KEY)).not.toBeNull()
    primero.unmount()

    mocked.dueSoon.mockClear()
    render(<DueSoonToast user={ANA} panelOpen={false} onViewGantt={vi.fn()} onRestoreFocus={vi.fn()} />)
    await act(async () => {})
    expect(mocked.dueSoon).not.toHaveBeenCalled()
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
  })

  it('sin la marca (otro ingreso) vuelve a salir', async () => {
    const primero = await renderToast(makeDueSoon())
    primero.unmount()
    window.sessionStorage.clear() // lo que hace AuthContext al entrar o salir
    await renderToast(makeDueSoon())
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()
  })

  it('sin sessionStorage el aviso sale igual (una vez por montaje)', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('bloqueado')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('bloqueado')
    })
    await renderToast(makeDueSoon())
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()
    expect(mocked.dueSoon).toHaveBeenCalledTimes(1)
  })
})

describe('DueSoonToast: se oculta solo a los 12 s', () => {
  it('sigue a los 11,9 s y desaparece a los 12 s', async () => {
    await renderToast(makeDueSoon())
    await advance(DUE_SOON_HIDE_MS - 100)
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()
    await advance(100)
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
    expect(DUE_SOON_HIDE_MS).toBe(12_000)
  })

  it('el ratón encima lo pausa y, al salir, la cuenta empieza de nuevo', async () => {
    await renderToast(makeDueSoon())
    const aviso = screen.getByRole('region', { name: AVISO })
    await advance(8_000)
    fireEvent.mouseEnter(aviso)
    await advance(60_000)
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()

    fireEvent.mouseLeave(aviso)
    await advance(DUE_SOON_HIDE_MS - 100)
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()
    await advance(100)
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
  })

  it('el foco dentro lo pausa y, al salir el foco, la cuenta empieza de nuevo', async () => {
    await renderToast(makeDueSoon())
    const gantt = screen.getByRole('button', { name: 'Ver en el Gantt' })
    act(() => gantt.focus())
    await advance(60_000)
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()

    act(() => gantt.blur())
    await advance(DUE_SOON_HIDE_MS - 100)
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()
    await advance(100)
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
  })

  it('tras una pulsación de teclado ya no se oculta solo (ni a los 12 s ni a los 60 s)', async () => {
    await renderToast(makeDueSoon())
    await advance(5_000)
    fireEvent.keyDown(document.body, { key: 'Tab' })
    await advance(DUE_SOON_HIDE_MS)
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()
    await advance(60_000)
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()
    // Sigue cerrándose con su botón.
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar aviso de tareas por vencer' }))
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
  })

  it('una tecla modificadora sola no cuenta como uso del teclado', async () => {
    await renderToast(makeDueSoon())
    fireEvent.keyDown(document.body, { key: 'Shift' })
    await advance(DUE_SOON_HIDE_MS)
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
  })

  it('sin teclado se oculta a los 12 s aunque se haya usado el ratón', async () => {
    await renderToast(makeDueSoon())
    const aviso = screen.getByRole('region', { name: AVISO })
    fireEvent.mouseEnter(aviso)
    fireEvent.mouseLeave(aviso)
    await advance(DUE_SOON_HIDE_MS)
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
  })

  it('el teclado de un aviso no afecta al siguiente (cada aviso empieza sin esa marca)', async () => {
    const primero = await renderToast(makeDueSoon())
    fireEvent.keyDown(document.body, { key: 'Tab' })
    primero.unmount()
    window.sessionStorage.clear()
    await renderToast(makeDueSoon())
    await advance(DUE_SOON_HIDE_MS)
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
  })

  it('mover el foco de un botón a otro del aviso no reinicia la pausa', async () => {
    await renderToast(makeDueSoon())
    const cerrar = screen.getByRole('button', { name: 'Cerrar aviso de tareas por vencer' })
    const gantt = screen.getByRole('button', { name: 'Ver en el Gantt' })
    act(() => cerrar.focus())
    act(() => gantt.focus())
    await advance(60_000)
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()
  })
})

describe('DueSoonToast: cerrar y navegar', () => {
  it('el botón de cerrar lo quita (y no devuelve el foco si no estaba dentro)', async () => {
    const { onRestoreFocus } = await renderToast(makeDueSoon())
    // El clic sin foco previo en el aviso (jsdom no enfoca al hacer clic con fireEvent).
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar aviso de tareas por vencer' }))
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
    expect(onRestoreFocus).not.toHaveBeenCalled()
  })

  it('cerrarlo con el foco dentro devuelve el foco a la vista', async () => {
    const { onRestoreFocus } = await renderToast(makeDueSoon())
    const cerrar = screen.getByRole('button', { name: 'Cerrar aviso de tareas por vencer' })
    act(() => cerrar.focus())
    fireEvent.click(cerrar)
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
    expect(onRestoreFocus).toHaveBeenCalledTimes(1)
  })

  it('Escape lo cierra si el foco está dentro', async () => {
    const { onRestoreFocus } = await renderToast(makeDueSoon())
    const gantt = screen.getByRole('button', { name: 'Ver en el Gantt' })
    act(() => gantt.focus())
    fireEvent.keyDown(gantt, { key: 'Escape' })
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
    expect(onRestoreFocus).toHaveBeenCalledTimes(1)
  })

  it('Escape con el foco fuera del aviso no lo cierra', async () => {
    await renderToast(makeDueSoon())
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()
  })

  it('otras teclas dentro del aviso no lo cierran', async () => {
    await renderToast(makeDueSoon())
    const gantt = screen.getByRole('button', { name: 'Ver en el Gantt' })
    act(() => gantt.focus())
    fireEvent.keyDown(gantt, { key: 'Tab' })
    expect(screen.getByRole('region', { name: AVISO })).toBeInTheDocument()
  })

  it('«Ver en el Gantt» navega y cierra el aviso', async () => {
    const { onViewGantt } = await renderToast(makeDueSoon())
    fireEvent.click(screen.getByRole('button', { name: 'Ver en el Gantt' }))
    expect(onViewGantt).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('region', { name: AVISO })).not.toBeInTheDocument()
  })
})
