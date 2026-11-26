import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import TypeBreakdownCard from './TypeBreakdownCard.tsx'

function renderCard(byType = { bot: 7, migration: 3, fix: 2 }) {
  return render(<TypeBreakdownCard byType={byType} />)
}

describe('TypeBreakdownCard', () => {
  it('es una región con título y tres cifras en el orden Bot, Migración, Fix', () => {
    renderCard()
    const tarjeta = screen.getByRole('region', { name: 'Tareas abiertas por tipo' })
    expect(within(tarjeta).getByRole('heading', { level: 2 })).toHaveTextContent('Tareas abiertas por tipo')
    const items = within(tarjeta).getAllByRole('listitem')
    expect(items.map((li) => li.querySelector('.dash-type-label')?.textContent)).toEqual(['Bot', 'Migración', 'Fix'])
    expect(items.map((li) => li.querySelector('.dash-type-value')?.textContent)).toEqual(['7', '3', '2'])
  })

  it('la barra es una imagen con texto alternativo que repite las tres cifras', () => {
    renderCard()
    expect(screen.getByRole('img')).toHaveAccessibleName('Tareas abiertas por tipo: Bot 7, Migración 3, Fix 2')
  })

  it('cada tramo de la barra lleva su número y un ancho proporcional a su cifra', () => {
    const { container } = renderCard({ bot: 6, migration: 2, fix: 2 })
    const tramos = [...container.querySelectorAll<HTMLElement>('.dash-type-bar .dash-bar-segment')]
    expect(tramos.map((t) => t.textContent)).toEqual(['6', '2', '2'])
    expect(tramos.map((t) => t.style.flexBasis)).toEqual(['60%', '20%', '20%'])
  })

  it('solo dibuja los tramos con tareas, pero conserva las tres cifras', () => {
    const { container } = renderCard({ bot: 4, migration: 0, fix: 0 })
    expect(container.querySelectorAll('.dash-type-bar .dash-bar-segment')).toHaveLength(1)
    const valores = [...container.querySelectorAll('.dash-type-value')].map((el) => el.textContent)
    expect(valores).toEqual(['4', '0', '0'])
  })

  it('con cero tareas abiertas lo dice y no dibuja tramos', () => {
    const { container } = renderCard({ bot: 0, migration: 0, fix: 0 })
    expect(screen.getByText('No hay tareas abiertas.')).toBeInTheDocument()
    expect(container.querySelectorAll('.dash-type-bar .dash-bar-segment')).toHaveLength(0)
    expect(screen.getByRole('img')).toHaveAccessibleName('Tareas abiertas por tipo: sin tareas abiertas')
  })

  it('los colores salen de los tokens del dashboard (variables), nunca de valores fijos', () => {
    const { container } = renderCard()
    const colores = [...container.querySelectorAll<HTMLElement>('.dash-swatch, .dash-bar-segment')].map(
      (el) => el.style.background,
    )
    expect(colores).toHaveLength(6)
    for (const color of colores) expect(color).toMatch(/^var\(--dash-c[1-6]\)$/)
  })
})
