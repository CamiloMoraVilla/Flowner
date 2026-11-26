<#
.SYNOPSIS
    Aplica las migraciones de Flowner con el rol dueño y reaplica los permisos de los roles.

.DESCRIPTION
    Es el script del día a día para la base PostgreSQL (la primera vez se usa scripts\setup-db.ps1).
    Pasos, en este orden:
      0. Comprueba el árbol del proyecto (Assert-ArbolProtegido), que psql.exe exista y esté en una
         carpeta que solo modifiquen los administradores, y que backend\.venv y backend\sql\roles.sql
         estén. Con -WhatIf solo avisa.
      1. Lee DATABASE_URL de .env.owner (en -EnvDir; lo creó setup-db.ps1) y comprueba que apunta al
         servidor, base y rol dueño indicados. SE NIEGA, con un mensaje claro, si el archivo falta.
      2. Lee la revisión actual de Alembic y aplica `alembic upgrade head` con el ROL DUEÑO
         (DATABASE_URL solo existe en el entorno de ese proceso, restaurado en un finally).
      3. Vuelve a correr backend\sql\roles.sql como superusuario SIN set_passwords: reaplica permisos
         y no cambia ninguna contraseña de los roles existentes. Hay que hacerlo después de CADA
         migración: las tablas nuevas, audit_log incluida si una migración la recreara, heredan
         permisos de más hasta entonces.
      4. Comprueba con has_table_privilege() que flowner_app NO puede UPDATE, DELETE, TRUNCATE ni
         TRIGGER sobre audit_log (ni crear objetos, ni editar alembic_version).

    Conviene correrlo con el servicio detenido (Stop-ScheduledTask -TaskName Flowner) y volver a
    arrancarlo al terminar: una migración con la app escribiendo puede bloquearse o dejarla con tablas
    a medias, y la app no debe usar la base entre la migración y la reaplicación de permisos.

    No hace copia de seguridad ni vuelve atrás sola: haz antes scripts\backup.ps1 (o usa
    scripts\update.ps1, que hace copia, trae el código y vuelve atrás si algo falla). Si algo falla
    después de migrar, el script indica la revisión anterior para deshacerla con
    `alembic downgrade <revisión>` (con DATABASE_URL del dueño) y, sobre todo, que hay que volver a
    correr roles.sql antes de arrancar la app.

    Las contraseñas (la del superusuario y la del rol dueño dentro de .env.owner) nunca se imprimen ni
    van en la línea de comandos: viajan por variables de entorno del proceso hijo (PGPASSWORD,
    DATABASE_URL) y la salida de psql y alembic se filtra antes de mostrarse.
    Con -WhatIf no cambia nada: solo dice qué haría.

.PARAMETER PgBin
    Carpeta con psql.exe. Por omisión C:\Program Files\PostgreSQL\18\bin.
.PARAMETER PgHost
    Servidor PostgreSQL. Por omisión 127.0.0.1.
.PARAMETER PgPort
    Puerto. Por omisión 5432.
.PARAMETER PgSuperuser
    Superusuario con el que se corre roles.sql. Por omisión postgres.
.PARAMETER DatabaseName
    Base de la app. Por omisión flowner. Se rechazan postgres, template0 y template1.
.PARAMETER OwnerRole
.PARAMETER AppRole
.PARAMETER BackupRole
    Nombres de los tres roles. Por omisión flowner_owner, flowner_app y flowner_backup.
.PARAMETER EnvDir
    Carpeta donde está .env.owner. Por omisión backend\.
.PARAMETER SuperuserPassword
    Contraseña (SecureString) del superusuario. Si falta se pide por la terminal; el parámetro existe
    para automatizar y para las pruebas.
.PARAMETER Force
    No pide confirmación en cada paso (equivale a -Confirm:$false).
.PARAMETER SoloAvisarPermisos
    Solo para desarrollo y pruebas: los problemas de permisos del árbol del proyecto y de psql.exe se
    muestran como advertencias en lugar de detener el script. En el servidor no se usa.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\db-update.ps1 -WhatIf
    powershell -ExecutionPolicy Bypass -File scripts\db-update.ps1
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

function Write-Salida($resultado) {
    foreach ($linea in $resultado.Lineas) { if ($linea) { Write-Host "    $linea" } }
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
$archivoOwner = Join-Path $carpetaEnv '.env.owner'

# --- Árbol protegido y herramientas --------------------------------------------------------------------
Assert-ArbolProtegido -Raiz $raiz -SoloAvisar:$soloAvisar

$carpetaPg = $PSCmdlet.GetUnresolvedProviderPathFromPSPath($PgBin)
$psql = Resolve-Herramienta 'psql.exe' (Join-Path $carpetaPg 'psql.exe')
if (-not $psql) {
    Stop-OAvisar ("No se encontró psql.exe en '$carpetaPg'. Instala PostgreSQL (el instalador oficial para Windows) " +
        'o indica la carpeta de sus programas con -PgBin (por ejemplo -PgBin "C:\Program Files\PostgreSQL\18\bin").')
} else {
    Assert-HerramientaSegura -Ruta $psql -SoloAvisar:$soloAvisar
    $versionPsql = Get-VersionPsql -Psql $psql -Directorio $backend
    if ($versionPsql -and $versionPsql -lt 15) {
        Write-Warning "El psql.exe encontrado es de la versión $versionPsql (anterior a la 15): roles.sql usa funciones de psql recientes (\getenv). Usa el psql de PostgreSQL 17 o superior con -PgBin."
    }
}
foreach ($requisito in @($python, $rolesSql)) {
    if (-not (Test-Path -LiteralPath $requisito -PathType Leaf)) {
        Stop-OAvisar "No se encontró '$requisito'."
    }
}

# --- URL del rol dueño (.env.owner) ---------------------------------------------------------------------
$urlDueno = $null
if (-not (Test-Path -LiteralPath $archivoOwner -PathType Leaf)) {
    Stop-OAvisar ("No se encontró '$archivoOwner'. Lo crea scripts\setup-db.ps1 al preparar la base. Si la base se instaló a mano, crea ese archivo con una sola línea " +
        "DATABASE_URL=postgresql+psycopg://${OwnerRole}:<contraseña>@${PgHost}:${PgPort}/${DatabaseName} y déjalo con permisos solo para ti y los administradores.")
} else {
    $lectura = Get-UrlDuenoDeArchivo -Archivo $archivoOwner -Servidor $PgHost -Puerto $PgPort -Base $DatabaseName -Rol $OwnerRole
    if ($lectura.Problema) { Stop-OAvisar $lectura.Problema } else { $urlDueno = $lectura.Url }
    # La contraseña del dueño solo debe poder leerla quien administra el servidor.
    $ajenos = @(Get-LectoresAjenos -Ruta $archivoOwner)
    if ($ajenos.Count -gt 0) {
        Write-Warning "'$archivoOwner' (contraseña del rol dueño) puede ser leído por otras identidades: $($ajenos -join ', '). Déjalo solo para SYSTEM (S-1-5-18), Administradores (S-1-5-32-544) y tu usuario: icacls <archivo> /inheritance:r /grant:r *S-1-5-18:F *S-1-5-32-544:F."
    }
}
# --- Contraseña del superusuario (solo en memoria) ------------------------------------------------------
if (-not $SuperuserPassword -and -not $WhatIfPreference) {
    $SuperuserPassword = Read-Host "Contraseña del superusuario '$PgSuperuser' de PostgreSQL" -AsSecureString
}
$claveSuper = $null
if ($SuperuserPassword) { $claveSuper = ConvertTo-TextoPlano $SuperuserPassword }

# --- Conexión del superusuario (antes de migrar: si falla, no se cambia nada) ----------------------------
if ($psql -and $null -ne $claveSuper) {
    $r = Invoke-Psql -Psql $psql -Servidor $PgHost -Puerto $PgPort -Usuario $PgSuperuser -Base $DatabaseName `
        -Sql 'SELECT 1;' -Entorno @{ PGPASSWORD = $claveSuper } -Directorio $backend
    if ($r.Codigo -ne 0) {
        Stop-OAvisar ("No se pudo conectar a la base '$DatabaseName' en ${PgHost}:$PgPort como '$PgSuperuser'. Comprueba que el servidor esté corriendo, que la contraseña sea la correcta " +
            'y que la base exista. No se migró nada. ' + ($r.Lineas -join ' '))
    } else {
        Write-Host "Conexión correcta a '$DatabaseName' en ${PgHost}:$PgPort como '$PgSuperuser'."
    }
}

# --- Actualización --------------------------------------------------------------------------------------
$revisionPrevia = $null
$migrado = $false
try {
    # 1. Migrar con el rol dueño
    $paso = $PSCmdlet.ShouldProcess($DatabaseName, "Aplicar las migraciones con el rol dueño '$OwnerRole' (alembic upgrade head)")
    if (-not $paso -and -not $WhatIfPreference) { throw 'Cancelado: no se hizo ningún cambio.' }
    if ($paso) {
        $entornoAlembic = @{ DATABASE_URL = $urlDueno; FLOWNER_OWNER_PASSWORD = $null; FLOWNER_APP_PASSWORD = $null; FLOWNER_BACKUP_PASSWORD = $null }
        $r = Invoke-ProcesoNativo -Ejecutable $python -Argumentos @('-m', 'alembic', 'current') -Directorio $backend -Entorno $entornoAlembic
        if ($r.Codigo -ne 0) {
            Write-Salida $r
            throw "No se pudo leer la revisión actual de Alembic con el rol dueño (código $($r.Codigo)): no se migra."
        }
        $actual = $r.Lineas | Where-Object { $_ -notmatch '^\s*(INFO|WARNING|DEBUG|ERROR)\s+\[' -and $_ -match '^[0-9A-Za-z_]+(\s|$)' } | Select-Object -First 1
        if ($actual -match '^([0-9A-Za-z_]+)') { $revisionPrevia = $Matches[1] }
        if ($revisionPrevia) { Write-Host "Revisión actual de la base: $revisionPrevia" }
        else { Write-Host 'La base no tiene revisión de Alembic todavía.' }
        # Se marca antes de migrar: si la migración se corta a medias, el aviso de vuelta atrás sigue valiendo.
        $migrado = $true
        $r = Invoke-ProcesoNativo -Ejecutable $python -Argumentos @('-m', 'alembic', 'upgrade', 'head') -Directorio $backend -Entorno $entornoAlembic
        Write-Salida $r
        if ($r.Codigo -ne 0) { throw "alembic upgrade head falló (código $($r.Codigo))." }
    }

    # 2. Reaplicar permisos (sin cambiar contraseñas) y comprobar audit_log
    $paso = $PSCmdlet.ShouldProcess($DatabaseName, 'Volver a aplicar los permisos de los roles (roles.sql, sin cambiar contraseñas) y comprobar audit_log')
    if (-not $paso -and -not $WhatIfPreference) { throw 'Cancelado: la base quedó migrada pero con permisos sin reaplicar (corre roles.sql antes de arrancar la app).' }
    if ($paso) {
        $r = Invoke-RolesSql -Psql $psql -Servidor $PgHost -Puerto $PgPort -Superusuario $PgSuperuser -ClaveSuperusuario $claveSuper `
            -Base $DatabaseName -RolDueno $OwnerRole -RolApp $AppRole -RolCopias $BackupRole -RolesSql $rolesSql
        Write-Salida $r
        if ($r.Codigo -ne 0) { throw "roles.sql falló (psql terminó con código $($r.Codigo))." }
        $problemas = @(Get-ProblemasPermisos -Psql $psql -Servidor $PgHost -Puerto $PgPort -Superusuario $PgSuperuser -ClaveSuperusuario $claveSuper `
                -Base $DatabaseName -RolDueno $OwnerRole -RolApp $AppRole -RolCopias $BackupRole -Directorio $backend)
        if ($problemas.Count -gt 0) { throw ('Los permisos de la base no son los esperados. ' + ($problemas -join ' ')) }
        Write-Host "Permisos comprobados: '$AppRole' no puede UPDATE, DELETE, TRUNCATE ni TRIGGER sobre audit_log (solo SELECT e INSERT)."
    }
} catch {
    Write-Host ''
    Write-Host "La actualización de la base falló: $($_.Exception.Message)" -ForegroundColor Red
    if ($migrado) {
        Write-Warning 'Si la base ya se migró, NO arranques la app hasta volver a correr roles.sql (permisos de las tablas nuevas) y comprobar audit_log: corre este script otra vez.'
        if ($revisionPrevia) {
            Write-Warning "Para deshacer las migraciones: desde backend\, con DATABASE_URL del rol dueño en el entorno, corre .venv\Scripts\python.exe -m alembic downgrade $revisionPrevia y vuelve a correr roles.sql. Con scripts\restore.ps1 puedes restaurar la copia de antes."
        }
    }
    exit 1
}

if ($WhatIfPreference) {
    Write-Host 'Con -WhatIf no se cambió nada.'
    return
}
Write-Host 'Base de datos actualizada y permisos comprobados.' -ForegroundColor Green
