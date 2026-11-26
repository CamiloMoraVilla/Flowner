# Flowner

Aplicación web para planificar el trabajo de un equipo de 4 desarrolladores (líder incluido). Reemplaza a Planner con un Gantt por desarrollador. Idioma de la interfaz y de los mensajes: español. Código y nombres técnicos: inglés.

## Documentos de referencia

- Levantamiento de requerimientos: https://claude.ai/artifact/2gDDEWzjWQiwwK93NjMN8J
- Diseño técnico: https://claude.ai/artifact/MXEKtbBcWrsQUPrYPgUoLi

Si el código contradice esos documentos, se pregunta antes de seguir. Los cambios de alcance se registran primero en el levantamiento.

## Stack

- Backend: Python 3.14, FastAPI, SQLAlchemy, Alembic. Pruebas con pytest; estilo con ruff; seguridad con bandit y pip-audit. Se fijan versiones exactas en `requirements.txt`; al 2026-11-13 pip resuelve para 3.14 SQLAlchemy 2.1, FastAPI 0.162 y Pydantic 2.14, todos con ruedas binarias para Windows.
- Frontend: React con TypeScript. El Gantt se dibuja a medida con SVG, sin librería de Gantt.
- Base de datos: SQLite en desarrollo y PostgreSQL en el servidor. Las migraciones son siempre Alembic.
- Festivos de Colombia: librería `holidays` (país `CO`), solo en el backend.

## Reglas de negocio que no se rompen

- Día hábil = lunes a viernes sin festivos de Colombia.
- Tipos de tarea: **Bot**, **Migración** y **Fix** (valores `bot`, `migration`, `fix`). Bot y Migración se definen por categoría 1, 2, 3 o 4, que equivalen a 3, 6, 9 y 12 días hábiles de desarrollo (la misma tabla para los dos). Los Fix indican sus días a mano y no usan categoría. El tipo no se cambia después de crear la tarea.
- El día de inicio cuenta como el primer día. Si cae en día no hábil, la tarea empieza el siguiente día hábil.
- Las pausas no consumen días de desarrollo: la fecha de fin se recalcula. Pausar y retomar puede ocurrir varias veces; el contador suma días hábiles pausados.
- Un desarrollador no puede tener más de 3 tareas activas el mismo día. Las pausadas y las que están en pruebas no cuentan. La app impide una cuarta (HTTP 409 con el día en conflicto).
- La fecha de fin solo se calcula en el backend (`services/scheduling.py`); el frontend nunca recalcula fechas.
- Estados de la tarea: Programada, En desarrollo, Pausada, En pruebas, Cerrada. Una tarea en pruebas sale del Gantt y aparece en el tablero de pruebas.
- Además del cambio automático por fechas, **solo el líder** puede cambiar el estado a mano (`POST /tasks/{id}/set-status`, motivo obligatorio y auditado; el backend recalcula fechas y revalida el límite de 3; la fecha de efecto es hoy o pasada): Programada → En desarrollo («Iniciar ya»); Programada, En desarrollo o Pausada → Cerrada; En desarrollo → En pruebas (aunque no sea el responsable); En pruebas → En desarrollo (la prueba abierta queda `cancelled`) o → Cerrada; Cerrada → En desarrollo como Fix de reapertura con los días que indique. Pausar y retomar siguen como siempre. Registrar el resultado de una prueba sigue siendo solo del responsable.
- El desarrollador responsable pasa su tarea a pruebas y registra el resultado. Los días en pruebas son hábiles. Si la prueba falla, la tarea vuelve al Gantt como Fix de corrección con los días que indique el desarrollador a mano (sin categoría ni pausas anteriores, que quedan en el historial de la prueba y en la auditoría). Si el responsable no está, el líder puede reasignar una tarea en pruebas.
- Roles: el líder (administrador) crea clientes y crea y asigna tareas a cualquiera; cada desarrollador solo crea tareas para sí mismo.
- Cambiar la categoría de una tarea en curso está permitido y recalcula la fecha de fin sobre los días ya trabajados.
- Una tarea que llega a su fecha de fin sin pasar a pruebas sigue En desarrollo y se marca como atrasada.
- Alcance del MVP: solo tareas con cliente (sin proyectos), Gantt, categorías, calendario, pausas, límite de 3, tablero de pruebas, lista de tareas cerradas y un dashboard (totales, porcentajes por cliente y por responsable, entregas por semana, tareas abiertas por tipo (Bot, Migración, Fix), carga del equipo y calidad de pruebas; lo ve todo el equipo) y un aviso al ingresar con las tareas por vencer. Kanban y vista acumulada son fase 2.
- Toda tarea Cerrada tiene fecha de cierre (`closed_on`) y resultado (`closed_outcome`): `delivered` (aprobada en pruebas o entregada sin pruebas) o `cancelled`. Las canceladas no cuentan como entregadas en el dashboard. Reabrir las borra. Las cifras y los periodos del dashboard se calculan solo en el backend.
- Interfaz: tema azul marino oscuro por defecto con interruptor a claro (`data-theme` en `<html>`), barra lateral de navegación y ruta por `#/…`; todo color sale de `styles/tokens.css` con contraste AA; gráficas propias en SVG (sin librerías de gráficas ni de iconos, sin fuentes externas por la CSP). Un solo color por estado en toda la app (tokens `--status-*`): Programada azul, En desarrollo amarillo, Pausada gris, En pruebas violeta, Entregada verde, Cancelada rosa apagado; el atraso va en rojo con rayado. En el Gantt el color de la barra dice el estado y un glifo SVG propio dice el tipo (Bot, Migración, Fix); el color nunca es el único indicador. Las tarjetas de cifras del dashboard son de «vidrio» con el color de su estado (sin relleno sólido). Al ingresar, cada persona ve un aviso abajo a la derecha (se oculta solo a los 12 s) con sus tareas En desarrollo atrasadas o que vencen en hoy o en los próximos 2 días hábiles; el líder ve las de todos (`GET /dashboard/due-soon`, calculado solo en el backend).

## Seguridad

- Nunca guardar contraseñas en texto plano; usar hash fuerte (Argon2).
- Toda ruta, salvo el login y `/health` (que solo devuelve `{"status": "ok"}`), exige sesión y comprueba el rol (las rutas de la propia sesión, como `/auth/me`, solo exigen sesión). `tests/test_permissions.py` recorre las rutas y falla si una nueva no declara la sesión.
- Secretos solo en variables de entorno y `.env`; nunca en el repositorio.
- El registro de auditoría solo se inserta, nunca se edita ni se borra.
- Acceso al servidor solo por VPN (WireGuard, `10.8.0.1`); no abrir puertos del router. HTTPS directo con uvicorn (`python -m app.ops.serve`), certificado propio con la clave de la autoridad fuera del servidor. Ver `docs/operacion.md` (instalación y uso) y `docs/seguridad.md` (OWASP y riesgos aceptados).
- Producción: PostgreSQL con tres roles (`flowner_owner` migra, `flowner_app` usa la app con solo SELECT/INSERT en `audit_log`, `flowner_backup` copia); `backend\sql\roles.sql` se vuelve a correr tras cada migración o restauración; `python -m app.ops.preflight` debe pasar antes de arrancar. La app se instala en una carpeta dedicada (por ejemplo `C:\Flowner`) con permisos propios; los scripts de instalación se niegan si el árbol es escribible por todos. Los scripts que cambian el sistema (`create-service-user`, `install-service`, `firewall`, `schedule-backups`, `update`) se corren primero con `-WhatIf` y solo cuando el usuario lo pida.
- Copias de seguridad diarias de la base de datos, solo a disco externo (`BACKUP_DIR`, nunca la unidad del sistema), con restauración probada una vez al mes (`scripts\test-restore.ps1`); la app avisa al líder si la copia o la prueba están vencidas.
- Cada hito pasa una revisión de seguridad contra el OWASP Top 10 antes de darse por terminado.
- Las auditorías de dependencias (`pip-audit`, `npm audit`) deben quedar limpias. Una excepción solo la acepta Camilo y se anota en `docs/excepciones-seguridad.md` y en la lista de `scripts\check.ps1`; la auditoría de producción (`npm audit --omit=dev`) nunca admite excepciones. Hoy hay una aceptada (`picomatch`, herramienta de desarrollo, sin parche).

## Forma de trabajar

- Cada hito empieza en modo plan y se aprueba antes de escribir código (hitos H0 a H7 en el documento de diseño).
- Ningún hito se da por terminado con pruebas fallando.
- No hacer commits ni push sin que el usuario lo pida.
- Las reglas de fechas se prueban primero (`tests/test_workdays.py`, `tests/test_scheduling.py`) y después se construye la interfaz.

## Comandos

Desde la raíz del proyecto, en PowerShell. En una terminal nueva Node ya está en el PATH; en sesiones abiertas antes de instalarlo hay que anteponer `C:\Program Files\nodejs`.

- Arrancar todo en desarrollo: `powershell -ExecutionPolicy Bypass -File scripts\dev.ps1` (API en `http://127.0.0.1:8000/docs`, interfaz en `http://localhost:5173`).
- Revisión completa antes de cerrar un hito: `powershell -ExecutionPolicy Bypass -File scripts\check.ps1` (pytest, ruff, bandit, pip-audit, lint, pruebas y build del frontend, y npm audit).
- Pruebas del frontend: `npm test` en `frontend/` (Vitest + Testing Library). El frontend nunca calcula fechas: todo lo del calendario lo devuelve el backend y `src/format/dates.ts` es el único lugar que crea objetos `Date`, solo para dar formato.
- Datos de demostración para ver la app (solo en desarrollo y con una base nueva): `.venv\Scripts\python.exe -m app.cli seed-demo` desde `backend/`.
- Pruebas del backend: `backend\.venv\Scripts\python.exe -m pytest` desde `backend/`.
- Instalar dependencias del backend: `backend\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`; del frontend: `npm install` en `frontend/`.
- Migraciones (desde `backend/`): aplicar con `.venv\Scripts\python.exe -m alembic upgrade head`; crear una con `.venv\Scripts\python.exe -m alembic revision --autogenerate -m "mensaje"` y revisarla a mano antes de usarla. `tests/test_migrations.py` falla si un modelo cambia sin su migración.
- Pruebas del backend contra PostgreSQL real (portátil en `tools\`, ignorada por git): `scripts\pg-test.ps1 -Start` y luego `-Run` (exporta `FLOWNER_TEST_DATABASE_URL`; sin ella todo corre en SQLite). La suite debe pasar en los dos motores.
- Usuarios (en producción no hay pantalla ni documentación de la API; desde `backend/`): `.venv\Scripts\python.exe -m app.cli create-user --name "Ana" --email ana@empresa.co`, `reset-password --email ...`, `set-active --email ... --inactive`.
- Crear el primer líder (desde `backend/`, después de migrar): `.venv\Scripts\python.exe -m app.cli create-admin --name "Nombre" --email correo@empresa.co`. Pide la contraseña por la terminal, sin mostrarla.
- Entorno del backend: `py -3.14 -m venv backend\.venv`. Configuración local en `backend\.env` (modelo en `backend\.env.example`).
- Las llamadas del frontend a `/api/...` llegan al backend como `/...` (proxy de Vite en desarrollo).
