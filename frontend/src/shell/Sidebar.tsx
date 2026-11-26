// Barra lateral: marca, secciones «Principal» y «Gestión», plegable a solo iconos, y la tarjeta de
// la persona. Es un <nav> con `aria-current="page"` en la vista actual; los elementos son enlaces
// a la ruta por hash, así que «atrás» y abrir en otra pestaña funcionan.

import type { MouseEvent, ReactElement } from 'react'

import type { AppRoute, UserOut } from '../types.ts'
import Avatar from './Avatar.tsx'
import {
  IconChevronLeft,
  IconChevronRight,
  IconClients,
  IconClosed,
  IconDashboard,
  IconGantt,
  IconTesting,
  LogoMark,
} from './icons.tsx'
import { ROUTE_LABEL, routeHash } from './routes.ts'
import './Sidebar.css'

interface SidebarProps {
  user: UserOut
  route: AppRoute
  collapsed: boolean
  onToggleCollapsed: () => void
  onNavigate: (route: AppRoute) => void
  /** Tareas esperando prueba (contador de «Pruebas»); 0 o nulo = sin contador. */
  testingCount: number | null
}

const ICON: Record<AppRoute, ReactElement> = {
  dashboard: <IconDashboard />,
  gantt: <IconGantt />,
  testing: <IconTesting />,
  closed: <IconClosed />,
  clients: <IconClients />,
}

interface Section {
  id: string
  title: string
  routes: AppRoute[]
}

function sectionsFor(user: UserOut): Section[] {
  const management: AppRoute[] = user.is_admin ? ['testing', 'closed', 'clients'] : ['testing', 'closed']
  return [
    { id: 'main', title: 'Principal', routes: ['dashboard', 'gantt'] },
    { id: 'management', title: 'Gestión', routes: management },
  ]
}

function roleLabel(user: UserOut): string {
  return user.is_admin ? 'Líder' : 'Desarrollador'
}

export default function Sidebar({
  user,
  route,
  collapsed,
  onToggleCollapsed,
  onNavigate,
  testingCount,
}: SidebarProps) {
  function onLinkClick(event: MouseEvent<HTMLAnchorElement>, target: AppRoute) {
    // Con Ctrl, Mayús o clic central el navegador abre la dirección como siempre.
    if (event.defaultPrevented || event.button !== 0) return
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    onNavigate(target)
  }

  return (
    <aside className="sidebar" data-collapsed={collapsed}>
      <div className="sidebar-brand">
        <LogoMark />
        <span className="sidebar-brand-name">Flowner</span>
      </div>

      <nav aria-label="Secciones" className="sidebar-nav">
        {sectionsFor(user).map((section) => (
          <div key={section.id} className="sidebar-section">
            <p id={`sidebar-section-${section.id}`} className="sidebar-section-title">
              {section.title}
            </p>
            <ul aria-labelledby={`sidebar-section-${section.id}`} className="sidebar-list">
              {section.routes.map((target) => {
                const label = ROUTE_LABEL[target]
                const count = target === 'testing' && testingCount ? testingCount : 0
                return (
                  <li key={target}>
                    <a
                      href={routeHash(target)}
                      className="sidebar-link"
                      aria-current={route === target ? 'page' : undefined}
                      aria-label={count ? `${label} (${count})` : undefined}
                      title={collapsed ? label : undefined}
                      onClick={(event) => onLinkClick(event, target)}
                    >
                      {ICON[target]}
                      <span className="sidebar-label">{label}</span>
                      {count > 0 && (
                        <span className="sidebar-count" aria-hidden="true">
                          {count}
                        </span>
                      )}
                    </a>
                  </li>
                )
              })}
            </ul>
          </div>
        ))}
      </nav>

      <div className="sidebar-footer">
        <button
          type="button"
          className="sidebar-toggle"
          aria-label={collapsed ? 'Expandir barra lateral' : 'Contraer barra lateral'}
          aria-expanded={!collapsed}
          title={collapsed ? 'Expandir barra lateral' : 'Contraer barra lateral'}
          onClick={onToggleCollapsed}
        >
          {collapsed ? <IconChevronRight /> : <IconChevronLeft />}
          <span className="sidebar-label">{collapsed ? 'Expandir' : 'Contraer'}</span>
        </button>

        <div className="sidebar-user" title={collapsed ? `${user.name}, ${roleLabel(user)}` : undefined}>
          <Avatar name={user.name} />
          <div className="sidebar-user-text">
            <p className="sidebar-user-name">{user.name}</p>
            <p className="sidebar-user-role">{roleLabel(user)}</p>
          </div>
        </div>
      </div>
    </aside>
  )
}
