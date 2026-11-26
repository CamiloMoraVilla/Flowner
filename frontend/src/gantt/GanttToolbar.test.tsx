import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { makeGanttFixture } from './fixtures.ts'
import GanttToolbar from './GanttToolbar.tsx'

function setup(weeks: 2 | 4 | 8 = 4) {
  const data = makeGanttFixture()
  const onNavigate = vi.fn()
  const onWeeksChange = vi.fn()
  render(
    <GanttToolbar
      range={data.range}
      navigation={data.navigation}
      weeks={weeks}
      onNavigate={onNavigate}
      onWeeksChange={onWeeksChange}
    />,
  )
  return { data, onNavigate, onWeeksChange }
}

describe('GanttToolbar', () => {
  it('muestra la etiqueta del rango con formatRange', () => {
    setup()
    expect(screen.getByText('23 nov – 20 dic 2026')).toBeInTheDocument()
  })

  it('Anterior, Hoy y Siguiente piden exactamente los valores de navigation', async () => {
    const user = userEvent.setup()
    const { data, onNavigate } = setup()
    await user.click(screen.getByRole('button', { name: 'Anterior' }))
    await user.click(screen.getByRole('button', { name: 'Hoy' }))
    await user.click(screen.getByRole('button', { name: 'Siguiente' }))
    expect(onNavigate.mock.calls.map((c) => c[0])).toEqual([
      data.navigation.previous,
      data.navigation.today,
      data.navigation.next,
    ])
    expect(onNavigate.mock.calls.map((c) => c[0])).toEqual(['2026-10-26', '2026-11-23', '2026-12-21'])
  })

  it('el selector ofrece 2, 4 y 8 semanas y avisa al cambiar', async () => {
    const user = userEvent.setup()
    const { onWeeksChange } = setup(4)
    const selector = screen.getByRole('combobox', { name: 'Semanas' })
    expect(selector).toHaveValue('4')
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual([
      '2 semanas',
      '4 semanas',
      '8 semanas',
    ])
    await user.selectOptions(selector, '8')
    expect(onWeeksChange).toHaveBeenCalledWith(8)
    await user.selectOptions(selector, '2')
    expect(onWeeksChange).toHaveBeenLastCalledWith(2)
  })

  it('se maneja con teclado: Tab llega a los tres botones y al selector', async () => {
    const user = userEvent.setup()
    setup()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Anterior' })).toHaveFocus()
    await user.tab()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Siguiente' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('combobox', { name: 'Semanas' })).toHaveFocus()
  })
})
