// Círculo con las iniciales de una persona. Es decorativo: el control que lo contiene da el nombre.

import { initials } from './initials.ts'

export default function Avatar({ name, className = '' }: { name: string; className?: string }) {
  return (
    <span className={`shell-avatar ${className}`.trim()} aria-hidden="true">
      {initials(name)}
    </span>
  )
}
