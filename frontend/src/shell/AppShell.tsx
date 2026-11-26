// Carcasa de la aplicación con sesión: barra lateral, barra superior, la vista de la ruta y los
// diálogos. La vista actual sale del hash (`shell/routes.ts`).

import { useEffect, useId, useRef, useState } from 'react'

import ChangePasswordDialog from '../auth/ChangePasswordDialog.tsx'
import { useAuth } from '../auth/AuthContext.tsx'
import ClientsPanel from '../clients/ClientsPanel.tsx'
import ClosedTasksView from '../closed/ClosedTasksView.tsx'
import DashboardView from '../dashboard/DashboardView.tsx'
import GanttView from '../gantt/GanttView.tsx'
import TaskDetailPanel from '../tasks/TaskDetailPanel.tsx'
import TaskFormDialog from '../tasks/TaskFormDialog.tsx'
import TestingBoard from '../testing/TestingBoard.tsx'
import type { GanttTask, TaskOut, UserOut } from '../types.ts'
import './AppShell.css'
import DueSoonToast from './DueSoonToast.tsx'
import { routeDocumentTitle, useRoute } from './routes.ts'
import Sidebar from './Sidebar.tsx'
import TopBar from './TopBar.tsx'
import { useSidebarCollapsed } from './useSidebarCollapsed.ts'

type FormState = { mode: 'create' } | { mode: 'edit'; task: TaskOut } | null

export const DESKTOP_NOTICE = 'Flowner está pensado para pantallas de escritorio (1024 px o más).'

export default function AppShell({ user }: { user: UserOut }) {
  const { logout } = useAuth()
  const titleId = useId()
  const headingRef = useRef<HTMLHeadingElement>(null)
  const [route, navigate] = useRoute(user.is_admin)
  const [collapsed, toggleCollapsed] = useSidebarCollapsed()

  const [refreshKey, setRefreshKey] = useState(0)
  const [selected, setSelected] = useState<GanttTask | TaskOut | null>(null)
  const [form, setForm] = useState<FormState>(null)
  const [passwordOpen, setPasswordOpen] = useState(false)
  const [testingCount, setTestingCount] = useState<number | null>(null)

  // Cambiar de vista (con la barra, una tarjeta o «atrás») cierra el panel de detalle.
  const [shownRoute, setShownRoute] = useState(route)
  if (route !== shownRoute) {
    setShownRoute(route)
    setSelected(null)
  }

  // Pestaña del navegador con la vista actual, y al cambiar de vista (barra lateral, tarjeta,
  // hash o «atrás») el foco pasa al título de la vista: ni se queda en un control que ya no existe
  // ni obliga a recorrer de nuevo la barra. No se mueve al entrar por primera vez.
  useEffect(() => {
    document.title = routeDocumentTitle(route)
  }, [route])
  const previousRoute = useRef(route)
  useEffect(() => {
    if (previousRoute.current === route) return
    previousRoute.current = route
    headingRef.current?.focus()
  }, [route])

  /** Tras cualquier acción sobre una tarea se recargan las vistas, el tablero y el contador. */
  function refreshWith(changed: TaskOut) {
    setRefreshKey((n) => n + 1)
    // Si la tarea es la que está abierta en el panel, el panel muestra la versión nueva
    // (aunque ya esté En pruebas o Cerrada) hasta que se cierre.
    setSelected((actual) => (actual && actual.id === changed.id ? changed : actual))
  }

  function onSaved(saved: TaskOut) {
    setForm(null)
    refreshWith(saved)
  }

  /** «Ver en el Gantt» del aviso: cambia de vista (el foco pasa al título) o, si ya está ahí, lo enfoca. */
  function viewGantt() {
    if (route === 'gantt') headingRef.current?.focus()
    else navigate('gantt')
  }

  // El detalle de una tarea es el cajón de la derecha en Gantt, Pruebas y Cerradas.
  const panelRoute = route === 'gantt' || route === 'testing' || route === 'closed'

  return (
    <>
      <div className="desktop-only-notice" role="note">
        <p>{DESKTOP_NOTICE}</p>
      </div>
      <div className="app-shell" data-sidebar={collapsed ? 'collapsed' : 'expanded'}>
        <Sidebar
          user={user}
          route={route}
          collapsed={collapsed}
          onToggleCollapsed={toggleCollapsed}
          onNavigate={navigate}
          testingCount={testingCount}
        />

        <div className="shell-column">
          <TopBar
            user={user}
            route={route}
            titleId={titleId}
            headingRef={headingRef}
            onNewTask={() => setForm({ mode: 'create' })}
            onChangePassword={() => setPasswordOpen(true)}
            onLogout={() => void logout()}
          />

          <div className="shell-body">
            <main aria-labelledby={titleId} className="shell-main">
              {/* El Gantt sigue montado (oculto) en las demás vistas para no perder el periodo. */}
              <div hidden={route !== 'gantt'}>
                <GanttView
                  refreshKey={refreshKey}
                  onSelectTask={setSelected}
                  selectedTaskId={selected?.id ?? null}
                />
              </div>
              {/* Lo mismo con el tablero de pruebas: conserva su estado y mantiene el contador. */}
              <div hidden={route !== 'testing'}>
                <TestingBoard
                  user={user}
                  refreshKey={refreshKey}
                  onChanged={refreshWith}
                  onSelectTask={setSelected}
                  onCountChange={setTestingCount}
                  onStale={() => setRefreshKey((n) => n + 1)}
                />
              </div>
              {route === 'dashboard' && (
                <DashboardView user={user} refreshKey={refreshKey} onNavigate={navigate} />
              )}
              {route === 'closed' && (
                <ClosedTasksView
                  user={user}
                  refreshKey={refreshKey}
                  onSelectTask={setSelected}
                  selectedTaskId={selected?.id ?? null}
                />
              )}
              {route === 'clients' && <ClientsPanel />}
            </main>
            {panelRoute && selected && (
              <TaskDetailPanel
                task={selected}
                user={user}
                onClose={() => setSelected(null)}
                onChanged={refreshWith}
                onEdit={(task) => setForm({ mode: 'edit', task })}
              />
            )}
          </div>
        </div>

        {form && (
          <TaskFormDialog
            mode={form.mode}
            task={form.mode === 'edit' ? form.task : undefined}
            onClose={() => setForm(null)}
            onSaved={onSaved}
          />
        )}
        {passwordOpen && <ChangePasswordDialog onClose={() => setPasswordOpen(false)} />}

        {/* Aviso al ingresar (una vez por ingreso); no atrapa el foco y queda bajo los diálogos. */}
        <DueSoonToast
          user={user}
          panelOpen={panelRoute && selected !== null}
          onViewGantt={viewGantt}
          onRestoreFocus={() => headingRef.current?.focus()}
        />
      </div>
    </>
  )
}
