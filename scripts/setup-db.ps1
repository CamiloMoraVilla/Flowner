<#
.SYNOPSIS
    Prepara la base de datos PostgreSQL de Flowner por primera vez: base, tres roles, tablas y archivos de conexión.

.DESCRIPTION
    Se corre UNA vez, con el PostgreSQL que instaló el usuario (por omisión
    C:\Program Files\PostgreSQL\18\bin) y como superusuario de PostgreSQL. Pasos, en este orden:
      0. Comprueba el árbol del proyecto (Assert-ArbolProtegido), que psql.exe exista y esté en una
         carpeta que solo modifiquen los administradores, y que backend\.venv, alembic y
         backend\sql\roles.sql estén. Con -WhatIf solo avisa.
      1. Comprueba la conexión como superusuario y que el servidor sea PostgreSQL 17 o superior
         (hace falta para la collation integrada). SE NIEGA si la base ya existe y tiene tablas: este
         script es solo para una base nueva (para actualizar usa scripts\db-update.ps1). Una base que
         existe pero está vacía se reutiliza solo si ya tiene la collation correcta (si no, se niega).
         También se niega si algún rol ya existe, salvo con -RotarContrasenasDeRolesExistentes.
      2. Crea la base con ENCODING UTF8, TEMPLATE template0, LOCALE_PROVIDER builtin,
         BUILTIN_LOCALE 'C.UTF-8', LC_COLLATE 'C' y LC_CTYPE 'C' (ver backend\sql\README.md: así el
         índice único de clientes pliega mayúsculas y minúsculas también con acentos).
      3. Corre backend\sql\roles.sql con -v set_passwords=1: crea flowner_owner, flowner_app y
         flowner_backup con contraseñas aleatorias de 32 caracteres (url-safe, generadas aquí con
         RandomNumberGenerator), hace dueño de la base y del esquema al rol dueño y deja los permisos
         exactos de cada rol.
      4. Migra con el ROL DUEÑO (backend\.venv\Scripts\python.exe -m alembic upgrade head;
         DATABASE_URL solo existe en el entorno de ese proceso). Así todas las tablas nacen a nombre
         de flowner_owner.
      5. Vuelve a correr roles.sql (sin cambiar contraseñas): tras migrar hay que reaplicar los
         permisos (las tablas nuevas, audit_log incluida, heredan permisos de más hasta entonces).
      6. Comprueba con has_table_privilege() que flowner_app NO puede UPDATE, DELETE, TRUNCATE ni
         TRIGGER sobre audit_log (ni crear objetos, ni editar alembic_version), que flowner_app y
         flowner_backup se conectan con su contraseña y que ninguna tabla es de otro dueño.
      7. Escribe en -EnvDir (por omisión backend\), cada archivo con permisos SOLO para SYSTEM
         (S-1-5-18), Administradores (S-1-5-32-544) y el usuario actual, sin herencia:
           .env          DATABASE_URL del rol flowner_app (conserva el resto de claves, como APP_ENV;
                         antes guarda una copia .env.bak-AAAAMMDD-HHMMSS con los mismos permisos)
           .env.owner    DATABASE_URL del rol dueño (solo para scripts\db-update.ps1)
           .env.backup   BACKUP_PG_URL del rol flowner_backup
           .env.restore  RESTORE_PG_URL del mismo rol
         Las URL son postgresql+psycopg://rol:contraseña@host:puerto/base. Cada archivo se escribe
         primero en un temporal nuevo de la misma carpeta (con los permisos ya cerrados) y solo
         después reemplaza al destino: el original nunca se trunca ni se borra a medias. Escribirlos
         no se confirma aparte: va en el último paso, porque sin ellos las contraseñas se perderían.
         Solo se conservan las 5 copias .env.bak-* más recientes.

    Las contraseñas nunca se imprimen, ni van en la línea de comandos ni en el registro del servidor:
    viajan por variables de entorno del proceso hijo (PGPASSWORD, FLOWNER_*_PASSWORD, DATABASE_URL),
    restauradas en un finally, y la salida de psql y alembic se filtra antes de mostrarse. El script
    solo dice qué archivos escribió. Si las pierdes: roles.sql -v set_passwords=1 las cambia (ver
    backend\sql\README.md) y hay que actualizar esos archivos a mano.

    Con -WhatIf no cambia nada: solo dice qué haría (y, si se le da la contraseña, hace las
    comprobaciones de solo lectura). Sin -WhatIf pide confirmación en cada paso (ConfirmImpact High);
    -Force la omite.

.PARAMETER PgBin
    Carpeta con psql.exe. Por omisión C:\Program Files\PostgreSQL\18\bin.
.PARAMETER PgHost
    Servidor PostgreSQL. Por omisión 127.0.0.1.
.PARAMETER PgPort
    Puerto. Por omisión 5432.
.PARAMETER PgSuperuser
    Superusuario con el que se crea la base y se corre roles.sql. Por omisión postgres.
.PARAMETER DatabaseName
    Nombre de la base de la app (minúsculas, dígitos y guion bajo). Por omisión flowner. Se rechazan
    postgres, template0 y template1.
.PARAMETER OwnerRole
.PARAMETER AppRole
.PARAMETER BackupRole
    Nombres de los tres roles. Por omisión flowner_owner, flowner_app y flowner_backup. Los roles son
    globales del clúster: si ya existen, sus contraseñas se cambian (el script avisa).
.PARAMETER EnvDir
    Carpeta donde se escriben los archivos .env*. Por omisión backend\.
.PARAMETER SuperuserPassword
    Contraseña (SecureString) del superusuario. Si falta se pide por la terminal; el parámetro existe
    para automatizar y para las pruebas.
.PARAMETER Force
    No pide confirmación en cada paso (equivale a -Confirm:$false). Nunca borra nada ni reutiliza una
    base con tablas.
.PARAMETER RotarContrasenasDeRolesExistentes
    Sin este interruptor el script SE NIEGA si alguno de los tres roles ya existe en el clúster (los
    roles son globales y el script les pone contraseñas nuevas). Con él continúa y avisa de que las
    contraseñas de cualquier otra base o aplicación que use esos roles dejarán de funcionar. -Force NO
    lo cubre: hay que pedirlo aparte.
.PARAMETER SoloAvisarPermisos
    Solo para desarrollo y pruebas: los problemas de permisos del árbol del proyecto y de psql.exe se
    muestran como advertencias en lugar de detener el script. En el servidor no se usa.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\setup-db.ps1 -WhatIf
    powershell -ExecutionPolicy Bypass -File scripts\setup-db.ps1
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param(
    [ValidateNotNullOrEmpty()]
    [string] $PgBin = 'C:\Program Files\PostgreSQL\18\bin',

    [ValidatePattern('^[A-Za-z0-9._:-]+\z')]
    [string] $PgHost = '127.0.0.1',

    [ValidateRange(1, 65535)]
    [int] $PgPort = 5432,

    [ValidatePattern('^[A-Za-z_][A-Za-z0-9_]{0,62}\z')]
    [string] $PgSuperuser = 'postgres',

    [ValidatePattern('(?-i)^[a-z_][a-z0-9_]{0,62}\z')]
    [string] $DatabaseName = 'flowner',

    [ValidatePattern('(?-i)^[a-z_][a-z0-9_]{0,62}\z')]
    [string] $OwnerRole = 'flowner_owner',

    [ValidatePattern('(?-i)^[a-z_][a-z0-9_]{0,62}\z')]
    [string] $AppRole = 'flowner_app',

    [ValidatePattern('(?-i)^[a-z_][a-z0-9_]{0,62}\z')]
    [string] $BackupRole = 'flowner_backup',

    [string] $EnvDir,

    [System.Security.SecureString] $SuperuserPassword,

    [switch] $Force,

    [switch] $RotarContrasenasDeRolesExistentes,

    [switch] $SoloAvisarPermisos
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot '_comun.ps1')
. (Join-Path $PSScriptRoot '_db.ps1')

if ($Force -and -not $WhatIfPreference) { $ConfirmPreference = 'None' }

$raiz = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $raiz 'backend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$rolesSql = Join-Path $backend 'sql\roles.sql'
$soloAvisar = [bool] ($WhatIfPreference -or $SoloAvisarPermisos)

function Stop-OAvisar([string] $mensaje) {
    # Un requisito que falta detiene el script; con -WhatIf solo avisa para poder ver el plan completo.
    if ($WhatIfPreference) { Write-Warning $mensaje } else { throw $mensaje }
}

# --- Parámetros coherentes -----------------------------------------------------------------------------
if (@('postgres', 'template0', 'template1') -contains $DatabaseName) {
    throw "'$DatabaseName' es una base del sistema de PostgreSQL: no se usa como base de Flowner (elige otro -DatabaseName, por ejemplo flowner)."
}
if (@($OwnerRole, $AppRole, $BackupRole | Select-Object -Unique).Count -ne 3) {
    throw 'Los tres roles (-OwnerRole, -AppRole y -BackupRole) deben tener nombres distintos.'
}
if (-not $EnvDir) { $EnvDir = $backend }
$carpetaEnv = $PSCmdlet.GetUnresolvedProviderPathFromPSPath($EnvDir)
if (-not (Test-Path -LiteralPath $carpetaEnv -PathType Container)) {
    Stop-OAvisar "No existe la carpeta '$carpetaEnv' (-EnvDir): ahí se escribirían los archivos .env."
}
$archivoEnv = Join-Path $carpetaEnv '.env'
$archivoOwner = Join-Path $carpetaEnv '.env.owner'
$archivoBackup = Join-Path $carpetaEnv '.env.backup'
$archivoRestore = Join-Path $carpetaEnv '.env.restore'

# --- Árbol protegido y herramientas --------------------------------------------------------------------
Assert-ArbolProtegido -Raiz $raiz -SoloAvisar:$soloAvisar

$carpetaPg = $PSCmdlet.GetUnresolvedProviderPathFromPSPath($PgBin)
$psql = Resolve-Herramienta 'psql.exe' (Join-Path $carpetaPg 'psql.exe')
if (-not $psql) {
    Stop-OAvisar ("No se encontró psql.exe en '$carpetaPg'. Instala PostgreSQL (el instalador oficial para Windows) " +
        'o indica la carpeta de sus programas con -PgBin (por ejemplo -PgBin "C:\Program Files\PostgreSQL\18\bin"). ' +
        'Este script no instala PostgreSQL.')
} else {
    Assert-HerramientaSegura -Ruta $psql -SoloAvisar:$soloAvisar
    $versionPsql = Get-VersionPsql -Psql $psql -Directorio $backend
    if ($versionPsql -and $versionPsql -lt 15) {
        Write-Warning "El psql.exe encontrado es de la versión $versionPsql (anterior a la 15): roles.sql usa funciones de psql recientes (\getenv, \if). Usa el psql de PostgreSQL 17 o superior con -PgBin."
    }
}
foreach ($requisito in @($python, $rolesSql, (Join-Path $backend 'alembic.ini'))) {
    if (-not (Test-Path -LiteralPath $requisito -PathType Leaf)) {
        Stop-OAvisar "No se encontró '$requisito'. Crea el entorno del backend (py -3.14 -m venv backend\.venv e instala requirements.txt) antes de preparar la base."
    }
}

# --- Contraseña del superusuario (solo en memoria) ------------------------------------------------------
if (-not $SuperuserPassword -and -not $WhatIfPreference) {
    $SuperuserPassword = Read-Host "Contraseña del superusuario '$PgSuperuser' de PostgreSQL" -AsSecureString
}
$claveSuper = $null
if ($SuperuserPassword) { $claveSuper = ConvertTo-TextoPlano $SuperuserPassword }

function Invoke-Super([string] $base, [string] $sql, [hashtable] $variables = @{}) {
    return (Invoke-Psql -Psql $psql -Servidor $PgHost -Puerto $PgPort -Usuario $PgSuperuser -Base $base `
            -Sql $sql -Variables $variables -Entorno @{ PGPASSWORD = $claveSuper } -Directorio $backend)
}

function Write-Salida($resultado) {
    foreach ($linea in $resultado.Lineas) { if ($linea) { Write-Host "    $linea" } }
}

# --- Comprobaciones de solo lectura ---------------------------------------------------------------------
$baseExiste = $false
$rolesExistentes = @()
if ($psql -and $null -ne $claveSuper) {
    $r = Invoke-Super 'postgres' "SELECT current_setting('server_version_num') || '|' || (SELECT rolsuper::text FROM pg_roles WHERE rolname = current_user);"
    if ($r.Codigo -ne 0) {
        throw ("No se pudo conectar a PostgreSQL en ${PgHost}:$PgPort como '$PgSuperuser'. Comprueba que el servidor esté corriendo, " +
            'que la contraseña sea la correcta y que pg_hba.conf permita la conexión desde esta dirección. ' + ($r.Lineas -join ' '))
    }
    $partes = @(($r.Lineas | Where-Object { $_ } | Select-Object -First 1) -split '\|')
    if ($partes.Count -ne 2 -or $partes[0] -notmatch '^\d+$') { throw "Respuesta inesperada de PostgreSQL al leer su versión: $($r.Lineas -join ' ')" }
    if ([int] $partes[0] -lt 170000) {
        throw "Este script necesita PostgreSQL 17 o superior (collation integrada C.UTF-8); el servidor es la versión $($partes[0])."
    }
    if ($partes[1] -ne 'true') { throw "'$PgSuperuser' no es superusuario: no puede crear la base ni los roles. Usa -PgSuperuser con el superusuario del clúster." }
    Write-Host "Conexión correcta a PostgreSQL en ${PgHost}:$PgPort como '$PgSuperuser' (versión $($partes[0]))."

    $r = Invoke-Super 'postgres' "SELECT datlocprovider::text || '|' || pg_encoding_to_char(encoding) || '|' || datcollate || '|' || datctype || '|' || COALESCE(datlocale, '') FROM pg_database WHERE datname = :'dbname';" @{ dbname = $DatabaseName }
    if ($r.Codigo -ne 0) { throw "No se pudo consultar si la base existe: $($r.Lineas -join ' ')" }
    $fila = @($r.Lineas | Where-Object { $_ } | Select-Object -First 1)
    if ($fila.Count -gt 0) {
        $baseExiste = $true
        $r = Invoke-Super $DatabaseName "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm');"
        if ($r.Codigo -ne 0) { throw "No se pudo leer el contenido de la base '$DatabaseName': $($r.Lineas -join ' ')" }
        $tablas = [int] ($r.Lineas | Where-Object { $_ -match '^\d+$' } | Select-Object -First 1)
        if ($tablas -gt 0) {
            $mensaje = ("La base '$DatabaseName' ya existe y tiene $tablas tabla(s): setup-db.ps1 solo prepara una base nueva y no toca una con datos. " +
                'Para aplicar migraciones usa scripts\db-update.ps1. Si de verdad quieres empezar de cero, comprueba antes que tienes una copia ' +
                "y bórrala tú con DROP DATABASE `"$DatabaseName`" como superusuario.")
            if ($WhatIfPreference) { Write-Warning $mensaje } else { throw $mensaje }
        } else {
            Write-Host "La base '$DatabaseName' ya existe pero está vacía: se reutiliza sin volver a crearla."
            if ($fila[0] -cne 'b|UTF8|C|C|C.UTF-8') {
                $mensaje = ("La base vacía '$DatabaseName' no tiene la collation que exige Flowner (UTF8, proveedor integrado C.UTF-8, LC_COLLATE y LC_CTYPE 'C'; encontrada: $($fila[0])). " +
                    'Con otra collation el índice único de clientes no pliega mayúsculas con acentos. Bórrala tú (DROP DATABASE, está vacía) y vuelve a correr este script para que la cree bien (ver backend\sql\README.md).')
                if ($WhatIfPreference) { Write-Warning $mensaje } else { throw $mensaje }
            }
        }
    }

    $r = Invoke-Super 'postgres' "SELECT rolname FROM pg_roles WHERE rolname IN (:'owner_role', :'app_role', :'backup_role') ORDER BY rolname;" @{ owner_role = $OwnerRole; app_role = $AppRole; backup_role = $BackupRole }
    if ($r.Codigo -ne 0) { throw "No se pudo consultar los roles: $($r.Lineas -join ' ')" }
    $rolesExistentes = @($r.Lineas | Where-Object { $_ })
    if ($rolesExistentes.Count -gt 0) {
        $aviso = "Las contraseñas de los roles $($rolesExistentes -join ', ') se CAMBIARÁN por otras nuevas: la de cualquier otra base o aplicación que use esos roles dejará de funcionar."
        if ($RotarContrasenasDeRolesExistentes) {
            Write-Warning "Ya existen los roles $($rolesExistentes -join ', ') y se seguirá porque se pidió -RotarContrasenasDeRolesExistentes. $aviso"
        } else {
            $mensaje = ("Ya existen en el clúster los roles: $($rolesExistentes -join ', '). Los roles son globales del clúster y este script les pone contraseñas nuevas. $aviso " +
                'Para continuar de todos modos (-Force no lo cubre) agrega -RotarContrasenasDeRolesExistentes, o usa otros nombres con -OwnerRole, -AppRole y -BackupRole.')
            if ($WhatIfPreference) { Write-Warning $mensaje } else { throw $mensaje }
        }
    }
} elseif ($psql) {
    Write-Host 'Sin contraseña del superusuario no se pueden hacer las comprobaciones de solo lectura (-WhatIf).'
}

# --- Preparación (cada paso se confirma; con -WhatIf solo se describe) ------------------------------------
$claves = $null
$rolesAplicados = $false
$archivosEscritos = New-Object System.Collections.Generic.List[string]
$destinoServidor = "${PgHost}:$PgPort"
try {
    # 1. Crear la base
    if ($baseExiste) {
        Write-Host "Paso 1: la base '$DatabaseName' ya existe y está vacía; no se crea."
    } else {
        $sqlCrear = "CREATE DATABASE :`"dbname`" TEMPLATE template0 ENCODING 'UTF8' LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8' LC_COLLATE 'C' LC_CTYPE 'C';"
        $paso = $PSCmdlet.ShouldProcess($destinoServidor, "Crear la base '$DatabaseName' (UTF8, collation integrada C.UTF-8, TEMPLATE template0)")
        if (-not $paso -and -not $WhatIfPreference) { throw 'Cancelado: no se hizo ningún cambio.' }
        if ($paso) {
            $r = Invoke-Super 'postgres' $sqlCrear @{ dbname = $DatabaseName }
            Write-Salida $r
            if ($r.Codigo -ne 0) { throw "No se pudo crear la base '$DatabaseName' (psql terminó con código $($r.Codigo))." }
            $baseExiste = $true
        }
    }

    # 2. Roles (crea los tres con contraseña aleatoria y los deja con sus permisos)
    $paso = $PSCmdlet.ShouldProcess($destinoServidor, "Crear los roles '$OwnerRole', '$AppRole' y '$BackupRole' con contraseñas aleatorias y dejar sus permisos (roles.sql, set_passwords=1)")
    if (-not $paso -and -not $WhatIfPreference) { throw 'Cancelado: la base quedó creada pero sin roles ni tablas.' }
    if ($paso) {
        $claves = @{ Owner = (New-ClaveAleatoria); App = (New-ClaveAleatoria); Backup = (New-ClaveAleatoria) }
        $r = Invoke-RolesSql -Psql $psql -Servidor $PgHost -Puerto $PgPort -Superusuario $PgSuperuser -ClaveSuperusuario $claveSuper `
            -Base $DatabaseName -RolDueno $OwnerRole -RolApp $AppRole -RolCopias $BackupRole -RolesSql $rolesSql -Claves $claves
        Write-Salida $r
        if ($r.Codigo -ne 0) { throw "roles.sql falló (psql terminó con código $($r.Codigo))." }
        $rolesAplicados = $true
    }

    # 3. Migrar con el rol dueño
    $paso = $PSCmdlet.ShouldProcess($DatabaseName, "Crear las tablas con el rol dueño '$OwnerRole' (alembic upgrade head)")
    if (-not $paso -and -not $WhatIfPreference) { throw 'Cancelado: la base y los roles quedaron creados pero sin tablas.' }
    if ($paso) {
        $urlDueno = New-UrlRol -Rol $OwnerRole -Clave $claves.Owner -Servidor $PgHost -Puerto $PgPort -Base $DatabaseName
        $r = Invoke-ProcesoNativo -Ejecutable $python -Argumentos @('-m', 'alembic', 'upgrade', 'head') -Directorio $backend -Entorno @{ DATABASE_URL = $urlDueno }
        Write-Salida $r
        if ($r.Codigo -ne 0) { throw "alembic upgrade head falló (código $($r.Codigo))." }
    }

    # 4. Reaplicar permisos tras migrar (sin cambiar contraseñas), comprobar y guardar los archivos de
    #    conexión. Guardarlos NO es opcional (sin ellos las contraseñas nuevas se perderían), así que va
    #    en el mismo paso y no se confirma aparte.
    $paso = $PSCmdlet.ShouldProcess($DatabaseName, "Volver a aplicar los permisos de los roles tras migrar (roles.sql), comprobar audit_log y escribir .env (rol de la app; copia .env.bak-* si existe), .env.owner, .env.backup y .env.restore en '$carpetaEnv', cada uno con permisos solo para SYSTEM, Administradores y el usuario actual")
    if (-not $paso -and -not $WhatIfPreference) {
        throw ('Cancelado: las tablas quedaron creadas pero los permisos sin reaplicar ni guardar los archivos .env*. Las contraseñas de los roles ya se cambiaron y, sin esos archivos, se perderían: ' +
            'vuelve a correr este script (borrando antes la base y con -RotarContrasenasDeRolesExistentes) o fija otras con roles.sql -v set_passwords=1.')
    }
    if ($paso) {
        $r = Invoke-RolesSql -Psql $psql -Servidor $PgHost -Puerto $PgPort -Superusuario $PgSuperuser -ClaveSuperusuario $claveSuper `
            -Base $DatabaseName -RolDueno $OwnerRole -RolApp $AppRole -RolCopias $BackupRole -RolesSql $rolesSql
        Write-Salida $r
        if ($r.Codigo -ne 0) { throw "roles.sql (tras migrar) falló (psql terminó con código $($r.Codigo))." }
        $problemas = @(Get-ProblemasPermisos -Psql $psql -Servidor $PgHost -Puerto $PgPort -Superusuario $PgSuperuser -ClaveSuperusuario $claveSuper `
                -Base $DatabaseName -RolDueno $OwnerRole -RolApp $AppRole -RolCopias $BackupRole -Directorio $backend)
        if ($problemas.Count -gt 0) {
            throw ("Los permisos de la base no son los esperados; NO se escriben los archivos de conexión. " + ($problemas -join ' '))
        }
        Write-Host "Permisos comprobados: '$AppRole' no puede UPDATE, DELETE, TRUNCATE ni TRIGGER sobre audit_log (solo SELECT e INSERT), no es miembro de ningún rol y los disparadores de audit_log están activos."
        foreach ($conexion in @(@{ Rol = $AppRole; Clave = $claves.App }, @{ Rol = $BackupRole; Clave = $claves.Backup })) {
            if (-not (Test-ConexionRol -Psql $psql -Servidor $PgHost -Puerto $PgPort -Rol $conexion.Rol -Clave $conexion.Clave -Base $DatabaseName -Directorio $backend)) {
                throw "El rol '$($conexion.Rol)' no pudo conectarse a '$DatabaseName' con su contraseña nueva. Revisa pg_hba.conf (ver backend\sql\README.md)."
            }
        }
        Write-Host "Conexión comprobada con '$AppRole' y '$BackupRole'."

        $destinos = @(
            @{ Ruta = $archivoOwner; Nombre = 'DATABASE_URL'; Rol = $OwnerRole; Clave = $claves.Owner; Cabecera = '# Rol dueño: solo para scripts\db-update.ps1 (migraciones). La app y el servicio no lo usan.' },
            @{ Ruta = $archivoBackup; Nombre = 'BACKUP_PG_URL'; Rol = $BackupRole; Clave = $claves.Backup; Cabecera = '# Copias de seguridad (scripts\backup.ps1). Agrega BACKUP_DIR (disco externo) y PG_BIN_DIR.' },
            @{ Ruta = $archivoRestore; Nombre = 'RESTORE_PG_URL'; Rol = $BackupRole; Clave = $claves.Backup; Cabecera = '# Prueba mensual de restauración (scripts\test-restore.ps1). Agrega BACKUP_DIR y PG_BIN_DIR.' },
            @{ Ruta = $archivoEnv; Nombre = 'DATABASE_URL'; Rol = $AppRole; Clave = $claves.App; Cabecera = '# Creado por scripts\setup-db.ps1. Revisa APP_ENV y el resto de claves (modelo en .env.example).' }
        )
        $marca = Get-Date -Format 'yyyyMMdd-HHmmss'
        foreach ($destino in $destinos) {
            $lineas = @()
            if (Test-Path -LiteralPath $destino.Ruta -PathType Leaf) {
                if ($destino.Ruta -eq $archivoEnv) {
                    $copia = "$archivoEnv.bak-$marca"
                    Write-ArchivoSeguro -Ruta $copia -Contenido ([System.IO.File]::ReadAllText($destino.Ruta))
                    $archivosEscritos.Add((Split-Path -Leaf $copia))
                }
                $lineas = @(Get-Content -LiteralPath $destino.Ruta -Encoding UTF8)
            } else {
                $lineas = @($destino.Cabecera)
            }
            $url = New-UrlRol -Rol $destino.Rol -Clave $destino.Clave -Servidor $PgHost -Puerto $PgPort -Base $DatabaseName
            $lineas = @(Set-ClaveEnv -Lineas $lineas -Nombre $destino.Nombre -Valor $url)
            Write-ArchivoSeguro -Ruta $destino.Ruta -Contenido (($lineas -join "`n") + "`n")
            $archivosEscritos.Add((Split-Path -Leaf $destino.Ruta))
        }
        $borradas = @(Remove-CopiasEnvAntiguas -Carpeta $carpetaEnv -Conservar 5)
        Write-Host ''
        Write-Host "Archivos escritos en '$carpetaEnv' (solo SYSTEM, Administradores y tu usuario pueden leerlos):"
        foreach ($nombre in $archivosEscritos) { Write-Host "  - $nombre" }
        if ($borradas.Count -gt 0) { Write-Host "Se borraron $($borradas.Count) copia(s) .env.bak-* antigua(s): solo se conservan las 5 más recientes." }
        Write-Host 'Las contraseñas de los tres roles viven ahí y no se muestran en pantalla.'
        Write-Host "Si las pierdes: corre roles.sql con -v set_passwords=1 (ver backend\sql\README.md) y actualiza esos archivos."
    }
} catch {
    Write-Host ''
    Write-Host "La preparación de la base falló: $($_.Exception.Message)" -ForegroundColor Red
    if ($rolesAplicados) {
        if ($archivosEscritos.Count -gt 0) {
            Write-Warning ("Alcanzaron a escribirse en '$carpetaEnv': $($archivosEscritos -join ', '). Las contraseñas de los roles '$OwnerRole', '$AppRole' y '$BackupRole' ya cambiaron y los archivos que falten NO se escribieron: " +
                'revísalos; si hace falta, fija contraseñas nuevas con roles.sql -v set_passwords=1 y actualiza los archivos a mano (ver backend\sql\README.md).')
        } else {
            Write-Warning ("Los roles '$OwnerRole', '$AppRole' y '$BackupRole' ya existen con contraseñas nuevas que NO se guardaron en ningún archivo. " +
                'Para continuar: borra la base (DROP DATABASE) y vuelve a correr este script (con -RotarContrasenasDeRolesExistentes, que cambiará las contraseñas otra vez), o fija otras con roles.sql -v set_passwords=1.')
        }
    } elseif ($baseExiste) {
        Write-Warning "La base '$DatabaseName' quedó creada. Si quedó incompleta, bórrala (DROP DATABASE) como superusuario y vuelve a correr este script."
    }
    exit 1
}

if ($WhatIfPreference) {
    Write-Host 'Con -WhatIf no se cambió nada.'
    return
}

Write-Host ''
Write-Host 'Resumen' -ForegroundColor Green
Write-Host "  Base:   $DatabaseName en ${PgHost}:$PgPort (UTF8, collation integrada C.UTF-8)"
Write-Host "  Roles:  $OwnerRole (migraciones), $AppRole (la app), $BackupRole (copias y prueba de restauración)"
Write-Host "  Tablas: creadas con 'alembic upgrade head'; audit_log solo admite SELECT e INSERT para '$AppRole'"
Write-Host ''
Write-Host 'Siguientes pasos'
Write-Host '  1. Crea el primer líder, desde backend\ (pide la contraseña por la terminal, sin mostrarla):'
Write-Host '       .venv\Scripts\python.exe -m app.cli create-admin --name "Nombre" --email correo@empresa.co'
Write-Host '     Otros usuarios: python -m app.cli create-user, reset-password y set-active.'
Write-Host '  2. Revisa backend\.env: APP_ENV=production, BIND_HOST, certificados (python -m app.ops.certs).'
Write-Host '  3. En backend\.env.backup y backend\.env.restore agrega BACKUP_DIR (disco externo) y PG_BIN_DIR.'
Write-Host '  4. Los .env, .env.backup y .env.restore NUEVOS solo los pueden leer SYSTEM, los administradores y tu usuario: flowner-svc NO los puede leer'
Write-Host '     hasta que corras scripts\create-service-user.ps1 -AplicarPermisosArbol (primero con -WhatIf), que le devuelve la lectura. Sin eso el servicio y las copias no arrancan.'
Write-Host '  5. Para actualizar la base más adelante usa scripts\db-update.ps1 (lee .env.owner).'
