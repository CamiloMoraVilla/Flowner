import { describe, expect, it, vi } from 'vitest'

import { ApiError, api, setCsrfToken, setUnauthorizedHandler } from './client.ts'

/** Hace que cada llamada a fetch devuelva una respuesta nueva y deja el contador de llamadas en cero. */
function responder(estado: number, cuerpo: unknown) {
  const espia = vi.spyOn(globalThis, 'fetch')
  espia.mockReset()
  espia.mockImplementation(async () =>
    new Response(cuerpo === undefined ? null : JSON.stringify(cuerpo), {
      status: estado,
      headers: { 'Content-Type': 'application/json' },
    }),
  )
  return espia
}

type Espia = ReturnType<typeof responder>

function cabeceras(espia: Espia, llamada: number): Record<string, string> {
  const init = espia.mock.calls[llamada][1]
  return (init?.headers ?? {}) as Record<string, string>
}

const sesion = { user: { id: 1, name: 'Ana' }, csrf_token: 'token-123' }

describe('cliente de la API', () => {
  it('llama a /api con la cookie de sesión y sin token en las lecturas', async () => {
    const fetchMock = responder(200, [])
    await api.clients()
    expect(fetchMock.mock.calls[0][0]).toBe('/api/clients')
    expect(fetchMock.mock.calls[0][1]?.credentials).toBe('same-origin')
    expect(cabeceras(fetchMock, 0)['X-CSRF-Token']).toBeUndefined()
  })

  it('manda el token CSRF en POST y PATCH una vez iniciada la sesión', async () => {
    responder(200, sesion)
    await api.login('ana@demo.co', 'x')
    const fetchMock = responder(201, { id: 1 })
    await api.createClient('Cliente nuevo')
    await api.updateClient(1, { name: 'Otro' })
    expect(fetchMock.mock.calls).toHaveLength(2)
    expect(cabeceras(fetchMock, 0)['X-CSRF-Token']).toBe('token-123')
    expect(cabeceras(fetchMock, 1)['X-CSRF-Token']).toBe('token-123')
  })

  it('el token solo vive en memoria: ni localStorage ni sessionStorage', async () => {
    responder(200, sesion)
    await api.login('ana@demo.co', 'x')
    expect(JSON.stringify(localStorage)).not.toContain('token-123')
    expect(JSON.stringify(sessionStorage)).not.toContain('token-123')
  })

  it('el login incorrecto no cierra la sesión pero sí muestra el mensaje en español', async () => {
    const alCerrar = vi.fn()
    setUnauthorizedHandler(alCerrar)
    responder(401, { detail: 'Correo o contraseña incorrectos.' })
    await expect(api.login('a@b.co', 'mala')).rejects.toMatchObject({
      status: 401,
      message: 'Correo o contraseña incorrectos.',
    })
    expect(alCerrar).not.toHaveBeenCalled()
  })

  it('un 401 en una llamada normal avisa para volver a la pantalla de acceso y borra el token', async () => {
    responder(200, sesion)
    await api.login('ana@demo.co', 'x')
    const alCerrar = vi.fn()
    setUnauthorizedHandler(alCerrar)
    responder(401, { detail: 'Debes iniciar sesión.' })
    await expect(api.clients()).rejects.toBeInstanceOf(ApiError)
    expect(alCerrar).toHaveBeenCalledTimes(1)
    const fetchMock = responder(201, { id: 1 })
    await api.createClient('X')
    expect(cabeceras(fetchMock, 0)['X-CSRF-Token']).toBeUndefined()
  })

  it('/auth/me sin sesión no dispara el aviso de 401', async () => {
    const alCerrar = vi.fn()
    setUnauthorizedHandler(alCerrar)
    responder(401, { detail: 'Debes iniciar sesión.' })
    await expect(api.me()).rejects.toMatchObject({ status: 401 })
    expect(alCerrar).not.toHaveBeenCalled()
  })

  it('el 409 del límite conserva el día en conflicto', async () => {
    responder(409, {
      detail: 'Ana ya tiene 3 tareas activas el lunes 23 de noviembre de 2026.',
      conflict_day: '2026-11-23',
    })
    const error = await api
      .createTask({ title: 'x', client_id: 1, type: 'bot', category: 1, start_date: '2026-11-23' })
      .catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(409)
    expect((error as ApiError).conflictDay).toBe('2026-11-23')
    expect((error as ApiError).message).toContain('3 tareas activas')
  })

  it('los errores de validación (422) traen los mensajes por campo', async () => {
    responder(422, {
      detail: 'Título: Es demasiado corto.',
      errors: [{ field: 'title', message: 'Título: Es demasiado corto.' }],
    })
    const error = await api
      .createTask({ title: '', client_id: 1, type: 'bot', category: 1, start_date: '2026-11-23' })
      .catch((e: unknown) => e)
    expect((error as ApiError).fieldErrors).toEqual([
      { field: 'title', message: 'Título: Es demasiado corto.' },
    ])
  })

  it('si no hay red, el mensaje es claro y en español', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('fallo'))
    await expect(api.clients()).rejects.toMatchObject({
      status: 0,
      message: expect.stringContaining('No se pudo conectar'),
    })
  })

  it('un 204 (cerrar sesión, cambiar contraseña) no intenta leer el cuerpo y borra el token', async () => {
    responder(200, sesion)
    await api.login('ana@demo.co', 'x')
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 204 }))
    await expect(api.logout()).resolves.toBeUndefined()
    const fetchMock = responder(201, { id: 1 })
    await api.createClient('X')
    expect(cabeceras(fetchMock, 0)['X-CSRF-Token']).toBeUndefined()
  })

  it('las tareas por vencer se piden con un GET sin parámetros ni token', async () => {
    const fetchMock = responder(200, { today: '2026-11-26', window_business_days: 2, total: 0, items: [] })
    const respuesta = await api.dueSoon()
    expect(fetchMock.mock.calls[0][0]).toBe('/api/dashboard/due-soon')
    expect(fetchMock.mock.calls[0][1]?.method).toBe('GET')
    expect(cabeceras(fetchMock, 0)['X-CSRF-Token']).toBeUndefined()
    expect(respuesta.items).toEqual([])
  })

  it('arma bien los parámetros del Gantt y no manda los que faltan', async () => {
    const fetchMock = responder(200, {})
    await api.gantt('2026-11-16', 4)
    await api.gantt()
    expect(fetchMock.mock.calls[0][0]).toBe('/api/gantt?from=2026-11-16&weeks=4')
    expect(fetchMock.mock.calls[1][0]).toBe('/api/gantt')
  })

  it('un cuerpo que no es JSON usa el mensaje genérico en español', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('<html>', { status: 500 }))
    await expect(api.clients()).rejects.toMatchObject({
      status: 500,
      message: expect.stringContaining('error inesperado'),
    })
  })

  it('setCsrfToken(null) quita el token', async () => {
    setCsrfToken('abc')
    setCsrfToken(null)
    const fetchMock = responder(201, { id: 1 })
    await api.createClient('X')
    expect(cabeceras(fetchMock, 0)['X-CSRF-Token']).toBeUndefined()
  })
})
