# Guía de operación de Flowner

Para quien instala y mantiene Flowner en el computador que hace de servidor. Todo se hace en
PowerShell (como administrador cuando se indica). Los scripts que cambian el sistema aceptan
`-WhatIf`: úsalo siempre primero para ver qué haría, sin tocar nada.

## 1. Cómo queda armado

```
 PC de cada compañero ──(túnel WireGuard)──► servidor 10.8.0.1:8443 (HTTPS, Flowner)
                                                  │
                                                  └─► PostgreSQL (solo 127.0.0.1)
                                                  └─► copias diarias ► disco externo
```

- La app se sirve **solo por la VPN** (WireGuard). Nada se publica a internet ni se abre en el router
  para la web. (El único puerto que hace falta en el router es el UDP de WireGuard, y solo si
  alguien se conecta desde fuera de la red local: ver `docs/wireguard/README.md`.)
- Un único proceso (`python -m app.ops.serve`) sirve la interfaz y la API con HTTPS directo, sin
  proxy. Escucha en la IP de la VPN (`BIND_HOST`), nunca en todas las interfaces.
- La base de producción es PostgreSQL, con tres roles: `flowner_owner` (solo migraciones),
  `flowner_app` (lo que usa la app; en `audit_log` solo lee e inserta) y `flowner_backup` (copias).
- Las copias van **solo a un disco externo**; el sistema se niega a copiar al disco del equipo.

## 2. Orden de instalación

1. Carpeta dedicada y permisos (sección 3).
2. Python 3.14 para todos los usuarios y Node.js (solo para compilar la interfaz).
3. PostgreSQL y los tres roles (sección 4: `setup-db.ps1`).
4. WireGuard (`docs/wireguard/README.md`) y la IP de la VPN del servidor (`10.8.0.1`).
5. Certificado propio (sección 5).
6. Configuración `.env` (sección 6).
7. Primer líder y usuarios (sección 7).
8. Usuario del servicio, cortafuegos y tarea de arranque (sección 8).
9. Disco externo y copias (sección 9).

## 3. Carpeta dedicada y permisos

No instales en una carpeta que herede escritura para «Usuarios autenticados» (es lo que pasa con una
carpeta creada en la raíz de `C:\` sin más): cualquier cuenta local podría cambiar el código que
corre con los permisos del servicio. Los scripts de instalación lo comprueban y **se niegan** a
continuar si encuentran el árbol escribible por todos.

```powershell
# Como administrador. Copia o clona el proyecto en C:\Flowner (carpeta nueva y propia).
git clone <repositorio> C:\Flowner        # o copia la carpeta del proyecto
cd C:\Flowner
py -3.14 -m venv backend\.venv            # Python instalado «para todos los usuarios»
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
cd frontend; npm ci; npm run build; cd ..
```

Después de crear el usuario del servicio (sección 8) se aplican los permisos del árbol con
`create-service-user.ps1 -AplicarPermisosArbol`: Administradores y SYSTEM con control total,
`flowner-svc` solo lectura y ejecución, y escritura únicamente en `logs\`.

## 4. PostgreSQL y los roles

1. **Instala PostgreSQL 17 o superior** (instalador oficial para Windows x64; como administrador).
   Componentes: «PostgreSQL Server» y «Command Line Tools». Puerto 5432. Guarda en tu gestor de
   contraseñas la del superusuario `postgres`. En `postgresql.conf`: `listen_addresses = '127.0.0.1'`,
   `password_encryption = scram-sha-256`, `log_statement = 'none'`; en `pg_hba.conf` solo
   `127.0.0.1/32` con `scram-sha-256`. Reinicia el servicio `postgresql-x64-18`.
2. **Crea la base, los tres roles y los archivos de conexión con un solo script** (la primera vez).
   Pide la contraseña de `postgres` por la terminal, sin mostrarla:
   ```powershell
   cd C:\Flowner
   powershell -ExecutionPolicy Bypass -File scripts\setup-db.ps1 -WhatIf
   powershell -ExecutionPolicy Bypass -File scripts\setup-db.ps1
   ```
   El script: crea la base `flowner` con la collation integrada `C.UTF-8` (para que `lower(name)`
   también distinga «Ñandú» de «ñandú»), crea `flowner_owner` (migra), `flowner_app` (usa la app; en
   `audit_log` solo lee e inserta) y `flowner_backup` (copias) con contraseñas aleatorias de 32
   caracteres, migra con el dueño, vuelve a aplicar los permisos, comprueba que la app no pueda tocar
   `audit_log` y escribe, solo con permisos para tu usuario: `backend\.env` (`DATABASE_URL` del rol
   de la app; guarda antes una copia `.env.bak-...`), `backend\.env.owner` (rol dueño, para
   `db-update.ps1`), `.env.backup` y `.env.restore`. **Las contraseñas viven solo en esos archivos**;
   guárdalas también en tu gestor de contraseñas. Se niega si la base ya tiene tablas y si los roles
   ya existen (cambiar sus contraseñas tumbaría otra base: exige `-RotarContrasenasDeRolesExistentes`).
3. **Cada vez que haya migraciones nuevas** (por ejemplo al actualizar), aplica y reaplica permisos con
   el servicio detenido:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\db-update.ps1
   ```
   Aplica `alembic upgrade head` con el rol dueño y vuelve a correr `roles.sql` sin tocar las
   contraseñas (también hay que hacerlo después de cada restauración). Más detalle en
   `backend/sql/README.md`.
4. En el servidor, tras `setup-db.ps1`, corre `create-service-user.ps1 -AplicarPermisosArbol`
   (sección 8) para que `flowner-svc` pueda leer `.env`, `.env.backup` y `.env.restore`.

## 5. Certificado propio (HTTPS)

```powershell
cd C:\Flowner\backend
.venv\Scripts\python.exe -m app.ops.certs --host-ip 10.8.0.1 --ca-key-out D:\llaves-flowner
```

Crea en `certs\` el certificado del servidor (`server.crt`, `server.key`, 1 año) y la autoridad
propia (`flowner-ca.crt`). La clave de la autoridad (`ca-key.pem`) va **fuera del servidor**
(`--ca-key-out`, por ejemplo una memoria USB guardada bajo llave): el arranque se niega a seguir si
la encuentra junto al certificado.

- Reparte `certs\flowner-ca.crt` a cada compañero e instálalo en «Entidades de certificación raíz de
  confianza» de su equipo (doble clic → «Instalar certificado» → «Equipo local» o «Usuario actual»).
  Así el navegador no avisa. La autoridad solo puede certificar la IP de la VPN y los nombres que
  indicaste.
- **Renovación (cada año):** con la clave de la autoridad a la mano,
  `python -m app.ops.certs --renew-server --ca-cert flowner-ca.crt --ca-key ca-key.pem --host-ip 10.8.0.1`
  emite un certificado nuevo del servidor sin cambiar la autoridad: los compañeros no tienen que
  reinstalar nada. El comprobador de arranque avisa cuando faltan menos de 30 días.

## 6. Configuración (`backend\.env`)

```ini
APP_ENV=production
DATABASE_URL=postgresql+psycopg://flowner_app:<contraseña>@127.0.0.1:5432/flowner
BIND_HOST=10.8.0.1
PORT=8443
TLS_CERT_FILE=../certs/server.crt
TLS_KEY_FILE=../certs/server.key
WEB_DIR=../frontend/dist
LOG_DIR=../logs
PG_BIN_DIR=C:\Program Files\PostgreSQL\17\bin
```

El `.env` es lo único con secretos de la app: nunca va al repositorio y `create-service-user.ps1`
lo deja legible solo para `flowner-svc`. Las URL de las copias (`BACKUP_PG_URL`, `RESTORE_PG_URL`)
**no** van aquí sino en `backend\.env.backup` y `backend\.env.restore`, que usan solo las tareas de
copia (así, si alguien vulnera el servicio web, no obtiene el rol que lee toda la base).

Comprobación antes de arrancar: `python -m app.ops.preflight` (en `backend\`) revisa producción,
PostgreSQL con el rol sin privilegios, la IP de escucha, el certificado, la interfaz compilada, la
última migración y que el rol de la app no pueda tocar `audit_log`. Si algo falla, dice qué.

## 7. Primer líder y usuarios

No hay pantalla de usuarios en el MVP; se administran por línea de comandos desde `backend\`
(piden la contraseña sin mostrarla; mínimo 12 caracteres):

```powershell
.venv\Scripts\python.exe -m app.cli create-admin --name "Camilo" --email camilo@empresa.co
.venv\Scripts\python.exe -m app.cli create-user  --name "Ana"    --email ana@empresa.co
.venv\Scripts\python.exe -m app.cli reset-password --email ana@empresa.co      # contraseña olvidada
.venv\Scripts\python.exe -m app.cli set-active --email ana@empresa.co --inactive   # baja (cierra sus sesiones)
```

Nunca se borran usuarios: se desactivan, para conservar su historial. Cuando alguien se va, además
de desactivar su usuario, quita su par en WireGuard (ver `docs/wireguard/README.md`).

## 8. Servicio de Windows (tarea programada), cortafuegos y arranque

Siempre primero con `-WhatIf`.

```powershell
cd C:\Flowner
powershell -ExecutionPolicy Bypass -File scripts\create-service-user.ps1 -AplicarPermisosArbol -WhatIf
powershell -ExecutionPolicy Bypass -File scripts\create-service-user.ps1 -AplicarPermisosArbol
powershell -ExecutionPolicy Bypass -File scripts\firewall.ps1 -BindHost 10.8.0.1 -WhatIf
powershell -ExecutionPolicy Bypass -File scripts\install-service.ps1 -WhatIf
```

- `create-service-user.ps1` crea el usuario local `flowner-svc` (sin permisos de administrador, sin
  inicio de sesión interactivo ni por red), con una contraseña aleatoria que se muestra una sola vez
  (o se guarda cifrada con `-ProtectedPasswordFile`). Anótala en el gestor de contraseñas.
- `firewall.ps1` abre solo TCP 8443 desde la red de WireGuard (`10.8.0.0/24` por defecto) y avisa si
  el cortafuegos de Windows está apagado o si hay otras reglas que abran el puerto.
- `install-service.ps1` registra la tarea «Flowner» al arrancar el equipo, como `flowner-svc`, con
  reintentos. Antes de lanzar el servidor, `serve.ps1` espera a que exista la IP de la VPN y a que
  PostgreSQL responda. Los registros quedan en `logs\` (`access.log` rotativo, sin cuerpos, cookies
  ni contraseñas).
- El Python del entorno virtual debe estar instalado «para todos los usuarios» (no en el perfil de
  una persona) para que `flowner-svc` pueda ejecutarlo.

Abrir la app: `https://10.8.0.1:8443` desde un PC con el túnel activo.

## 9. Copias de seguridad

1. Conecta el **disco externo** y cifra la unidad con BitLocker (las copias llevan los datos y los
   hashes de contraseñas en claro). Crea `backend\.env.backup` con `BACKUP_DIR=E:\copias-flowner`,
   `BACKUP_PG_URL=postgresql+psycopg://flowner_backup:...@127.0.0.1:5432/flowner` y `PG_BIN_DIR`; y
   `backend\.env.restore` con `RESTORE_PG_URL` (el mismo rol `flowner_backup`, que puede crear la
   base temporal de la prueba).
2. Programa las dos tareas: `scripts\schedule-backups.ps1 -WhatIf` y luego sin `-WhatIf`: copia
   diaria a las 02:00 y prueba de restauración el día 1 de cada mes a las 03:00.
3. Qué hace cada copia: archivo `flowner-AAAAMMDD-HHMMSS.dump`, su `.sha256`, verificación del
   archivo y retención de 14 diarias, 8 semanales y 12 mensuales. No incluye sesiones abiertas ni
   intentos de inicio de sesión. Si el disco no está conectado, la copia **falla** (no copia a otro
   sitio) y el líder ve un aviso en la app.
4. **Prueba mensual de restauración** (`scripts\test-restore.ps1`): restaura la última copia en una
   base temporal y comprueba migración al día, protecciones de `audit_log`, claves foráneas y
   conteos; luego la borra. Si no se ha hecho en 35 días, el líder ve el aviso. Guarda la fecha y el
   resultado en `logs\backup-status.json`.
5. **Restaurar de verdad** (si se pierde la base): crea una base nueva y vacía con la collation de la
   sección 4, y ejecuta `scripts\restore.ps1 -File E:\copias-flowner\flowner-....dump -TargetUrl
   <url de la base nueva con el rol dueño>`; después corre `roles.sql` y `alembic upgrade head`
   (si hay migraciones nuevas) y arranca el servicio. Un `.dump` solo se acepta si su `.sha256`
   coincide.

## 10. Actualizar y volver atrás

```powershell
cd C:\Flowner
powershell -ExecutionPolicy Bypass -File scripts\update.ps1 -WhatIf
powershell -ExecutionPolicy Bypass -File scripts\update.ps1
```

Se niega a correr si hay cambios locales sin guardar. Para el servicio, hace una copia, trae el
código, instala dependencias, migra con `flowner_owner`, vuelve a aplicar `roles.sql`, compila la
interfaz, corre el comprobador de arranque, arranca y verifica `/api/health`. Si algo falla después
de migrar, deshace la migración **antes** de devolver el código y vuelve a arrancar la versión
anterior; si el deshacer también falla, te indica la copia para restaurar a mano.

## 11. Si algo falla

| Síntoma | Qué mirar |
| --- | --- |
| No abre `https://10.8.0.1:8443` | ¿El túnel WireGuard está activo? `Test-NetConnection 10.8.0.1 -Port 8443`. ¿La tarea «Flowner» está en ejecución? `logs\serve-arranque.log`. |
| El navegador avisa del certificado | Falta instalar `flowner-ca.crt` en ese PC, o el certificado venció (renovar, sección 5). |
| No arranca | `python -m app.ops.preflight`: cada línea FALLA explica qué corregir. `logs\serve-err.log`. |
| «Demasiados intentos» al entrar | Espera 15 minutos. Es el bloqueo por intentos fallidos (por correo+dirección, por dirección y un tope por correo). |
| Aviso de copia en la app | Disco externo desconectado, copia con más de 36 horas, o prueba de restauración vencida. Revisa `logs\backup-status.json`. |
| Contraseña olvidada | `app.cli reset-password` (sección 7). |

## 12. Lo que sigue siendo tu responsabilidad

- Mantener el cortafuegos de Windows **encendido** y la VPN como única entrada.
- Mantener el sistema operativo, PostgreSQL y Python actualizados; correr `pip-audit` y
  `npm audit` (los hace `scripts\check.ps1`) antes de cada actualización.
- Guardar fuera del servidor la clave de la autoridad (`ca-key.pem`) y las contraseñas de los roles.
- Cifrar el disco externo (BitLocker) y probar la restauración (el sistema te avisa cada mes).
