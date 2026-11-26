# Revisión de seguridad (H7): OWASP Top 10 2021

Revisión final del MVP, hecha en el hito H7 por tres validadores independientes (revisión de código,
revisión de operación y scripts, y un ataque de caja negra contra el servidor real en modo producción
sobre HTTPS y PostgreSQL), más las pruebas automáticas. Criterio de cierre del hito: **ningún
hallazgo alto abierto**. Las excepciones de dependencias están en `docs/excepciones-seguridad.md`.

## Control por categoría

| OWASP | Control en Flowner | Dónde se prueba |
| --- | --- | --- |
| **A01** Control de acceso | Toda ruta exige sesión salvo `/auth/login` y `/health`; cada ruta comprueba el rol. El desarrollador solo toca lo propio (crear, editar, pausar, pasar a pruebas, registrar resultado); solo el responsable registra la prueba; el líder reasigna. Nunca se borran usuarios; siempre queda un administrador activo. | `test_permissions.py` (recorre todas las rutas), `test_tasks_api.py`, `test_testing_api.py`, `test_h6_hardening.py` |
| **A02** Criptografía | Contraseñas con Argon2id; el token de sesión (256 bits) solo se guarda como SHA-256; cookie `__Host-flowner_session` (Secure, HttpOnly, SameSite=Strict, sin Domain); HTTPS directo con TLS 1.2+ solo con suites AEAD; certificado ECDSA P-256 de una autoridad propia con restricción de nombres. | `test_passwords.py`, `test_h7_prod_serve.py`, `test_h7_prod_certs.py` |
| **A03** Inyección | Todo SQL parametrizado (SQLAlchemy); validación estricta de entradas (sin campos extra, sin caracteres de control, bidi ni invisibles; sin NUL en la consulta); sin `innerHTML` ni `dangerouslySetInnerHTML` en el frontend (React escapa); subprocesos solo con listas de argumentos, nunca por shell. | `test_h5_hardening.py`, `test_h6_hardening.py`, `test_h7_fixa_text.py`, `test_h7_fixa_web.py` |
| **A04** Diseño inseguro | Límites: 3 tareas activas por desarrollador (con bloqueo de fila, probado con hilos reales en PostgreSQL), 30 tareas pausadas, 100 pausas por tarea, 50 pruebas por tarea, 10 sesiones por usuario, tope de cuerpo de 1 MiB (por bytes leídos, también en trozos), límite de uso por usuario autenticado (429). | `tests/pg/test_pg_concurrency.py`, `test_h7_contract_*`, `test_h7_prod_middleware.py` |
| **A05** Configuración | Producción por defecto si falta `APP_ENV`; documentación de la API desactivada; cabeceras CSP estricta (`default-src 'self'`, sin scripts ni estilos en línea), HSTS, `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`, COOP/CORP; sin cabecera `Server`; sin CORS; errores 500 genéricos; la app conecta con un rol de base sin privilegios (`flowner_app`); el arranque se niega a correr si el preflight falla. | `test_h7_contract_web.py`, `test_h7_prod_preflight.py`, `tests/pg/test_pg_roles.py` |
| **A06** Componentes vulnerables | Versiones exactas fijadas; `pip-audit` y `npm audit` en `scripts\check.ps1` (la auditoría de producción nunca admite excepciones; la única aceptada es `picomatch`, herramienta de desarrollo). | `scripts\check.ps1` |
| **A07** Autenticación | Bloqueo de intentos fallidos por pareja (correo, IP), por IP y con un techo por correo, contado antes de verificar Argon2; mensaje idéntico para correo inexistente, inactivo o contraseña errónea; tiempo constante; sesiones con caducidad por inactividad (2 h) y absoluta (12 h); cambiar o restablecer la contraseña, o desactivar al usuario, cierra sus sesiones; CSRF con token por sesión, comprobación de `Origin` y `SameSite=Strict`; política de contraseñas (12 a 128 caracteres, sin contraseñas comunes ni patrones triviales). | `test_auth.py`, `test_h7_fixa_login.py`, `test_h7_fixa_web.py`, `test_h7_fixa_text.py` |
| **A08** Integridad | El registro de auditoría solo se inserta: disparadores que rechazan `UPDATE`, `DELETE` y `TRUNCATE` (SQLite y PostgreSQL) y el rol de la app sin esos privilegios; migraciones solo con Alembic y el rol dueño; el preflight verifica que el rol no pueda tocar `audit_log`; las copias llevan SHA-256 y el estado local guarda el de la última. | `test_audit.py`, `tests/pg/test_pg_audit_triggers.py`, `test_migrations.py` |
| **A09** Registro y monitoreo | `access.log` rotativo (método, ruta sin consulta, estado, tiempo, id de petición, usuario, IP; con la ruta codificada para que no se falsifiquen líneas); auditoría de acciones de negocio, de accesos y de bloqueos de inicio de sesión; nada de contraseñas, cookies, tokens ni cuerpos en los registros; los parámetros SQL no se vuelcan en los errores. Aviso al líder si la copia o la prueba de restauración están vencidas. | `test_h7_prod_middleware.py`, `test_h7_fixa_logging.py`, `test_h7_contract_ops_status.py` |
| **A10** SSRF | La app no hace peticiones salientes (solo el comprobador de salud contra su propia IP, verificando con la autoridad propia). | Revisión de código |

## Cómo se validó el hito

1. Pruebas automáticas: la suite completa corre en SQLite y en PostgreSQL 18 real (`scripts\pg-test.ps1`),
   incluidas las concurrentes con hilos y las de los tres roles.
2. **Validador de código (OWASP):** sin hallazgos altos.
3. **Validador de operación y scripts:** un hallazgo alto (el árbol del proyecto escribible por cualquier
   usuario local, que permitía plantar código que corre con privilegios) y varios medios. Corregidos:
   los scripts de instalación comprueban los permisos del árbol y se niegan; hay un modo
   `-AplicarPermisosArbol`; la guía exige una carpeta dedicada.
4. **Adversario de caja negra** (servidor real, HTTPS, PostgreSQL con el rol sin privilegios): sin
   hallazgos altos. Resistieron: evasión de sesión y de roles, CSRF, IDOR, salto de directorios en
   estáticos, inyecciones, límites bajo concurrencia real, tope de cuerpo, cabeceras y TLS.

### Hallazgos corregidos en la ola de correcciones

- Parámetros SQL (hashes, tokens) en el registro de errores (`hide_parameters` y traza sin parámetros).
- Redirección por barra final que reflejaba el `Host`; mensajes de error en inglés.
- Autoridad propia sin restricción de nombres, clave de la autoridad en el servidor, escritura de claves
  antes de restringir permisos, y sin renovación del certificado del servidor.
- Bloqueo de inicio de sesión a voluntad (ahora por pareja correo+IP con un techo mayor por correo).
- Sin tiempos máximos de lectura de cabeceras; suites TLS 1.2 con CBC; websockets sin uso.
- Copias: ejecutables buscados en el directorio actual, entorno completo heredado por el hijo,
  sesiones dentro de la copia, reloj hacia atrás, copias concurrentes.
- `roles.sql`: contraseñas en el registro del servidor (con `log_statement`), reasignación de
  contraseñas en cada corrida, y quitar `SUPERUSER` a un rol existente.
- Scripts: nombres de grupo que fallan en Windows en español (ahora SID), vuelta atrás de
  `update.ps1` en el orden equivocado, cortafuegos que aceptaba subredes públicas, contraseña de URL
  mostrada en pantalla, esperas de arranque (WireGuard y PostgreSQL).
- Contraseñas triviales y caracteres invisibles en títulos y nombres.

## Riesgos aceptados (decisión de Camilo, a revisar en la fase 2)

- Las copias no van cifradas por la aplicación: se exige cifrar el disco externo con BitLocker. El
  `.sha256` junto a la copia detecta corrupción, no manipulación.
- Sin MFA: se asume que la VPN (WireGuard) cubre el acceso de red.
- `update.ps1` trae el código con `git pull` sin verificar firmas y no usa hashes de pip ni
  `--ignore-scripts` en npm.
- Las respuestas 400 que genera el propio servidor HTTP (peticiones mal formadas) no llevan las
  cabeceras de seguridad.
- Cualquier desarrollador ve las descripciones de todas las tareas (intencional: es un equipo de cuatro).
- Quien tenga acceso a la VPN puede bloquear 15 minutos a otra persona si supera el techo de 30
  intentos fallidos por correo (con menos, solo bloquea su propio par correo+IP).
- La parte de `secedit` (derechos de inicio de sesión) y la aplicación real de permisos de los
  scripts de Windows no se ejecutaron en esta revisión (cambian el sistema); se verifican en la
  instalación real con `-WhatIf` primero.
