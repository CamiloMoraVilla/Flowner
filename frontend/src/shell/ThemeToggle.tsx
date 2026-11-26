// Interruptor claro/oscuro de la barra superior. `aria-pressed` = el tema claro está activo.

import { IconMoon, IconSun } from './icons.tsx'
import { useTheme } from './theme.ts'

export default function ThemeToggle() {
  const { theme, toggleTheme } = useTheme()
  const light = theme === 'light'
  return (
    <button
      type="button"
      className="topbar-icon-button"
      aria-pressed={light}
      aria-label="Tema claro"
      title={light ? 'Cambiar al tema oscuro' : 'Cambiar al tema claro'}
      onClick={toggleTheme}
    >
      {light ? <IconSun /> : <IconMoon />}
    </button>
  )
}
