// Barra superior: título y subtítulo de la vista, «Nueva tarea», tema, avisos (solo líder) y menú
// de la persona.

import type { Ref } from 'react'

import OpsWarningsBell from '../ops/OpsWarningsBell.tsx'
import type { AppRoute, UserOut } from '../types.ts'
import { IconPlus } from './icons.tsx'
import { ROUTE_HEADING } from './routes.ts'
import ThemeToggle from './ThemeToggle.tsx'
import './TopBar.css'
import UserMenu from './UserMenu.tsx'

interface TopBarProps {
  user: UserOut
  route: AppRoute
  /** Id del título, para que el contenido principal lo use como nombre. */
  titleId: string
  /** El título recibe el foco al cambiar de vista (tabIndex -1: no entra en el orden de Tab). */
  headingRef?: Ref<HTMLHeadingElement>
  onNewTask: () => void
  onChangePassword: () => void
  onLogout: () => void
}

export default function TopBar({
  user,
  route,
  titleId,
  headingRef,
  onNewTask,
  onChangePassword,
  onLogout,
}: TopBarProps) {
  const { title, subtitle } = ROUTE_HEADING[route]
  return (
    <header className="topbar">
      <div className="topbar-heading">
        <h1 id={titleId} ref={headingRef} tabIndex={-1} className="topbar-title">
          {title}
        </h1>
        <p className="topbar-subtitle">{subtitle}</p>
      </div>
      <div className="topbar-actions">
        <button type="button" className="btn btn-primary" onClick={onNewTask}>
          <IconPlus width={16} height={16} />
          Nueva tarea
        </button>
        <ThemeToggle />
        {user.is_admin && <OpsWarningsBell />}
        <UserMenu user={user} onChangePassword={onChangePassword} onLogout={onLogout} />
      </div>
    </header>
  )
}
