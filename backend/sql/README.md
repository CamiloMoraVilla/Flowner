# SQL de PostgreSQL

## `roles.sql`

Crea (o actualiza) los **tres roles** del servidor y sus permisos exactos. Se corre como
superusuario, conectado a la base de la app. Las contraseñas llegan por variables de entorno
(`FLOWNER_OWNER_PASSWORD`, `FLOWNER_APP_PASSWORD`, `FLOWNER_BACKUP_PASSWORD`), nunca por la línea de
comandos ni en archivos.

```powershell
$env:FLOWNER_OWNER_PASSWORD  = '...'
$env:FLOWNER_APP_PASSWORD    = '...'
$env:FLOWNER_BACKUP_PASSWORD = '...'
psql -h 127.0.0.1 -p 5432 -U <superusuario> -d flowner -v ON_ERROR_STOP=1 -v dbname=flowner -f backend\sql\roles.sql
```

| Rol | Para qué | Permisos |
| --- | --- | --- |
| `flowner_owner` | Solo migraciones (`alembic upgrade head`) | Dueño de la base, del esquema y de las tablas |
| `flowner_app` | Lo que usa la app (`DATABASE_URL`) | `SELECT/INSERT/UPDATE/DELETE` en las tablas; solo `SELECT/INSERT` en `audit_log`; solo `SELECT` en `alembic_version`; sin `TRIGGER`, `TRUNCATE` ni DDL; no es dueño de nada |
| `flowner_backup` | Copias y prueba mensual de restauración (`BACKUP_PG_URL`, `RESTORE_PG_URL`) | Lee todo (`pg_read_all_data`) y puede crear bases (`CREATEDB`) para la prueba; no escribe en las tablas de la app ni en `audit_log` |

### Contraseñas y permisos son dos cosas distintas

- Un rol que **no existe** se crea con la contraseña de su variable de entorno. Si falta, el script
  se niega (no crea roles sin contraseña) y no cambia nada.
- Un rol que **ya existe** conserva su contraseña: volver a correr el script después de cada
  migración solo reaplica permisos y **no necesita las variables**.
- `-v set_passwords=1` cambia las contraseñas de los tres roles (exige las tres variables).
- Si alguno de los tres roles ya existe y es `SUPERUSER`, el script se niega (termina con código 3,
  no con éxito) y no le quita el atributo (podría ser el superusuario del clúster o de otra
  aplicación). Usa otros nombres con `-v owner_role=... -v app_role=... -v backup_role=...`.
- Deja a los tres roles con `INHERIT` y revoca toda pertenencia a roles de `flowner_app` y de
  `flowner_backup` (salvo `pg_read_all_data` para este último): un rol miembro de `flowner_owner`
  podría, con `SET ROLE`, saltarse las restricciones sobre `audit_log`. `scripts\setup-db.ps1` y
  `scripts\db-update.ps1` lo comprueban después de cada ejecución.
- El script abre la sesión con `log_statement = 'none'` (y sin registrar sentencias fallidas): las
  contraseñas viajan dentro de `CREATE/ALTER ROLE` y no deben quedar en el registro del servidor.
  Lo prueba `tests/pg/test_pg_roles_passwords.py`.

Orden: crear la base, migrar, correr `roles.sql`. **Hay que volver a correrlo después de cada
migración** (es idempotente): las tablas nuevas que cree `flowner_owner` heredan lectura/escritura
para `flowner_app` por `ALTER DEFAULT PRIVILEGES`, y si una migración recreara `audit_log` heredaría
también `UPDATE`/`DELETE` hasta que el script los revoque. Lo mismo tras restaurar una copia con
`pg_restore --no-owner --no-privileges` (las tablas quedan a nombre de quien restaura).

Variables opcionales de `psql`: `owner_role`, `app_role` y `backup_role` cambian los nombres de los
roles (las pruebas usan nombres `flowner_h7fix_...` para no tocar los reales).

### Configuración recomendada del servidor PostgreSQL

El script solo configura lo que es de la base de Flowner. Lo demás es del clúster y se hace una vez
a mano:

- `postgresql.conf`: `listen_addresses = '127.0.0.1'` (la base no se expone a la red),
  `password_encryption = scram-sha-256` y `log_statement = none`.
- `pg_hba.conf`: solo `127.0.0.1/32` con `scram-sha-256`, y solo para la base de Flowner y estos
  roles. Por ejemplo:

  ```
  host  flowner  flowner_owner,flowner_app,flowner_backup  127.0.0.1/32  scram-sha-256
  ```

  Sin ninguna línea `trust`, `md5` ni `0.0.0.0/0`.
- **Conexión a otras bases.** Por defecto PostgreSQL da `CONNECT` a `PUBLIC` en todas las bases
  (`postgres`, `template1`, las de otras aplicaciones): `flowner_app` podría conectarse a ellas.
  `roles.sql` no toca eso (no es de Flowner y podría romper a otros): lo corta `pg_hba.conf` con
  la línea de arriba, o, si el clúster es solo de Flowner, `REVOKE CONNECT ON DATABASE postgres,
  template1 FROM PUBLIC` corrido a mano por quien administra el clúster.

## Collation de la base (`lower(name)` en `clients`)

El índice único `uq_clients_name_lower` usa `lower(name)`. Con la collation `C` (la de `initdb`
sin locale) PostgreSQL solo pliega ASCII: «Ñandú» y «ñandú» no chocan en la base (la app sí los
detecta con `lower()` de Python). Para que la base también lo garantice, créala con el proveedor
integrado de PostgreSQL 17 o superior:

```sql
CREATE DATABASE flowner TEMPLATE template0 ENCODING UTF8
  LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8' LC_COLLATE 'C' LC_CTYPE 'C';
```

`tests/pg/test_pg_indexes.py` comprueba ambos comportamientos.
