# Flowner

Aplicación web para planificar el trabajo de un equipo de 4 desarrolladores, con un Gantt por desarrollador. Los documentos de referencia están en [docs/README.md](docs/README.md) y las reglas del proyecto en [CLAUDE.md](CLAUDE.md).

## Requisitos

- Python 3.14 (`py -3.14 --version`)
- Node.js LTS (`node --version`)
- git

## Instalación

Backend:

```powershell
cd backend
py -3.14 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

Base de datos y primer usuario (el líder), desde `backend`:

```powershell
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m app.cli create-admin --name "Tu nombre" --email tucorreo@empresa.co
```

El segundo comando pide la contraseña (mínimo 12 caracteres) sin mostrarla. Los demás usuarios se crean con `.venv\Scripts\python.exe -m app.cli create-user --name "Ana" --email ana@empresa.co` (también `reset-password` y `set-active`); la API sigue disponible en desarrollo.

Frontend:

```powershell
cd frontend
npm install
```

## Correr en desarrollo

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

- API: http://127.0.0.1:8000/docs
- Interfaz: http://localhost:5173 (las llamadas a `/api/...` llegan al backend como `/...`)

## Ver la aplicación (pantallas desde H5)

1. Desde `backend`, con una base nueva: `.venv\Scripts\python.exe -m alembic upgrade head` y luego `.venv\Scripts\python.exe -m app.cli seed-demo` (borra antes `backend\flowner.db` si ya tenías una).
2. Arranca todo con `powershell -ExecutionPolicy Bypass -File scripts\dev.ps1` y abre http://localhost:5173.
3. Entra con `lider@demo.co` (o `ana@demo.co`, `bruno@demo.co`, `carla@demo.co`) y la contraseña que imprimió `seed-demo`.
4. Con el líder: «Nueva tarea» (el formulario muestra el fin calculado y avisa si ya hay 3 tareas ese día), pulsa una barra del Gantt para ver el detalle, pausar o retomar, y la pestaña «Clientes». Con un desarrollador solo se puede crear y editar lo propio.
5. Pestaña «Pruebas»: `seed-demo` deja tres Bots esperando prueba (de Ana, Bruno y Carla). Entra con uno de ellos y registra «Aprobada» (cierra la tarea) o «Fallida» con los días de corrección (vuelve al Gantt como Fix). Para pasar una tarea propia a pruebas, ábrela desde el Gantt y pulsa «Pasar a pruebas». Solo el responsable registra el resultado.
6. Usa un navegador de escritorio (1024 px o más). Las pruebas del frontend: `npm test` en `frontend`.

## Probar la API directamente

La documentación interactiva de la API sigue disponible.

1. Desde `backend`, con una base nueva: `.venv\Scripts\python.exe -m alembic upgrade head` y luego `.venv\Scripts\python.exe -m app.cli seed-demo`. El segundo comando carga un líder, tres desarrolladores, clientes y tareas de ejemplo, e imprime los correos y la contraseña de demostración (solo corre en desarrollo y en una base sin usuarios).
2. Arranca el backend con `scripts\dev.ps1` y abre http://127.0.0.1:8000/docs.
3. En `POST /auth/login` pulsa «Try it out» con `lider@demo.co` y la contraseña impresa. La respuesta trae `csrf_token`: cópialo.
4. Los `GET` ya funcionan (`/tasks`, `/clients`, `/users`, `/audit`). En los `POST` y `PATCH` pega el `csrf_token` en el campo `X-CSRF-Token`.
5. Para ver el límite de 3: Ana ya tiene tres tareas simultáneas; crea una cuarta con `POST /tasks` para ella (`assignee_id` de Ana) y recibirás el 409 con el día.

6. Para ver las pausas: Bruno tiene «Bot de reportes» pausada y Carla tiene «Bot de nómina» con una pausa ya cerrada; cada tarea muestra sus `pauses` y `paused_business_days`. Entra como `bruno@demo.co` y usa `POST /tasks/{id}/resume` (sin cuerpo = hoy) con el id de esa tarea: el fin se recalcula y el contador queda registrado. `POST /tasks/{id}/pause` pausa una tarea En desarrollo.

Para empezar de cero, borra `backend\flowner.db` y repite el paso 1.

## Revisar antes de cerrar un hito

```powershell
powershell -ExecutionPolicy Bypass -File scripts\check.ps1
```

Corre pruebas, estilo y revisiones de seguridad del backend y del frontend.

## Base de datos real (PostgreSQL instalado en tu equipo)

Por defecto la app guarda en SQLite (`backend\flowner.db`). Para usar una base PostgreSQL real:

1. Instala PostgreSQL 18 (instalador oficial de EnterpriseDB, como administrador; «PostgreSQL Server» y «Command Line Tools»; puerto 5432) y guarda la contraseña del usuario `postgres`.
2. Crea la base, los tres roles y los archivos de conexión (pide la contraseña de `postgres` por la terminal). Estando en una carpeta de desarrollo (no una carpeta dedicada y protegida) hay que añadir `-SoloAvisarPermisos`:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\setup-db.ps1 -SoloAvisarPermisos -WhatIf
   powershell -ExecutionPolicy Bypass -File scripts\setup-db.ps1 -SoloAvisarPermisos
   ```
3. Crea tu usuario líder (desde `backend`): `.venv\Scripts\python.exe -m app.cli create-admin --name "Tu nombre" --email tucorreo@empresa.co` (o `seed-demo` si quieres datos de ejemplo).
4. Arranca con `scripts\dev.ps1` como siempre; la app ya usa PostgreSQL. Cuando haya migraciones nuevas: `powershell -ExecutionPolicy Bypass -File scripts\db-update.ps1 -SoloAvisarPermisos`.

Más detalle en [docs/operacion.md](docs/operacion.md).

## Probar contra PostgreSQL

Las pruebas corren por defecto en SQLite. Para correrlas en PostgreSQL real hay un PostgreSQL portátil (no se instala nada; carpeta `tools\`, ignorada por git):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\pg-test.ps1 -Start
powershell -ExecutionPolicy Bypass -File scripts\pg-test.ps1 -Status
& scripts\pg-test.ps1 -Run          # suite completa con FLOWNER_TEST_DATABASE_URL
powershell -ExecutionPolicy Bypass -File scripts\pg-test.ps1 -Stop
```

## Producción (demo segura)

Instalación, VPN (WireGuard), HTTPS, copias de seguridad y restauración: [docs/operacion.md](docs/operacion.md). Revisión de seguridad (OWASP Top 10) y riesgos aceptados: [docs/seguridad.md](docs/seguridad.md). Los scripts que cambian el sistema (`create-service-user`, `install-service`, `firewall`, `schedule-backups`, `update`) aceptan `-WhatIf`; úsalo siempre primero.

## Dependencias

Las versiones exactas están fijadas en `backend/requirements.txt` (producción) y `backend/requirements-dev.txt` (desarrollo). Para actualizarlas, se cambian los archivos `.in`, se reinstala en un entorno limpio y se vuelve a congelar con `pip freeze`.
