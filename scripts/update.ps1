<#
.SYNOPSIS
    Actualiza Flowner en el servidor y vuelve atrás sola si algo falla.

.DESCRIPTION
    Pasos, en este orden:
      0. Comprueba el árbol del proyecto (Assert-ArbolProtegido: se niega si un usuario común puede
         escribir en él; con -WhatIf solo avisa) y resuelve las rutas absolutas de git, npm, psql y
         powershell.exe, que no deben estar en carpetas modificables por cualquiera.
      1. Comprueba que el repositorio no tiene cambios locales y anota el commit actual.
      2. Detiene la tarea «Flowner».
      3. Hace la copia de seguridad (scripts\backup.ps1). Si falla, no sigue y vuelve a arrancar.
      4. Trae el código nuevo (git pull --ff-only; se omite con -NoPull) e instala las
         dependencias del backend (pip) y del frontend (npm ci).
      5. Aplica las migraciones (alembic upgrade head) con el ROL DUEÑO, que no es el de la app.
      6. Vuelve a aplicar los permisos de los roles (backend\sql\roles.sql con psql, como
         superusuario) y comprueba con el preflight (python -m app.ops.preflight) que el rol de la
         app no es dueño de nada ni puede editar audit_log. roles.sql hay que correrlo después de
         CADA migración: las tablas nuevas y audit_log vuelven a heredar permisos de más.
      7. Compila el frontend (npm run build).
      8. Arranca la tarea y comprueba https://<BIND_HOST>:<PORT>/api/health hasta -HealthTimeoutSeconds.

    Si el fallo ocurre ANTES de tocar nada (por ejemplo la copia falla), no hay vuelta atrás: solo
    se vuelve a arrancar el servidor que se había detenido y se avisa.
    Si falla algo después de empezar a cambiar (desde git pull), vuelve atrás en este orden:
    detiene el servidor; deshace las migraciones con alembic downgrade a la revisión anterior (ANTES
    de cambiar el código, porque el downgrade necesita los archivos de migración nuevos); devuelve el
    código al commit anterior (git reset --hard), reinstala sus dependencias y recompila el
    frontend. Si algo de eso falla, indica la copia hecha en el paso 3 para restaurarla con
    scripts\restore.ps1. Con -NoPull el código NO vuelve (no lo trajo el script): se avisa, y si ya
    se habían migrado datos el servidor no se arranca (código nuevo con base antigua).
    Si el servidor responde pero su certificado no se puede verificar (falta certs\flowner-ca.crt) se
    avisa con claridad y NO se vuelve atrás: la actualización no se puede dar por comprobada.

    La URL del rol dueño (con su contraseña), la contraseña del superusuario de PostgreSQL y las
    de los tres roles (flowner_owner, flowner_app, flowner_backup) se piden por la terminal (o por
    parámetros SecureString) y solo viven en el entorno del proceso hijo que las necesita
    (DATABASE_URL, PGPASSWORD, FLOWNER_*_PASSWORD); nunca se escriben en disco ni en la consola.
    Con -WhatIf no cambia nada: solo dice qué haría.

.PARAMETER NoPull
    No trae código de git: usa el que ya está en disco (por ejemplo, copiado a mano).
.PARAMETER OwnerDatabaseUrl
    URL de PostgreSQL del rol dueño (flowner_owner) como SecureString. Si no se da y existe
    backend\.env.owner (lo crea scripts\setup-db.ps1), se usa su DATABASE_URL (validada como en
    db-update.ps1) en lugar de pedirla por la terminal.
.PARAMETER PgHost
    Servidor PostgreSQL para roles.sql. Por omisión 127.0.0.1.
.PARAMETER PgPort
    Puerto de PostgreSQL. Por omisión 5432.
.PARAMETER PgSuperuser
    Superusuario con el que se corre roles.sql. Por omisión postgres.
.PARAMETER DatabaseName
    Base de la app. Por omisión flowner.
.PARAMETER PsqlPath
    Ruta de psql.exe. Por omisión PG_BIN_DIR\psql.exe si esa variable existe, o el del PATH.
.PARAMETER SuperuserPassword
.PARAMETER OwnerPassword
.PARAMETER AppPassword
.PARAMETER BackupPassword
    Contraseñas (SecureString) del superusuario y de flowner_owner, flowner_app y flowner_backup.
    roles.sql las exige todas; si faltan se piden por la terminal.
.PARAMETER HealthTimeoutSeconds
    Cuánto esperar a que el servidor responda tras arrancarlo (por omisión 90).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\update.ps1 -WhatIf
    powershell -ExecutionPolicy Bypass -File scripts\update.ps1
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param(
    [switch] $NoPull,

    [System.Security.SecureString] $OwnerDatabaseUrl,

    [ValidateNotNullOrEmpty()]
    [string] $PgHost = '127.0.0.1',

    [ValidateRange(1, 65535)]
    [int] $PgPort = 5432,

    [ValidatePattern('^[A-Za-z_][A-Za-z0-9_]{0,62}\z')]
    [string] $PgSuperuser = 'postgres',

    [ValidatePattern('^[A-Za-z_][A-Za-z0-9_]{0,62}\z')]
    [string] $DatabaseName = 'flowner',

    [string] $PsqlPath,

    [System.Security.SecureString] $SuperuserPassword,
    [System.Security.SecureString] $OwnerPassword,
    [System.Security.SecureString] $AppPassword,
    [System.Security.SecureString] $BackupPassword,

    [ValidateRange(10, 600)]
    [int] $HealthTimeoutSeconds = 90
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot '_comun.ps1')

$nombreTarea = 'Flowner'
$raiz = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $raiz 'backend'
$frontend = Join-Path $raiz 'frontend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$backup = Join-Path $PSScriptRoot 'backup.ps1'
$estadoCopias = Join-Path $raiz 'logs\backup-status.json'
$envFile = Join-Path $backend '.env'

# Node puede no estar en el PATH de una sesión abierta antes de instalarlo.
if (Test-Path -LiteralPath 'C:\Program Files\nodejs') { $env:Path = 'C:\Program Files\nodejs;' + $env:Path }

# --- Árbol protegido y herramientas con ruta absoluta -----------------------------------------------
Assert-ArbolProtegido -Raiz $raiz -SoloAvisar:$WhatIfPreference

$powershell = Get-RutaPowerShell
$git = Resolve-Herramienta 'git.exe'
$npm = Resolve-Herramienta 'npm.cmd'
$rutaPsql = $PsqlPath
if (-not $rutaPsql) {
    $carpetaPg = Get-ValorEnv 'PG_BIN_DIR' $envFile
    if ($carpetaPg) { $rutaPsql = Join-Path $carpetaPg 'psql.exe' }
}
$psql = Resolve-Herramienta 'psql.exe' $rutaPsql
foreach ($herramienta in @(
        @{ Nombre = 'git.exe'; Ruta = $git },
        @{ Nombre = 'npm.cmd (Node.js)'; Ruta = $npm },
        @{ Nombre = 'psql.exe (indica -PsqlPath o define PG_BIN_DIR; hace falta para roles.sql)'; Ruta = $psql })) {
    if (-not $herramienta.Ruta) {
        $mensaje = "No se encontró $($herramienta.Nombre)."
        if ($WhatIfPreference) { Write-Warning $mensaje } else { throw $mensaje }
    } else {
        Assert-HerramientaSegura -Ruta $herramienta.Ruta -SoloAvisar:$WhatIfPreference
    }
}

# --- Dirección del servidor (para distinguir «caído» de «certificado no verificable») -------------------
$hostServidor = Get-ValorEnv 'BIND_HOST' $envFile
$puertoTexto = Get-ValorEnv 'PORT' $envFile
$puertoServidor = 8443
if ($puertoTexto -and $puertoTexto -match '^\d{1,5}$') { $puertoServidor = [int] $puertoTexto }
$archivoCert = Get-ValorEnv 'TLS_CERT_FILE' $envFile
if (-not $archivoCert) { $archivoCert = Join-Path $raiz 'certs\server.crt' }
elseif (-not [System.IO.Path]::IsPathRooted($archivoCert)) { $archivoCert = Join-Path $backend $archivoCert }
$autoridadCa = Join-Path (Split-Path -Parent $archivoCert) 'flowner-ca.crt'
if (-not $hostServidor) {
    $mensaje = 'No se encontró BIND_HOST en el entorno ni en backend\.env: no se puede comprobar el servidor.'
    if ($WhatIfPreference) { Write-Warning $mensaje } else { throw $mensaje }
}

function Invoke-Nativo([string] $descripcion, [string] $directorio, [scriptblock] $comando) {
    Push-Location -LiteralPath $directorio
    try {
        & $comando
        if ($LASTEXITCODE -ne 0) { throw "Falló: $descripcion (código $LASTEXITCODE)." }
    } finally {
        Pop-Location
    }
}

function Get-SalidaNativa([scriptblock] $comando) {
    # Solo la salida estándar; lo que el programa escriba en la de errores se descarta sin que
    # Windows PowerShell 5.1 lo convierta en un error que detenga el script.
    $anterior = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { return @(& $comando 2>$null) } finally { $ErrorActionPreference = $anterior }
}

function Get-EstadoServidor {
    # 'Caido'         : nada acepta conexiones en BIND_HOST:PORT.
    # 'Sano'          : responde /api/health con el certificado verificado.
    # 'NoVerificable' : acepta conexiones pero falla la verificación y falta flowner-ca.crt.
    # 'NoSano'        : acepta conexiones, está la autoridad y aun así /api/health no es correcto.
    if (-not (Test-PuertoAbierto $hostServidor $puertoServidor)) { return 'Caido' }
    Push-Location -LiteralPath $backend
    try {
        & $python -m app.ops.serve --health | Out-Null
        if ($LASTEXITCODE -eq 0) { return 'Sano' }
    } finally {
        Pop-Location
    }
    if (-not (Test-Path -LiteralPath $autoridadCa -PathType Leaf)) { return 'NoVerificable' }
    return 'NoSano'
}

function Wait-Estado([string[]] $aceptados, [int] $segundos) {
    # Devuelve el estado alcanzado o $null si se acabó el tiempo.
    $limite = (Get-Date).AddSeconds($segundos)
    while ((Get-Date) -lt $limite) {
        $estado = Get-EstadoServidor
        if ($aceptados -contains $estado) { return $estado }
        Start-Sleep -Seconds 3
    }
    return $null
}

function Stop-Servidor {
    Stop-ScheduledTask -TaskName $nombreTarea
    if (-not (Wait-Estado @('Caido') 30)) { throw 'El servidor sigue respondiendo después de detener la tarea.' }
}

function Start-Servidor {
    Start-ScheduledTask -TaskName $nombreTarea
}

function Use-RolDueno([scriptblock] $comando) {
    # La URL con contraseña solo existe en el entorno de este proceso mientras corre el comando.
    $anterior = [Environment]::GetEnvironmentVariable('DATABASE_URL')
    try {
        $urlPlana = [System.Net.NetworkCredential]::new('', $OwnerDatabaseUrl).Password
        [Environment]::SetEnvironmentVariable('DATABASE_URL', $urlPlana)
        & $comando
    } finally {
        [Environment]::SetEnvironmentVariable('DATABASE_URL', $anterior)
    }
}

function ConvertTo-TextoPlano([System.Security.SecureString] $segura) {
    return [System.Net.NetworkCredential]::new('', $segura).Password
}

function Use-Entorno([hashtable] $variables, [scriptblock] $comando) {
    # Las variables solo existen en el entorno de este proceso mientras corre el comando.
    $anteriores = @{}
    try {
        foreach ($nombre in $variables.Keys) {
            $anteriores[$nombre] = [Environment]::GetEnvironmentVariable($nombre)
            [Environment]::SetEnvironmentVariable($nombre, $variables[$nombre])
        }
        & $comando
    } finally {
        foreach ($nombre in $anteriores.Keys) {
            [Environment]::SetEnvironmentVariable($nombre, $anteriores[$nombre])
        }
    }
}

function Invoke-RolesSql {
    # backend\sql\roles.sql: se corre como superusuario después de cada migración (o restauración).
    $variables = @{
        PGPASSWORD              = (ConvertTo-TextoPlano $SuperuserPassword)
        FLOWNER_OWNER_PASSWORD  = (ConvertTo-TextoPlano $OwnerPassword)
        FLOWNER_APP_PASSWORD    = (ConvertTo-TextoPlano $AppPassword)
        FLOWNER_BACKUP_PASSWORD = (ConvertTo-TextoPlano $BackupPassword)
    }
    Use-Entorno $variables {
        Invoke-Nativo 'roles.sql (permisos de los roles)' $backend {
            & $psql -w -h $PgHost -p $PgPort -U $PgSuperuser -d $DatabaseName -v ON_ERROR_STOP=1 `
                -v "dbname=$DatabaseName" -f (Join-Path $backend 'sql\roles.sql')
        }
    }
}

function Test-Preflight {
    Invoke-Nativo 'preflight (python -m app.ops.preflight)' $backend { & $python -m app.ops.preflight }
}

# --- Comprobaciones previas (solo lectura) -------------------------------------------------------
foreach ($requisito in @($python, $backup)) {
    if (-not (Test-Path -LiteralPath $requisito -PathType Leaf)) { throw "No se encontró '$requisito'." }
}
if (-not (@(Get-ScheduledTask | Where-Object { $_.TaskName -eq $nombreTarea }).Count -gt 0)) {
    $mensaje = "No existe la tarea '$nombreTarea'. Instálala con scripts\install-service.ps1."
    if ($WhatIfPreference) { Write-Warning $mensaje } else { throw $mensaje }
}
$previo = $null
$esRepositorio = Test-Path -LiteralPath (Join-Path $raiz '.git')
if ($esRepositorio -and $git) {
    $sucio = Get-SalidaNativa { & $git -C $raiz status --porcelain }
    $previo = (Get-SalidaNativa { & $git -C $raiz rev-parse HEAD } | Select-Object -First 1)
    $problema = $null
    if ($sucio) { $problema = 'El repositorio tiene cambios locales: confírmalos o descártalos antes de actualizar.' }
    elseif (-not $previo) { $problema = 'El repositorio no tiene ningún commit: no hay a qué volver si algo falla.' }
    if ($problema) {
        if ($WhatIfPreference) { Write-Warning $problema } else { throw $problema }
    }
    if ($previo) { $previo = $previo.Trim() }
} elseif (-not $esRepositorio -and -not $NoPull) {
    throw 'Esta carpeta no es un repositorio git: usa -NoPull con el código ya copiado.'
}

# Si setup-db.ps1 dejó backend\.env.owner, se usa en lugar de pedir la URL del dueño (se valida igual
# que en db-update.ps1: debe apuntar al mismo servidor, puerto y base, sin '?' ni '#').
$archivoOwner = Join-Path $backend '.env.owner'
if (-not $OwnerDatabaseUrl -and (Test-Path -LiteralPath $archivoOwner -PathType Leaf)) {
    $lectura = Get-UrlDuenoDeArchivo -Archivo $archivoOwner -Servidor $PgHost -Puerto $PgPort -Base $DatabaseName
    if ($lectura.Problema) {
        if ($WhatIfPreference) { Write-Warning $lectura.Problema } else { throw $lectura.Problema }
    } else {
        $OwnerDatabaseUrl = New-Object System.Security.SecureString
        foreach ($caracter in $lectura.Url.ToCharArray()) { $OwnerDatabaseUrl.AppendChar($caracter) }
        $OwnerDatabaseUrl.MakeReadOnly()
        Write-Host "Se usa la URL del rol dueño de '$archivoOwner' (no se pide por la terminal)."
        $ajenos = @(Get-LectoresAjenos -Ruta $archivoOwner)
        if ($ajenos.Count -gt 0) {
            Write-Warning "'$archivoOwner' puede ser leído por otras identidades: $($ajenos -join ', '). Déjalo solo para SYSTEM, Administradores y tu usuario."
        }
    }
}

if (-not $WhatIfPreference -and -not $OwnerDatabaseUrl) {
    $OwnerDatabaseUrl = Read-Host 'URL de PostgreSQL del rol dueño (flowner_owner), con contraseña' -AsSecureString
}
if (-not $WhatIfPreference) {
    if (-not $SuperuserPassword) { $SuperuserPassword = Read-Host "Contraseña del superusuario '$PgSuperuser' de PostgreSQL" -AsSecureString }
    if (-not $OwnerPassword) { $OwnerPassword = Read-Host 'Contraseña de flowner_owner (la de la URL del dueño)' -AsSecureString }
    if (-not $AppPassword) { $AppPassword = Read-Host 'Contraseña de flowner_app (la de DATABASE_URL en backend\.env)' -AsSecureString }
    if (-not $BackupPassword) { $BackupPassword = Read-Host 'Contraseña de flowner_backup (la de BACKUP_PG_URL)' -AsSecureString }
}

# --- Actualización con vuelta atrás --------------------------------------------------------------
$detenido = $false    # la tarea se detuvo (o se intentó) y hay que volver a arrancarla si no se toca nada
$tocado = $false      # ya se empezó a cambiar código, dependencias o datos: hay vuelta atrás
$migrado = $false
$revisionPrevia = $null
$copia = $null
try {
    if ($PSCmdlet.ShouldProcess($nombreTarea, 'Detener el servidor')) {
        $detenido = $true
        Stop-Servidor
    }

    if ($PSCmdlet.ShouldProcess('la base de datos', 'Hacer la copia de seguridad (backup.ps1)')) {
        & $powershell -NoProfile -ExecutionPolicy Bypass -File $backup
        if ($LASTEXITCODE -ne 0) { throw "La copia de seguridad falló (código $LASTEXITCODE): no se actualiza." }
        if (Test-Path -LiteralPath $estadoCopias) {
            $copia = (Get-Content -LiteralPath $estadoCopias -Raw | ConvertFrom-Json).last_backup_file
        }
    }

    # Desde aquí se cambia algo: un fallo ya exige vuelta atrás.
    $tocado = $true
    if (-not $NoPull -and $PSCmdlet.ShouldProcess($raiz, 'Traer el código nuevo (git pull --ff-only)')) {
        Invoke-Nativo 'git pull' $raiz { & $git pull --ff-only }
    }

    if ($PSCmdlet.ShouldProcess('el backend y el frontend', 'Instalar dependencias (pip y npm ci)')) {
        Invoke-Nativo 'pip install' $backend { & $python -m pip install -r requirements.txt }
        Invoke-Nativo 'npm ci' $frontend { & $npm ci }
    }

    if ($PSCmdlet.ShouldProcess('la base de datos', 'Aplicar migraciones con el rol dueño (alembic upgrade head)')) {
        Use-RolDueno {
            $actual = Get-SalidaNativa { & $python -m alembic current } | Select-Object -First 1
            if ($actual -match '^([A-Za-z0-9_]+)') { $script:revisionPrevia = $Matches[1] }
            if (-not $script:revisionPrevia) { throw 'No se pudo leer la revisión actual de Alembic: no se migra.' }
            # Se marca antes de migrar: si la migración se corta a medias, la vuelta atrás también la deshace.
            $script:migrado = $true
            Invoke-Nativo 'alembic upgrade head' $backend { & $python -m alembic upgrade head }
        }
    }

    if ($PSCmdlet.ShouldProcess('la base de datos', 'Volver a aplicar los permisos de los roles (roles.sql) y comprobar con el preflight')) {
        Invoke-RolesSql
        Test-Preflight
    }

    if ($PSCmdlet.ShouldProcess($frontend, 'Compilar la interfaz (npm run build)')) {
        Invoke-Nativo 'npm run build' $frontend { & $npm run build }
    }

    if ($PSCmdlet.ShouldProcess($nombreTarea, "Arrancar el servidor y comprobar /api/health (hasta $HealthTimeoutSeconds s)")) {
        Start-Servidor
        $detenido = $false
        $estado = Wait-Estado @('Sano', 'NoVerificable') $HealthTimeoutSeconds
        if ($estado -eq 'Sano') {
            Write-Host 'Actualización terminada: el servidor responde.' -ForegroundColor Green
        } elseif ($estado -eq 'NoVerificable') {
            Write-Warning "El servidor acepta conexiones pero su certificado no se pudo verificar porque falta '$autoridadCa'. La actualización NO se puede dar por comprobada; no se vuelve atrás. Copia flowner-ca.crt junto al certificado del servidor y corre: python -m app.ops.serve --health"
            exit 2
        } else {
            throw 'El servidor no respondió /api/health a tiempo.'
        }
    }
} catch {
    Write-Warning "La actualización falló: $($_.Exception.Message)"
    if (-not $tocado) {
        Write-Warning 'El fallo ocurrió antes de cambiar nada: no hace falta volver atrás.'
        if ($detenido) {
            try {
                Start-Servidor
                Write-Warning 'Se volvió a arrancar el servidor que se había detenido.'
            } catch {
                Write-Warning "No se pudo volver a arrancar el servidor: $($_.Exception.Message). Arráncalo con Start-ScheduledTask -TaskName $nombreTarea"
            }
        }
        exit 1
    }
    Write-Warning 'Volviendo atrás...'
    $fallos = @()
    try { Stop-ScheduledTask -TaskName $nombreTarea } catch { $fallos += $_.Exception.Message }

    # 1) Los datos primero: el downgrade necesita los archivos de migración NUEVOS, que el git reset borra.
    if ($migrado) {
        if (-not $revisionPrevia) {
            $fallos += 'No se conoce la revisión de Alembic anterior.'
        } else {
            try {
                Use-RolDueno {
                    Invoke-Nativo "alembic downgrade $revisionPrevia" $backend { & $python -m alembic downgrade $revisionPrevia }
                }
                Invoke-RolesSql
            } catch { $fallos += $_.Exception.Message }
        }
    }
    # 2) El código.
    $codigoVuelve = ($esRepositorio -and $previo -and -not $NoPull)
    if ($codigoVuelve) {
        try {
            Invoke-Nativo 'git reset (código previo)' $raiz { & $git reset --hard $previo }
            Invoke-Nativo 'pip install (previo)' $backend { & $python -m pip install -r requirements.txt }
            Invoke-Nativo 'npm ci (previo)' $frontend { & $npm ci }
            Invoke-Nativo 'npm run build (previo)' $frontend { & $npm run build }
        } catch { $fallos += $_.Exception.Message }
    } elseif ($NoPull) {
        Write-Warning 'Con -NoPull el código no vuelve atrás: el script no lo trajo. Si lo copiaste a mano, devuelve la versión anterior a mano.'
    }
    if ($fallos.Count -gt 0) {
        foreach ($fallo in $fallos) { Write-Warning "No se pudo deshacer: $fallo" }
        if ($copia) {
            Write-Warning "Restaura la copia '$copia' con scripts\restore.ps1 en una base nueva y cámbiala por la actual."
        }
        Write-Warning 'El servidor queda detenido hasta que revises el estado.'
    } elseif ($migrado -and -not $codigoVuelve) {
        Write-Warning 'La base volvió a la revisión anterior pero el código en disco es el nuevo (-NoPull): el servidor NO se arranca. Devuelve el código anterior y arráncalo con Start-ScheduledTask -TaskName Flowner.'
    } else {
        try { Start-Servidor; Write-Warning 'Se volvió a la versión anterior y se arrancó el servidor.' } catch { Write-Warning "No se pudo arrancar el servidor: $($_.Exception.Message)" }
    }
    exit 1
}
