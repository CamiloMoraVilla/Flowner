<#
.SYNOPSIS
    Registra (o quita) la tarea programada «Flowner», que arranca el servidor al encender el equipo.

.DESCRIPTION
    La tarea corre scripts\serve.ps1 (con la ruta completa de Windows PowerShell) como la cuenta
    local `flowner-svc` (sin administrador), se inicia al arrancar el equipo (sin que nadie inicie
    sesión), se reinicia sola si falla (10 veces, una por minuto) y no tiene límite de duración.
    No se registra si falta la cuenta: créala antes con create-service-user.ps1. Se niega a usar
    una cuenta administradora.

    Antes de registrar comprueba (Assert-ArbolProtegido) que ningún usuario común puede escribir en
    el árbol del proyecto: si no, se niega y explica cómo arreglarlo (carpeta dedicada y
    create-service-user.ps1 -AplicarPermisosArbol). Con -WhatIf solo avisa.

    La contraseña de la cuenta se toma de -ProtectedPasswordFile (el archivo DPAPI que dejó
    create-service-user.ps1, legible solo por quien lo creó), de -Password (SecureString) o se
    pide por la terminal. Nunca se escribe en disco ni en la consola.
    Con -WhatIf no cambia nada: solo dice qué haría. Necesita una consola de administrador.

.PARAMETER UserName
    Cuenta con la que corre. Por omisión flowner-svc.
.PARAMETER ProtectedPasswordFile
    Archivo con la contraseña cifrada con DPAPI.
.PARAMETER Password
    Contraseña de la cuenta como SecureString.
.PARAMETER Uninstall
    Quita la tarea en lugar de registrarla.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install-service.ps1 -WhatIf
    powershell -ExecutionPolicy Bypass -File scripts\install-service.ps1 -ProtectedPasswordFile D:\secretos\flowner-svc.dpapi
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param(
    [ValidatePattern('^[A-Za-z][A-Za-z0-9._-]{0,19}$')]
    [string] $UserName = 'flowner-svc',

    [ValidateNotNullOrEmpty()]
    [string] $ProtectedPasswordFile,

    [System.Security.SecureString] $Password,

    [switch] $Uninstall
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot '_comun.ps1')

$nombreTarea = 'Flowner'
$raiz = Split-Path -Parent $PSScriptRoot
$serve = Join-Path $PSScriptRoot 'serve.ps1'

function Test-EsAdministrador {
    $principal = [System.Security.Principal.WindowsPrincipal]::new([System.Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not $WhatIfPreference -and -not (Test-EsAdministrador)) {
    throw 'Este script necesita una consola de administrador (o usa -WhatIf para ver qué haría).'
}

# --- Quitar ----------------------------------------------------------------------------------------
if ($Uninstall) {
    $tarea = @(Get-ScheduledTask | Where-Object { $_.TaskName -eq $nombreTarea }) | Select-Object -First 1
    if (-not $tarea) {
        Write-Host "La tarea '$nombreTarea' no existe."
    } elseif ($PSCmdlet.ShouldProcess($nombreTarea, 'Detener y quitar la tarea programada')) {
        Stop-ScheduledTask -TaskName $nombreTarea
        Unregister-ScheduledTask -TaskName $nombreTarea -Confirm:$false
        Write-Host "Tarea '$nombreTarea' quitada."
    }
    return
}

# --- Comprobaciones previas ----------------------------------------------------------------------
if (-not (Test-Path -LiteralPath $serve -PathType Leaf)) { throw "No se encontró '$serve'." }
Assert-ArbolProtegido -Raiz $raiz -SoloAvisar:$WhatIfPreference
if (-not (Test-Path -LiteralPath (Join-Path $raiz 'backend\.env') -PathType Leaf)) {
    Write-Warning 'Falta backend\.env: el servidor no arrancará hasta que exista.'
}
$cuentaExiste = @(Get-LocalUser | Where-Object { $_.Name -eq $UserName }).Count -gt 0
if (-not $cuentaExiste) {
    $mensaje = "No existe la cuenta '$UserName'. Créala con scripts\create-service-user.ps1."
    if ($WhatIfPreference) { Write-Warning $mensaje } else { throw $mensaje }
} elseif (Test-CuentaEsAdministradora $UserName) {
    $mensaje = "La cuenta '$UserName' es administradora: el servidor no debe correr con privilegios de administrador. Usa create-service-user.ps1 (la saca de Administradores) o elige otra cuenta."
    if ($WhatIfPreference) { Write-Warning $mensaje } else { throw $mensaje }
}

# --- Definición de la tarea ----------------------------------------------------------------------
$powershell = Get-RutaPowerShell
$argumentos = "-NoProfile -ExecutionPolicy Bypass -File `"$serve`""
$accion = New-ScheduledTaskAction -Execute $powershell -Argument $argumentos -WorkingDirectory $raiz
$disparador = New-ScheduledTaskTrigger -AtStartup
# serve.ps1 espera hasta 5 minutos a la IP de la VPN y a PostgreSQL; si aun así cae, 10 reintentos (1 por minuto).
$ajustes = New-ScheduledTaskSettingsSet -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

$descripcion = "Registrar la tarea '$nombreTarea' (al arrancar el equipo, como '$UserName', con 10 reintentos si falla)"
if ($PSCmdlet.ShouldProcess($nombreTarea, $descripcion)) {
    if ($ProtectedPasswordFile) {
        $linea = (Get-Content -LiteralPath $ProtectedPasswordFile -Raw).Trim()
        $Password = ConvertTo-SecureString -String $linea
    } elseif (-not $Password) {
        $Password = Read-Host "Contraseña de '$UserName'" -AsSecureString
    }
    $credencial = [System.Net.NetworkCredential]::new('', $Password)
    $existente = @(Get-ScheduledTask | Where-Object { $_.TaskName -eq $nombreTarea }) | Select-Object -First 1
    if ($existente) { Unregister-ScheduledTask -TaskName $nombreTarea -Confirm:$false }
    Register-ScheduledTask -TaskName $nombreTarea -Action $accion -Trigger $disparador -Settings $ajustes `
        -User "$($env:COMPUTERNAME)\$UserName" -Password $credencial.Password -RunLevel Limited `
        -Description 'Servidor de Flowner (HTTPS dentro de la VPN)' | Out-Null
    Write-Host "Tarea '$nombreTarea' registrada. Para arrancarla ya: Start-ScheduledTask -TaskName $nombreTarea"
}
