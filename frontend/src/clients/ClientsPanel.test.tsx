import { render, screen, waitFor, within, configure } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api/client.ts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client.ts')>()
  return {
    ...actual,
    api: { clients: vi.fn(), createClient: vi.fn(), updateClient: vi.fn() },
  }
})

import { ApiError, api } from '../api/client.ts'
import ClientsPanel from './ClientsPanel.tsx'

const mocked = vi.mocked(api)

const LISTA = [
  { id: 1, name: 'Alfa', is_active: true },
  { id: 2, name: 'Beta', is_active: false },
]

beforeEach(() => {
  vi.resetAllMocks()
  mocked.clients.mockResolvedValue(LISTA)
})

// Bajo carga (CPU saturada) las esperas y las pruebas tardan más: límites generosos.
configure({ asyncUtilTimeout: 4000 })
vi.setConfig({ testTimeout: 15000 })

describe('ClientsPanel', () => {
  it('muestra «Cargando…» y luego la tabla con nombre y estado', async () => {
    render(<ClientsPanel />)
    expect(screen.getByText('Cargando…')).toBeInTheDocument()
    const tabla = await screen.findByRole('table', { name: 'Lista de clientes' })
    const filas = within(tabla).getAllByRole('row')
    expect(filas).toHaveLength(3)
    expect(within(filas[1]).getByText('Alfa')).toBeInTheDocument()
    expect(within(filas[1]).getByText('Activo')).toBeInTheDocument()
    expect(within(filas[2]).getByText('Inactivo')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Nuevo cliente' })).toBeInTheDocument()
    // La vista no repite el título de la barra superior, y al entrar el foco no va al campo de alta.
    expect(screen.queryByRole('heading', { name: 'Clientes' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Clientes' })).toBeInTheDocument()
    expect(screen.getByLabelText('Nombre del cliente')).not.toHaveFocus()
  })

  it('si no hay clientes lo dice', async () => {
    mocked.clients.mockResolvedValue([])
    render(<ClientsPanel />)
    expect(await screen.findByText('Todavía no hay clientes.')).toBeInTheDocument()
  })

  it('si falla la carga muestra el error y permite reintentar', async () => {
    const user = userEvent.setup()
    mocked.clients.mockRejectedValueOnce(new ApiError(500, { detail: 'Error del servidor.' }))
    render(<ClientsPanel />)
    expect(await screen.findByText('Error del servidor.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reintentar' }))
    expect(await screen.findByRole('table')).toBeInTheDocument()
  })

  it('crea un cliente y lo agrega ordenado a la lista', async () => {
    const user = userEvent.setup()
    mocked.createClient.mockResolvedValue({ id: 3, name: 'Aurora', is_active: true })
    render(<ClientsPanel />)
    await screen.findByRole('table')
    await user.type(screen.getByLabelText('Nombre del cliente'), '  Aurora ')
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }))

    await waitFor(() => expect(mocked.createClient).toHaveBeenCalledWith('Aurora'))
    const filas = await screen.findAllByRole('row')
    expect(within(filas[1]).getByText('Alfa')).toBeInTheDocument()
    expect(within(filas[2]).getByText('Aurora')).toBeInTheDocument()
    expect(screen.getByLabelText('Nombre del cliente')).toHaveValue('')
  })

  it('no crea un cliente sin nombre', async () => {
    const user = userEvent.setup()
    render(<ClientsPanel />)
    await screen.findByRole('table')
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }))
    expect(mocked.createClient).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent('Escribe el nombre del cliente.')
  })

  it('muestra el 409 de nombre duplicado en un aviso', async () => {
    const user = userEvent.setup()
    mocked.createClient.mockRejectedValue(new ApiError(409, { detail: 'Ya existe un cliente con ese nombre.' }))
    render(<ClientsPanel />)
    await screen.findByRole('table')
    await user.type(screen.getByLabelText('Nombre del cliente'), 'Alfa')
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Ya existe un cliente con ese nombre.')
    expect(screen.getByLabelText('Nombre del cliente')).toHaveValue('Alfa')
  })

  it('renombra en línea y devuelve el foco al botón', async () => {
    const user = userEvent.setup()
    mocked.updateClient.mockResolvedValue({ id: 1, name: 'Alfa Norte', is_active: true })
    render(<ClientsPanel />)
    await screen.findByRole('table')
    await user.click(screen.getByRole('button', { name: 'Renombrar Alfa' }))

    const campo = screen.getByLabelText('Nuevo nombre de Alfa')
    await waitFor(() => expect(campo).toHaveFocus(), { timeout: 4000 })
    await user.clear(campo)
    await user.type(campo, 'Alfa Norte{Enter}')

    await waitFor(() => expect(mocked.updateClient).toHaveBeenCalledWith(1, { name: 'Alfa Norte' }))
    expect(await screen.findByText('Alfa Norte')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Renombrar Alfa Norte' })).toHaveFocus(),
    )
  })

  it('Escape cancela el renombrado sin llamar al servidor', async () => {
    const user = userEvent.setup()
    render(<ClientsPanel />)
    await screen.findByRole('table')
    await user.click(screen.getByRole('button', { name: 'Renombrar Alfa' }))
    await user.type(screen.getByLabelText('Nuevo nombre de Alfa'), 'X{Escape}')
    expect(mocked.updateClient).not.toHaveBeenCalled()
    expect(screen.queryByLabelText('Nuevo nombre de Alfa')).not.toBeInTheDocument()
    expect(screen.getByText('Alfa')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Renombrar Alfa' })).toHaveFocus())
  })

  it('muestra el error de renombrar junto a la fila', async () => {
    const user = userEvent.setup()
    mocked.updateClient.mockRejectedValue(new ApiError(409, { detail: 'Ya existe un cliente con ese nombre.' }))
    render(<ClientsPanel />)
    await screen.findByRole('table')
    await user.click(screen.getByRole('button', { name: 'Renombrar Alfa' }))
    const campo = screen.getByLabelText('Nuevo nombre de Alfa')
    await user.clear(campo)
    await user.type(campo, 'Beta{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('Ya existe un cliente con ese nombre.')
    expect(screen.getByLabelText('Nuevo nombre de Alfa')).toBeInTheDocument()
  })

  it('desactiva y activa un cliente', async () => {
    const user = userEvent.setup()
    mocked.updateClient
      .mockResolvedValueOnce({ id: 1, name: 'Alfa', is_active: false })
      .mockResolvedValueOnce({ id: 2, name: 'Beta', is_active: true })
    render(<ClientsPanel />)
    await screen.findByRole('table')

    await user.click(screen.getByRole('button', { name: 'Desactivar Alfa' }))
    await waitFor(() => expect(mocked.updateClient).toHaveBeenCalledWith(1, { is_active: false }))
    expect(await screen.findByRole('button', { name: 'Activar Alfa' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Activar Beta' }))
    await waitFor(() => expect(mocked.updateClient).toHaveBeenCalledWith(2, { is_active: true }))
    expect(await screen.findByRole('button', { name: 'Desactivar Beta' })).toBeInTheDocument()
  })
})
