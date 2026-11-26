// Dashboard del equipo: cifras, entregas por periodo, reparto por cliente y responsable, carga,
// calidad y listas. Todo lo calcula el backend (`GET /dashboard`); aquí solo se muestra. El periodo
// («del 26 ago al 24 nov») es el que resolvió el backend y se le da formato con `format/dates.ts`.

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { api } from '../api/client.ts'
import OutcomeBadge from '../closed/OutcomeBadge.tsx'
import { formatDateShort, formatDayMonth } from '../format/dates.ts'
import { STATUS_LABEL, businessDays } from '../format/labels.ts'
import { errorMessage } from '../shell/errors.ts'
import type { AppRoute, DashboardGroup, DashboardRangeKey, DashboardResponse, UserOut } from '../types.ts'
import DonutChart from './charts/DonutChart.tsx'
import { formatDecimalOrDash, formatInt, formatPct, plural } from './charts/format.ts'
import KpiCard from './charts/KpiCard.tsx'
import LineChart from './charts/LineChart.tsx'
import { CHART_COLORS, STATUS_COLORS } from './charts/palette.ts'
import RingGauge from './charts/RingGauge.tsx'
import type { GaugeTone } from './charts/RingGauge.tsx'
import StackedBars from './charts/StackedBars.tsx'
import type { BarRow } from './charts/StackedBars.tsx'
import { clientSlices } from './groups.ts'
import TypeBreakdownCard from './TypeBreakdownCard.tsx'
import './dashboard.css'

export interface DashboardViewProps {
  user: UserOut
  /** Cambia cuando una acción sobre una tarea obliga a recargar las cifras. */
  refreshKey: number
  /** Cambia de vista (por ejemplo al pulsar una tarjeta de cifras). */
  onNavigate: (route: AppRoute) => void
}

const RANGES: { key: DashboardRangeKey; label: string }[] = [
  { key: '30d', label: '30 días' },
  { key: '90d', label: '90 días' },
  { key: 'year', label: 'Este año' },
  { key: 'all', label: 'Todo' },
]

/** «del 26 ago al 24 nov» (con año en cada extremo si el periodo cruza de año). */
function describeRange(range: DashboardResponse['range']): string {
  if (range.from === null) return `todo el historial, hasta el ${formatDayMonth(range.to)}`
  const sameYear = range.from.slice(0, 4) === range.to.slice(0, 4)
  const format = sameYear ? formatDayMonth : formatDateShort
  return `del ${format(range.from)} al ${format(range.to)}`
}

const BAR_LEGEND = [
  { key: 'delivered', label: 'Entregadas', color: STATUS_COLORS.delivered },
  { key: 'in_progress', label: STATUS_LABEL.in_progress, color: STATUS_COLORS.in_progress },
  { key: 'testing', label: STATUS_LABEL.testing, color: STATUS_COLORS.testing },
  { key: 'paused', label: 'Pausadas', color: STATUS_COLORS.paused },
  { key: 'scheduled', label: 'Programadas', color: STATUS_COLORS.scheduled },
]

function userRows(groups: DashboardGroup[]): BarRow[] {
  return groups.map((group) => ({
    id: group.id,
    name: group.name,
    total: group.total,
    pct: group.share_pct,
    segments: BAR_LEGEND.map((item) => ({
      key: item.key,
      label: item.label,
      color: item.color,
      value: group[item.key as 'delivered' | 'in_progress' | 'testing' | 'paused' | 'scheduled'],
    })),
  }))
}

function workloadState(active: number, limit: number): { tone: GaugeTone; caption: string } {
  if (active >= limit) return { tone: 'alert', caption: 'Al límite' }
  if (limit - active === 1) return { tone: 'warning', caption: 'Casi al límite' }
  return { tone: 'normal', caption: 'Con cupo' }
}

export default function DashboardView({ user, refreshKey, onNavigate }: DashboardViewProps) {
  const uid = useId()
  const [range, setRange] = useState<DashboardRangeKey>('90d')
  const [mine, setMine] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [data, setData] = useState<DashboardResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loadedKey, setLoadedKey] = useState<string | null>(null)
  const sectionRef = useRef<HTMLElement>(null)

  const developerId = mine && user.is_developer ? user.id : undefined
  const requestKey = `${range}|${developerId ?? ''}|${refreshKey}|${attempt}`
  const loading = loadedKey !== requestKey

  useEffect(() => {
    let active = true
    // Se conservan las cifras anteriores mientras llegan las nuevas (sin parpadeo).
    api.dashboard(range, developerId).then(
      (response) => {
        if (!active) return
        setData(response)
        setError(null)
        setLoadedKey(requestKey)
      },
      (fallo: unknown) => {
        if (!active) return
        setData(null)
        setError(errorMessage(fallo))
        setLoadedKey(requestKey)
      },
    )
    return () => {
      active = false
    }
  }, [range, developerId, requestKey])

  const retry = useCallback(() => {
    setError(null)
    setAttempt((n) => n + 1)
    // «Reintentar» desaparece al pulsarlo: el foco pasa a la propia vista (si no, caería al <body>).
    sectionRef.current?.focus()
  }, [])

  const showSkeleton = data === null && error === null
  const isEmpty = data !== null && data.totals.all === 0 && data.totals.cancelled === 0

  return (
    <section ref={sectionRef} tabIndex={-1} className="dash" aria-label="Dashboard" aria-busy={loading}>
      <div className="dash-filters">
        <fieldset className="dash-range" role="radiogroup" aria-label="Periodo">
          {RANGES.map((item) => {
            const id = `${uid}-range-${item.key}`
            return (
              <span key={item.key} className="dash-range-option">
                <input
                  id={id}
                  type="radio"
                  name={`${uid}-range`}
                  value={item.key}
                  checked={range === item.key}
                  onChange={() => setRange(item.key)}
                />
                <label htmlFor={id}>{item.label}</label>
              </span>
            )
          })}
        </fieldset>

        {user.is_developer && (
          <button
            type="button"
            role="switch"
            aria-checked={mine}
            className="dash-switch"
            onClick={() => setMine((value) => !value)}
          >
            <span className="dash-switch-track" aria-hidden="true">
              <span className="dash-switch-thumb" />
            </span>
            Solo las mías
          </button>
        )}

        {data && (
          <p className="dash-period" aria-live="polite">
            <span>Periodo: {describeRange(data.range)}</span>
            <span className="dash-updated">Actualizado el {formatDateShort(data.generated_on)}</span>
          </p>
        )}
      </div>

      {showSkeleton && (
        <div role="status" className="dash-skeleton" aria-live="polite">
          <span className="visually-hidden dash-sr">Cargando el dashboard…</span>
          <div className="dash-skeleton-grid" aria-hidden="true">
            {Array.from({ length: 6 }, (_, index) => (
              <div key={index} className="dash-skeleton-block dash-skeleton-block--kpi" />
            ))}
            <div className="dash-skeleton-block dash-skeleton-block--wide" />
            <div className="dash-skeleton-block" />
            <div className="dash-skeleton-block" />
          </div>
        </div>
      )}

      {error !== null && (
        <div role="alert" className="dash-error">
          <p className="error-text">{error}</p>
          <button type="button" className="btn" onClick={retry}>
            Reintentar
          </button>
        </div>
      )}

      {data && isEmpty && (
        <div className="dash-empty empty-state">
          <p>Todavía no hay tareas para mostrar{developerId !== undefined ? ' con este filtro' : ''}.</p>
          <p className="hint">Cuando se programen tareas, aquí verás el avance del equipo.</p>
        </div>
      )}

      {data && !isEmpty && (
        <div className={loading ? 'dash-body is-refreshing' : 'dash-body'}>
          <Kpis data={data} onNavigate={onNavigate} />

          <TypeBreakdownCard byType={data.by_type} />

          <div className="dash-grid">
            <Card title="Entregas y tareas creadas" className="dash-card--line">
              <LineChart
                labels={data.series.map((point) => point.label)}
                series={[
                  {
                    key: 'delivered',
                    name: 'Entregadas',
                    // «Entregadas» es el estado: el mismo verde que en el resto del dashboard.
                    color: STATUS_COLORS.delivered,
                    marker: 'circle',
                    values: data.series.map((point) => point.delivered),
                  },
                  {
                    key: 'created',
                    name: 'Creadas',
                    color: CHART_COLORS[0],
                    marker: 'diamond',
                    values: data.series.map((point) => point.created),
                  },
                ]}
                ariaLabel={`Entregas y tareas creadas por ${data.range.granularity === 'week' ? 'semana' : 'mes'}, ${describeRange(data.range)}`}
                periodHeader={data.range.granularity === 'week' ? 'Semana' : 'Mes'}
                periodPrefix={data.range.granularity === 'week' ? 'Semana del' : undefined}
              />
            </Card>

            <Card title="Bots por cliente">
              <DonutChart
                slices={clientSlices(data.by_client)}
                total={data.by_client.reduce((acc, group) => acc + group.total, 0)}
                centerLabel="bots"
                ariaLabel="Bots por cliente"
                groupHeader="Cliente"
                valueHeader="Bots"
              />
            </Card>

            <Card title="Bots por responsable">
              <StackedBars
                rows={userRows(data.by_user)}
                legend={BAR_LEGEND}
                ariaLabel="Bots por responsable y estado"
                groupHeader="Responsable"
              />
            </Card>

            <Card title="Carga del equipo">
              <Workload data={data} />
            </Card>

            <Card title="Calidad">
              <Quality data={data} />
            </Card>

            <Card title="Próximos vencimientos">
              {data.upcoming.length === 0 ? (
                <p className="hint">No hay tareas por vencer.</p>
              ) : (
                <ul className="dash-list">
                  {data.upcoming.map((item) => (
                    <li key={item.id}>
                      <span className="dash-list-title" title={item.title}>
                        {item.title}
                      </span>
                      <span className="dash-list-meta" title={`${item.client} · ${item.assignee}`}>
                        {item.client} · {item.assignee}
                      </span>
                      <span className="dash-list-aside">Vence {formatDateShort(item.end_date)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>

            <Card title="Atrasadas">
              {data.overdue.length === 0 ? (
                <p className="hint">No hay tareas atrasadas.</p>
              ) : (
                <ul className="dash-list">
                  {data.overdue.map((item) => (
                    <li key={item.id}>
                      <span className="dash-list-title" title={item.title}>
                        {item.title}
                      </span>
                      <span className="dash-list-meta" title={`${item.client} · ${item.assignee}`}>
                        {item.client} · {item.assignee}
                      </span>
                      <span className="dash-list-aside dash-list-aside--alert">
                        {businessDays(item.overdue_business_days)} de atraso
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>

            <Card title="Últimas entregas" className="dash-card--recent">
              {data.recent.length === 0 ? (
                <p className="hint">Todavía no hay tareas cerradas.</p>
              ) : (
                <ul className="dash-list">
                  {data.recent.map((item) => (
                    <li key={item.id}>
                      <span className="dash-list-title" title={item.title}>
                        {item.title}
                      </span>
                      <span className="dash-list-meta" title={`${item.client} · ${item.assignee}`}>
                        {item.client} · {item.assignee}
                      </span>
                      <span className="dash-list-aside">
                        <OutcomeBadge outcome={item.outcome} />
                        <span>{formatDateShort(item.closed_on)}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </div>
      )}
    </section>
  )
}

function Card({ title, className, children }: { title: string; className?: string; children: ReactNode }) {
  const id = useId()
  return (
    <section aria-labelledby={id} className={className ? `card dash-card ${className}` : 'card dash-card'}>
      <h2 id={id} className="card-title dash-card-title">
        {title}
      </h2>
      {children}
    </section>
  )
}

function Kpis({ data, onNavigate }: { data: DashboardResponse; onNavigate: (route: AppRoute) => void }) {
  const { totals, range_totals: inRange } = data
  return (
    <section aria-label="Cifras principales" className="dash-kpis">
      <div className="dash-kpi-row">
        <KpiCard
          label="Entregados"
          value={totals.delivered}
          caption={`${formatInt(inRange.delivered)} en el periodo`}
          tone="success"
          icon="delivered"
          onClick={() => onNavigate('closed')}
        />
        <KpiCard
          label="En desarrollo"
          value={totals.in_progress}
          caption={`${plural(totals.scheduled, 'programada', 'programadas')}`}
          tone="in-progress"
          icon="in-progress"
          onClick={() => onNavigate('gantt')}
        />
        <KpiCard
          label="En pruebas"
          value={totals.testing}
          caption="esperan resultado"
          tone="testing"
          icon="testing"
          onClick={() => onNavigate('testing')}
        />
        <KpiCard
          label="Pausados"
          value={totals.paused}
          caption="sin consumir días"
          tone="paused"
          icon="paused"
          onClick={() => onNavigate('gantt')}
        />
        <KpiCard
          label="Atrasados"
          value={totals.overdue}
          caption="pasaron su fecha de fin"
          tone="alert"
          icon="overdue"
          onClick={() => onNavigate('gantt')}
        />
        <KpiCard
          label="Total general"
          value={totals.all}
          caption="sin contar canceladas"
          tone="primary"
          icon="total"
          onClick={() => onNavigate('gantt')}
        />
      </div>
      <button type="button" className="dash-chip" onClick={() => onNavigate('closed')}>
        Canceladas: {formatInt(totals.cancelled)}
      </button>
    </section>
  )
}

function Workload({ data }: { data: DashboardResponse }) {
  if (data.workload.length === 0) return <p className="hint">No hay desarrolladores activos.</p>
  return (
    <>
      <div className="dash-rings">
        {data.workload.map((person) => {
          const state = workloadState(person.active_today, person.limit)
          return (
            <RingGauge
              key={person.id}
              label={person.name}
              value={person.active_today}
              max={person.limit}
              centerText={`${person.active_today}/${person.limit}`}
              tone={state.tone}
              caption={state.caption}
            />
          )
        })}
      </div>
      <div className="visually-hidden dash-sr">
        <table>
          <caption>Tareas activas hoy por desarrollador</caption>
          <thead>
            <tr>
              <th scope="col">Desarrollador</th>
              <th scope="col">Activas hoy</th>
              <th scope="col">Límite</th>
            </tr>
          </thead>
          <tbody>
            {data.workload.map((person) => (
              <tr key={person.id}>
                <th scope="row">{person.name}</th>
                <td>{formatInt(person.active_today)}</td>
                <td>{formatInt(person.limit)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}

function Quality({ data }: { data: DashboardResponse }) {
  const { quality } = data
  const pct = quality.first_pass_pct
  return (
    <div className="dash-quality">
      <RingGauge
        label="Aprobación a la primera"
        value={pct ?? 0}
        max={100}
        centerText={pct === null ? '—' : formatPct(pct)}
        caption={pct === null ? 'Sin pruebas en el periodo' : undefined}
        size={112}
      />
      <dl className="dash-stats">
        <div>
          <dt>Pruebas aprobadas</dt>
          <dd>{formatInt(quality.tests_passed)}</dd>
        </div>
        <div>
          <dt>Pruebas falladas</dt>
          <dd>{formatInt(quality.tests_failed)}</dd>
        </div>
        <div>
          <dt>Días promedio en pruebas</dt>
          <dd>{formatDecimalOrDash(quality.avg_testing_business_days)}</dd>
        </div>
        <div>
          <dt>Ciclo promedio (días hábiles)</dt>
          <dd>{formatDecimalOrDash(quality.avg_cycle_business_days)}</dd>
        </div>
      </dl>
    </div>
  )
}
