<#
.SYNOPSIS
    Programa la copia diaria y la prueba de restauración mensual de Flowner.

.DESCRIPTION
    Crea dos tareas programadas de Windows que corren como el usuario local `flowner-svc`
    (sin permisos de administrador; lo crea create-service-user.ps1):
      "Flowner copia diaria"            todos los días a las 02:00       -> scripts\backup.ps1
      "Flowner prueba de restauración"  el día 1 de cada mes a las 03:00 -> scripts\test-restore.ps1
    Si el equipo estaba apagado a la hora prevista, la tarea corre en cuanto se pueda. La
    contraseña de la cuenta se pide con Get-Credential (o con -Credential) y solo se entrega al
    Programador de tareas; no se escribe en ningún archivo.

    Antes de crear nada comprueba el árbol del proyecto (Assert-ArbolProtegido): se niega si un
    usuario común puede escribir en él (con -WhatIf solo avisa). Las tareas llaman a Windows
    PowerShell por su ruta completa.

    ENTORNO PROPIO DE LAS TAREAS (importante). Las credenciales de las copias NO deben ir en
    backend\.env, que lee también el servidor web (si el web se comprometiera, vería la URL del rol
    de copias). Cada tarea carga su propio archivo, solo para su proceso:
      "Flowner copia diaria"            backend\.env.backup   BACKUP_PG_URL, BACKUP_DIR, PG_BIN_DIR, STATUS_FILE
      "Flowner prueba de restauración"  backend\.env.restore  RESTORE_PG_URL (un rol que cree bases), BACKUP_DIR, PG_BIN_DIR, STATUS_FILE
    (los leen backup.ps1 y test-restore.ps1; formato CLAVE=valor). Deben quedar con permisos solo
    para flowner-svc y Administradores: create-service-user.ps1 los ajusta y este script avisa si
    otros usuarios los pueden leer. Nunca van al repositorio (.env.* está en .gitignore).

    BACKUP_DIR (el disco externo) debe permitir acceso solo a flowner-svc, Administradores y SYSTEM;
    este script lo comprueba y avisa si no (con -AplicarPermisosCopias lo corrige con icacls, por
    SID, si el disco es NTFS; en exFAT/FAT32 no hay permisos: usa NTFS y, mejor, BitLocker).

    Hay que ejecutarlo como administrador. Con -WhatIf no cambia nada: muestra lo que crearía.
    Con -Remove quita las dos tareas.

.PARAMETER UserName
    Cuenta con la que corren las tareas. Por defecto, flowner-svc.
.PARAMETER DailyTime
    Hora de la copia diaria (HH:mm). Por defecto, 02:00.
.PARAMETER RestoreTime
    Hora de la prueba mensual del día 1 (HH:mm). Por defecto, 03:00.
.PARAMETER Credential
    Credencial de la cuenta (para no pedirla por la terminal).
.PARAMETER AplicarPermisosCopias
    Deja BACKUP_DIR accesible solo para flowner-svc (modificar), Administradores y SYSTEM (control
    total), por SID.
.PARAMETER Remove
    Elimina las tareas en vez de crearlas.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\schedule-backups.ps1 -WhatIf
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param(
    [ValidatePattern('^[A-Za-z0-9._-]{1,20}$')]
    [string] $UserName = 'flowner-svc',

    [ValidatePattern('^([01]\d|2[0-3]):[0-5]\d$')]
    [string] $DailyTime = '02:00',

    [ValidatePattern('^([01]\d|2[0-3]):[0-5]\d$')]
    [string] $RestoreTime = '03:00',

    [pscredential] $Credential,

    [switch] $AplicarPermisosCopias,

    [switch] $Remove
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot '_comun.ps1')

$raiz = Split-Path -Parent $PSScriptRoot
$nombreCopia = 'Flowner copia diaria'
$nombrePrueba = 'Flowner prueba de restauración'

if ($Remove) {
    foreach ($nombre in $nombreCopia, $nombrePrueba) {
        if ($PSCmdlet.ShouldProcess($nombre, 'Eliminar la tarea programada')) {
            $existe = @(Get-ScheduledTask | Where-Object { $_.TaskName -eq $nombre }).Count -gt 0
            if ($existe) {
                Unregister-ScheduledTask -TaskName $nombre -Confirm:$false
                Write-Host "Tarea eliminada: $nombre"
            } else {
                Write-Host "La tarea no existía: $nombre"
            }
        }
    }
    return
}

foreach ($script in 'backup.ps1', 'test-restore.ps1') {
    $ruta = Join-Path $raiz "scripts\$script"
    if (-not (Test-Path -LiteralPath $ruta -PathType Leaf)) {
        Write-Error "Falta el script '$ruta'."
        exit 1
    }
}

Assert-ArbolProtegido -Raiz $raiz -SoloAvisar:$WhatIfPreference
$powershell = Get-RutaPowerShell

function Nueva-Accion([string] $script) {
    $ruta = Join-Path $raiz "scripts\$script"
    $argumentos = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$ruta`""
    New-ScheduledTaskAction -Execute $powershell -Argument $argumentos -WorkingDirectory $raiz
}

# --- Permisos de BACKUP_DIR y de los archivos de entorno de las tareas ----------------------------------
$sidAdministradores = 'S-1-5-32-544'
$sidSistema = 'S-1-5-18'

function Get-AccesosAjenos([string] $ruta) {
    # Permisos (Allow) de quien no es flowner-svc, Administradores, SYSTEM ni CREATOR OWNER.
    $permitidos = @($sidAdministradores, $sidSistema, 'S-1-3-0')
    $cuenta = @(Get-LocalUser | Where-Object { $_.Name -eq $UserName }) | Select-Object -First 1
    if ($cuenta) { $permitidos += $cuenta.SID.Value }
    $ajenos = New-Object System.Collections.Generic.List[string]
    foreach ($regla in (Get-Acl -LiteralPath $ruta).Access) {
        if ($regla.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow) { continue }
        try {
            $sid = $regla.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value
        } catch {
            $sid = "$($regla.IdentityReference)"
        }
        if ($permitidos -notcontains $sid) { $ajenos.Add("$($regla.IdentityReference) ($($regla.FileSystemRights))") }
    }
    return @($ajenos)
}

$directorioCopias = Get-ValorEnv 'BACKUP_DIR' (Join-Path $raiz 'backend\.env.backup')
if (-not $directorioCopias) { $directorioCopias = Get-ValorEnv 'BACKUP_DIR' (Join-Path $raiz 'backend\.env') }
if (-not $directorioCopias) {
    Write-Warning 'No se encontró BACKUP_DIR (ni en el entorno ni en backend\.env.backup): no se pudieron revisar los permisos del disco de copias.'
} elseif (-not (Test-Path -LiteralPath $directorioCopias -PathType Container)) {
    Write-Warning "BACKUP_DIR '$directorioCopias' no existe ahora (¿disco externo desconectado?): conéctalo y vuelve a correr este script para revisar sus permisos."
} else {
    $formato = ''
    try { $formato = ([System.IO.DriveInfo]::new([System.IO.Path]::GetPathRoot($directorioCopias))).DriveFormat } catch { $formato = '' }
    if ($formato -and $formato -ne 'NTFS' -and $formato -ne 'ReFS') {
        Write-Warning "El disco de copias está en ${formato}: no admite permisos por usuario. Fórmatealo como NTFS (y actívale BitLocker: las copias no van cifradas)."
    } else {
        $ajenos = @(Get-AccesosAjenos $directorioCopias)
        if ($ajenos.Count -gt 0) {
            Write-Warning ("BACKUP_DIR '$directorioCopias' es accesible para quien no debe (solo '$UserName', Administradores y SYSTEM): " + ($ajenos -join '; ') + '. Corrige con -AplicarPermisosCopias.')
            if ($AplicarPermisosCopias) {
                if ($PSCmdlet.ShouldProcess($directorioCopias, "Dejar acceso solo a '$UserName' (modificar), Administradores y SYSTEM")) {
                    $referencia = Get-ReferenciaCuenta $UserName
                    & icacls.exe $directorioCopias /inheritance:r /grant:r "*${sidAdministradores}:(OI)(CI)F" "*${sidSistema}:(OI)(CI)F" "${referencia}:(OI)(CI)M" | Out-Null
                    if ($LASTEXITCODE -ne 0) { throw "icacls falló en '$directorioCopias' (código $LASTEXITCODE)." }
                    Write-Host 'Permisos de BACKUP_DIR corregidos.'
                }
            }
        } else {
            Write-Host "BACKUP_DIR '$directorioCopias': acceso solo para '$UserName', Administradores y SYSTEM."
        }
    }
}
foreach ($archivoEnv in @((Join-Path $raiz 'backend\.env.backup'), (Join-Path $raiz 'backend\.env.restore'))) {
    if (-not (Test-Path -LiteralPath $archivoEnv -PathType Leaf)) {
        Write-Warning "Falta '$archivoEnv' (entorno propio de la tarea): créalo con las variables que se describen en el encabezado de este script."
        continue
    }
    $ajenos = @(Get-AccesosAjenos $archivoEnv)
    if ($ajenos.Count -gt 0) {
        Write-Warning ("'$archivoEnv' lo pueden leer otros usuarios: " + ($ajenos -join '; ') + '. Corrige con create-service-user.ps1.')
    }
}

$ajustes = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 10)

# Disparador diario.
$diario = New-ScheduledTaskTrigger -Daily -At $DailyTime

# Disparador mensual (día 1, todos los meses): New-ScheduledTaskTrigger no tiene opción mensual,
# así que se arma con la clase del Programador de tareas. Solo se crea el objeto en memoria
# (`$WhatIfPreference` se apaga aquí dentro para que -WhatIf no ensucie la salida).
function Nuevo-DisparadorMensual([string] $hora) {
    $WhatIfPreference = $false
    $clase = Get-CimClass -Namespace 'Root/Microsoft/Windows/TaskScheduler' -ClassName 'MSFT_TaskMonthlyTrigger'
    New-CimInstance -CimClass $clase -ClientOnly -Property @{
        Enabled       = $true
        DaysOfMonth   = [uint16]1       # bit 0 = día 1
        MonthOfYear   = [uint16]4095    # los 12 meses
        StartBoundary = ([datetime]::Today.Add([timespan]::Parse($hora))).ToString('s')
    }
}
$mensual = Nuevo-DisparadorMensual $RestoreTime
$tareas = @(
    @{ Nombre = $nombreCopia; Disparador = $diario; Script = 'backup.ps1'
       Descripcion = 'Copia de seguridad diaria de la base de datos de Flowner (disco externo).' },
    @{ Nombre = $nombrePrueba; Disparador = $mensual; Script = 'test-restore.ps1'
       Descripcion = 'Restaura la última copia en una base temporal y la comprueba (una vez al mes).' }
)

$nombres = ($tareas | ForEach-Object { $_.Nombre }) -join ', '
if ($PSCmdlet.ShouldProcess($nombres, "Crear las tareas programadas como '$UserName'")) {
    if (-not $Credential) {
        $Credential = Get-Credential -UserName $UserName -Message "Contraseña de la cuenta $UserName"
    }
    $contrasena = $Credential.GetNetworkCredential().Password
    try {
        foreach ($tarea in $tareas) {
            Register-ScheduledTask -TaskName $tarea.Nombre `
                -Description $tarea.Descripcion `
                -Action (Nueva-Accion $tarea.Script) `
                -Trigger $tarea.Disparador `
                -Settings $ajustes `
                -User $Credential.UserName `
                -Password $contrasena `
                -RunLevel Limited `
                -Force | Out-Null
            Write-Host "Tarea creada: $($tarea.Nombre)"
        }
    } finally {
        $contrasena = $null
    }
}
