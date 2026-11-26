-- Roles de PostgreSQL de Flowner (H7). Se corre como superusuario, conectado a la base de la app.
--
--   flowner_owner  Dueño del esquema. Solo para migraciones (`alembic upgrade head`). La app no
--                  debe conectarse con él: el preflight de producción se niega a arrancar si el
--                  rol conectado es dueño de las tablas.
--   flowner_app    Lo que usa la app: SELECT/INSERT/UPDATE/DELETE en las tablas, solo
--                  SELECT/INSERT en audit_log, solo SELECT en alembic_version. Sin TRIGGER, sin
--                  TRUNCATE, sin DDL y sin ser dueño de nada: no puede desactivar los
--                  disparadores que protegen audit_log ni tocar sus filas.
--   flowner_backup Copias de seguridad y prueba mensual de restauración. Lo usan `BACKUP_PG_URL`
--                  (pg_dump de la copia diaria) y `RESTORE_PG_URL` (la prueba mensual, que crea y
--                  borra su base temporal `flowner_restoretest_*`). LOGIN, CREATEDB y miembro de
--                  pg_read_all_data (lee todo, para pg_dump); sin permisos de escritura en las
--                  tablas de la app, sin SUPERUSER, sin ser dueño de nada de la app: no puede
--                  UPDATE/DELETE/TRUNCATE en audit_log ni borrar sus tablas ni su base.
--
-- Uso (las contraseñas van en variables de entorno, nunca en la línea de comandos ni en archivos):
--
--   $env:FLOWNER_OWNER_PASSWORD = '...'      # no se imprime ni se guarda
--   $env:FLOWNER_APP_PASSWORD   = '...'
--   $env:FLOWNER_BACKUP_PASSWORD = '...'
--   psql -h 127.0.0.1 -p 5432 -U <superusuario> -d <base> -v ON_ERROR_STOP=1 `
--        -v dbname=flowner -f backend\sql\roles.sql
--
-- Contraseñas. Fijar contraseñas y reaplicar permisos son dos cosas distintas:
--   * Un rol que NO existe se crea con la contraseña de su variable de entorno; si falta, el
--     script se niega (no crea roles sin contraseña).
--   * Un rol que YA existe conserva su contraseña: volver a correr el script después de cada
--     migración solo reaplica permisos y no necesita las variables.
--   * `-v set_passwords=1` cambia las contraseñas de los tres roles (exige las tres variables).
--
-- Cuando se niega (SUPERUSER, faltan contraseñas, otra base...) termina con código distinto de 0\n-- (ON_ERROR_STOP) y no cambia nada. El script se niega si alguno de los tres roles ya existe y es\n-- SUPERUSER: no le quita el atributo
-- (hacerlo a ciegas podría dejar el clúster sin superusuario o romper otra aplicación).
--
-- La sesión corre con log_statement = 'none' y sin registrar sentencias fallidas: las contraseñas
-- viajan dentro de `CREATE/ALTER ROLE` y no deben quedar en el registro del servidor.
--
-- Variables opcionales de psql: owner_role (por defecto flowner_owner), app_role (flowner_app),
-- backup_role (flowner_backup).
-- La base debe existir ya (`CREATE DATABASE flowner`) y `-d` debe ser esa misma base.
--
-- Orden recomendado: 1) crear la base, 2) migrar (`alembic upgrade head` con el dueño; la primera
-- vez puede ser con el superusuario, este script reasigna el dueño de lo que encuentre), 3) este
-- script. Es idempotente: vuelve a correrlo después de CADA migración. Las tablas nuevas que cree
-- flowner_owner heredan permisos de lectura/escritura para flowner_app por ALTER DEFAULT
-- PRIVILEGES, incluida audit_log si una migración la recreara: este script revoca otra vez lo que
-- sobra. Restaurar una copia con `pg_restore --no-owner --no-privileges` deja las tablas a nombre
-- de quien restaura: hay que volver a correr este script (reasigna el dueño).

\set ON_ERROR_STOP on

\if :{?owner_role}
\else
  \set owner_role flowner_owner
\endif
\if :{?app_role}
\else
  \set app_role flowner_app
\endif
\if :{?backup_role}
\else
  \set backup_role flowner_backup
\endif
\if :{?dbname}
\else
  \echo 'Falta -v dbname=<base de la app>.'
  DO $$ BEGIN RAISE EXCEPTION 'roles.sql se niega (ver el mensaje anterior); no se cambió nada.'; END $$;
\endif

-- Nada de lo que sigue (y menos las contraseñas) debe quedar en el registro del servidor. Si el
-- usuario con que se corre no puede cambiar estos parámetros (no es superusuario), el script falla
-- aquí, antes de tocar nada.
SET log_statement = 'none';
SET log_min_duration_statement = -1;
SET log_min_error_statement = 'panic';
SET password_encryption = 'scram-sha-256';

\if :{?set_passwords}
\else
  \set set_passwords 0
\endif
SELECT lower(:'set_passwords') IN ('1', 'true', 'on', 'yes', 't') AS want_passwords \gset

\set owner_password ''
\set app_password ''
\set backup_password ''
\getenv owner_password FLOWNER_OWNER_PASSWORD
\getenv app_password FLOWNER_APP_PASSWORD
\getenv backup_password FLOWNER_BACKUP_PASSWORD

SELECT current_database() = :'dbname' AS right_database \gset
\if :right_database
\else
  \echo 'La conexión no es a la base indicada en dbname.'
  DO $$ BEGIN RAISE EXCEPTION 'roles.sql se niega (ver el mensaje anterior); no se cambió nada.'; END $$;
\endif

-- Un rol existente con SUPERUSER no se toca.
SELECT string_agg(rolname, ', ') AS superuser_roles
  FROM pg_roles
 WHERE rolname IN (:'owner_role', :'app_role', :'backup_role') AND rolsuper \gset
\if :{?superuser_roles}
  \echo 'Se niega: ya existe y es SUPERUSER:' :superuser_roles '. Usa otros nombres de rol (-v owner_role=... -v app_role=... -v backup_role=...) o quítale el atributo tú mismo si de verdad lo quieres.'
  DO $$ BEGIN RAISE EXCEPTION 'roles.sql se niega (ver el mensaje anterior); no se cambió nada.'; END $$;
\endif

-- ¿Falta alguna contraseña que haga falta? Hace falta la de los roles nuevos y, con
-- set_passwords=1, la de los tres.
SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = :'owner_role') AS owner_exists,
       EXISTS (SELECT FROM pg_roles WHERE rolname = :'app_role') AS app_exists,
       EXISTS (SELECT FROM pg_roles WHERE rolname = :'backup_role') AS backup_exists \gset
SELECT ((:'want_passwords'::boolean OR NOT :'owner_exists'::boolean) AND :'owner_password' = '')
    OR ((:'want_passwords'::boolean OR NOT :'app_exists'::boolean) AND :'app_password' = '')
    OR ((:'want_passwords'::boolean OR NOT :'backup_exists'::boolean) AND :'backup_password' = '') AS missing_password \gset
\if :missing_password
  \echo 'Faltan las variables de entorno FLOWNER_OWNER_PASSWORD, FLOWNER_APP_PASSWORD y/o FLOWNER_BACKUP_PASSWORD (hacen falta para los roles que se crean y con -v set_passwords=1).'
  DO $$ BEGIN RAISE EXCEPTION 'roles.sql se niega (ver el mensaje anterior); no se cambió nada.'; END $$;
\endif

BEGIN;

-- Roles: los que no existen se crean (con su contraseña) y a todos se les dejan los atributos justos.
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'owner_role', :'owner_password')
 WHERE NOT :'owner_exists'::boolean \gexec
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'app_role', :'app_password')
 WHERE NOT :'app_exists'::boolean \gexec
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'backup_role', :'backup_password')
 WHERE NOT :'backup_exists'::boolean \gexec

SELECT format('ALTER ROLE %I LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', r.name)
  FROM (VALUES (:'owner_role'), (:'app_role')) AS r(name) \gexec
SELECT format('ALTER ROLE %I LOGIN INHERIT NOSUPERUSER CREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', :'backup_role') \gexec
-- Membresías: la app no es miembro de ningún rol y copias solo de pg_read_all_data (cualquier otra,
-- por ejemplo un rol con permisos de escritura, se revoca; se quita con el otorgante que la dio).
SELECT format('REVOKE %I FROM %I GRANTED BY %I CASCADE', r.rolname, m.rolname, g.rolname)
  FROM pg_auth_members am
  JOIN pg_roles r ON r.oid = am.roleid
  JOIN pg_roles m ON m.oid = am.member
  JOIN pg_roles g ON g.oid = am.grantor
 WHERE m.rolname IN (:'app_role', :'backup_role')
   AND NOT (m.rolname = :'backup_role' AND r.rolname = 'pg_read_all_data') \gexec
SELECT format('GRANT pg_read_all_data TO %I', :'backup_role') \gexec

-- Cambio de contraseñas: solo con -v set_passwords=1.
\if :want_passwords
  SELECT format('ALTER ROLE %I PASSWORD %L', r.name, r.pw)
    FROM (VALUES (:'owner_role', :'owner_password'), (:'app_role', :'app_password'),
                 (:'backup_role', :'backup_password')) AS r(name, pw) \gexec
\endif

-- Base: solo estos tres roles se conectan; el dueño de la base es flowner_owner.
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'dbname') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I, %I, %I', :'dbname', :'owner_role', :'app_role',
              :'backup_role') \gexec
SELECT format('ALTER DATABASE %I OWNER TO %I', :'dbname', :'owner_role') \gexec

-- Esquema public: el dueño crea objetos; la app solo los usa. Nadie más crea nada.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
SELECT format('ALTER SCHEMA public OWNER TO %I', :'owner_role') \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'app_role') \gexec

-- Lo que ya exista (tablas, secuencias, funciones, vistas) pasa a ser del dueño.
SELECT format('ALTER %s %I.%I OWNER TO %I',
              CASE c.relkind WHEN 'r' THEN 'TABLE' WHEN 'p' THEN 'TABLE' WHEN 'S' THEN 'SEQUENCE'
                             WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW' END,
              n.nspname, c.relname, :'owner_role')
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'public'
   AND c.relkind IN ('r', 'p', 'S', 'v', 'm')
   AND NOT EXISTS (SELECT 1 FROM pg_depend d
                    WHERE d.objid = c.oid AND d.deptype IN ('a', 'i'))  -- las de columnas serial/identity siguen a su tabla
   AND pg_get_userbyid(c.relowner) <> :'owner_role' \gexec
SELECT format('ALTER FUNCTION %s OWNER TO %I', p.oid::regprocedure, :'owner_role')
  FROM pg_proc p
  JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE n.nspname = 'public'
   AND pg_get_userbyid(p.proowner) <> :'owner_role' \gexec

-- Permisos de la app sobre lo existente: se parte de cero y se concede lo justo.
SELECT format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, %I, %I', :'app_role', :'backup_role') \gexec
SELECT format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, %I, %I', :'app_role', :'backup_role') \gexec
SELECT format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC, %I, %I', :'app_role', :'backup_role') \gexec
SELECT format('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO %I', :'app_role') \gexec
SELECT format('GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO %I', :'app_role') \gexec

-- Excepciones: el registro de auditoría es de solo inserción y la versión de migración, de solo lectura.
SELECT format('REVOKE ALL ON audit_log FROM %I', :'app_role')
 WHERE to_regclass('public.audit_log') IS NOT NULL \gexec
SELECT format('GRANT SELECT, INSERT ON audit_log TO %I', :'app_role')
 WHERE to_regclass('public.audit_log') IS NOT NULL \gexec
SELECT format('REVOKE ALL ON alembic_version FROM %I', :'app_role')
 WHERE to_regclass('public.alembic_version') IS NOT NULL \gexec
SELECT format('GRANT SELECT ON alembic_version TO %I', :'app_role')
 WHERE to_regclass('public.alembic_version') IS NOT NULL \gexec

-- Tablas y secuencias futuras (migraciones que corre el dueño): lectura/escritura para la app.
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I',
              :'owner_role', :'app_role') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I',
              :'owner_role', :'app_role') \gexec
SELECT format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC',
              :'owner_role') \gexec

COMMIT;

\echo Roles listos: dueño :owner_role, app :app_role, copias :backup_role.
