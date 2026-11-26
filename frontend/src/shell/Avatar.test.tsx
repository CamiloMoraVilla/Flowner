import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import Avatar from './Avatar.tsx'
import { initials } from './initials.ts'

describe('Avatar', () => {
  it('toma la inicial del primer nombre y la del último apellido', () => {
    expect(initials('Ana Desarrolladora')).toBe('AD')
    expect(initials('  duvan   andrés aguilera ')).toBe('DA')
    expect(initials('Camilo')).toBe('C')
    expect(initials('')).toBe('?')
    expect(initials('Álvaro Ñuñez')).toBe('ÁÑ')
  })

  it('es decorativo (aria-hidden)', () => {
    const { container } = render(<Avatar name="Ana Desarrolladora" />)
    const avatar = container.querySelector('.shell-avatar')
    expect(avatar).toHaveAttribute('aria-hidden', 'true')
    expect(avatar).toHaveTextContent('AD')
  })
})
